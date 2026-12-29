import json
import math

import numpy as np
import pytest

from studytrace import accuracy_check as ac
from studytrace.calibration import _degrees_between

# A screen tilted back, in the tracker's user coordinates (mm): its top left, top right and bottom left corners.
TL, TR, BL = np.array([-300.0, 340.0, 60.0]), np.array([300.0, 340.0, 60.0]), np.array([-300.0, 2.0, 0.0])
ORIGIN = {"left": np.array([-32.0, 180.0, 620.0]), "right": np.array([32.0, 180.0, 620.0])}
START = 100_000.0  # wall-clock ms when the first target appears
RATE = 60.0


@pytest.fixture(autouse=True)
def recorder_running(monkeypatch):
    monkeypatch.setattr(ac, "_alive", lambda pid: True)


def ucs(x, y):
    return TL + (TR - TL) * np.asarray(x)[..., None] + (BL - TL) * np.asarray(y)[..., None]


def shown_times():
    out, t = [], START
    for (x, y), seconds in zip(ac.TARGETS, ac.DURATIONS_S, strict=True):
        out.append((x, y, t, t + seconds * 1000))
        t += seconds * 1000
    return out


def recording(error_x=0.01, lost_left=0.0, jitter=0.0, seed=1, settling=0.0):
    """Samples from 1 s before the check to 0.5 s after it, gaze ``error_x`` (display-area units) right of each
    target; ``lost_left`` of the left eye's samples have no gaze. Before the last 300 ms of each target, gaze is
    ``settling`` further right."""
    shown = shown_times()
    t = np.arange(START - 1000, shown[-1][3] + 500, 1000 / RATE)
    tx, ty = np.full(len(t), 0.5), np.full(len(t), 0.5)
    for x, y, on, off in shown:
        during = (t >= on) & (t < off)
        tx[during], ty[during] = x, y
        tx[during & (t < off - ac.WINDOW_MS)] += settling
    rng = np.random.default_rng(seed)
    samples = {"system_time_stamp": (t * 1000).astype(np.int64)}
    for eye in ("left", "right"):
        gx = tx + error_x + rng.normal(0, jitter, len(t))
        gy = ty + rng.normal(0, jitter, len(t))
        point = ucs(gx, gy)
        valid = np.ones(len(t), bool)
        if eye == "left" and lost_left:
            valid[rng.random(len(t)) < lost_left] = False
        for i, axis in enumerate("xyz"):
            samples[f"{eye}_gaze_point_in_user_coordinates_{axis}"] = np.where(valid, point[:, i], np.nan).astype(
                np.float32
            )
            samples[f"{eye}_gaze_origin_in_user_coordinates_{axis}"] = np.where(valid, ORIGIN[eye][i], np.nan).astype(
                np.float32
            )
        samples[f"{eye}_gaze_point_on_display_area_x"] = np.where(valid, gx, np.nan).astype(np.float32)
        samples[f"{eye}_gaze_point_on_display_area_y"] = np.where(valid, gy, np.nan).astype(np.float32)
        samples[f"{eye}_gaze_point_valid"] = valid
    return samples


def write_chunks(gaze_dir, samples, size=300, first=1):
    gaze_dir.mkdir(parents=True, exist_ok=True)
    n = len(samples["system_time_stamp"])
    for k, i in enumerate(range(0, n, size)):
        np.savez(gaze_dir / f"chunk_{first + k:06d}.npz", **{name: v[i : i + size] for name, v in samples.items()})


def to_ms(us):
    return np.asarray(us) / 1000


def expected_accuracy(eye, error_x):
    angles = []
    for x, y in ac.TARGETS:
        gaze, target = ucs(x + error_x, y) - ORIGIN[eye], ucs(x, y) - ORIGIN[eye]
        angles.append(_degrees_between((gaze / np.linalg.norm(gaze))[None], (target / np.linalg.norm(target))[None]))
    return float(np.mean(angles))


def test_targets_are_placed_on_the_screen_the_gaze_points_lie_on():
    samples = recording(jitter=0.002)
    found = ac.target_positions_mm(samples, ac.TARGETS)
    assert found == pytest.approx(ucs([x for x, _ in ac.TARGETS], [y for _, y in ac.TARGETS]), abs=0.05)


def test_accuracy_is_the_angle_to_each_target_as_titta_measures_it():
    samples = {**recording(error_x=0.01), "unix_ms": recording()["system_time_stamp"] / 1000}
    result = ac.measure(samples, shown_times())
    for eye in ("left", "right"):
        assert result[eye]["accuracy_deg"] == pytest.approx(expected_accuracy(eye, 0.01), abs=1e-3)
        assert result[eye]["precision_rms_s2s_deg"] == pytest.approx(0, abs=1e-3)  # no jitter
        assert result[eye]["data_loss_pct"] == 0
        assert len(result["per_target"][eye]) == len(ac.TARGETS)
    # About 0.55 deg: 6 mm on the screen at about 62 cm, a pilot-like error.
    assert 0.4 < result["left"]["accuracy_deg"] < 0.7


def test_the_offset_of_both_eyes_together_is_that_of_the_gaze_between_them():
    left, right = recording(error_x=0.03), recording(error_x=-0.01)
    samples = {**left, **{name: right[name] for name in right if name.startswith("right")}}
    samples["unix_ms"] = samples["system_time_stamp"] / 1000
    off = np.array([at["offset_deg"] for at in ac.measure(samples, shown_times())["per_target"]["both"]])
    assert off[:, 0].mean() == pytest.approx(expected_accuracy("left", 0.01), abs=0.02)  # 0.01 to the right
    assert off[:, 1] == pytest.approx(0, abs=0.01)
    samples["left_gaze_point_valid"][:] = False  # then the other eye is the gaze
    result = ac.measure(samples, shown_times())
    off = np.array([at["offset_deg"] for at in result["per_target"]["both"]])
    assert -off[:, 0].mean() == pytest.approx(result["right"]["accuracy_deg"], abs=0.02)
    samples["right_gaze_point_valid"][:] = False
    samples["left_gaze_point_valid"][: len(left) // 2] = True
    assert ac.both_eyes_offset({name: values[:0] for name, values in samples.items()}, np.zeros(3)) is None


def test_targets_the_participant_did_not_look_at_are_left_out(tmp_path):
    samples = recording(error_x=0.01, jitter=0.002)
    t = samples["unix_ms"] = samples["system_time_stamp"] / 1000
    shown = shown_times()
    reading = (t >= shown[0][2]) & (t < shown[1][3])  # still at the bottom left while the first two were shown
    for eye in ac.EYES:
        samples[f"{eye}_gaze_point_on_display_area_x"][reading] = 0.2
        samples[f"{eye}_gaze_point_on_display_area_y"][reading] = 0.75
        for i, axis in enumerate("xyz"):
            samples[f"{eye}_gaze_point_in_user_coordinates_{axis}"][reading] = ucs(0.2, 0.75)[i]
    result = ac.measure(samples, shown)
    assert result["targets_missed"] == 2 and result["left"]["data_loss_pct"] == 0
    assert result["left"]["accuracy_deg"] == pytest.approx(expected_accuracy("left", 0.01), abs=0.05)
    assert result["per_target"]["left"][0]["accuracy_deg"] > 10  # kept as it was measured
    record = {"check": 1, "shown_unix_ms": [0, 1], "targets": shown, **result}
    assert "  2 of 9 targets not looked at, left out" in ac.describe(record, tmp_path, 1.0, 20.0)
    assert ac.measure({**recording(error_x=0.2), "unix_ms": t}, shown)["targets_missed"] == 0  # off everywhere
    assert ac.missed([None, None]).tolist() == [False, False]


def test_only_the_last_300_ms_of_each_target_count():
    samples = recording(error_x=0.01, settling=0.2)  # the eye still on its way before then: far off
    samples["unix_ms"] = samples["system_time_stamp"] / 1000
    result = ac.measure(samples, shown_times())
    assert result["right"]["accuracy_deg"] == pytest.approx(expected_accuracy("right", 0.01), 1e-3)


def test_lost_samples_count_as_data_loss_and_jitter_as_precision():
    samples = recording(lost_left=0.2, jitter=0.002, seed=4)
    samples["unix_ms"] = samples["system_time_stamp"] / 1000
    result = ac.measure(samples, shown_times())
    assert 8 < result["left"]["data_loss_pct"] < 35 and result["right"]["data_loss_pct"] == 0
    for eye in ("left", "right"):  # 0.002 of 600 mm is 1.2 mm, about 0.11 deg at 62 cm, per axis
        assert 0.05 < result[eye]["precision_std_deg"] < 0.3
        assert result[eye]["precision_rms_s2s_deg"] > result[eye]["precision_std_deg"]  # white noise: RMS-S2S = 1.4 STD


def test_samples_are_read_from_the_newest_chunks_back(tmp_path):
    samples = recording()
    write_chunks(tmp_path / "gaze", samples, size=100)
    got = ac.samples_between(tmp_path / "gaze", to_ms, START, START + 2000)
    assert got["unix_ms"].min() >= START and got["unix_ms"].max() < START + 2000
    assert len(got["unix_ms"]) == pytest.approx(2000 / 1000 * RATE, abs=1)
    assert np.all(np.diff(got["unix_ms"]) > 0)
    assert ac.samples_between(tmp_path / "gaze", to_ms, START + 10**7, START + 10**7 + 1) == {}


def test_a_damaged_chunk_is_left_out(tmp_path):
    samples = recording()
    write_chunks(tmp_path / "gaze", samples, size=100)
    newest = sorted((tmp_path / "gaze").glob("chunk_*.npz"))[-1]
    newest.write_bytes(newest.read_bytes()[:200])  # cut short, as by a full disk
    (tmp_path / "gaze" / "chunk_000999.npz").write_bytes(b"not a chunk")
    got = ac.samples_between(tmp_path / "gaze", to_ms, START, START + 2000)
    assert len(got["unix_ms"]) == pytest.approx(2000 / 1000 * RATE, abs=1)


def session(tmp_path, **state):
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    (tmp_path / "session.json").write_text(
        json.dumps({"pids": {"recorder": 123}, "start_unix_ms": START - 72 * 60_000, **state})
    )
    (tmp_path / "calibration.json").write_text(json.dumps({"left": {"accuracy_deg": 0.43}, "right": {}}))
    return tmp_path


def fake_show(display, positions, seconds):
    assert display == 1 and list(positions) == list(ac.TARGETS) and seconds == ac.DURATIONS_S
    return [(int(on * 1e6), int(off * 1e6)) for _, _, on, off in shown_times()]


def test_a_check_waits_for_the_recorder_to_save_its_gaze_then_appends_the_result(tmp_path):
    folder = session(tmp_path)
    samples = recording(error_x=0.01)
    early = samples["system_time_stamp"] / 1000 < START + 5000
    write_chunks(folder / "gaze", {k: v[early] for k, v in samples.items()})
    clock = {"now": 0.0}

    def sleep(seconds):  # meanwhile the recorder saves the rest
        clock["now"] += seconds * 1000
        write_chunks(folder / "gaze", {k: v[~early] for k, v in samples.items()}, first=50)

    record = ac.run_check(
        folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=17, now_ms=lambda: clock["now"], sleep=sleep
    )
    assert clock["now"] == 500  # one wait
    assert record["check"] == 1 and record["left"]["accuracy_deg"] == pytest.approx(
        expected_accuracy("left", 0.01), 1e-3
    )
    assert record["shown_unix_ms"] == [round(START), round(shown_times()[-1][3])]
    assert ac.checks(folder) == [record]
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    assert [e["name"] for e in events] == ["ACCURACY_CHECK_START", "ACCURACY_CHECK_END"]
    assert json.loads(events[0]["note"]) == {"check": 1}

    lines = ac.describe(record, folder, 1.0, 20.0)
    assert lines[0] == "Accuracy check 1, 1 h 12 min into the recording:"
    assert lines[1].startswith("  left  accuracy 0.5") and "(after calibration 0.43 deg)" in lines[1]
    assert "data loss 0.0%" in lines[2] and not any(line.startswith("WARNING") for line in lines)
    assert "over the 0.5 deg limit" in ac.describe(record, folder, 0.5, 20.0)[-1]

    assert ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)["check"] == 2


def test_without_saved_gaze_the_check_says_so(tmp_path):
    folder = session(tmp_path)
    (folder / "gaze").mkdir()
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["left"] is None and record["problem"] == "the recorder saved no gaze during the check"
    assert ac.describe(record, folder, 1.0, 20.0)[-1] == (
        "WARNING: The recorder saved no gaze during the check. Check that gaze is still arriving from the tracker."
    )


def test_without_eyes_in_view_the_check_says_so(tmp_path):
    folder = session(tmp_path)
    samples = recording(lost_left=1.0)
    for name in [n for n in samples if n.startswith("right_")]:
        samples[name] = samples[name.replace("right_", "left_")]
    write_chunks(folder / "gaze", samples)
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["problem"] == "the tracker found no eyes during the check" and record["samples"] > 0
    assert "sits in the tracker's view" in ac.describe(record, folder, 1.0, 20.0)[-1]


def test_gaze_without_eye_positions_gives_a_problem_not_a_crash(tmp_path):
    folder = session(tmp_path)
    samples = recording()
    for name in [n for n in samples if "user_coordinates" in n]:  # like the simulator's synthetic gaze
        del samples[name]
    write_chunks(folder / "gaze", samples)
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["left"] is None and "no eye positions" in record["problem"]
    assert ac.describe(record, folder, 1.0, 20.0)[-1] == (
        "WARNING: The saved gaze has no eye positions to measure angles from."
    )


@pytest.mark.parametrize(
    ("state", "capture", "reason"),
    [
        ({"startup_in_progress": True}, "tobii", "still starting"),
        ({"end_flash_attempted": True}, "tobii", "stopping"),
        ({}, "none", "records no gaze"),
        ({"pids": {}}, "tobii", "no gaze recorder"),
    ],
)
def test_a_check_needs_a_recording_with_gaze(tmp_path, state, capture, reason):
    assert "not recording" in ac.refusal(tmp_path)
    folder = session(tmp_path, **state)
    (folder / "metadata.json").write_text(json.dumps({"capture": {"gaze": capture}}))
    assert reason in ac.refusal(folder)
    with pytest.raises(RuntimeError, match=reason):
        ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert not (folder / "events.jsonl").exists()


def test_a_check_with_a_dead_recorder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "_alive", lambda pid: False)
    folder = session(tmp_path)
    assert "not running" in ac.refusal(folder)
    with pytest.raises(RuntimeError, match="not running"):
        ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert not (folder / "events.jsonl").exists()  # its time would date the end of the interrupted session


def test_targets_without_saved_gaze_count_as_lost_and_are_warned_about(tmp_path):
    folder = session(tmp_path)
    samples = recording(error_x=0.01)
    stopped = samples["system_time_stamp"] / 1000 < shown_times()[-2][2]  # the stream stops two targets early
    write_chunks(folder / "gaze", {k: v[stopped] for k, v in samples.items()})
    clock = {"now": 0.0}

    def sleep(seconds):
        clock["now"] += seconds * 1000

    record = ac.run_check(
        folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=17, now_ms=lambda: clock["now"], sleep=sleep
    )
    assert clock["now"] >= 17_000  # nothing from after the check was saved: it waited to the end
    assert record["targets_without_samples"] == 2
    assert (record["samples_missing"], record["samples_expected"]) == (36, 162)  # 18 samples in 300 ms at 60 Hz
    assert record["wait_timed_out"] == {"after_s": 17, "unsaved_samples": None}
    assert [t["data_loss_pct"] for t in record["per_target"]["left"][-2:]] == [100, 100]
    assert record["left"]["data_loss_pct"] == pytest.approx(200 / 9, abs=0.01)
    assert math.isfinite(record["left"]["accuracy_deg"])  # from the seven targets with gaze, as Titta averages
    lines = ac.describe(record, folder, 1.0, 50.0)
    assert lines[-2:] == [
        "WARNING: The recorder has no gaze for 36 of the 162 samples expected while the targets were measured "
        "(2 of the 9 targets have none), so they count as lost. Check that gaze is still arriving from the tracker.",
        "WARNING: No gaze from after the check had been saved 17 s after the check: the tracker may have stopped "
        "sending it. Check that gaze is still arriving from the tracker.",
    ]
    lines = ac.describe(record, folder, 1.0, 20.0)  # over the loss limit: the stream's fault, not the calibration's
    assert lines[-1] == (
        "WARNING: left eye data loss 22.2% is over the 20% limit; right eye data loss 22.2% is over the 20% limit, "
        "counting the samples the recorder did not save."
    )
    assert not any("calibrating" in line for line in lines)


def test_a_check_that_gave_up_on_a_recorder_behind_on_disk_says_so(tmp_path):
    folder = session(tmp_path)
    samples = recording(error_x=0.01)
    early = samples["system_time_stamp"] / 1000 < shown_times()[-2][2]
    write_chunks(folder / "gaze", {k: v[early] for k, v in samples.items()})
    (folder / "gaze" / "status.json").write_text(json.dumps({"n_unsaved": 120}))
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["wait_timed_out"] == {"after_s": 0, "unsaved_samples": 120}
    assert ac.describe(record, folder, 1.0, 50.0)[-1] == (
        "WARNING: The recorder still held 120 samples it had not written to disk 0 s after the check, and gaze it "
        "had not saved counts as lost. Check the free disk space."
    )


def test_a_partly_saved_target_counts_its_unsaved_samples_as_lost():
    samples = recording(error_x=0.01)
    samples["unix_ms"] = samples["system_time_stamp"] / 1000
    *_, hidden = shown_times()[4]
    window = np.flatnonzero((samples["unix_ms"] >= hidden - ac.WINDOW_MS) & (samples["unix_ms"] < hidden))
    keep = np.ones(len(samples["unix_ms"]), dtype=bool)
    keep[window[1:]] = False  # the stream stops one sample into the fifth target's window
    result = ac.measure({k: v[keep] for k, v in samples.items()}, shown_times())
    assert (result["samples_missing"], result["samples_expected"], result["targets_without_samples"]) == (17, 162, 0)
    assert result["per_target"]["left"][4]["data_loss_pct"] == pytest.approx(100 * 17 / 18, abs=0.01)
    assert result["left"]["data_loss_pct"] == pytest.approx(100 * 17 / 18 / 9, abs=0.01)


def test_timing_jitter_loses_no_samples():
    samples = recording(error_x=0.01)
    rng = np.random.default_rng(7)  # half a millisecond of jitter on a 16.7 ms step
    samples["system_time_stamp"] = samples["system_time_stamp"] + rng.normal(0, 500, len(samples["system_time_stamp"]))
    samples["unix_ms"] = samples["system_time_stamp"] / 1000
    result = ac.measure(samples, shown_times())
    assert result["samples_missing"] == 0 and result["left"]["data_loss_pct"] == 0


def test_tracking_loss_and_inaccuracy_point_at_their_own_causes(tmp_path):
    folder = session(tmp_path)
    calibration = json.loads((folder / "calibration.json").read_text())
    (folder / "calibration.json").write_text(json.dumps({**calibration, "pupil_mm": 3.3}))
    write_chunks(folder / "gaze", recording(error_x=0.01, lost_left=0.3, seed=4))
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["samples_missing"] == 0
    lossy = ac.describe(record, folder, 1.0, 20.0)
    assert lossy[-1].startswith("WARNING: left eye data loss") and lossy[-1].endswith(
        "Check that the participant sits in the tracker's view and that nothing covers their eyes."
    )
    record["pupil_mm"] = {"check": 4.6, "before": 4.7}
    inaccurate = ac.describe(record, folder, 0.3, 50.0)[-1]
    assert inaccurate.startswith("WARNING: left eye accuracy") and "calibrating for a new one" in inaccurate
    assert inaccurate.endswith(
        "The pupil is 1.3 mm larger than at the validation, and pupil size alone shifts gaze, so part of the offset "
        "may stay after a calibration on the grey screen."
    )
    record["pupil_mm"] = {"check": 3.8, "before": 3.9}  # 0.5 mm: no note
    assert ac.describe(record, folder, 0.3, 50.0)[-1].endswith("calibrating for a new one.")


def test_a_check_gives_the_pupil_during_it_beside_the_minute_before_and_the_validation(tmp_path):
    folder = session(tmp_path)
    calibration = json.loads((folder / "calibration.json").read_text())
    (folder / "calibration.json").write_text(json.dumps({**calibration, "pupil_mm": 3.3}))
    samples = recording(error_x=0.01)
    t = samples["system_time_stamp"] / 1000
    shown = shown_times()
    measured = np.zeros(len(t), dtype=bool)
    for *_, hidden in shown:
        measured |= (t >= hidden - ac.WINDOW_MS) & (t < hidden)
    for eye in ("left", "right"):  # 4 mm while working, 3 mm where the check measures, 9 mm between: not counted
        samples[f"{eye}_pupil_diameter"] = np.where(t < START, 4.0, np.where(measured, 3.0, 9.0)).astype(np.float32)
        samples[f"{eye}_pupil_valid"] = np.ones(len(t), bool)
    write_chunks(folder / "gaze", samples)
    record = ac.run_check(folder, 1, show=fake_show, to_unix_ms=to_ms, wait_s=0)
    assert record["pupil_mm"] == {"check": 3.0, "before": 4.0}
    assert record["settings"]["background"] == "the participant's screen"
    assert ac.describe(record, folder, 1.0, 20.0)[3] == (
        "  pupil 3.00 mm during the check | 4.00 mm the minute before | 3.30 mm at the validation after calibration"
    )
