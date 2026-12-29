"""What each coding agent's telemetry means, as Study Events.

Every agent's records carry who the participant is: Claude Code, Codex and Gemini CLI send the account e-mail on
every record, Codex also the computer's name, Gemini CLI an installation ID, and Copilot CLI a pseudonymous user ID
and the repository's address. None of that is read here: each event keeps only the fields listed below, so a field
an agent adds in a later version is dropped until someone decides it belongs. Text the participant typed or read
(prompts, replies, tool arguments and output) is kept only under the 'redacted' or 'full' content policy, and only
if the agent was set to send it.

Sources, read 12-24: Claude Code's monitoring reference (code.claude.com/docs/en/monitoring-usage) and records from
Claude Code 2.1.357; Codex's events (codex-rs/otel/src/events/session_telemetry.rs, tool_result.rs) and records from
codex-cli 0.180.0; Gemini CLI's telemetry source, not yet checked against a real record; Copilot CLI 1.0.80's
spans (see copilot.py).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .copilot import prompt, reply
from .otlp import Record

POLICIES = ("metadata-only", "redacted", "full")
MAX_TEXT = 20_000
_WORD = re.compile(r"[A-Za-z0-9_.:@/+-]{1,64}")
_DIGITS = re.compile(r"[0-9]{1,16}")  # str.isdigit() also takes "²", which int() refuses
# Secrets masked under 'redacted' (StudyTrace's recorders.SECRET_PATTERNS, plus e-mail addresses). Each pattern can
# start only where its literal prefix or the start of a run is, so masking stays linear in the text's length.
_SECRETS = (
    # A private key, also one cut off before its END line by the agent or by MAX_TEXT.
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|[\s\S]*)"),
        "[redacted private key]",
    ),
    (re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{20,}"), "[redacted secret]"),  # OpenAI, Anthropic
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"), "[redacted secret]"),  # Stripe
    (
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}"
            r"|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,})"
        ),
        "[redacted secret]",
    ),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[redacted secret]"),  # Slack
    (re.compile(r"\b(?:AIza[0-9A-Za-z_-]{30,}|ya29\.[0-9A-Za-z_-]{20,})"), "[redacted secret]"),  # Google
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[redacted token]"),  # a JWT
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*"), "Bearer [redacted secret]"),
    (  # Basic only in a header, since "Basic configuration" is English
        re.compile(r"(?i)(\bauthorization[\"']?\s*[:=]\s*[\"']?basic\s+)[A-Za-z0-9+/]{8,}=*"),
        r"\1[redacted secret]",
    ),
    (re.compile(r"(?i)(\baws_secret_access_key\s*[:=]\s*['\"]?)([A-Za-z0-9/+=]{32,})"), r"\1[redacted secret]"),
    (
        re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:)([^/\s@]+)(@)"),
        r"\1[redacted secret]\3",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@"
            r"(?:[A-Za-z0-9.-]+\.[A-Za-z]{2,}|[A-Za-z][A-Za-z0-9-]*\.[A-Za-z0-9.-]*\Z)"
        ),
        "[redacted e-mail]",
    ),  # also one cut off at the end of the text (alice@example.), but not react@18.2.0
)
_MARGIN = 8_192  # text past MAX_TEXT masked with the rest, so a secret across the cut is masked before it is cut
# What the agents put in place of text they were not set to send.
_PLACEHOLDERS = {"<REDACTED>", "[REDACTED]", ""}


@dataclass
class Event:
    """One Study Event before it is numbered: its type, payload, time and the agent session it belongs to."""

    type: str
    payload: dict
    unix_ms: int
    agent_session: str


@dataclass
class State:
    """What an adapter remembers between records: the agent sessions it has announced and Codex's own ones."""

    announced: set = field(default_factory=set)
    codex_main: set = field(default_factory=set)
    codex_started: dict = field(default_factory=dict)  # a Codex conversation's settings, until it is prompted
    unknown: dict = field(default_factory=dict)  # event names no adapter knows, counted: a sign an agent changed


def key(agent_session: str) -> str:
    """An agent's own session ID, hashed: enough to tell sessions apart, and never written as it was sent."""
    return hashlib.sha256(agent_session.encode("utf-8", "replace")).hexdigest()[:20]


def mask(text: str) -> str:
    for pattern, label in _SECRETS:
        text = pattern.sub(label, text)
    return text


def text(raw, policy: str) -> str | None:
    """Participant text as the policy allows: none, masked or as sent, at most MAX_TEXT characters. Placeholders
    count as no text. A lone surrogate (an emoji the agent cut in half) becomes '?', so the row can be saved."""
    if policy == "metadata-only" or not isinstance(raw, str) or raw in _PLACEHOLDERS:
        return None
    if policy == "redacted":
        raw = mask(raw[: MAX_TEXT + _MARGIN])
    return raw[:MAX_TEXT].encode("utf-8", "replace").decode("utf-8")


def word(raw) -> str | None:
    """A single short word such as a tool or model name; anything else is dropped."""
    return raw if isinstance(raw, str) and _WORD.fullmatch(raw) else None


def count(raw) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw <= 2**53 - 1 else None
    if isinstance(raw, float) and raw.is_integer():
        return count(int(raw))
    if isinstance(raw, str) and _DIGITS.fullmatch(raw.strip()):
        return count(int(raw.strip()))
    return None


def number(raw) -> float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if 0 <= raw < 1e15 else None
    if isinstance(raw, str):
        try:
            return number(float(raw))
        except ValueError:
            return None
    return None


def flag(raw) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if raw in ("true", "false"):
        return raw == "true"
    return None


def _put(payload: dict, **fields) -> dict:
    """Add the fields that have a value; a missing or malformed one is left out rather than guessed."""
    payload.update({k: v for k, v in fields.items() if v is not None})
    return payload


def agent_of(record: Record) -> str | None:
    service = record.resource.get("service.name")
    if service == "claude-code" or record.name.startswith("claude_code."):
        return "claude-code"
    if (isinstance(service, str) and service.startswith("codex")) or record.name.startswith("codex."):
        return "codex"
    if service == "gemini-cli" or record.name.startswith("gemini_cli."):
        return "gemini-cli"
    if record.name.startswith("copilot."):  # made by copilot.py from Copilot CLI's spans
        return "copilot"
    return None


# --- Claude Code ---------------------------------------------------------------------------------------------------

_CLAUDE_MAIN = ("sdk", "repl_main_thread")  # the participant's own conversation, interactive or with -p
# Read and left out on purpose: set-up and housekeeping, or text the policy decides on elsewhere.
_CLAUDE_IGNORED = frozenset(
    {
        "mcp_server_connection", "plugin_loaded", "plugin_installed", "managed_settings_resolved", "hook_registered",
        "hook_execution_start", "hook_execution_complete", "hook_plugin_metrics", "skill_activated", "at_mention",
        "auth", "internal_error", "feedback_survey", "retention_sweep", "api_request_body", "api_response_body",
        "safety_event", "api_retries_exhausted", "system_prompt", "assistant_response",
    }
)  # fmt: skip


def _claude(record: Record, policy: str, state: State) -> list[Event]:
    a, name = record.attrs, record.name.removeprefix("claude_code.")
    session = a.get("session.id")
    if not isinstance(session, str) or not session or record.unix_ms is None:
        return []
    session, out = key(session), []

    def emit(kind: str, payload: dict) -> None:
        out.append(Event(kind, payload, record.unix_ms, session))

    if session not in state.announced:
        state.announced.add(session)
        emit(
            "agent_session_meta",
            _put(
                {"kind": "session"},
                version=word(record.resource.get("service.version")),
                terminal=word(a.get("terminal.type")),
            ),
        )
    helper = isinstance(a.get("agent_id"), str) and bool(a["agent_id"])
    source = a.get("query_source") if isinstance(a.get("query_source"), str) else ""
    main = source.startswith(_CLAUDE_MAIN)
    # A model call that is not the participant's conversation: a subagent, the session title, a quota check.
    helper_call = helper or bool(source and not main)

    if name == "user_prompt":
        payload = _put({"kind": "prompt", "role": "participant"}, chars=count(a.get("prompt_length")))
        if a.get("delivery.mode") == "mid_turn":
            payload["queued"] = True  # sent while the agent was working
        if a.get("command_source") == "builtin":
            _put(payload, command=word(a.get("command_name")))
        _put(payload, text=text(a.get("prompt"), policy))
        emit("agent_turn", payload)
    elif name == "assistant_response" and (main or helper):
        payload = _put({"kind": "response", "role": "assistant"}, chars=count(a.get("response_length")))
        _put(payload, model=word(a.get("model")), text=text(a.get("response"), policy))
        if helper:
            payload["helper"] = True
        emit("agent_turn", payload)
    elif name == "tool_decision":
        payload = _put(
            {"kind": "decision"},
            tool=word(a.get("tool_name")),
            decision=word(a.get("decision")),
            decidedBy=word(a.get("source")),
            permissionMode=word(a.get("permission_mode")),
            toolSource=word(a.get("tool_source")),
            classifier=word(a.get("classifier_verdict")),
        )
        if helper:
            payload["helper"] = True
        emit("tool_decision", payload)
    elif name == "tool_result":
        payload = _put(
            {"kind": "tool_call"},
            tool=word(a.get("tool_name")),
            success=flag(a.get("success")),
            durationMs=count(a.get("duration_ms")),
            inputBytes=count(a.get("tool_input_size_bytes")),
            outputBytes=count(a.get("tool_result_size_bytes")),
            errorType=word(a.get("error_type")),
            decidedBy=word(a.get("decision_source")),
        )
        _put(payload, arguments=text(a.get("tool_input"), policy))
        if helper:
            payload["helper"] = True
        emit("tool_call", payload)
    elif name == "api_request":
        status = a.get("request_status")
        payload = _put(
            {"kind": "request"},
            model=word(a.get("model")),
            purpose=word(source),
            inputTokens=count(a.get("input_tokens")),
            outputTokens=count(a.get("output_tokens")),
            cacheReadTokens=count(a.get("cache_read_tokens")),
            cacheWriteTokens=count(a.get("cache_creation_tokens")),
            costUsd=number(a.get("cost_usd")),
            durationMs=count(a.get("duration_ms")),
            firstTokenMs=count(a.get("ttft_ms")),
            effort=word(a.get("effort")),
            speed=word(a.get("speed")),
            status=word(status),
        )
        if helper_call:
            payload["helper"] = True
        emit("agent_api_request", payload)
        if status == "cancelled" and main and not helper:
            emit("agent_turn", {"kind": "interrupt", "role": "participant"})
    elif name == "api_error":
        payload = _put(
            {"kind": "request", "failed": True},
            model=word(a.get("model")),
            purpose=word(source),
            statusCode=count(a.get("status_code")),
            attempts=count(a.get("attempt")),
            durationMs=count(a.get("duration_ms")),
        )
        if helper_call:
            payload["helper"] = True
        emit("agent_api_request", payload)
    elif name == "api_refusal":
        payload = _put(
            {"kind": "request", "refused": True},
            model=word(a.get("model")),
            purpose=word(source),
            category=word(a.get("category")),
            attempts=count(a.get("attempt")),
        )
        if helper_call:
            payload["helper"] = True
        emit("agent_api_request", payload)
    elif name == "permission_mode_changed":
        emit(
            "agent_mode_change",
            _put(
                {"kind": "mode"},
                before=word(a.get("from_mode")),
                after=word(a.get("to_mode")),
                trigger=word(a.get("trigger")),
            ),
        )
    elif name == "compaction":
        emit(
            "agent_compaction",
            _put(
                {"kind": "compaction"},
                trigger=word(a.get("trigger")),
                success=flag(a.get("success")),
                durationMs=count(a.get("duration_ms")),
                tokensBefore=count(a.get("pre_tokens")),
                tokensAfter=count(a.get("post_tokens")),
            ),
        )
    elif name == "subagent_completed":
        built_in = flag(a.get("is_built_in"))
        emit(
            "agent_helper_done",
            _put(
                {"kind": "helper"},
                helperType=word(a.get("agent_type")) if built_in else "custom",
                durationMs=count(a.get("duration_ms")),
                toolUses=count(a.get("total_tool_uses")),
                model=word(a.get("final_model") or a.get("model")),
            ),
        )
    elif name not in _CLAUDE_IGNORED:  # assistant_response lands here only from a helper call such as a title
        state.unknown[record.name] = state.unknown.get(record.name, 0) + 1
    return out


# --- Codex ---------------------------------------------------------------------------------------------------------


def _codex(record: Record, policy: str, state: State) -> list[Event]:
    a, name = record.attrs, record.name.removeprefix("codex.")
    conversation = a.get("conversation.id")
    if not isinstance(conversation, str) or not conversation or record.unix_ms is None:
        return []
    conversation, out = key(conversation), []

    def emit(kind: str, payload: dict) -> None:
        out.append(Event(kind, payload, record.unix_ms, conversation))

    if name == "conversation_starts":
        # Its automatic reviewer starts a conversation too, so a start alone does not make it the participant's.
        state.codex_started[conversation] = _put(
            {"kind": "session"},
            version=word(a.get("app.version") or record.resource.get("service.version")),
            model=word(a.get("model")),
            reasoning=word(a.get("reasoning_effort")),
            approvalPolicy=word(a.get("approval_policy")),
            sandbox=word(a.get("sandbox_policy")),
            client=word(a.get("originator")),
        )
        return out
    if name == "user_prompt":
        # The conversation the participant prompts is theirs, also when it started before the recorder did.
        state.codex_main.add(conversation)
        if conversation not in state.announced:
            state.announced.add(conversation)
            started = state.codex_started.pop(conversation, None)
            emit(
                "agent_session_meta",
                started or _put({"kind": "session"}, version=word(a.get("app.version")), model=word(a.get("model"))),
            )
        payload = _put({"kind": "prompt", "role": "participant"}, chars=count(a.get("prompt_length")))
        emit("agent_turn", _put(payload, text=text(a.get("prompt"), policy)))
        return out
    # Helpers, such as the automatic reviewer, are conversations the participant never prompts. A subagent's records
    # also name it below the main agent's path, /root (codex-rs/protocol/src/agent_path.rs).
    agent_path = a.get("agent_name")
    helper = conversation not in state.codex_main or (isinstance(agent_path, str) and agent_path.startswith("/root/"))
    # In code mode the model runs a script (the exec tool) that calls other tools; Codex names those calls
    # "exec-<uuid>" (codex-rs/core/src/tools/code_mode/delegate.rs). Both the script and its calls are reported.
    call_id = a.get("call_id")
    nested = isinstance(call_id, str) and call_id.startswith("exec-")

    def mark(payload: dict) -> dict:
        if helper:
            payload["helper"] = True
        if nested:
            payload["nested"] = True
        return payload

    if name == "tool_decision":
        payload = _put(
            {"kind": "decision"},
            tool=word(a.get("tool_name")),
            decision=word(a.get("decision")),
            decidedBy=word(a.get("source")),  # Config, User or AutomatedReviewer
        )
        emit("tool_decision", mark(payload))
    elif name == "tool_result":
        payload = _put(
            {"kind": "tool_call"},
            tool=word(a.get("tool_name")),
            success=flag(a.get("success")),
            durationMs=count(a.get("duration_ms")),
            outputTruncated=flag(a.get("output_truncated")),
        )
        # Codex sends a call's arguments and the start of its output whatever its own prompt setting says.
        _put(payload, arguments=text(a.get("arguments"), policy), output=text(a.get("output"), policy))
        emit("tool_call", mark(payload))
    elif name == "sse_event" and a.get("event.kind") == "response.completed":
        payload = _put(
            {"kind": "request"},
            model=word(a.get("model")),
            inputTokens=count(a.get("input_token_count")),
            outputTokens=count(a.get("output_token_count")),
            cacheReadTokens=count(a.get("cached_token_count")),
            cacheWriteTokens=count(a.get("cache_write_token_count")),
            reasoningTokens=count(a.get("reasoning_token_count")),
            firstTokenMs=count(a.get("ttft_ms")),
            effort=word(a.get("model_reasoning_effort")),
        )
        if a.get("error.message"):
            payload["failed"] = True
        emit("agent_api_request", mark(payload))
    elif name == "agent_response":
        # The final answer of a turn (codex-rs/otel/src/agent_response.rs); not sent by codex-cli 0.180.0 in our runs.
        payload = _put(
            {"kind": "response", "role": "assistant"},
            chars=count(a.get("response_length")),
            text=text(a.get("response"), policy),
        )
        if helper or a.get("agent.type") == "subagent":
            payload["helper"] = True
        emit("agent_turn", payload)
    elif name == "turn_cost" and not helper:
        interrupted = flag(a.get("turn.interrupted"))
        emit(
            "agent_turn_end",
            _put({"kind": "turn_end"}, costUsd=number(a.get("usage.estimated_usd")), interrupted=interrupted),
        )
        if interrupted:
            emit("agent_turn", {"kind": "interrupt", "role": "participant"})
    elif name not in (
        "api_request",
        "startup_phase",
        "websocket_connect",
        "websocket_request",
        "sse_event",
        "turn_ttft",
    ):
        state.unknown[record.name] = state.unknown.get(record.name, 0) + 1
    return out


# --- Gemini CLI ----------------------------------------------------------------------------------------------------
# From its source (packages/core/src/telemetry: types.ts, loggers.ts, llmRole.ts, telemetryAttributes.ts, read on
# 2026-12-24); not yet checked against a running Gemini CLI. Its resource's service.version is Node's, so no agent
# version is kept. Every API event comes twice, the second as gen_ai.client.inference.operation.details.

_GEMINI_IGNORED = frozenset(
    {
        "api_request", "gen_ai.client.inference.operation.details", "startup_stats", "keychain.availability",
        "token_storage.initialization", "ide_connection", "flash_fallback", "ripgrep_fallback",
    }
)  # fmt: skip


def _gemini(record: Record, policy: str, state: State) -> list[Event]:
    a, name = record.attrs, record.name.removeprefix("gemini_cli.")
    session = a.get("session.id") or record.resource.get("session.id")
    if not isinstance(session, str) or not session or record.unix_ms is None:
        return []
    session, out = key(session), []

    def emit(kind: str, payload: dict) -> None:
        out.append(Event(kind, payload, record.unix_ms, session))

    if session not in state.announced:
        state.announced.add(session)
        meta = _put({"kind": "session"}, interactive=flag(a.get("interactive")))
        if name == "config":
            _put(
                meta,
                model=word(a.get("model")),
                approvalPolicy=word(a.get("approval_mode")),
                sandbox=flag(a.get("sandbox_enabled")),
            )
        emit("agent_session_meta", meta)
    # LlmRole: main, subagent, or utility_* (compressor, router, loop detector, next speaker, ...).
    role = a.get("role") if isinstance(a.get("role"), str) else ""
    helper = bool(role) and role != "main"

    def request(payload: dict) -> dict:
        _put(payload, purpose=word(role) if role else None)
        if helper:
            payload["helper"] = True
        return payload

    if name == "user_prompt":
        payload = _put({"kind": "prompt", "role": "participant"}, chars=count(a.get("prompt_length")))
        emit("agent_turn", _put(payload, text=text(a.get("prompt"), policy)))
    elif name == "tool_call":
        tool = word(a.get("function_name"))
        decision = word(a.get("decision"))  # accept, reject, modify, auto_accept; absent when nobody was asked
        if decision:
            emit("tool_decision", _put({"kind": "decision"}, tool=tool, decision=decision))
        payload = _put(
            {"kind": "tool_call"},
            tool=tool,
            success=flag(a.get("success")),
            durationMs=count(a.get("duration_ms")),
            errorType=word(a.get("error_type")),
            toolSource=word(a.get("tool_type")),
        )
        emit("tool_call", _put(payload, arguments=text(a.get("function_args"), policy)))
    elif name == "api_response":
        payload = _put(
            {"kind": "request"},
            model=word(a.get("model")),
            inputTokens=count(a.get("input_token_count")),
            outputTokens=count(a.get("output_token_count")),
            cacheReadTokens=count(a.get("cached_content_token_count")),
            reasoningTokens=count(a.get("thoughts_token_count")),
            durationMs=count(a.get("duration_ms")),
            statusCode=count(a.get("status_code")),
        )
        emit("agent_api_request", request(payload))
        # Gemini CLI has no response event: the reply is response_text here, sent only when prompts are logged, so
        # under metadata-only its replies are counted by these requests and not as turns.
        reply = a.get("response_text")
        if not helper and isinstance(reply, str) and reply:
            turn = {"kind": "response", "role": "assistant", "chars": len(reply)}
            emit("agent_turn", _put(turn, model=payload.get("model"), text=text(reply, policy)))
    elif name == "api_error":
        payload = _put(
            {"kind": "request", "failed": True},
            model=word(a.get("model") or a.get("model_name")),
            statusCode=count(a.get("status_code")),
            durationMs=count(a.get("duration_ms")),
            errorType=word(a.get("error.type")),
        )
        emit("agent_api_request", request(payload))
    elif name == "chat_compression":
        emit(
            "agent_compaction",
            _put(
                {"kind": "compaction"},
                tokensBefore=count(a.get("tokens_before")),
                tokensAfter=count(a.get("tokens_after")),
            ),
        )
    elif name != "config" and name not in _GEMINI_IGNORED:
        state.unknown[record.name] = state.unknown.get(record.name, 0) + 1
    return out


# --- GitHub Copilot CLI --------------------------------------------------------------------------------------------
# Records made by copilot.py from the spans in Copilot CLI's telemetry file, checked against Copilot CLI 1.0.80 with
# -p and over its Agent Client Protocol (approvals, a refusal, an interrupt, a subagent) on 2026-12-24.

_INTERRUPTS = ("user_initiated", "user_abort")  # the other abort reasons: remote_command, autopilot_credit_limit


def _seconds_ms(raw) -> int | None:
    seconds = number(raw)
    return round(seconds * 1000) if seconds is not None else None


def _credits(raw) -> float | None:
    """Copilot's AI credits, which it bills by, from nano_aiu (10⁻⁹ credits)."""
    nano = number(raw)
    return round(nano / 1e9, 6) if nano is not None else None


def _copilot(record: Record, policy: str, state: State) -> list[Event]:
    a, name = record.attrs, record.name.removeprefix("copilot.")
    conversation = a.get("gen_ai.conversation.id")
    if not isinstance(conversation, str) or not conversation or record.unix_ms is None:
        return []
    session, out = key(conversation), []

    def emit(kind: str, payload: dict) -> None:
        out.append(Event(kind, payload, record.unix_ms, session))

    if session not in state.announced:
        state.announced.add(session)
        version = record.resource.get("service.version") or a.get("gen_ai.agent.version")
        emit("agent_session_meta", _put({"kind": "session"}, version=word(version)))
    helper = a.get("studyagent.helper") is True

    def mark(payload: dict) -> dict:
        if helper:
            payload["helper"] = True
        return payload

    if name == "user_message":
        payload = {"kind": "prompt", "role": "participant"}
        source = a.get("github.copilot.user.message.source")
        if source != "user":
            _put(payload, source=word(source))  # not typed by the participant, such as an autopilot continuation
        _put(payload, mode=word(a.get("github.copilot.user.message.agent_mode")))
        back = a.get("studyagent.prompt_back")
        said = prompt(a.get("gen_ai.input.messages"), back if type(back) is int else 1)  # only if text was sent
        if said is not None:
            _put(payload, chars=len(said), text=text(said, policy))
        emit("agent_turn", payload)
    elif name == "chat":
        payload = _put(
            {"kind": "request"},
            model=word(a.get("gen_ai.response.model") or a.get("gen_ai.request.model")),
            inputTokens=count(a.get("gen_ai.usage.input_tokens")),
            outputTokens=count(a.get("gen_ai.usage.output_tokens")),
            cacheReadTokens=count(a.get("gen_ai.usage.cache_read.input_tokens")),
            cacheWriteTokens=count(a.get("gen_ai.usage.cache_creation.input_tokens")),
            reasoningTokens=count(a.get("gen_ai.usage.reasoning.output_tokens")),
            durationMs=count(a.get("studyagent.duration_ms")),
            firstTokenMs=_seconds_ms(a.get("gen_ai.response.time_to_first_chunk")),
            aiCredits=_credits(a.get("github.copilot.nano_aiu")),
            initiator=word(a.get("github.copilot.initiator")),
        )
        if a.get("studyagent.failed"):
            _put(payload, failed=True, errorType=word(a.get("error.type")))
        emit("agent_api_request", mark(payload))
        said = reply(a.get("gen_ai.output.messages"))
        if said and not helper:
            turn = {"kind": "response", "role": "assistant", "chars": len(said)}
            emit("agent_turn", _put(turn, model=payload.get("model"), text=text(said, policy)))
    elif name == "execute_tool":
        payload = _put(
            {"kind": "tool_call"},
            tool=word(a.get("gen_ai.tool.name")),
            success=not a.get("studyagent.failed"),  # a shell command that exits non-zero is a call that worked
            durationMs=count(a.get("studyagent.duration_ms")),
            errorType=word(a.get("error.type")),
        )
        args, output = a.get("gen_ai.tool.call.arguments"), a.get("gen_ai.tool.call.result")
        _put(payload, arguments=text(args, policy), output=text(output, policy))
        emit("tool_call", mark(payload))
    elif name == "permission":
        # Only when someone was asked: a tool allowed by --allow-tool or --allow-all-tools has no permission span.
        payload = _put(
            {"kind": "decision"},
            tool=word(a.get("github.copilot.permission.tool_name") or a.get("studyagent.tool")),
            decision=word(a.get("github.copilot.permission.result")),  # approved, denied-interactively-by-user, ...
            permissionKind=word(a.get("github.copilot.permission.kind")),  # shell, write, read, url, mcp
        )
        emit("tool_decision", mark(payload))
    elif name == "abort" and not helper:
        reason = a.get("github.copilot.abort_reason")
        role = "participant" if reason in _INTERRUPTS or reason is None else "system"
        emit("agent_turn", _put({"kind": "interrupt", "role": role}, reason=word(reason)))
    elif name == "compaction":
        payload = _put(
            {"kind": "compaction"},
            success=flag(a.get("github.copilot.success")),
            tokensBefore=count(a.get("github.copilot.pre_tokens")),
            tokensAfter=count(a.get("github.copilot.post_tokens")),
        )
        if a.get("studyagent.truncation"):
            payload["truncated"] = True  # old messages dropped, not summarised
        emit("agent_compaction", mark(payload))
    elif name == "turn_end":
        payload = _put({"kind": "turn_end"}, aiCredits=_credits(a.get("github.copilot.nano_aiu")))
        emit("agent_turn_end", _put(payload, interrupted=flag(a.get("studyagent.interrupted"))))
    elif name != "abort":
        state.unknown[record.name] = state.unknown.get(record.name, 0) + 1
    return out


ADAPTERS = {"claude-code": _claude, "codex": _codex, "gemini-cli": _gemini, "copilot": _copilot}


def translate(record: Record, policy: str, state: State) -> list[Event]:
    """The Study Events one telemetry record stands for, each payload tagged with its agent."""
    agent = agent_of(record)
    if agent is None:
        state.unknown[record.name] = state.unknown.get(record.name, 0) + 1
        return []
    events = ADAPTERS[agent](record, policy, state)
    for event in events:
        event.payload = {"agent": agent, **event.payload}
    return events
