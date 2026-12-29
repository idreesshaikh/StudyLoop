"""Which AI a participant used in a session, from every recorder that could have seen it. It only reads the session
folder, and it returns times, counts, tool names, versions and models, never a word of a conversation.

Studies that compare work with and without AI lose sessions to broken rules: AI was used in 3 of 54 labelled
recordings where it was not allowed, and left unused in 16% of those where it was (Becker et al., 2025,
arXiv:2507.09089); 5 of 49 participants were left out of another study for such reasons (Mousavi et al., 2026,
arXiv:2607.11348). What is not recorded here can still have happened: ``watched`` says who was looking.
"""

import json
from pathlib import Path

from .agent_transcripts import LABELS, transcript_rows
from .ide_plugins import ide_rows
from .recorders import recorder_rows
from .suggestions import read as read_suggestions

AGENTS = {**LABELS, "gemini-cli": "Gemini CLI", "copilot": "GitHub Copilot CLI"}
SITES = {"claude": "claude.ai", "chatgpt": "chatgpt.com"}


def _payload(detail: str) -> dict:
    try:
        value = json.loads(detail or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def planned(study: dict) -> dict:
    """What the session's protocol says about AI in its condition: whether it was ``allowed`` (None: not stated), the
    ``model`` it asked for, and the ``strategy`` for sessions that broke the rule."""

    def record(value) -> dict:
        return value if isinstance(value, dict) else {}

    plan, condition = record(study.get("plan")), str(study.get("condition") or "")
    access = record(plan.get("aiAccess"))
    allowed = record(record(access.get("conditions")).get(condition)).get("aiAllowed")
    without = plan.get("controlConditions")  # StudyLoop's name for the conditions without AI
    if allowed is None and isinstance(without, list) and without and condition:
        allowed = condition not in without
    model = record(record(plan.get("agents")).get(condition)).get("model")
    strategy = access.get("deviationStrategy")
    return {
        "allowed": allowed if isinstance(allowed, bool) else None,
        "model": model if isinstance(model, str) and model else None,
        "strategy": strategy if isinstance(strategy, str) else None,
    }


def _words(values) -> list[str]:
    """The distinct names. Claude Code writes ``<synthetic>`` where no model answered."""
    return sorted({v for v in values if isinstance(v, str) and v and v != "unknown" and not v.startswith("<")})


def _is_prompt(kind: str, payload: dict) -> bool:
    """A prompt the participant sent: not a lead agent's to its helper, and not the Esc that stopped a reply."""
    interrupt = "interrupt" in (payload.get("event"), payload.get("kind"))
    return kind == "agent_turn" and payload.get("role") == "participant" and not interrupt


def _agents(session: Path, start: float, end: float) -> tuple[list[dict], bool]:
    """What the coding agents did. The imported logs and live telemetry can both see the same prompt, so an agent's
    numbers come from the one that saw most of it, and nothing is counted twice."""
    seen: dict[tuple[str, str], dict] = {}
    sources = (("log", transcript_rows), ("telemetry", recorder_rows))
    for source, rows in sources:
        for ms, _, kind, detail, _ in rows(session, start, end):
            if kind not in ("agent_turn", "tool_call", "agent_session_meta"):
                continue
            payload = _payload(detail)
            name = payload.get("agent") if isinstance(payload.get("agent"), str) else ""
            mine = seen.setdefault((name, source), {"prompts": [], "tools": [], "models": [], "versions": []})
            if _is_prompt(kind, payload):
                mine["prompts"].append(ms)
            elif kind == "tool_call":
                mine["tools"].append(ms)
            mine["models"].append(payload.get("model"))
            if kind == "agent_session_meta":
                mine["versions"].append(payload.get("version"))
    order = [source for source, _ in sources]
    best = []
    for name in sorted({name for name, _ in seen}):
        both = sorted(
            (key for key in seen if key[0] == name),
            key=lambda key: (-len(seen[key]["prompts"]), -len(seen[key]["tools"]), order.index(key[1])),
        )
        best.append(
            {
                "tool": AGENTS.get(name, name or "Coding agent"),
                "models": _words(model for key in both for model in seen[key]["models"]),
                "versions": _words(version for key in both for version in seen[key]["versions"]),
                "prompts": seen[both[0]]["prompts"],
                "tools": seen[both[0]]["tools"],
            }
        )
    return best, bool(seen)


def _browser(session: Path, start: float, end: float) -> dict[str, list[int]]:
    from .timeline import _browser_rows  # imported here, as the timeline imports the adapters used above

    prompts: dict[str, list[int]] = {}
    for ms, _, kind, detail, _ in _browser_rows(session / "browser" / "events.jsonl"):
        chat = _payload(detail) if kind == "chat" and start <= ms <= end else {}
        # History already on the page, or a later change to a message, is not a new prompt.
        if chat.get("role") == "user" and not chat.get("earlier") and not chat.get("revision"):
            site = str(chat.get("site") or "")
            prompts.setdefault(SITES.get(site, site or "AI chat page"), []).append(ms)
    return prompts


def _accepted(session: Path, start: float, end: float) -> list[int]:
    """When an inline suggestion was accepted: in IntelliJ by the bridge, in VS Code by StudyCode."""
    times = [e["unix_ms"] for e in read_suggestions(session / "suggestions.jsonl") if e.get("event") == "insert"]
    for ms, _, kind, detail, _ in ide_rows(session, start, end):
        if kind == "ai_suggestion" and _payload(detail).get("action") == "accepted":
            times.append(ms)
    return sorted(ms for ms in times if start <= ms <= end)


def prompts_sent(ai: dict) -> int | None:
    """How many prompts ``ai_use`` found, or None where no recorder could have seen one."""
    return sum(tool["prompts"] for tool in ai["used"]) if {"browser", "agents"} & set(ai["watched"]) else None


def ai_use(session: Path, start: float, end: float) -> dict:
    """``used``: each tool with its models, versions and number of prompts. ``watched``: what could have seen AI use."""
    session = Path(session)
    agents, agent_seen = _agents(session, start, end)
    chats = _browser(session, start, end)
    accepted = _accepted(session, start, end)
    agents = [agent for agent in agents if agent["prompts"] or agent["tools"]]
    used = [{**agent, "prompts": len(agent["prompts"]), "tools": len(agent["tools"])} for agent in agents]
    used += [{"tool": site, "models": [], "versions": [], "prompts": len(ms), "tools": 0} for site, ms in chats.items()]
    editor = any((session / name).is_file() for name in ("suggestions.jsonl", "vscode/events.jsonl"))
    watched = {
        "browser": (session / "browser" / "events.jsonl").is_file(),
        "agents": agent_seen or (session / "agent").is_dir(),
        "suggestions": editor,
    }
    return {
        "used": sorted(used, key=lambda tool: (-tool["prompts"], tool["tool"])),
        "watched": [name for name, was in watched.items() if was],
        "prompts": sorted(
            [ms for agent in agents for ms in agent["prompts"]] + [ms for at in chats.values() for ms in at]
        ),
        "tools": sorted(ms for agent in agents for ms in agent["tools"]),
        "accepted": accepted,
    }
