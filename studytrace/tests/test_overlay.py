import hashlib
from pathlib import Path

import cv2
import h5py
import numpy as np
import pandas as pd
import pytest

from studytrace import gaze_io, overlay
from studytrace.clocks import ClockMap, ClockPair
from studytrace.gaze_io import gaze_frame_from_h5
from studytrace.overlay import render_overlay as _render_overlay
from studytrace.sync import VideoClock

FPS = 30.0
GRAY = 100


def render_overlay(*args, max_gap_ms=100.0, **kwargs):  # the library has no default: tests state the policy value
    return _render_overlay(*args, max_gap_ms=max_gap_ms, **kwargs)


CLOCK = VideoClock(offset_s=1_000.0, drift_ppm=0.0)  # unix_ms = (1000 + video_s) * 1000


def write_video(path: Path, n_frames: int = 30, size=(640, 360), level_of=lambda k: GRAY) -> Path:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, size)
    for k in range(n_frames):
        writer.write(np.full((size[1], size[0], 3), level_of(k), dtype=np.uint8))
    writer.release()
    return path


def gaze_df(times_ms, x, y, valid=True) -> pd.DataFrame:
    n = len(times_ms)
    return pd.DataFrame(
        {
            "unix_ms": np.asarray(times_ms, dtype=float),
            "x_norm": np.broadcast_to(np.asarray(x, dtype=float), n).copy(),
            "y_norm": np.broadcast_to(np.asarray(y, dtype=float), n).copy(),
            "valid": np.broadcast_to(np.asarray(valid, dtype=bool), n).copy(),
        }
    )


def steady_gaze(x, y, seconds=1.0, valid=True) -> pd.DataFrame:
    t = 1_000_000.0 + np.arange(0, seconds * 1000 + 1, 1000 / 60.0)
    return gaze_df(t, x, y, valid)


def read_frames(path: Path) -> list:
    cap = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    return frames


def red_mask(frame) -> np.ndarray:
    b, r = frame[:, :, 0].astype(int), frame[:, :, 2].astype(int)
    return (r - b) > 60


def centroid(mask):
    ys, xs = np.nonzero(mask)
    return (xs.mean(), ys.mean()) if len(xs) else None


def render(tmp_path, video, gaze, **kw):
    out = tmp_path / "out.mp4"
    report = render_overlay(video, gaze, CLOCK, out, **kw)
    return report, read_frames(out)


# ---- dot placement -------------------------------------------------------------------------


def test_dot_drawn_at_proportional_position(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    _, frames = render(tmp_path, video, steady_gaze(0.25, 0.5))
    cx, cy = centroid(red_mask(frames[15]))
    assert cx == pytest.approx(160, abs=3) and cy == pytest.approx(180, abs=3)


def test_video_renderer_rejects_codegrits_overlay_options(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    with pytest.raises(TypeError, match="code_locations"):
        render_overlay(
            video,
            steady_gaze(0.5, 0.5),
            CLOCK,
            tmp_path / "out.mp4",
            code_locations=[(1_000_200, "Example.java:4:2")],
        )


@pytest.mark.parametrize("size", [(320, 180), (1280, 720)])
def test_placement_is_resolution_independent(tmp_path, size):
    video = write_video(tmp_path / "in.mp4", size=size)
    _, frames = render(tmp_path, video, steady_gaze(0.25, 0.5), dot_radius_px=8)
    cx, cy = centroid(red_mask(frames[15]))
    assert cx / size[0] == pytest.approx(0.25, abs=0.01) and cy / size[1] == pytest.approx(0.5, abs=0.01)


def test_invalid_sample_draws_nothing(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    report, frames = render(tmp_path, video, steady_gaze(0.5, 0.5, valid=False))
    assert not any(red_mask(f).any() for f in frames)
    assert report.n_frames_with_dot == 0 and report.n_invalid_skipped == 30


def test_out_of_range_gaze_draws_nothing(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    for x, y in ((1.2, 0.5), (0.5, -0.1), (-0.3, 1.4)):
        out = tmp_path / f"out_{x}_{y}.mp4"
        render_overlay(video, steady_gaze(x, y), CLOCK, out)
        assert not any(red_mask(f).any() for f in read_frames(out))


@pytest.mark.parametrize("shuffled", [False, True])
def test_smoothing_restarts_after_invalid_offscreen_and_long_steps(shuffled):
    t = [0, 1, 2, 3, 4, 5, 6, 206]
    x = [0.0, 1.0, 1.0, 0.7, 0.5, 2.0, 0.25, 1.0]
    valid = [True, True, True, False, True, True, True, True]
    gaze = pd.DataFrame({"unix_ms": t, "x_norm": x, "y_norm": 0.5, "valid": valid})
    if shuffled:
        gaze = gaze.iloc[[5, 0, 7, 2, 6, 1, 4, 3]]
    times, xs, ys = overlay._usable(gaze, smooth_ms=1.0, max_gap_ms=100.0)
    a = 1 - np.exp(-1.0)
    assert times.tolist() == [0, 1, 2, 4, 5, 6, 206]  # the invalid sample is gone
    # Pulled toward the sample before it; then raw after the invalid one, around the off-screen one, and after 200 ms.
    assert xs.tolist() == pytest.approx([0.0, a, a + a * (1 - a), 0.5, 2.0, 0.25, 1.0])
    assert ys.tolist() == [0.5] * 7
    assert gaze["x_norm"].tolist() == ([x[k] for k in [5, 0, 7, 2, 6, 1, 4, 3]] if shuffled else x)  # input untouched


def test_smoothing_does_not_turn_offscreen_gaze_into_an_onscreen_dot(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    t = 1_000_000.0 + np.arange(61) * (1000 / 60.0)
    gaze = gaze_df(t, np.where(t < 1_000_200, 0.5, 1.2), 0.5)
    _, frames = render(tmp_path, video, gaze, smooth_ms=80)
    assert red_mask(frames[3]).any()
    assert not red_mask(frames[15]).any()


def test_nan_coordinates_draw_nothing(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    _, frames = render(tmp_path, video, steady_gaze(np.nan, np.nan, valid=True))
    assert not any(red_mask(f).any() for f in frames)


# ---- gaps and timing -----------------------------------------------------------------------


def test_gap_beyond_max_not_interpolated(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    gaze = gaze_df([1_000_000, 1_000_500, 1_001_000], 0.5, 0.5)  # samples 500 ms apart
    report, frames = render(tmp_path, video, gaze, max_gap_ms=100.0)
    assert red_mask(frames[0]).any() and red_mask(frames[15]).any()  # at the samples
    assert not red_mask(frames[7]).any() and not red_mask(frames[8]).any()  # ~250 ms from both: no dot
    assert report.n_frames_with_dot < report.n_frames


def test_dot_appears_on_exactly_the_matching_frame(tmp_path):
    video = write_video(tmp_path / "in.mp4", n_frames=60)
    gaze = gaze_df([1_000_998, 1_001_000, 1_001_002], 0.5, 0.5)  # only around frame 30 (t = 1.000 s)
    _, frames = render(tmp_path, video, gaze, max_gap_ms=20.0)
    assert red_mask(frames[30]).any()
    assert not red_mask(frames[29]).any() and not red_mask(frames[31]).any()


def test_trail_draws_earlier_positions(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    t = 1_000_000.0 + np.arange(0, 1001, 1000 / 60.0)
    gaze = gaze_df(t, np.linspace(0.2, 0.8, len(t)), 0.5)  # moves left to right during the second
    out_plain, out_trail = tmp_path / "plain.mp4", tmp_path / "trail.mp4"
    render_overlay(video, gaze, CLOCK, out_plain, dot_radius_px=6)
    render_overlay(video, gaze, CLOCK, out_trail, dot_radius_px=6, trail_ms=300)
    plain, trail = read_frames(out_plain)[24], read_frames(out_trail)[24]
    earlier = (slice(None), slice(int(0.55 * 640) - 10, int(0.55 * 640) + 10))  # where gaze was ~200 ms earlier
    assert not red_mask(plain)[earlier].any()
    assert red_mask(trail)[earlier].any()


def test_color_and_opacity_are_configurable(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    _, frames = render(tmp_path, video, steady_gaze(0.5, 0.5), color_bgr=(0, 255, 0), opacity=1.0, dot_radius_px=10)
    b, g, r = frames[15][180, 320]
    assert g > 200 and r < 80 and b < 80  # fully opaque green at the dot centre


# ---- original untouched, output rules ------------------------------------------------------


def test_original_untouched_and_frame_count_size_fps_preserved(tmp_path):
    video = write_video(tmp_path / "in.mp4", n_frames=45)
    before = hashlib.sha256(video.read_bytes()).hexdigest()
    out = tmp_path / "out.mp4"
    report = render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, out)
    assert hashlib.sha256(video.read_bytes()).hexdigest() == before
    cap_in, cap_out = cv2.VideoCapture(str(video)), cv2.VideoCapture(str(out))
    assert (
        int(cap_out.get(cv2.CAP_PROP_FRAME_COUNT)) == int(cap_in.get(cv2.CAP_PROP_FRAME_COUNT)) == 45 == report.n_frames
    )
    assert cap_out.get(cv2.CAP_PROP_FPS) == pytest.approx(cap_in.get(cv2.CAP_PROP_FPS))
    assert cap_out.get(cv2.CAP_PROP_FRAME_WIDTH) == cap_in.get(cv2.CAP_PROP_FRAME_WIDTH)
    assert cap_out.get(cv2.CAP_PROP_FRAME_HEIGHT) == cap_in.get(cv2.CAP_PROP_FRAME_HEIGHT)


def test_output_equal_to_input_raises(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    before = video.read_bytes()
    with pytest.raises(ValueError):
        render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, video)
    assert video.read_bytes() == before


def test_existing_output_is_never_overwritten(tmp_path):
    video = write_video(tmp_path / "in.mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(b"earlier replay")
    with pytest.raises(FileExistsError):
        render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, out)
    assert out.read_bytes() == b"earlier replay"


def test_variable_frame_rate_input_is_resampled_to_constant_rate(tmp_path, monkeypatch):
    # Native macOS recordings are variable-frame-rate: frames only arrive when the screen changes.
    video = write_video(tmp_path / "in.mp4", n_frames=3)  # only used for size / nominal fps
    cap = cv2.VideoCapture(str(video))
    nominal = cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    assert nominal == pytest.approx(FPS)

    def fake_frames(_path):
        for pts, level in ((0.0, 50), (0.25, 150), (0.55, 250)):
            yield pts, np.full((360, 640, 3), level, dtype=np.uint8)

    monkeypatch.setattr(overlay, "_iter_frames", fake_frames)
    out = tmp_path / "out.mp4"
    render_overlay(video, gaze_df([], 0, 0), CLOCK, out)
    levels = [int(f.mean()) for f in read_frames(out)]
    ticks = [int(np.floor(t * FPS * 1.0)) for t in (0.0, 0.25, 0.55)]
    # at 30 fps: output frame j shows the latest input frame with pts <= j/30
    expected = [50 if j / FPS < 0.25 else 150 if j / FPS < 0.55 else 250 for j in range(len(levels))]
    assert len(levels) == int(np.ceil((0.55 + 1 / FPS) * FPS - 1e-6))
    assert all(abs(a - b) < 12 for a, b in zip(levels, expected)), (levels, expected, ticks)


# ---- gaze_io -------------------------------------------------------------------------------


def make_h5(path: Path, sys_us, left, right):
    """left/right: (x, y, valid) arrays."""
    with h5py.File(path, "w") as f:
        f.create_dataset("system_time_stamp", data=np.asarray(sys_us, dtype=np.int64))
        for side, (x, y, v) in (("left", left), ("right", right)):
            f.create_dataset(f"{side}_gaze_point_on_display_area_x", data=np.asarray(x, dtype=np.float32))
            f.create_dataset(f"{side}_gaze_point_on_display_area_y", data=np.asarray(y, dtype=np.float32))
            f.create_dataset(f"{side}_gaze_point_valid", data=np.asarray(v, dtype=bool))
    return path


def test_gaze_frame_converts_time_and_averages_valid_eyes(tmp_path):
    nan = np.nan
    h5 = make_h5(
        tmp_path / "gaze.h5",
        sys_us=[500_000_000, 500_016_667, 500_033_333, 500_050_000],
        left=([0.2, 0.2, nan, nan], [0.4, 0.4, nan, nan], [True, True, False, False]),
        right=([0.4, nan, 0.6, nan], [0.6, nan, 0.8, nan], [True, False, True, False]),
    )
    clock = ClockMap.from_pairs(
        ClockPair(wall_ns=1_000_000 * 1_000_000, device_us=500_000_000, uncertainty_ns=0), None, 5.0
    )
    df = gaze_frame_from_h5(h5, clock)
    assert list(df.columns) == ["unix_ms", "x_norm", "y_norm", "valid"]
    assert df["unix_ms"].iloc[0] == pytest.approx(1_000_000.0)  # 500_000_000 us on the device clock
    assert df["unix_ms"].iloc[1] - df["unix_ms"].iloc[0] == pytest.approx(16.667, abs=1e-3)
    assert df["valid"].tolist() == [True, True, True, False]
    assert df["x_norm"].iloc[0] == pytest.approx(0.3)  # both eyes valid: mean
    assert df["x_norm"].iloc[1] == pytest.approx(0.2)  # only left valid
    assert df["x_norm"].iloc[2] == pytest.approx(0.6)  # only right valid
    assert np.isnan(df["x_norm"].iloc[3])  # neither: kept, flagged invalid


def test_gaze_frame_keeps_every_sample(tmp_path):
    n = 200
    h5 = make_h5(
        tmp_path / "gaze.h5",
        np.arange(n) * 16_667 + 1_000_000,
        (np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, bool)),
        (np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, bool)),
    )
    clock = ClockMap.from_pairs(ClockPair(wall_ns=10**15, device_us=5 * 10**8, uncertainty_ns=0), None, 5.0)
    df = gaze_frame_from_h5(h5, clock)
    assert len(df) == n and not df["valid"].any()


@pytest.mark.parametrize("chunk", [7, 64, 1 << 18])
def test_chunked_reads_match_a_whole_read(tmp_path, monkeypatch, chunk):
    """Chunk edges change nothing: the table equals a whole-file read, and the valid x equals its valid rows."""
    rng = np.random.default_rng(3)
    n = 1_000

    def eye():
        valid = rng.random(n) > 0.3
        x, y = rng.random(n), rng.random(n)
        x[~valid & (rng.random(n) > 0.5)] = np.nan  # invalid samples are sometimes NaN, sometimes a stale value
        return x, y, valid

    h5 = make_h5(tmp_path / "gaze.h5", np.arange(n) * 833 + 5 * 10**8, eye(), eye())
    clock = ClockMap.from_pairs(ClockPair(wall_ns=10**15, device_us=5 * 10**8, uncertainty_ns=0), None, 5.0)
    whole = gaze_frame_from_h5(h5, clock)  # CHUNK is larger than the file: one read
    monkeypatch.setattr(gaze_io, "CHUNK", chunk)
    pd.testing.assert_frame_equal(gaze_frame_from_h5(h5, clock), whole)
    unix_ms, x = gaze_io.valid_gaze_x(h5, clock)
    assert np.array_equal(unix_ms, whole["unix_ms"][whole["valid"]].to_numpy())
    assert np.array_equal(x, whole["x_norm"][whole["valid"]].to_numpy())


def test_failed_render_leaves_no_truncated_output(tmp_path, monkeypatch):
    video = write_video(tmp_path / "in.mp4", n_frames=10)

    def exploding_frames(_path):
        yield 0.0, np.full((360, 640, 3), 100, dtype=np.uint8)
        yield 1 / FPS, np.full((360, 640, 3), 100, dtype=np.uint8)
        raise OSError("decoder crashed")

    monkeypatch.setattr(overlay, "_iter_frames", exploding_frames)
    out = tmp_path / "out.mp4"
    with pytest.raises(OSError):
        render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, out)
    assert not out.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.mp4"]  # no .partial leftovers either


def test_a_truncated_replay_is_never_renamed_into_place(tmp_path, monkeypatch):
    video = write_video(tmp_path / "in.mp4", n_frames=20)

    class DroppingWriter(overlay.VideoWriter):  # loses every other frame without a word
        n = 0

        def write(self, frame):
            self.n += 1
            if self.n % 2:
                super().write(frame)

    monkeypatch.setattr(overlay, "VideoWriter", DroppingWriter)
    out = tmp_path / "out.mp4"
    with pytest.raises(OSError, match="incomplete"):
        render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, out)
    assert not out.exists() and sorted(p.name for p in tmp_path.iterdir()) == ["in.mp4"]


def test_what_ffmpeg_says_is_passed_on(tmp_path):
    writer = overlay.VideoWriter(tmp_path / "no such folder" / "out.mp4", FPS, 640, 360)
    with pytest.raises(OSError, match="No such file or directory"):
        for _ in range(200):  # more than fits in the pipe
            writer.write(np.zeros((360, 640, 3), np.uint8))
        writer.close()


# ---- option validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "options, message",
    [
        ({"max_gap_ms": 0}, "max_gap_ms"),
        ({"max_gap_ms": -1}, "max_gap_ms"),
        ({"max_gap_ms": float("nan")}, "max_gap_ms"),
        ({"max_gap_ms": float("inf")}, "max_gap_ms"),
        ({"dot_radius_px": 0}, "dot_radius_px"),
        ({"dot_radius_px": -3}, "dot_radius_px"),
        ({"opacity": -0.01}, "opacity"),
        ({"opacity": 1.01}, "opacity"),
        ({"opacity": float("nan")}, "opacity"),
        ({"trail_ms": -1}, "trail_ms"),
        ({"smooth_ms": -1}, "smooth_ms"),
        ({"smooth_ms": float("nan")}, "smooth_ms"),
    ],
)
def test_invalid_render_options_are_rejected_before_anything_is_written(tmp_path, options, message):
    video = write_video(tmp_path / "in.mp4")
    out = tmp_path / "out.mp4"
    options.setdefault("max_gap_ms", 100.0)
    with pytest.raises(ValueError, match=message):
        _render_overlay(video, steady_gaze(0.5, 0.5), CLOCK, out, **options)
    assert not out.exists()


def test_an_unreadable_video_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="cannot open video"):
        _render_overlay(tmp_path / "missing.mp4", steady_gaze(0.5, 0.5), CLOCK, tmp_path / "out.mp4", max_gap_ms=100)
