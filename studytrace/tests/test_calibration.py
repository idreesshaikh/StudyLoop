import json
import math
from pathlib import Path

import numpy as np
import pytest

from studytrace.calibration import (
    CalibrationRecord,
    EyeMetrics,
    TargetResult,
    accuracy_by_region,
    needs_recalibration,
    screen_region,
    systematic_offset,
    write_calibration_json,
)
from studytrace.device import DeviceInfo

GOOD = EyeMetrics(accuracy_deg=0.5, precision_rms_s2s_deg=0.1, precision_std_deg=0.2, data_loss_pct=1.0)


def metrics(**kw):
    base = dict(accuracy_deg=0.5, precision_rms_s2s_deg=0.1, precision_std_deg=0.2, data_loss_pct=1.0)
    base.update(kw)
    return EyeMetrics(**base)


def make_record(**kw) -> CalibrationRecord:
    base = dict(
        participant="P000",
        session="S01",
        timestamp_unix_ms=1_794_569_000_000,
        device=DeviceInfo(
            "Tobii Pro Spark", "TPE01-TEST", "b05c12f988", 60.0, (597.0, 336.0), "tobii-prp://TPE01-TEST"
        ),
        display={"name": "DELL P2725QE", "width_mm": 597.0, "height_mm": 336.0, "scale": 2.0},
        viewing_distance_cm=65.0,
        settings={"n_calibration_points": 9, "n_validation_points": 9},
        left=GOOD,
        right=GOOD,
        targets=[TargetResult(0.1, 0.1, (0.3, -0.1), 0.32, "left")],
        attempts=1,
        accepted=True,
        software_versions={"python": "3.10.19", "titta": "2.2.2", "TittaPy": "2.1.0", "psychopy": "2026.2.5"},
    )
    base.update(kw)
    return CalibrationRecord(**base)


# ---- needs_recalibration -------------------------------------------------------------------


def test_needs_recalibration_true_when_accuracy_poor():
    assert needs_recalibration(metrics(accuracy_deg=1.4), GOOD, max_accuracy_deg=1.0, max_data_loss_pct=20.0) is True


def test_needs_recalibration_false_when_both_eyes_good():
    assert needs_recalibration(GOOD, GOOD, max_accuracy_deg=1.0, max_data_loss_pct=20.0) is False


def test_needs_recalibration_true_when_data_loss_high():
    assert needs_recalibration(GOOD, metrics(data_loss_pct=25.0), max_accuracy_deg=1.0, max_data_loss_pct=20.0) is True


def test_needs_recalibration_true_when_an_eye_has_no_accuracy():
    assert (
        needs_recalibration(GOOD, metrics(accuracy_deg=math.nan), max_accuracy_deg=1.0, max_data_loss_pct=20.0) is True
    )


def test_needs_recalibration_boundary_is_inclusive_of_the_limit():
    assert needs_recalibration(metrics(accuracy_deg=1.0), GOOD, max_accuracy_deg=1.0, max_data_loss_pct=20.0) is False


# ---- systematic_offset ---------------------------------------------------------------------


def _target(dx, dy):
    return TargetResult(0.5, 0.5, (dx, dy), math.hypot(dx, dy))


def test_systematic_offset_separates_bias_from_scatter():
    result = systematic_offset(
        [_target(0.5, 0.0), _target(0.52, 0.0), _target(0.48, 0.0), _target(0.5, 0.05), _target(0.5, -0.05)]
    )
    assert result.mean_dx_deg == pytest.approx(0.5, abs=0.01)
    assert result.mean_dy_deg == pytest.approx(0.0, abs=0.01)
    assert result.sd_deg < 0.06
    assert result.bias_deg == pytest.approx(0.5, abs=0.01)


def test_random_error_has_no_bias_but_large_scatter():
    result = systematic_offset([_target(0.5, 0), _target(-0.5, 0), _target(0, 0.5), _target(0, -0.5)])
    assert result.bias_deg == pytest.approx(0.0, abs=1e-9)
    assert result.sd_deg == pytest.approx(0.5)


def test_systematic_offset_needs_targets():
    with pytest.raises(ValueError):
        systematic_offset([])


# ---- screen regions ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "x,y,label",
    [
        (0.05, 0.05, "top-left"),
        (0.5, 0.05, "top"),
        (0.95, 0.05, "top-right"),
        (0.05, 0.5, "left"),
        (0.5, 0.5, "center"),
        (0.95, 0.5, "right"),
        (0.05, 0.95, "bottom-left"),
        (0.5, 0.95, "bottom"),
        (0.95, 0.95, "bottom-right"),
    ],
)
def test_screen_region_3x3_grid(x, y, label):
    assert screen_region(x, y) == label


def test_accuracy_by_region_means_per_region_and_skips_empty_regions():
    targets = [
        TargetResult(0.05, 0.05, (0.1, 0.0), 0.4),
        TargetResult(0.1, 0.1, (0.1, 0.0), 0.6),
        TargetResult(0.5, 0.5, (0.0, 0.1), 0.2),
    ]
    assert accuracy_by_region(targets) == {"top-left": pytest.approx(0.5), "center": pytest.approx(0.2)}


# ---- write_calibration_json ----------------------------------------------------------------


def test_write_calibration_json_roundtrip(tmp_path: Path):
    path = write_calibration_json(tmp_path, make_record())
    assert path == tmp_path / "calibration.json"
    data = json.loads(path.read_text())
    assert data["participant"] == "P000" and data["accepted"] is True
    assert data["left"]["accuracy_deg"] == 0.5
    assert data["device"]["model"] == "Tobii Pro Spark"
    assert data["regions"] == {"top-left": pytest.approx(0.32)}


def test_write_calibration_json_refuses_overwrite(tmp_path: Path):
    write_calibration_json(tmp_path, make_record())
    first = (tmp_path / "calibration.json").read_text()
    with pytest.raises(FileExistsError):
        write_calibration_json(tmp_path, make_record(attempts=2))
    assert (tmp_path / "calibration.json").read_text() == first


def test_nan_metrics_become_null_not_invalid_json(tmp_path: Path):
    record = make_record(right=metrics(accuracy_deg=math.nan, precision_rms_s2s_deg=math.nan))
    text = write_calibration_json(tmp_path, record).read_text()
    assert "NaN" not in text
    assert json.loads(text)["right"]["accuracy_deg"] is None


def test_calibration_json_has_no_user_paths(tmp_path: Path):
    text = write_calibration_json(tmp_path, make_record()).read_text()
    assert "/Users/" not in text


def test_alternate_name_for_post_session_validation(tmp_path: Path):
    path = write_calibration_json(tmp_path, make_record(), name="validation_post.json")
    assert path.name == "validation_post.json"


# ---- target grids and signed offsets -------------------------------------------------------


def test_validation_positions_are_distinct_from_calibration_and_cover_every_region():
    from studytrace.calibration import CALIBRATION_POSITIONS, VALIDATION_POSITIONS

    assert len(CALIBRATION_POSITIONS) == 9
    assert not set(map(tuple, VALIDATION_POSITIONS)) & set(map(tuple, CALIBRATION_POSITIONS))
    regions = {screen_region(x, y) for x, y in VALIDATION_POSITIONS}
    assert regions == {
        "top-left",
        "top",
        "top-right",
        "left",
        "center",
        "right",
        "bottom-left",
        "bottom",
        "bottom-right",
    }
    assert all(0.0 < x < 1.0 and 0.0 < y < 1.0 for x, y in VALIDATION_POSITIONS)


def test_target_offset_zero_when_gaze_on_target():
    from studytrace.calibration import target_offset_deg

    dx, dy = target_offset_deg(
        gaze_x=[0.2, 0.2, 0.2], gaze_y=[0.5, 0.5, 0.5], target=(0.2, 0.5), display_mm=(597.0, 336.0), distance_mm=650.0
    )
    assert (dx, dy) == (pytest.approx(0.0), pytest.approx(0.0))


def test_target_offset_signs_and_magnitude():
    from studytrace.calibration import target_offset_deg

    # gaze 0.01 of the screen width to the RIGHT and 0.01 of the height ABOVE (y smaller = up)
    dx, dy = target_offset_deg(
        gaze_x=[0.21] * 5, gaze_y=[0.49] * 5, target=(0.2, 0.5), display_mm=(597.0, 336.0), distance_mm=650.0
    )
    assert dx == pytest.approx(math.degrees(math.atan(5.97 / 650.0)), rel=1e-6)  # about +0.526 deg, right
    assert dy == pytest.approx(math.degrees(math.atan(3.36 / 650.0)), rel=1e-6)  # positive = above the target


def test_target_offset_ignores_missing_samples_and_uses_median():
    from studytrace.calibration import target_offset_deg

    nan = math.nan
    dx, dy = target_offset_deg(
        gaze_x=[nan, 0.2, 0.2, 0.2, 0.9],
        gaze_y=[nan, 0.5, 0.5, 0.5, 0.1],
        target=(0.2, 0.5),
        display_mm=(597.0, 336.0),
        distance_mm=650.0,
    )
    assert (dx, dy) == (pytest.approx(0.0), pytest.approx(0.0))  # the 0.9/0.1 outlier does not move the median


def test_target_offset_all_missing_is_nan():
    from studytrace.calibration import target_offset_deg

    dx, dy = target_offset_deg([math.nan] * 3, [math.nan] * 3, (0.2, 0.5), (597.0, 336.0), 650.0)
    assert math.isnan(dx) and math.isnan(dy)


# ---- run_* guards (no hardware needed: they must refuse before opening anything) ------------


def test_calibration_run_refuses_up_front_when_result_file_exists(tmp_path: Path, monkeypatch):
    from helpers_config import make_config

    from studytrace import calibration

    session_dir = tmp_path / "P000" / "S01"
    session_dir.mkdir(parents=True)
    (session_dir / "calibration.json").write_text("{}")

    def boom(*args, **kwargs):  # would open a window / talk to the tracker
        raise AssertionError("hardware path must not be reached")

    monkeypatch.setattr(calibration, "_open_window", boom, raising=False)
    with pytest.raises(FileExistsError):
        calibration.run_calibration_and_validation(session_dir, make_config(), viewing_distance_cm=65.0)
    assert (session_dir / "calibration.json").read_text() == "{}"


def test_validation_only_refuses_up_front_when_result_file_exists(tmp_path: Path):
    from helpers_config import make_config

    from studytrace import calibration

    session_dir = tmp_path / "P000" / "S01"
    session_dir.mkdir(parents=True)
    (session_dir / "validation_post.json").write_text("{}")
    with pytest.raises(FileExistsError):
        calibration.run_validation_only(session_dir, make_config(), name="validation_post.json")


def test_calibration_run_rejects_non_pseudonymous_folder_names(tmp_path: Path):
    from helpers_config import make_config

    from studytrace import calibration

    session_dir = tmp_path / "Alice" / "S01"
    session_dir.mkdir(parents=True)
    with pytest.raises(ValueError):
        calibration.run_calibration_and_validation(session_dir, make_config(), viewing_distance_cm=65.0)


def test_poor_quality_states_every_figure_and_limit():
    """StudyGaze reads these figures: keep its tests/output.test.ts in step."""
    from studytrace.calibration import poor_quality

    assert poor_quality(
        metrics(accuracy_deg=1.42, data_loss_pct=3.0), metrics(accuracy_deg=0.61, data_loss_pct=41.5), 1.0, 20.0
    ) == ("Quality is poor (accuracy L 1.42 / R 0.61 deg, limit 1; data loss L 3.0 / R 41.5 %, limit 20).")


# ---- the retry prompt must not crash when no terminal is attached --------------------------


@pytest.mark.parametrize(
    "answer,expected", [("", True), ("y", True), ("Y", True), ("yes", True), ("n", False), ("No", False)]
)
def test_wants_retry_follows_the_answer(answer, expected):
    from studytrace.calibration import _wants_retry

    assert _wants_retry(lambda prompt: answer, "Recalibrate? ") is expected


def test_wants_retry_is_false_without_a_terminal():
    from studytrace.calibration import _wants_retry

    def no_terminal(prompt):
        raise EOFError

    assert _wants_retry(no_terminal, "Recalibrate? ") is False


# ---- the pixel-unit self-check (PsychoPy on Retina must draw in real pixels) ----------------


def probe_image(w=400, h=240, side=40, inset=0, scale=1):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    s = side * scale
    for x0, y0 in ((inset, inset), (w - s - inset, inset), (inset, h - s - inset), (w - s - inset, h - s - inset)):
        img[y0 : y0 + s, x0 : x0 + s] = (255, 0, 0)
    return img


def test_corner_probe_accepts_flush_squares_of_the_right_size():
    from studytrace.calibration import corner_probe_is_flush

    assert corner_probe_is_flush(probe_image(), side=40) is True


def test_corner_probe_rejects_squares_inset_from_the_corners():
    from studytrace.calibration import corner_probe_is_flush

    assert corner_probe_is_flush(probe_image(inset=12), side=40) is False


def test_corner_probe_rejects_doubled_units():
    from studytrace.calibration import corner_probe_is_flush

    assert corner_probe_is_flush(probe_image(scale=2), side=40) is False  # 80 px squares: the Retina bug


def test_corner_probe_rejects_missing_squares():
    from studytrace.calibration import corner_probe_is_flush

    assert corner_probe_is_flush(np.zeros((240, 400, 3), dtype=np.uint8), side=40) is False
    half = probe_image()
    half[:, 200:] = 0  # the two right-hand squares are off-screen
    assert corner_probe_is_flush(half, side=40) is False


# ---- per-target data must belong to the SAME validation as the reported summary (review I5) ----


class _FakeTitta:
    """Just enough of Titta: a private _compute_data_quality that returns per-point deviations."""

    def __init__(self, deviations_by_run):
        self._runs, self._i = deviations_by_run, 0

    def _compute_data_quality(self, validation_data, val_point_positions, eye):
        dev = self._runs[self._i // 2][0 if eye == "left" else 1]  # left call then right call per validation
        self._i += 1
        return dev, [0.1] * len(dev), [0.1] * len(dev), [0.0] * len(dev)


def _validation_data(n_points, x=0.5):
    arr = np.full(5, x, dtype=np.float32)
    return [
        {f"{e}_gaze_point_on_display_area_{a}": arr for e in ("left", "right") for a in ("x", "y")}
        for _ in range(n_points)
    ]


def _run_validation(tracker, positions):
    for eye in ("left", "right"):  # Titta computes the left eye first, then the right
        tracker._compute_data_quality(_validation_data(len(positions)), positions, eye)


def test_targets_come_from_the_validation_that_matches_the_selected_summary():
    from studytrace.calibration import _QualityCapture

    positions = np.array([[0.2, 0.2, 0, 0], [0.8, 0.8, 0, 0]])
    tracker = _FakeTitta(
        [([0.3, 0.5], [0.4, 0.6]), ([1.5, 1.7], [1.6, 1.8])]
    )  # validation A, then a worse validation B
    capture = _QualityCapture(tracker)
    _run_validation(tracker, positions)
    _run_validation(tracker, positions)
    # the operator kept calibration A although B ran last: the summary row is A's means
    targets = capture.targets_for(dev_left=0.4, dev_right=0.5, display_mm=(597.0, 336.0), distance_mm=650.0)
    assert sorted(round(t.accuracy_deg, 1) for t in targets) == [0.3, 0.4, 0.5, 0.6]
    chosen_b = capture.targets_for(dev_left=1.6, dev_right=1.7, display_mm=(597.0, 336.0), distance_mm=650.0)
    assert sorted(round(t.accuracy_deg, 1) for t in chosen_b) == [1.5, 1.6, 1.7, 1.8]


def test_a_validation_that_shares_only_one_eyes_deviation_is_not_taken_for_the_selected_one():
    from studytrace.calibration import _QualityCapture

    positions = np.array([[0.2, 0.2, 0, 0]])
    # A is the one the operator kept; B shares its left deviation, C shares its right deviation; both ran after A
    tracker = _FakeTitta([([0.3], [0.4]), ([0.3], [0.9]), ([0.8], [0.4])])
    capture = _QualityCapture(tracker)
    for _ in range(3):
        _run_validation(tracker, positions)
    shown = (597.0, 336.0)
    kept = capture.targets_for(dev_left=0.3, dev_right=0.4, display_mm=shown, distance_mm=650.0)
    assert sorted(round(t.accuracy_deg, 1) for t in kept) == [0.3, 0.4]
    assert capture.targets_for(dev_left=0.3, dev_right=9.9, display_mm=shown, distance_mm=650.0) is None
    assert capture.targets_for(dev_left=9.9, dev_right=0.4, display_mm=shown, distance_mm=650.0) is None


def test_targets_are_withheld_when_no_validation_matches_the_summary():
    from studytrace.calibration import _QualityCapture

    positions = np.array([[0.2, 0.2, 0, 0]])
    tracker = _FakeTitta([([0.3], [0.4])])
    capture = _QualityCapture(tracker)
    _run_validation(tracker, positions)
    assert capture.targets_for(dev_left=9.9, dev_right=9.9, display_mm=(597.0, 336.0), distance_mm=650.0) is None


# ---- Titta's raw files are never overwritten (review I6) ---------------------------------------


def test_raw_file_prefix_per_attempt_and_run_never_collides(tmp_path):
    from studytrace.calibration import _raw_prefix, _refuse_existing_raw

    assert _raw_prefix("calibration.json", 1) == "calibration_attempt1"
    assert _raw_prefix("validation_post.json", 2) == "validation_post_attempt2"
    (tmp_path / "calibration_attempt1_1.cal").write_bytes(b"first calibration of the session")
    with pytest.raises(FileExistsError, match="already holds Titta files for calibration"):
        _refuse_existing_raw(tmp_path, "calibration.json")
    _refuse_existing_raw(tmp_path, "validation_post.json")  # a different result file uses a different prefix


def test_summary_row_missing_after_an_aborted_calibration_is_a_clear_error():
    from studytrace.calibration import _metrics_from_titta

    tracker = type("T", (), {"deviations": [], "selected_calibration": 1})()
    with pytest.raises(RuntimeError, match="aborted"):
        _metrics_from_titta(tracker)


# ---- the calibration the tracker ends up with is saved, fingerprinted and, for a validation, put back ----


def test_calibration_refuses_mismatched_physical_display_geometry():
    from studytrace.calibration import _check_display_area

    with pytest.raises(RuntimeError, match="tracker display area"):
        _check_display_area((431.0, 242.0), (597.0, 336.0), 3.0)
    _check_display_area((597.0, 336.0), (597.0, 336.0), 3.0)


class _FakeRestoreTracker:
    """Just enough of Titta's tracker: a TittaPy buffer that applies calibrations, and Titta's validation step."""

    def __init__(self, status=0):
        self.events, self.status = [], status

        class Buffer:
            def calibration_apply_data(buffer, data):
                self.events.append(("apply", list(data)))

        self.buffer = Buffer()

    def _wait_for_action_complete(self):
        return {"status": self.status, "status_string": f"Tobii SDK code: {self.status}"}

    def _run_validation(self):
        self.events.append(("validate",))
        return "res"


def test_every_validation_is_preceded_by_applying_the_sessions_calibration():
    from studytrace.calibration import _restoring_validation

    tracker = _FakeRestoreTracker()
    tracker._run_validation = _restoring_validation(tracker, b"\x01\x02\x03")
    assert tracker._run_validation() == "res"
    assert tracker._run_validation() == "res"  # the operator re-validates
    assert tracker.events == [("apply", [1, 2, 3]), ("validate",), ("apply", [1, 2, 3]), ("validate",)]


def test_a_validation_never_runs_when_the_sessions_calibration_could_not_be_applied():
    from studytrace.calibration import _restoring_validation

    tracker = _FakeRestoreTracker(status=5)
    tracker._run_validation = _restoring_validation(tracker, b"\x01")
    with pytest.raises(RuntimeError, match="could not be applied"):
        tracker._run_validation()
    assert ("validate",) not in tracker.events


def fake_tool(blob):
    """Stands in for the tracker calibration process: saves ``blob`` where asked and answers like the real one."""
    import hashlib

    def run(args, timeout_s):
        Path(args[args.index("--out") + 1]).write_bytes(blob)
        return {"sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}

    return run


def test_the_trackers_calibration_is_saved_next_to_the_result_and_fingerprinted(tmp_path):
    import hashlib

    from studytrace.calibration import _record_tracker_calibration

    (tmp_path / "calibration_raw").mkdir()
    saved = _record_tracker_calibration(tmp_path, "calibration.json", 60.0, None, run=fake_tool(b"blob"))
    assert saved == {
        "file": "calibration_raw/calibration_tracker_calibration.bin",
        "sha256": hashlib.sha256(b"blob").hexdigest(),
        "bytes": 4,
    }
    assert (tmp_path / saved["file"]).read_bytes() == b"blob"


def test_a_validation_records_whether_the_tracker_still_held_the_sessions_calibration(tmp_path):
    import hashlib

    from studytrace.calibration import _record_tracker_calibration
    from studytrace.tracker_calibration import SessionCalibration

    (tmp_path / "calibration_raw").mkdir()
    session = SessionCalibration(tmp_path / "x.bin", b"blob", hashlib.sha256(b"blob").hexdigest(), 4, True)
    same = _record_tracker_calibration(tmp_path, "validation_post.json", 60.0, session, run=fake_tool(b"blob"))
    assert same["matches_session"] is True
    other = _record_tracker_calibration(tmp_path, "validation_other.json", 60.0, session, run=fake_tool(b"default"))
    assert other["matches_session"] is False


def test_titta_files_and_the_saved_tracker_calibration_are_never_overwritten(tmp_path):
    from studytrace.calibration import _refuse_existing_raw

    (tmp_path / "calibration_tracker_calibration.bin").write_bytes(b"earlier")
    with pytest.raises(FileExistsError):
        _refuse_existing_raw(tmp_path, "calibration.json")
    _refuse_existing_raw(tmp_path, "validation_post.json")


def test_the_record_carries_the_fingerprint_of_the_calibration_it_measured(tmp_path):
    saved = {"file": "calibration_raw/calibration_tracker_calibration.bin", "sha256": "ab" * 32, "bytes": 4}
    path = write_calibration_json(tmp_path, make_record(calibration_blob=saved))
    assert json.loads(path.read_text())["calibration_blob"] == saved


def test_result_name_cannot_escape_the_session_directory(tmp_path):
    with pytest.raises(ValueError, match="plain file name"):
        write_calibration_json(tmp_path, make_record(), name="../escape.json")
    assert not (tmp_path.parent / "escape.json").exists()
    with pytest.raises(ValueError, match="plain file name"):
        write_calibration_json(tmp_path, make_record(), name="/tmp/escape.json")


def test_calibration_rejects_non_positive_and_non_finite_distances_before_hardware(tmp_path):
    from helpers_config import make_config

    from studytrace import calibration

    session = tmp_path / "P000" / "S01"
    session.mkdir(parents=True)
    # 650 is millimetres and 0.65 metres: refused rather than scaling every visual angle by 10 or 1/100.
    for distance in (0, -1, math.nan, math.inf, 650, 0.65):
        with pytest.raises(ValueError, match="20 to 200 cm"):
            calibration.run_calibration_and_validation(session, make_config(), distance)
    assert not (session / "calibration.json").exists()


# ---- precision: RMS-S2S and STD as Niehorster et al. (2020) define them, not Titta's own figures ----


def _turned(angles_deg, invalid=()):
    """A target's samples: an eye 600 mm in front of a screen at z = 0, its gaze turned by these angles."""
    a = np.radians(np.asarray(angles_deg, dtype=float))
    zeros = np.zeros(a.size)
    data = {}
    for eye in ("left", "right"):
        point_x = 600.0 * np.tan(a)
        point_x[list(invalid)] = np.nan
        data |= {
            f"{eye}_gaze_origin_in_user_coordinates_x": zeros,
            f"{eye}_gaze_origin_in_user_coordinates_y": zeros,
            f"{eye}_gaze_origin_in_user_coordinates_z": np.full(a.size, 600.0),
            f"{eye}_gaze_point_in_user_coordinates_x": point_x,
            f"{eye}_gaze_point_in_user_coordinates_y": zeros,
            f"{eye}_gaze_point_in_user_coordinates_z": zeros,
            f"{eye}_gaze_point_on_display_area_x": np.full(a.size, 0.5),
            f"{eye}_gaze_point_on_display_area_y": np.full(a.size, 0.5),
        }
    return data


def test_precision_is_rms_s2s_and_std_not_titta_s_figures():
    from studytrace.calibration import target_precision

    rms, std = target_precision(_turned([0.1, -0.1] * 9), "left")  # 18 samples: 300 ms at 60 Hz
    assert rms == pytest.approx(0.2, abs=1e-9) and std == pytest.approx(0.1, abs=1e-9)
    steps = np.full(17, 0.2)
    assert np.sqrt(np.nanmean(np.square(np.diff(steps)))) == 0.0  # Titta's "RMS" of the same gaze: no noise at all


def test_precision_pairs_only_successive_valid_samples():
    from studytrace.calibration import target_precision

    rms, std = target_precision(_turned([0.0, 0.1, 0.2, 0.3, 0.4], invalid=[2]), "right")
    assert rms == pytest.approx(0.1, abs=1e-9)  # 0-0.1 and 0.3-0.4; the lost sample makes no pair
    assert std == pytest.approx(np.sqrt(np.mean(np.square([0.2, 0.1, 0.1, 0.2]))), abs=1e-6)
    assert all(np.isnan(target_precision(_turned([0.1], invalid=[0]), "left")))


def test_precision_comes_from_the_kept_validation_and_falls_back_to_titta_without_eye_positions():
    from studytrace.calibration import _QualityCapture

    positions = np.array([[0.2, 0.2, 0, 0], [0.8, 0.8, 0, 0]])
    tracker = _FakeTitta([([0.3, 0.5], [0.4, 0.6]), ([1.5, 1.7], [1.6, 1.8])])
    capture = _QualityCapture(tracker)
    kept = [_turned([0.1, -0.1] * 9), _turned([0.2, -0.2] * 9)]  # per target: RMS-S2S 0.2 and 0.4, STD 0.1 and 0.2
    for data in (kept, [_turned([1.0, -1.0] * 9)] * 2):
        for eye in ("left", "right"):
            tracker._compute_data_quality(data, positions, eye)
    (left_rms, left_std), (right_rms, right_std) = capture.precision_for(0.4, 0.5)
    assert left_rms == pytest.approx(0.3) and left_std == pytest.approx(0.15) and right_rms == pytest.approx(0.3)
    assert capture.precision_for(9.9, 0.5) is None

    tracker = _FakeTitta([([0.3], [0.4])])
    capture = _QualityCapture(tracker)
    _run_validation(tracker, positions[:1])  # display-area columns only
    assert capture.precision_for(0.3, 0.4) is None


def test_the_pupil_at_validation_comes_from_the_kept_validation():
    from studytrace.calibration import _QualityCapture

    positions = np.array([[0.2, 0.2, 0, 0], [0.8, 0.8, 0, 0]])
    tracker = _FakeTitta([([0.3, 0.5], [0.4, 0.6]), ([1.5, 1.7], [1.6, 1.8])])
    capture = _QualityCapture(tracker)

    def with_pupil(diameter):
        data = _turned([0.0] * 18)
        for eye, extra in (("left", 0.0), ("right", 0.2)):
            data[f"{eye}_pupil_diameter"] = np.full(18, diameter + extra)
            data[f"{eye}_pupil_valid"] = np.ones(18, bool)
        return data

    for data in ([with_pupil(3.0), with_pupil(3.4)], [with_pupil(5.0)] * 2):
        for eye in ("left", "right"):
            tracker._compute_data_quality(data, positions, eye)
    assert capture.pupil_for(0.4, 0.5) == 3.3  # the median over both targets of the mean of the eyes
    assert capture.pupil_for(1.6, 1.7) == 5.1 and capture.pupil_for(9.9, 0.5) is None

    tracker = _FakeTitta([([0.3], [0.4])])
    capture = _QualityCapture(tracker)
    _run_validation(tracker, positions[:1])  # no pupil columns
    assert capture.pupil_for(0.3, 0.4) is None


def test_reported_precision_needs_the_definition_on_the_record():
    from studytrace.calibration import PRECISION, precision

    eye = {"precision_rms_s2s_deg": 0.2, "precision_std_deg": 0.1}
    assert precision({"left": eye, "settings": {"precision": PRECISION}}, "left") == (0.2, 0.1)
    assert precision({"left": eye, "settings": {}}, "left") == (None, None)  # Titta's own figures
    assert precision({"left": {"precision_rms_s2s_deg": None}, "settings": {"precision": PRECISION}}, "left") == (
        None,
        None,
    )


def test_target_offsets_use_the_measured_distance_not_the_entered_one():
    from studytrace.calibration import _QualityCapture, sight_distance_mm

    positions = np.array([[0.5, 0.5, 0, 0]])
    tracker = _FakeTitta([([0.9], [0.9]), ([0.9], [0.8])])
    capture = _QualityCapture(tracker)
    measured = _turned([0.0] * 6)  # the eye 600 mm from the screen
    for eye in ("left", "right"):
        measured[f"{eye}_gaze_point_on_display_area_x"] = np.full(6, 0.5 + 10.0 / 597.0)  # 10 mm right
    assert sight_distance_mm(measured, "left") == pytest.approx(600.0)
    for eye in ("left", "right"):
        tracker._compute_data_quality([measured], positions, eye)
    [left, right] = capture.targets_for(0.9, 0.9, display_mm=(597.0, 336.0), distance_mm=1000.0)  # 100 cm entered
    assert left.offset_deg[0] == pytest.approx(np.degrees(np.arctan(10.0 / 600.0)))
    assert left.offset_deg[1] == pytest.approx(0.0, abs=1e-9)

    unmeasured = _validation_data(1, x=0.5 + 10.0 / 597.0)  # no eye positions: the entered distance is all there is
    assert np.isnan(sight_distance_mm(unmeasured[0], "left"))
    for eye in ("left", "right"):
        tracker._compute_data_quality(unmeasured, positions, eye)
    [left, _] = capture.targets_for(0.9, 0.8, display_mm=(597.0, 336.0), distance_mm=1000.0)
    assert left.offset_deg[0] == pytest.approx(np.degrees(np.arctan(10.0 / 1000.0)), rel=1e-5)  # float32 samples


def test_the_record_says_which_targets_the_participant_saw():
    from types import SimpleNamespace

    from studytrace.calibration import titta_targets

    titta = SimpleNamespace(  # Titta 2.2.2's defaults
        graphics=SimpleNamespace(TARGET_SIZE=30, TARGET_SIZE_INNER=5.0),
        CAL_TARGET=None,
        ANIMATE_CALIBRATION=True,
        MOVE_TARGET_DURATION=0.5,
        PACING_INTERVAL=1.0,
        AUTO_PACE=2,
    )
    shown = titta_targets(titta)
    assert shown["target"] == "Titta's MyDot2" and shown["outer_px"] == 30 and shown["inner_px"] == 5.0
    assert shown["move_s"] == 0.5 and shown["shown_s"] == 1.0 and shown["validation_samples_ms"] == 300
    assert shown["order"] == "random" and shown["background"] == "grey"
    assert titta_targets(titta, "#1E1F22")["background"] == "#1E1F22"
    assert titta_targets(SimpleNamespace(CAL_TARGET=object()))["target"] == "custom"
    assert titta_targets(SimpleNamespace(PACING_INTERVAL=True))["shown_s"] is None  # a flag is not a duration


def test_the_calibration_window_has_the_studys_background(monkeypatch):
    """PsychoPy's grey stays exactly as Titta expects unless config.toml names a colour."""
    import sys
    from types import ModuleType, SimpleNamespace

    from studytrace import calibration, device
    from studytrace.config import DisplayConfig

    opened = []

    class Window:
        def __init__(self, **kwargs):
            opened.append(kwargs)

    psychopy = ModuleType("psychopy")
    psychopy.visual = SimpleNamespace(Window=Window)
    psychopy.monitors = SimpleNamespace(Monitor=lambda *a, **k: SimpleNamespace(setSizePix=lambda size: None))
    monkeypatch.setitem(sys.modules, "psychopy", psychopy)
    screen = SimpleNamespace(width_px=2560, height_px=1440, scale=2.0)
    monkeypatch.setattr(device, "list_displays", lambda: [screen])
    monkeypatch.setattr(device, "participant_display", lambda displays, cfg: screen)
    monkeypatch.setattr(device, "expected_area_mm", lambda display, cfg: (597.0, 336.0))
    monkeypatch.setattr(calibration, "_verify_pixel_units", lambda win: None)
    for colour, expected in (("", {}), ("#1E1F22", {"color": (30, 31, 34), "colorSpace": "rgb255"})):
        cfg = SimpleNamespace(display=DisplayConfig(calibration_background=colour))
        calibration._open_window(cfg, 60.0, 0)
        assert {k: v for k, v in opened[-1].items() if k in ("color", "colorSpace")} == expected
        assert opened[-1]["size"] == (1280, 720) and opened[-1]["units"] == "pix"
