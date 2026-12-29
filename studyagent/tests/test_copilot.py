"""GitHub Copilot CLI: its telemetry file, read as it grows (real spans from Copilot CLI 1.0.80, identities replaced).

The fixture holds two sessions driven over Copilot's Agent Client Protocol on 2026-12-24. The first was set to send
text: six turns (a command approved, a file written, a command refused, a request for a subagent that the model
answered itself, a command interrupted after 8 seconds, a last reply). The second was not: one turn in which a
subagent read a file.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from studyagent.agents import State, translate
from studyagent.connect import copilot_env, lines
from studyagent.copilot import Tail, Traces, records
from studyagent.folder import EVENTS, RECORDER
from studyagent.otlp import now_ms

FIXTURE = Path(__file__).with_name("fixtures") / "copilot-1.0.80.jsonl"
SRC = Path(__file__).resolve().parents[1] / "src"


def _events(policy: str, path: Path = FIXTURE):
    traces, state = Traces(), State()
    done = traces.add(Tail(path).read()) + traces.flush()
    return [e for trace in done for r in records(trace) for e in translate(r, policy, state)], state


def _of(events, kind: str, session: int | None = None):
    sessions = list(dict.fromkeys(e.agent_session for e in events))
    return [
        e.payload
        for e in events
        if e.type == kind and (session is None or e.agent_session == sessions[session])
    ]  # fmt: skip


def test_turns_tools_decisions_and_interrupts_as_the_participant_had_them():
    events, state = _events("redacted")
    assert not state.unknown
    prompts = _of(events, "agent_turn", 0)
    said = [p.get("text") for p in prompts if p["kind"] == "prompt"]
    assert said[0] == "Run the shell command: echo hello. Then reply with just the word one."  # no date, no reminder
    assert len(said) == 6 and said[-1] == "Reply with just the word bye."
    assert [p["text"] for p in prompts if p["kind"] == "response"][:2] == ["one", "made"]
    decisions = [(p["tool"], p["decision"], p["permissionKind"]) for p in _of(events, "tool_decision", 0)]
    assert decisions == [
        ("bash", "approved", "shell"),
        ("bash", "approved", "shell"),
        ("bash", "denied-interactively-by-user", "shell"),
        ("bash", "approved", "shell"),
    ]
    calls = [(p["tool"], p["success"], p.get("errorType")) for p in _of(events, "tool_call", 0)]
    assert calls == [("bash", True, None), ("bash", True, None), ("bash", False, "rejected"), ("bash", True, None)]
    (interrupt,) = [p for p in prompts if p["kind"] == "interrupt"]
    assert interrupt == {"agent": "copilot", "kind": "interrupt", "role": "participant", "reason": "user_initiated"}
    ends = _of(events, "agent_turn_end", 0)
    assert [p["interrupted"] for p in ends] == [False, False, False, False, True, False]
    assert all(p["aiCredits"] > 0 for p in ends)
    requests = _of(events, "agent_api_request", 0)
    assert all(r["model"] == "mai-code-2-flash" and r["inputTokens"] > 0 and r["firstTokenMs"] > 0 for r in requests)


def test_a_subagents_work_is_marked_helper_and_the_call_that_started_it_is_not():
    events, _ = _events("metadata-only")
    calls = [(p["tool"], p.get("helper", False)) for p in _of(events, "tool_call", 1)]
    assert calls == [("view", True), ("task", False)]
    requests = [p.get("helper", False) for p in _of(events, "agent_api_request", 1)]
    assert requests.count(True) == 1 and requests.count(False) == 2


def test_rows_follow_the_turn_and_keep_no_text_or_identity_under_metadata_only():
    events, _ = _events("metadata-only")
    payloads = json.dumps([e.payload for e in events])
    assert "0" * 32 not in payloads and "00000000-0000-4000-8000" not in "".join(e.agent_session for e in events)
    assert not [p for e in events for p in ("text", "arguments", "output") if p in e.payload]
    first_turn = [e.type for e in events[:7]]
    assert first_turn[:2] == ["agent_session_meta", "agent_turn"]  # the prompt first, though its span came last
    times = [e.unix_ms for e in events if e.agent_session == events[0].agent_session]
    assert times == sorted(times)


def test_the_file_is_read_as_it_grows_also_after_it_is_emptied(tmp_path):
    path = tmp_path / "copilot.jsonl"
    tail = Tail(path)
    assert tail.read() == []  # no file yet
    path.write_bytes(b'{"type": "span", "a": 1}\n{"b"')
    assert tail.read() == [{"type": "span", "a": 1}]  # the half-written line waits
    with path.open("ab") as handle:
        handle.write(b": 2}\nnot json\n[3]\n")
    assert tail.read() == [{"b": 2}] and tail.skipped == 2
    tail.empty()
    assert path.read_bytes() == b""
    with path.open("ab") as handle:  # Copilot appends where the file now ends
        handle.write(b'{"c": 3}\n')
    assert tail.read() == [{"c": 3}]
    path.unlink()
    path.write_bytes(b'{"d": 4}\n')  # replaced by a new file
    assert tail.read() == [{"d": 4}]


def test_a_turn_is_read_when_its_own_span_ends():
    traces = Traces()
    child = {"traceId": "t", "spanId": "c", "parentSpanId": "r", "name": "chat auto", "attributes": {}}
    subagent = {"traceId": "t", "spanId": "s", "parentSpanId": "x", "name": "invoke_agent explore", "events": []}
    top = {"traceId": "t", "spanId": "r", "name": "invoke_agent", "events": [{"name": "github.copilot.user.message"}]}
    assert traces.add([child, subagent, {"type": "metric", "name": "m"}]) == []
    assert traces.add([top]) == [[child, subagent, top]]
    assert traces.add([child]) == [] and traces.flush() == [[child]]


def test_copilot_is_set_to_write_the_file_and_to_send_text_as_the_policy_says(tmp_path):
    quiet, loud = copilot_env(tmp_path / "c.jsonl", "metadata-only"), copilot_env(tmp_path / "c.jsonl", "redacted")
    assert quiet["COPILOT_OTEL_EXPORTER_TYPE"] == "file"
    assert quiet["COPILOT_OTEL_FILE_EXPORTER_PATH"] == str(tmp_path / "c.jsonl")
    assert quiet["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"
    assert loud["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "true"
    assert "export COPILOT_OTEL_EXPORTER_TYPE=file" in lines("copilot", 4319, None, "metadata-only")


def _shifted(line: str, delta_ms: int) -> str:
    """A fixture line moved in time, as if Copilot wrote it now."""
    item = json.loads(line)

    def move(stamp):
        total = stamp[0] * 1_000_000_000 + stamp[1] + delta_ms * 1_000_000
        return [total // 1_000_000_000, total % 1_000_000_000]

    for name in ("startTime", "endTime"):
        if name in item:
            item[name] = move(item[name])
    for event in item.get("events") or []:
        event["time"] = move(event["time"])
    return json.dumps(item)


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def test_record_reads_copilot_while_it_runs_and_leaves_its_file_empty(tmp_path):
    """Next to a session that began ten minutes ago, the fixture written into the file as if it just happened, after
    a span from the day before that the session's time window leaves out."""
    copilot = tmp_path / "copilot.jsonl"
    old = json.loads(_shifted(FIXTURE.read_text().splitlines()[0], -86_400_000))
    copilot.write_text(json.dumps({**old, "traceId": "f" * 32}) + "\n")
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    start = now_ms() - 600_000
    state = {"participant": "P01", "session": "S01", "start_unix_ms": start, "startup_in_progress": False}
    _write(session / "metadata.json", {"created_unix_ms": start})
    _write(session / "session.json", state)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    command = [sys.executable, "-m", "studyagent", "record", "--follow", str(session), "--port", str(port)]
    command += ["--copilot-file", str(copilot)]
    process = subprocess.Popen(command, env={**os.environ, "PYTHONPATH": str(SRC)}, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 10
        while not Path(f"{copilot}.lock").exists():  # the recorder has claimed the file
            assert time.monotonic() < deadline and process.poll() is None
            time.sleep(0.1)
        spans = [json.loads(x) for x in FIXTURE.read_text().splitlines()]
        last = max(e[0] * 1000 + e[1] // 1_000_000 for x in spans if "endTime" in x for e in [x["endTime"]])
        delta = now_ms() - 2_000 - last
        with copilot.open("a") as handle:
            handle.write("\n".join(_shifted(json.dumps(x), delta) for x in spans) + "\n")
        events = session / RECORDER / EVENTS
        while not events.exists():
            assert time.monotonic() < deadline + 10
            time.sleep(0.1)
        _write(session / "session.json", {**state, "end_flash_attempted": True})
        _write(session / "metadata.json", {"created_unix_ms": start, "ended_unix_ms": now_ms()})
        _, err = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
    assert process.returncode == 0, err
    rows = [json.loads(x) for x in events.read_text().splitlines()]
    assert [r["seq"] for r in rows] == list(range(len(rows)))
    kinds = [r["type"] for r in rows]
    assert kinds.count("agent_session_meta") == 2 and kinds.count("tool_decision") == 4
    assert "1 outside the session time" in err  # the span from the day before
    assert copilot.read_text() == ""  # the raw spans do not stay on the computer


def test_a_model_call_ends_when_its_tools_start():
    """Copilot's chat span stays open while the tools it asked for run, approval included."""
    events, _ = _events("metadata-only")
    first = [e for e in events if e.agent_session == events[0].agent_session]
    durations = [e.payload["durationMs"] for e in first if e.type == "agent_api_request"]
    assert max(durations) < 3_000  # the fifth turn's span is 9,389 ms, 8,074 of them a command
    kinds = [e.type for e in first if e.type in ("agent_api_request", "tool_decision", "tool_call")]
    assert kinds[:3] == ["agent_api_request", "tool_decision", "tool_call"]  # asked, approved, run


def _turn(trace: str, **top) -> list[dict]:
    span = {"type": "span", "traceId": trace, "startTime": [1_800_000_000, 0], "endTime": [1_800_000_001, 0]}
    attrs = {"gen_ai.conversation.id": "c", "gen_ai.operation.name": "chat"}
    prompt = {"name": "github.copilot.user.message", "time": [1_800_000_000, 0]}
    return [
        {**span, "spanId": f"{trace}c", "parentSpanId": f"{trace}r", "name": "chat auto", "attributes": attrs},
        {**span, "spanId": f"{trace}r", "name": "invoke_agent", "events": [prompt], "attributes": {}, **top},
    ]


def test_a_malformed_turn_costs_only_itself(tmp_path):
    from studyagent.copilot import CopilotFile

    bad = _turn("b", events=1)  # Copilot never writes this; it must not take the good turn with it
    bad[0]["parentSpanId"] = ["x"]
    bad.append({**bad[0], "spanId": "bp", "name": "permission"})
    good = _turn("g", attributes={"gen_ai.input.messages": json.dumps([{"role": "user", "parts": 5}])})
    path = tmp_path / "c.jsonl"
    path.write_text("".join(json.dumps(span) + "\n" for span in bad + good))
    taken, refused = [], []
    reader = CopilotFile(path, taken.extend, refused.append)
    reader.start()
    reader.stop()
    assert {r.name for r in taken} >= {"copilot.user_message", "copilot.chat", "copilot.turn_end"}
    assert path.read_text() == ""


def test_the_last_read_takes_the_whole_file_and_two_recorders_cannot_share_it(tmp_path, monkeypatch):
    import pytest

    from studyagent import copilot as module

    monkeypatch.setattr(module, "MAX_READ", 64)
    path = tmp_path / "c.jsonl"
    path.write_text("".join(json.dumps(span) + "\n" for n in range(20) for span in _turn(f"t{n}")))
    taken = []
    first = module.CopilotFile(path, taken.extend, print)
    first.start()
    with pytest.raises(OSError, match="Another StudyAgent"):
        module.CopilotFile(path, taken.extend, print).start()
    first.stop()
    assert sum(r.name == "copilot.turn_end" for r in taken) == 20 and path.read_text() == ""
    module.CopilotFile(path, taken.extend, print).start()  # free again once the first has stopped


def test_only_a_copilot_file_is_emptied(tmp_path):
    from studyagent.copilot import CopilotFile

    notes = tmp_path / "notes.txt"
    notes.write_text("the participant's own notes\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(notes)
    for path in (notes, link):
        refused = []
        reader = CopilotFile(path, lambda records: None, refused.append)
        reader.start()
        reader.stop()
        assert notes.read_text() == "the participant's own notes\n" and "not emptied" in refused[-1]


def test_a_root_without_the_participants_prompt_is_a_helpers_and_a_second_prompt_is_kept():
    background = _turn("h")
    background[1]["events"] = []
    names = [(r.name, r.attrs["studyagent.helper"]) for r in records(background)]
    assert names == [("copilot.chat", True)]
    again = _turn("p", attributes={"gen_ai.input.messages": json.dumps([
        {"role": "user", "parts": [{"type": "text", "content": "first"}]},
        {"role": "assistant", "parts": [{"type": "text", "content": "working"}]},
        {"role": "user", "parts": [{"type": "text", "content": "and then this"}]},
    ])})  # fmt: skip
    again[1]["events"] = 2 * again[1]["events"]
    state = State()
    said = [
        e.payload.get("text") for r in records(again) for e in translate(r, "full", state) if e.type == "agent_turn"
    ]
    assert said == ["first", "and then this"]


def test_connect_gives_copilot_an_absolute_path(tmp_path, monkeypatch, capsys):
    from studyagent.cli import main

    monkeypatch.chdir(tmp_path)
    main(["connect", "copilot", "--copilot-file", "spans.jsonl"])
    assert f"COPILOT_OTEL_FILE_EXPORTER_PATH={tmp_path / 'spans.jsonl'}" in capsys.readouterr().out
    main(["connect", "copilot", "--copilot-file", "~/spans.jsonl"])
    assert f"={Path.home() / 'spans.jsonl'}" in capsys.readouterr().out
