import hashlib
import json
import subprocess
import sys

import pytest

from studytrace.tracker_calibration import (
    CalibrationMismatch,
    CalibrationMissing,
    CalibrationToolError,
    blob_name,
    check,
    ensure,
    fingerprint,
    load_session_calibration,
    main,
    run_tool,
    snapshot,
)

SAVED = bytes(range(200)) * 5  # the calibration the session was recorded with
OTHER = b"the default calibration"


class FakeTracker:
    """Just enough of tobii_research's EyeTracker: it holds one calibration blob."""

    def __init__(self, blob, apply_takes_effect=True):
        self.blob, self.applied, self.apply_takes_effect = blob, [], apply_takes_effect

    def retrieve_calibration_data(self):
        return self.blob

    def apply_calibration_data(self, data):
        self.applied.append(data)
        if self.apply_takes_effect:
            self.blob = data


def test_fingerprint_is_the_sha256_and_size():
    assert fingerprint(b"abc") == {"sha256": hashlib.sha256(b"abc").hexdigest(), "bytes": 3}


def test_ensure_leaves_a_tracker_that_already_holds_the_calibration_alone():
    tracker = FakeTracker(SAVED)
    result = ensure(tracker, SAVED)
    assert tracker.applied == []
    assert result == {**fingerprint(SAVED), "reapplied": False}


def test_ensure_reapplies_the_saved_calibration_when_the_tracker_holds_another():
    tracker = FakeTracker(OTHER)
    result = ensure(tracker, SAVED)
    assert tracker.applied == [SAVED] and tracker.blob == SAVED
    assert result == {**fingerprint(SAVED), "reapplied": True}


def test_ensure_refuses_when_the_applied_calibration_does_not_read_back():
    tracker = FakeTracker(OTHER, apply_takes_effect=False)
    with pytest.raises(CalibrationMismatch, match="did not take effect"):
        ensure(tracker, SAVED)


def test_ensure_never_applies_an_empty_calibration():
    tracker = FakeTracker(OTHER)
    with pytest.raises(ValueError, match="empty"):
        ensure(tracker, b"")
    assert tracker.applied == []


def test_a_tracker_without_any_calibration_reads_as_empty_and_gets_the_saved_one():
    tracker = FakeTracker(None)
    assert ensure(tracker, SAVED)["reapplied"] is True


def test_snapshot_writes_the_live_calibration_and_never_overwrites(tmp_path):
    path = tmp_path / "calibration_tracker.bin"
    assert snapshot(FakeTracker(SAVED), path) == fingerprint(SAVED)
    assert path.read_bytes() == SAVED
    with pytest.raises(FileExistsError):
        snapshot(FakeTracker(OTHER), path)
    assert path.read_bytes() == SAVED


def test_check_only_reads_and_says_whether_the_calibration_matches():
    tracker = FakeTracker(OTHER)
    expected = hashlib.sha256(SAVED).hexdigest()
    assert check(tracker, expected) == {**fingerprint(OTHER), "matches": False}
    tracker.blob = SAVED
    assert check(tracker, expected) == {**fingerprint(SAVED), "matches": True}
    assert tracker.applied == []


def test_main_ensure_reads_the_blob_file_and_prints_json(tmp_path, capsys):
    blob_file = tmp_path / "saved.bin"
    blob_file.write_bytes(SAVED)
    tracker = FakeTracker(OTHER)
    assert main(["ensure", "--blob", str(blob_file)], tracker=tracker) == 0
    assert json.loads(capsys.readouterr().out) == {**fingerprint(SAVED), "reapplied": True}


def test_main_reports_a_failure_as_json_and_a_nonzero_exit(tmp_path, capsys):
    blob_file = tmp_path / "saved.bin"
    blob_file.write_bytes(SAVED)
    tracker = FakeTracker(OTHER, apply_takes_effect=False)
    assert main(["ensure", "--blob", str(blob_file)], tracker=tracker) == 1
    assert "did not take effect" in json.loads(capsys.readouterr().out)["error"]


def test_main_snapshot_and_check(tmp_path, capsys):
    out = tmp_path / "now.bin"
    tracker = FakeTracker(SAVED)
    assert main(["snapshot", "--out", str(out)], tracker=tracker) == 0
    assert json.loads(capsys.readouterr().out) == fingerprint(SAVED)
    assert main(["check", "--sha256", hashlib.sha256(SAVED).hexdigest()], tracker=tracker) == 0
    assert json.loads(capsys.readouterr().out)["matches"] is True


def completed(returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_run_tool_runs_the_module_in_its_own_process_and_parses_its_json():
    seen = {}

    def run(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return completed(0, json.dumps({"matches": True}))

    assert run_tool(["check", "--sha256", "ab"], timeout_s=7.0, run=run) == {"matches": True}
    assert seen["argv"] == [sys.executable, "-m", "studytrace.tracker_calibration", "check", "--sha256", "ab"]
    assert seen["kwargs"]["timeout"] == 7.0


def test_run_tool_raises_with_the_tools_own_message_on_failure():
    run = lambda argv, **kw: completed(1, json.dumps({"error": "did not take effect"}), "noise")  # noqa: E731
    with pytest.raises(CalibrationToolError, match="did not take effect"):
        run_tool(["ensure", "--blob", "x"], timeout_s=1.0, run=run)


def test_run_tool_names_a_crash_and_a_hang():
    crash = lambda argv, **kw: completed(1, "", "Traceback ... no tracker")  # noqa: E731
    with pytest.raises(CalibrationToolError, match="no tracker"):
        run_tool(["check", "--sha256", "ab"], timeout_s=1.0, run=crash)

    def hang(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    with pytest.raises(CalibrationToolError, match="did not answer within 2"):
        run_tool(["check", "--sha256", "ab"], timeout_s=2.0, run=hang)


# ---- the calibration a session was recorded with ----------------------------------------------


def write_session_calibration(
    session_dir, blob=SAVED, accepted=True, blob_field=True, blob_on_disk=True, blob_file=None
):
    raw = session_dir / "calibration_raw"
    raw.mkdir(parents=True, exist_ok=True)
    rel = f"calibration_raw/{blob_name('calibration.json')}"
    if blob_on_disk:
        (session_dir / rel).write_bytes(blob_file if blob_file is not None else blob)
    record = {"accepted": accepted}
    if blob_field:
        record["calibration_blob"] = {"file": rel, **fingerprint(blob)}
    (session_dir / "calibration.json").write_text(json.dumps(record))


def test_blob_name_follows_the_result_file_so_runs_never_share_one():
    assert blob_name("calibration.json") == "calibration_tracker_calibration.bin"
    assert blob_name("validation_post.json") == "validation_post_tracker_calibration.bin"


def test_the_sessions_calibration_is_loaded_and_checked_against_its_fingerprint(tmp_path):
    write_session_calibration(tmp_path)
    saved = load_session_calibration(tmp_path)
    assert saved.blob == SAVED and saved.accepted is True
    assert saved.file == tmp_path / "calibration_raw" / "calibration_tracker_calibration.bin"
    assert (saved.sha256, saved.bytes) == (fingerprint(SAVED)["sha256"], len(SAVED))


def test_a_session_without_a_calibration_says_to_calibrate_first(tmp_path):
    with pytest.raises(CalibrationMissing, match="studytrace calibrate"):
        load_session_calibration(tmp_path)


def test_a_calibration_recorded_without_a_fingerprint_must_be_redone(tmp_path):
    write_session_calibration(tmp_path, blob_field=False)
    with pytest.raises(CalibrationMissing, match="recalibrate"):
        load_session_calibration(tmp_path)


def test_a_missing_or_altered_blob_file_is_refused(tmp_path):
    write_session_calibration(tmp_path, blob_on_disk=False)
    with pytest.raises(CalibrationMissing, match="missing"):
        load_session_calibration(tmp_path)
    write_session_calibration(tmp_path, blob_file=SAVED + b"x")
    with pytest.raises(CalibrationMissing, match="does not match"):
        load_session_calibration(tmp_path)


def test_a_calibration_that_was_not_accepted_is_loaded_and_flagged(tmp_path):
    write_session_calibration(tmp_path, accepted=False)
    assert load_session_calibration(tmp_path).accepted is False
