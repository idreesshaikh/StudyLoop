import json
from pathlib import Path

import h5py
import numpy as np
import pytest
from helpers_config import make_config

from studytrace.align import cross_stream_offset
from studytrace.sync import NoCorrelation

QUALITY = make_config().quality
WALL0_NS = 1_794_569_000_000_000_000
DEVICE0_US = 500_000_000
UNIX0_MS = WALL0_NS / 1e6


def smooth_gaze(t_s):
    rng = np.random.default_rng(1)
    knots_t = np.arange(-2.0, 60.0, 0.25)
    knots = np.cumsum(rng.normal(size=knots_t.size))
    x = np.interp(t_s, knots_t, knots) * 0.15 + np.sin(2 * np.pi * 0.3 * t_s) + 0.6 * np.sin(2 * np.pi * 1.3 * t_s)
    return 0.5 + 0.2 * (x - x.mean()) / x.std()  # a plausible normalized x coordinate


def make_session(
    tmp_path: Path, codegrits_late_ms: float, with_codegrits=True, correlated=True, line_pt: float | None = None
) -> Path:
    s = tmp_path / "P000" / "S01"
    (s / "gaze").mkdir(parents=True)
    t = np.arange(0, 40.0, 1 / 60.0)  # seconds after clock_start
    sys_us = (t * 1e6).astype(np.int64) + DEVICE0_US
    x = smooth_gaze(t).astype(np.float32)
    with h5py.File(s / "gaze" / "gaze.h5", "w") as f:
        f.create_dataset("system_time_stamp", data=sys_us)
        for side in ("left", "right"):
            f.create_dataset(f"{side}_gaze_point_on_display_area_x", data=x)
            f.create_dataset(f"{side}_gaze_point_on_display_area_y", data=np.full_like(x, 0.5))
            f.create_dataset(f"{side}_gaze_point_valid", data=np.ones(len(x), bool))
    (s / "gaze" / "recording_meta.json").write_text(
        json.dumps({"clock_start": {"wall_ns": WALL0_NS, "device_us": DEVICE0_US, "uncertainty_ns": 0}})
    )
    if with_codegrits:
        run = s / "codegrits_raw" / "1794569000000"
        run.mkdir(parents=True)
        tc = np.arange(0, 40.0, 1 / 60.0)  # CodeGRITS samples the same gaze, its timestamps are `late` ms late
        xc = smooth_gaze(tc) if correlated else np.random.default_rng(9).normal(0.5, 0.1, tc.size)

        def place(k: int, ti: float) -> str:  # eight lines a second, as P44 read, at heights spread over each line
            if line_pt is None:
                return ""
            line = 10 + int(ti * 8)
            return f'<location path="/src/A.java" line="{line}" column="1" x="300" y="{line * line_pt + (k * 7) % line_pt:.0f}"/>'

        rows = "".join(
            f'<gaze timestamp="{int(UNIX0_MS + ti * 1000 + codegrits_late_ms)}">'
            f'<left_eye gaze_point_x="{xi:.5f}" gaze_point_y="0.5" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/>'
            f'<right_eye gaze_point_x="{xi:.5f}" gaze_point_y="0.5" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/>'
            f"{place(k, ti)}</gaze>"
            for k, (ti, xi) in enumerate(zip(tc, xc, strict=True))
        )
        (run / "ide_tracking.xml").write_text(
            '<ide_tracking><environment screen_size="(1512,982)" scale_x="2.0" scale_y="2.0"/></ide_tracking>'
        )
        (run / "eye_tracking.xml").write_text(
            f'<?xml version="1.0"?><eye_tracking><setting eye_tracker="x" sample_frequency="60"/><gazes>{rows}</gazes></eye_tracking>'
        )
    return s


def test_the_offset_between_the_two_gaze_streams_is_measured(tmp_path):
    report = cross_stream_offset(make_session(tmp_path, codegrits_late_ms=60.0), QUALITY)
    assert report["offset_ms"] == pytest.approx(60.0, abs=10.0)  # CodeGRITS reports the same gaze 60 ms later
    assert report["peak_corr"] > 0.9 and report["within_tolerance"] is True and report["tolerance_ms"] == 100.0
    assert (
        json.loads((tmp_path / "P000" / "S01" / "derived" / "alignment_report.json").read_text())["offset_ms"]
        == report["offset_ms"]
    )


def test_an_offset_beyond_the_tolerance_is_reported_as_out_of_tolerance(tmp_path):
    report = cross_stream_offset(make_session(tmp_path, codegrits_late_ms=180.0), QUALITY)
    assert report["offset_ms"] == pytest.approx(180.0, abs=10.0) and report["within_tolerance"] is False


def test_streams_that_do_not_correlate_raise_instead_of_reporting_a_number(tmp_path):
    with pytest.raises(NoCorrelation):
        cross_stream_offset(make_session(tmp_path, codegrits_late_ms=0.0, correlated=False), QUALITY)


def test_both_streams_are_required(tmp_path):
    with pytest.raises(FileNotFoundError):
        cross_stream_offset(make_session(tmp_path, codegrits_late_ms=0.0, with_codegrits=False), QUALITY)


def test_an_existing_alignment_report_is_not_overwritten(tmp_path):
    s = make_session(tmp_path, codegrits_late_ms=20.0)
    cross_stream_offset(s, QUALITY)
    with pytest.raises(FileExistsError):
        cross_stream_offset(s, QUALITY)


def test_recovery_can_refresh_an_alignment_report(tmp_path):
    s = make_session(tmp_path, codegrits_late_ms=20.0)
    first = cross_stream_offset(s, QUALITY)
    second = cross_stream_offset(s, QUALITY, overwrite=True)
    saved = json.loads((s / "derived" / "alignment_report.json").read_text())

    assert first["offset_ms"] == second["offset_ms"] == saved["offset_ms"]


def test_the_report_holds_the_height_of_a_code_line(tmp_path):
    report = cross_stream_offset(make_session(tmp_path, codegrits_late_ms=0.0, line_pt=19.0), QUALITY)
    lines = report["code_lines"]
    assert lines["height_pt"] == pytest.approx(19.0, abs=0.05) and lines["share"] == 1.0
    assert lines["stretches"] == 40 and lines["screen_pt"] == [1512, 982]
    assert cross_stream_offset(make_session(tmp_path / "plain", codegrits_late_ms=0.0), QUALITY)["code_lines"] is None
