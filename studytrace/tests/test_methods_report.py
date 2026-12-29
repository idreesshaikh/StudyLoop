import json
import shutil
from pathlib import Path

from studytrace.methods_report import ITEMS, collect, collect_all, draft, markdown


def _session(root: Path, participant: str, *, accuracy=(0.4, 0.6), loss=10.0, simulated=False, finished=True):
    folder = root / participant / "S01"
    (folder / "gaze").mkdir(parents=True)
    meta = {"created_unix_ms": 0, "viewing_distance_cm": 65, "display_px": [2560, 1440], "gaze_summary": {}}
    meta["gaze_summary"] = {"missing_pct": loss, "effective_rate_hz": 59.5}
    if finished:
        meta["ended_unix_ms"] = 60_000
    if simulated:
        meta["simulated"] = "synthetic"
    (folder / "metadata.json").write_text(json.dumps(meta))
    (folder / "gaze" / "recording_meta.json").write_text(
        json.dumps(
            {"device": {"model": "Tobii Pro Spark", "frequency_hz": 60.0}, "software_versions": {"TittaPy": "2.1.0"}}
        )
    )
    calibration = {
        "attempts": 1,
        "settings": {"n_calibration_points": 9, "max_accuracy_deg": 1.0},
        "left": {"accuracy_deg": accuracy[0], "precision_rms_s2s_deg": 0.1, "precision_std_deg": 0.1},
        "right": {"accuracy_deg": accuracy[1], "precision_rms_s2s_deg": 0.2, "precision_std_deg": 0.1},
        "display": {"tracker_stored_area_mm": [596.8, 335.7]},
    }
    (folder / "calibration.json").write_text(json.dumps(calibration))
    return folder


def test_fills_measured_items_and_leaves_the_rest_to_the_researcher(tmp_path: Path):
    _session(tmp_path, "P001", accuracy=(0.4, 0.6), loss=10.0)
    _session(tmp_path, "P002", accuracy=(0.6, 0.8), loss=30.0)
    sessions, notes = collect(tmp_path)
    result = draft(sessions)
    items = result["items"]
    assert {item for item, _ in ITEMS} == set(items)
    assert items["A5"][0] == items["A6"][0] == items["A7"][0] == items["A8"][0] == "researcher"
    assert "M = 0.50° (SD = 0.14" in items["A9"][1]  # left-eye accuracy across the two participants
    assert "M = 20.0% (SD = 14.1" in items["A12"][1] and "60.0 Hz" in items["A4"][1]
    assert items["A1"] == ("filled", "Tobii Pro Spark (Tobii AB, Sweden).") and "9 targets" in items["A9"][1]
    assert items["A2"] == ("partial", "Software: TittaPy 2.1.0. Firmware: [Researcher: not recorded].")
    assert items["A3"][0] == "filled" and "corneal reflection" in items["A3"][1]
    text = markdown(result, notes)
    assert "2 sessions of 2 participants" in text and "| A8 | Environment lighting | Needs you |" in text


def test_the_limits_and_the_display_come_from_the_session_when_the_calibration_lacks_them(tmp_path: Path):
    folder = _session(tmp_path, "P01")
    calibration, meta = (json.loads((folder / name).read_text()) for name in ("calibration.json", "metadata.json"))
    del calibration["settings"], calibration["display"]
    meta["config"] = {"quality": {"max_accuracy_deg": 0.8, "max_data_loss_pct": 15.0}}
    gaze = {"model": "Tobii Pro Spark", "display_area_mm": [596.8, 335.7]}
    versions = {"studygaze": "0.4.0", "studytrace": "0.2.0"}
    (folder / "calibration.json").write_text(json.dumps(calibration))
    (folder / "metadata.json").write_text(json.dumps(meta))
    (folder / "gaze" / "recording_meta.json").write_text(json.dumps({"device": gaze, "software_versions": versions}))
    items = draft(collect(tmp_path)[0])["items"]
    assert "The configured limits for each eye were 0.8° for accuracy and 15.0% for lost samples." in items["A9"][1]
    assert "display area measured 597x336 mm at 2560x1440 px" in items["C1"][1]
    assert "Software: studygaze 0.4.0, studytrace 0.2.0." in items["A2"][1]


def test_the_pictures_studygaze_showed_are_described_from_the_plan(tmp_path: Path):
    pictures = {"folder": "Paintings", "files": ["a.png", "b.png"], "seconds": 5, "random": True}
    for participant, changes in (("P01", {}), ("P02", {}), ("P03", {"seconds": None, "random": False}), ("P04", None)):
        folder = _session(tmp_path, participant)
        plan = {} if changes is None else {"pictures": {**pictures, **changes}}
        (folder / "studygaze-study.json").write_text(json.dumps({"role": "participant", "plan": plan}))
    text = markdown(None, [], collect_all(tmp_path))
    assert "In 2 sessions, the participant viewed 2 pictures one after another, in an order drawn for each" in text
    assert "Each stayed for 5 s and followed a black fixation cross shown for 1 s." in text
    assert "In 1 session, the participant viewed 2 pictures one after another, in the same order for everyone." in text
    assert "Each stayed until the participant pressed the space bar" in text
    assert "Which ones depended" not in text


def test_pictures_in_a_folder_are_counted_where_they_were_shown(tmp_path: Path):
    files = ["0.png", "Bold/Tides/1.png", "Bold/Tides/2.png", "Plain/Bees/1.png", "Plain/Tides/1.png"]
    plan = {
        "conditions": ["Plain", "bold"],
        "tasks": [{"id": "tides", "title": "Tides"}, {"id": "bees", "title": "Bees"}],
        "pictures": {"folder": "Texts", "files": files, "seconds": None, "random": False},
    }
    for participant, condition, task in (("P01", "bold", "tides"), ("P02", "Plain", "tides"), ("P03", "Plain", "bees")):
        study = {"role": "participant", "plan": plan, "condition": condition, "taskId": task}
        (_session(tmp_path, participant) / "studygaze-study.json").write_text(json.dumps(study))
    text = markdown(None, [], collect_all(tmp_path))
    assert "In 1 session, the participant viewed 3 pictures one after another" in text
    assert "In 2 sessions, the participant viewed 2 pictures one after another" in text
    assert "Which ones depended on the session's condition and task. Each stayed" in text


def test_leaves_out_simulated_pilot_and_unfinished_sessions(tmp_path: Path):
    _session(tmp_path, "P001")
    _session(tmp_path, "P002", simulated=True)
    _session(tmp_path, "P003", finished=False)
    _session(tmp_path, "P44")
    sessions, notes = collect(tmp_path, pilots={"P44"})
    assert [s["participant"] for s in sessions] == ["P01"]
    assert any("P002/S01: simulated" in n for n in notes) and any("P003/S01: not finished" in n for n in notes)
    assert any("P44/S01: pilot" in n for n in notes)
    assert "Values are from one participant" in draft(sessions)["items"]["A9"][1]


def test_checks_role_calibration_and_active_session_before_aggregation(tmp_path):
    pilot = _session(tmp_path, "P001")
    (pilot / "studygaze-study.json").write_text('{"role":"pilot"}')
    simulated = _session(tmp_path, "P002")
    (simulated / "calibration.json").write_text('{"settings":{"simulated":true}}')
    live = _session(tmp_path, "P003")
    (live / "session.json").write_text("{}")
    screen = _session(tmp_path, "P004")
    (screen / "metadata.json").write_text('{"capture":{"gaze":"none"},"created_unix_ms":1,"ended_unix_ms":2}')
    assert collect(tmp_path)[0] == []


def test_one_session_under_two_spellings_counts_once(tmp_path):
    _session(tmp_path, "P007")
    _session(tmp_path, "P07")
    sessions, notes = collect(tmp_path)
    assert len(sessions) == 1 and notes == ["P07/S01: another folder is also P07/S01, left out"]


def test_repeated_sessions_do_not_become_independent_participants(tmp_path):
    import shutil

    session = _session(tmp_path, "P001")
    shutil.copytree(session, session.parent / "S02")
    result = draft(collect(tmp_path)[0])
    assert result["participants"] == 1 and result["sessions"] == 2
    assert "n = 2" in result["items"]["A9"][1]
    assert "markers of the start and the end in 0 of 2 sessions" in result["items"]["B1"][1]


def test_a_tracker_without_a_known_specification_is_left_to_the_researcher(tmp_path):
    folder = _session(tmp_path, "P001")
    device = {"device": {"model": "Eye Tracker X"}, "software_versions": {}}
    (folder / "gaze" / "recording_meta.json").write_text(json.dumps(device))
    items = draft(collect(tmp_path)[0])["items"]
    assert items["A1"] == ("partial", "Eye Tracker X. [Researcher: the manufacturer.]")
    assert items["A3"][0] == "researcher"


def test_wrong_typed_alignment_windows_are_ignored(tmp_path: Path):
    session = _session(tmp_path, "P001")
    (session / "derived").mkdir()
    (session / "derived" / "alignment_report.json").write_text('{"window_offsets_ms": 5}')
    sessions, _ = collect(tmp_path)
    result = draft(sessions)
    assert result["sessions"] == 1


def test_non_finite_measurements_are_not_reported_as_numbers(tmp_path: Path):
    session = _session(tmp_path, "P001")
    (session / "gaze" / "summary.json").write_text(
        '{"n_samples": 100, "missing_pct": NaN, "effective_rate_hz": Infinity}'
    )
    sessions, _ = collect(tmp_path)
    items = draft(sessions)["items"]
    assert "[Researcher: not recorded]" in items["A4"][1]
    assert "not recorded" in items["A12"][1]


def _gaze_with_eyes(folder: Path, distances_mm, valid) -> None:
    """Eyes as far from a screen at z = 0 as given, the right eye 2 mm further than the left, looking all over it:
    the gaze points reach 25 cm from the eyes' foot on the screen, which does not change their distance to it."""
    import h5py
    import numpy as np

    n = len(distances_mm)
    angle = np.arange(n) * 2.4
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = np.arange(n, dtype=np.int64) * 16_667
        for eye, extra in (("left", 0.0), ("right", 2.0)):
            for axis, wave in (("x", np.cos), ("y", np.sin)):
                f[f"{eye}_gaze_origin_in_user_coordinates_{axis}"] = np.full(n, 30.0, np.float32)
                f[f"{eye}_gaze_point_in_user_coordinates_{axis}"] = (30.0 + 250.0 * wave(angle)).astype(np.float32)
            f[f"{eye}_gaze_origin_in_user_coordinates_z"] = (np.asarray(distances_mm) + extra).astype(np.float32)
            f[f"{eye}_gaze_point_in_user_coordinates_z"] = np.zeros(n, np.float32)
            f[f"{eye}_gaze_origin_valid"] = np.asarray(valid)
            f[f"{eye}_gaze_point_valid"] = np.asarray(valid)


def test_the_tracker_measured_distance_is_reported_beside_the_typed_one(tmp_path: Path, monkeypatch):
    import numpy as np
    import pytest

    from studytrace import gaze_io

    distances = np.r_[np.full(40, 549.5), np.full(50, 599.5), np.full(10, 699.5)]  # mean of the eyes: +1 mm
    valid = np.ones(100, bool)
    valid[::10] = False  # one in ten lost: 36, 45 and 9 samples at 550.5, 600.5 and 700.5 mm
    _gaze_with_eyes(_session(tmp_path / "rec", "P001"), distances, valid)
    expected = gaze_io.viewing_distance(tmp_path / "rec" / "P001" / "S01" / "gaze" / "gaze.h5")
    # to the tracker, at the user coordinates' origin: the eyes sit 30 mm right of and above it, so 601.997 mm
    assert expected == {"median_mm": 600, "p5_mm": 550, "p95_mm": 700, "n": 90, "tracker_median_mm": 601}
    for chunk in (3, 7):
        monkeypatch.setattr(gaze_io, "CHUNK", chunk)
        assert gaze_io.viewing_distance(tmp_path / "rec" / "P001" / "S01" / "gaze" / "gaze.h5") == expected
    sessions, _ = collect(tmp_path / "rec")
    items = draft(sessions)["items"]
    assert "as entered before calibration" in items["C1"][1]
    assert "from the eyes to the screen of 60.0 cm (n = 1)." in items["C1"][1]
    assert items["A5"][0] == "partial" and "spanned 15.0 cm (n = 1)." in items["A5"][1]
    assert "targets. It took 1 attempt. " in items["A9"][1]
    assert pytest.approx(65) == sessions[0]["meta"]["viewing_distance_cm"]

    _gaze_with_eyes(_session(tmp_path / "rec", "P002"), distances, valid)  # with two sessions, say what n counts
    items = draft(collect(tmp_path / "rec")[0])["items"]
    assert "of 60.0 cm (n = 2) across sessions." in items["C1"][1]
    assert "spanned 15.0 cm (n = 2) across sessions." in items["A5"][1]
    assert "targets. It took 1 attempt in each session. " in items["A9"][1]
    assert items["A6"] == ("filled", "Both eyes, each with its own gaze point.")
    assert items["A7"][0] == "filled" and "the eye's position (mm from the tracker)" in items["A7"][1]
    assert "pupil" not in items["A7"][1]


def test_no_measured_distance_without_the_trackers_eye_positions(tmp_path: Path):
    _session(tmp_path / "rec", "P001")  # no gaze.h5
    items = draft(collect(tmp_path / "rec")[0])["items"]
    assert "gaze point" not in items["C1"][1] and items["A5"][0] == "researcher"


def test_no_measured_distance_when_the_gaze_never_spans_the_screen(tmp_path: Path):
    import h5py
    import numpy as np

    from studytrace import gaze_io

    folder = _session(tmp_path / "rec", "P001")
    _gaze_with_eyes(folder, np.full(20, 600.5), np.ones(20, bool))
    with h5py.File(folder / "gaze" / "gaze.h5", "r+") as f:  # every sample on one spot: no plane to measure from
        for eye in ("left", "right"):
            for axis in "xy":
                f[f"{eye}_gaze_point_in_user_coordinates_{axis}"][...] = 30.0
    assert gaze_io.viewing_distance(folder / "gaze" / "gaze.h5") is None


def test_precision_is_reported_only_where_it_is_rms_s2s_and_std(tmp_path: Path):
    from studytrace.calibration import PRECISION

    marked = _session(tmp_path, "P001")
    record = json.loads((marked / "calibration.json").read_text())
    record["settings"]["precision"] = PRECISION
    (marked / "calibration.json").write_text(json.dumps(record))
    _session(tmp_path, "P002")  # recorded before 12-24: Titta's own figures
    status, text = draft(collect(tmp_path)[0])["items"]["A10"]
    assert status == "partial"
    assert "Precision (RMS sample-to-sample) after calibration was left eye 0.10° (n = 1)" in text
    assert "Niehorster et al., 2020" in text
    assert "StudyTrace left out the precision of 1 calibration or validation record holding Titta's own figures" in text


def test_no_precision_sentence_when_every_record_holds_titta_s_figures(tmp_path: Path):
    _session(tmp_path, "P001")
    status, text = draft(collect(tmp_path)[0])["items"]["A10"]
    assert status == "researcher" and "Precision (RMS" not in text and "Niehorster" not in text
    assert "[Researcher: precision of the gaze data. StudyTrace left out the precision of 1 calibration" in text


def test_code_lines_are_given_in_degrees_beside_the_accuracy(tmp_path: Path):
    folder = _session(tmp_path, "P001")  # 65 cm entered, nothing measured; accuracy 0.4° and 0.6°
    (folder / "derived").mkdir()
    (folder / "derived" / "alignment_report.json").write_text(
        json.dumps({"code_lines": {"height_pt": 24.0, "share": 0.93, "stretches": 899, "screen_pt": [2560, 1440]}})
    )
    text = draft(collect(tmp_path)[0])["items"]["C1"][1]
    # 24 pt of a 1440-pt screen 335.7 mm tall is 5.595 mm, 0.4932° at 650 mm; 0.5° of accuracy is 1.01 lines
    assert "Code lines in the editor were 24.0 pt (n = 1) tall, 0.49° (n = 1) at the eyes' distance" in text
    assert "accuracy after calibration (mean of the eyes) was 1.01 (n = 1) line heights" in text
    _session(tmp_path, "P002")  # no CodeGRITS: its line height is not recorded, and the other one still counts
    assert "Code lines in the editor were 24.0 pt (n = 1) tall" in draft(collect(tmp_path)[0])["items"]["C1"][1]


def test_accuracy_checks_during_recording_are_reported_per_session(tmp_path: Path):
    assert (
        "did not check calibration quality during recording"
        in draft(collect(_session(tmp_path, "P001").parents[1])[0])["items"]["A9"][1]
    )
    folder = _session(tmp_path, "P002")
    settings = {"window_ms": 300, "target_s": [1.5] + [1.0] * 8, "background": "the participant's screen"}
    checks = [
        {"check": 1, "left": {"accuracy_deg": 0.5}, "right": {"accuracy_deg": 0.7}, "settings": settings},
        {"check": 2, "left": {"accuracy_deg": 0.9}, "right": {"accuracy_deg": 1.1}, "settings": settings},
        {"check": 3, "left": None, "right": None, "problem": "the recorder saved no gaze during the check"},
    ]
    (folder / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks) + "{torn")
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "did not check" not in text
    assert (
        "Accuracy was also checked during recording (2 checks in 1 of 2 sessions; 1 more check found no gaze to "
        "measure): while" in text
    )
    assert "shown still over the participant's screen at the validation positions for 1.5 s (the first)" in text
    assert "and 1 s each" in text and "last 300 ms of each target" in text
    assert "Per session, the mean over its checks was left eye 0.70° (n = 1); right eye 0.90° (n = 1)" in text
    assert "and the largest check was left eye 0.90° (n = 1); right eye 1.10° (n = 1)." in text
    assert "did not look at" not in text
    missed = [{**checks[0], "targets_missed": 2}, checks[1]]
    (folder / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in missed))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "of each target. Left out were 2 targets the participant did not look at, where the gaze was more" in text

    # The failed check in the other session, and one whose eyes had no gaze, count as checks without a result.
    eyes_lost = {"check": 1, "left": {"accuracy_deg": None}, "right": {"accuracy_deg": None}, "settings": settings}
    (tmp_path / "P001" / "S01" / "accuracy_checks.jsonl").write_text(json.dumps(checks[2]) + "\n")
    (folder / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in [checks[0], eyes_lost]))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "(1 check in 1 of 2 sessions; 2 more checks found no gaze to measure)" in text
    assert "right eye 0.70° (n = 1)" in text

    old = {"check": 1, "left": {"accuracy_deg": 0.5}, "right": {"accuracy_deg": 0.7}}  # a record without settings
    (folder / "accuracy_checks.jsonl").write_text(json.dumps(old) + "\n")
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "shown still [Researcher: the background behind the targets] at the validation positions" in text
    assert "[Researcher: how long each target stayed]" in text
    assert "from the recorded gaze [Researcher: the part of each target's gaze measured]." in text

    (tmp_path / "P001" / "S01" / "accuracy_checks.jsonl").unlink()
    (folder / "accuracy_checks.jsonl").write_text(json.dumps(checks[2]) + "\n")
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "Accuracy checks during recording were run in 1 of 2 sessions, but none found gaze to measure." in text


def test_the_target_the_participant_saw_is_described_from_the_calibration_record(tmp_path: Path):
    assert (
        "[Researcher: target appearance and duration"
        in draft(collect(_session(tmp_path, "P001").parents[1])[0])["items"]["A9"][1]
    )
    shown = {  # calibration.titta_targets for Titta 2.2.2's defaults
        "target": "Titta's MyDot2",
        "outer_px": 30,
        "inner_px": 5.0,
        "animated": True,
        "move_s": 0.5,
        "shown_s": 1.0,
        "auto_pace": 2,
        "validation_samples_ms": 300,
        "order": "random",
        "background": "grey",
    }
    folder = _session(tmp_path, "P002")
    record = json.loads((folder / "calibration.json").read_text())
    record["settings"]["targets_shown"] = shown
    (folder / "calibration.json").write_text(json.dumps(record))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "Titta's default, a black disc with a white cross and a black centre" in text
    assert "30 px (7.0 mm) across, on a grey background" in text  # 30 px of 2560 on a 596.8 mm wide area
    assert "in random order over 0.5 s at twice that size, then pulsed in size while it stayed 1 s" in text
    assert "(listed in 1 of 2 sessions); validation used the gaze of the last 300 ms at each target." in text
    assert "[Researcher: the participant's task during calibration.]" in text and "target appearance" not in text

    for session in ("P001", "P002"):
        path = tmp_path / session / "S01" / "calibration.json"
        record = json.loads(path.read_text())
        record["settings"]["targets_shown"] = {**shown, "animated": False}
        path.write_text(json.dumps(record))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "It appeared at each position in random order and stayed 1 s; validation" in text and "listed in" not in text

    record = json.loads(path.read_text())  # P002: animated, and without the stored display area
    record["settings"]["targets_shown"] = {**shown, "shown_s": 1.5}
    del record["display"]["tracker_stored_area_mm"]
    path.write_text(json.dumps(record))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "30 px (7.0 mm) across" in text  # P001's size is still known
    assert (
        "In 1 of these 2 sessions it moved to each position in random order over 0.5 s at twice that size, then "
        "pulsed in size while it stayed 1.5 s; in the others it appeared at each position in random order and "
        "stayed 1 s; validation"
    ) in text
    other = tmp_path / "P001" / "S01" / "calibration.json"
    record = json.loads(other.read_text())
    del record["display"]["tracker_stored_area_mm"]
    other.write_text(json.dumps(record))
    assert "30 px across, on a grey background" in draft(collect(tmp_path)[0])["items"]["A9"][1]

    for each in (path, other):  # calibrated on the editor's background (config.toml's calibration_background)
        record = json.loads(each.read_text())
        record["settings"]["targets_shown"]["background"] = "#1E1F22"
        each.write_text(json.dumps(record))
    assert "30 px across, on a background of #1E1F22. In 1 of these" in draft(collect(tmp_path)[0])["items"]["A9"][1]


def test_the_pupil_diameter_is_reported_with_the_lighting(tmp_path: Path, monkeypatch):
    import h5py
    import numpy as np
    import pytest

    from studytrace import gaze_io

    folder = _session(tmp_path, "P001")
    n = 200
    left = np.r_[np.full(100, 3.0), np.full(100, 4.0)]
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = np.arange(n, dtype=np.int64) * 16_667
        f["left_pupil_diameter"] = left.astype(np.float32)
        f["right_pupil_diameter"] = (left + 0.2).astype(np.float32)
        f["left_pupil_valid"] = np.ones(n, bool)
        right_valid = np.ones(n, bool)
        right_valid[:50] = False  # the left eye alone there: 3.0 mm, not 3.1
        f["right_pupil_valid"] = right_valid
    expected = {"median_mm": 3.1, "p5_mm": 3.0, "p95_mm": 4.1, "n": 200}
    assert gaze_io.pupil_diameter(folder / "gaze" / "gaze.h5") == expected
    monkeypatch.setattr(gaze_io, "CHUNK", 7)
    assert gaze_io.pupil_diameter(folder / "gaze" / "gaze.h5") == expected

    record = json.loads((folder / "calibration.json").read_text())
    record["pupil_mm"] = 3.42
    (folder / "calibration.json").write_text(json.dumps(record))
    status, text = draft(collect(tmp_path)[0])["items"]["A8"]
    assert status == "partial" and text.startswith("[Researcher: room lighting")
    assert "had a median of 3.10 mm (n = 1), and its middle 90% spanned 1.10 mm (n = 1)" in text
    assert text.endswith("; at the validation after calibration it was 3.42 mm (n = 1).")
    assert pytest.approx(3.42) == record["pupil_mm"]

    # IntelliJ in front for the first 100 samples (3.0 and 3.1 mm), Chrome for the rest (4.0 and 4.2 mm).
    meta_file = folder / "gaze" / "recording_meta.json"
    meta = json.loads(meta_file.read_text())
    meta["clock_start"] = {"wall_ns": 1_800_000_000_000_000_000, "device_us": 0, "uncertainty_ns": 0}
    meta_file.write_text(json.dumps(meta))
    rows = [("IntelliJ IDEA", "com.jetbrains.intellij", 0), ("Google Chrome", "com.google.Chrome", 1_666)]
    (folder / "foreground.jsonl").write_text(
        "".join(
            json.dumps({"unix_ms": 1_800_000_000_000 + ms, "app_name": a, "bundle_id": b}) + "\n" for a, b, ms in rows
        )
    )
    assert gaze_io.session_app_pupils(folder) == {"IntelliJ IDEA": 3.0, "Google Chrome": 4.1}
    text = draft(collect(tmp_path)[0])["items"]["A8"][1]
    assert text.endswith(
        "; at the validation after calibration it was 3.42 mm (n = 1). Between the apps in front for a tenth or more"
        " of the measured pupil, the median pupil differed by 1.10 mm (n = 1), so gaze on them may be shifted by"
        " different amounts."
    )


def test_the_pupil_is_the_mean_of_the_eyes_with_a_measured_pupil():
    import numpy as np

    from studytrace.calibration import median_pupil_mm, pupil_mm

    samples = {
        "left_pupil_diameter": np.array([3.0, 3.0, np.nan, 0.0, 3.0]),
        "left_pupil_valid": np.array([True, True, False, True, False]),
        "right_pupil_diameter": np.array([3.4, 3.4, 3.6, 3.6, 12.0]),
        "right_pupil_valid": np.array([True, False, True, False, True]),
    }
    got = pupil_mm(samples)  # 0 mm and 12 mm are not pupils
    assert np.allclose(got[:3], [3.2, 3.0, 3.6]) and np.isnan(got[3:]).all()
    assert median_pupil_mm(samples) == 3.2
    assert median_pupil_mm({"left_gaze_point_valid": np.ones(2, bool)}) is None


def test_minutes_without_eyes_are_reported_where_the_recorder_logged_them(tmp_path: Path):
    first, second = _session(tmp_path, "P001"), _session(tmp_path, "P002")
    assert "without eyes" not in draft(collect(tmp_path)[0])["items"]["A9"][1]  # neither logged them
    for folder in (first, second):
        (folder / "gaze" / "status.json").write_text(json.dumps({"away": {"n": 0, "s": 0.0, "last": None}}))
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert "In none of the 2 sessions did the tracker go a minute or more without finding eyes. " in text
    spans = [(10_000, 100_000), (200_000, 380_000)]
    (first / "gaze" / "absences.jsonl").write_text(
        "".join(json.dumps({"from_unix_ms": a, "to_unix_ms": b}) + "\n" for a, b in spans)
    )
    checks = [
        {"shown_unix_ms": [95_000, 105_000], "left": {"accuracy_deg": 0.8}, "right": None},  # begun as they sat down
        {"shown_unix_ms": [400_000, 410_000], "left": None, "right": None},  # found no eyes: not a check
    ]
    (first / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks))
    (second / "gaze" / "status.json").write_text("{}")  # a recorder from before absences were logged
    text = draft(collect(tmp_path)[0])["items"]["A9"][1]
    assert (
        "In the one session whose recorder logged it, the tracker found no eyes for a minute or more (2 times in "
        "all; 4.5 min (n = 1) without eyes), and an accuracy check followed 1 of them. "
    ) in text
    (second / "gaze" / "status.json").write_text(json.dumps({"away": {"n": 0}}))
    assert "In 1 of the 2 sessions, the tracker found" in draft(collect(tmp_path)[0])["items"]["A9"][1]
    shutil.rmtree(second)
    assert "In the session, the tracker found" in draft(collect(tmp_path)[0])["items"]["A9"][1]


def test_data_loss_is_also_given_without_the_minutes_without_eyes(tmp_path: Path, monkeypatch):
    import h5py
    import numpy as np

    from studytrace import gaze_io

    monkeypatch.setattr(gaze_io, "CHUNK", 7)  # spans and samples split across reads
    folder = _session(tmp_path, "P001", loss=50.0)
    ts = np.arange(100, dtype=np.int64) * 1_000_000  # one sample a second
    valid = np.ones(100, bool)
    valid[10:40] = False  # away: 30 samples without eyes, from the sample at 9 s to the one at 40 s
    valid[[50, 60, 70, 80, 90]] = False  # five lost at the desk
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = ts
        f["left_gaze_point_valid"] = f["right_gaze_point_valid"] = valid
    (folder / "gaze" / "status.json").write_text(json.dumps({"away": {"n": 1}}))
    (folder / "gaze" / "absences.jsonl").write_text(
        json.dumps({"from_system_us": 9_000_000, "to_system_us": 40_000_000, "from_unix_ms": 0, "to_unix_ms": 1}) + "\n"
    )
    assert gaze_io.loss_outside(folder / "gaze" / "gaze.h5", [(9_000_000, 40_000_000)]) == {
        "missing_pct": round(100 * 5 / 70, 2),
        "n": 70,
        "left_out": 30,
    }
    nested = [(9_000_000, 40_000_000), (20_000_000, 30_000_000), (30_000_000, 45_000_000), (60_000_000, 60_000_000)]
    assert gaze_io.loss_outside(folder / "gaze" / "gaze.h5", nested) == {"missing_pct": 7.69, "n": 65, "left_out": 35}
    assert gaze_io.loss_outside(folder / "gaze" / "gaze.h5", [])["missing_pct"] == 35.0  # nothing to leave out
    text = draft(collect(tmp_path)[0])["items"]["A12"][1]
    assert "Both eyes were marked invalid in 50.0% (n = 1) of received samples. " in text
    assert (
        "Leaving out the minutes without eyes for a minute or more, in the 1 session that had them, it was 7.1%" in text
    )


def test_fixations_classified_by_studytrace_are_described_with_their_settings(tmp_path: Path):
    first, _ = _session(tmp_path, "P001"), _session(tmp_path, "P002")
    assert (
        "[Researcher: processing and event detection in the analysis.]"
        in draft(collect(tmp_path)[0])["items"]["A11"][1]
    )
    (first / "derived").mkdir()
    report = {
        "algorithm": "I2MC 2.2.8",
        "settings": {
            "xres": 2560.0,
            "freq": 60.0,
            "scrSz": [59.676, 33.568],
            "disttoscreen": 54.4,
            "maxMergeDist": 28.56,
            "downsampFilter": False,
            "steptime": 0.0,
            "downsamples": [2, 3],
        },
        "segment_s": 300.0,
        "split_s": 0.2,
        "fixations": 4636,
        "median_duration_ms": 215.9,
        "median_rms_deg": 0.418,
        "code": {
            "fixations": {
                "on_code": 958,
                "off_code": 2300,
                "other_app_in_front": 1346,
                "foreground_unknown": 0,
                "no_codegrits_gaze": 32,
            },
            "median_share": 0.62,
        },
    }
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert text.startswith(
        "StudyTrace stored the samples as the tracker gave them, without filtering or interpolation. "
    )
    assert (
        "In 1 of 2 sessions, StudyTrace classified fixations with I2MC 2.2.8 (Hessels et al., 2017, "
        "https://doi.org/10.3758/s13428-016-0822-1) with its authors' settings for the tracker's rate, on stretches of "
        "about 5 minutes, cut where no eye was found for 0.2 s or more: gaps of up to 100 ms were interpolated (Steffen "
        "interpolation); the clustering used downsampling by 2 and 3 without a filter and a 200 ms window moved one "
        "sample at a time, and samples whose clustering weight was below its mean plus two standard deviations were "
        "taken as fixation; fixations closer than 0.70° and 30 ms were merged, and those shorter than 40 ms dropped. "
        "The median fixation lasted 216 ms (n = 1). StudyTrace gave each fixation the code line most of CodeGRITS's "
        "samples with both eyes during it fell on (as iTrace-Toolkit does for its targets; Behler et al., 2023, "
        "https://doi.org/10.1109/ICSE-Companion58688.2023.00022), only while the IDE was in front on the participant "
        "display, because CodeGRITS maps gaze into the editor under other windows too: 958 of 4,636 fixations were on "
        "a code line, with a median of 62% of their samples on it, and 1,346 came while another app was in front. "
    ) in text
    report["code"]["gate"] = "window"  # from 12-24: by the window on top under the gaze
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    assert (
        "only where the IDE's window was on top under the gaze, by the windows logged on the participant display, "
        "because CodeGRITS maps gaze into the editor under other windows too: 958 of 4,636 fixations were on a code "
        "line, with a median of 62% of their samples on it, and 1,346 fell on another app's window or on none. "
    ) in draft(collect(tmp_path)[0])["items"]["A11"][1]
    del report["code"]["gate"]
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    status, text = draft(collect(tmp_path)[0])["items"]["A10"]  # the precision while fixating, beside Titta's figures
    assert status == "partial" and text == (
        "During the task, the fixations' RMS sample-to-sample deviation had a median of 0.42° (n = 1), as I2MC "
        "computes it: from the mean of the eyes found, leaving out interpolated samples, in degrees at the screen's "
        "centre. [Researcher: precision at validation. StudyTrace left out the precision of 2 calibration or "
        "validation records holding Titta's own figures, which are not RMS-S2S or STD.]"
    )

    report["ide_areas"] = {"fixations": {"editor": 900}, "seconds": {"editor": 200.0}, "not_in_front": 1346}
    report["apps"] = {"fixations": {"IntelliJ IDEA": 2000}, "seconds": {"IntelliJ IDEA": 450.0}, "read_hz": 4.0}
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert (
        "only while the IDE was in front on the participant display, and not where the StudyTrace bridge saw one of "
        "the IDE's tool windows, popups or dialogs, its sticky lines, or a pending inline suggestion, there, because "
        "CodeGRITS maps"
    ) in text
    assert (
        "came while another app was in front. StudyTrace gave each fixation made while the IDE was in front the IDE "
        "area under its centre (the editor or a tool window, the one on top where they overlapped), from snapshots of "
        "where the IDE showed them, taken every half second (as Weber et al., 2023, "
        "https://doi.org/10.1145/3603555.3603571, labelled fixations with Visual Studio's windows). StudyTrace also "
        "gave each fixation the application whose window was on top under its centre, from the windows on the "
        "participant display, front to back, read 4 times a second, and counted the switches between applications "
        "and between IDE areas over consecutive fixations (attention switching; Sharafi et al., 2015, "
        "https://doi.org/10.1109/APSEC.2015.53). [Researcher: further processing in the analysis.]"
    ) in text
    report["ide_areas"]["gate"] = "window"
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "StudyTrace gave each fixation on the IDE's window the IDE area under its centre" in text
    # The kinds of area named are those found; lines under one of them are counted apart.
    report["ide_areas"]["fixations"] |= {"completion": 3, "suggestion:com.github.copilot": 7, "sticky_lines": 2}
    report["code"]["fixations"]["line_covered"] = 9
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert (
        "(the editor, a tool window, the code completion list, the sticky lines or a pending inline suggestion, the "
        "one on top"
    ) in text
    assert (
        "1,346 came while another app was in front, and 9 were on a tool window, popup, dialog, sticky line or " in text
    )
    # Without IDE areas, no switches between them are claimed.
    del report["ide_areas"], report["code"]["fixations"]["line_covered"]
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "counted the switches between applications over consecutive fixations" in text
    assert "not where the StudyTrace bridge" not in text
    del report["apps"]
    # Parts of an AI chat in Chrome, from StudyBrowser's boxes.
    assert "AI chat in Chrome" not in text
    report["chat_areas"] = {"fixations": {"answer": 40, "code": 12}, "seconds": {"answer": 9.0, "code": 3.1}}
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    assert (
        "In sessions with an AI chat in Chrome, a fixation where the chat's window was on top was given the part of "
        "the chat under its centre (an answer, a code block in an answer, a prompt, or the box for writing the next "
        "one), from the boxes of the messages in view that the browser extension reported whenever they changed and "
        "every 10 s, each trusted for 25 s at most, as Alakmeh et al. (2026, https://doi.org/10.1145/3744916.3773132) "
        "took each suggestion's box from the page. "
    ) in draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "could not be told" not in draft(collect(tmp_path)[0])["items"]["A11"][1]  # every one was placed
    report["chat_areas"]["fixations"]["unknown"] = 8
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    assert (
        "Where the page was on the screen could not be told for 8 of the 60 fixations on the chat's window (13.3%: "
    ) in draft(collect(tmp_path)[0])["items"]["A11"][1]
    report["chat_areas"]["fixations"]["unknown"] = "x"  # not a count: no figure
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    assert "could not be told" not in draft(collect(tmp_path)[0])["items"]["A11"][1]
    del report["chat_areas"]
    # The parts of the study's own pages, from the same extension.
    assert "recorded web page" not in text
    report["page_parts"] = {"parts": 80, "shown": 60, "looked_at": 36}
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "In sessions with a recorded web page in Chrome, a fixation was given the heading, paragraph" in text
    assert "On average 75% of the parts of the pages a participant opened came into view, and 45% were looked" in text
    del report["page_parts"]

    # Inline suggestions, measured from IntelliJ's events as Alakmeh et al. did: counts for one session, shares for more.
    report["suggestions"] = {
        "shown": 140,
        "visible": 90,
        "looked_at": 45,
        "not_looked_at": 30,
        "unknown": 15,
        "outcomes_looked_at": {"rejected_passive": 32, "accepted": 10, "rejected_active": 3},
    }
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert (
        "StudyTrace measured each inline code suggestion the IDE showed from its own inline-completion events"
    ) in text
    assert "https://doi.org/10.1145/3744916.3773132" in text and "left out as incidental" in text
    assert (
        "Of 140 suggestions shown, 90 were visible for 250 ms or more; of these, 45 were looked at and 30 were not (for "
        "15 it could not be told), and of those looked at, 32 passed over as the participant typed on, 10 accepted with "
        "Tab and 3 dismissed with Esc or a click. "
    ) in text
    assert "no popup or tool window covered it" in text and "plugins" not in text
    report["suggestions"]["plugins"] = {"com.github.copilot": 120, "org.jetbrains.completion.full.line": 20}
    report["suggestions"]["outcomes_looked_at"]["accepted_in_parts"] = 2
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "came from 2 plugins (com.github.copilot, org.jetbrains.completion.full.line). " in text
    assert "and 2 accepted a word or a line at a time. " in text
    report["suggestions"]["outcomes_looked_at"].pop("accepted_in_parts")
    del report["suggestions"]["plugins"]
    other = tmp_path / "P002" / "S01"
    (other / "derived").mkdir()
    second = {**report, "suggestions": {**report["suggestions"], "looked_at": 30, "not_looked_at": 30}}
    second["suggestions"]["outcomes_looked_at"] = {"accepted": 3}
    (other / "derived" / "fixations.json").write_text(json.dumps(second))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert (
        "whose looking could be told, M = 55% (SD = 7, range 50-60, n = 2) were looked at per session, and "
        "M = 16% (SD = 9, range 10-22, n = 2) of those looked at were accepted with Tab. "
    ) in text
    (other / "derived" / "fixations.json").unlink()
    del report["suggestions"]

    # At 40 Hz only one of the advised factors divides the rate; a session without fixations says so.
    report["settings"] |= {"freq": 40.0, "downsamples": [2]}
    report |= {"fixations": 0, "median_duration_ms": None}
    del report["code"]
    (first / "derived" / "fixations.json").write_text(json.dumps(report))
    text = draft(collect(tmp_path)[0])["items"]["A11"][1]
    assert "downsampling by 2 (its authors advise 2 and 3; only factors that divide the rate work) without" in text
    assert "dropped. No fixations were found. [Researcher:" in text
    assert text.endswith("[Researcher: further processing in the analysis.]")
