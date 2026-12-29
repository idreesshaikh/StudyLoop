"""Mapping between the eye tracker's system clock and Unix wall-clock time.

Nothing here assumes which operating-system clock the tracker's system timestamps follow: a pair of
back-to-back reads of the SDK's own system clock and of the wall clock gives the offset, and a second pair
at the end of a recording reveals drift or a step.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_NS_PER_MS = 1_000_000


@dataclass(frozen=True)
class ClockPair:
    wall_ns: int  # time.time_ns()
    device_us: int  # the tracker SDK's system clock (microseconds) read at the same moment
    uncertainty_ns: int = 0  # width of the bracket around the wall read


def pair_from_json(raw: dict) -> ClockPair:
    return ClockPair(
        wall_ns=int(raw["wall_ns"]),
        device_us=int(raw["device_us"]),
        uncertainty_ns=max(0, int(raw.get("uncertainty_ns", 0))),
    )


def clock_pairs(gaze_dir: Path) -> list:
    """The pairs the recorder saved each minute (``gaze/clock_pairs.jsonl``); a torn or odd line is skipped."""
    try:
        lines = (Path(gaze_dir) / "clock_pairs.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    pairs = []
    for line in lines:
        try:
            pairs.append(pair_from_json(json.loads(line)))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return pairs


def paired_clock_reads(device_clock_us: Callable[[], int], n: int = 20) -> ClockPair:
    """Read the device clock, the wall clock and the device clock again ``n`` times; keep the tightest bracket.

    When the device clock went back between its two reads, they bracket nothing: the clock stepped, or does not only
    move forward. Such a read is skipped, never kept as a tight bracket; only if every read went back is there no pair.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    best: ClockPair | None = None
    for _ in range(n):
        before = device_clock_us()
        wall = time.time_ns()
        after = device_clock_us()
        if after < before:
            continue
        pair = ClockPair(wall_ns=wall, device_us=(before + after) // 2, uncertainty_ns=(after - before) * 1000)
        if best is None or pair.uncertainty_ns < best.uncertainty_ns:
            best = pair
    if best is None:
        raise RuntimeError(f"The device clock went back in all {n} paired reads")
    return best


class ClockMap:
    """Converts device-clock microseconds to Unix milliseconds.

    With a start pair only, the start offset applies throughout. With more pairs (the recorder saves one a minute, and
    one at the end), the offset is interpolated linearly between neighbouring pairs, and extended past the first and
    last with their segments' slopes: the least-assuming use of the measurements, and it follows the wall clock the
    other recorders stamped their data with. A change beyond ``max_drift_ms``, over the recording or between two
    neighbouring pairs, is flagged: it may be a clock step rather than a smooth drift.
    """

    def __init__(self, start: ClockPair, end: ClockPair | None, max_drift_ms: float, middle=()):
        pairs = [start, *(pair for pair in middle if pair.device_us > start.device_us)]
        if end is not None:
            if end.device_us < start.device_us:
                raise ValueError("end clock pair is earlier than the start pair")
            pairs = [pair for pair in pairs if pair.device_us < end.device_us or pair is start]
            if end.device_us > start.device_us:
                pairs.append(end)
        pairs = sorted({pair.device_us: pair for pair in pairs}.values(), key=lambda pair: pair.device_us)
        self._start = start
        self._offset0_ns = start.wall_ns - start.device_us * 1000
        self._device = np.array([pair.device_us for pair in pairs], dtype=np.int64)
        self._correction = np.array(  # offset change since the start pair, ns: small numbers, exact in float64
            [float((pair.wall_ns - pair.device_us * 1000) - self._offset0_ns) for pair in pairs]
        )
        self.n_pairs = len(pairs)
        self.drift_ms: float | None = None
        self.max_step_ms = 0.0
        self.uncertainty_ns = max(0, max(pair.uncertainty_ns for pair in [start, *([end] if end else [])]))
        if len(pairs) > 1 or end is not None:
            last = end if end is not None else pairs[-1]
            self.drift_ms = ((last.wall_ns - last.device_us * 1000) - self._offset0_ns) / _NS_PER_MS
            self.max_step_ms = float(np.max(np.abs(np.diff(self._correction)), initial=0.0)) / _NS_PER_MS
        self._max_drift_ms = max_drift_ms

    @classmethod
    def from_pairs(cls, start: ClockPair, end: ClockPair | None, max_drift_ms: float, middle=()) -> "ClockMap":
        return cls(start, end, max_drift_ms, middle)

    @property
    def flagged(self) -> bool:
        """True when the device/wall offset moved by more than ``max_drift_ms``, overall or within one interval."""
        if self.drift_ms is None:
            return False
        return abs(self.drift_ms) > self._max_drift_ms or self.max_step_ms > self._max_drift_ms

    def _correction_ns(self, device_us):
        x, xp, fp = np.asarray(device_us, dtype=np.float64), self._device.astype(np.float64), self._correction
        if len(xp) == 1:
            return np.zeros_like(x) if x.ndim else 0.0
        inside = np.interp(x, xp, fp)
        first = fp[0] + (fp[1] - fp[0]) / (xp[1] - xp[0]) * (x - xp[0])
        last = fp[-1] + (fp[-1] - fp[-2]) / (xp[-1] - xp[-2]) * (x - xp[-1])
        out = np.where(x < xp[0], first, np.where(x > xp[-1], last, inside))
        return out if out.ndim else float(out)

    def device_us_to_unix_ms(self, device_us) -> float:
        return (device_us * 1000 + self._offset0_ns + self._correction_ns(device_us)) / _NS_PER_MS
