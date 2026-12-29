"""Real telemetry (Claude Code 2.1.357, codex-cli 0.180.0, identities replaced) and hand-made records."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from studyagent.agents import MAX_TEXT, State, count, mask, text, translate
from studyagent.otlp import Record, records, value

FIXTURES = Path(__file__).with_name("fixtures")
IDENTITY = ("example.org", "00000000-0000-4000-8000", "user_0000", "lab-computer", "0" * 64)


def _events(name: str, policy: str = "metadata-only", state: State | None = None):
    state = state or State()
    bodies = json.loads((FIXTURES / f"{name}.json").read_text())
    return [e for body in bodies for r in records(body) for e in translate(r, policy, state)], state


def _no_identity(events) -> None:
    text = json.dumps([e.payload for e in events]) + "".join(e.agent_session for e in events)
    assert not [mark for mark in IDENTITY if mark in text]


def test_otlp_values_follow_the_json_encoding():
    assert value({"intValue": "63"}) == 63  # int64 arrives as a string
    assert value({"doubleValue": "NaN"}) is None
    assert value({"doubleValue": 0.5}) == 0.5
    assert value({"boolValue": True}) is True
    assert value({"arrayValue": {"values": [{"stringValue": "a"}, {"intValue": 2}]}}) == ["a", 2]
    assert value({"kvlistValue": {"values": [{"key": "k", "value": {"stringValue": "v"}}]}}) == {"k": "v"}
    assert value({"bytesValue": "aGk="}) == b"hi"
    assert value({"stringValue": 5}) is None and value("x") is None


def test_records_skip_what_is_malformed_and_read_codex_time_from_its_attribute():
    body = {
        "resourceLogs": [
            None,
            {
                "scopeLogs": [
                    {
                        "logRecords": [
                            {"timeUnixNano": "0", "attributes": []},  # no name: skipped
                            {
                                "timeUnixNano": "0",
                                "observedTimeUnixNano": "1798067697643854000",
                                "eventName": "event otel/src/events/session_telemetry.rs:763",
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "codex.user_prompt"}},
                                    {"key": "event.timestamp", "value": {"stringValue": "2026-12-23T23:14:57.643Z"}},
                                ],
                            },
                        ]
                    },
                    "junk",
                ]
            },
        ]
    }
    (only,) = records(body)
    assert only.name == "codex.user_prompt"  # not Codex's source location in eventName
    assert only.unix_ms == 1798067697643
    assert records("not a body") == [] and records({"resourceLogs": "x"}) == []


def test_claude_code_session_keeps_what_happened_and_nothing_about_who():
    events, state = _events("claude-code-2.1.357")
    kinds = [(e.type, e.payload.get("kind")) for e in events]
    assert kinds[0] == ("agent_session_meta", "session")
    prompt = next(e for e in events if e.payload.get("kind") == "prompt")
    assert prompt.payload == {"agent": "claude-code", "kind": "prompt", "role": "participant", "chars": 63}
    decision = next(e for e in events if e.type == "tool_decision")
    assert decision.payload["decision"] == "accept" and decision.payload["decidedBy"] == "config"
    call = next(e for e in events if e.type == "tool_call")
    assert call.payload["tool"] == "Bash" and call.payload["success"] is True and call.payload["durationMs"] == 324
    # The title Claude Code writes for itself is a helper call: its request is kept, its reply is not a turn.
    requests = [e.payload for e in events if e.type == "agent_api_request"]
    assert {r["purpose"] for r in requests} == {"generate_session_title", "sdk"}
    assert all(r.get("helper", False) == (r["purpose"] != "sdk") for r in requests)
    replies = [e for e in events if e.payload.get("kind") == "response"]
    assert len(replies) == 1 and replies[0].payload["chars"] == 5
    assert all("text" not in e.payload for e in events)
    assert len({e.agent_session for e in events}) == 1
    assert not state.unknown  # every event name Claude Code sent is known
    _no_identity(events)


def test_codex_session_tells_its_reviewer_from_the_participants_conversation():
    events, state = _events("codex-0.180.0")
    metas = [e for e in events if e.type == "agent_session_meta"]
    assert metas and metas[0].payload["model"] == "gpt-6.3-astra" and metas[0].payload["approvalPolicy"] == "on-request"
    prompts = [e for e in events if e.payload.get("kind") == "prompt"]
    assert prompts and all(p.payload["chars"] == 64 for p in prompts) and all("text" not in p.payload for p in prompts)
    requests = [e.payload for e in events if e.type == "agent_api_request"]
    # The automatic reviewer's requests are the agent's own; the participant's request failed (the model the run
    # asked for was not available to the account), and is kept as theirs.
    reviewer = [r for r in requests if r["model"] == "codex-auto-review"]
    own = [r for r in requests if r["model"] != "codex-auto-review"]
    assert reviewer and all(r.get("helper") for r in reviewer)
    assert own and all(r.get("failed") and not r.get("helper") for r in own)
    assert not state.unknown
    _no_identity(events)


def _record(name: str, attrs: dict, ms: int = 1_800_000_000_000, service: str = "claude-code") -> Record:
    return Record(name, ms, attrs, {"service.name": service})


def test_text_is_kept_only_as_the_policy_says_even_when_the_agent_sends_it():
    sent = {
        "session.id": "s",
        "prompt_length": "40",
        "prompt": "use sk-abcdefghijklmnopqrstuvwx and mail me@uni.example.org",
    }
    for policy, expected in (
        ("metadata-only", None),
        ("redacted", "use [redacted secret] and mail [redacted e-mail]"),
        ("full", sent["prompt"]),
    ):
        state = State()
        (_, prompt) = translate(_record("claude_code.user_prompt", sent), policy, state)
        assert prompt.payload.get("text") == expected
    # Placeholders the agents send instead of text are not text.
    for placeholder in ("<REDACTED>", "[REDACTED]"):
        events = translate(_record("claude_code.user_prompt", {**sent, "prompt": placeholder}), "full", State())
        assert "text" not in events[-1].payload


def test_codex_tool_arguments_and_output_never_survive_metadata_only():
    state = State()
    attrs = {"conversation.id": "c1", "prompt_length": "3"}
    translate(_record("codex.user_prompt", attrs, service="codex_exec"), "metadata-only", state)
    tool = {
        "conversation.id": "c1",
        "tool_name": "shell",
        "call_id": "call_1",
        "duration_ms": "12",
        "success": "false",
        "arguments": '{"cmd": "cat ~/.ssh/id_rsa"}',
        "output": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
        "output_truncated": "false",
    }
    (call,) = translate(_record("codex.tool_result", tool, service="codex_exec"), "metadata-only", state)
    assert call.payload == {
        "agent": "codex",
        "kind": "tool_call",
        "tool": "shell",
        "success": False,
        "durationMs": 12,
        "outputTruncated": False,
    }  # the participant's conversation: no helper flag
    (call,) = translate(_record("codex.tool_result", tool, service="codex_exec"), "redacted", state)
    assert call.payload["output"] == "[redacted private key]" and call.payload["arguments"] == tool["arguments"]


def test_a_codex_conversation_started_before_the_recorder_is_still_the_participants():
    state = State()
    first = translate(
        _record("codex.user_prompt", {"conversation.id": "late", "prompt_length": "9"}, service="codex"),
        "metadata-only",
        state,
    )
    assert [e.type for e in first] == ["agent_session_meta", "agent_turn"]
    (decision,) = translate(
        _record(
            "codex.tool_decision",
            {"conversation.id": "late", "tool_name": "shell", "decision": "denied", "source": "user"},
            service="codex",
        ),
        "metadata-only",
        state,
    )
    assert "helper" not in decision.payload and decision.payload["decidedBy"] == "user"


def test_claude_interrupts_refusals_and_mode_changes():
    state = State()
    base = {"session.id": "s", "query_source": "repl_main_thread", "model": "claude-opus-5-6"}
    events = translate(
        _record("claude_code.api_request", {**base, "request_status": "cancelled"}), "metadata-only", state
    )
    assert [e.payload["kind"] for e in events] == ["session", "request", "interrupt"]
    (refusal,) = translate(
        _record("claude_code.api_refusal", {**base, "category": "cyber", "attempt": 1}), "metadata-only", state
    )
    assert refusal.payload["refused"] is True and refusal.payload["category"] == "cyber"
    (mode,) = translate(
        _record(
            "claude_code.permission_mode_changed",
            {"session.id": "s", "from_mode": "default", "to_mode": "plan", "trigger": "shift_tab"},
        ),
        "metadata-only",
        state,
    )
    assert mode.payload == {
        "agent": "claude-code",
        "kind": "mode",
        "before": "default",
        "after": "plan",
        "trigger": "shift_tab",
    }
    # A subagent's call is the agent's helper, not the participant.
    (call,) = translate(
        _record(
            "claude_code.tool_result", {"session.id": "s", "agent_id": "a1", "tool_name": "Read", "success": "true"}
        ),
        "metadata-only",
        state,
    )
    assert call.payload["helper"] is True


def test_values_that_are_not_what_the_field_holds_are_left_out():
    state = State()
    weird = {
        "session.id": "s",
        "tool_name": "rm -rf /; echo",
        "success": "yes",
        "duration_ms": "-5",
        "tool_input_size_bytes": "1e9",
    }
    (_, call) = translate(_record("claude_code.tool_result", weird), "metadata-only", state)
    assert call.payload == {"agent": "claude-code", "kind": "tool_call"}


def test_an_unknown_agent_or_event_is_counted_not_guessed():
    state = State()
    assert translate(Record("someagent.prompt", 1, {}, {"service.name": "someagent"}), "full", state) == []
    translate(_record("claude_code.brand_new_event", {"session.id": "s"}), "full", state)
    assert state.unknown == {"someagent.prompt": 1, "claude_code.brand_new_event": 1}


def test_malformed_values_and_structures_never_raise():
    """Valid JSON of the wrong shape, numbers past every range, and digits int() refuses: left out, never raised."""
    assert records({"resourceLogs": 5}) == []
    assert records({"resourceLogs": [{"resource": [1], "scopeLogs": True}]}) == []
    attributes = {
        "array": {"arrayValue": [1]},
        "kvlist": {"kvlistValue": {"values": 3}},
        "infinite": {"intValue": float("inf")},  # what 1e400 parses to
        "huge": {"doubleValue": 10**400},
        "digits": {"intValue": "9" * 5000},
    }
    log = {
        "body": {"stringValue": "claude_code.user_prompt"},
        "timeUnixNano": float("inf"),
        "attributes": [{"key": k, "value": v} for k, v in attributes.items()],
    }
    (only,) = records({"resourceLogs": [{"scopeLogs": [{"logRecords": [log]}]}]})
    assert only.unix_ms is None
    assert only.attrs == {"array": [], "kvlist": {}, "infinite": None, "huge": None, "digits": None}
    assert count("²") is None and count("9" * 5000) is None and count(" 12 ") == 12


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "a" * 36,
        "github_pat_11ABCDEFG0123456789_" + "a" * 20,
        "glpat-" + "a" * 20,
        "npm_" + "a" * 36,
        "hf_" + "a" * 34,
        "sk_live_" + "a" * 24,
        "sk-ant-api03-" + "a" * 40,
        "xoxb-1234567890-abcdef",
        "AKIA" + "A" * 16,
        "ya29." + "a" * 30,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "Authorization: Basic dXNlcjpwYXNz",
        "https://u:pw@host/x",
    ],
)
def test_mask_covers_common_secret_shapes(secret):
    hidden = secret.split()[-1].replace("https://u:", "")
    assert hidden not in mask(f"x {secret} y")


def test_redacted_text_is_masked_before_it_is_cut_and_ordinary_text_is_left_alone():
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ"  # cut before its END
    assert text(key, "redacted") == "[redacted private key]"
    across = "x" * (MAX_TEXT - 12) + " sk-ant-api03-" + "A" * 30  # the key starts before the cut, ends after it
    assert "sk-ant" not in text(across, "redacted") and len(text(across, "redacted")) == MAX_TEXT
    assert "alice" not in text("x" * (MAX_TEXT - 21) + " alice.smith@example.org", "redacted")
    assert text("write to alice.smith@example.", "redacted") == "write to [redacted e-mail]"  # cut by the agent
    for plain in ("Basic configuration is fine", "npm i react@18.2.0", "pin lodash@latest", "Bearer of bad news"):
        assert text(plain, "redacted") == plain
    assert text("half an emoji \ud83d", "full") == "half an emoji ?"  # a lone surrogate could not be saved


def test_masking_takes_linear_time_on_long_runs():
    """Base64, minified code and long words, the shapes that made the old patterns backtrack."""
    import time

    for long in ("a.b-" * 5_000, "QUJD" * 5_000, "x@" * 10_000, "https://" + "a" * 20_000, "-eyJ" * 5_000):
        began = time.perf_counter()
        text(long, "redacted")
        assert time.perf_counter() - began < 0.5, long[:8]


def _gemini_body(*events):
    """An export request shaped as Gemini CLI's source builds one (loggers.ts, telemetryAttributes.ts, sdk.ts):
    a sentence in the body, the name in event.name, identity on every record, and Node's version on the resource."""

    def attrs(values: dict) -> list:
        typed = {bool: "boolValue", int: "intValue", str: "stringValue"}
        return [{"key": k, "value": {typed[type(v)]: v}} for k, v in values.items()]

    common = {
        "session.id": "gemini-session-1",
        "installation.id": "00000000-0000-4000-8000-000000000000",
        "user.email": "participant@example.org",
        "interactive": True,
        "event.timestamp": "2026-12-24T09:00:00.000Z",
    }
    resource = {"service.name": "gemini-cli", "service.version": "v22.12.0", "session.id": "gemini-session-1"}
    return {
        "resourceLogs": [
            {
                "resource": {"attributes": attrs(resource)},
                "scopeLogs": [
                    {
                        "logRecords": [
                            {"body": {"stringValue": body}, "attributes": attrs({**common, **fields})}
                            for body, fields in events
                        ]
                    }
                ],
            }
        ]
    }


def test_gemini_records_from_the_shape_of_its_source():
    body = _gemini_body(
        ("CLI configuration loaded.", {"event.name": "gemini_cli.config", "model": "gemini-3-pro", "approval_mode": "default"}),
        ("User prompt. Length: 12.", {"event.name": "gemini_cli.user_prompt", "prompt_length": 12, "prompt": "fix the test"}),
        ("API response from gemini-3-pro.", {"event.name": "gemini_cli.api_response", "model": "gemini-3-pro", "role": "main",
            "input_token_count": 900, "output_token_count": 40, "duration_ms": 2100, "status_code": 200, "response_text": "Done."}),
        ("GenAI operation details.", {"event.name": "gen_ai.client.inference.operation.details"}),
        ("API response from gemini-3-flash.", {"event.name": "gemini_cli.api_response", "model": "gemini-3-flash",
            "role": "utility_next_speaker", "output_token_count": 3}),
        ("Tool call: run_shell_command.", {"event.name": "gemini_cli.tool_call", "function_name": "run_shell_command",
            "decision": "accept", "success": True, "duration_ms": 310, "function_args": "{\"command\": \"pytest\"}"}),
        ("Tool call: read_file.", {"event.name": "gemini_cli.tool_call", "function_name": "read_file", "success": True}),
    )  # fmt: skip
    for policy in ("metadata-only", "redacted"):
        state = State()
        events = [e for r in records(body) for e in translate(r, policy, state)]
        _no_identity(events)
        assert not state.unknown
        kinds = [(e.type, e.payload.get("kind")) for e in events]
        assert kinds[:2] == [("agent_session_meta", "session"), ("agent_turn", "prompt")]
        meta = events[0].payload
        assert meta == {
            "agent": "gemini-cli",
            "kind": "session",
            "interactive": True,
            "model": "gemini-3-pro",
            "approvalPolicy": "default",
        }  # fmt: skip  (service.version is Node's: not kept)
        assert events[1].payload["chars"] == 12
        requests = [e.payload for e in events if e.type == "agent_api_request"]
        assert [r.get("helper", False) for r in requests] == [False, True]
        assert requests[1]["purpose"] == "utility_next_speaker"
        assert [e.payload["tool"] for e in events if e.type == "tool_decision"] == ["run_shell_command"]
        assert [e.payload["tool"] for e in events if e.type == "tool_call"] == ["run_shell_command", "read_file"]
        replies = [e.payload for e in events if e.type == "agent_turn" and e.payload["kind"] == "response"]
        assert replies == [{"agent": "gemini-cli", "kind": "response", "role": "assistant", "chars": 5,
                            "model": "gemini-3-pro", **({"text": "Done."} if policy == "redacted" else {})}]  # fmt: skip
        texts = [e.payload.get(k) for e in events for k in ("text", "arguments") if k in e.payload]
        assert texts == ([] if policy == "metadata-only" else ["fix the test", "Done.", '{"command": "pytest"}'])


def test_codex_tools_in_code_mode():
    """A successful codex-cli 0.180.0 run: the model ran a script (exec) that ran a shell command (exec_command)."""
    events, state = _events("codex-0.180.0-tools")
    _no_identity(events)
    assert not state.unknown
    calls = [e.payload for e in events if e.type == "tool_call"]
    assert [(c["tool"], c.get("nested", False)) for c in calls] == [("exec_command", True), ("exec", False)]
    assert all(c["success"] is True and "arguments" not in c and "output" not in c for c in calls)
    (decision,) = [e.payload for e in events if e.type == "tool_decision"]
    assert decision == {
        "agent": "codex", "kind": "decision", "tool": "exec_command", "decision": "approved", "decidedBy": "Config",
        "nested": True,
    }  # fmt: skip
    own = [e.payload for e in events if e.type == "agent_api_request" and not e.payload.get("helper")]
    assert [r["model"] for r in own] == ["gpt-6-luna", "gpt-6-luna"] and own[0]["firstTokenMs"] == 678
    assert [e.payload["chars"] for e in events if e.type == "agent_turn"] == [140]


def test_codex_subagents_and_final_answers():
    def record(name, **attrs):
        return Record(f"codex.{name}", 1_800_000_000_000, {"conversation.id": "c1", **attrs}, {"service.name": "codex"})

    state = State()
    translate(record("user_prompt", prompt_length=5), "full", state)
    sub = translate(record("tool_result", tool_name="exec_command", agent_name="/root/researcher"), "full", state)
    main = translate(record("tool_result", tool_name="exec_command", agent_name="/root"), "full", state)
    assert sub[0].payload["helper"] is True and "helper" not in main[0].payload
    reply = translate(
        record("agent_response", response="Done.", response_length=5, **{"agent.type": "main"}), "full", state
    )
    assert reply[0].type == "agent_turn" and reply[0].payload["chars"] == 5 and reply[0].payload["text"] == "Done."
    hidden = translate(record("agent_response", response="Done.", response_length=5), "metadata-only", state)
    assert "text" not in hidden[0].payload
