"""Fixations in a stopped session's gaze, classified by I2MC into ``derived/fixations.csv``.

I2MC (Hessels, Niehorster, Kemner & Hooge, 2017, doi:10.3758/s13428-016-0822-1) was built for the noisy gaze, with
data loss, of remote trackers; its authors keep the Python package used here (``I2MC`` on PyPI). Its settings follow
their README (github.com/royhessels/I2MC) for the tracker's rate: its defaults above 120 Hz; downsampling by 2, 3 and 5
with a 7th-order filter at 120 Hz; below that no filter, downsampling by 2 and 3, and a window that moves one sample at a
time. Only downsampling factors that divide the rate are kept, as I2MC requires. Below 40 Hz nothing is classified:
on 12 s of synthetic gaze (three seeds), I2MC found 4 to 7 fixations at 25 to 33 Hz and 32 to 38 at 40 to 1200 Hz.

Two of its thresholds are in pixels: fixations closer than 30 px are merged, and gaps are interpolated over at most
0.2 * sqrt(2) screen widths. On the authors' example screen (1920 px across 50.9174 cm, at 65 cm) these are 0.70 and
12.7 degrees, in I2MC's own conversion (pixels per degree at the screen centre); they are converted back to this
display's pixels at the viewing distance the tracker measured.

I2MC sets its fixation threshold from all the data it is given; the authors run it once per trial. Here it runs on
stretches of about five minutes, each cut where no eye was found for 0.2 s or more: longer than the gaps I2MC
interpolates over (0.1 s), so no fixation spans a cut, and blinks come often enough that stretches stay short. Over
hours the threshold then follows the noise of each stretch, and the stretches run in parallel processes. I2MC's
clustering starts from random points, so each stretch is seeded with its first sample's index: a rerun gives the same
fixations.

With CodeGRITS's gaze and a measured alignment, each fixation also gets the code line it was on (``_code_lines``).
"""

import csv
import json
import math
import multiprocessing
import os
import re
import tempfile
import warnings
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import h5py
import numpy as np

from .gaze_io import _eyes, parts, viewing_distance

SEGMENT_S = 300.0  # about this long, then cut at the next gap
SPLIT_S = 0.2  # a gap this long without eyes can end a stretch: I2MC interpolates over at most 0.1 s
MIN_RATE_HZ = 40.0
AUTHOR_SCREEN = (1920, 50.9174, 65.0)  # I2MC_example.py: px across, cm across, viewing distance in cm
MERGE_PX = 30.0  # I2MC's maxMergeDist on that screen
MAXDISP_WIDTHS = 0.2 * math.sqrt(2)  # I2MC's maxdisp, in screen widths
FIELDS = (
    "start_system_us",
    "end_system_us",
    "start_unix_ms",
    "end_unix_ms",
    "duration_ms",
    "x_px",
    "y_px",
    "x_norm",
    "y_norm",
    "rms_deg",
    "bcea_deg2",
    "flanked_by_loss",
    "interpolated",
)
CODE_FIELDS = ("code_file", "code_line", "code_token", "code_token_type", "code_share")
CITATION = (
    "Hessels, R.S., Niehorster, D.C., Kemner, C., & Hooge, I.T.C. (2017). Noise-robust fixation detection in "
    "eye-movement data - Identification by 2-means clustering (I2MC). Behavior Research Methods, 49(5), 1802-1823. "
    "doi:10.3758/s13428-016-0822-1"
)
SWITCH_CITATION = (
    "Sharafi, Z., Shaffer, T., Sharif, B., & Gueheneuc, Y.-G. (2015). Eye-Tracking Metrics in Software Engineering. "
    "APSEC 2015, 96-103. doi:10.1109/APSEC.2015.53"
)
CODE_CITATION = (
    "Behler, J., Weston, P., Guarnera, D.T., Sharif, B., & Maletic, J.I. (2023). iTrace-Toolkit: A Pipeline for "
    "Analyzing Eye-Tracking Data of Software Engineering Studies. ICSE-Companion 2023, 46-50. "
    "doi:10.1109/ICSE-Companion58688.2023.00022"
)


AREA_CITATION = (
    "Weber, T., Thiel, R.V.M., & Mayer, S. (2023). Supporting Software Developers Through a Gaze-Based Adaptive IDE. "
    "Mensch und Computer 2023, 267-276. doi:10.1145/3603555.3603571"
)


class FixationError(ValueError):
    """The session cannot be classified; the message says why."""


def px_per_deg(width_px: float, width_cm: float, distance_cm: float) -> float:
    """Pixels in one degree at the screen centre, as I2MC converts (``angle_to_pixels``), so that thresholds and its
    RMS and BCEA columns use the same degrees."""
    return width_px / width_cm * 2 * distance_cm * math.tan(math.radians(0.5))


def advised_downsamples(freq: float) -> list[int]:
    """The downsampling factors I2MC's authors advise for a tracker rate."""
    return [2, 5, 10] if freq > 120.5 else [2, 3, 5] if freq > 119.5 else [2, 3]


def rate_options(freq: float) -> dict:
    """I2MC's settings for a tracker rate, as its authors advise; only factors that divide the rate are kept."""
    if freq > 120.5:
        options = {}
    elif freq > 119.5:
        options = {"chebyOrder": 7}
    else:
        options = {"downsampFilter": False, "steptime": 0.0}
    options["downsamples"] = [d for d in advised_downsamples(freq) if round(freq) % d == 0]
    return options


def segments(ts: np.ndarray, valid: np.ndarray) -> list[tuple[int, int]]:
    """``[start, end)`` sample ranges of about ``SEGMENT_S``, from an eye to an eye, cut at gaps of ``SPLIT_S``."""
    seen = np.flatnonzero(valid)
    if not seen.size:
        return []
    out, start = [], int(seen[0])
    for k in np.flatnonzero(np.diff(ts[seen]) >= SPLIT_S * 1e6):
        if ts[seen[k]] - ts[start] >= SEGMENT_S * 1e6:
            out.append((start, int(seen[k]) + 1))
            start = int(seen[k + 1])
    out.append((start, int(seen[-1]) + 1))
    return out


def _classify(job: tuple) -> list[tuple] | str:
    """One stretch through I2MC, read here from the file so that no process holds more than its stretch:
    ``(first sample us, last sample us, x, y, rms, bcea, flanked, interpolated)`` per fixation, or why I2MC gave up."""
    h5, start, end, options = job
    import I2MC
    import pandas as pd

    columns = {}
    with h5py.File(h5, "r") as f:
        ts = f["system_time_stamp"][start:end].astype(np.int64)
        for side, name in (("left", "L"), ("right", "R")):
            x = f[f"{side}_gaze_point_on_display_area_x"][start:end].astype(np.float64)
            y = f[f"{side}_gaze_point_on_display_area_y"][start:end].astype(np.float64)
            ok = f[f"{side}_gaze_point_valid"][start:end].astype(bool) & np.isfinite(x) & np.isfinite(y)
            columns[f"{name}_X"] = np.where(ok, x * options["xres"], np.nan)
            columns[f"{name}_Y"] = np.where(ok, y * options["yres"], np.nan)
    data = pd.DataFrame({"time": (ts - ts[0]) / 1000.0, **columns})
    np.random.seed(start % 2**32)  # I2MC's k-means draws its starting points from NumPy's global generator
    try:
        with warnings.catch_warnings():  # empty slices in stretches with little data: I2MC handles them
            warnings.simplefilter("ignore")
            fix, _, _ = I2MC.I2MC(data, dict(options), logging=False)
    except Exception as exc:  # counted with its reason; the other stretches still run
        return f"{type(exc).__name__}: {exc}"[:200]
    if not fix:
        return "I2MC gave up: too many clustering errors"
    keys = ("start", "end", "xpos", "ypos", "RMSxy", "BCEA", "flankdataloss", "fracinterped")
    return [
        (int(ts[int(first)]), int(ts[int(last)]), *rest)
        for first, last, *rest in zip(*(np.asarray(fix[key]).tolist() for key in keys), strict=True)
    ]


def _geometry(session: Path, h5: Path) -> dict:
    try:
        meta = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FixationError(f"{session / 'metadata.json'} is unreadable: {exc}") from exc
    try:
        freq = float(meta["device"]["frequency_hz"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FixationError("the session does not record its tracker rate") from exc
    if not math.isfinite(freq) or freq <= 0:
        raise FixationError(f"the session records a tracker rate of {freq:g} Hz: it must be above 0")
    if freq < MIN_RATE_HZ:
        raise FixationError(
            f"the tracker's rate ({freq:g} Hz) is below {MIN_RATE_HZ:g} Hz, where I2MC found too few fixations in "
            "StudyTrace's tests on synthetic gaze"
        )
    return {**screen_geometry(meta, h5), "freq": freq}


def screen_geometry(meta: dict, h5: Path) -> dict:
    """The recorded display's size in pixels and cm, and how far the eyes were from it."""
    try:
        width_px, height_px = (float(v) for v in meta["display_px"])
        width_mm, height_mm = (float(v) for v in meta["device"]["display_area_mm"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FixationError("the session does not record its display size and display area") from exc
    if not all(math.isfinite(v) and v > 0 for v in (width_px, height_px, width_mm, height_mm)):
        raise FixationError(
            f"the session records a display of {width_px:g} x {height_px:g} px, {width_mm:g} x {height_mm:g} mm: each "
            "must be above 0"
        )
    try:
        measured = viewing_distance(h5)
    except (OSError, ValueError, KeyError):
        measured = None
    if measured:
        distance_cm, source = measured["median_mm"] / 10, "measured by the tracker (median)"
    elif isinstance(meta.get("viewing_distance_cm"), (int, float)) and meta["viewing_distance_cm"] > 0:
        distance_cm, source = float(meta["viewing_distance_cm"]), "entered at calibration"
    else:
        raise FixationError("the session has no viewing distance, measured or entered")
    return {
        "px": (width_px, height_px),
        "cm": (width_mm / 10, height_mm / 10),
        "distance_cm": distance_cm,
        "distance_source": source,
    }


def classify(
    session_dir: Path,
    max_drift_ms: float,
    *,
    workers: int | None = None,
    ide_bundle_id: str = "",
    foreground_stale_s: float = 30.0,
) -> dict:
    """Write ``derived/fixations.csv`` and ``derived/fixations.json`` (the settings) and return the latter.

    ``ide_bundle_id`` and ``foreground_stale_s`` decide, as for the timeline, when CodeGRITS's code locations count.
    """
    import importlib.metadata

    from .replay import load_clock_map

    session = Path(session_dir)
    h5 = session / "gaze" / "gaze.h5"
    if h5.is_symlink():
        raise FixationError(f"{h5} is a link: StudyTrace classifies only the session's own gaze file")
    if not h5.is_file():
        raise FixationError(f"{h5} is missing: classify fixations after the session is stopped")
    derived = session / "derived"
    tables = ("fixations.csv", "fixations.json", "suggestions.csv", "chat_answers.csv", "page_parts.csv")
    for target in (derived, *(derived / name for name in tables)):
        if target.is_symlink():
            raise FixationError(f"{target} is a link: StudyTrace does not write through it")
    try:
        version = importlib.metadata.version("I2MC")
    except importlib.metadata.PackageNotFoundError as exc:
        raise FixationError("fixations need the eye-tracking part, which is not installed here") from exc
    geometry = _geometry(session, h5)
    (width_px, height_px), (width_cm, height_cm) = geometry["px"], geometry["cm"]
    freq = geometry["freq"]
    scale = px_per_deg(width_px, width_cm, geometry["distance_cm"]) / px_per_deg(*AUTHOR_SCREEN)
    options = {
        "xres": width_px,
        "yres": height_px,
        "freq": float(round(freq)),
        "missingx": -width_px,
        "missingy": -height_px,
        "scrSz": [width_cm, height_cm],
        "disttoscreen": geometry["distance_cm"],
        "maxMergeDist": MERGE_PX * scale,
        "maxdisp": MAXDISP_WIDTHS * AUTHOR_SCREEN[0] * scale,
        **rate_options(freq),
    }
    if not options["downsamples"]:
        raise FixationError(f"none of the downsampling factors I2MC's authors advise divides the rate ({freq:g} Hz)")
    clock = load_clock_map(session / "gaze", max_drift_ms)
    notes = []
    if clock.flagged:
        notes.append(
            f"the tracker/wall clock offset moved by {clock.drift_ms:+.1f} ms during the recording (limit "
            f"{max_drift_ms:g} ms): the fixations' wall-clock times, and so their code lines, are uncertain"
        )
    with h5py.File(h5, "r") as f:  # times and validity only: each process reads its own stretch's gaze
        ts = f["system_time_stamp"][:].astype(np.int64)
        valid = np.zeros(len(ts), dtype=bool)
        for part in parts(len(ts)):
            valid[part] = _eyes(f, part)[2]
    stretches = segments(ts, valid)
    jobs = [(str(h5), a, b, options) for a, b in stretches]
    workers = max(1, min(workers or (os.cpu_count() or 2) - 1, len(jobs) or 1))
    results = [_classify(job) for job in jobs] if workers == 1 else _in_workers(jobs, workers)
    period_us = 1e6 / freq  # a fixation ends when its last sample does, one sample after that sample's timestamp
    rows = []
    for found in results:
        for first, last, x, y, rms, bcea, flanked, interpolated in found if isinstance(found, list) else []:
            end = last + period_us
            start_ms, end_ms = clock.device_us_to_unix_ms(np.array([first, end])).tolist()
            rows.append(
                {
                    "start_system_us": first,
                    "end_system_us": round(end),
                    "start_unix_ms": start_ms,
                    "end_unix_ms": end_ms,
                    "duration_ms": (end - first) / 1000,
                    "x_px": x,
                    "y_px": y,
                    "x_norm": x / width_px,
                    "y_norm": y / height_px,
                    "rms_deg": rms,
                    "bcea_deg2": bcea,
                    "flanked_by_loss": bool(flanked),
                    "interpolated": interpolated,
                }
            )
    from .foreground import window_logs
    from .timeline import _foreground, code_gate

    foreground, windows = _foreground(session), window_logs(session / "windows.jsonl")
    gate = code_gate(session, ide_bundle_id, foreground_stale_s, foreground, windows)
    areas = _ide_areas(session, rows, gate)  # before the code lines, which hold only on the editor
    code = _code_lines(session, rows, gate, period_us / 1000, notes)
    apps = _gaze_apps(session, rows, foreground_stale_s, foreground, windows)
    chat, pages = _browser_parts(session, rows, windows, width_px)  # after the apps, whose window rows they trust
    shown = _suggestions(session, rows, gate)
    durations = np.array([row["duration_ms"] for row in rows], dtype=float)
    rms = np.array([row["rms_deg"] for row in rows], dtype=float)
    reasons: dict[str, int] = {}
    for found in results:
        if isinstance(found, str):
            reasons[found] = reasons.get(found, 0) + 1
    report = {
        "algorithm": f"I2MC {version}",
        "citation": CITATION,
        "settings": {key: value for key, value in options.items() if key not in ("missingx", "missingy")},
        "seed": "each stretch's first sample index (numpy.random.seed)",
        "viewing_distance": geometry["distance_source"],
        "segment_s": SEGMENT_S,
        "split_s": SPLIT_S,
        "stretches": len(stretches),
        "stretches_given_up": sum(reasons.values()),
        "given_up_because": reasons,
        "fixations": len(rows),
        "median_duration_ms": round(float(np.median(durations)), 1) if rows else None,
        "median_rms_deg": round(float(np.nanmedian(rms)), 3) if np.isfinite(rms).any() else None,
        "share_of_time_fixating": (
            round(float(durations.sum()) / ((ts[-1] - ts[0] + period_us) / 1e3), 3) if rows else None
        ),
        "warnings": notes,
    }
    if code is not None:
        report["code"] = code
    if areas is not None:
        report["ide_areas"] = areas
    if apps is not None:
        report["apps"] = apps
    if chat is not None:
        report["chat_areas"] = chat[0]
    if pages is not None:
        report["page_parts"] = pages[0]
    if shown is not None:
        report["suggestions"] = shown[0]
    derived.mkdir(exist_ok=True)
    fields = (
        FIELDS
        + (CODE_FIELDS if code is not None else ())
        + (("ide_area",) if areas is not None else ())
        + (("gaze_app",) if apps is not None else ())
        + (("chat_area", "chat_message") if chat is not None else ())
        + (("page_part",) if pages is not None else ())
        + (("suggestion",) if shown is not None else ())
    )

    def write_csv(out):
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows([_cell(row.get(name)) for name in fields] for row in rows)

    _replace(derived / "fixations.csv", write_csv)
    from .chat_areas import ANSWER_FIELDS
    from .page_parts import FIELDS as PART_FIELDS
    from .suggestions import FIELDS as SUGGESTION_FIELDS

    for name, columns, found in (
        ("suggestions.csv", SUGGESTION_FIELDS, shown),
        ("chat_answers.csv", ANSWER_FIELDS, chat),
        ("page_parts.csv", PART_FIELDS, pages),
    ):
        if found is not None:
            _replace(derived / name, lambda out, columns=columns, found=found: _table(out, columns, found[1]))
    _replace(derived / "fixations.json", lambda out: out.write(json.dumps(report, indent=2) + "\n"))
    return report


def _table(out, columns: tuple, rows: list[dict]) -> None:
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_cell(row[name]) for name in columns] for row in rows)


def _in_workers(jobs: list, workers: int) -> list:
    """Classify the stretches in ``workers`` spawned processes (a forked copy of a process with threads, h5py's and
    the clock's, can deadlock). A worker that dies, killed for memory say, ends the run with an error: a
    ``multiprocessing.Pool`` would replace it and wait forever for its stretch. On any error or interruption (Ctrl-C,
    or StudyGaze's Cancel, a SIGINT to this process alone) the workers, which only read, are stopped at once instead
    of after every stretch already queued (P44: 29 s)."""
    pool = ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
    try:
        return list(pool.map(_classify, jobs))
    except BaseException as exc:
        for child in multiprocessing.active_children():  # the pool's workers: this command starts no other process
            child.terminate()
        if isinstance(exc, BrokenProcessPool):
            raise FixationError(
                "a worker process stopped before it finished (out of memory?): nothing was written"
            ) from exc
        raise
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


OUT_OF_DATE = "CodeGRITS was aligned after these fixations were detected"


def out_of_date(session: Path) -> str | None:
    """``OUT_OF_DATE`` when the session's fixations no longer match its CodeGRITS alignment, else None: their code
    lines were placed with an offset more than 0.01 ms from the one ``derived/alignment_report.json`` now gives, or
    they have none and that report is newer than them. Detecting the fixations again places them with the alignment as it is now. StudyGaze
    applies the same rule (``study-files.ts``)."""
    from .timeline import codegrits_offset

    derived = Path(session) / "derived"
    report_path = derived / "fixations.json"
    offset_ms, basis = codegrits_offset(session)
    if basis == "codegrits_raw_unverified" or report_path.is_symlink() or not report_path.is_file():
        return None
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        placed = report.get("code", {}).get("offset_ms") if isinstance(report, dict) else None
        if isinstance(placed, (int, float)) and not isinstance(placed, bool):
            return OUT_OF_DATE if abs(placed - offset_ms) > 0.01 else None  # kept to 0.01 ms in the report
        newer = (derived / "alignment_report.json").stat().st_mtime_ns > report_path.stat().st_mtime_ns
    except (OSError, ValueError, AttributeError):
        return None
    return OUT_OF_DATE if newer else None


def lacking(root: Path) -> list[Path]:
    """The stopped sessions with gaze whose fixations were not detected yet, or no longer match their alignment."""
    return [
        folder
        for folder in sorted(Path(root).glob("*/*"))
        if all((folder / name).is_file() for name in ("metadata.json", "gaze/gaze.h5"))
        and not (folder / "session.json").exists()
        and (
            not all((folder / "derived" / name).is_file() for name in ("fixations.csv", "fixations.json"))
            or out_of_date(folder)
        )
    ]


def _replace(path: Path, write) -> None:
    """Write ``path`` whole or not at all: into a temporary file beside it, then moved into place."""
    fd, temp = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=f"{path.suffix}.tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
            write(out)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return "" if not math.isfinite(value) else f"{value:.6g}" if abs(value) < 1e6 else f"{value:.0f}"
    return str(value)


_HOME = re.compile(r"^(?:/Users/[^/]+|/home/[^/]+|[A-Za-z]:[\\/]Users[\\/][^\\/]+)(?=[/\\])")


def _project_file(path: str, project: str) -> str:
    """A source file as CodeGRITS writes those in the project (``/src/Main.java``, from the project folder); one it
    wrote in full is shortened the same way, or outside the project has the home folder written ``~``."""
    root = project.rstrip("/\\")
    if root and len(path) > len(root) + 1 and path.startswith(root) and path[len(root)] in "/\\":
        return "/" + path[len(root) + 1 :].replace("\\", "/")
    return _HOME.sub("~", path)


def _most(codes: np.ndarray) -> tuple[int, int]:
    """The most frequent code and how often it occurs; a tie goes to the one seen first."""
    values, first, count = np.unique(codes, return_index=True, return_counts=True)
    k = int(np.lexsort((first, -count))[0])
    return int(values[k]), int(count[k])


def _ide_areas(session: Path, rows: list[dict], gate) -> dict | None:
    """Give each fixation the IntelliJ area its centre was on (``ide_area``: ``editor``, ``tool:<id>`` such as
    ``tool:Terminal``, ``completion`` for the code completion list, ``popup``, ``dialog``, ``suggestion:<plugin>`` for a
    pending inline suggestion such as ``suggestion:com.github.copilot``, ``ide`` for the rest of the window,
    ``outside``, or ``unknown`` when the bridge could not say),
    from where the StudyTrace bridge saw the IDE's editors and tool windows (``ide_layout.jsonl``), as Weber et al.
    (2023) labelled fixations with Visual Studio's windows; only where IntelliJ's window was on top under the fixation
    at its start and end (or, without a window log, while the IDE was in front on the participant display then), and
    empty otherwise; ``gate`` is ``timeline.code_gate``'s. None without that log."""
    from .foreground import ide_areas, ide_layouts, switches

    layouts = ide_layouts(session / "ide_layout.jsonl")
    if not layouts:
        return None
    start = np.array([row["start_unix_ms"] for row in rows], dtype=float)
    end = np.array([row["end_unix_ms"] for row in rows], dtype=float)
    x, y = (np.array([row[key] for row in rows], dtype=float) for key in ("x_norm", "y_norm"))
    in_front = (gate(np.round(start), x, y) == "code_location") & (gate(np.round(end), x, y) == "code_location")
    found = ide_areas(layouts, [(row["start_unix_ms"], row["x_norm"], row["y_norm"]) for row in rows])
    fixations: dict[str, int] = {}
    seconds: dict[str, float] = {}
    not_in_front = 0
    for row, area, front in zip(rows, found, in_front.tolist(), strict=True):
        if not front:
            not_in_front += 1
            continue
        name = row["ide_area"] = area or "unknown"
        fixations[name] = fixations.get(name, 0) + 1
        seconds[name] = seconds.get(name, 0.0) + row["duration_ms"] / 1000
    return {
        "source": "ide_layout.jsonl (the StudyTrace bridge in IntelliJ, once a second while it was in front)",
        "rule": (
            "the area under the fixation's centre at its start: on top, a floating tool window, a popup, a dialog "
            "or IntelliJ's active window of its own; then a sliding tool window; then a docked tool window, the "
            "editor or a suggestion in it; of two in one of these, the smaller"
        ),
        "citation": AREA_CITATION,
        "fixations": dict(sorted(fixations.items(), key=lambda item: -item[1])),
        "seconds": {name: round(seconds[name], 1) for name in sorted(seconds, key=lambda name: -seconds[name])},
        "not_in_front": not_in_front,
        "gate": "window" if gate.by_window else "front_app",
        "switches": switches([_known(row.get("ide_area", ""), "unknown") for row in rows]),
        "switch_rule": "between consecutive fixations on two areas; one not on IntelliJ or with its area unknown breaks "
        "the sequence",
        "switch_citation": SWITCH_CITATION,
    }


def _suggestions(session: Path, rows: list[dict], gate) -> tuple[dict, list[dict]] | None:
    """The inline suggestions IntelliJ showed (``suggestions.jsonl``), one row each for ``derived/suggestions.csv``,
    measured against the fixations as ``suggestions.measure`` says, with the summary for ``fixations.json``; each
    fixation that counted for one gets its number (``suggestion``). None without that log or an answer from the bridge
    in it, as in sessions from before 12-24."""
    from .suggestions import episodes, measure, read, summary

    logged = read(session / "suggestions.jsonl")
    if not any(row.get("listening") is True for row in logged):
        return None
    start = np.array([row["start_unix_ms"] for row in rows], dtype=float)
    end = np.array([row["end_unix_ms"] for row in rows], dtype=float)
    x, y = (np.array([row[key] for row in rows], dtype=float) for key in ("x_norm", "y_norm"))
    on_ide = (gate(np.round(start), x, y) == "code_location") & (gate(np.round(end), x, y) == "code_location")
    found = measure(episodes(logged), rows, on_ide.tolist())
    return summary(found, logged), found


def _browser_parts(session: Path, rows: list[dict], windows: list, width_px: float) -> tuple:
    """What the fixations fell on in Chrome: the parts of an AI chat (``_chat_areas``) and those of the study's other
    pages (``page_parts``), each None where StudyBrowser reported none."""
    from . import page_parts
    from .chat_areas import spans, under
    from .gaze_error import measured_error

    path = session / "browser" / "events.jsonl"
    found = spans(path)
    if not found or not windows:
        return None, None
    points = [(row["start_unix_ms"], row["x_norm"], row["y_norm"]) if row.get("gaze_app") else None for row in rows]
    pages = None
    if any(span["doc"] for span in found):
        try:
            meta = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
            error = measured_error(session, meta, round(width_px))
        except (OSError, ValueError, KeyError, TypeError):
            error = None
        radius = error and (lambda unix_ms: float(error.radius_px(unix_ms)) / width_px)
        pages = page_parts.measure(path, found, rows, under(found, windows, points), radius)
    chat = _chat_areas(session, rows, windows) if any(span["chat"] is not None for span in found) else None
    return chat, pages


def _chat_areas(session: Path, rows: list[dict], windows: list) -> tuple[dict, list[dict]] | None:
    """Give each fixation on an AI chat in Chrome the part of it under its centre (``chat_area``: ``answer``, ``code`` in
    an answer, ``prompt``, ``composer``, ``page`` for the rest of the page, ``browser`` for the window around it, or
    ``unknown``) and the message (``chat_message``: the site's ID for it, else the conversation's path and its place,
    as in the chat rows), from StudyBrowser's layout rows (``chat_areas``), where the chat's window was on top under it
    by the window log, while that log was kept (``gaze_app``, which runs first); with the summary for
    ``fixations.json`` and one row per answer for ``derived/chat_answers.csv``. None without layout rows (before
    StudyBrowser 0.5.0) or a window log."""
    from .chat_areas import answers, areas, spans, summary

    found = spans(session / "browser" / "events.jsonl")
    if not found or not windows:
        return None
    points = [(row["start_unix_ms"], row["x_norm"], row["y_norm"]) if row.get("gaze_app") else None for row in rows]
    placed = areas(found, windows, points)
    for row, (area, message, _) in zip(rows, placed, strict=True):
        if area:
            row["chat_area"], row["chat_message"] = area, message
    events = session / "browser" / "events.jsonl"
    chats = [span for span in found if span["chat"] is not None]  # the others are pages without one
    return summary(rows, chats, placed), answers(events, chats, rows, placed)


def _known(name: str, unknown: str) -> str:
    return "" if name == unknown else name


def _gaze_apps(session: Path, rows: list[dict], stale_s: float, foreground: list, logs: list) -> dict | None:
    """Give each fixation the app whose window was on top under its centre at its start (``gaze_app``), from the
    windows the foreground logger saw on the participant display (``windows.jsonl``): the app looked at, which with
    windows side by side need not be the one in front. ``(no window)`` on the desktop, the menu bar or the Dock; empty
    when the windows were not known (the log not yet started, unreadable, or the logger quiet for ``stale_s``). None
    without that log, as in sessions from before 12-24. ``foreground`` and ``logs`` are foreground.jsonl's and
    windows.jsonl's rows."""
    from .foreground import NO_WINDOW, apps_under, switches

    if not logs:
        return None
    alive = np.array([f["unix_ms"] for f in foreground], dtype=np.int64)
    found = [app for app, _ in apps_under(logs, [(row["start_unix_ms"], row["x_norm"], row["y_norm"]) for row in rows])]
    fixations: dict[str, int] = {}
    seconds: dict[str, float] = {}
    unknown = 0
    for row, app in zip(rows, found, strict=True):
        at = round(row["start_unix_ms"])
        i = int(np.searchsorted(alive, at, side="right")) - 1
        if not app or i < 0 or at - alive[i] > stale_s * 1000:  # a row holds only while the logger is running
            unknown += 1
            continue
        row["gaze_app"] = app
        fixations[app] = fixations.get(app, 0) + 1
        seconds[app] = seconds.get(app, 0.0) + row["duration_ms"] / 1000
    try:  # how often the logger read them: with the front app, at the configured rate
        hz = json.loads((session / "metadata.json").read_text(encoding="utf-8"))["config"]["quality"][
            "foreground_poll_hz"
        ]
    except (OSError, ValueError, KeyError, TypeError):
        hz = None
    return {
        "source": "windows.jsonl (the windows on the participant display, front to back, logged when they changed)",
        "read_hz": hz if isinstance(hz, (int, float)) and not isinstance(hz, bool) and math.isfinite(hz) else None,
        "rule": "the app whose window was on top under the fixation's centre at its start",
        "fixations": dict(sorted(fixations.items(), key=lambda item: -item[1])),
        "seconds": {name: round(seconds[name], 1) for name in sorted(seconds, key=lambda name: -seconds[name])},
        "unknown": unknown,
        "switches": switches([_known(row.get("gaze_app", ""), NO_WINDOW) for row in rows]),
        "switch_rule": f"between consecutive fixations in two apps; one in no app's window ({NO_WINDOW}) or not "
        "known breaks the sequence",
        "switch_citation": SWITCH_CITATION,
    }


def _code_lines(session: Path, rows: list[dict], gate, period_ms: float, notes: list[str]) -> dict | None:
    """Give each fixation the code line it was on, as CodeGRITS mapped the gaze samples during it; None without
    CodeGRITS gaze or a measured alignment (``derived/alignment_report.json``), whose offset turns the fixations'
    times into CodeGRITS's.

    As iTrace-Toolkit gives a fixation the target most of its gaze samples had (Behler et al., 2023), a fixation gets
    the file and line most of CodeGRITS's samples during it fell on, "no code" being one of the choices; a tie goes to
    the one seen first. Only samples with both eyes count: CodeGRITS maps no other ("Fail | Invalid Gaze Point").
    A fixation's samples are those within half a sample period of its first and last: CodeGRITS's millisecond times
    sit within about a millisecond of the tracker's, so an edge drawn at a sample's time would take or drop that
    sample at random. Lines rather than iTrace's line and column: the column changes with every character the
    gaze wavers over and splits the vote. The token is the one most of the samples on that line were on (empty: blank
    space between tokens), with IntelliJ's type for it (``code_token_type``, such as ``IDENTIFIER`` or
    ``END_OF_LINE_COMMENT``: Tang et al., 2024, compared time on code and on comments with CodeGRITS), and
    ``code_share`` is the share of the fixation's samples on that line. CodeGRITS maps gaze
    into the editor even under another window, so a fixation keeps no code unless IntelliJ's window was on top under
    it at its start and end, or, without a window log, the IDE was in front on the participant display then
    (``gate``, ``timeline.code_gate``'s). It maps gaze under IntelliJ's own popups, dialogs and tool windows over the
    editor too, onto the lines beneath the sticky lines at the editor's top, and onto the lines around a pending inline
    suggestion, which is not in the file: where the StudyTrace bridge put the fixation on such an area (``ide_area``,
    set before; ``_covers_editor``), it keeps no code either (``line_covered``).
    """
    from .codegrits_io import NOT_ALIGNED, ide_environment, parse_eye_tracking
    from .timeline import _XML_ERRORS, _xml_or_none, codegrits_offset, codegrits_runs

    runs = [run for run in codegrits_runs(session) if (run / "eye_tracking.xml").exists()]
    offset_ms, basis = codegrits_offset(session)
    if not runs or basis == "codegrits_raw_unverified":
        return None
    if basis == "codegrits_corrected_outside_tolerance":
        notes.append(NOT_ALIGNED)
    import pandas as pd

    frames = []
    for run in runs:
        frame = _xml_or_none(parse_eye_tracking, run / "eye_tracking.xml")
        if frame is None:  # as the timeline does, and says (timeline_warnings)
            notes.append(f"codegrits_raw/{run.name}/eye_tracking.xml: invalid or linked XML gave no code lines")
            continue
        project = ""
        ide = run / "ide_tracking.xml"
        if ide.is_file() and not ide.is_symlink():
            try:
                project = str(ide_environment(ide).get("project_path") or "")
            except _XML_ERRORS:  # an unreadable IDE file only costs the shorter paths
                project = ""
        files = {path: _project_file(path, project) for path in pd.unique(frame["path"]) if path}
        frame["path"] = frame["path"].map(files).fillna("")
        frames.append(frame)
    if not frames:
        return None
    cg = pd.concat(frames)
    cg = cg[cg["left_valid"].to_numpy() & cg["right_valid"].to_numpy()].sort_values("unix_ms", kind="stable")
    counts = {
        "on_code": 0,
        "off_code": 0,
        "line_covered": 0,
        "other_app_in_front": 0,
        "foreground_unknown": 0,
        "no_codegrits_gaze": 0,
    }
    shown = (  # CodeGRITS maps gaze into the editor even under another window
        "IntelliJ's window was on top under the fixation at its start and end (windows.jsonl)"
        if gate.by_window
        else "the IDE was in front on the participant display at the fixation's start and end"
    )
    summary = {
        "source": "CodeGRITS eye_tracking.xml",
        "rule": f"the file and line most of CodeGRITS's samples with both eyes during the fixation fell on, while {shown}, "
        "unless the StudyTrace bridge put the fixation on another IntelliJ area over the editor (a tool window, popup, "
        "dialog, the sticky lines or a pending suggestion: line_covered); lines are zero-based, as CodeGRITS writes them",
        "gate": "window" if gate.by_window else "front_app",
        "citation": CODE_CITATION,
        "offset_ms": round(offset_ms, 2),
        "time_basis": basis,
        "fixations": counts,
        "median_share": None,
    }
    if cg.empty:
        counts["no_codegrits_gaze"] = len(rows)
        return summary
    on_code = cg["line"].notna().to_numpy() & (cg["path"].to_numpy() != "")
    place, places = pd.MultiIndex.from_arrays(
        [np.where(on_code, cg["path"].to_numpy(), ""), np.where(on_code, cg["line"].to_numpy(), -1.0)]
    ).factorize()
    token, tokens = pd.MultiIndex.from_arrays([cg["token"].to_numpy(), cg["token_type"].to_numpy()]).factorize()
    t = cg["unix_ms"].to_numpy(dtype=float)
    start = np.array([row["start_unix_ms"] for row in rows], dtype=float)
    end = np.array([row["end_unix_ms"] for row in rows], dtype=float)
    x, y = (np.array([row[key] for row in rows], dtype=float) for key in ("x_norm", "y_norm"))
    at_start, at_end = gate(np.round(start), x, y), gate(np.round(end), x, y)
    half = period_ms / 2  # from half a period before the first sample to half a period after the last
    lo = np.searchsorted(t, start - half + offset_ms, side="left")
    hi = np.searchsorted(t, end - half + offset_ms, side="left")
    shares, covering = [], {}
    for row, a, b, first, last in zip(rows, lo.tolist(), hi.tolist(), at_start, at_end, strict=True):
        if b <= a:
            counts["no_codegrits_gaze"] += 1
            continue
        best, votes = _most(place[a:b])
        file, line = places[best]
        if "code_location_suppressed" in (first, last):  # CodeGRITS maps gaze into the editor behind another app
            counts["other_app_in_front"] += 1
        elif first != "code_location" or last != "code_location":
            counts["foreground_unknown"] += 1
        elif not file:
            counts["off_code"] += 1
        elif _covers_editor(row.get("ide_area", "")):  # CodeGRITS's line is under it
            counts["line_covered"] += 1
            covering[row["ide_area"]] = covering.get(row["ide_area"], 0) + 1
        else:
            counts["on_code"] += 1
            share = votes / (b - a)
            shares.append(share)
            code_token, code_token_type = tokens[_most(token[a:b][place[a:b] == best])[0]]
            row.update(
                code_file=file,
                code_line=int(line),
                code_token=code_token,
                code_token_type=code_token_type,
                code_share=round(share, 3),
            )
    summary["median_share"] = round(float(np.median(shares)), 2) if shares else None
    coded = counts["on_code"] + counts["off_code"] + counts["line_covered"]
    if counts["line_covered"] * 2 > coded:  # what covers the editor comes and goes: one that stays loses every line
        most = max(covering, key=covering.get)
        notes.append(
            f"{counts['line_covered']:,} of the {coded:,} fixations CodeGRITS placed on the IDE's window were on an "
            f"area the StudyTrace bridge saw over the editor ({covering[most]:,} on {most}), and kept no code line: "
            "check ide_layout.jsonl for one that never went away"
        )
    return summary


COVERING = ("popup", "dialog", "window", "completion", "sticky_lines")


def _covers_editor(area: str) -> bool:
    """Whether an IntelliJ area lies over the editor (``COVERING``, a tool window or a pending suggestion), where
    CodeGRITS maps gaze to the code beneath. Not ``ide`` or ``outside``: CodeGRITS maps no gaze outside the editor's
    visible text, so a code line there says that the two disagree at an edge, not that anything covers the code."""
    return area in COVERING or area.startswith(("tool:", "suggestion"))
