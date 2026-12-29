"""Alignment maths: flash markers in video, the video clock, and the offset between two gaze streams.

Everything here reports what it measured; nothing guesses. A missing or contradictory marker raises
``MarkerNotFound`` / ``MarkerMismatch``; streams that do not correlate raise ``NoCorrelation``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# The flash shown on the participant screen: six alternating full-screen white/black runs of 100 ms. Ordinary screen
# content (a white web page, a dark IDE theme) never alternates like this, so it is found by pattern, not brightness alone.
MARKER_PATTERN = tuple((i * 100, "white" if i % 2 == 0 else "black") for i in range(6))

_BRIGHT, _DARK = 0.85, 0.08  # mean grey level (0..1) of a whole frame
_RUN_MIN_S, _RUN_MAX_S = 0.05, 0.22  # each flash run lasts ~100 ms
_PATTERN_STATES = [1 if color == "white" else -1 for _, color in MARKER_PATTERN]


class MarkerNotFound(RuntimeError):
    """The flash marker was not found where it should be."""


class MarkerMismatch(MarkerNotFound):
    """Flashes were found, but their spacing contradicts the wall clock."""


class NoCorrelation(RuntimeError):
    """Two gaze streams do not correlate well enough to estimate an offset."""


@dataclass(frozen=True)
class MarkerDetection:
    video_s: float  # video time at which the flash started
    frame_index: int
    confidence: float  # 1.0 = all interior runs exactly one step long


@dataclass(frozen=True)
class VideoClock:
    """``offset_s`` is the Unix time (seconds) at video time 0; ``drift_ppm`` is video-vs-wall rate error."""

    offset_s: float
    drift_ppm: float

    def video_s_to_unix_ms(self, video_s: float) -> float:
        return (self.offset_s + video_s * (1.0 + self.drift_ppm * 1e-6)) * 1000.0


@dataclass(frozen=True)
class OffsetEstimate:
    offset_ms: float  # timestamp of B minus timestamp of A for the same physical event
    peak_corr: float
    peak_half_width_ms: (
        float  # half-width of the correlation peak at half its height: a width, not a confidence interval
    )


def fit_video_clock(marker_unix_ms: Sequence[float], marker_video_s: Sequence[float]) -> VideoClock:
    u = np.asarray(marker_unix_ms, dtype=float) / 1000.0
    v = np.asarray(marker_video_s, dtype=float)
    if len(u) == 0 or len(u) != len(v):
        raise ValueError("need the same, non-zero number of Unix times and video times")
    if len(u) == 1:
        return VideoClock(offset_s=float(u[0] - v[0]), drift_ppm=0.0)
    vc, uc = v - v.mean(), u - u.mean()
    if not np.any(vc):
        raise ValueError("markers share one video time; cannot fit a clock")
    slope = float((vc * uc).sum() / (vc * vc).sum())
    return VideoClock(offset_s=float(u.mean() - slope * v.mean()), drift_ppm=(slope - 1.0) * 1e6)


def _scan(cap, t0: float, t1: float) -> tuple:
    """Frame times (s) and mean grey level (0..1) of every frame in [t0, t1]."""
    cap.set(cv2.CAP_PROP_POS_MSEC, max(t0, 0.0) * 1000.0)
    times, levels = [], []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t > t1:
            break
        small = cv2.resize(frame, (32, 18), interpolation=cv2.INTER_AREA)
        times.append(t)
        levels.append(float(small.mean()) / 255.0)
    return np.asarray(times), np.asarray(levels)


def _find_all(times: np.ndarray, levels: np.ndarray, fps: float) -> list:
    """Every occurrence of the flash in a scanned stretch.

    The flash is recognised by its four INTERIOR runs (black, white, black, white, each ~100 ms) with a white run before
    and a black run after. The outer two runs may be longer, so a very bright or very dark screen around the flash
    (a white web page, a black terminal) merges into them without hiding it. The reported time is the first visible
    transition (end of run 0) minus one step, which is where the flash started.
    """
    if len(times) < 6:
        return []
    dt = 1.0 / fps
    state = np.where(levels >= _BRIGHT, 1, np.where(levels <= _DARK, -1, 0))
    change = np.flatnonzero(np.diff(state) != 0) + 1
    starts = np.r_[0, change]
    ends = np.r_[change, len(state)]
    kept = []  # (state, start time, start frame); short mid-grey runs are codec transition frames and are skipped
    for s, e in zip(starts, ends, strict=True):
        run_len = (times[e] if e < len(times) else times[-1] + dt) - times[s]
        if state[s] == 0 and run_len <= 1.5 * dt + 1e-9:
            continue
        kept.append((int(state[s]), float(times[s]), int(s)))
    sentinel = float(times[-1] + dt)
    step_s = (MARKER_PATTERN[1][0] - MARKER_PATTERN[0][0]) / 1000.0
    found, i, n = [], 0, len(_PATTERN_STATES)
    while i + n <= len(kept):
        window = kept[i : i + n]
        if [w[0] for w in window] == _PATTERN_STATES:
            run_starts = [w[1] for w in window] + [kept[i + n][1] if i + n < len(kept) else sentinel]
            durations = np.diff(run_starts)
            interior = durations[1:-1]
            if (
                np.all((interior >= _RUN_MIN_S) & (interior <= _RUN_MAX_S))
                and durations[0] >= _RUN_MIN_S
                and durations[-1] >= _RUN_MIN_S
            ):
                confidence = float(np.clip(1.0 - np.mean(np.abs(interior - step_s) / step_s), 0.0, 1.0))
                video_s = run_starts[1] - step_s
                found.append(
                    MarkerDetection(video_s=video_s, frame_index=int(round(video_s * fps)), confidence=confidence)
                )
                i += n
                continue
        i += 1
    return found


def find_markers(video_path: Path, edge_search_s: float) -> tuple:
    """All flash markers in the first and in the last ``edge_search_s`` seconds of the video: ``(starts, ends)``.

    Nothing is chosen here: with an aborted-and-restarted session there can be several candidates at either end,
    and ``pair_markers`` decides using the wall clock.
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise MarkerNotFound(f"cannot open video {video_path}")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
        pattern_s = (MARKER_PATTERN[-1][0] + 100) / 1000.0
        starts = _find_all(*_scan(cap, 0.0, edge_search_s + pattern_s), fps)
        ends = _find_all(*_scan(cap, max(duration - edge_search_s, 0.0), duration + 1.0), fps)
        return starts, ends
    finally:
        cap.release()


def pair_markers(starts: list, ends: list, wall_spacing_s: float, max_mismatch_ms: float) -> tuple:
    """The (start, end) pair whose spacing in the video best matches the spacing of the two flashes on the wall clock.

    Refuses when there is no candidate or the best pair disagrees with the wall clock by more than ``max_mismatch_ms``
    (a flash from an aborted attempt, a missed flash, or a recording that does not belong to this session).
    """
    if not starts:
        raise MarkerNotFound("no start flash found in the video")
    if not ends:
        raise MarkerNotFound("no end flash found in the video")
    candidates = [
        (abs((e.video_s - s.video_s) - wall_spacing_s), s, e) for s in starts for e in ends if e.video_s > s.video_s
    ]
    if not candidates:
        raise MarkerNotFound(
            "no end flash after a start flash in the video; the same flash may have been found in both "
            "search windows, or the recording may not cover the complete session"
        )
    mismatch, start, end = min(candidates, key=lambda c: c[0])
    if mismatch * 1000.0 > max_mismatch_ms:
        raise MarkerMismatch(
            f"the flashes in the video are {end.video_s - start.video_s:.1f} s apart but {wall_spacing_s:.1f} s apart on the "
            f"wall clock (difference {mismatch * 1000.0:.0f} ms, limit {max_mismatch_ms:g} ms): wrong recording, "
            "or a flash was missed or added"
        )
    return start, end


def single_marker(starts: list) -> MarkerDetection:
    """For a session without an end flash: the start flash, only if it is unambiguous."""
    if len(starts) != 1:
        raise MarkerNotFound(
            f"cannot tell which flash starts this session: {len(starts)} start flashes found and no end flash to compare with"
        )
    return starts[0]


# ---- offset between two gaze streams -------------------------------------------------------


def _clean(t_ms, x) -> tuple:
    """Finite samples in time order. Copies only when something has to go or be sorted: hours of gaze at 1200 Hz
    are tens of millions of samples, already finite and in order. Times that repeat (CodeGRITS's are whole
    milliseconds: 220 of P44's 160,416) are sorted as before, so that the interpolation and the measured offset
    stay the same."""
    t, x = np.asarray(t_ms, dtype=float), np.asarray(x, dtype=float)
    ok = np.isfinite(t) & np.isfinite(x)
    if not ok.all():
        t, x = t[ok], x[ok]
    if len(t) > 1 and not bool(np.all(t[1:] > t[:-1])):
        order = np.argsort(t)
        t, x = t[order], x[order]
    return t, x


def _norm(v: np.ndarray) -> float:
    # elementwise sum instead of BLAS dot/matmul: macOS 27's Accelerate-backed numpy raises spurious
    # divide-by-zero/overflow RuntimeWarnings on dot products (results were right, warnings were not)
    return float(np.sqrt(np.sum(v * v)))


def estimate_stream_offset(
    t_a_ms, x_a, t_b_ms, x_b, max_lag_ms: float = 500.0, resample_hz: float = 120.0, *, velocity: bool = False
) -> OffsetEstimate:
    """Offset (ms) of stream B's timestamps relative to stream A's, from cross-correlating the signals.

    Positive = B reports the same physical event later than A. With ``velocity`` the sample-to-sample changes are
    correlated instead of the signal itself. Gaze position changes slowly during fixations, which leaves a peak
    hundreds of milliseconds wide; its changes are dominated by saccades, which leave a peak a few samples wide.
    Raises ``NoCorrelation`` when the streams overlap too little or the correlation peak is below 0.5.
    """
    ta, xa = _clean(t_a_ms, x_a)
    tb, xb = _clean(t_b_ms, x_b)
    if len(ta) < 10 or len(tb) < 10:
        raise NoCorrelation("too few valid samples")
    dt = 1000.0 / resample_hz
    lo = max(ta[0], tb[0]) + max_lag_ms
    hi = min(ta[-1], tb[-1]) - max_lag_ms
    if hi - lo < 5000.0:
        raise NoCorrelation("streams overlap by less than 5 s beyond the lag margins")
    grid = np.arange(lo, hi, dt)
    a = np.interp(grid, ta, xa)
    if velocity:
        a = np.diff(a)
    a -= a.mean()
    norm_a = _norm(a)
    if norm_a == 0.0:
        raise NoCorrelation("stream A is constant")
    lags = np.arange(-max_lag_ms, max_lag_ms + dt / 2, dt)
    corr = np.zeros(len(lags))
    for i, lag in enumerate(lags):
        b = np.interp(grid + lag, tb, xb)
        if velocity:
            b = np.diff(b)
        b -= b.mean()
        norm_b = _norm(b)
        corr[i] = float(np.sum(a * b)) / (norm_a * norm_b) if norm_b > 0 else 0.0
    k = int(np.argmax(corr))
    peak = float(corr[k])
    if peak < 0.5:
        raise NoCorrelation(f"peak correlation {peak:.2f} is below 0.5")
    offset = float(lags[k])
    if 0 < k < len(lags) - 1:
        y0, y1, y2 = corr[k - 1], corr[k], corr[k + 1]
        denom = y0 - 2 * y1 + y2
        if denom != 0:
            offset += 0.5 * (y0 - y2) / denom * dt  # parabolic sub-sample refinement
    above = corr >= peak / 2
    left = right = k
    while left > 0 and above[left - 1]:
        left -= 1
    while right < len(lags) - 1 and above[right + 1]:
        right += 1
    return OffsetEstimate(
        offset_ms=float(offset), peak_corr=peak, peak_half_width_ms=float((right - left) * dt / 2 + dt / 2)
    )


def windowed_stream_offsets(t_a_ms, x_a, t_b_ms, x_b, window_ms: float = 120_000.0, **options) -> list:
    """The offset estimated separately in consecutive windows, skipping windows that do not correlate.

    Their spread shows how stable the whole-recording offset is, which the width of a single peak cannot show.
    """
    ta, _ = _clean(t_a_ms, x_a)
    tb, _ = _clean(t_b_ms, x_b)
    if not len(ta) or not len(tb):
        return []
    start, end = max(ta[0], tb[0]), min(ta[-1], tb[-1])
    offsets = []
    for lo in np.arange(start, end - window_ms + 1, window_ms):
        a, b = (t_a_ms >= lo) & (t_a_ms < lo + window_ms), (t_b_ms >= lo) & (t_b_ms < lo + window_ms)
        try:
            offsets.append(estimate_stream_offset(t_a_ms[a], x_a[a], t_b_ms[b], x_b[b], **options).offset_ms)
        except NoCorrelation:
            continue
    return offsets
