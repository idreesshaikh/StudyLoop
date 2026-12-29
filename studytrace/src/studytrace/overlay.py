"""Gaze-overlay replay: draw the participant's gaze onto a copy of the screen recording.

The original recording is never modified. Placement uses the video's own pixel grid
(normalized gaze x width/height), so Retina scaling does not matter. A dot, and the ring that shows how far off it can
be, are drawn only when a valid, on-screen gaze sample lies within ``max_gap_ms / 2`` of the frame's time: nothing is
interpolated across tracking gaps. Variable-frame-rate input (native macOS recordings) is resampled
to a constant rate by container timestamps so the replay plays at the true speed.
"""

import contextlib
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

from .sync import VideoClock
from .video_chunks import encoder


@dataclass(frozen=True)
class OverlayReport:
    n_frames: int
    n_frames_with_dot: int
    n_invalid_skipped: int  # frames without a dot: invalid, off-screen, or beyond max_gap_ms from a sample


def probe_video(video_in: Path) -> tuple:
    """(fps, width, height) of a video."""
    cap = cv2.VideoCapture(str(video_in))
    if not cap.isOpened():
        raise ValueError(f"cannot open video {video_in}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    return fps, width, height


class VideoWriter:
    """BGR frames as an H.264 video, which browsers and Electron play."""

    def __init__(self, path: Path, fps: float, width: int, height: int):
        frames = ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0"]
        h264 = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20", "-r", str(fps)]
        self.said = tempfile.TemporaryFile()
        self.ffmpeg = subprocess.Popen(
            [encoder(), "-hide_banner", "-loglevel", "error", *frames, *h264, "-movflags", "+faststart", str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self.said,
        )

    def write(self, frame: np.ndarray) -> None:
        try:
            self.ffmpeg.stdin.write(frame.tobytes())
        except BrokenPipeError:
            self.close()

    def close(self) -> None:
        """Raises when FFmpeg could not write the video."""
        with contextlib.suppress(BrokenPipeError):
            self.ffmpeg.stdin.close()
        if self.ffmpeg.wait():
            self.said.seek(0)
            raise OSError(f"FFmpeg could not write the replay: {self.said.read().decode(errors='replace').strip()}")

    def stop(self) -> None:
        self.ffmpeg.kill()
        self.ffmpeg.wait()


def _iter_frames(video_in: Path) -> Iterator:
    """Yield ``(presentation time in seconds, BGR frame)`` using the container timestamps."""
    cap = cv2.VideoCapture(str(video_in))
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0, frame
    finally:
        cap.release()


def _blend_circle(frame: np.ndarray, cx: int, cy: int, radius: int, color, opacity: float, line: int = -1) -> None:
    """A disc, or a ring with a line of ``line`` px."""
    h, w = frame.shape[:2]
    reach = radius + max(line, 0)
    x0, x1, y0, y1 = max(cx - reach, 0), min(cx + reach + 1, w), max(cy - reach, 0), min(cy + reach + 1, h)
    if x0 >= x1 or y0 >= y1:
        return
    roi = frame[y0:y1, x0:x1]
    layer = roi.copy()
    cv2.circle(layer, (cx - x0, cy - y0), radius, color, line, cv2.LINE_AA)
    cv2.addWeighted(layer, opacity, roi, 1.0 - opacity, 0.0, dst=roi)


SMOOTH_BLOCK = 1 << 16


def _usable(gaze: pd.DataFrame, smooth_ms: float, max_gap_ms: float) -> tuple:
    """Times, x and y of the valid samples with finite coordinates, in time order, smoothed.

    Smoothing is exponential with time constant ``smooth_ms``. It starts again after a sample that is invalid or off
    the screen, and after a step longer than ``max_gap_ms``. A session's samples are worked on as arrays: an 8-hour
    session at 1200 Hz has 35 million of them.
    """
    t = gaze["unix_ms"].to_numpy(dtype=float)
    x = gaze["x_norm"].to_numpy(dtype=float)
    y = gaze["y_norm"].to_numpy(dtype=float)
    valid = gaze["valid"].to_numpy(dtype=bool)
    if not np.all(t[1:] >= t[:-1]):  # a recording's samples come in order; others are sorted, equal times kept in order
        order = np.argsort(t, kind="stable")
        t, x, y, valid = t[order], x[order], y[order], valid[order]
    keep = valid & np.isfinite(x) & np.isfinite(y)
    if not smooth_ms:
        return t[keep], x[keep], y[keep]
    ok = keep & (x >= 0) & (x <= 1) & (y >= 0) & (y <= 1)
    step = np.diff(t, prepend=np.nan)
    # A sample is pulled toward the one just before it when both are on the screen and the step is short.
    follows = ok & np.concatenate(([False], ok[:-1])) & (step > 0) & (step <= max_gap_ms)
    del ok, step
    t, x, y = t[keep], x[keep], y[keep]
    at = np.flatnonzero(follows[keep])  # a follower's predecessor is on the screen, so it is kept just before it
    for start in range(0, at.size, SMOOTH_BLOCK):  # in blocks: a list of every sample would cost 70 bytes each
        block = at[start : start + SMOOTH_BLOCK]
        alphas = 1.0 - np.exp(-(t[block] - t[block - 1]) / smooth_ms)
        for i, alpha in zip(block.tolist(), alphas.tolist(), strict=True):  # each needs the one before it smoothed
            x[i] = x[i - 1] + alpha * (x[i] - x[i - 1])
            y[i] = y[i - 1] + alpha * (y[i] - y[i - 1])
    return t, x, y


def render_overlay(
    video_in: Path,
    gaze: pd.DataFrame,
    clock: VideoClock,
    video_out: Path,
    *,
    dot_radius_px: int = 18,
    ring_radius_px: Callable[[float], float] | None = None,
    opacity: float = 0.5,
    color_bgr: tuple = (0, 0, 255),
    trail_ms: int = 0,
    max_gap_ms: float,
    smooth_ms: float = 0.0,
) -> OverlayReport:
    video_in, video_out = Path(video_in), Path(video_out)
    if video_out.resolve() == video_in.resolve():
        raise ValueError("the output must not be the original recording")
    if video_out.exists():
        raise FileExistsError(f"{video_out} already exists; refusing to overwrite")
    if not np.isfinite(max_gap_ms) or max_gap_ms <= 0:
        raise ValueError("max_gap_ms must be a positive finite number")
    if dot_radius_px < 1:
        raise ValueError("dot_radius_px must be at least 1")
    if not np.isfinite(opacity) or not 0.0 <= opacity <= 1.0:
        raise ValueError("opacity must be between 0 and 1")
    if trail_ms < 0:
        raise ValueError("trail_ms must be non-negative")
    fps, width, height = probe_video(video_in)

    if not np.isfinite(smooth_ms) or smooth_ms < 0:
        raise ValueError("smooth_ms must be a non-negative finite number")
    times, xs, ys = _usable(gaze, smooth_ms, max_gap_ms)
    window_ms = max_gap_ms / 2.0

    def nearest(unix_ms: float) -> int | None:
        if times.size == 0:
            return None
        i = int(np.searchsorted(times, unix_ms))
        best = min((j for j in (i - 1, i) if 0 <= j < times.size), key=lambda j: abs(times[j] - unix_ms))
        return best if abs(times[best] - unix_ms) <= window_ms else None

    def on_screen(i: int) -> bool:
        return 0.0 <= xs[i] <= 1.0 and 0.0 <= ys[i] <= 1.0

    def draw(frame: np.ndarray, t_video: float) -> bool:
        unix_ms = clock.video_s_to_unix_ms(t_video)
        head = nearest(unix_ms)
        if head is None or not on_screen(head):
            return False
        if trail_ms > 0:
            lo, hi = np.searchsorted(times, [unix_ms - trail_ms, unix_ms])
            picks = np.unique(np.linspace(lo, max(hi - 1, lo), num=min(12, max(hi - lo, 1))).astype(int))
            for j in picks:
                if j >= times.size or not on_screen(j) or j == head:
                    continue
                age = float(np.clip((unix_ms - times[j]) / trail_ms, 0.0, 1.0))
                _blend_circle(
                    frame,
                    int(xs[j] * width),
                    int(ys[j] * height),
                    max(2, int(dot_radius_px * (1.0 - 0.5 * age))),
                    color_bgr,
                    opacity * (1.0 - 0.6 * age),
                )
        at = int(xs[head] * width), int(ys[head] * height)
        _blend_circle(frame, *at, dot_radius_px, color_bgr, opacity)
        if ring_radius_px is not None:
            radius = max(round(ring_radius_px(unix_ms)), dot_radius_px + 2)
            _blend_circle(frame, *at, radius, color_bgr, opacity, line=2)
        return True

    partial = video_out.parent / f".{video_out.stem}.partial{video_out.suffix}"
    writer = VideoWriter(partial, fps, width, height)
    n_frames = n_dots = 0
    try:
        frames = _iter_frames(video_in)
        first = next(frames, None)
        if first is None:
            raise ValueError(f"{video_in} has no frames")
        current_pts, current = first
        upcoming = next(frames, None)
        dt, j = 1.0 / fps, 0
        while True:
            t = j * dt
            while upcoming is not None and upcoming[0] <= t + 1e-6:
                current_pts, current = upcoming
                upcoming = next(frames, None)
            if upcoming is None and t >= current_pts + dt - 1e-6:
                break
            out = current.copy()
            has_dot = draw(out, t)
            n_dots += has_dot
            writer.write(out)
            n_frames += 1
            j += 1
        writer.close()
        written = cv2.VideoCapture(str(partial))
        n_written = int(written.get(cv2.CAP_PROP_FRAME_COUNT))
        written.release()
        if n_written != n_frames:  # e.g. the disk filled up: never rename a truncated replay into place
            raise OSError(f"the replay has {n_written} frames but {n_frames} were rendered: output is incomplete")
        os.replace(partial, video_out)
    except BaseException:
        writer.stop()
        partial.unlink(missing_ok=True)
        raise
    return OverlayReport(
        n_frames=n_frames,
        n_frames_with_dot=n_dots,
        n_invalid_skipped=n_frames - n_dots,
    )
