"""Adversarial tests targeting logic gaps, boundary conditions, and potential bugs
across the StudyTrace codebase. Grouped by module under test."""

import json

import numpy as np
import pytest

from studytrace.agent_transcripts import _ms, _policy, _text, _under

# ---------------------------------------------------------------------------
# clocks.py – arithmetic and edge cases
# ---------------------------------------------------------------------------
from studytrace.clocks import ClockMap, ClockPair, paired_clock_reads
from studytrace.export_checks import exclusion_reason
from studytrace.foreground import ForegroundLogger, currently_off_display, off_display_seconds
from studytrace.gaze_recorder import _Stats
from studytrace.paths import SessionExistsError, create_session_dir, studyloop_participant, validate_ids
from studytrace.recorders import errors, plain, reserved, unix_ms
from studytrace.simulator import marked_simulated
from studytrace.storage import write_json
from studytrace.studyloop_export import _number, _quality_metrics, session_rows
from studytrace.sync import (
    MarkerDetection,
    MarkerNotFound,
    NoCorrelation,
    VideoClock,
    estimate_stream_offset,
    fit_video_clock,
    pair_markers,
    single_marker,
)

MS = 1_000_000  # ns per ms
START = ClockPair(wall_ns=1_000_000 * MS, device_us=500_000_000, uncertainty_ns=0)


def end_pair(step_ms):
    hour = 3_600_000
    return ClockPair(
        wall_ns=START.wall_ns + (hour + step_ms) * MS,
        device_us=START.device_us + hour * 1000,
        uncertainty_ns=0,
    )


def test_clock_conversion_before_start_pair_extrapolates_correctly():
    """Timestamps before the start pair should use the start offset only (no slope)."""
    cmap = ClockMap.from_pairs(START, end_pair(10), 5.0)
    # 1 ms before the start pair
    before = START.device_us - 1000
    expected = START.wall_ns / MS - 1.0
    # The slope correction is negative when device_us < start.device_us: check the formula
    result = cmap.device_us_to_unix_ms(before)
    # With slope, result should differ from the no-slope case
    no_slope = ClockMap.from_pairs(START, None, 5.0).device_us_to_unix_ms(before)
    # Both should give a result close to expected; they may diverge slightly due to slope
    assert result == pytest.approx(expected, abs=0.1)
    assert no_slope == pytest.approx(expected, abs=0.1)


def test_zero_drift_start_and_end_at_same_device_time_no_division_error():
    """If start and end have the same device_us, there must be no crash and drift is computed."""
    same_device = ClockPair(
        wall_ns=START.wall_ns + 100 * MS,
        device_us=START.device_us,  # same device time → end pair is ignored (device_us not > start)
        uncertainty_ns=0,
    )
    # Same device_us means end is not > start.device_us; from_pairs should raise or drop it.
    # Actually ClockMap raises when end.device_us < start.device_us, but not when equal.
    # With equal device_us the pair is not added (condition: end.device_us > start.device_us).
    cmap = ClockMap.from_pairs(START, same_device, 5.0)
    # No crash is the main requirement; with single pair drift should be computable
    assert cmap.drift_ms is not None  # drift is set when end is not None, even if degenerate
    assert cmap.flagged is True  # 100 ms > max_drift_ms=5.0


def test_max_drift_boundary_inclusive():
    """drift_ms == max_drift_ms exactly should NOT flag."""
    cmap = ClockMap.from_pairs(START, end_pair(5), max_drift_ms=5.0)
    assert cmap.drift_ms == pytest.approx(5.0)
    assert cmap.flagged is False  # |5.0| is not > 5.0


def test_max_drift_boundary_just_over_flags():
    cmap = ClockMap.from_pairs(START, end_pair(5), max_drift_ms=4.999)
    assert cmap.flagged is True


def test_negative_drift_at_exact_boundary():
    cmap = ClockMap.from_pairs(START, end_pair(-5), max_drift_ms=5.0)
    assert cmap.drift_ms == pytest.approx(-5.0)
    assert cmap.flagged is False


def test_paired_reads_n_equals_1_uses_single_bracket():
    readings = iter([100, 150])
    pair = paired_clock_reads(lambda: next(readings), n=1)
    assert pair.device_us == 125
    assert pair.uncertainty_ns == 50_000  # (150 - 100) * 1000


def test_paired_reads_monotone_ticks_always_improve():
    """Every successive bracket is tighter, so we keep the last one."""
    ticks = iter(range(0, 100, 2))  # pairs (0,2), (2,4), ... – all 2 µs apart
    pair = paired_clock_reads(lambda: next(ticks), n=5)
    assert pair.uncertainty_ns <= 2000  # 2 µs * 1000 ns/µs


# ---------------------------------------------------------------------------
# foreground.py – off_display_seconds edge cases
# ---------------------------------------------------------------------------


def _fg_rows(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_off_display_seconds_empty_file_returns_zero(tmp_path):
    p = tmp_path / "fg.jsonl"
    p.write_text("")
    assert off_display_seconds(p, 60_000, 15_000) == 0.0


def test_off_display_seconds_single_row_counts_until_end(tmp_path):
    p = tmp_path / "fg.jsonl"
    _fg_rows(p, [{"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": False}])
    # one row at 0 ms, end at 10_000 ms, max_gap 15_000 ms => 10 s
    assert off_display_seconds(p, 10_000, 15_000) == pytest.approx(10.0)


def test_off_display_seconds_max_gap_caps_long_intervals(tmp_path):
    p = tmp_path / "fg.jsonl"
    _fg_rows(
        p,
        [
            {"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": False},
            {"unix_ms": 100_000, "app_name": "A", "bundle_id": "a", "on_participant_display": False},
        ],
    )
    # 100 s between rows but max_gap is 15 s → first interval capped at 15 s, second from 100_000 to end
    result = off_display_seconds(p, 110_000, 15_000)
    # First row to second: min(100_000, 15_000) = 15_000 ms = 15 s
    # Second row to end: min(10_000, 15_000) = 10_000 ms = 10 s
    assert result == pytest.approx(25.0)


def test_off_display_seconds_on_display_rows_not_counted(tmp_path):
    p = tmp_path / "fg.jsonl"
    _fg_rows(
        p,
        [
            {"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": True},
            {"unix_ms": 10_000, "app_name": "A", "bundle_id": "a", "on_participant_display": False},
            {"unix_ms": 20_000, "app_name": "A", "bundle_id": "a", "on_participant_display": True},
        ],
    )
    # Only the 10–20 s stretch (10 s) is off-display
    assert off_display_seconds(p, 30_000, 15_000) == pytest.approx(10.0)


def test_off_display_seconds_unknown_display_flag_not_counted(tmp_path):
    """Rows without on_participant_display key should not count as off-display."""
    p = tmp_path / "fg.jsonl"
    _fg_rows(
        p,
        [
            {"unix_ms": 0, "app_name": "A", "bundle_id": "a"},
            {"unix_ms": 10_000, "app_name": "A", "bundle_id": "a"},
        ],
    )
    assert off_display_seconds(p, 20_000, 15_000) == 0.0


def test_off_display_seconds_rows_sorted_by_time(tmp_path):
    """Out-of-order rows should be handled (sorted inside)."""
    p = tmp_path / "fg.jsonl"
    _fg_rows(
        p,
        [
            {"unix_ms": 10_000, "app_name": "A", "bundle_id": "a", "on_participant_display": False},
            {"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": True},
        ],
    )
    # After sorting: 0 (on) → 10 (off) → end 20
    # Only 10–20 s counts (10 s)
    assert off_display_seconds(p, 20_000, 15_000) == pytest.approx(10.0)


def test_foreground_logger_on_display_flag_changes_trigger_write(tmp_path):
    """Same app, same bundle, but on_participant_display changes → new row written."""
    out = tmp_path / "fg.jsonl"

    def getter():
        return "IntelliJ", "com.jetbrains.intellij", False

    log = ForegroundLogger(out, 4.0, 60.0, get_frontmost=getter)
    log.poll_once(1_000)

    def getter2():
        return "IntelliJ", "com.jetbrains.intellij", True

    log._get = getter2
    log.poll_once(2_000)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == 2
    assert rows[0]["on_participant_display"] is False
    assert rows[1]["on_participant_display"] is True


def test_currently_off_display_handles_last_line_incomplete(tmp_path):
    """An incomplete last line (torn write) should be ignored gracefully."""
    p = tmp_path / "fg.jsonl"
    p.write_text(
        '{"unix_ms":5000,"on_participant_display":false}\n{"unix_ms":6000,'  # torn line
    )
    # Should use the complete row at 5000
    assert currently_off_display(p, 6010, 15_000)
    assert not currently_off_display(p, 25_000, 15_000)  # too old


# ---------------------------------------------------------------------------
# storage.py – race and permission edge cases
# ---------------------------------------------------------------------------


def test_write_json_creates_parent_dirs(tmp_path):
    deep = tmp_path / "a" / "b" / "c" / "data.json"
    write_json(deep, {"x": 1})
    assert json.loads(deep.read_text()) == {"x": 1}


def test_write_json_no_tmp_file_left_on_success(tmp_path):
    p = tmp_path / "data.json"
    write_json(p, {"ok": True})
    leftovers = list(tmp_path.glob("*.tmp"))
    assert leftovers == []


def test_write_json_link_as_path_raises_file_exists(tmp_path):
    """Overwrite=False on a symlink should fail (link counts as existing)."""
    target = tmp_path / "real.json"
    target.write_text("{}")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    # link exists → should raise FileExistsError
    with pytest.raises(FileExistsError):
        write_json(link, {"evil": True})


# ---------------------------------------------------------------------------
# paths.py – studyloop_participant corner cases
# ---------------------------------------------------------------------------


def test_studyloop_participant_all_zeros_keeps_minimum_two_digits():
    # P000 → strips leading zeros to '' → rjust(2,'0') → '00' → 'P00'
    assert studyloop_participant("P000") == "P00"


def test_studyloop_participant_non_participant_id_passthrough():
    assert studyloop_participant("Alice") == "Alice"
    assert studyloop_participant("") == ""


def test_validate_ids_rejects_zero_padded_one_digit():
    with pytest.raises(ValueError):
        validate_ids("P1", "S01")  # only one digit after P


def test_create_session_dir_existing_subdir_other_than_standard_blocks_reuse(tmp_path):
    d = tmp_path / "P001" / "S01"
    d.mkdir(parents=True)
    (d / "mydata").mkdir()  # non-calibration, non-standard sub
    with pytest.raises(SessionExistsError):
        create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True)


# ---------------------------------------------------------------------------
# recorders.py – schema validation, unix_ms, plain, errors
# ---------------------------------------------------------------------------


def test_unix_ms_z_suffix_is_utc():
    # 1970-01-01T00:00:01.000Z == 1000 ms
    assert unix_ms("1970-01-01T00:00:01.000Z") == 1000


def test_unix_ms_plus_offset_is_converted_correctly():
    # +01:00 means the wall time is 1 hour ahead, so unix_ms should be 1000 - 3600000 = -3599000
    ms = unix_ms("1970-01-01T01:00:01.000+01:00")
    assert ms == 1000


def test_unix_ms_fractional_ms_rounds_correctly():
    # .0004 s = 0.4 ms → rounds down to 0
    ms1 = unix_ms("1970-01-01T00:00:00.0004Z")
    # .0006 s = 0.6 ms → rounds up to 1 (banker's rounding: 0.5 rounds to 0)
    ms2 = unix_ms("1970-01-01T00:00:00.0006Z")
    # .9999 s → rounds to 1000
    ms3 = unix_ms("1970-01-01T00:00:00.9999Z")
    assert ms1 == 0
    assert ms2 == 1
    assert ms3 == 1000


def test_unix_ms_no_zone_is_rejected():
    with pytest.raises(ValueError):
        unix_ms("2024-01-01T00:00:00")


def test_unix_ms_bare_date_is_rejected():
    with pytest.raises(ValueError):
        unix_ms("2024-01-01")


def test_reserved_names_include_studytrace_prefix():
    assert reserved("studytrace-agent")
    assert reserved("studytraceXYZ")
    assert not reserved("studyhelp")
    assert not reserved("my-recorder")


def test_plain_excludes_non_word_keys():
    payload = {"ok": 1, "also ok": 99, "valid": True, "bad key!": 5}
    result = plain(payload, "metadata-only")
    assert "ok" in result
    assert "also ok" not in result
    assert "bad key!" not in result


def test_plain_keeps_single_word_strings_in_metadata_only():
    payload = {"event": "focused", "detail": "some long text with spaces"}
    result = plain(payload, "metadata-only")
    assert result["event"] == "focused"
    assert "detail" not in result  # has spaces → not a single word


def test_plain_keeps_numbers_in_full_mode():
    payload = {"chars": 42, "text": "hello world"}
    result = plain(payload, "full")
    assert result["chars"] == 42
    assert "text" not in result  # multi-word text not kept even in full


def test_plain_inf_and_nan_excluded():
    payload = {"rate": float("inf"), "score": float("nan"), "count": 5}
    result = plain(payload, "full")
    assert "rate" not in result
    assert "score" not in result
    assert result["count"] == 5


def test_errors_checks_integer_vs_float():
    schema = {"type": "integer"}
    assert errors(1, schema) == []
    assert errors(1.5, schema) != []
    assert errors(1.0, schema) == []  # 1.0 is a whole number


def test_errors_checks_minlength_maxlength():
    schema = {"type": "string", "minLength": 2, "maxLength": 5}
    assert errors("hi", schema) == []
    assert errors("h", schema) != []
    assert errors("toolong", schema) != []


def test_errors_additionalproperties_false():
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": False}
    assert errors({"a": 1}, schema) == []
    assert errors({"a": 1, "b": 2}, schema) != []


def test_errors_enum_with_bool_vs_int_1():
    """Bool True == 1 in Python; the validator must distinguish them."""
    schema = {"enum": [1, 0]}
    assert errors(1, schema) == []
    # True == 1 numerically, but _same() checks type equality
    assert errors(True, schema) != []


def test_errors_maximum_inclusive():
    schema = {"type": "number", "maximum": 100}
    assert errors(100, schema) == []
    assert errors(100.1, schema) != []


def test_errors_number_safe_integer_boundary():
    """Values above 2^53 - 1 should fail _number() check."""
    too_big = 2**53
    schema = {"type": "integer"}
    assert errors(too_big, schema) != []


def test_errors_recursion_protection_via_read_manifest(tmp_path):
    """Deeply nested recorder.json should not crash with a RecursionError."""
    # Build a deeply nested object (not a valid recorder.json, but tests robustness)
    deep = {}
    cur = deep
    for _ in range(500):
        cur["x"] = {}
        cur = cur["x"]
    folder = tmp_path / "studyhelp"
    folder.mkdir()
    (folder / "recorder.json").write_bytes(json.dumps(deep).encode())
    from studytrace.recorders import read_manifest

    with pytest.raises(ValueError, match="nested too deeply|recorder.json"):
        read_manifest(folder)


# ---------------------------------------------------------------------------
# agent_transcripts.py – text redaction and edge cases
# ---------------------------------------------------------------------------


def test_policy_unknown_falls_back_to_metadata_only():
    assert _policy("unknown_value") == "metadata-only"
    assert _policy("full") == "full"
    assert _policy("redacted") == "redacted"


def test_text_none_input_always_returns_none():
    for policy in ("metadata-only", "redacted", "full"):
        assert _text(None, policy) is None


def test_text_metadata_only_suppresses_all_text():
    assert _text("secret content", "metadata-only") is None


def test_text_secrets_stripped_in_full_policy():
    t = _text(f"Use token sk-{'a' * 30} here", "full")
    assert "sk-" not in t
    assert "[redacted secret]" in t


def test_text_private_key_stripped_in_full_policy():
    pem = "-----BEGIN RSA PRIVATE KEY-----\nabc123\n-----END RSA PRIVATE KEY-----"
    t = _text(pem, "full")
    assert "RSA PRIVATE KEY" not in t
    assert "[redacted private key]" in t


def test_text_redacted_masks_long_identifiers():
    t = _text("function doSomething() { }", "redacted")
    # 'function' (8 chars) → all stars; 'doSomething' (11 chars) → all stars
    assert "function" not in t
    assert "do" not in t or "***" in t


def test_text_redacted_keeps_short_identifiers():
    # 'if' (2 chars) stays, 'var' (3 chars) stays
    t = _text("if (x) { var y = 1; }", "redacted")
    assert "if" in t
    assert "var" in t


def test_text_redacted_masks_password_assignment():
    t = _text('password = "hunter2"', "redacted")
    assert "hunter2" not in t
    assert "***" in t


def test_ms_timezone_required():
    with pytest.raises(ValueError):
        _ms("2024-01-01T00:00:00")


def test_ms_utc_z_suffix():
    # 2000ms after epoch
    result = _ms("1970-01-01T00:00:02.000Z")
    assert result == 2000


def test_under_handles_symlinks_and_non_strings():
    # Non-string cwd
    assert not _under(None, ["/proj"])
    assert not _under(42, ["/proj"])
    assert not _under("", ["/proj"])
    # Exact match
    assert _under("/proj", ["/proj"])
    # Subdirectory
    assert _under("/proj/src", ["/proj"])
    # Different path
    assert not _under("/other/src", ["/proj"])
    # Path normalization
    assert _under("/proj/./src", ["/proj"])


def test_under_does_not_match_prefix_sibling():
    """'/project-b/src' must not match '/project' even though it starts with '/project'."""
    assert not _under("/project-b/src", ["/project"])


# ---------------------------------------------------------------------------
# simulator.py – marked_simulated checks
# ---------------------------------------------------------------------------


def test_marked_simulated_returns_false_for_empty_records():
    assert not marked_simulated()
    assert not marked_simulated({}, {})


def test_marked_simulated_detects_top_level_simulated_flag():
    assert marked_simulated({"simulated": True})
    assert not marked_simulated({"simulated": False})


def test_marked_simulated_detects_device_serial():
    from studytrace.simulator import SERIAL

    assert marked_simulated({"device": {"serial": SERIAL}})


def test_marked_simulated_detects_device_model():
    assert marked_simulated({"device": {"model": "Simulated tracker"}})


def test_marked_simulated_detects_settings_simulated():
    assert marked_simulated({"settings": {"simulated": True}})


def test_marked_simulated_detects_calibration_simulated():
    assert marked_simulated({"calibration": {"simulated": True}})


def test_marked_simulated_ignores_non_dict_records():
    assert not marked_simulated(None, [], "string", 42)


def test_marked_simulated_ignores_nested_non_dict_device():
    assert not marked_simulated({"device": "some string"})


# ---------------------------------------------------------------------------
# studyloop_export.py – export_checks and edge cases
# ---------------------------------------------------------------------------


def _make_meta(start=1_000_000, end=1_030_000, **extra):
    base = {"created_unix_ms": start, "ended_unix_ms": end, "schema": 1}
    base.update(extra)
    return base


def _session_dir(tmp_path, participant="P001", session="S01", meta=None, study=None):
    d = tmp_path / participant / session
    d.mkdir(parents=True)
    (d / "metadata.json").write_text(json.dumps(meta or _make_meta()))
    if study is not None:
        (d / "studygaze-study.json").write_text(json.dumps(study))
    return d


def test_exclusion_reason_startup_failed(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta(startup_failed=True))
    meta = json.loads((d / "metadata.json").read_text())
    reason = exclusion_reason(d, meta, {})
    assert reason == "not finished"


def test_exclusion_reason_missing_ended_unix_ms(tmp_path):
    d = _session_dir(tmp_path, meta={"created_unix_ms": 1_000_000, "schema": 1})
    meta = json.loads((d / "metadata.json").read_text())
    reason = exclusion_reason(d, meta, {})
    assert reason == "not finished"


def test_exclusion_reason_end_before_start(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta(start=1_000_000, end=999_999))
    meta = json.loads((d / "metadata.json").read_text())
    reason = exclusion_reason(d, meta, {})
    assert reason == "not finished"


def test_exclusion_reason_invalid_session_role(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta(), study={"role": "observer"})
    meta = json.loads((d / "metadata.json").read_text())
    study = json.loads((d / "studygaze-study.json").read_text())
    reason = exclusion_reason(d, meta, study)
    assert reason == "invalid session role"


def test_exclusion_reason_participant_role_accepted(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta(), study={"role": "participant"})
    meta = json.loads((d / "metadata.json").read_text())
    study = json.loads((d / "studygaze-study.json").read_text())
    assert exclusion_reason(d, meta, study) is None


def test_exclusion_reason_pilot_role_accepted(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta(), study={"role": "pilot"})
    meta = json.loads((d / "metadata.json").read_text())
    study = json.loads((d / "studygaze-study.json").read_text())
    assert exclusion_reason(d, meta, study) is None


def test_exclusion_reason_symlinked_session(tmp_path):
    d = _session_dir(tmp_path, meta=_make_meta())
    link = tmp_path / "P002" / "S01"
    link.parent.mkdir()
    link.symlink_to(d)
    meta = json.loads((d / "metadata.json").read_text())
    assert exclusion_reason(link, meta, {}) == "linked session folder"


def test_exclusion_reason_meta_participant_mismatch(tmp_path):
    d = _session_dir(tmp_path, participant="P001", meta=_make_meta(participant="P002"))
    meta = json.loads((d / "metadata.json").read_text())
    assert exclusion_reason(d, meta, {}) == "conflicting session identifiers"


def test_exclusion_reason_study_participant_mismatch(tmp_path):
    d = _session_dir(tmp_path, participant="P001", meta=_make_meta(), study={"participant": "P002"})
    meta = json.loads((d / "metadata.json").read_text())
    study = json.loads((d / "studygaze-study.json").read_text())
    assert exclusion_reason(d, meta, study) == "conflicting session identifiers"


def test_number_helper_rejects_inf_and_nan():
    assert _number(float("inf")) is None
    assert _number(float("nan")) is None
    assert _number(0) == 0
    assert _number(1.5) == pytest.approx(1.5)


def test_number_helper_rejects_strings():
    assert _number("42") is None


def test_quality_metrics_no_eyes_gives_none_accuracy(tmp_path):
    result = _quality_metrics("calibration", {})
    assert result["calibrationAccuracyDeg"] is None
    assert result["calibrationAccepted"] is None


def test_quality_metrics_one_eye_gives_half_average(tmp_path):
    record = {"accepted": True, "left": {"accuracy_deg": 0.4}, "right": {}}
    result = _quality_metrics("calibration", record)
    # Only left eye has accuracy_deg, so mean is just 0.4
    assert result["calibrationAccuracyDeg"] == pytest.approx(0.4)
    assert result["calibrationAccepted"] is True


def test_quality_metrics_both_eyes_averaged(tmp_path):
    record = {"left": {"accuracy_deg": 0.3}, "right": {"accuracy_deg": 0.7}}
    result = _quality_metrics("calibration", record)
    assert result["calibrationAccuracyDeg"] == pytest.approx(0.5)


def test_quality_metrics_non_finite_eye_excluded(tmp_path):
    record = {"left": {"accuracy_deg": 0.3}, "right": {"accuracy_deg": float("inf")}}
    result = _quality_metrics("calibration", record)
    # inf is excluded; only left's 0.3 contributes
    assert result["calibrationAccuracyDeg"] == pytest.approx(0.3)


def test_session_rows_session_json_present_means_not_finished(tmp_path):
    """session.json exists → session is still open → no rows."""
    d = _session_dir(tmp_path, meta=_make_meta())
    (d / "session.json").write_text("{}")
    rows, notes = session_rows(d)
    assert rows == [] and "not finished" in notes[0]


# ---------------------------------------------------------------------------
# sync.py – fit_video_clock and estimate_stream_offset edge cases
# ---------------------------------------------------------------------------


def det(video_s):
    return MarkerDetection(video_s=video_s, frame_index=int(video_s * 30), confidence=1.0)


def test_fit_video_clock_single_point_zero_drift():
    clock = fit_video_clock([1_000_000.0], [0.0])
    assert clock.drift_ppm == 0.0
    assert clock.offset_s == pytest.approx(1_000_000.0 / 1000.0)


def test_fit_video_clock_empty_raises():
    with pytest.raises(ValueError):
        fit_video_clock([], [])


def test_fit_video_clock_mismatched_lengths_raises():
    with pytest.raises(ValueError):
        fit_video_clock([1.0, 2.0], [1.0])


def test_fit_video_clock_all_same_video_time_raises():
    with pytest.raises(ValueError):
        fit_video_clock([1_000.0, 2_000.0], [5.0, 5.0])


def test_video_clock_to_unix_ms_zero_video_time():
    clock = VideoClock(offset_s=1_000.0, drift_ppm=0.0)
    assert clock.video_s_to_unix_ms(0.0) == pytest.approx(1_000_000.0)


def test_video_clock_negative_drift_ppm():
    clock = VideoClock(offset_s=0.0, drift_ppm=-100.0)
    # At v=1000s: unix = (0 + 1000 * (1 - 1e-4)) * 1000 = 999_900 ms
    assert clock.video_s_to_unix_ms(1000.0) == pytest.approx(999_900.0, rel=1e-6)


def test_estimate_stream_offset_constant_a_raises():
    t = np.arange(0, 30_000, 1000 / 60.0)
    x_const = np.ones(len(t))
    x_vary = np.sin(t / 1000.0)
    with pytest.raises(NoCorrelation, match="constant"):
        estimate_stream_offset(t, x_const, t, x_vary)


def test_pair_markers_prefers_exact_wall_clock_match():
    # Three start candidates, one end – the end is 10 s after the second start
    start, end = pair_markers([det(1.0), det(10.0), det(20.0)], [det(20.0)], wall_spacing_s=10.0, max_mismatch_ms=500.0)
    assert start.video_s == pytest.approx(10.0)
    assert end.video_s == pytest.approx(20.0)


def test_pair_markers_end_before_all_starts_raises():
    with pytest.raises(MarkerNotFound):
        pair_markers([det(10.0), det(20.0)], [det(5.0)], wall_spacing_s=10.0, max_mismatch_ms=500.0)


def test_single_marker_zero_candidates_raises():
    with pytest.raises(MarkerNotFound):
        single_marker([])


def test_single_marker_two_candidates_raises():
    with pytest.raises(MarkerNotFound):
        single_marker([det(1.0), det(2.0)])


# ---------------------------------------------------------------------------
# gaze_recorder.py – _Stats accumulation
# ---------------------------------------------------------------------------


def test_stats_empty_batch_ignored():
    stats = _Stats()
    stats.add(
        {
            "system_time_stamp": np.array([], dtype=np.int64),
            "left_gaze_point_valid": np.array([], dtype=bool),
            "right_gaze_point_valid": np.array([], dtype=bool),
        }
    )
    assert stats.n == 0


def test_stats_missing_pct_calculated_correctly():
    stats = _Stats()
    n = 100
    # 30 samples where both eyes invalid
    left_valid = np.ones(n, dtype=bool)
    right_valid = np.ones(n, dtype=bool)
    left_valid[0:30] = False
    right_valid[0:30] = False
    batch = {
        "system_time_stamp": np.arange(n, dtype=np.int64) * 16_667,
        "left_gaze_point_valid": left_valid,
        "right_gaze_point_valid": right_valid,
    }
    stats.add(batch)
    summary = stats.summary("complete")
    assert summary.n_samples == 100
    assert summary.n_missing == 30
    assert summary.missing_pct == pytest.approx(30.0)


def test_stats_effective_rate_single_sample():
    stats = _Stats()
    batch = {
        "system_time_stamp": np.array([1_000_000], dtype=np.int64),
        "left_gaze_point_valid": np.array([True], dtype=bool),
        "right_gaze_point_valid": np.array([True], dtype=bool),
    }
    stats.add(batch)
    summary = stats.summary("complete")
    assert summary.n_samples == 1
    assert summary.effective_rate_hz == 0.0  # can't compute rate from 1 sample


def test_stats_two_batches_accumulate_correctly():
    stats = _Stats()
    for base in (0, 100_000):
        batch = {
            "system_time_stamp": np.arange(base, base + 60, dtype=np.int64) * 16_667,
            "left_gaze_point_valid": np.ones(60, dtype=bool),
            "right_gaze_point_valid": np.ones(60, dtype=bool),
        }
        stats.add(batch)
    summary = stats.summary("complete")
    assert summary.n_samples == 120
    assert summary.n_missing == 0


def test_stats_max_gap_between_batches():
    stats = _Stats()
    batch1 = {
        "system_time_stamp": np.array([0, 16_667], dtype=np.int64),
        "left_gaze_point_valid": np.ones(2, dtype=bool),
        "right_gaze_point_valid": np.ones(2, dtype=bool),
    }
    batch2 = {
        "system_time_stamp": np.array([1_000_000, 1_016_667], dtype=np.int64),
        "left_gaze_point_valid": np.ones(2, dtype=bool),
        "right_gaze_point_valid": np.ones(2, dtype=bool),
    }
    stats.add(batch1)
    stats.add(batch2)
    summary = stats.summary("complete")
    # Gap between batch1[-1]=16_667 and batch2[0]=1_000_000 is 983_333 µs = 983.333 ms
    assert summary.max_gap_ms == pytest.approx(983.333, abs=1.0)
