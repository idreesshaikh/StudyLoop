"""The error through a session."""

import json

import pytest

from studytrace.gaze_error import measured_error, measurements

T0 = 1_800_000_000_000  # Unix ms
META = {
    "display_px": [1000, 500],
    "device": {"display_area_mm": [500, 250]},
    "viewing_distance_cm": 57.3,
}  # 1 degree: 1 cm


@pytest.fixture
def session(tmp_path):
    """0.6 degrees off after calibrating, 2.8 at the check, 1 at the end."""
    dots = [((0.2, 0.2), (0.6, 0)), ((0.8, 0.2), (-0.6, 0)), ((0.2, 0.8), (0, 0.6)), ((0.8, 0.8), (0, -0.6))]
    targets = [{"x_norm": x, "y_norm": y, "eye": eye, "offset_deg": off} for (x, y), off in dots for eye in "lr"]
    both = [{"offset_deg": off} for off in ([2, 2], [2, 2], [-7, -9], None)]  # nobody looked at the third
    eyes = {"left": {"accuracy_deg": 1.0}, "right": {"accuracy_deg": None}}
    (tmp_path / "calibration.json").write_text(json.dumps({"timestamp_unix_ms": T0, "targets": targets}))
    (tmp_path / "validation_post.json").write_text(json.dumps({"timestamp_unix_ms": T0 + 200_000, **eyes}))
    check = {"shown_unix_ms": [T0 + 90_000, T0 + 100_000], "per_target": {"both": both}}
    (tmp_path / "accuracy_checks.jsonl").write_text(json.dumps(check) + "\n")
    return tmp_path


def test_the_error_changes_evenly_from_one_measurement_to_the_next(session):
    assert [at - T0 for at, _ in measurements(session)] == [0, 100_000, 200_000]
    assert [error for _, error in measurements(session)] == pytest.approx([0.6, 2.83, 1.0], abs=0.01)
    error = measured_error(session, META, 1000)
    assert error.degrees([T0 - 1, T0 + 50_000, T0 + 300_000]) == pytest.approx([0.6, 1.71, 1.0], abs=0.01)
    assert error.radius_px(T0 + 200_000) == pytest.approx(20, abs=0.01)


def test_no_error_without_measurements_or_the_size_of_the_screen(session, tmp_path):
    assert measured_error(session, {}, 1000) is None
    assert measured_error(tmp_path / "empty", META, 1000) is None
