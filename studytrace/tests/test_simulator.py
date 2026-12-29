import json

import numpy as np
import pytest
from helpers_config import make_config

from studytrace import simulator
from studytrace.device import DisplayInfo
from studytrace.tracker_calibration import load_session_calibration

STEP = 16_667  # µs between samples at 60 Hz


class Clock:
    def __init__(self):
        self.us = 1_000_000

    def __call__(self):
        return self.us


def recorded_session(tmp_path, n=120):
    """A recorded session: two gaze chunks, 60 Hz, a blink in the middle, a calibration of its own."""
    folder = tmp_path / "recordings" / "P44" / "S01"
    (folder / "gaze").mkdir(parents=True)
    stamps = 5_000_000_000 + np.arange(n, dtype=np.int64) * STEP
    valid = np.ones(n, dtype=bool)
    valid[50:60] = False
    for index, part in enumerate(np.array_split(np.arange(n), 2), start=1):
        np.savez(
            folder / "gaze" / f"chunk_{index:06d}.npz",
            system_time_stamp=stamps[part],
            device_time_stamp=stamps[part] + 7,
            left_gaze_point_valid=valid[part],
            right_gaze_point_valid=valid[part],
            left_gaze_point_on_display_area_x=np.linspace(0, 1, n)[part],
        )
    (folder / "calibration.json").write_text(
        json.dumps({"left": {"accuracy_deg": 0.43, "data_loss_pct": 0.0}, "right": {"accuracy_deg": 0.7}})
    )
    return folder


def test_replays_a_recording_in_real_time_and_loops_without_repeating_samples(tmp_path):
    clock = Clock()
    source = simulator.SimulatedGazeSource(str(recorded_session(tmp_path)), clock=clock)
    assert source.consume() == {}  # nothing before start
    source.start()
    released = []
    for _ in range(30):  # 30 × 0.1 s: more than one pass of the 2 s recording
        clock.us += 100_000
        batch = source.consume()
        if batch:
            released.append(batch)
    stamps = np.concatenate([b["system_time_stamp"] for b in released])
    assert np.all(np.diff(stamps) > 0)  # strictly increasing: no sample twice, even across the loop
    assert len(stamps) == 1 + 3_000_000 // STEP  # exactly the samples due in 3 s, the first at the start
    assert stamps[0] == 1_000_000 and stamps[-1] <= clock.us
    valid = np.concatenate([b["left_gaze_point_valid"] for b in released])
    assert 0 < (~valid).sum() < len(valid) * 0.2  # the recorded blink comes back each pass
    assert {"device_time_stamp", "left_gaze_point_on_display_area_x"} <= set(released[0])


def test_synthetic_gaze_streams_both_eyes_at_60_hz(tmp_path):
    clock = Clock()
    source = simulator.SimulatedGazeSource("synthetic", clock=clock)
    source.start()
    batches = []
    for _ in range(100):
        clock.us += 100_000
        batches.append(source.consume())
    stamps = np.concatenate([b["system_time_stamp"] for b in batches])
    assert len(stamps) == 601 and np.all(np.diff(stamps) == int(1e6 / simulator.RATE_HZ))  # 0 s to 10 s inclusive
    x = np.concatenate([b["right_gaze_point_on_display_area_x"] for b in batches])
    valid = np.concatenate([b["right_gaze_point_valid"] for b in batches])
    assert np.all((x[valid] > 0) & (x[valid] < 1)) and np.isnan(x[~valid]).all()
    assert source.device_info()["serial"] == simulator.SERIAL


def test_synthetic_gaze_follows_the_chosen_rate(tmp_path):
    clock = Clock()
    source = simulator.SimulatedGazeSource("synthetic", clock=clock, rate_hz=250)
    source.start()
    clock.us += 1_000_000
    stamps = source.consume()["system_time_stamp"]
    assert len(stamps) == 251 and np.all(np.diff(stamps) == 4_000)
    assert source.device_info()["frequency_hz"] == 250.0


def test_a_missing_recording_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="no gaze chunks"):
        simulator.SimulatedGazeSource(str(tmp_path))


def test_calibration_is_marked_simulated_and_loads_like_a_real_one(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "studytrace.device.list_displays",
        lambda: [DisplayInfo("DELL P2725QE", 2560, 1440, 1.0, True, (597.0, 336.0))],
    )
    source = recorded_session(tmp_path)
    session = tmp_path / "recordings" / "P900" / "S01"
    session.mkdir(parents=True)
    record = simulator.calibrate(session, make_config(), 65.0, "calibration.json", str(source))
    saved = json.loads((session / "calibration.json").read_text())
    from studytrace.calibration import PRECISION

    assert record.accepted and saved["settings"] == {"simulated": True, "source": "P44/S01", "precision": PRECISION}
    assert saved["device"]["model"] == "Simulated tracker" and saved["left"]["accuracy_deg"] == 0.43
    assert str(tmp_path) not in (session / "calibration.json").read_text()  # no local paths in the data
    assert load_session_calibration(session).accepted
    assert simulator.prepare_calibration(session, None)["simulated"] is True
    assert simulator.check_calibration(session, None)["matches"] is True
    post = simulator.calibrate(session, make_config(), None, "validation_post.json", "synthetic")
    assert post.viewing_distance_cm == 65.0  # taken from the session's calibration
    with pytest.raises(FileExistsError):
        simulator.calibrate(session, make_config(), 65.0, "calibration.json", "synthetic")


def test_a_real_calibration_is_refused_by_a_simulated_session(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "studytrace.device.list_displays",
        lambda: [DisplayInfo("DELL P2725QE", 2560, 1440, 1.0, True, (597.0, 336.0))],
    )
    session = tmp_path / "P001" / "S01"
    session.mkdir(parents=True)
    simulator.calibrate(session, make_config(), 65.0, "calibration.json", "synthetic")
    report = json.loads((session / "calibration.json").read_text())
    report["device"]["serial"] = "TPE01-REAL"
    (session / "calibration.json").write_text(json.dumps(report))
    with pytest.raises(RuntimeError, match="real tracker"):
        simulator.prepare_calibration(session, None)


def test_the_environment_switches_the_session_services(monkeypatch):
    from studytrace.session import default_services

    monkeypatch.delenv(simulator.ENV, raising=False)
    assert default_services().prepare_calibration is not simulator.prepare_calibration
    monkeypatch.setenv(simulator.ENV, "synthetic")
    services = default_services()
    assert services.prepare_calibration is simulator.prepare_calibration
    assert services.check_calibration is simulator.check_calibration
    assert simulator.label() == "synthetic"


@pytest.mark.parametrize(
    ("calibration", "area"),
    [
        ({"device": {"display_area_mm": [597.0, 336.0]}}, (597.0, 336.0)),
        ({"device": {"display_area_mm": [0.0, 0.0]}}, (0.0, 0.0)),
        ({"device": {"display_area_mm": [597.0, float("nan")]}}, (0.0, 0.0)),
        ({"device": {"display_area_mm": [597.0]}}, (0.0, 0.0)),
        ({"device": None}, (0.0, 0.0)),
        ([], (0.0, 0.0)),
        (None, (0.0, 0.0)),  # no calibration file
    ],
)
def test_the_simulated_tracker_keeps_the_display_area_of_its_calibration(tmp_path, calibration, area):
    if calibration is not None:
        (tmp_path / "calibration.json").write_text(json.dumps(calibration))
    assert simulator.calibrated_area(tmp_path) == area
    source = simulator.SimulatedGazeSource("synthetic", display_area_mm=area)
    assert source.device_info()["display_area_mm"] == list(area)


def test_made_up_gaze_never_lands_among_real_sessions(tmp_path):
    root = tmp_path / "recordings"
    simulator.keep_apart(root)  # nothing there yet
    test_run = root / "P990" / "S01"
    test_run.mkdir(parents=True)
    simulator.keep_apart(root)  # an empty session folder says nothing about its gaze
    (test_run / "calibration.json").write_text(json.dumps({"settings": {"simulated": True}}))
    simulator.keep_apart(root)
    recorded_session(tmp_path)
    with pytest.raises(RuntimeError, match=r"holds real sessions \(P44/S01\)"):
        simulator.keep_apart(root)
