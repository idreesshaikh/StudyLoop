"""The recorder folder: numbering, restarts, the session window, following a host, and StudyTrace reading it."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from studyagent import folder as folder_module
from studyagent.agents import Event
from studyagent.cli import check_folder
from studyagent.folder import EVENTS, RECORDER, STATE, FolderError, Target, Writer, alone, follow, host_status

START = 1_800_000_000_000
STUDYTRACE = Path(__file__).resolve().parents[2] / "studytrace" / "src"


def _target(tmp_path: Path, start: int = START) -> Target:
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True, exist_ok=True)
    return Target(session, "P01", "S01", "ai-assisted", "T1", start)


def _event(ms: int, session: str = "a", kind: str = "agent_turn") -> Event:
    return Event(kind, {"agent": "claude-code", "kind": "prompt", "role": "participant", "chars": 3}, ms, session)


def _rows(writer: Writer) -> list[dict]:
    return [json.loads(x) for x in writer.path.read_text().splitlines()]


def test_rows_are_study_events_numbered_from_zero_and_private(tmp_path):
    writer = Writer(_target(tmp_path), "metadata-only")
    assert writer.write([_event(START + 5), _event(START + 9, "b")]) == 2
    rows = _rows(writer)
    assert [r["seq"] for r in rows] == [0, 1]
    assert rows[0]["ts"] == "2027-01-15T08:00:00.005Z" and rows[0]["mono"] == 5
    assert rows[0]["sessionId"] == "P01-S01" and rows[0]["condition"] == "ai-assisted" and rows[0]["taskId"] == "T1"
    assert [r["payload"]["agentSession"] for r in rows] == [1, 2]
    assert rows[0]["source"] == RECORDER and rows[0]["v"] == 6
    assert os.stat(writer.path).st_mode & 0o777 == 0o600
    manifest = json.loads((writer.folder / "recorder.json").read_text())
    assert (
        manifest["recorder"] == RECORDER and manifest["content"] == "metadata-only" and manifest["events"] == [EVENTS]
    )


def test_a_restart_continues_the_numbers_and_the_agent_sessions(tmp_path):
    target = _target(tmp_path)
    first = Writer(target, "metadata-only")
    first.write(
        [_event(START + 1, "a"), _event(START + 2, "b")], adapters={"announced": ["a", "b"], "codexMain": ["b"]}
    )
    with first.path.open("ab") as handle:  # a crash in the middle of a row
        handle.write(b'{"v":6,"seq":2')
    with pytest.raises(FolderError, match="Another StudyAgent"):
        Writer(target, "metadata-only")  # while the first still runs
    first.close()
    second = Writer(target, "metadata-only")
    assert second.saved == {"announced": ["a", "b"], "codexMain": ["b"]}
    second.write([_event(START + 3, "b")])
    lines = second.path.read_text().splitlines()
    assert lines[2] == '{"v":6,"seq":2'  # the cut row stays a row of its own
    last = json.loads(lines[3])
    assert last["seq"] == 2 and last["payload"]["agentSession"] == 2  # the cut row took no number
    summary, problems = check_folder(target.session)
    assert summary["events"] == 3 and problems == ["row 3 is not JSON (cut off by a crash?)"]


def test_a_failed_write_numbers_nothing_so_the_retry_leaves_no_gap_and_no_duplicate(tmp_path, monkeypatch):
    writer = Writer(_target(tmp_path), "metadata-only")
    writer.write([_event(START + 1)])

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(folder_module.os, "fsync", full)
    with pytest.raises(OSError):
        writer.write([_event(START + 2)])
    monkeypatch.undo()
    real = os.write

    def half(fd, data):  # the disk fills in the middle of a row
        real(fd, bytes(data[: len(data) // 2]))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(folder_module.os, "write", half)
    with pytest.raises(OSError):
        writer.write([_event(START + 2)])
    monkeypatch.undo()
    writer.write([_event(START + 2)])  # the agent's retry
    assert [(r["seq"], r["mono"]) for r in _rows(writer)] == [(0, 1), (1, 2)]
    assert check_folder(writer.target.session)[1] == []


def test_agent_session_numbers_continue_past_rows_the_state_file_missed(tmp_path):
    target = _target(tmp_path)
    first = Writer(target, "metadata-only")
    first.write([_event(START + 1, "a"), _event(START + 2, "b")])
    first.close()
    (first.folder / STATE).unlink()  # a crash before the state was saved
    second = Writer(target, "metadata-only")
    second.write([_event(START + 3, "c")])
    assert [r["payload"]["agentSession"] for r in _rows(second)] == [1, 2, 3]


def test_a_held_agent_start_is_announced_again_after_a_restart(tmp_path):
    target = _target(tmp_path)
    writer = Writer(target, "metadata-only")
    meta = Event("agent_session_meta", {"agent": "claude-code", "kind": "session"}, START - 5, "early")
    writer.write([meta], adapters={"announced": ["early", "seen"], "codexMain": []})
    saved = json.loads((writer.folder / STATE).read_text())
    assert saved["announced"] == ["seen"]  # its start row is not written yet


def test_events_without_their_manifest_are_not_mixed_with_new_ones(tmp_path):
    target = _target(tmp_path)
    writer = Writer(target, "full")
    writer.write([_event(START + 1)])
    writer.close()
    (writer.folder / "recorder.json").unlink()
    with pytest.raises(FolderError, match="no readable recorder.json"):
        Writer(target, "metadata-only")


def test_only_events_inside_the_session_are_kept_and_an_early_agent_start_is_kept_with_its_first_event(tmp_path):
    writer = Writer(_target(tmp_path), "metadata-only")
    meta = Event("agent_session_meta", {"agent": "codex", "kind": "session"}, START - 60_000, "a")
    assert writer.write([meta, _event(START - 1, "a")]) == 0
    assert writer.write([_event(START + 10, "a"), _event(START + 99, "a")], until_ms=START + 50) == 2
    rows = _rows(writer)
    assert [r["type"] for r in rows] == ["agent_session_meta", "agent_turn"]
    assert rows[0]["mono"] == 10  # dated by the first event the session saw, never before the session
    assert writer.outside == 2


def test_a_folder_keeps_one_content_policy(tmp_path):
    target = _target(tmp_path)
    Writer(target, "metadata-only")
    with pytest.raises(FolderError, match="metadata-only content policy"):
        Writer(target, "full")


def test_links_are_refused(tmp_path):
    target = _target(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (target.session / RECORDER).symlink_to(elsewhere)
    with pytest.raises(FolderError, match="linked"):
        Writer(target, "metadata-only")


def test_recording_alone_makes_the_session_folder_and_checks_its_names(tmp_path):
    target = alone(tmp_path, "P01", "S02", "control")
    assert target.session == tmp_path / "P01" / "S02" and target.session.is_dir() and target.condition == "control"
    with pytest.raises(FolderError, match="participant"):
        alone(tmp_path, "../x", "S01")
    writer = Writer(target, "metadata-only")
    writer.write([_event(target.start_ms + 1)])
    writer.close()
    # Restarted into the same folder: the same start, so mono and the window do not move.
    assert alone(tmp_path, "P01", "S02", "control").start_ms == target.start_ms
    with pytest.raises(FolderError, match="condition 'control'"):
        alone(tmp_path, "P01", "S02", "treatment")


def _host(tmp_path: Path, **state) -> Path:
    session = tmp_path / "P07" / "S03"
    session.mkdir(parents=True)
    marker = {"participant": "P07", "session": "S03", "start_unix_ms": START, "startup_in_progress": True, **state}
    (session / "session.json").write_text(json.dumps(marker))
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": START}))
    return session


def test_following_a_studytrace_session(tmp_path):
    with pytest.raises(FolderError, match="no session.json"):
        follow(tmp_path / "P07" / "S03")
    session = _host(tmp_path)
    assert follow(session) is None  # still starting
    (session / "session.json").write_text(
        json.dumps({"participant": "P07", "session": "S03", "start_unix_ms": START, "startup_in_progress": False})
    )
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "ChatGPT", "taskId": "T2"}))
    target = follow(session)
    assert (target.session_id, target.condition, target.task, target.start_ms, target.follows) == (
        "P07-S03",
        "ChatGPT",
        "T2",
        START,
        True,
    )
    assert host_status(target) == "running"
    writer = Writer(target, "metadata-only")
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": START, "ended_unix_ms": START + 5}))
    assert host_status(target) == "stopped"
    # However late the recorder notices, nothing after the host's end is written.
    assert writer.write([_event(START + 4), _event(START + 6)], until_ms=START + 9) == 1 and writer.outside == 1
    with pytest.raises(FolderError, match="already stopped"):
        follow(session)
    (session / "session.json").unlink()
    assert host_status(target) == "unknown"


def test_a_session_json_for_another_session_is_refused(tmp_path):
    session = _host(tmp_path, participant="P99")
    with pytest.raises(FolderError, match="another session"):
        follow(session)


def test_studytrace_reads_the_folder_without_a_problem(tmp_path):
    """The contract test: StudyTrace's own reader, which knows nothing about StudyAgent, takes every row."""
    sys.path.insert(0, str(STUDYTRACE))
    try:
        from studytrace import recorders
    finally:
        sys.path.remove(str(STUDYTRACE))
    target = _target(tmp_path)
    (target.session / "metadata.json").write_text(
        json.dumps({"created_unix_ms": START, "ended_unix_ms": START + 60_000})
    )
    writer = Writer(target, "metadata-only")
    writer.write(
        [
            _event(START + 5),
            Event(
                "tool_call", {"agent": "codex", "kind": "tool_call", "tool": "shell", "success": True}, START + 7, "a"
            ),
        ]
    )
    readable = list(recorders.readable(target.session))
    assert [folder.name for folder, _ in readable] == [RECORDER]
    folder, manifest = readable[0]
    found = list(recorders.events(target.session, folder, manifest, START, START + 60_000))
    assert [problem for _, problem in found] == [None, None]
    assert recorders.recorder_warnings(target.session) == []
    rows = list(recorders.recorder_rows(target.session, START, START + 60_000))
    assert [(r[1], r[2]) for r in rows] == [(RECORDER, "agent_turn"), (RECORDER, "tool_call")]
    assert json.loads(rows[1][3])["tool"] == "shell"
