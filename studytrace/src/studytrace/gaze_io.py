"""Load recorded gaze (``gaze.h5``) as a per-sample table on the Unix wall-clock timeline.

The file is read a chunk at a time, so a recording of any length needs little more than its result in memory: 25 bytes
a sample for the table, 16 for the valid samples' times and x alone. On a synthetic hour at 1200 Hz (4.32 million
samples) the peak above the imports was about 120 MiB for the table and 90 MiB for the valid x, against about 630 MiB
when every column was read whole first.
"""

from pathlib import Path

import h5py
import numpy as np
import pandas as pd

from .clocks import ClockMap

CHUNK = 1 << 18  # samples read at a time, whatever the recording's length
# The Tobii Pro SDK's signals of each eye, each stored with its own ``_valid`` column, in a paper's words.
SIGNALS = {
    "gaze_point": "the gaze point (on the screen, from (0, 0) at its top left to (1, 1) at its bottom right, and in mm "
    "from the tracker)",
    "gaze_origin": "the eye's position (mm from the tracker)",
    "pupil": "the pupil's diameter (mm)",
    "eye_openness": "how far the eye was open (mm)",
}


def _eyes(f, part: slice) -> tuple:
    """x_norm, y_norm and valid for the samples in ``part``: the mean of the valid eyes."""
    eyes = []
    for side in ("left", "right"):
        x = f[f"{side}_gaze_point_on_display_area_x"][part].astype(np.float64)
        y = f[f"{side}_gaze_point_on_display_area_y"][part].astype(np.float64)
        valid = f[f"{side}_gaze_point_valid"][part].astype(bool) & np.isfinite(x) & np.isfinite(y)
        eyes.append((x, y, valid))
    (lx, ly, lv), (rx, ry, rv) = eyes
    count = lv.astype(np.int8) + rv.astype(np.int8)
    denom = np.maximum(count, 1)
    x_norm = np.where(count > 0, (np.where(lv, lx, 0.0) + np.where(rv, rx, 0.0)) / denom, np.nan)
    y_norm = np.where(count > 0, (np.where(lv, ly, 0.0) + np.where(rv, ry, 0.0)) / denom, np.nan)
    return x_norm, y_norm, count > 0


def parts(n: int):
    """Slices of at most ``CHUNK`` samples that cover ``n`` samples in order."""
    for start in range(0, n, CHUNK):
        yield slice(start, min(start + CHUNK, n))


def gaze_frame_from_h5(h5_path: Path, clock: ClockMap) -> pd.DataFrame:
    """Columns ``unix_ms, x_norm, y_norm, valid``; one row per recorded sample (none are dropped).

    ``x_norm``/``y_norm`` are the tracker's normalized display-area coordinates: the mean of the valid
    eyes (one eye if only one is valid). Samples with no valid eye stay in the table with NaN
    coordinates and ``valid == False``.
    """
    with h5py.File(h5_path, "r") as f:
        n = len(f["system_time_stamp"])
        unix_ms, x_norm, y_norm, valid = np.empty(n), np.empty(n), np.empty(n), np.empty(n, dtype=bool)
        for part in parts(n):
            device_us = f["system_time_stamp"][part].astype(np.int64)
            unix_ms[part] = clock.device_us_to_unix_ms(device_us)
            x_norm[part], y_norm[part], valid[part] = _eyes(f, part)
    return pd.DataFrame({"unix_ms": unix_ms, "x_norm": x_norm, "y_norm": y_norm, "valid": valid}, copy=False)


def valid_gaze_x(h5_path: Path, clock: ClockMap) -> tuple[np.ndarray, np.ndarray]:
    """``unix_ms`` and ``x_norm`` of the samples with a valid eye, as in ``gaze_frame_from_h5``: what the CodeGRITS
    alignment needs, without the rest of the table."""
    with h5py.File(h5_path, "r") as f:
        n = len(f["system_time_stamp"])
        # Room for every sample; only the pages that valid samples fill are ever touched.
        unix_ms, xs, k = np.empty(n), np.empty(n), 0
        for part in parts(n):
            x_norm, _, valid = _eyes(f, part)
            device_us = f["system_time_stamp"][part].astype(np.int64)[valid]
            m = len(device_us)
            unix_ms[k : k + m] = clock.device_us_to_unix_ms(device_us)
            xs[k : k + m] = x_norm[valid]
            k += m
    return unix_ms[:k], xs[:k]


def measured_signals(h5_path: Path) -> dict[str, set]:
    """What the tracker measured of each eye at least once: eye -> names from ``SIGNALS``."""
    with h5py.File(h5_path, "r") as f:
        return {
            eye: {name for name in SIGNALS if (valid := f"{eye}_{name}_valid") in f and f[valid][:].any()}
            for eye in ("left", "right")
        }


def pupil_diameter(h5_path: Path) -> dict | None:
    """The pupil diameter the tracker measured over the recording, as ``calibration.pupil_mm`` takes it per sample
    (the mean of the eyes with a measured pupil): median, 5th and 95th percentile in mm (to 0.01 mm), and the
    samples counted. None when the file has no pupil columns or no measured pupil."""
    from .calibration import pupil_mm

    names = _pupil_names()
    low, high = _pupil_bins()
    with h5py.File(h5_path, "r") as f:
        if "system_time_stamp" not in f or any(name not in f for name in names):
            return None
        counts = np.zeros(high - low, dtype=np.int64)
        for part in parts(len(f["system_time_stamp"])):
            values = pupil_mm({name: f[name][part] for name in names})
            values = np.rint(values[np.isfinite(values)] * 100).astype(np.int64) - low  # float32 4.1 is 4.0999
            counts += np.bincount(values[(values >= 0) & (values < high - low)], minlength=high - low)
    n = int(counts.sum())
    if not n:
        return None
    return {"median_mm": _mm_at(counts, 0.5), "p5_mm": _mm_at(counts, 0.05), "p95_mm": _mm_at(counts, 0.95), "n": n}


def pupil_during(h5_path: Path, spans_us) -> list[float | None]:
    """The mean pupil diameter in mm over each ``(from, to)`` span of tracker time, per sample as ``pupil_diameter``
    takes it; None where none was measured."""
    from .calibration import pupil_mm

    names, times, sizes = _pupil_names(), [np.empty(0, dtype=np.int64)], [np.zeros(1)]
    with h5py.File(h5_path, "r") as f:
        for part in parts(len(f["system_time_stamp"])) if all(name in f for name in names) else ():
            values = pupil_mm({name: f[name][part] for name in names})
            known = np.isfinite(values)
            times.append(f["system_time_stamp"][part].astype(np.int64)[known])
            sizes.append(values[known])
    spans = np.asarray(spans_us, dtype=np.int64).reshape(-1, 2)
    first, last = np.searchsorted(np.concatenate(times), spans).T
    total = np.cumsum(np.concatenate(sizes))
    return [round(float(total[b] - total[a]) / int(b - a), 3) if b > a else None for a, b in zip(first, last)]


def _pupil_names() -> list[str]:
    return [f"{eye}_pupil_{part}" for eye in ("left", "right") for part in ("diameter", "valid")]


def _pupil_bins() -> tuple[int, int]:
    from .calibration import PUPIL_MM

    return round(PUPIL_MM[0] * 100), round(PUPIL_MM[1] * 100)  # 0.01 mm bins


def _mm_at(counts: np.ndarray, q: float) -> float:
    """The diameter in mm below which a share ``q`` of the counted pupils fall, from 0.01 mm bins."""
    return round((_pupil_bins()[0] + int(np.searchsorted(np.cumsum(counts), q * counts.sum()))) / 100, 2)


def pupil_by_app(h5_path: Path, clock: ClockMap, foreground: list[dict], stale_ms: float) -> dict:
    """The median pupil diameter, as ``pupil_diameter`` measures it, with each app in front: ``{app name: {"median_mm",
    "n"}}``. ``foreground`` holds the foreground log's rows, oldest first; each names the app in front until the next
    row or for ``stale_ms`` at most, and samples outside every row's time count for no app. A pupil-based tracker
    shifts gaze when the pupil changes size, so apps that keep the pupil at different sizes (a dark editor beside a
    light web page) have their gaze shifted by different amounts. Empty when the file has no pupil columns."""
    from .calibration import pupil_mm

    if not foreground:
        return {}
    names, (low, high) = _pupil_names(), _pupil_bins()
    starts = np.array([row["unix_ms"] for row in foreground], dtype=float)
    ends = np.minimum(np.append(starts[1:], np.inf), starts + stale_ms)
    index = {app: i for i, app in enumerate(dict.fromkeys(row["app_name"] for row in foreground))}
    apps, app_of = list(index), np.array([index[row["app_name"]] for row in foreground], dtype=np.int64)
    width = high - low
    with h5py.File(h5_path, "r") as f:
        if "system_time_stamp" not in f or any(name not in f for name in names):
            return {}
        counts = np.zeros(len(apps) * width, dtype=np.int64)
        for part in parts(len(f["system_time_stamp"])):
            values = np.rint(pupil_mm({name: f[name][part] for name in names}) * 100)  # float32 4.1 is 4.0999
            values = np.where(np.isfinite(values), values - low, -1)
            t = clock.device_us_to_unix_ms(f["system_time_stamp"][part].astype(np.int64))
            row = np.searchsorted(starts, t, side="right") - 1
            at = np.maximum(row, 0)
            keep = (row >= 0) & (t < ends[at]) & (values >= 0) & (values < width)
            counts += np.bincount(app_of[at[keep]] * width + values[keep].astype(np.int64), minlength=counts.size)
    found = {}
    for i, app in enumerate(apps):
        mine = counts[i * width : (i + 1) * width]
        if mine.sum():
            found[app] = {"median_mm": _mm_at(mine, 0.5), "n": int(mine.sum())}
    return found


MAIN_APP_SHARE = 0.1  # the task's apps: those in front for this share of the measured pupil or more


def session_app_pupils(session: Path) -> dict:
    """``pupil_by_app`` for a session folder, kept to the task's apps (in front for ``MAIN_APP_SHARE`` of the measured
    pupil or more, so not StudyGaze at the start and stop): ``{app name: median mm}``. Empty without pupil columns,
    a foreground log or the gaze recorder's clock pair."""
    import json

    from .replay import load_clock_map
    from .timeline import _foreground

    session, h5 = Path(session), Path(session) / "gaze" / "gaze.h5"
    if not h5.is_file() or h5.is_symlink():
        return {}
    try:
        meta = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    quality = (meta.get("config") or {}).get("quality") or {} if isinstance(meta, dict) else {}
    try:
        clock = load_clock_map(session / "gaze", quality.get("max_drift_ms", 5.0))
        found = pupil_by_app(h5, clock, _foreground(session), 1000 * quality.get("foreground_stale_s", 30.0))
    except (OSError, ValueError, KeyError):
        return {}
    total = sum(app["n"] for app in found.values())
    return {name: app["median_mm"] for name, app in found.items() if app["n"] >= total * MAIN_APP_SHARE}


def loss_outside(h5_path: Path, spans_us) -> dict | None:
    """The share of samples with neither eye valid, leaving out those strictly inside ``spans_us`` (tracker-time
    ``(from, to)`` pairs, such as the absences in ``gaze/absences.jsonl``): data loss at the desk rather than over the
    session. ``{"missing_pct", "n", "left_out"}``, or None without samples."""
    merged: list[list[int]] = []
    for start, end in sorted(spans_us):  # disjoint, so that each sample has one span to fall in
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        elif end > start:
            merged.append([start, end])
    spans = np.asarray(merged or [[0, 0]], dtype=np.int64).reshape(-1, 2)
    n = missing = left_out = 0
    with h5py.File(h5_path, "r") as f:
        if any(name not in f for name in ("system_time_stamp", "left_gaze_point_valid", "right_gaze_point_valid")):
            return None
        for part in parts(len(f["system_time_stamp"])):
            ts = f["system_time_stamp"][part].astype(np.int64)
            either = f["left_gaze_point_valid"][part].astype(bool) | f["right_gaze_point_valid"][part].astype(bool)
            i = np.searchsorted(spans[:, 0], ts, side="left") - 1  # the last span starting before each sample
            inside = (i >= 0) & (ts < spans[np.maximum(i, 0), 1]) & (ts > spans[np.maximum(i, 0), 0])
            n += int((~inside).sum())
            missing += int((~inside & ~either).sum())
            left_out += int(inside.sum())
    return {"missing_pct": round(100 * missing / n, 2), "n": n, "left_out": left_out} if n else None


DISTANCE_MM = (200, 2000)  # counted in 1 mm bins; remote trackers measure eyes at about 45 to 95 cm


def _xyz(f, name: str, part) -> np.ndarray:
    return np.stack([f[f"{name}_{axis}"][part] for axis in "xyz"]).astype(np.float64)


def _screen_plane(f, n: int) -> tuple | None:
    """A point on the screen and the screen's normal, in the tracker's user coordinates: the plane the gaze points
    lie in, since each is where a gaze ray met the screen. None when they do not spread 1 cm both ways."""
    sums, count, origin = np.zeros(9), 0, None
    for part in parts(n):
        for eye in ("left", "right"):
            points = _xyz(f, f"{eye}_gaze_point_in_user_coordinates", part)
            points = points[:, f[f"{eye}_gaze_point_valid"][part].astype(bool) & np.isfinite(points).all(axis=0)]
            if not points.shape[1]:
                continue
            if origin is None:
                origin = points[:, :1]  # sums taken from here stay small
            x, y, z = points - origin
            sums += [x.sum(), y.sum(), z.sum(), (x * x).sum(), (y * y).sum(), (z * z).sum()] + [
                (x * y).sum(),
                (x * z).sum(),
                (y * z).sum(),
            ]
            count += x.size
    if count < 3:
        return None
    mean = sums[:3] / count
    xx, yy, zz, xy, xz, yz = sums[3:] / count
    spread = np.array([[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]]) - np.outer(mean, mean)
    variances, axes = np.linalg.eigh(spread)  # ascending: the screen's normal has the least spread
    if variances[1] < 10.0**2:
        return None
    return origin[:, 0] + mean, axes[:, 0]


def viewing_distance(h5_path: Path) -> dict | None:
    """How far the eyes were from the screen, as the tracker measured it: per sample, the mean over the eyes whose
    position is valid of the perpendicular distance from the eye (gaze origin) to the plane of the screen (fitted to
    the gaze points), in the tracker's user coordinates. Unlike the distance to the gaze point, it does not grow when
    someone looks toward an edge of the screen. Median, 5th and 95th percentile in whole mm (rounded down) of the
    samples between 20 and 200 cm (others are not counted), and the samples counted. ``tracker_median_mm`` is the
    median distance from the eyes to the tracker, the length of the gaze origin: the user coordinates start at the
    centre of the tracker's front ("Coordinate systems", Tobii Pro SDK documentation). None when the
    file has no such columns, no valid sample, or gaze points that do not span the screen.
    """
    low, high = DISTANCE_MM
    eyes = ("left", "right")
    columns = [
        f"{eye}_gaze_{part}_in_user_coordinates_{axis}"
        for eye in eyes
        for part in ("origin", "point")
        for axis in "xyz"
    ]
    with h5py.File(h5_path, "r") as f:
        flags = [f"{eye}_gaze_{part}_valid" for eye in eyes for part in ("origin", "point")]
        if "system_time_stamp" not in f or any(name not in f for name in columns + flags):
            return None
        samples = len(f["system_time_stamp"])
        if (plane := _screen_plane(f, samples)) is None:
            return None
        on_screen, normal = plane
        counts = np.zeros(high - low, dtype=np.int64)
        to_tracker = np.zeros(high - low, dtype=np.int64)
        for part in parts(samples):
            total, reach, seen = 0.0, 0.0, 0
            for eye in eyes:
                origin = _xyz(f, f"{eye}_gaze_origin_in_user_coordinates", part)
                offset = origin - on_screen[:, None]
                distance = np.abs(normal[0] * offset[0] + normal[1] * offset[1] + normal[2] * offset[2])
                ok = f[f"{eye}_gaze_origin_valid"][part].astype(bool) & np.isfinite(distance)
                total = total + np.where(ok, distance, 0.0)
                reach = reach + np.where(ok, np.sqrt((origin * origin).sum(axis=0)), 0.0)
                seen = seen + ok
            for values, bins in ((total, counts), (reach, to_tracker)):
                mean = values[seen > 0] / seen[seen > 0]
                mean = mean[(mean >= low) & (mean < high)]
                bins += np.bincount((mean - low).astype(np.int64), minlength=high - low)
    n = int(counts.sum())
    if not n:
        return None

    def percentile(bins: np.ndarray, q: float) -> int:
        return low + int(np.searchsorted(np.cumsum(bins), q * int(bins.sum())))

    return {
        "median_mm": percentile(counts, 0.5),
        "p5_mm": percentile(counts, 0.05),
        "p95_mm": percentile(counts, 0.95),
        "n": n,
        **({"tracker_median_mm": percentile(to_tracker, 0.5)} if to_tracker.any() else {}),
    }
