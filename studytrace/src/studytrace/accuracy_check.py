"""Accuracy checks during a recording.

The validations before and after a session give the accuracy at its two ends. Over hours it changes most when the
participant leaves the desk and comes back (Chatelain et al., 2018, doi:10.1109/TCYB.2018.2866274), and the minimal
reporting guideline asks whether data quality was monitored during recording (Dunn et al., 2023, A9). A check shows
the validation's targets over the participant's screen for about ten seconds while every recorder keeps running, then
measures the gaze the recorder saved meanwhile as Titta measures a validation: per target, the median angle between
the gaze and the direction from the eye to the target over the last 300 ms the target was shown, then the mean over
targets. Precision is RMS-S2S and STD (Niehorster et al., 2020), data loss the share of the samples the tracker sends
in those 300 ms that have no gaze, counting a sample the recorder did not save as lost (Titta takes the last 300 ms of
samples received, so a gap in the stream never shows in its data loss). Nothing is sent to the tracker, so the
session keeps the calibration it started with.

The targets are drawn over whatever the participant was working on, not on the validation's grey: a pupil-based
tracker reports gaze shifted when the pupil changes size, by up to 2 deg between pupils of 2 and 6 mm in reading
(Culemann et al., 2026, doi:10.3758/s13428-025-02912-y), so the check keeps the pupil the recorded gaze has. Each
check records the pupil during it and over the minute before, beside the pupil at the validation after calibration.
"""

import json
import math
import time
import warnings
import zipfile
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .calibration import (
    PRECISION,
    VALIDATION_POSITIONS,
    _degrees_between,
    _directions,
    _sight_lines,
    median_pupil_mm,
    target_precision,
)
from .events import EventLog

TARGETS = VALIDATION_POSITIONS  # the validation's own nine, so a check compares with the session's validation
FIRST_S, EACH_S = 1.5, 1.0  # the first target longer: the participant has to find it once the screen changes
WINDOW_MS = 300  # Titta's: the samples of the last 300 ms before the target moves on
BEFORE_MS = 60_000  # the pupil while working: over the minute before the check
MISSED_DEG = 5.0  # see missed()
PUPIL_GAP_MM = 1.0  # a pupil this much off the validation's moves gaze by about 0.4 to 0.9 deg (Culemann et al., 2026)
RESULTS = "accuracy_checks.jsonl"
EYES = ("left", "right")
DURATIONS_S = [FIRST_S] + [EACH_S] * (len(TARGETS) - 1)


def samples_between(gaze_dir: Path, to_unix_ms: Callable, start_ms: float, end_ms: float = math.inf) -> dict:
    """The saved samples whose wall-clock time is in [start_ms, end_ms), with their times as ``unix_ms``. Reads the
    newest chunks back to the first that starts before ``start_ms``, so a check late in a long session stays fast.
    A chunk that can't be read is left out: the recorder writes each one whole, so only a damaged disk makes one."""
    picked = []
    for chunk in sorted(Path(gaze_dir).glob("chunk_*.npz"), reverse=True):
        try:
            with np.load(chunk) as z:
                stamps = z["system_time_stamp"]
                if not len(stamps):
                    continue
                ms = np.asarray(to_unix_ms(stamps), dtype=float)
                keep = (ms >= start_ms) & (ms < end_ms)
                if keep.any():
                    picked.append({**{name: z[name][keep] for name in z.files}, "unix_ms": ms[keep]})
        except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile):
            continue
        if ms[0] < start_ms:
            break
    if not picked:
        return {}
    picked.reverse()
    return {
        name: np.concatenate([part[name] for part in picked])
        for name in picked[0]
        if all(name in part for part in picked)
    }


def _valid(samples: dict, eye: str) -> np.ndarray:
    """Samples with a gaze vector: Titta counts one with a NaN as lost; the tracker's flag is also required."""
    return np.isfinite(_sight_lines(samples, eye)).all(axis=1) & np.asarray(
        samples[f"{eye}_gaze_point_valid"], dtype=bool
    )


def target_positions_mm(samples: dict, positions) -> np.ndarray | None:
    """Where each target was in the tracker's user coordinates (mm). The tracker gives every gaze point both on the
    display area (0 to 1) and in millimetres, so the display area's corner and edges follow from a least-squares fit
    of one to the other. None with too few samples to fit."""
    design, points = [], []
    for eye in EYES:
        ok = _valid(samples, eye)
        area = [np.asarray(samples[f"{eye}_gaze_point_on_display_area_{axis}"], dtype=float)[ok] for axis in "xy"]
        ok_area = np.isfinite(area[0]) & np.isfinite(area[1])
        design.append(np.column_stack([np.ones(ok_area.sum()), area[0][ok_area], area[1][ok_area]]))
        points.append(
            np.column_stack(
                [
                    np.asarray(samples[f"{eye}_gaze_point_in_user_coordinates_{axis}"], dtype=float)[ok][ok_area]
                    for axis in "xyz"
                ]
            )
        )
    design, points = np.vstack(design), np.vstack(points)
    if len(design) < 3 or np.linalg.matrix_rank(design) < 3:
        return None
    corner_and_edges, *_ = np.linalg.lstsq(design, points, rcond=None)
    positions = np.asarray(positions, dtype=float)
    return np.column_stack([np.ones(len(positions)), positions]) @ corner_and_edges


def sample_step_ms(unix_ms) -> float | None:
    """The interval between samples: the median of the steps between saved times, which a gap in the stream cannot
    move (each gap is one step). None with fewer than two samples."""
    steps = np.diff(np.asarray(unix_ms, dtype=float))
    steps = steps[steps > 0]
    return float(np.median(steps)) if len(steps) else None


def missing_samples(unix_ms, start_ms: float, end_ms: float, step_ms: float | None) -> int:
    """How many samples the tracker sent in [start_ms, end_ms) that are not among ``unix_ms``. A gap counts once it is
    1.5 steps long, so timing jitter adds none; one at an edge of the window may be counted a sample short."""
    if not step_ms:
        return 0
    if not len(unix_ms):
        return round((end_ms - start_ms) / step_ms)
    gaps = np.diff(np.concatenate([[start_ms], np.asarray(unix_ms, dtype=float), [end_ms]]))
    return int(np.maximum(np.rint(gaps / step_ms) - 1, 0).sum())


def target_metrics(point: dict, eye: str, target_mm: np.ndarray, missing: int = 0) -> tuple:
    """(accuracy, RMS-S2S, STD in degrees, data loss as a fraction) of one eye's samples during one target. The
    ``missing`` samples the recorder did not save count as lost; with no saved sample at all, the gaze is all lost."""
    n = len(point["system_time_stamp"])
    if not n:
        return math.nan, math.nan, math.nan, 1.0
    ok = _valid(point, eye)
    origin = np.column_stack(
        [np.asarray(point[f"{eye}_gaze_origin_in_user_coordinates_{axis}"], dtype=float) for axis in "xyz"]
    )
    to_target = target_mm[None, :] - origin
    with np.errstate(invalid="ignore", divide="ignore"):
        to_target /= np.sqrt((to_target * to_target).sum(axis=1, keepdims=True))
    angles = _degrees_between(_directions(point, eye)[ok], to_target[ok])
    accuracy = float(np.median(angles)) if angles.size else math.nan
    masked = {**point}  # precision from valid samples only: an invalid one becomes NaN
    for part in ("point", "origin"):
        for axis in "xyz":
            name = f"{eye}_gaze_{part}_in_user_coordinates_{axis}"
            masked[name] = np.where(ok, np.asarray(point[name], dtype=float), np.nan)
    rms, std = target_precision(masked, eye)
    return accuracy, rms, std, 1 - ok.sum() / (n + missing)


def both_eyes_offset(point: dict, target_mm: np.ndarray) -> list | None:
    """How far to the right of a target the middle of the gaze was, and how far above it, in degrees. The gaze is the
    mean of the valid eyes, which the replay draws and the fixations use."""
    ok = np.array([_valid(point, eye) for eye in EYES])
    seen = ok.any(axis=0)
    if not seen.any():
        return None
    gaze, origin = (
        np.median(np.where(ok[:, None], xyz, 0.0).sum(axis=0)[:, seen] / ok.sum(axis=0)[seen], axis=1)
        for xyz in (
            np.array(
                [[point[f"{eye}_gaze_{part}_in_user_coordinates_{axis}"] for axis in "xyz"] for eye in EYES], float
            )
            for part in ("point", "origin")
        )
    )
    (right, up, back), far = gaze - target_mm, float(np.linalg.norm(target_mm - origin))
    up = math.copysign(math.hypot(up, back), up)  # along a screen that leans back
    return [_number(math.degrees(math.atan2(off, far))) for off in (float(right), up)]


def missed(offsets) -> np.ndarray:
    """Which targets the participant did not look at, from each target's offset in degrees (None without gaze): those
    more than ``MISSED_DEG`` from the median offset, and more than three times as far from it as the others are. A
    participant who is still reading when a check begins misses its first targets, and the gaze is not wrong there."""
    off = np.array([at or (math.nan, math.nan) for at in offsets], dtype=float).reshape(-1, 2)
    if not np.isfinite(off).all(axis=1).any():
        return np.zeros(len(off), dtype=bool)
    away = np.hypot(*(off - np.nanmedian(off, axis=0)).T)
    return away > max(MISSED_DEG, 3 * np.nanmedian(away))


def measure(samples: dict, shown: list) -> dict | None:
    """Per eye, the mean over targets of each measure, and per target the same with the offset of both eyes together;
    ``shown`` holds each target's ``(x, y, shown_ms, hidden_ms)``. The targets the participant did not look at count
    only in ``targets_missed`` and in the data loss. Samples the recorder did not save count as lost gaze: their number is kept as
    ``samples_missing`` of ``samples_expected``, and the targets with none saved as ``targets_without_samples``. None
    when no sample has gaze to place the targets with."""
    if not samples or not len(samples.get("unix_ms", ())):
        return None
    targets_mm = target_positions_mm(samples, [(x, y) for x, y, _, _ in shown])
    if targets_mm is None:
        return None
    step = sample_step_ms(samples["unix_ms"])
    result = {
        "per_target": {eye: [] for eye in (*EYES, "both")},
        "targets_without_samples": 0,
        "samples_missing": 0,
        "samples_expected": 0,
    }
    for (*_, hidden), target_mm in zip(shown, targets_mm, strict=True):
        keep = (samples["unix_ms"] >= hidden - WINDOW_MS) & (samples["unix_ms"] < hidden)
        point = {name: values[keep] for name, values in samples.items()}
        missing = missing_samples(point["unix_ms"], hidden - WINDOW_MS, hidden, step)
        result["targets_without_samples"] += not keep.any()
        result["samples_missing"] += missing
        result["samples_expected"] += int(keep.sum()) + missing
        result["per_target"]["both"].append({"offset_deg": both_eyes_offset(point, target_mm)})
        for eye in EYES:
            result["per_target"][eye].append(target_metrics(point, eye, target_mm, missing))
    skipped = missed([at["offset_deg"] for at in result["per_target"]["both"]])
    result["targets_missed"] = int(skipped.sum())
    for eye in EYES:
        rows = np.array(result["per_target"][eye], dtype=float)
        looked_at = np.where(skipped[:, None] & [True, True, True, False], math.nan, rows)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # an eye without gaze at every target has no mean
            means = np.nanmean(looked_at, axis=0)
        result[eye] = {
            "accuracy_deg": _number(means[0]),
            "precision_rms_s2s_deg": _number(means[1]),
            "precision_std_deg": _number(means[2]),
            "data_loss_pct": _number(100 * means[3]),
        }
        result["per_target"][eye] = [
            {
                "accuracy_deg": _number(a),
                "precision_rms_s2s_deg": _number(r),
                "precision_std_deg": _number(sd),
                "data_loss_pct": _number(100 * loss),
            }
            for a, r, sd, loss in rows
        ]
    return result


def _number(value) -> float | None:
    return round(float(value), 4) if value is not None and math.isfinite(value) else None


def checks(session_dir: Path) -> list:
    """The session's checks, in order; a torn line is skipped."""
    try:
        lines = (Path(session_dir) / RESULTS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _unsaved(session_dir: Path) -> int | None:
    """How many samples the recorder holds that it has not written yet, from its heartbeat; None if unknown."""
    try:
        status = json.loads((Path(session_dir) / "gaze" / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    n = status.get("n_unsaved") if isinstance(status, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def _alive(pid) -> bool:
    from .session import _is_alive  # session imports calibration, which this module also needs: import it late

    try:
        return _is_alive(int(pid))
    except (OSError, TypeError, ValueError):
        return False


def refusal(session_dir: Path) -> str | None:
    """Why a check can't run now, or None: it needs a session whose recorder is saving gaze."""
    session_dir = Path(session_dir)
    try:
        state = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
        meta = json.loads((session_dir / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "this session is not recording"
    if state.get("startup_in_progress"):
        return "the recording is still starting"
    if state.get("end_flash_attempted"):
        return "the recording is stopping"
    if (meta.get("capture") or {}).get("gaze") == "none":
        return "this session records no gaze"
    recorder = (state.get("pids") or {}).get("recorder")
    if not recorder:
        return "this session has no gaze recorder"
    if not _alive(recorder):
        return "the gaze recorder is not running: stop the session to recover what it saved"
    return None


def run_check(
    session_dir: Path,
    display_index: int,
    *,
    show: Callable,
    to_unix_ms: Callable,
    wait_s: float,
    now_ms: Callable = lambda: time.time_ns() / 1e6,
    sleep: Callable = time.sleep,
) -> dict:
    """Show the targets, wait up to ``wait_s`` for the recorder to save the gaze of the last one, measure, and append
    the result to ``accuracy_checks.jsonl``. ``show(display_index, positions, seconds)`` returns each target's
    (shown_ns, hidden_ns); ``to_unix_ms`` converts the tracker's timestamps."""
    session_dir = Path(session_dir)
    reason = refusal(session_dir)
    if reason:
        raise RuntimeError(reason)
    number = len(checks(session_dir)) + 1
    events = EventLog(session_dir / "events.jsonl")
    events.log("ACCURACY_CHECK_START", json.dumps({"check": number}))
    seconds = DURATIONS_S
    try:
        times = show(display_index, TARGETS, seconds)
    finally:
        events.log("ACCURACY_CHECK_END", json.dumps({"check": number}))
    shown = [(x, y, on / 1e6, off / 1e6) for (x, y), (on, off) in zip(TARGETS, times, strict=True)]
    start, end = shown[0][2], shown[-1][3]
    deadline = now_ms() + wait_s * 1000
    while True:  # until the recorder has saved a sample from after the check: then all of the check is saved
        samples = samples_between(session_dir / "gaze", to_unix_ms, start - BEFORE_MS)
        saved_to_end = bool(samples) and samples["unix_ms"].max() >= end
        if saved_to_end or now_ms() >= deadline:
            break
        sleep(0.5)
    pupil = {"check": None, "before": None}
    if samples:
        t = samples["unix_ms"]
        pupil["before"] = median_pupil_mm({name: values[t < start] for name, values in samples.items()})
        during = (t >= start) & (t < end)
        samples = {name: values[during] for name, values in samples.items()} if during.any() else {}
    if samples:  # the pupil at the samples measured: the last WINDOW_MS of each target
        t = samples["unix_ms"]
        measured = np.zeros(len(t), dtype=bool)
        for *_, hidden in shown:
            measured |= (t >= hidden - WINDOW_MS) & (t < hidden)
        pupil["check"] = median_pupil_mm({name: values[measured] for name, values in samples.items()})
    try:
        result = measure(samples, shown)
        problem = (
            "the tracker found no eyes during the check" if samples else "the recorder saved no gaze during the check"
        )
    except KeyError:  # the simulator's synthetic gaze, for one, has no eye positions
        result, problem = None, "the saved gaze has no eye positions to measure angles from"
    record = {
        "check": number,
        "shown_unix_ms": [round(start), round(end)],
        "display_index": display_index,
        "targets": [{"x": x, "y": y, "shown_ms": [round(on), round(off)]} for x, y, on, off in shown],
        "settings": {
            "precision": PRECISION,
            "window_ms": WINDOW_MS,
            "target_s": seconds,
            "background": "the participant's screen",
        },
        "samples": len(samples["unix_ms"]) if samples else 0,
        "pupil_mm": pupil,
        **(result or {"left": None, "right": None, "problem": problem}),
    }
    if not saved_to_end:  # the gaze of the last targets may still be on its way: say so in the record
        record["wait_timed_out"] = {"after_s": wait_s, "unsaved_samples": _unsaved(session_dir)}
    with open(session_dir / RESULTS, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")
    return record


def describe(record: dict, session_dir: Path, max_accuracy_deg: float, max_data_loss_pct: float) -> list:
    """What to print after a check: one line per eye beside the accuracy after calibration, then ``WARNING:`` lines
    for an eye over the configured limits."""
    session_dir = Path(session_dir)
    try:
        started = json.loads((session_dir / "session.json").read_text(encoding="utf-8")).get("start_unix_ms")
        minutes = round((record["shown_unix_ms"][0] - started) / 60000)
        when = (
            f", {minutes // 60} h {minutes % 60:02d} min into the recording"
            if minutes >= 60
            else (f", {minutes} min into the recording")
        )
    except (OSError, ValueError, TypeError, KeyError):
        when = ""
    lines = [f"Accuracy check {record['check']}{when}:"]
    if not record.get("left") and not record.get("right"):
        problem = record.get("problem") or "no result"
        hint = {
            "the recorder saved no gaze during the check": " Check that gaze is still arriving from the tracker.",
            "the tracker found no eyes during the check": " Check that the participant sits in the tracker's view.",
        }.get(problem, "")
        unsaved = (record.get("wait_timed_out") or {}).get("unsaved_samples")
        if isinstance(unsaved, int) and unsaved > 0:  # the gaze exists, but only in the recorder's memory
            hint = f" The recorder still held {unsaved} samples it had not written to disk: check the free disk space."
        return [*lines, f"WARNING: {problem[:1].upper()}{problem[1:]}.{hint}"]
    stream = _stream_warnings(record)
    try:
        calibration = json.loads((session_dir / "calibration.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        calibration = {}
    inaccurate, lossy = [], []
    for eye in EYES:
        m = record.get(eye) or {}
        before = (calibration.get(eye) or {}).get("accuracy_deg")
        accuracy = m.get("accuracy_deg")
        lines.append(
            f"  {eye:5s} accuracy {_deg(accuracy)}"
            + (f" (after calibration {before:.2f} deg)" if isinstance(before, int | float) else "")
            + f" | RMS-S2S {_deg(m.get('precision_rms_s2s_deg'))} | STD {_deg(m.get('precision_std_deg'))}"
            + f" | data loss {_pct(m.get('data_loss_pct'))}"
        )
        if accuracy is not None and accuracy > max_accuracy_deg:
            inaccurate.append(f"{eye} eye accuracy {accuracy:.2f} deg is over the {max_accuracy_deg:g} deg limit")
        loss = m.get("data_loss_pct")
        if loss is not None and loss > max_data_loss_pct:
            lossy.append(f"{eye} eye data loss {loss:.1f}% is over the {max_data_loss_pct:g}% limit")
    if skipped := record.get("targets_missed"):
        lines.append(f"  {skipped} of {len(record['targets'])} targets not looked at, left out")
    pupil = record.get("pupil_mm") or {}
    at_check, at_validation = pupil.get("check"), calibration.get("pupil_mm")
    parts = [
        f"{value:.2f} mm {when}"
        for value, when in (
            (at_check, "during the check"),
            (pupil.get("before"), "the minute before"),
            (at_validation, "at the validation after calibration"),
        )
        if isinstance(value, int | float)
    ]
    if parts:
        lines.append("  pupil " + " | ".join(parts))
    lines += stream  # before the limits: a gap in the stream raises the data loss, and recalibrating can't help it
    if lossy:
        lines.append(
            "WARNING: "
            + "; ".join(lossy)
            + (
                ", counting the samples the recorder did not save."
                if stream
                else ". Check that the participant sits in the tracker's view and that nothing covers their eyes."
            )
        )
    if inaccurate:
        gap = (
            at_check - at_validation
            if isinstance(at_check, int | float) and isinstance(at_validation, int | float)
            else 0
        )
        lines.append(
            "WARNING: "
            + "; ".join(inaccurate)
            + ". Gaze from here on is less accurate than the limit allows: consider stopping this session and "
            "calibrating for a new one."
            + (
                f" The pupil is {abs(gap):.1f} mm {'smaller' if gap < 0 else 'larger'} than at the validation, and "
                "pupil size alone shifts gaze, so part of the offset may stay after a calibration on the grey screen."
                if abs(gap) >= PUPIL_GAP_MM
                else ""
            )
        )
    return lines


def _stream_warnings(record: dict) -> list:
    """``WARNING:`` lines for gaze the recorder did not save: samples missing from the measured windows, and a wait
    for the recorder that ran out."""
    out = []
    n_targets = len(record.get("targets") or TARGETS)
    empty = record.get("targets_without_samples") or 0
    missing, expected = record.get("samples_missing") or 0, record.get("samples_expected") or 0
    if missing and expected:
        out.append(
            f"WARNING: The recorder has no gaze for {missing} of the {expected} samples expected while the targets "
            "were measured"
            + (f" ({empty} of the {n_targets} targets have none)" if empty else "")
            + ", so they count as lost. Check that gaze is still arriving from the tracker."
        )
    elif empty:  # a record from before samples_missing
        out.append(
            f"WARNING: The recorder saved no gaze during {empty} of the {n_targets} targets, so they count as lost. "
            "Check that gaze is still arriving from the tracker."
        )
    waited = record.get("wait_timed_out")
    if isinstance(waited, dict):
        after = waited.get("after_s")
        later = f" {after:g} s after the check" if isinstance(after, int | float) else " after the check"
        unsaved = waited.get("unsaved_samples")
        out.append(
            f"WARNING: The recorder still held {unsaved} samples it had not written to disk{later}, and gaze it had "
            "not saved counts as lost. Check the free disk space."
            if isinstance(unsaved, int) and unsaved > 0
            else f"WARNING: No gaze from after the check had been saved{later}: the tracker may have stopped sending "
            "it. Check that gaze is still arriving from the tracker."
        )
    return out


def _deg(value) -> str:
    return "n/a" if value is None else f"{value:.2f} deg"


def _pct(value) -> str:
    return "n/a" if value is None else f"{value:.1f}%"
