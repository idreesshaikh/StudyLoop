import gzip
import json
from pathlib import Path

import h5py
import numpy as np
import pytest

from studytrace.bids_export import export, label

N = 120


def _session(root: Path, participant="P001", *, simulated=False, stamps=None) -> Path:
    folder = root / participant / "S01"
    (folder / "gaze").mkdir(parents=True)
    t = 1_000_000 + np.arange(N, dtype=np.int64) * 16_667 if stamps is None else stamps
    valid = np.ones(len(t), bool)
    valid[10:20] = False
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["device_time_stamp"] = t
        f["system_time_stamp"] = t + 5_000_000_000
        for eye in ("left", "right"):
            f[f"{eye}_gaze_point_valid"] = valid
            f[f"{eye}_gaze_point_on_display_area_x"] = np.full(len(t), 0.5, np.float32)
            f[f"{eye}_gaze_point_on_display_area_y"] = np.full(len(t), 0.25, np.float32)
            f[f"{eye}_pupil_diameter"] = np.full(len(t), 3.5, np.float32)
            f[f"{eye}_pupil_valid"] = valid
    start_wall = 1_700_000_000_000_000_000
    (folder / "gaze" / "recording_meta.json").write_text(
        json.dumps({"clock_start": {"wall_ns": start_wall, "device_us": 5_001_000_000, "uncertainty_ns": 0}})
    )
    meta = {
        "created_unix_ms": start_wall // 1_000_000 - 500,
        "ended_unix_ms": start_wall // 1_000_000 + 3_000,
        "display_px": [2560, 1440],
        "viewing_distance_cm": 65,
        "device": {"model": "Tobii Pro Spark", "frequency_hz": 60.0},
        "software_versions": {"studytrace": "0.2.0"},
        "flash_start_ns": [start_wall + 100_000_000],
    }
    if simulated:
        meta["simulated"] = "synthetic"
    (folder / "metadata.json").write_text(json.dumps(meta))
    calibration = {
        "accepted": True,
        "attempts": 1,
        "settings": {"n_calibration_points": 9},
        "left": {"accuracy_deg": 0.4},
        "right": {"accuracy_deg": 0.6},
        "targets": [{"x_norm": 0.1, "y_norm": 0.1, "accuracy_deg": 0.9, "eye": "left"}],
        "display": {"tracker_stored_area_mm": [596.76, 335.68]},
        "timestamp_unix_ms": start_wall // 1_000_000 - 60_000,
    }
    (folder / "calibration.json").write_text(json.dumps(calibration))
    (folder / "studygaze-study.json").write_text(
        json.dumps({"studyId": "s1", "taskId": "d-03", "studyName": "Debugging"})
    )
    (folder / "foreground.jsonl").write_text(
        json.dumps({"unix_ms": start_wall // 1_000_000 - 200, "app_name": "Terminal"})
        + "\n"
        + json.dumps({"unix_ms": start_wall // 1_000_000 + 1_000, "app_name": "IntelliJ IDEA"})
        + "\n"
    )
    return folder


def test_writes_headerless_per_eye_gaze_in_display_pixels(tmp_path: Path):
    folder = _session(tmp_path / "rec")
    shown = json.loads((folder / "metadata.json").read_text())["created_unix_ms"] + 1_500
    check = {"check": 1, "shown_unix_ms": [shown, shown + 9_500], "left": {"accuracy_deg": 0.52}, "right": None}
    (folder / "accuracy_checks.jsonl").write_text(json.dumps(check) + "\n")
    system = 5_001_000_000 + np.array([9, 20]) * 16_667  # the samples on either side of the ten without eyes
    absences = [
        {"from_system_us": int(system[0]), "to_system_us": int(system[1]), "from_unix_ms": 0, "to_unix_ms": 1},
        {"from_system_us": 5_001_000_001, "to_system_us": int(system[1]), "from_unix_ms": 0, "to_unix_ms": 1},
    ]
    (folder / "gaze" / "absences.jsonl").write_text("".join(json.dumps(row) + "\n" for row in absences))
    participants, notes = export(tmp_path / "rec", tmp_path / "bids")
    assert participants == ["P001"] and notes == []
    beh = tmp_path / "bids" / "sub-P001" / "ses-S01" / "beh"
    stem = "sub-P001_ses-S01_task-d03"
    rows = gzip.open(beh / f"{stem}_recording-eye1_physio.tsv.gz", "rt").read().splitlines()
    assert len(rows) == N and rows[0] == "1000000\t1280.00\t360.00\t3.500"  # no header; x = 0.5 * 2560
    assert rows[10] == f"{1_000_000 + 10 * 16_667}\tn/a\tn/a\tn/a"
    sidecar = json.loads((beh / f"{stem}_recording-eye1_physio.json").read_text())
    for key in ("SamplingFrequency", "StartTime", "Columns", "PhysioType", "RecordedEye", "SampleCoordinateSystem"):
        assert key in sidecar
    assert sidecar["RecordedEye"] == "left" and sidecar["AverageCalibrationError"] == 0.4
    assert sidecar["MaximalCalibrationError"] == 0.9 and sidecar["CalibrationPosition"] == [[256, 144]]
    assert json.loads((beh / f"{stem}_recording-eye2_physio.json").read_text())["RecordedEye"] == "right"
    assert "EyeTrackerDistance" not in sidecar  # no eye positions in this file: the entered distance is not it
    described = json.loads((beh / f"{stem}_events.json").read_text())
    events = described["StimulusPresentation"]
    assert events["ScreenResolution"] == [2560, 1440] and events["ScreenDistance"] == 0.65
    assert described["StudyTraceScreenDistanceSource"] == "Distance entered before calibration."
    assert events["ScreenOrigin"] == ["top", "left"] and events["ScreenSize"] == [0.5968, 0.3357]
    lines = (beh / f"{stem}_events.tsv").read_text().splitlines()
    assert lines[1].endswith("front_app\tTerminal") and lines[2].endswith("front_app\tIntelliJ IDEA")
    messages = gzip.open(beh / f"{stem}_recording-eye1_physioevents.tsv.gz", "rt").read()
    assert "SYNC_MARKER_START" in messages and "CALIBRATION accepted" in messages
    assert "ACCURACY_CHECK 1 during recording; average error left 0.52 deg, right n/a deg" in messages
    assert "1150003\t0.183\tNO_EYES the tracker found no eyes" in messages  # from the 10th sample to the 21st
    assert messages.count("NO_EYES") == 1  # the absence at no sample is left out
    described = json.loads((beh / f"{stem}_recording-eye1_physioevents.json").read_text())
    assert described["duration"]["Units"] == "s"
    description = json.loads((tmp_path / "bids" / "dataset_description.json").read_text())
    assert description["BIDSVersion"].startswith("1.11") and description["DatasetType"] == "raw"


def test_a_session_the_researcher_excluded_stays_and_says_why(tmp_path: Path):
    folder = _session(tmp_path / "rec")
    (folder / "studygaze-study.json").write_text(json.dumps({"taskId": "d-03", "excluded": "inaccurate calibration"}))
    export(tmp_path / "rec", tmp_path / "bids")
    (sidecar, *_) = (tmp_path / "bids").rglob("*_recording-eye1_physio.json")
    assert json.loads(sidecar.read_text())["StudyTraceExcluded"] == "inaccurate calibration"


def test_trials_are_events_with_their_length(tmp_path: Path):
    folder = _session(tmp_path / "rec")
    start = json.loads((folder / "metadata.json").read_text())["created_unix_ms"]
    (folder / "trials.csv").write_text(f"time,trial\n{start + 200},Käse\n{start + 700},\n")
    export(tmp_path / "rec", tmp_path / "bids")
    beh = tmp_path / "bids" / "sub-P001" / "ses-S01" / "beh"
    lines = (beh / "sub-P001_ses-S01_task-d03_events.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "onset\tduration\ttrial_type\tapp\ttrial" and {line.count("\t") for line in lines} == {4}
    (trial,) = [line.split("\t") for line in lines if "\ttrial\t" in line[1:] and "Käse" in line]
    assert (float(trial[0]), float(trial[1])) == (-0.3, 0.5) and trial[2:] == ["trial", "n/a", "Käse"]
    assert [float(line.split("\t")[0]) for line in lines[1:]] == sorted(
        float(line.split("\t")[0]) for line in lines[1:]
    )
    described = json.loads((beh / "sub-P001_ses-S01_task-d03_events.json").read_text())
    assert "trial" in described and "trial" in described["trial_type"]["Levels"]


def test_fixations_studytrace_classified_are_events_on_the_samples_clock_without_their_code(tmp_path: Path):
    folder = _session(tmp_path / "rec")
    (folder / "derived").mkdir()
    (folder / "derived" / "fixations.json").write_text(json.dumps({"algorithm": "I2MC 2.2.8"}))
    system = 5_001_000_000 + np.array([30, 60]) * 16_667
    (folder / "derived" / "fixations.csv").write_text(
        "start_system_us,end_system_us,duration_ms,code_file,code_line\n"
        f"{system[1]},0,250,/src/Secret.java,4\n"
        f"{system[0]},0,216.667,/src/Secret.java,3\n"
        "5001000001,0,100,,\n"  # at no sample: left out
    )
    export(tmp_path / "rec", tmp_path / "bids")
    beh = tmp_path / "bids" / "sub-P001" / "ses-S01" / "beh"
    for eye in ("eye1", "eye2"):
        rows = gzip.open(beh / f"sub-P001_ses-S01_task-d03_recording-{eye}_physioevents.tsv.gz", "rt").read()
        fixations = [line for line in rows.splitlines() if "\tfixation\t" in line]
        assert fixations == [
            f"{1_000_000 + 30 * 16_667}\t0.217\tfixation\tn/a",
            f"{1_000_000 + 60 * 16_667}\t0.250\tfixation\tn/a",
        ]
        assert "\tn/a\tSYNC_MARKER_START" in rows and "Secret" not in rows
        described = json.loads((beh / f"sub-P001_ses-S01_task-d03_recording-{eye}_physioevents.json").read_text())
        assert described["Columns"] == ["onset", "duration", "trial_type", "message"]
        assert "I2MC 2.2.8" in described["trial_type"]["Levels"]["fixation"]

    # No fixation at a sample: no trial_type column to leave empty.
    (folder / "derived" / "fixations.csv").write_text("start_system_us,end_system_us,duration_ms\n5001000001,0,100\n")
    export(tmp_path / "rec", tmp_path / "none")
    beh = tmp_path / "none" / "sub-P001" / "ses-S01" / "beh"
    described = json.loads(next(beh.glob("*eye1_physioevents.json")).read_text())
    assert described["Columns"] == ["onset", "duration", "message"] and "trial_type" not in described

    # A damaged file is named, and only its session is left out.
    _session(tmp_path / "rec", "P002")
    (folder / "derived" / "fixations.csv").write_text(f"start_system_us,end_system_us,duration_ms\n{system[0]},0\n")
    participants, notes = export(tmp_path / "rec", tmp_path / "damaged")
    assert participants == ["P002"]
    assert notes == ["P001/S01: derived/fixations.csv: line 2 is damaged; run `studytrace fixations` again"]


def test_leaves_out_simulated_sessions_unless_asked(tmp_path: Path):
    _session(tmp_path / "rec", "P001", simulated=True)
    participants, notes = export(tmp_path / "rec", tmp_path / "a")
    assert participants == [] and "simulated" in notes[0]
    participants, _ = export(tmp_path / "rec", tmp_path / "b", include_simulated=True)
    beh = tmp_path / "b" / "sub-P001" / "ses-S01" / "beh"
    assert "StudyTraceSimulated" in json.loads(next(beh.glob("*eye1_physio.json")).read_text())


def test_same_bytes_on_every_run(tmp_path: Path):
    _session(tmp_path / "rec")
    export(tmp_path / "rec", tmp_path / "a")
    export(tmp_path / "rec", tmp_path / "b")
    name = "sub-P001/ses-S01/beh/sub-P001_ses-S01_task-d03_recording-eye1_physio.tsv.gz"
    assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_labels_keep_letters_and_digits_only():
    assert label("signal-demo", "x") == "signaldemo" and label("", "studytrace") == "studytrace"


def test_secondary_simulation_marker_excludes_session_and_active_is_never_exported(tmp_path):
    folder = _session(tmp_path / "rec")
    (folder / "calibration.json").write_text('{"device":{"serial":"SIMULATED"}}')
    assert not export(tmp_path / "rec", tmp_path / "a")[0]
    (folder / "session.json").write_text("{}")
    assert not export(tmp_path / "rec", tmp_path / "b", include_simulated=True)[0]


def test_event_times_follow_a_wall_clock_step_at_the_minute_it_happened(tmp_path):
    from studytrace.bids_export import _device_clock

    gaze = tmp_path / "gaze"
    gaze.mkdir()
    start = {"wall_ns": 10**18, "device_us": 10**9}

    def pair(minute, gained_ms):
        return {
            "wall_ns": start["wall_ns"] + (minute * 60_000 + gained_ms) * 10**6,
            "device_us": 10**9 + minute * 6 * 10**7,
        }

    (gaze / "recording_meta.json").write_text(json.dumps({"clock_start": start}))
    (gaze / "clock_pairs.jsonl").write_text("\n".join(json.dumps(pair(m, 0 if m < 60 else 500)) for m in range(1, 120)))
    (gaze / "clock_end.json").write_text(json.dumps(pair(120, 500)))
    to_device = _device_clock(tmp_path, lambda: 0.0)  # the system clock is the device clock
    assert to_device(start["wall_ns"] + 30 * 60 * 10**9) == 10**9 + 30 * 60 * 10**6  # before the step: exact
    assert to_device(start["wall_ns"] + (90 * 60_000 + 500) * 10**6) == 10**9 + 90 * 60 * 10**6  # after it, too


def _meta(folder: Path, **changes) -> None:
    path = folder / "metadata.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


def _left_eye(out: Path, participant="P001") -> tuple:
    """The left eye's rows and sidecar."""
    stem = out / f"sub-{participant}" / "ses-S01" / "beh" / f"sub-{participant}_ses-S01_task-d03_recording-eye1"
    rows = gzip.open(f"{stem}_physio.tsv.gz", "rt").read().splitlines()
    return rows, json.loads(Path(f"{stem}_physio.json").read_text())


@pytest.mark.parametrize(
    ("capture", "device", "expected"),
    [
        ({"gaze": "tobii", "gaze_rate_hz": 250}, {"model": "Tobii Pro Fusion", "frequency_hz": 120.0}, 250.0),
        ({"gaze": "tobii", "gaze_rate_hz": 0}, {"model": "Tobii Pro Fusion", "frequency_hz": 120.0}, 120.0),
        ({"gaze": "tobii"}, {"model": "Tobii Pro Spark", "frequency_hz": 60.0}, 60.0),  # before gaze_rate_hz existed
    ],
)
def test_the_sampling_frequency_is_the_rate_set_else_the_rate_the_tracker_reported(tmp_path, capture, device, expected):
    _meta(_session(tmp_path / "rec"), capture=capture, device=device)
    export(tmp_path / "rec", tmp_path / "bids")
    sidecar = _left_eye(tmp_path / "bids")[1]
    assert sidecar["SamplingFrequency"] == expected and "StudyTraceSamplingFrequencySource" not in sidecar


def test_without_a_recorded_rate_it_is_measured_not_assumed(tmp_path):
    # A Spectrum at 1200 Hz stamps samples 833 or 834 us apart (whole microseconds); 30 samples are lost in the middle.
    stamps = 1_000_000 + np.round(np.arange(600) * 1e6 / 1200).astype(np.int64)
    folder = _session(tmp_path / "rec", stamps=np.delete(stamps, range(300, 330)))
    _meta(folder, capture={"gaze": "tobii", "gaze_rate_hz": 0}, device={"model": "Tobii Pro Spectrum"})
    assert export(tmp_path / "rec", tmp_path / "bids") == (["P001"], [])
    sidecar = _left_eye(tmp_path / "bids")[1]
    assert sidecar["SamplingFrequency"] == 1200.0
    assert sidecar["StudyTraceSamplingFrequencySource"].startswith("Measured from the timestamps")


def test_a_session_whose_rate_cannot_be_known_is_left_out_with_the_reason(tmp_path):
    one = _session(tmp_path / "rec", "P001", stamps=np.array([1_000_000], dtype=np.int64))
    empty = _session(tmp_path / "rec", "P002", stamps=np.array([], dtype=np.int64))
    for folder in (one, empty):
        _meta(folder, device={"model": "Tobii Pro Fusion"})  # no rate set, none reported
    participants, notes = export(tmp_path / "rec", tmp_path / "bids")
    assert participants == [] and len(notes) == 2
    assert notes[0].startswith("P001/S01: gaze sampling rate unknown") and notes[1] == "P002/S01: no gaze samples"
    assert not (tmp_path / "bids" / "sub-P001").exists() and not (tmp_path / "bids" / "sub-P002").exists()


@pytest.mark.parametrize("chunk", [7, 50])
def test_gaze_written_in_blocks_is_the_same_bytes_as_in_one(tmp_path, monkeypatch, chunk):
    """Long sessions are written a block of samples at a time; the block size changes no byte of the export."""
    from studytrace import gaze_io

    folder = _session(tmp_path / "rec")
    rng = np.random.default_rng(5)
    with h5py.File(folder / "gaze" / "gaze.h5", "r+") as f:
        f["system_time_stamp"][...] = f["device_time_stamp"][:] + 5_000_000_000 + rng.integers(0, 40, N)
        for eye in ("left", "right"):
            valid = rng.random(N) > 0.2
            f[f"{eye}_gaze_point_valid"][...] = valid
            f[f"{eye}_pupil_valid"][...] = valid
            for name in ("gaze_point_on_display_area_x", "gaze_point_on_display_area_y", "pupil_diameter"):
                values = rng.random(N).astype(np.float32)
                values[rng.random(N) > 0.9] = np.nan
                f[f"{eye}_{name}"][...] = values

    def exported(out: Path) -> dict:
        export(tmp_path / "rec", out)
        return {p.relative_to(out): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}

    whole = exported(tmp_path / "whole")
    monkeypatch.setattr(gaze_io, "CHUNK", chunk)
    assert exported(tmp_path / "blocks") == whole
    rows = gzip.decompress(whole[Path("sub-P001/ses-S01/beh/sub-P001_ses-S01_task-d03_recording-eye1_physio.tsv.gz")])
    assert len(rows.decode().splitlines()) == N


@pytest.mark.parametrize("n", [1, 2, 7, 1000, 1001])
@pytest.mark.parametrize("chunk", [3, 64, 1 << 18])
def test_the_clock_offset_is_the_exact_median_without_a_value_per_sample(tmp_path, monkeypatch, n, chunk):
    from studytrace import bids_export, gaze_io

    rng = np.random.default_rng(n)
    device = np.cumsum(rng.integers(800, 900, n)).astype(np.int64)
    system = device + 5_000_000_000 + np.cumsum(rng.integers(-3, 4, n))  # a drifting offset with jitter
    with h5py.File(tmp_path / "g.h5", "w") as f:
        f["system_time_stamp"], f["device_time_stamp"] = system, device
    monkeypatch.setattr(gaze_io, "CHUNK", chunk)
    with h5py.File(tmp_path / "g.h5", "r") as f:
        assert bids_export._clock_offset(f) == float(np.median(system - device))
        monkeypatch.setattr(bids_export, "OFFSET_SPAN_US", 0)  # a clock that jumped: the values are held instead
        assert bids_export._clock_offset(f) == float(np.median(system - device))


def test_a_session_that_fails_part_way_leaves_none_of_its_files(tmp_path, monkeypatch):
    from studytrace import bids_export

    _session(tmp_path / "rec")
    real = bids_export._gaze_rows

    def failing(*args):
        rows = real(*args)
        yield next(rows)
        raise OSError("Can't read data (a damaged chunk)")

    monkeypatch.setattr(bids_export, "_gaze_rows", failing)
    participants, notes = export(tmp_path / "rec", tmp_path / "out")
    assert participants == [] and "damaged chunk" in notes[0]
    assert not list((tmp_path / "out").rglob("sub-P001_*"))


def test_the_distances_are_the_ones_the_tracker_measured(tmp_path: Path):
    """BIDS's ScreenDistance is the shortest distance from the eye to the screen, and EyeTrackerDistance the distance
    from the eye to the tracker: both measured, not the distance entered before calibration (65 cm here)."""
    folder = _session(tmp_path / "rec")
    with h5py.File(folder / "gaze" / "gaze.h5", "a") as f:
        n = len(f["system_time_stamp"])
        angle = np.arange(n) * 2.4
        for eye in (
            "left",
            "right",
        ):  # eyes 550 mm before a screen at z = 0, 40 mm above and 30 mm right of the tracker
            for axis, origin, wave in (("x", 30.0, np.cos), ("y", 40.0, np.sin)):
                f[f"{eye}_gaze_origin_in_user_coordinates_{axis}"] = np.full(n, origin, np.float32)
                f[f"{eye}_gaze_point_in_user_coordinates_{axis}"] = (250.0 * wave(angle)).astype(np.float32)
            f[f"{eye}_gaze_origin_in_user_coordinates_z"] = np.full(n, 550.5, np.float32)
            f[f"{eye}_gaze_point_in_user_coordinates_z"] = np.zeros(n, np.float32)
            f[f"{eye}_gaze_origin_valid"] = np.ones(n, bool)
    export(tmp_path / "rec", tmp_path / "bids")
    beh = tmp_path / "bids" / "sub-P001" / "ses-S01" / "beh"
    stem = "sub-P001_ses-S01_task-d03"
    described = json.loads((beh / f"{stem}_events.json").read_text())
    assert described["StimulusPresentation"]["ScreenDistance"] == 0.55
    assert described["StudyTraceScreenDistanceSource"].startswith("Median distance from the eyes to the screen")
    sidecar = json.loads((beh / f"{stem}_recording-eye1_physio.json").read_text())
    assert sidecar["EyeTrackerDistance"] == round(int(np.sqrt(30.0**2 + 40.0**2 + 550.5**2)) / 1000, 3)  # 0.553
