import csv
import json
import shutil
from concurrent.futures.process import BrokenProcessPool
from importlib.metadata import version
from pathlib import Path

import h5py
import numpy as np
import pytest

from studytrace import cli, fixations
from studytrace.fixations import FixationError, classify, px_per_deg, rate_options, segments

T0_US = 5_000_000_000  # tracker clock at the first sample
WALL0_NS = 1_766_000_000_000_000_000


def gaze(n_fix=20, fix_ms=300, saccade_ms=50, gap_after=None, gap_s=2.0, seed=1):
    """Synthetic 60 Hz gaze: fixations at known places on a 1920 x 1080 screen, joined by straight saccades, with
    0.07 deg of noise; optionally no eyes for ``gap_s`` after fixation ``gap_after``."""
    rng = np.random.default_rng(seed)
    centres = [(200 + (i * 431) % 1500, 150 + (i * 277) % 780) for i in range(n_fix)]
    xs, ys, valid, truth = [], [], [], []
    t = 0
    for i, (cx, cy) in enumerate(centres):
        n = round(fix_ms * 60 / 1000)
        truth.append((t, cx, cy))
        xs += list(cx + rng.normal(0, 3, n))
        ys += list(cy + rng.normal(0, 3, n))
        valid += [True] * n
        t += n
        if i + 1 < len(centres):
            m = round(saccade_ms * 60 / 1000)
            nx, ny = centres[i + 1]
            xs += list(np.linspace(cx, nx, m + 2)[1:-1])
            ys += list(np.linspace(cy, ny, m + 2)[1:-1])
            valid += [True] * m
            t += m
        if gap_after == i:
            m = round(gap_s * 60)
            xs += [np.nan] * m
            ys += [np.nan] * m
            valid += [False] * m
            t += m
    ts = T0_US + np.round(np.arange(len(xs)) * 1e6 / 60).astype(np.int64)
    return ts, np.array(xs) / 1920, np.array(ys) / 1080, np.array(valid), truth


def session(tmp_path, ts, x, y, valid, distance_cm=65.0, **meta) -> Path:
    folder = tmp_path / "P01" / "S01"
    (folder / "gaze").mkdir(parents=True)
    record = {
        "display_px": [1920, 1080],
        "device": {"display_area_mm": [509.174, 286.411], "frequency_hz": 60.0},
        "viewing_distance_cm": distance_cm,
        **meta,
    }
    (folder / "metadata.json").write_text(json.dumps(record))
    (folder / "gaze" / "recording_meta.json").write_text(
        json.dumps({"clock_start": {"wall_ns": WALL0_NS, "device_us": T0_US}})
    )
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = ts
        for side in ("left", "right"):
            f[f"{side}_gaze_point_on_display_area_x"] = np.where(valid, x, np.nan).astype(np.float32)
            f[f"{side}_gaze_point_on_display_area_y"] = np.where(valid, y, np.nan).astype(np.float32)
            f[f"{side}_gaze_point_valid"] = valid
    return folder


def rows(folder):
    with open(folder / "derived" / "fixations.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_settings_follow_the_authors_advice_for_the_trackers_rate():
    assert rate_options(60) == {"downsampFilter": False, "steptime": 0.0, "downsamples": [2, 3]}
    assert rate_options(120) == {"chebyOrder": 7, "downsamples": [2, 3, 5]}
    assert rate_options(250) == {"downsamples": [2, 5, 10]}  # I2MC's defaults otherwise
    assert rate_options(33)["downsamples"] == [3]  # only factors that divide the rate
    assert px_per_deg(1920, 50.9174, 65.0) == pytest.approx(42.78, abs=0.01)  # I2MC's angle_to_pixels(1, ...)


def test_fixations_are_found_where_the_gaze_rested_and_carry_their_settings(tmp_path):
    ts, x, y, valid, truth = gaze()
    folder = session(tmp_path, ts, x, y, valid)
    report = classify(folder, max_drift_ms=50, workers=1)
    found = rows(folder)
    assert len(found) == len(truth) == report["fixations"]
    for row, (start, cx, cy) in zip(found, truth, strict=True):
        assert abs(float(row["x_px"]) - cx) < 3 and abs(float(row["y_px"]) - cy) < 3
        assert float(row["x_norm"]) == pytest.approx(float(row["x_px"]) / 1920, abs=1e-4)
        # A fixation lasts until its last sample ends: a whole number of samples, 18 for 300 ms at 60 Hz.
        samples = float(row["duration_ms"]) * 60 / 1000
        assert samples == pytest.approx(round(samples), abs=1e-3) and 15 <= round(samples) <= 19
        assert float(row["duration_ms"]) == pytest.approx(
            (int(row["end_system_us"]) - int(row["start_system_us"])) / 1000, abs=0.001
        )
        assert int(row["start_system_us"]) - ts[start] <= 50_000  # within three samples of where it began
        assert float(row["start_unix_ms"]) == pytest.approx(
            WALL0_NS / 1e6 + (int(row["start_system_us"]) - T0_US) / 1e3, abs=1
        )
    assert report["algorithm"] == f"I2MC {version('I2MC')}" and "doi:10.3758/s13428-016-0822-1" in report["citation"]
    settings = report["settings"]
    assert settings["maxMergeDist"] == pytest.approx(30.0, abs=0.01)  # the authors' own screen and distance
    assert settings["downsamples"] == [2, 3] and settings["downsampFilter"] is False
    assert report["viewing_distance"] == "entered at calibration"  # no eye positions in this file to measure from
    assert report["median_duration_ms"] == pytest.approx(300, abs=0.1)
    assert report["segment_s"] == 300 and report["split_s"] == 0.2 and report["warnings"] == []
    assert "code" not in report and "code_line" not in found[0]  # no CodeGRITS gaze in this session


def test_each_stretch_is_seeded_with_its_first_sample_so_a_rerun_gives_the_same_fixations(tmp_path, monkeypatch):
    # I2MC's k-means draws its starting points from NumPy's global generator: on P44 three unseeded runs of the same
    # minute found 156, 157 and 156 fixations. Synthetic gaze is too regular to show it, so the seeds are checked.
    monkeypatch.setattr(fixations, "SEGMENT_S", 3.0)
    ts, x, y, valid, _ = gaze(n_fix=24, gap_after=11)
    folder = session(tmp_path, ts, x, y, valid)
    seeds, seed = [], np.random.seed
    monkeypatch.setattr(np.random, "seed", lambda value: (seeds.append(value), seed(value)))
    classify(folder, max_drift_ms=50, workers=1)
    assert seeds == [a for a, _ in segments(ts, valid)] and len(seeds) == 2
    first = (folder / "derived" / "fixations.csv").read_bytes()
    classify(folder, max_drift_ms=50, workers=1)
    assert (folder / "derived" / "fixations.csv").read_bytes() == first


def test_thresholds_in_pixels_keep_their_angle_on_another_screen(tmp_path):
    ts, x, y, valid, _ = gaze(n_fix=6)
    folder = session(tmp_path, ts, x, y, valid, distance_cm=50.0, display_px=[3840, 2160])
    settings = classify(folder, max_drift_ms=50, workers=1)["settings"]
    scale = px_per_deg(3840, 50.9174, 50.0) / px_per_deg(1920, 50.9174, 65.0)
    assert settings["maxMergeDist"] == pytest.approx(30 * scale) and settings["xres"] == 3840


def test_long_recordings_run_in_stretches_cut_where_the_eyes_were_away(tmp_path, monkeypatch):
    monkeypatch.setattr(fixations, "SEGMENT_S", 3.0)
    ts, x, y, valid, truth = gaze(n_fix=24, gap_after=11)
    assert [b - a for a, b in segments(ts, valid)] != [len(ts)]
    folder = session(tmp_path, ts, x, y, valid)
    report = classify(folder, max_drift_ms=50, workers=2)  # in two processes
    assert report["stretches"] == 2 and report["stretches_given_up"] == 0
    assert len(rows(folder)) == len(truth)


@pytest.mark.parametrize(
    "raised, expected", [(KeyboardInterrupt, KeyboardInterrupt), (BrokenProcessPool, FixationError)]
)
def test_a_cancel_or_a_dead_worker_stops_every_worker_at_once_and_writes_nothing(
    tmp_path, monkeypatch, raised, expected
):
    """StudyGaze's Cancel sends SIGINT to the main process only, and a worker killed for memory takes its stretch
    with it: either way the other workers are stopped at once and nothing is written. (A multiprocessing.Pool would
    replace a dead worker and wait forever for its stretch.)"""
    monkeypatch.setattr(fixations, "SEGMENT_S", 3.0)
    ts, x, y, valid, _ = gaze(n_fix=24, gap_after=11)
    folder = session(tmp_path, ts, x, y, valid)
    calls = []

    class Pool:
        def __init__(self, workers, mp_context):
            calls.append(("start", workers, mp_context.get_start_method()))

        def map(self, function, jobs):
            calls.append(("map", len(jobs)))
            raise raised

        def shutdown(self, wait, cancel_futures):
            calls.append(("shutdown", wait, cancel_futures))

    class Worker:
        def terminate(self):
            calls.append("terminate")

    monkeypatch.setattr(fixations, "ProcessPoolExecutor", Pool)
    monkeypatch.setattr(fixations.multiprocessing, "active_children", lambda: [Worker(), Worker()])
    with pytest.raises(expected):
        classify(folder, max_drift_ms=50, workers=2)
    assert calls == [("start", 2, "spawn"), ("map", 2), "terminate", "terminate", ("shutdown", False, True)]
    assert not (folder / "derived" / "fixations.csv").exists()


def test_a_stretch_is_cut_only_where_i2mc_would_not_interpolate(monkeypatch):
    monkeypatch.setattr(fixations, "SEGMENT_S", 1.0)
    ts = np.arange(600, dtype=np.int64) * 16_667
    valid = np.ones(600, bool)
    valid[100:105] = False  # 83 ms, which I2MC fills in: no cut
    valid[300:330] = False  # 0.5 s, a blink: I2MC leaves it, so no fixation spans it
    assert segments(ts, valid) == [(0, 300), (330, 600)]
    assert segments(ts, np.zeros(600, bool)) == []


def test_a_session_without_its_geometry_or_at_too_low_a_rate_says_why(tmp_path):
    ts, x, y, valid, _ = gaze(n_fix=3)
    folder = session(tmp_path, ts, x, y, valid, display_px=None)
    with pytest.raises(FixationError, match="display size"):
        classify(folder, max_drift_ms=50, workers=1)
    # The simulator writes a display area of 0 x 0 when a display does not report its size.
    meta = json.loads((folder / "metadata.json").read_text())
    meta |= {"display_px": [1920, 1080], "device": {"display_area_mm": [0, 0], "frequency_hz": 60.0}}
    (folder / "metadata.json").write_text(json.dumps(meta))
    with pytest.raises(FixationError, match="each must be above 0"):
        classify(folder, max_drift_ms=50, workers=1)
    meta["device"] = {"display_area_mm": [509.174, 286.411], "frequency_hz": 30.0}
    (folder / "metadata.json").write_text(json.dumps(meta))
    with pytest.raises(FixationError, match="below 40 Hz"):
        classify(folder, max_drift_ms=50, workers=1)
    assert not (folder / "derived" / "fixations.csv").exists()


def test_linked_files_are_neither_read_nor_written_through(tmp_path):
    ts, x, y, valid, _ = gaze(n_fix=3)
    folder = session(tmp_path, ts, x, y, valid)
    elsewhere = tmp_path / "elsewhere.csv"
    elsewhere.write_text("keep\n")
    (folder / "derived").mkdir()
    (folder / "derived" / "fixations.csv").symlink_to(elsewhere)
    with pytest.raises(FixationError, match="is a link"):
        classify(folder, max_drift_ms=50, workers=1)
    assert elsewhere.read_text() == "keep\n"
    (folder / "derived" / "fixations.csv").unlink()
    (folder / "gaze" / "gaze.h5").rename(tmp_path / "gaze.h5")
    (folder / "gaze" / "gaze.h5").symlink_to(tmp_path / "gaze.h5")
    with pytest.raises(FixationError, match="is a link: StudyTrace classifies only"):
        classify(folder, max_drift_ms=50, workers=1)


def test_the_command_reports_the_fixations_and_where_the_settings_are(tmp_path, capsys):
    ts, x, y, valid, truth = gaze(n_fix=8)
    folder = session(tmp_path, ts, x, y, valid)
    assert cli.main(["fixations", "P01", "S01", "--root", str(tmp_path), "--workers", "1"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"{len(truth)} fixations (median ")
    assert "derived/fixations.json" in out and "app looked at" not in out
    t0 = WALL0_NS // 1_000_000 - 1000
    (folder / "foreground.jsonl").write_text(json.dumps({"unix_ms": t0, "app_name": "x", "bundle_id": "b"}) + "\n")
    window = {"app": "Caf\u00e9", "bundle_id": "b", "box": [0, 0, 1920, 1080]}
    (folder / "windows.jsonl").write_text(
        json.dumps({"unix_ms": t0, "screen": [0, 0, 1920, 1080], "windows": [window]})
    )
    assert cli.main(["fixations", "P01", "S01", "--root", str(tmp_path), "--workers", "1"]) == 0
    out = capsys.readouterr().out
    assert "Fixation time by the app looked at: Caf\\xe9 2 s; 0 switches" in out and out.isascii()
    (tmp_path / "P01" / "S01" / "session.json").write_text("{}")  # still recording
    assert cli.main(["fixations", "P01", "S01", "--root", str(tmp_path)]) == 1


def test_without_ids_every_session_that_lacks_its_fixations_gets_them(tmp_path, capsys):
    ts, x, y, valid, _ = gaze(n_fix=8)
    first, broken, second, open_ = (tmp_path / name / "S01" for name in ("P01", "P02", "P03", "P04"))
    session(tmp_path, ts, x, y, valid)
    for folder in (broken, second, open_):
        shutil.copytree(first, folder)
    (open_ / "session.json").write_text("{}")  # still recording
    (broken / "gaze" / "gaze.h5").write_bytes(b"not gaze")
    run = ["fixations", "--root", str(tmp_path), "--workers", "1"]
    assert cli.main(run) == 1  # one could not be read, and the others still have theirs
    out = capsys.readouterr().out
    assert [line for line in out.splitlines() if " of 3" in line] == [
        "P01 S01, 1 of 3",
        "P02 S01, 2 of 3",
        "P03 S01, 3 of 3",
    ]
    assert all((folder / "derived" / "fixations.csv").is_file() for folder in (first, second))
    assert not (open_ / "derived").exists()
    shutil.rmtree(broken)
    assert cli.main(run) == 0
    assert capsys.readouterr().out == "Every stopped session with gaze has its fixations\n"
    assert cli.main(["fixations", "P01", "--root", str(tmp_path)]) == 1


IDE = "com.jetbrains.intellij"


def codegrits(
    folder,
    ts,
    x,
    lines,
    offset_ms=15.0,
    covered=(),
    token=None,
    one_eye=None,
    jitter_ms=None,
    within_tolerance=True,
    kind=lambda line: "IDENTIFIER",
):
    """CodeGRITS's gaze for the same samples, ``offset_ms`` ahead of StudyTrace's clock (plus ``jitter_ms[i]``), on
    line ``lines[i]`` of a project file (token ``t<line>``, or ``token(line)``), or on no code where it is negative;
    where ``one_eye[i]``, the right eye is lost and CodeGRITS maps nothing, as it does. The IDE is in front except
    during the ``covered`` spans (StudyTrace unix ms), when Chrome is."""
    from xml.sax.saxutils import quoteattr

    unix_ms = WALL0_NS / 1e6 + (ts - T0_US) / 1000
    run = folder / "codegrits_raw" / "1766000000000"
    run.mkdir(parents=True)
    (run / "ide_tracking.xml").write_text(
        '<?xml version="1.0"?><ide_tracking><environment project_path="/Users/someone/proj" '
        'screen_size="(1920,1080)"/></ide_tracking>'
    )
    one_eye = np.zeros(len(ts), bool) if one_eye is None else one_eye
    jitter_ms = np.zeros(len(ts)) if jitter_ms is None else jitter_ms
    gazes = []
    for t, gx, line, lost, jitter in zip(unix_ms, x, lines, one_eye, jitter_ms, strict=True):
        eye = f'gaze_point_x="{gx}" gaze_point_y="0.5" gaze_validity="1"'
        right = 'gaze_point_x="NaN" gaze_point_y="NaN" gaze_validity="0"' if lost else eye
        name = token(line) if token else f"t{line}"
        place = (
            f'<location path="/Users/someone/proj/src/Foo.java" line="{line}" column="{int(gx * 192)}" x="1" y="1"/>'
            f"<ast_structure token={quoteattr(name)} type={quoteattr(kind(line))}/>"
            if line >= 0 and not lost
            else ""
        )
        stamp = round(t + offset_ms + jitter)
        gazes.append(f'<gaze timestamp="{stamp}"><left_eye {eye}/><right_eye {right}/>{place}</gaze>')
    (run / "eye_tracking.xml").write_text(
        '<?xml version="1.0"?><eye_tracking><setting eye_tracker="x" sample_frequency="60"/><gazes>'
        + "".join(gazes)
        + "</gazes></eye_tracking>"
    )
    front = [(unix_ms[0] - 1000, IDE)] + [row for a, b in covered for row in ((a, "com.google.Chrome"), (b, IDE))]
    (folder / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": int(t), "app_name": "x", "bundle_id": b}) + "\n" for t, b in front)
    )
    (folder / "derived").mkdir(exist_ok=True)
    (folder / "derived" / "alignment_report.json").write_text(
        json.dumps({"offset_ms": offset_ms, "within_tolerance": within_tolerance})
    )


def test_each_fixation_gets_the_code_line_most_of_codegrits_samples_were_on(tmp_path):
    ts, x, y, valid, truth = gaze(n_fix=6)
    folder = session(tmp_path, ts, x, y, valid)
    per_fix = round(300 * 60 / 1000)
    lines = np.full(len(ts), 99)  # saccades
    for k, (start, _, _) in enumerate(truth):
        lines[start : start + per_fix] = 10 + k
    lines[truth[1][0] + 5 : truth[1][0] + 9] = 51  # four samples of the second fixation fell on another line
    lines[truth[4][0] : truth[4][0] + per_fix] = -1  # CodeGRITS found no code under the fifth
    wall = WALL0_NS / 1e6 + np.array([start for start, _, _ in truth]) * 1000 / 60
    codegrits(  # Chrome in front for the third; the sixth's token has a comma and quotes
        folder,
        ts,
        x,
        lines,
        covered=[(wall[2] - 30, wall[3] - 30)],
        token=lambda n: 'f(a, "b")' if n == 15 else f"t{n}",
        kind=lambda n: "END_OF_LINE_COMMENT" if n == 13 else "IDENTIFIER",
    )
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)

    found = rows(folder)
    assert [r["code_line"] for r in found] == ["10", "11", "", "13", "", "15"]
    assert [r["code_token"] for r in found] == ["t10", "t11", "", "t13", "", 'f(a, "b")']
    types = ["IDENTIFIER", "IDENTIFIER", "", "END_OF_LINE_COMMENT", "", "IDENTIFIER"]
    assert [r["code_token_type"] for r in found] == types
    assert [r["code_file"] for r in found] == ["/src/Foo.java"] * 2 + [""] + ["/src/Foo.java", "", "/src/Foo.java"]
    assert float(found[0]["code_share"]) >= 0.9 and 0.6 < float(found[1]["code_share"]) < 0.9
    assert report["code"]["fixations"] == {
        "on_code": 4,
        "off_code": 1,
        "line_covered": 0,
        "other_app_in_front": 1,
        "foreground_unknown": 0,
        "no_codegrits_gaze": 0,
    }
    assert report["code"]["time_basis"] == "codegrits_corrected" and report["code"]["offset_ms"] == 15.0
    assert "doi:10.1109/ICSE-Companion58688.2023.00022" in report["code"]["citation"]

    # Without an IDE to check the front app against, no fixation is given code or counted off it.
    report = classify(folder, max_drift_ms=10.0, workers=1)
    assert report["code"]["fixations"]["foreground_unknown"] == 6 and report["code"]["median_share"] is None
    assert {r["code_line"] for r in rows(folder)} == {""}


def test_gaze_off_the_editor_while_another_app_was_in_front_is_not_counted_as_off_code(tmp_path):
    """CodeGRITS keeps mapping gaze while Chrome is in front: a fixation it placed on no file then was on Chrome,
    and counting it as off code would lower the share of IntelliJ fixations on code (P44: 47.8% instead of 63.1%)."""
    ts, x, y, valid, truth = gaze(n_fix=6)
    folder = session(tmp_path, ts, x, y, valid)
    per_fix = round(300 * 60 / 1000)
    lines = np.full(len(ts), 99)
    for k, (start, _, _) in enumerate(truth):
        lines[start : start + per_fix] = 10 + k
    for k in (2, 4):  # CodeGRITS found no code under the third (Chrome in front) and the fifth (IntelliJ in front)
        lines[truth[k][0] : truth[k][0] + per_fix] = -1
    wall = WALL0_NS / 1e6 + np.array([start for start, _, _ in truth]) * 1000 / 60
    codegrits(folder, ts, x, lines, covered=[(wall[2] - 30, wall[3] - 30)])
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert report["code"]["fixations"] == {
        "on_code": 4,
        "off_code": 1,
        "line_covered": 0,
        "other_app_in_front": 1,
        "foreground_unknown": 0,
        "no_codegrits_gaze": 0,
    }


def test_a_fixation_votes_with_its_own_samples_that_codegrits_could_map(tmp_path):
    ts, x, y, valid, _ = gaze(n_fix=6)
    folder = session(tmp_path, ts, x, y, valid)
    classify(folder, max_drift_ms=10.0, workers=1)  # without CodeGRITS: where each fixation's samples are
    period = 1e6 / 60
    ends = [int(r["end_system_us"]) - period for r in rows(folder)]  # a fixation ends a period after its last sample
    spans = [
        (int(np.searchsorted(ts, int(r["start_system_us"]))), int(np.searchsorted(ts, end - 1)))
        for r, end in zip(rows(folder), ends, strict=True)
    ]
    assert len(spans) == 6 and all(abs(ts[last] - end) <= 1 for (_, last), end in zip(spans, ends, strict=True))
    lines, one_eye, jitter = np.full(len(ts), 99), np.zeros(len(ts), bool), np.zeros(len(ts))
    for k, (first, last) in enumerate(spans):
        lines[first : last + 1] = 20 + k
        if last + 1 < len(ts):
            jitter[last + 1] = -1.0  # the next sample's time a millisecond early, as CodeGRITS's often are
        jitter[first] = +1.0
    first, last = spans[0]
    one_eye[first : first + (last - first) * 2 // 3] = True  # most of the first fixation with one eye
    one_eye[spans[2][0] : spans[2][1] + 1] = True  # all of the third
    codegrits(folder, ts, x, lines, one_eye=one_eye, jitter_ms=jitter, within_tolerance=False)
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)

    found = rows(folder)
    assert [r["code_line"] for r in found] == ["20", "21", "", "23", "24", "25"]
    assert {r["code_share"] for r in found} == {"1", ""}  # each fixation's own samples, and no neighbour's
    assert report["code"]["fixations"]["no_codegrits_gaze"] == 1 and report["code"]["fixations"]["off_code"] == 0
    assert any("isn't aligned" in note for note in report["warnings"])

    # A run CodeGRITS damaged is passed over and named; a linked run is not read; with no sample CodeGRITS could map,
    # every fixation says so.
    (folder / "codegrits_raw" / "1766000000001").mkdir()
    (folder / "codegrits_raw" / "1766000000001" / "eye_tracking.xml").write_text("<eye_tracking><gazes>")
    (tmp_path / "elsewhere").mkdir()
    (folder / "codegrits_raw" / "1766000000002").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "elsewhere" / "eye_tracking.xml").write_text("<eye_tracking><gazes>")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert [n for n in report["warnings"] if "invalid or linked XML" in n] == [
        "codegrits_raw/1766000000001/eye_tracking.xml: invalid or linked XML gave no code lines"
    ]
    assert report["code"]["fixations"]["on_code"] == 5
    for run in ("1766000000000", "1766000000001"):
        shutil.rmtree(folder / "codegrits_raw" / run)
    (folder / "codegrits_raw" / "1766000000002").unlink()
    (folder / "derived" / "alignment_report.json").unlink()
    codegrits(folder, ts, x, lines, one_eye=np.ones(len(ts), bool))
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert report["code"]["fixations"]["no_codegrits_gaze"] == 6 and report["code"]["median_share"] is None


def test_a_source_file_is_named_from_the_project_folder_and_never_with_the_home_folder():
    project = fixations._project_file
    assert project("/src/Foo.java", "/Users/a/proj") == "/src/Foo.java"  # as CodeGRITS writes project files
    assert project("/Users/a/proj/src/Foo.java", "/Users/a/proj") == "/src/Foo.java"
    assert project("/Users/a/proj/src/Foo.java", "/Users/a/proj/") == "/src/Foo.java"
    assert project("C:\\Users\\a\\proj\\src\\Foo.java", "C:\\Users\\a\\proj") == "/src/Foo.java"
    assert project("/Users/a/projects/x.java", "/Users/a/proj") == "~/projects/x.java"
    assert project("/home/b/jdk/String.java", "") == "~/jdk/String.java"
    assert project("C:\\Users\\c\\p\\A.java", "") == "~\\p\\A.java"
    assert project("C:/Users/c/.jdks/A.java", "") == "~/.jdks/A.java"  # IntelliJ on Windows writes forward slashes
    assert project("/opt/lib/A.java", "/Users/a/proj") == "/opt/lib/A.java"


def test_each_fixation_gets_the_intellij_area_under_it_from_the_bridges_layout(tmp_path):
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid)
    wall = WALL0_NS / 1e6 + np.array([start for start, _, _ in truth]) * 1000 / 60
    front = [(wall[0] - 1000, IDE), (wall[2] - 30, "com.google.Chrome"), (wall[3] - 30, IDE)]
    (folder / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": int(t), "app_name": "x", "bundle_id": b}) + "\n" for t, b in front)
    )
    screen = {"screen": [0, 0, 1920, 1080], "frame": [0, 0, 1920, 1080]}
    docked = [
        {"name": "editor", "box": [300, 100, 1100, 600], "layer": 1},
        {"name": "tool:Project", "box": [0, 100, 300, 600], "layer": 1},
        {"name": "tool:Terminal", "box": [0, 700, 1920, 380], "layer": 1},
        {"name": "tool:GitHub Copilot Chat", "box": [600, 400, 100, 100], "layer": 3},  # floating over the editor
    ]
    layouts = [
        {"unix_ms": int(wall[0] - 500), **screen, "areas": docked},
        {"unix_ms": int(wall[4] - 30), "areas": None},  # IntelliJ's UI thread was busy
        {
            "unix_ms": int(wall[5] - 30),
            **screen,
            "areas": [{"name": "editor", "box": [300, 100, 1100, 980], "layer": 1}],
        },
    ]
    (folder / "ide_layout.jsonl").write_text("".join(json.dumps(row) + "\n" for row in layouts) + "{damaged\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)

    assert [r["ide_area"] for r in rows(folder)] == [
        "tool:Project",
        "tool:GitHub Copilot Chat",
        "",  # another app in front
        "ide",
        "unknown",  # in front, but the bridge could not say
        "editor",
    ]
    assert report["ide_areas"]["fixations"] == {
        "tool:Project": 1,
        "tool:GitHub Copilot Chat": 1,
        "ide": 1,
        "unknown": 1,
        "editor": 1,
    }
    assert report["ide_areas"]["not_in_front"] == 1 and "code" not in report  # no CodeGRITS here
    assert sum(report["ide_areas"]["seconds"].values()) == pytest.approx(1.5, abs=0.15)
    assert "doi:10.1145/3603555.3603571" in report["ide_areas"]["citation"]
    # Attention switches between areas (Sharafi et al., 2015); another app in front or an unknown area breaks them.
    assert report["ide_areas"]["switches"] == {"tool:Project > tool:GitHub Copilot Chat": 1}
    assert "doi:10.1109/APSEC.2015.53" in report["ide_areas"]["switch_citation"]

    (folder / "ide_layout.jsonl").unlink()
    classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert "ide_area" not in rows(folder)[0]


def test_each_fixation_gets_the_app_whose_window_was_under_it_even_when_another_app_was_in_front(tmp_path):
    """With IntelliJ and a chat in Chrome side by side, a participant reading code while typing a prompt has Chrome in
    front and their eyes on IntelliJ: the app under the gaze, from the window list, is the one looked at."""
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid, config={"quality": {"foreground_poll_hz": 4.0}})
    wall = WALL0_NS / 1e6 + np.array([start for start, _, _ in truth]) * 1000 / 60
    chrome = {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [1000, 0, 920, 1080]}
    intellij = {"app": "IntelliJ IDEA", "bundle_id": IDE, "box": [0, 0, 1920, 1080]}
    screen = [0, 0, 1920, 1080]
    windows = [
        {"unix_ms": int(wall[0] - 500), "screen": screen, "windows": [chrome, intellij]},  # Chrome on top, at right
        {"unix_ms": int(wall[4] - 30), "windows": None},  # the window list could not be read
        {"unix_ms": int(wall[5] - 30), "screen": screen, "windows": []},  # the desktop only
    ]
    (folder / "windows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in windows))
    front = [(wall[0] - 1000, "com.google.Chrome")]  # Chrome in front throughout
    (folder / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": int(t), "app_name": "x", "bundle_id": b}) + "\n" for t, b in front)
    )
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)

    assert [r["gaze_app"] for r in rows(folder)] == [
        "IntelliJ IDEA",
        "IntelliJ IDEA",
        "Google Chrome",
        "Google Chrome",
        "",
        "(no window)",
    ]
    apps = report["apps"]
    assert apps["fixations"] == {"IntelliJ IDEA": 2, "Google Chrome": 2, "(no window)": 1} and apps["unknown"] == 1
    assert apps["read_hz"] == 4.0  # from the session's config
    assert sum(apps["seconds"].values()) == pytest.approx(1.5, abs=0.1)
    assert apps["switches"] == {"IntelliJ IDEA > Google Chrome": 1}
    assert "doi:10.1109/APSEC.2015.53" in apps["switch_citation"]

    (folder / "foreground.jsonl").write_text("")  # no foreground log: nothing says the windows logged still held
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert report["apps"]["unknown"] == 6 and {r["gaze_app"] for r in rows(folder)} == {""}
    (folder / "windows.jsonl").unlink()  # a session from before the window list
    assert "apps" not in classify(folder, max_drift_ms=10.0, workers=1) and "gaze_app" not in rows(folder)[0]


def test_fixations_on_an_ai_chat_in_chrome_get_the_part_of_it_under_them(tmp_path):
    """The chat beside IntelliJ: StudyBrowser's layout row puts the answer and its code block on the screen, and the
    fixations in Chrome's window get them (``chat_area``, ``chat_message``); those in IntelliJ's get none."""
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid)
    wall = WALL0_NS / 1e6 + np.array([start for start, _, _ in truth]) * 1000 / 60
    chrome = {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [1000, 0, 920, 1080]}
    intellij = {"app": "IntelliJ IDEA", "bundle_id": IDE, "box": [0, 0, 1920, 1080]}
    window_row = {"unix_ms": int(wall[0] - 500), "screen": [0, 0, 1920, 1080], "windows": [chrome, intellij]}
    (folder / "windows.jsonl").write_text(json.dumps(window_row) + "\n")
    (folder / "foreground.jsonl").write_text(
        json.dumps({"unix_ms": int(wall[0] - 1000), "app_name": "x", "bundle_id": "com.google.Chrome"}) + "\n"
    )
    layout = {  # the viewport is 920 x 1000 at zoom 1, below 80 points of tabs and toolbar: its origin is (1000, 80)
        "t": wall[0] - 200, "k": "layout", "tabId": 7, "frameId": 0, "url": "https://chatgpt.com/c/abc",
        "conversation": "/c/abc", "win": [1000, 0, 920, 1080], "view": [920, 1000], "dpr": 2, "zoom": 1,
        "boxes": [
            {"area": "answer", "index": 1, "id": "m1", "box": [0, 0, 920, 900]},
            {"area": "code", "index": 1, "id": "m1", "box": [400, 100, 200, 100]},
        ],
    }  # fmt: skip
    (folder / "browser").mkdir()
    (folder / "browser" / "events.jsonl").write_text(json.dumps(layout) + "\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)

    found = rows(folder)
    assert [(r["chat_area"], r["chat_message"]) for r in found] == [("", "")] * 2 + [
        ("answer", "m1"),  # (62, 624) in the page
        ("code", "m1"),  # (493, 121)
    ] + [("", "")] * 2
    chat = report["chat_areas"]
    assert chat["fixations"] == {"answer": 1, "code": 1} and chat["placed_by"] == {"window": 2}
    assert (chat["answers_in_view"], chat["answers_looked_at"]) == (1, 1)
    with open(folder / "derived" / "chat_answers.csv", newline="") as f:
        table = list(csv.DictReader(f))
    assert [(row["answer"], row["fixations"], row["chars"]) for row in table] == [("m1", "2", "")]
    (folder / "browser" / "events.jsonl").unlink()  # no StudyBrowser 0.5.0: no columns and no summary
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert "chat_areas" not in report and "chat_area" not in rows(folder)[0]


def test_code_lines_count_where_intellijs_window_is_on_top_under_the_gaze_whatever_app_is_in_front(tmp_path):
    """CodeGRITS maps gaze into the editor even under another window. With the windows logged, a code location counts
    where IntelliJ's window was on top under the gaze: side by side with a chat that has the keyboard, gaze on the
    code keeps its lines, and gaze on the chat over the editor loses them, in the fixations and the timeline alike."""
    from studytrace.timeline import build_timeline, code_gate

    ts, x, y, valid, truth = gaze(n_fix=6)  # centres at x 200, 631, 1062, 1493, 424, 855 of 1920
    folder = session(tmp_path, ts, x, y, valid)
    per_fix = round(300 * 60 / 1000)
    lines = np.full(len(ts), 99)  # saccades
    for k, (start, _, _) in enumerate(truth):
        lines[start : start + per_fix] = 10 + k
    unix_ms = WALL0_NS / 1e6 + (ts - T0_US) / 1000
    codegrits(folder, ts, x, lines, covered=[(unix_ms[0] - 500, unix_ms[-1] + 1000)])  # Chrome in front throughout
    chrome = {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [1000, 0, 920, 1080]}
    intellij = {"app": "IntelliJ IDEA", "bundle_id": IDE, "box": [0, 0, 1920, 1080]}  # under Chrome at the right
    row = {"unix_ms": int(unix_ms[0] - 800), "screen": [0, 0, 1920, 1080], "windows": [chrome, intellij]}
    (folder / "windows.jsonl").write_text(json.dumps(row) + "\n")

    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert [r["code_line"] for r in rows(folder)] == ["10", "11", "", "", "14", "15"]
    assert report["code"]["fixations"]["on_code"] == 4 and report["code"]["fixations"]["other_app_in_front"] == 2
    timeline = build_timeline(folder, IDE, 30.0)
    kinds = timeline[timeline["source"] == "codegrits_gaze"]["kind"].value_counts().to_dict()
    assert kinds == {
        "code_location": int((x * 1920 < 1000).sum()),
        "code_location_suppressed": int((x * 1920 >= 1000).sum()),
    }
    gate = code_gate(folder, IDE, 0.1)  # the foreground logger quiet: a window row no longer holds either
    assert set(gate(np.round(unix_ms[:3]), x[:3], np.full(3, 0.5))) == {"code_location_ungated"}

    (folder / "windows.jsonl").write_text(json.dumps({"unix_ms": row["unix_ms"], "windows": None}) + "\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert report["code"]["fixations"]["other_app_in_front"] == 6  # windows unknown: by the app in front, as before
    assert report["code"]["gate"] == "front_app" and "windows.jsonl" not in report["code"]["rule"]  # so it says


def test_a_line_under_an_intellij_area_over_the_editor_is_not_one_looked_at(tmp_path, capsys):
    """CodeGRITS maps gaze into the editor under IntelliJ's own popups and tool windows, and onto the lines around a
    pending inline suggestion. Where the bridge put a fixation on such an area, it keeps no code line."""
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid)
    per_fix = round(300 * 60 / 1000)
    lines = np.full(len(ts), 99)
    for k, (start, _, _) in enumerate(truth):
        lines[start : start + per_fix] = 10 + k
    codegrits(folder, ts, x, lines)  # IntelliJ in front throughout
    wall = WALL0_NS / 1e6 + (ts[0] - T0_US) / 1000
    areas = [
        {"name": "editor", "box": [0, 0, 1920, 1080], "layer": 1},
        {"name": "tool:Terminal", "box": [1000, 600, 300, 200], "layer": 2},  # sliding over the editor
        {"name": "suggestion:com.github.copilot", "box": [400, 460, 60, 40], "layer": 1},  # in the editor: smaller
        {"name": "completion", "box": [800, 700, 120, 100], "layer": 3},
    ]
    layout = {"unix_ms": int(wall - 500), "screen": [0, 0, 1920, 1080], "frame": [0, 0, 1920, 1080], "areas": areas}
    (folder / "ide_layout.jsonl").write_text(json.dumps(layout) + "\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    found = rows(folder)
    assert [r["ide_area"] for r in found] == [
        "editor",
        "editor",
        "tool:Terminal",
        "editor",
        "suggestion:com.github.copilot",
        "completion",
    ]
    assert [r["code_line"] for r in found] == ["10", "11", "", "13", "", ""]
    assert report["code"]["fixations"]["on_code"] == 3 and report["code"]["fixations"]["line_covered"] == 3
    assert "line_covered" in report["code"]["rule"]
    assert cli.main(["fixations", "P01", "S01", "--root", str(tmp_path), "--workers", "1"]) == 0
    assert "; 3 on a tool window, popup, dialog, sticky line or suggestion over the editor" in capsys.readouterr().out


def test_only_an_area_over_the_editor_takes_a_fixation_s_code_line(tmp_path):
    """The sticky lines at the editor's top cover the lines CodeGRITS maps gaze to. IntelliJ's window around the editor
    and the screen outside it cover nothing: a line there says CodeGRITS and the bridge disagree at an edge, and is kept.
    Where most code lines are lost to an area over the editor, fixations.json says which."""
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid)
    per_fix = round(300 * 60 / 1000)
    lines = np.full(len(ts), 99)
    for k, (start, _, _) in enumerate(truth):
        lines[start : start + per_fix] = 10 + k
    codegrits(folder, ts, x, lines)
    wall = WALL0_NS / 1e6 + (ts[0] - T0_US) / 1000
    areas = [
        {"name": "editor", "box": [0, 0, 1000, 600], "layer": 1},
        {"name": "sticky_lines", "box": [0, 100, 1000, 80], "layer": 1},
    ]
    layout = {"unix_ms": int(wall - 500), "screen": [0, 0, 1920, 1080], "frame": [0, 0, 1400, 1080], "areas": areas}
    (folder / "ide_layout.jsonl").write_text(json.dumps(layout) + "\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    found = rows(folder)
    assert [r["ide_area"] for r in found] == ["sticky_lines", "editor", "ide", "outside", "editor", "ide"]
    assert [r["code_line"] for r in found] == ["", "11", "12", "13", "14", "15"]
    assert report["code"]["fixations"]["on_code"] == 5 and report["code"]["fixations"]["line_covered"] == 1
    assert not report["warnings"]

    dialog = {"name": "dialog", "box": [0, 0, 1920, 1080], "layer": 4, "class": "com.example.StuckDialog"}
    layout["areas"] = [*areas, dialog]  # a window that never went away
    (folder / "ide_layout.jsonl").write_text(json.dumps(layout) + "\n")
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert report["code"]["fixations"]["line_covered"] == 6
    assert report["warnings"] == [
        "6 of the 6 fixations CodeGRITS placed on the IDE's window were on an area the StudyTrace bridge saw over the "
        "editor (6 on dialog), and kept no code line: check ide_layout.jsonl for one that never went away"
    ]


def test_each_inline_suggestion_is_measured_against_the_fixations_and_each_fixation_on_one_says_which(tmp_path):
    ts, x, y, valid, truth = gaze(n_fix=6)  # centres (200,150) (631,427) (1062,704) (1493,201) (424,478) (855,755)
    folder = session(tmp_path, ts, x, y, valid)
    codegrits(folder, ts, x, np.full(len(ts), 99))
    classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert not (folder / "derived" / "suggestions.csv").exists()  # no log: nothing said
    times = [(float(r["start_unix_ms"]), float(r["end_unix_ms"])) for r in rows(folder)]
    (folder / "suggestions.jsonl").write_text('{"unix_ms": 1, "listening": false}\n')
    classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    assert not (folder / "derived" / "suggestions.csv").exists()  # the bridge never answered

    def drawn(at, box):
        return {"unix_ms": at, "event": "drawn", "boxes": [box], "screen": [0, 0, 1920, 1080], "line_height": 20}

    (a, b), (c, d) = (round(times[4][0]) - 100, round(times[4][1]) + 100), (round(times[5][0]), round(times[5][1]))
    log = [
        {"unix_ms": a - 50, "listening": True},
        {"unix_ms": a, "event": "show", "plugin": "com.github.copilot"},
        {**drawn(a + 5, [400, 460, 60, 40]), "chars": 61, "lines": 3},  # padded: x 360 to 500, y 440 to 520
        {"unix_ms": b, "event": "hide", "reason": "SELECTED"},
        {"unix_ms": c, "event": "show", "plugin": "com.github.copilot"},
        {**drawn(c + 5, [1700, 50, 100, 20]), "chars": 12, "lines": 1},  # far from where the eyes were
        {"unix_ms": d, "event": "hide", "reason": "INVALIDATED"},
    ]
    (folder / "suggestions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in log))
    report = classify(folder, max_drift_ms=10.0, workers=1, ide_bundle_id=IDE, foreground_stale_s=30.0)
    summary = report["suggestions"]
    assert (summary["shown"], summary["visible"], summary["looked_at"], summary["not_looked_at"]) == (2, 2, 1, 1)
    assert summary["outcomes_looked_at"] == {"accepted": 1} and summary["citation"].startswith("Alakmeh")
    assert [r["suggestion"] for r in rows(folder)] == ["", "", "", "", "1", ""]
    with open(folder / "derived" / "suggestions.csv", newline="") as f:
        shown = list(csv.DictReader(f))
    assert [(r["suggestion"], r["outcome"], r["looked_at"], r["chars"]) for r in shown] == [
        ("1", "accepted", "yes", "61"),
        ("2", "rejected_passive", "no", "12"),
    ]
    assert shown[0]["visible_ms"] == str(b - a) and shown[0]["first_fixation_ms"] == "100"


def test_the_area_under_a_point_prefers_the_window_on_top():
    from studytrace.foreground import ide_areas

    layouts = [
        {
            "unix_ms": 1000,
            "screen": [-1440, 0, 1440, 900],
            "frame": [-1440, 25, 1440, 875],  # left of the main display
            "areas": [
                {"name": "editor", "box": [-1140, 60, 900, 700], "layer": 1},
                {"name": "tool:Run", "box": [-1440, 760, 1440, 140], "layer": 1},
                {"name": "tool:Structure", "box": [-700, 100, 300, 300], "layer": 1},
            ],
        },
    ]
    points = [
        (999, 0.5, 0.5),
        (1000, 0.5, 0.5),
        (2000, 0.5, 0.95),
        (2000, 0.6, 0.2),
        (2000, 0.05, 0.01),
        (2000, 0.05, 0.5),
        (2000, float("nan"), 0.5),
    ]
    assert ide_areas(layouts, points) == ["", "editor", "tool:Run", "tool:Structure", "outside", "ide", ""]


def test_overlapping_areas_are_ranked_by_how_intellij_stacks_them_not_by_size():
    from studytrace.foreground import ide_areas

    areas = [
        {"name": "editor", "box": [100, 0, 700, 600], "layer": 1},
        {"name": "tool:Project", "box": [0, 0, 100, 800], "layer": 1},  # docked, 80,000 points
        {"name": "tool:Structure", "box": [0, 0, 300, 300], "layer": 3},  # floating, 90,000: still on top
        {"name": "tool:Commit", "box": [100, 0, 250, 600], "layer": 2},  # sliding over the editor
        {"name": "tool:Terminal", "box": [500, 500, 500, 500], "layer": 0},  # windowed, not active: behind
        {"name": "editor", "box": [20, 700, 200, 250], "layer": 4},  # a detached editor window, active
        {"name": "tool:Problems", "box": [0, 650, 150, 100], "layer": 3},  # floating, smaller, under the active one
    ]
    layouts = [{"unix_ms": 0, "screen": [0, 0, 1000, 1000], "frame": [0, 0, 800, 800], "areas": areas}]
    points = [
        (1, 0.05, 0.05),
        (1, 0.2, 0.3),
        (1, 0.7, 0.65),
        (1, 0.9, 0.9),
        (1, 0.7, 0.3),
        (1, 0.05, 0.75),
        (1, 0.95, 0.1),
        (1, 0.05, 0.72),
        (1, 0.01, 0.68),
    ]
    assert ide_areas(layouts, points) == [
        "tool:Structure",
        "tool:Commit",
        "ide",  # the project window is in front of the inactive windowed tool window
        "tool:Terminal",  # beyond the project window, the windowed tool window shows
        "editor",
        "editor",
        "outside",
        "editor",  # the active window of its own is over the floating tool window
        "tool:Problems",
    ]
