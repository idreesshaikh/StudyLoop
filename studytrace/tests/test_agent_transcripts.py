import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from studytrace.agent_transcripts import _collect, transcript_rows, write_session
from studytrace.ide_plugins import _iso as stamp

START = 1_800_000_000_000  # session start, unix ms
END = START + 600_000
KEY = "sk-" + "a" * 30
THOUGHT = "private chain of thought"


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    written = (END + 7_200_000) / 1000  # the logs were last written after the session
    os.utime(path, (written, written))
    return path


def msg(role, text):
    return {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}


def claude_rows(cwd, at, session="c1", sidechain=False, agent_id=None):
    base = dict(cwd=cwd, sessionId=session, isSidechain=sidechain, **({"agentId": agent_id} if agent_id else {}))
    return [
        dict(base, type="user", timestamp=stamp(at), message={"role": "user", "content": "Fix the client please"}),
        dict(base, type="user", timestamp=stamp(at + 1), isMeta=True, message={"role": "user", "content": "meta"}),
        dict(
            base,
            type="assistant",
            timestamp=stamp(at + 2_000),
            effort="xhigh",
            message={"id": "m1", "model": "claude-x", "content": [{"type": "thinking", "thinking": THOUGHT}]},
        ),
        dict(
            base,
            type="assistant",
            timestamp=stamp(at + 3_000),
            effort="xhigh",
            message={"id": "m1", "model": "claude-x", "content": [{"type": "text", "text": f"Use key {KEY} here"}]},
        ),
        dict(
            base,
            type="assistant",
            timestamp=stamp(at + 4_000),
            effort="xhigh",
            message={
                "id": "m1",
                "model": "claude-x",
                "content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": f"{cwd}/Client.java"}}],
            },
        ),
        dict(
            base,
            type="user",
            timestamp=stamp(at + 5_000),
            message={"role": "user", "content": [{"type": "tool_result", "content": "ok"}]},
        ),
    ]


def codex_rows(cwd, at, nickname=None, inherited=0):
    meta = {"id": "x" * 8 + ("h" if nickname else "m"), "cwd": cwd, "timestamp": stamp(at)}
    if nickname:
        meta.update(agent_nickname=nickname, parent_thread_id="parent", subagent_history_start_ordinal=2 + inherited)
    rows = [{"type": "session_meta", "payload": meta}, {"type": "session_meta", "payload": {"id": "parent"}}]
    rows += [
        {"type": "response_item", "timestamp": stamp(at), "payload": msg("user", "inherited parent prompt")}
    ] * inherited
    rows += [
        {"type": "turn_context", "timestamp": stamp(at), "payload": {"cwd": cwd, "model": "gpt-x", "effort": "high"}},
        {
            "type": "response_item",
            "timestamp": stamp(at),
            "payload": msg("user", "<environment_context>x</environment_context>"),
        },
        {"type": "response_item", "timestamp": stamp(at + 1_000), "payload": msg("user", "Why does decryption fail?")},
        {
            "type": "response_item",
            "timestamp": stamp(at + 2_000),
            "payload": {"type": "reasoning", "encrypted_content": "gAAAAsecret"},
        },
        {
            "type": "response_item",
            "timestamp": stamp(at + 3_000),
            "payload": msg("assistant", 'The password="hunter22" is wrong'),
        },
        {"type": "response_item", "timestamp": stamp(at + 3_500), "payload": msg("assistant", "gAAAAencrypted")},
        {
            "type": "response_item",
            "timestamp": stamp(at + 4_000),
            "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": "*** Update File: src/A.java\n+x"},
        },
        {
            "type": "response_item",
            "timestamp": stamp(at + 5_000),
            "payload": {
                "type": "agent_message",
                "content": [
                    {"type": "input_text", "text": "Please check the server"},
                    {"type": "encrypted_content", "encrypted_content": "gAAAAtohelper"},
                ],
            },
        },
    ]
    return [dict(row, ordinal=i) for i, row in enumerate(rows)]


@pytest.fixture
def world(tmp_path):
    home, project, other = tmp_path / "home", tmp_path / "proj", tmp_path / "elsewhere"
    project.mkdir()
    other.mkdir()
    claude = home / ".claude" / "projects"
    jsonl(claude / "-proj" / "c1.jsonl", claude_rows(str(project / "src"), START + 10_000))
    jsonl(
        claude / "-proj" / "c1" / "subagents" / "agent-a.jsonl",
        claude_rows(str(project), START + 20_000, "c1", True, "a"),
    )
    jsonl(claude / "-elsewhere" / "c2.jsonl", claude_rows(str(other), START + 10_000, "c2"))
    jsonl(claude / "-proj" / "c3.jsonl", claude_rows(str(project), END + 3_600_000, "c3"))  # after the window
    codex = home / ".codex" / "sessions" / "2027" / "01" / "15"
    jsonl(codex / "rollout-main.jsonl", codex_rows(str(project), START + 30_000))
    jsonl(codex / "rollout-helper.jsonl", codex_rows(str(project), START + 40_000, "Hegel", inherited=1))
    jsonl(codex / "rollout-other.jsonl", codex_rows(str(other), START + 30_000))
    session = tmp_path / "recordings" / "P001" / "S01"
    session.mkdir(parents=True)
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": START, "ended_unix_ms": END}))
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "ai", "taskId": "signal"}))
    return home, project, session


def run(world, policy):
    home, project, session = world
    counts = write_session(session, project, policy, home=home)
    rows = [json.loads(line) for line in (session / "agent" / "transcripts.jsonl").read_text().splitlines()]
    return (
        counts,
        rows,
        (session / "agent" / "transcripts.jsonl").read_text() + (session / "agent" / "transcript.md").read_text(),
    )


def test_only_sessions_in_the_project_and_window_are_found(world):
    home, project, _ = world
    found = [info for info, _ in _collect(project, START - 60_000, END + 60_000, home)]
    assert sorted((f["agent"], f["agentSessionId"], f["helper"]) for f in found) == [
        ("claude-code", "c1", False),
        ("claude-code", "c1/a", True),
        ("codex", "xxxxxxxxh", True),
        ("codex", "xxxxxxxxm", False),
    ]
    assert next(f for f in found if f["agentSessionId"] == "xxxxxxxxh")["name"] == "Hegel"


def test_metadata_only_keeps_counts_models_and_reasoning_but_no_text(world):
    counts, rows, written = run(world, "metadata-only")
    assert counts == dict(
        policy="metadata-only",
        sessions=4,
        helpers=2,
        encrypted=4,
        prompts=2,  # the participant's; the other two are lead agents instructing their helpers
        agentPrompts=2,
        responses=6,
        toolCalls=4,
        agentMessages=2,
        interrupts=0,
        failedToolCalls=0,
        rejectedToolCalls=0,
        reasonedReplies=4,
    )
    assert not any("text" in row["payload"] for row in rows)
    assert "Fix the client" not in written and "Why does" not in written
    replies = [
        row["payload"] for row in rows if row["payload"]["kind"] == "response" and not row["payload"].get("encrypted")
    ]
    assert {(p["agent"], p["model"], p["reasoning"], p["thinking"]) for p in replies} == {
        ("claude-code", "claude-x", "xhigh", "present"),
        ("codex", "gpt-x", "high", "present"),
    }
    assert rows[0]["condition"] == "ai" and rows[0]["taskId"] == "signal" and rows[0]["sessionId"] == "P001-S01"
    assert "Text withheld by the content policy" in written


def test_full_keeps_text_redacts_secrets_and_never_exports_reasoning(world):
    _, rows, written = run(world, "full")
    assert "Fix the client please" in written and "Why does decryption fail?" in written
    assert "Please check the server" in written and "Part is encrypted by the agent" in written
    assert KEY not in written and "[redacted secret]" in written
    assert THOUGHT not in written and "gAAAA" not in written
    assert "<environment_context>" not in written and "meta" not in [r["payload"].get("text") for r in rows]
    assert "inherited parent prompt" not in written  # a helper's copy of its parent's history
    tools = {(r["payload"]["tool"], tuple(r["payload"]["files"])) for r in rows if r["type"] == "tool_call"}
    assert ("apply_patch", ("src/A.java",)) in tools and any(
        t[0] == "Edit" and t[1][0].endswith("Client.java") for t in tools
    )


def test_redacted_masks_credentials_literals_and_identifiers(world):
    _, rows, written = run(world, "redacted")
    texts = [r["payload"]["text"] for r in rows if "text" in r["payload"]]
    assert texts and "hunter22" not in written and "password" not in written and "decryption" not in written
    assert any("***" in t for t in texts)


def test_rerun_is_identical_and_leaves_other_agent_files(world):
    _, _, session = world
    (session / "agent").mkdir(mode=0o700)
    (session / "agent" / "events.jsonl").write_text("live events\n")
    first = run(world, "metadata-only")
    assert [row["seq"] for row in first[1]] == list(range(len(first[1])))
    assert run(world, "metadata-only")[2] == first[2]
    assert (session / "agent" / "events.jsonl").read_text() == "live events\n"
    assert sorted(p.name for p in (session / "agent").iterdir()) == [
        "events.jsonl",
        "recorder.json",
        "transcript.md",
        "transcripts.jsonl",
    ]
    assert (session / "agent" / "transcripts.jsonl").stat().st_mode & 0o777 == 0o600
    assert (session / "agent").stat().st_mode & 0o777 == 0o700


def test_timeline_rows_carry_no_text(world):
    _, _, session = world
    run(world, "full")
    rows = list(transcript_rows(session, START, END))
    assert rows and all(len(r) == 5 and r[1] == "agent" and r[4] == "wall_clock" for r in rows)
    assert all(isinstance(r[0], int) and START <= r[0] <= END for r in rows)
    assert {r[2] for r in rows} == {"agent_session_meta", "agent_turn", "tool_call"}
    assert all("text" not in json.loads(r[3]) for r in rows)


def test_refuses_a_linked_agent_folder(world, tmp_path):
    home, project, session = world
    (tmp_path / "target").mkdir()
    os.symlink(tmp_path / "target", session / "agent")
    with pytest.raises(ValueError):
        write_session(session, project, home=home)
    assert not any((tmp_path / "target").iterdir())


def test_no_sessions_writes_an_empty_record(world, tmp_path):
    home, _, session = world
    (tmp_path / "empty").mkdir()
    counts = write_session(session, tmp_path / "empty", home=home)
    assert counts["sessions"] == 0
    assert not (session / "agent" / "transcript.md").exists()  # nor one of an earlier import
    assert (session / "agent" / "transcripts.jsonl").read_text() == ""


def test_cli_dry_run_writes_nothing(world):
    home, project, session = world
    env = dict(os.environ, HOME=str(home), PYTHONPATH=str(Path(__file__).parents[1] / "src"))
    result = subprocess.run(
        [sys.executable, "-m", "studytrace.agent_transcripts", str(session), "--project", str(project), "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "in 4 conversations; nothing saved" in result.stdout
    assert not (session / "agent").exists()


def scripted_claude(cwd, at):
    """The shape of a scripted Claude Code session (made-up content): four typed prompts, one prompt sent while a
    command ran, a helper agent, a failing command, and a command the participant interrupted."""
    base = dict(cwd=cwd, sessionId="s1", isSidechain=False)

    def user(ms, content, **extra):
        return dict(base, type="user", timestamp=stamp(at + ms), message={"role": "user", "content": content}, **extra)

    def tool(ms, call_id, name, **inputs):
        content = [{"type": "tool_use", "id": call_id, "name": name, "input": inputs}]
        return dict(base, type="assistant", timestamp=stamp(at + ms), message={"id": f"m{ms}", "content": content})

    def result(ms, call_id, text, error=None):
        return user(ms, [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": error}])

    def queue(ms, operation, content=None):
        row = {"type": "queue-operation", "operation": operation, "timestamp": stamp(at + ms), "sessionId": "s1"}
        return row | ({"content": content} if content is not None else {})

    def say(ms, text):
        content = [{"type": "text", "text": text}]
        return dict(base, type="assistant", timestamp=stamp(at + ms), message={"id": f"m{ms}", "content": content})

    first = "Read notes, run a failing command, write done.txt"
    return [
        queue(0, "enqueue", first),
        queue(1, "dequeue"),
        user(10, first),
        tool(2_000, "t1", "Read", file_path=f"{cwd}/notes.txt"),
        result(2_100, "t1", "alpha"),
        tool(3_000, "t2", "Bash", command="exit 3"),
        result(3_400, "t2", "Exit code 3", error=True),
        tool(4_000, "t3", "Write", file_path=f"{cwd}/done.txt"),
        result(4_100, "t3", "File created"),
        say(5_000, "DONE"),
        queue(6_000, "enqueue", "Ask a helper for the first word"),
        queue(6_001, "dequeue"),
        user(6_010, "Ask a helper for the first word"),
        tool(7_000, "t4", "Agent", prompt="first word"),
        result(10_000, "t4", "alpha"),
        queue(12_000, "enqueue", "Run sleep 12"),
        queue(12_001, "dequeue"),
        user(12_010, "Run sleep 12"),
        tool(13_000, "t5", "Bash", command="sleep 12"),
        queue(16_000, "enqueue", "Also say BANANA"),  # sent while the command runs
        result(25_000, "t5", "", error=False),
        queue(25_050, "remove", "Also say BANANA"),
        say(26_000, "SLEPT BANANA"),
        queue(38_000, "enqueue", "Run sleep 45"),
        queue(38_001, "dequeue"),
        user(38_010, "Run sleep 45"),
        tool(40_000, "t6", "Bash", command="sleep 45"),
        result(43_000, "t6", "The user doesn't want to proceed with this tool use. The tool use was rejected.", True),
        user(43_001, [{"type": "text", "text": "[Request interrupted by user for tool use]"}]),
    ]


def scripted_helper(cwd, at):
    base = dict(cwd=cwd, sessionId="s1", isSidechain=True, agentId="h1")
    return [
        dict(base, type="user", timestamp=stamp(at + 7_100), message={"role": "user", "content": "Read notes.txt"}),
        dict(
            base,
            type="assistant",
            timestamp=stamp(at + 8_000),
            message={"id": "h", "content": [{"type": "tool_use", "id": "h1", "name": "Read", "input": {}}]},
        ),
    ]


def test_a_scripted_claude_session_gives_the_counts_that_were_sent(tmp_path):
    home, project = tmp_path / "home", tmp_path / "work"
    project.mkdir()
    logs = home / ".claude" / "projects" / "-work"
    jsonl(logs / "s1.jsonl", scripted_claude(str(project), START + 1_000))
    jsonl(logs / "s1" / "subagents" / "agent-h1.jsonl", scripted_helper(str(project), START + 1_000))
    session = tmp_path / "rec" / "P001" / "S01"
    session.mkdir(parents=True)
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": START, "ended_unix_ms": END}))

    counts = write_session(session, project, "full", home=home)

    assert {k: counts[k] for k in ("prompts", "agentPrompts", "toolCalls", "failedToolCalls")} == dict(
        prompts=5, agentPrompts=1, toolCalls=7, failedToolCalls=1
    )
    assert counts["rejectedToolCalls"] == 1 and counts["interrupts"] == 1
    rows = [json.loads(line) for line in (session / "agent" / "transcripts.jsonl").read_text().splitlines()]
    queued = next(r for r in rows if r["payload"].get("queued"))
    assert queued["payload"]["text"] == "Also say BANANA" and queued["ts"] == stamp(START + 17_000)
    calls = [r["payload"] for r in rows if r["type"] == "tool_call"]
    main = [c for c in calls if c["agentSessionId"] == "s1"]
    assert [c["success"] for c in main] == [True, False, True, True, True, False]
    assert main[1]["durationMs"] == 400 and main[5].get("rejected") is True
    assert next(c for c in calls if c["helper"])["success"] is None  # its result was never logged
    markdown = (session / "agent" / "transcript.md").read_text()
    assert "Participant interrupted the agent" in markdown and "sent while the agent was working" in markdown


def test_logs_in_another_folder_are_found_and_can_be_kept_raw(world, tmp_path, monkeypatch):
    _, project, session = world
    elsewhere = tmp_path / "claude-config"
    jsonl(elsewhere / "projects" / "-proj" / "c9.jsonl", claude_rows(str(project), START + 50_000, "c9"))
    assert _collect(project, START, END, tmp_path / "nobody") == []
    found = _collect(project, START, END, tmp_path / "nobody", [elsewhere])
    assert [info["agentSessionId"] for info, _ in found] == ["c9"]
    monkeypatch.setenv("HOME", str(tmp_path / "nobody"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(elsewhere))
    counts = write_session(session, project, "metadata-only", keep_raw=True)
    raw = list((session / "agent" / "raw").iterdir())
    assert counts["sessions"] == 1 and counts["rawLogs"] == 1 and len(raw) == 1
    assert raw[0].read_bytes() == (elsewhere / "projects" / "-proj" / "c9.jsonl").read_bytes()
    assert oct(raw[0].stat().st_mode & 0o777) == "0o600"


def test_a_codex_interrupt_is_recorded(world):
    home, project, session = world
    path = next((home / ".codex" / "sessions").rglob("rollout-main.jsonl"))
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows.append(
        {
            "type": "event_msg",
            "timestamp": stamp(START + 36_000),
            "payload": {"type": "turn_aborted", "reason": "interrupted"},
        }
    )
    jsonl(path, rows)
    counts = write_session(session, project, "metadata-only", home=home)
    assert counts["interrupts"] == 1


def test_full_mode_masks_additional_secrets_and_parses_variable_fractional_timestamps():
    from studytrace.agent_transcripts import _ms, _text

    assert _ms("2026-12-23T12:00:00.1Z") == _ms("2026-12-23T12:00:00.100Z")
    assert _ms("2026-12-23T12:00:00.123456789Z") == _ms("2026-12-23T12:00:00.123Z")

    for raw, leaked in (
        ("https://alice:hunter2pass@example.com/api", "hunter2pass"),
        ("postgres://admin:SuperSecretPass@db.example.com:5432/prod", "SuperSecretPass"),
        ("aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
        ("xoxb-123456789012-123456789012-" + "a" * 24, "xoxb-123456"),
        ("AIza" + "a" * 35, "AIzaaaaa"),
    ):
        assert leaked not in _text(raw, "full")


def test_metadata_only_timeline_drops_files_and_client_ids(world):
    _, _, session = world
    _, source_rows, _ = run(world, "metadata-only")
    response = next(row for row in source_rows if row["payload"].get("kind") == "response")
    response["payload"]["model"] = "model with space"
    response["payload"]["unknown"] = {"private": True}
    (session / "agent" / "transcripts.jsonl").write_text("".join(json.dumps(row) + "\n" for row in source_rows))
    details = [json.loads(row[3]) for row in transcript_rows(session, START, END)]
    assert details
    assert any(detail.get("model") == "model with space" for detail in details)
    assert all(
        "files" not in detail and "agentSessionId" not in detail and "text" not in detail and "unknown" not in detail
        for detail in details
    )


def test_transcript_rows_reject_foreign_session_rows(world):
    _, _, session = world
    _, source_rows, _ = run(world, "metadata-only")
    path = session / "agent" / "transcripts.jsonl"
    before = len(list(transcript_rows(session, START, END)))
    foreign = dict(source_rows[0], participantId="P999", sessionId="P999-S01", seq=999)
    with path.open("a") as stream:
        stream.write(json.dumps(foreign) + "\n")
    assert len(list(transcript_rows(session, START, END))) == before


def test_metadata_only_keeps_no_file_paths_and_redacted_masks_them(world):
    _, project, _ = world
    _, rows, written = run(world, "metadata-only")
    assert str(project) not in written and "Client.java" not in written and "A.java" not in written
    assert not any("files" in row["payload"] for row in rows)
    _, rows, written = run(world, "redacted")
    files = [path for row in rows for path in row["payload"].get("files", [])]
    assert files and "Client" not in written and "Client.java" not in "".join(files)


def test_agent_rows_stay_when_the_condition_is_corrected_after_the_import(world):
    _, _, session = world
    run(world, "metadata-only")
    before = len(list(transcript_rows(session, START, END)))
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "control", "taskId": "signal"}))
    assert before and len(list(transcript_rows(session, START, END))) == before
