import json
from pathlib import Path

import h5py
import numpy as np
import pytest
from helpers_config import make_config
from video_helpers import marker_level, read_frame_at, write_video

from studytrace.replay import generate_replay as _generate_replay
from studytrace.replay import parse_color
from studytrace.sync import MarkerMismatch, MarkerNotFound

QUALITY = make_config().quality
WALL0_NS = 1_794_569_000_000_000_000  # recorder clock_start: wall time
DEVICE0_US = 500_000_000  # recorder clock_start: the tracker's own clock (microseconds)
T1_NS = WALL0_NS + 10_000_000_000  # wall time of the start flash (10 s after clock_start)
SIZE = (320, 180)


def generate_replay(session, **kwargs):
    return _generate_replay(session, QUALITY, **kwargs)


def red(frame) -> np.ndarray:
    return (frame[:, :, 2].astype(int) - frame[:, :, 0].astype(int)) > 60


def make_session(
    tmp_path: Path,
    *,
    flashes_in_video=(3.0, 16.0),  # where the video really contains flashes
    start_s=3.0,  # video time of THIS session's start flash (wall time T1)
    end_s=16.0,  # video time of its end flash; None = no end flash was recorded
    gaze=True,
    display_px=SIZE,
    video_seconds=20.0,
) -> Path:
    session = tmp_path / "P000" / "S01"
    (session / "gaze").mkdir(parents=True)
    (session / "derived").mkdir()
    write_video(session / "screen.mov", video_seconds, lambda t: marker_level(t, list(flashes_in_video)), size=SIZE)

    def flash(t0_ns):
        return [t0_ns + i * 100_000_000 for i in range(6)]

    metadata = {"flash_start_ns": flash(T1_NS)}
    if end_s is not None:
        metadata["flash_end_ns"] = flash(T1_NS + int((end_s - start_s) * 1e9))
    if display_px is not None:
        metadata["display_px"] = list(display_px)
    (session / "metadata.json").write_text(json.dumps(metadata))
    if gaze:
        (session / "gaze" / "recording_meta.json").write_text(
            json.dumps({"clock_start": {"wall_ns": WALL0_NS, "device_us": DEVICE0_US, "uncertainty_ns": 20_000}})
        )
        (session / "gaze" / "clock_end.json").write_text(
            json.dumps(
                {"wall_ns": WALL0_NS + 40_000_000_000, "device_us": DEVICE0_US + 40_000_000, "uncertainty_ns": 20_000}
            )
        )
        # 60 Hz from T1-2 s to T1+14 s; valid and looking at (0.25, 0.5) only during T1+5 s .. T1+6 s
        unix_ns = T1_NS - 2_000_000_000 + (np.arange(0, 16.0, 1 / 60.0) * 1e9).astype(np.int64)
        sys_us = (unix_ns - WALL0_NS) // 1000 + DEVICE0_US
        looking = (unix_ns >= T1_NS + 5_000_000_000) & (unix_ns <= T1_NS + 6_000_000_000)
        x = np.where(looking, 0.25, np.nan).astype(np.float32)
        y = np.where(looking, 0.5, np.nan).astype(np.float32)
        with h5py.File(session / "gaze" / "gaze.h5", "w") as f:
            f.create_dataset("system_time_stamp", data=sys_us.astype(np.int64))
            for side in ("left", "right"):
                f.create_dataset(f"{side}_gaze_point_on_display_area_x", data=x)
                f.create_dataset(f"{side}_gaze_point_on_display_area_y", data=y)
                f.create_dataset(f"{side}_gaze_point_valid", data=looking)
    return session


def nothing_written(session: Path) -> bool:
    return not (session / "derived" / "gaze-replay.mp4").exists() and list((session / "derived").iterdir()) == []


# ---- the normal case -----------------------------------------------------------------------


def test_end_to_end_replay_places_gaze_at_the_right_video_time_and_place(tmp_path):
    session = make_session(tmp_path)
    report = generate_replay(session)
    out = session / "derived" / "gaze-replay.mp4"
    # gaze (0.25, 0.5) is valid at wall T1+5..T1+6 s = video 8.0..9.0 s (the start flash sits at 3.0 s)
    ys, xs = np.nonzero(red(read_frame_at(out, 8.5)))
    assert len(xs) > 0
    assert xs.mean() == pytest.approx(0.25 * SIZE[0], abs=4) and ys.mean() == pytest.approx(0.5 * SIZE[1], abs=4)
    assert not red(read_frame_at(out, 7.5)).any() and not red(read_frame_at(out, 9.5)).any()
    assert report["markers"]["start"]["video_s"] == pytest.approx(3.0, abs=1 / 30)
    assert report["markers"]["end"]["video_s"] == pytest.approx(16.0, abs=1 / 30)
    assert abs(report["video_clock"]["drift_ppm"]) < 6000  # frame quantisation over 13 s, no real drift
    assert report["warnings"] == [] and report["clock_map"]["flagged"] is False
    assert report["ring"] is None  # this session has no measured accuracy
    assert json.loads((session / "derived" / "replay_report.json").read_text())["gaze"]["n_samples"] == 960


def test_the_ring_is_the_error_of_both_eyes_together_at_that_time(tmp_path):
    session = make_session(tmp_path)
    meta = json.loads((session / "metadata.json").read_text())
    # At 57.3 cm a degree is 1 cm, here a fortieth of the video's width.
    meta |= {"device": {"display_area_mm": [400, 225]}, "viewing_distance_cm": 57.3}
    (session / "metadata.json").write_text(json.dumps(meta))
    start = T1_NS // 1_000_000
    place = {"x_norm": 0.5, "y_norm": 0.5}
    targets = [{**place, "eye": "left", "offset_deg": [2.0, 0.0]}, {**place, "eye": "right", "offset_deg": [0.0, 0.0]}]
    calibration = {"timestamp_unix_ms": start, "targets": targets}  # together they are 1 degree off
    (session / "calibration.json").write_text(json.dumps(calibration))
    check = {"shown_unix_ms": [start + 9_000, start + 11_000], "left": {"accuracy_deg": 3.0}, "right": None}
    (session / "accuracy_checks.jsonl").write_text(json.dumps(check) + "\n")
    ring = generate_replay(session)["ring"]
    assert ring["measured"] == [[start, 1.0], [start + 11_000, 3.0]]
    assert ring["distance_cm"] == 57.3 and ring["px_per_deg"] == pytest.approx(SIZE[0] / 40, rel=0.01)

    # Video second 8.5 is 5.5 s after the start, half way to the check: 2 degrees.
    seen = red(read_frame_at(session / "derived" / "gaze-replay.mp4", 8.5))
    x, y, r = int(0.25 * SIZE[0]), int(0.5 * SIZE[1]), round(2 * ring["px_per_deg"])
    assert seen[y, x] and seen[y, x - r - 1 : x - r + 2].any() and seen[y, x + r - 1 : x + r + 2].any()
    assert not seen[y, x + r // 2 + 2] and not seen[y, x + r + 6 :].any()


def test_original_screen_recording_is_untouched(tmp_path):
    session = make_session(tmp_path)
    before = (session / "screen.mov").read_bytes()
    generate_replay(session)
    assert (session / "screen.mov").read_bytes() == before


# ---- C1: which flashes belong to this session ----------------------------------------------


def test_an_aborted_and_restarted_session_is_paired_by_the_wall_clock(tmp_path):
    # S01 flashed at 3 s and was aborted; S02 (this session) flashed at 9 s and 26 s in the same recording
    session = make_session(tmp_path, flashes_in_video=(3.0, 9.0, 26.0), start_s=9.0, end_s=26.0, video_seconds=30.0)
    report = generate_replay(session)
    out = session / "derived" / "gaze-replay.mp4"
    assert report["markers"]["start"]["video_s"] == pytest.approx(9.0, abs=1 / 30)
    assert red(read_frame_at(out, 14.5)).any()  # the gaze (wall T1+5.5) is at video 9.0 + 5.5
    assert not red(read_frame_at(out, 8.5)).any()  # where the naive first-flash pairing would have drawn it


def test_a_recording_that_contradicts_the_wall_clock_is_refused_and_nothing_is_written(tmp_path):
    session = make_session(
        tmp_path, flashes_in_video=(3.0, 16.0), start_s=3.0, end_s=23.0
    )  # wall says 20 s apart, video 13 s
    with pytest.raises(MarkerMismatch, match="wall clock"):
        generate_replay(session)
    assert nothing_written(session)


def test_missing_flashes_stop_the_replay_and_nothing_is_written(tmp_path):
    session = make_session(tmp_path, flashes_in_video=())
    with pytest.raises(MarkerNotFound):
        generate_replay(session)
    assert nothing_written(session)


def test_a_session_without_an_end_flash_is_aligned_on_the_start_flash_with_a_warning(tmp_path):
    session = make_session(tmp_path, flashes_in_video=(3.0,), end_s=None)
    report = generate_replay(session)
    assert any("no end flash" in w for w in report["warnings"])
    assert report["video_clock"]["drift_ppm"] == 0.0 and "end" not in report["markers"]
    assert red(read_frame_at(session / "derived" / "gaze-replay.mp4", 8.5)).any()


def test_without_an_end_flash_an_ambiguous_start_is_refused(tmp_path):
    session = make_session(tmp_path, flashes_in_video=(3.0, 9.0), start_s=3.0, end_s=None)
    with pytest.raises(MarkerNotFound, match="2 start flashes"):
        generate_replay(session)
    assert nothing_written(session)


# ---- I10: the video must be the tracked display --------------------------------------------


def test_a_video_of_another_aspect_ratio_than_the_tracked_display_is_refused(tmp_path):
    session = make_session(tmp_path, display_px=(1470, 956))  # a laptop panel, but the video is 16:9
    with pytest.raises(ValueError, match="aspect"):
        generate_replay(session)
    assert nothing_written(session)


def test_a_scaled_but_proportional_display_size_is_accepted(tmp_path):
    session = make_session(tmp_path, display_px=(3840, 2160))
    assert generate_replay(session)["warnings"] == []


def test_replay_does_not_require_codegrits_for_new_sessions(tmp_path):
    session = make_session(tmp_path)
    path = session / "metadata.json"
    meta = json.loads(path.read_text())
    meta["codegrits_enabled"] = False
    path.write_text(json.dumps(meta))
    assert not any("CodeGRITS" in warning for warning in generate_replay(session)["warnings"])


def test_replay_does_not_read_or_attach_codegrits_data(tmp_path):
    session = make_session(tmp_path)
    meta_path = session / "metadata.json"
    meta = json.loads(meta_path.read_text())
    t = T1_NS // 1_000_000
    meta.update({"created_unix_ms": t, "ended_unix_ms": t + 13000})
    meta_path.write_text(json.dumps(meta))
    folder = session / "codegrits_raw" / "run"
    folder.mkdir(parents=True)
    (folder / "eye_tracking.xml").write_text("this file is deliberately not valid XML")
    report = generate_replay(session)
    assert "codegrits" not in report and "CodeGRITS" not in " ".join(report["warnings"])


def test_codegrits_replay_modes_are_not_supported(tmp_path):
    session = make_session(tmp_path)
    original = (session / "screen.mov").read_bytes()
    meta_path = session / "metadata.json"
    meta = json.loads(meta_path.read_text())
    t = T1_NS // 1_000_000
    meta.update({"created_unix_ms": t, "ended_unix_ms": t + 13000, "config": {"ide_bundle_id": "ide"}})
    meta_path.write_text(json.dumps(meta))
    (session / "foreground.jsonl").write_text(json.dumps({"unix_ms": t, "bundle_id": "ide"}) + "\n")
    folder = session / "codegrits_raw" / "run"
    folder.mkdir(parents=True)
    (folder / "eye_tracking.xml").write_text(
        f'<eye_tracking><gaze timestamp="{t + 5000}"><left_eye gaze_validity="1"/>'
        '<location path="Main.java" line="0" column="2"/><ast_structure token="x" type="IDENTIFIER"/>'
        "</gaze></eye_tracking>"
    )
    (folder / "ide_tracking.xml").write_text(
        f'<ide_tracking><actions><action id="Run" timestamp="{t + 5000}"/></actions></ide_tracking>'
    )
    with pytest.raises(TypeError, match="code_mode"):
        generate_replay(session, out_name="full.mp4", code_mode="full")
    assert (session / "screen.mov").read_bytes() == original
    assert not (session / "derived" / "full.mp4").exists()


def test_replay_warns_when_tracker_display_area_did_not_match_screen(tmp_path):
    session = make_session(tmp_path)
    path = session / "metadata.json"
    meta = json.loads(path.read_text())
    meta["device"] = {"display_area_mm": [431, 242]}
    meta["config"] = {"display": {"width_mm": 597, "height_mm": 336}, "quality": {"display_tolerance_mm": 3}}
    path.write_text(json.dumps(meta))
    assert any("display area" in warning for warning in generate_replay(session)["warnings"])


def test_missing_display_size_is_a_warning_not_silence(tmp_path):
    session = make_session(tmp_path, display_px=None)
    assert any("display size" in w for w in generate_replay(session)["warnings"])


# ---- clocks ---------------------------------------------------------------------------------


def test_a_clock_step_during_the_recording_is_reported_as_a_warning(tmp_path):
    session = make_session(tmp_path)
    (session / "gaze" / "clock_end.json").write_text(
        json.dumps(
            {
                "wall_ns": WALL0_NS + 40_000_000_000 + 50_000_000,
                "device_us": DEVICE0_US + 40_000_000,
                "uncertainty_ns": 20_000,
            }
        )
    )  # +50 ms
    report = generate_replay(session)
    assert report["clock_map"]["flagged"] is True and report["clock_map"]["drift_ms"] == pytest.approx(50.0)
    assert any("clock offset moved" in w for w in report["warnings"])


def test_missing_recorder_clock_pair_is_an_error(tmp_path):
    session = make_session(tmp_path)
    (session / "gaze" / "recording_meta.json").write_text("{}")
    with pytest.raises(ValueError, match="clock_start"):
        generate_replay(session)
    assert nothing_written(session)


# ---- files ----------------------------------------------------------------------------------


def test_missing_start_flash_in_metadata_is_an_error(tmp_path):
    session = make_session(tmp_path)
    (session / "metadata.json").write_text("{}")
    with pytest.raises(ValueError, match="flash_start_ns"):
        generate_replay(session)


def test_missing_gaze_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        generate_replay(make_session(tmp_path, gaze=False))


def test_existing_replay_or_report_is_never_overwritten(tmp_path):
    for name in ("gaze-replay.mp4", "replay_report.json"):
        session = make_session(tmp_path / name)
        (session / "derived" / name).write_bytes(b"earlier")
        with pytest.raises(FileExistsError):
            generate_replay(session)
        assert (session / "derived" / name).read_bytes() == b"earlier"


@pytest.mark.parametrize(
    "text,bgr",
    [
        ("red", (0, 0, 255)),
        ("Green", (0, 255, 0)),
        ("yellow", (0, 255, 255)),
        ("255,0,0", (0, 0, 255)),
        ("10, 20, 30", (30, 20, 10)),
    ],
)
def test_parse_color_names_and_rgb_triples(text, bgr):
    assert parse_color(text) == bgr


@pytest.mark.parametrize("text", ["", "chartreuse", "1,2", "300,0,0", "a,b,c"])
def test_parse_color_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_color(text)


# ---- choosing the markers to align on ------------------------------------------------------------


def _marker(video_s: float):
    from studytrace.sync import MarkerDetection

    return MarkerDetection(video_s=video_s, frame_index=int(round(video_s * 30)), confidence=1.0)


def test_align_uses_both_flashes_when_the_video_shows_both():
    from studytrace.replay import align_video

    meta = {"flash_start_ns": [10_000_000_000], "flash_end_ns": [70_000_000_000]}
    warnings = []
    clock, markers = align_video(meta, [_marker(1.0)], [_marker(61.0)], 200, warnings)
    assert set(markers) == {"start", "end"} and not warnings


def test_align_falls_back_to_the_start_flash_when_the_end_flash_is_damaged():
    """An app or Space switch during the end flash can cut it short; the start flash still aligns the video."""
    from studytrace.replay import align_video

    meta = {"flash_start_ns": [10_000_000_000], "flash_end_ns": [70_000_000_000]}
    warnings = []
    _clock, markers = align_video(meta, [_marker(1.0)], [_marker(1.0)], 200, warnings)
    assert set(markers) == {"start"} and markers["start"]["video_s"] == 1.0
    assert any("end flash was not found" in w for w in warnings)


def test_align_still_refuses_flashes_that_disagree_with_the_wall_clock():
    from studytrace.replay import align_video

    meta = {"flash_start_ns": [10_000_000_000], "flash_end_ns": [70_000_000_000]}
    with pytest.raises(MarkerMismatch):
        align_video(meta, [_marker(1.0)], [_marker(40.0)], 200, [])
    with pytest.raises(MarkerNotFound):
        align_video(meta, [], [], 200, [])
