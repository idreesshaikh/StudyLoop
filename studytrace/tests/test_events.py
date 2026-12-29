import json
import time
from pathlib import Path

import pytest

from studytrace.events import EVENT_NAMES, EventLog


def test_event_vocabulary_contains_only_video_sync_markers():
    assert EVENT_NAMES == frozenset(
        {"SYNC_MARKER_START", "SYNC_MARKER_END", "ACCURACY_CHECK_START", "ACCURACY_CHECK_END"}
    )


def test_event_log_rejects_researcher_annotations(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl")
    with pytest.raises(ValueError):
        log.log("TASK_STARTED", "participant sat down")
    assert not (tmp_path / "events.jsonl").exists()


def test_event_log_is_durable_before_close(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.log("SYNC_MARKER_START", "flash timestamps")

    with path.open(encoding="utf-8") as other:
        rows = [json.loads(line) for line in other]
    assert [row["name"] for row in rows] == ["SYNC_MARKER_START"]
    assert rows[0]["note"] == "flash timestamps"


def test_event_has_required_fields_and_current_time(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl")
    before = time.time() * 1000
    row = log.log("SYNC_MARKER_END")
    after = time.time() * 1000

    assert set(row) == {"name", "unix_ms", "mono_ns", "note"}
    assert before - 1 <= row["unix_ms"] <= after + 1
    assert row["note"] == ""


def test_event_mono_ns_non_decreasing(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl")
    rows = [log.log("SYNC_MARKER_START", str(i)) for i in range(50)]
    monos = [row["mono_ns"] for row in rows]
    assert monos == sorted(monos)


def test_notes_with_newlines_and_unicode_stay_one_line(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    note = "line one\nline two ü ✓"
    log.log("SYNC_MARKER_START", note)
    log.log("SYNC_MARKER_END", "end")

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["note"] == note


def test_marker_rows_roundtrip_and_order(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.log("SYNC_MARKER_START")
    log.log("SYNC_MARKER_END")

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["name"] for row in rows] == ["SYNC_MARKER_START", "SYNC_MARKER_END"]


def test_log_creates_missing_parent_folder(tmp_path: Path):
    log = EventLog(tmp_path / "P001" / "S01" / "events.jsonl")
    log.log("SYNC_MARKER_START")
    assert (tmp_path / "P001" / "S01" / "events.jsonl").exists()
