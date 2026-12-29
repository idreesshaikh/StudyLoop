"""Import the coding-agent conversations a participant had during a session.

Claude Code and Codex keep their own logs. After a session stops, this reads only the logs whose working folder is the
study project (or below it), and only their entries inside the recording window. It writes
agent/transcripts.jsonl and a readable agent/transcript.md, the counterpart of browser/ai-transcript.md.
The importer retains client reasoning markers and effort settings, omitting reasoning blocks.

Claude Code is checked against scripted sessions: participant prompts (including one sent while a command ran, at the
time it was sent), a lead agent's instructions to its helper, tool calls with their outcome, and interrupts. Codex
imports prompts, replies, tool calls and interrupts; whether a Codex command failed is not read yet (success is null).
"""

import argparse
import json
import math
import os
import re
import shutil
import time
from pathlib import Path

from .ide_plugins import _iso
from .recorders import agent_manifest, mask_secrets, read_manifest, unix_ms, write_manifest

SOURCE = "studytrace-agent-transcript"
NOTHING = "The coding agents recorded nothing: no conversation from their folder was found"
# Timeline metadata is deliberately narrower than the source transcript. In particular, client session IDs and
# helper nicknames stay in the source folder under metadata-only policy.
_METADATA_ONLY_FIELDS = frozenset(
    {
        "agent",
        "helper",
        "kind",
        "role",
        "model",
        "tool",
        "chars",
        "durationMs",
        "reasoning",
        "thinking",
        "encrypted",
        "success",
        "rejected",
        "queued",
        "version",
    }
)
LABELS = {"claude-code": "Claude Code", "codex": "Codex"}
TYPES = {
    "session": "agent_session_meta",
    "prompt": "agent_turn",
    "interrupt": "agent_turn",
    "response": "agent_turn",
    "agent_message": "agent_turn",
    "tool_call": "tool_call",
}


def _metadata_payload(payload: dict) -> dict:
    """Keep only known scalar metadata, without turning free-form fields into timeline text."""
    clean = {}
    for key in _METADATA_ONLY_FIELDS:
        if key not in payload:
            continue
        value = payload[key]
        if value is None or type(value) is bool:
            clean[key] = value
        elif type(value) is int and abs(value) <= 2**53 - 1:
            clean[key] = value
        elif type(value) is float and math.isfinite(value):
            clean[key] = value
        elif isinstance(value, str) and len(value) <= 200 and "\n" not in value and "\r" not in value:
            clean[key] = mask_secrets(value)
    return clean


# Content policies, with the names and meaning of StudyLoop's agent-capture
# (agent-capture/src/agent_capture/redact.py): metadata-only keeps no text, redacted masks credential
# values, string literals and identifiers of 4 or more characters, full keeps the text. Unknown means metadata-only.
POLICIES = ("metadata-only", "redacted", "full")
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|token|secret|credential|authorization|"
    r"[a-z0-9_]*(?:password|passwd|token|secret|credential|api[_-]?key|"
    r"access[_-]?key|private[_-]?key)[a-z0-9_]*)\b\s*[:=]\s*)"
    r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|"
    r"Bearer\s+[^\s,;]+|[^\s,;]+)"
)
_STRING_LITERAL = re.compile(r"""(['"])(?:\\.|(?!\1)[\s\S])*?\1""")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CONTEXT = re.compile(r"\s*<([a-z_]+)[^>]*>.*</\1>\s*", re.S)  # context Codex injects as a user message
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
_ENCRYPTED = "gAAAA"  # Codex encrypts messages between its agents
# Claude Code's markers: the participant pressed Esc, and the result of a tool call that was stopped or refused.
_INTERRUPTED = re.compile(r"\[Request interrupted by user[^\]]*\]")
_REJECTED = "The user doesn't want to proceed with this tool use"


def _policy(policy):
    return policy if policy in POLICIES else "metadata-only"


def _text(text, policy):
    if text is None or policy == "metadata-only":
        return None
    text = mask_secrets(text)
    if policy == "redacted":
        text = _SENSITIVE_ASSIGNMENT.sub(lambda m: m.group(1) + "***", text)
        text = _STRING_LITERAL.sub(lambda m: m.group(1) + "***" + m.group(1), text)
        text = _IDENTIFIER.sub(lambda m: "*" * len(m.group(0)) if len(m.group(0)) >= 4 else m.group(0), text)
    return text


def _ms(stamp):
    return unix_ms(stamp)


def _under(cwd, projects):
    if not isinstance(cwd, str) or not cwd:
        return False
    cwd = os.path.normpath(cwd)
    return any(cwd == p or cwd.startswith(p + os.sep) for p in projects)


def _lines(path):
    with path.open("rb") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a torn last line in a log that is still being written
            if isinstance(row, dict):
                yield row


def _stamp_of(row, start, end):
    try:
        ms = _ms(row["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None
    return ms if start <= ms <= end else None


def _turn(ms, kind, role, text=None, encrypted=False, **extra):
    if isinstance(text, str) and text.startswith(_ENCRYPTED):
        text, encrypted = None, True
    return dict(ms=ms, kind=kind, role=role, text=text, chars=len(text or ""), encrypted=encrypted, **extra)


def _claude(path, projects, start, end):
    rows = list(_lines(path))
    turns, thought, meta = [], set(), {"sessionId": "", "helper": False, "name": ""}
    # Queue rows carry no folder; the log's own folder stands in for them.
    cwd = next((r["cwd"] for r in rows if isinstance(r.get("cwd"), str) and r["cwd"]), None)
    queued, calls = [], {}
    for row in rows:
        if row.get("type") == "queue-operation":
            # A prompt sent while the agent works is queued at the moment it is sent. "remove" means it reached the agent
            # inside the running turn, so no user row follows; "dequeue" means it starts a turn and a user row follows.
            operation, content = row.get("operation"), row.get("content")
            if operation == "enqueue" and isinstance(content, str):
                queued.append((row.get("timestamp"), content))
            elif operation == "dequeue" and queued:
                queued.pop(0)
            elif operation == "remove":
                match = next((q for q in queued if q[1] == content), None)
                if match:
                    queued.remove(match)
                    ms = _stamp_of({"timestamp": match[0]}, start, end)
                    if ms is not None and _under(cwd, projects) and content.strip():
                        turns.append(_turn(ms, "prompt", "participant", content, queued=True))
            continue
        if row.get("type") not in ("user", "assistant") or row.get("isMeta") or row.get("isCompactSummary"):
            continue
        cwd = row.get("cwd") or cwd
        ms = _stamp_of(row, start, end)
        if ms is None or not _under(row.get("cwd"), projects):
            continue
        helper = bool(row.get("isSidechain"))
        meta.update(sessionId=str(row.get("sessionId", "")) + (f"/{row['agentId']}" if row.get("agentId") else ""))
        meta["helper"] = meta["helper"] or helper
        meta["version"] = str(row.get("version") or meta.get("version") or "")
        message = row.get("message") if isinstance(row.get("message"), dict) else {}
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        blocks = [b for b in blocks if isinstance(b, dict)]
        if row["type"] == "user":
            for block in blocks:
                call = calls.pop(block.get("tool_use_id"), None) if block.get("type") == "tool_result" else None
                if call:
                    result = block.get("content")
                    result = result if isinstance(result, str) else json.dumps(result)
                    call["rejected"] = bool(block.get("is_error")) and result.startswith(_REJECTED)
                    call["success"] = not block.get("is_error") and not call["rejected"]
                    call["durationMs"] = max(0, ms - call["ms"])
            text = "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
            if _INTERRUPTED.fullmatch(text.strip()):
                turns.append(_turn(ms, "interrupt", "agent" if helper else "participant"))
            elif text.strip():
                turns.append(_turn(ms, "prompt", "agent" if helper else "participant", text))
            continue
        key = message.get("id")
        info = dict(model=str(message.get("model", "")), reasoning=str(row.get("effort") or "unknown"))
        for block in blocks:
            if block.get("type") == "thinking":
                thought.add(key)  # retain only the client marker
            elif block.get("type") == "text" and str(block.get("text", "")).strip():
                turns.append(_turn(ms, "response", "assistant", str(block["text"]), thinking=key in thought, **info))
            elif block.get("type") == "tool_use":
                inputs = block.get("input") if isinstance(block.get("input"), dict) else {}
                files = sorted(
                    {v for k, v in inputs.items() if k in ("file_path", "path", "notebook_path") and isinstance(v, str)}
                )
                tool = str(block.get("name", ""))
                call = _turn(ms, "tool_call", "assistant", tool=tool, files=files, thinking=key in thought, **info)
                call["success"] = None  # until its result arrives; a cut-off call stays unknown
                calls[block.get("id")] = call
                turns.append(call)
    return meta, sorted(turns, key=lambda t: t["ms"])


def _codex(path, projects, start, end):
    rows = list(_lines(path))
    own = next(
        (r["payload"] for r in rows if r.get("type") == "session_meta" and isinstance(r.get("payload"), dict)), {}
    )
    first = own.get("subagent_history_start_ordinal") or 0  # a helper's log begins with its parent's history
    helper = bool(own.get("agent_nickname") or own.get("parent_thread_id"))
    meta = {"sessionId": str(own.get("id", "")), "helper": helper, "name": str(own.get("agent_nickname") or "")}
    meta["version"] = str(own.get("cli_version") or "")
    cwd, info, reasoned, turns, calls = own.get("cwd"), dict(model="", reasoning="unknown"), False, [], {}
    for index, row in enumerate(rows):
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if row.get("ordinal", index) < first:
            continue
        if row.get("type") == "turn_context":
            cwd = payload.get("cwd", cwd)
            info = dict(
                model=str(payload.get("model", info["model"])), reasoning=str(payload.get("effort") or "unknown")
            )
            continue
        ms = _stamp_of(row, start, end) if row.get("type") in ("response_item", "event_msg") else None
        if ms is None or not _under(cwd, projects):
            continue
        kind = payload.get("type")
        if row["type"] == "event_msg":
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if kind == "turn_aborted" and payload.get("reason") == "interrupted":
                turns.append(_turn(ms, "interrupt", "agent" if helper else "participant"))
            elif kind == "item_completed" and item.get("type") == "McpToolCall" and item.get("id") in calls:
                result = item.get("result") if isinstance(item.get("result"), dict) else {}
                call = calls.pop(item["id"])
                call["success"], call["durationMs"] = not result.get("isError"), max(0, ms - call["ms"])
            continue
        if kind == "reasoning":
            reasoned = True  # its content is encrypted or summarised; neither is exported
        elif kind == "message" and payload.get("role") in ("user", "assistant"):
            for block in payload.get("content") or []:
                text = block.get("text") if isinstance(block, dict) else None
                if not isinstance(text, str) or not text.strip() or _CONTEXT.fullmatch(text):
                    continue
                if payload["role"] == "user":
                    turns.append(_turn(ms, "prompt", "agent" if helper else "participant", text))
                else:
                    turns.append(_turn(ms, "response", "assistant", text, thinking=reasoned, **info))
                    reasoned = False
        elif kind in ("function_call", "custom_tool_call"):
            args = payload.get("input") or payload.get("arguments") or ""
            files = sorted(set(_PATCH_FILE.findall(args))) if isinstance(args, str) else []
            tool = str(payload.get("name", ""))
            call = _turn(ms, "tool_call", "assistant", tool=tool, files=files, thinking=reasoned, **info)
            call["success"] = None  # commands' exit codes are not matched to their calls yet
            calls[payload.get("call_id")] = call
            turns.append(call)
        elif kind == "agent_message":
            content = payload.get("content")
            blocks = [b for b in (content if isinstance(content, list) else [{"text": content}]) if isinstance(b, dict)]
            text = "\n".join(str(b["text"]) for b in blocks if b.get("text")) or None
            hidden = any(b.get("type") == "encrypted_content" or "encrypted_content" in b for b in blocks)
            turns.append(_turn(ms, "agent_message", "agent", text, encrypted=hidden, **info))
    return meta, turns


_PATTERNS = {"claude-code": ("*/*.jsonl", "*/*/subagents/*.jsonl"), "codex": ("*/*/*/rollout-*.jsonl",)}


def log_roots(home=None, extra=()):
    """Where agent logs are looked for: the default folders, the agents' own environment settings, then ``extra``.

    An extra folder may be an agent's home (holding projects/ or sessions/) or one of those folders itself.
    """
    if home is None:
        home = Path.home()
        claude = [home / ".claude", *[Path(v) for v in [os.environ.get("CLAUDE_CONFIG_DIR")] if v]]
        codex = [home / ".codex", *[Path(v) for v in [os.environ.get("CODEX_HOME")] if v]]
    else:  # an explicit home (tests, another account) is read alone
        claude, codex = [Path(home) / ".claude"], [Path(home) / ".codex"]
    extra = [Path(e).expanduser() for e in extra]
    roots = [("claude-code", b / "projects") for b in [*claude, *extra]]
    roots += [("codex", b / "sessions") for b in [*codex, *extra]]
    roots += [(agent, e) for e in extra for agent in _PATTERNS]
    seen, unique = set(), []
    for agent, root in roots:
        key = (agent, os.path.normpath(str(root.absolute())))
        if key not in seen:
            seen.add(key)
            unique.append((agent, root))
    return unique


def _logs(home, start, extra=()):
    seen = set()
    for agent, root in log_roots(home, extra):
        for pattern in _PATTERNS[agent]:
            for path in sorted(root.glob(pattern)) if root.is_dir() else []:
                # A log last written before the window opened cannot hold an entry inside it.
                if path.is_symlink() or not path.is_file() or path.stat().st_mtime * 1000 < start:
                    continue
                real = path.resolve()
                if real not in seen:
                    seen.add(real)
                    yield agent, path


def _collect(project_dir, start, end, home, extra=()):
    project = Path(project_dir).expanduser()
    projects = {os.path.normpath(str(project.absolute())), os.path.normpath(str(project.resolve()))}
    found = []
    for agent, path in _logs(home, start, extra):
        meta, turns = (_claude if agent == "claude-code" else _codex)(path, projects, start, end)
        if turns:
            stamps = [t["ms"] for t in turns]
            info = dict(agent=agent, path=str(path), agentSessionId=meta["sessionId"], helper=meta["helper"])
            info["version"] = meta.get("version", "")
            found.append((dict(info, name=meta["name"], first=min(stamps), last=max(stamps), turns=len(turns)), turns))
    return found


def _clock(ms, created):
    seconds = (ms - created) // 1000
    sign, seconds = ("-" if seconds < 0 else ""), abs(seconds)
    return f"{sign}{seconds // 60:02d}:{seconds % 60:02d}"


def _markdown(session, created, rows, policy, sessions):
    lines = [f"# {session.parent.name} / {session.name} · Agent conversations", ""]
    if policy == "metadata-only":
        lines += ["Content policy: metadata-only. Text is withheld; times, sizes, models and tools are kept.", ""]
    for row in rows:
        p, when = row["payload"], _clock(_ms(row["ts"]), created)
        label = LABELS[p["agent"]] + (f" helper {p.get('name', '')}".rstrip() if p["helper"] else "")
        suffix = f" (session {p['agentSessionId'][:8]})" if sessions > 1 else ""
        if p["kind"] == "session":
            lines += [f"## {when} · {label} session {p['agentSessionId'][:8]}", ""]
        elif p["kind"] == "tool_call":
            outcome = {False: " · failed", None: ""}.get(p.get("success"), "")
            outcome = " · stopped or refused by the participant" if p.get("rejected") else outcome
            lines += [
                f"- {when} · {p['tool']}" + (" · " + ", ".join(p["files"]) if p.get("files") else "") + outcome,
                "",
            ]
        elif p["kind"] == "interrupt":
            who = "Participant" if p["role"] == "participant" else f"Lead agent ({label})"
            lines += [f"- {when} · {who} interrupted the agent", ""]
        else:
            sent = " (sent while the agent was working)" if p.get("queued") else ""
            speaker = {
                "prompt": ("Participant" + sent) if p["role"] == "participant" else f"Lead agent to {label}",
                "response": label,
                "agent_message": f"{label}, message between agents",
            }[p["kind"]]
            lines += [f"## {when} · {speaker}{suffix}", ""]
            if p["kind"] == "response":
                reasoned = " The client logged a reasoning marker." if p["thinking"] == "present" else ""
                lines += [f"Model {p.get('model') or 'unknown'}, reasoning {p['reasoning']}.{reasoned}", ""]
            if "text" in p:
                lines += [p["text"], ""]
            elif p["chars"]:
                lines += [f"(Text withheld by the content policy: {p['chars']} characters.)", ""]
            if p.get("encrypted"):
                lines += [
                    "(Encrypted by the agent; not readable.)"
                    if not p["chars"]
                    else "(Part is encrypted by the agent.)",
                    "",
                ]
    return "\n".join(lines)


def _build(session_dir, project_dir, policy, home, logs=()):
    session = Path(session_dir).resolve()
    meta = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    created = int(meta["created_unix_ms"])
    ended = int(meta.get("ended_unix_ms") or time.time() * 1000)
    sidecar = session / "studygaze-study.json"
    plan = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
    policy = _policy(policy)
    found = _collect(project_dir, created, ended, home, logs)
    events = []
    for info, turns in found:
        events.append((info["first"], 0, info, _turn(info["first"], "session", "agent")))
        events.extend((turn["ms"], 1, info, turn) for turn in turns)
    events.sort(key=lambda e: (e[0], e[2]["agent"], e[2]["agentSessionId"], e[1]))  # stable: log order breaks ties
    kinds = {
        "response": "responses",
        "tool_call": "toolCalls",
        "agent_message": "agentMessages",
        "interrupt": "interrupts",
    }
    counts = dict(policy=policy, sessions=len(found), helpers=sum(i["helper"] for i, _ in found), encrypted=0)
    counts.update(prompts=0, agentPrompts=0, **{name: 0 for name in kinds.values()})
    counts.update(failedToolCalls=0, rejectedToolCalls=0, reasonedReplies=0)
    rows = []
    for seq, (ms, _, info, turn) in enumerate(events):
        payload = dict(agent=info["agent"], agentSessionId=info["agentSessionId"], helper=info["helper"])
        payload.update(role=turn["role"], kind=turn["kind"], chars=turn["chars"])
        if info["name"]:
            payload["name"] = info["name"]
        if turn["kind"] == "session" and info["version"]:
            payload["version"] = info["version"]  # a methods section must name the exact version
        if turn["kind"] in ("response", "tool_call"):
            payload.update(model=turn["model"], reasoning=turn["reasoning"])
            payload["thinking"] = "present" if turn["thinking"] else "absent"
            counts["reasonedReplies"] += turn["kind"] == "response" and turn["thinking"]
        if turn["kind"] == "tool_call":
            payload.update(tool=turn["tool"], success=turn["success"])
            if policy != "metadata-only":  # a file path is text the participant read: same policy as the text
                payload["files"] = [_text(path, policy) for path in turn["files"]]
            payload.update({k: turn[k] for k in ("durationMs",) if k in turn})
            if turn.get("rejected"):
                payload["rejected"] = True
            counts["rejectedToolCalls"] += bool(turn.get("rejected"))
            counts["failedToolCalls"] += turn["success"] is False and not turn.get("rejected")
        if turn.get("queued"):
            payload["queued"] = True
        if turn["kind"] == "prompt":
            counts["prompts" if turn["role"] == "participant" else "agentPrompts"] += 1
        if turn["encrypted"]:
            payload["encrypted"] = True
            counts["encrypted"] += 1
        text = _text(turn["text"], policy)
        if text is not None:
            payload["text"] = text
        if turn["kind"] in kinds:
            counts[kinds[turn["kind"]]] += 1
        participant, name = session.parent.name, session.name
        rows.append(
            dict(
                v=6,
                source=SOURCE,
                sessionId=f"{participant}-{name}",
                participantId=participant,
                condition=plan.get("condition") or "",
                taskId=plan.get("taskId") or "",
                seq=seq,
                ts=_iso(ms),
                type=TYPES[turn["kind"]],
                payload=payload,
            )
        )
    return rows, _markdown(session, created, rows, policy, len(found)), counts, [info["path"] for info, _ in found]


def _save(folder, name, data):
    temp = folder / f".{name}.tmp"
    if temp.is_symlink() or temp.exists():
        temp.unlink()
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as handle:
        handle.write(data.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, folder / name)  # replaces a link at the target itself, never what it points to


def write_session(session_dir, project_dir, policy="metadata-only", home=None, logs=(), keep_raw=False):
    """Write agent/transcripts.jsonl and agent/transcript.md for a session; returns counts. Reruns replace both.
    Without a log there is no transcript.md: the empty transcripts.jsonl says that one was looked for.

    ``keep_raw`` also copies each log that had entries in the window to agent/raw/, unfiltered and unredacted: only
    with the participant's consent. Claude Code deletes its own logs after 30 days by default.
    """
    rows, markdown, counts, paths = _build(session_dir, project_dir, policy, home, logs)
    folder = Path(session_dir).resolve() / "agent"
    if folder.is_symlink():
        raise ValueError("Refusing a linked agent folder")
    folder.mkdir(mode=0o700, exist_ok=True)
    _save(folder, "transcripts.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    if rows:
        _save(folder, "transcript.md", markdown)
    else:
        (folder / "transcript.md").unlink(missing_ok=True)
    if keep_raw and paths:
        raw = folder / "raw"
        if raw.is_symlink():
            raise ValueError("Refusing a linked raw log folder")
        raw.mkdir(mode=0o700, exist_ok=True)
        for index, path in enumerate(sorted(paths)):
            target = raw / f"{index:02d}-{Path(path).name}"
            shutil.copyfile(path, target, follow_symlinks=False)
            target.chmod(0o600)
        counts["rawLogs"] = len(paths)
    write_manifest(folder, agent_manifest(folder, policy))
    return counts


def transcript_rows(session_dir, start, end):
    """Timeline rows (unix_ms, "agent", kind, detail, "wall_clock"); the detail never carries conversation text.

    Only rows with this session's participant and session IDs are read, as in the other timeline readers; the condition
    and task may be corrected in studygaze-study.json after the import. Metadata-only imports use a small scalar
    allowlist; file paths, client IDs, free-form fields and nested values never leak into the timeline.
    """
    session = Path(session_dir)
    path = session / "agent" / "transcripts.jsonl"
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return
    try:
        content = read_manifest(path.parent)["content"]
    except (OSError, ValueError, KeyError, TypeError):
        content = "metadata-only"  # an unreadable manifest must not make the timeline less private
    participant, name = session.parent.name, session.name
    for row in _lines(path):
        try:
            if (
                row.get("v") != 6
                or row.get("source") != SOURCE
                or row.get("participantId") != participant
                or row.get("sessionId") != f"{participant}-{name}"
                or type(row.get("seq")) is not int
                or row["seq"] < 0
                or not isinstance(row.get("payload"), dict)
            ):
                continue
            ms, kind, payload = _ms(row["ts"]), row["type"], dict(row["payload"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if kind not in TYPES.values() or not start <= ms <= end:
            continue
        if content == "metadata-only":
            payload = _metadata_payload(payload)
        else:
            payload.pop("text", None)
        try:
            detail = json.dumps(payload, sort_keys=True)
        except (TypeError, ValueError):
            continue
        yield ms, "agent", kind, detail, "wall_clock"


def agent_warnings(session: Path) -> list[str]:
    """An import that found nothing, and replies that go against the reasoning setting of the session's condition.

    A log shows that the model reasoned, never that it couldn't: no warning doesn't prove that the setting was right.
    """
    meta = json.loads((session / "metadata.json").read_text())
    if not meta.get("agents_enabled") and not (session / "agent").exists():
        return []
    rows = transcript_rows(session, meta["created_unix_ms"], meta.get("ended_unix_ms", math.inf))
    turns = [json.loads(detail) for _, _, kind, detail, _ in rows if kind == "agent_turn"]
    if not turns:
        return [NOTHING]
    try:
        study = json.loads((session / "studygaze-study.json").read_text())
        condition = study["condition"]
        wanted = study["plan"]["agents"][condition]["reasoning"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    replies = [turn for turn in turns if turn.get("kind") == "response" and not turn.get("helper")]
    reasoned = sum(turn.get("thinking") == "present" for turn in replies)
    if wanted == "off" and reasoned:
        return [
            f"“{condition}” is without reasoning, but the agent reasoned before {reasoned} of {len(replies)} replies"
        ]
    if wanted == "on" and replies and not reasoned:
        return [f"“{condition}” is with reasoning, but the agent's log shows none before any of {len(replies)} replies"]
    return []


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session", type=Path)
    parser.add_argument("--project", type=Path, required=True, help="the folder the participant worked in")
    parser.add_argument("--policy", choices=POLICIES, default="metadata-only")
    parser.add_argument("--logs", action="append", default=[], help="another folder holding agent logs (repeatable)")
    parser.add_argument("--keep-raw", action="store_true", help="copy the raw logs into agent/raw/ (needs consent)")
    parser.add_argument("--dry-run", action="store_true", help="print counts and write nothing")
    args = parser.parse_args()
    try:
        if args.dry_run:
            counts = _build(args.session, args.project, args.policy, None, args.logs)[2]
        else:
            counts = write_session(args.session, args.project, args.policy, logs=args.logs, keep_raw=args.keep_raw)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    found = f"{counts['prompts']:,} prompts in {counts['sessions']:,} conversations"
    print(f"{found}; nothing saved" if args.dry_run else f"{found} saved in {args.session / 'agent'}")


if __name__ == "__main__":
    main()
