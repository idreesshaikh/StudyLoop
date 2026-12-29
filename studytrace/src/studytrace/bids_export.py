"""Export finished StudyTrace sessions as BIDS eye-tracking data (BIDS 1.11, physiological recordings, eye tracking).

    studytrace bids-export --root recordings --out bids/ [--study ID] [--include-simulated]

For each session this writes, under ``sub-<participant>/ses-<session>/beh/``:

- ``*_recording-eye1_physio.tsv.gz`` (left eye) and ``*_recording-eye2_physio.tsv.gz`` (right eye): headerless
  ``timestamp, x_coordinate, y_coordinate, pupil_size`` rows on the tracker's device clock (microseconds), gaze in
  pixels of the participant display (origin top left), pupil diameter in millimetres, ``n/a`` where the tracker
  reported the eye invalid;
- their ``_physio.json`` sidecars: device, sampling rate, calibration (count, target positions, average and maximal
  error per eye) and the median distance from the eyes to the tracker; validation after recording has no BIDS field, so it is kept under
  ``StudyTraceValidationAfterRecording``. The sampling rate is the one the tracker was set to, else the one it
  reported; for sessions that record neither, it is measured from the timestamps and
  ``StudyTraceSamplingFrequencySource`` says so;
- ``_physioevents.tsv.gz``: the recording's messages (sync markers, calibration and validation results, accuracy
  checks, and each minute or more the tracker found no eyes, with its duration in seconds) on the same clock as the
  samples, and once ``studytrace fixations`` has run, each fixation (``trial_type`` ``fixation``, without its code
  line);
- ``*_events.tsv`` with the front-app changes and an experiment's trials (``trials.py``), and ``_events.json`` with the screen geometry BIDS requires for
  gaze-on-screen data. ``ScreenDistance`` is the median distance from the eyes to the screen the tracker measured,
  else the distance entered before calibration; ``StudyTraceScreenDistanceSource`` says which.

Simulated sessions are left out unless ``--include-simulated`` is given; then their sidecars say so. Nothing in the
session folder is changed, and conversation text, screen video and IDE content are not exported.
"""

import argparse
import csv
import gzip
import json
import math
import re
from pathlib import Path

import h5py
import numpy as np

from . import __version__
from .accuracy_check import checks
from .calibration import precision
from .clocks import clock_pairs, pair_from_json
from .export_checks import exclusion_reason
from .gaze_io import parts, viewing_distance
from .gaze_recorder import absences
from .simulator import marked_simulated
from .trials import read

BIDS_VERSION = "1.11.2"
EYES = (("eye1", "left"), ("eye2", "right"))
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
MEASURED = (
    "Measured from the timestamps: the mean interval between consecutive samples, leaving out gaps where samples were "
    "lost. Not a rate the device was set to."
)


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else {}
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def label(text: str, fallback: str) -> str:
    """A BIDS label: letters and digits only."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text or "")
    return cleaned or fallback


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")


def _rows(columns: list) -> str:
    """Tab-separated rows, each ending in a newline, from parallel columns of already formatted strings."""
    return "".join(f"{row}\n" for row in map("\t".join, zip(*columns, strict=True)))


def _write_tsv_gz(path: Path, blocks) -> None:
    """Write blocks of rows one after another: a whole session's gaze is never held as text at once. The gzip
    header has no name or time, so a rerun writes the same bytes."""
    with path.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as out:
        for block in blocks:
            out.write(block.encode("utf-8"))


def _fmt(values: np.ndarray, valid: np.ndarray, digits: int) -> list:
    spec = f".{digits}f"
    return [
        format(v, spec) if ok and math.isfinite(v) else "n/a"
        for v, ok in zip(values.tolist(), valid.tolist(), strict=True)
    ]


def _gaze_rows(f, eye: str, stamps, width: float, height: float, pupil: bool):
    """One eye's physio rows, a block of samples at a time."""
    for part in parts(len(stamps)):
        valid = f[f"{eye}_gaze_point_valid"][part]
        columns = [
            [str(v) for v in stamps[part].astype(np.int64, copy=False).tolist()],
            _fmt(f[f"{eye}_gaze_point_on_display_area_x"][part] * width, valid, 2),
            _fmt(f[f"{eye}_gaze_point_on_display_area_y"][part] * height, valid, 2),
        ]
        if pupil:
            columns.append(_fmt(f[f"{eye}_pupil_diameter"][part], f[f"{eye}_pupil_valid"][part], 3))
        yield _rows(columns)


OFFSET_SPAN_US = 1 << 22  # counting offsets that spread over more than about 4 s would cost more than the samples


def _clock_offset(f) -> float:
    """The median, over the samples, of the system clock minus the device clock: the same value as ``np.median``.

    The differences are whole microseconds, read a block at a time and counted per microsecond, so the median comes
    from the counts instead of from a value held per sample (8 bytes a sample, 0.28 GB for 8 hours at 1200 Hz)."""
    system, device = f["system_time_stamp"], f["device_time_stamp"]

    def blocks():
        for part in parts(len(system)):
            yield system[part].astype(np.int64, copy=False) - device[part].astype(np.int64, copy=False)

    low = high = None
    for block in blocks():
        if block.size:
            low = int(block.min()) if low is None else min(low, int(block.min()))
            high = int(block.max()) if high is None else max(high, int(block.max()))
    if low is None or high - low >= OFFSET_SPAN_US:  # no samples, or a clock that jumped: hold the values after all
        return float(np.median(np.concatenate([np.empty(0, np.int64), *blocks()]), overwrite_input=True))
    counts = np.zeros(high - low + 1, dtype=np.int64)
    for block in blocks():
        if block.size:
            first = int(block.min())
            found = np.bincount(block - first)
            counts[first - low : first - low + found.size] += found
    reach = np.cumsum(counts)
    n = int(reach[-1])
    middle = [n // 2] if n % 2 else [n // 2 - 1, n // 2]  # zero-based ranks of the middle value or values
    values = [low + int(np.searchsorted(reach, rank, side="right")) for rank in middle]
    return float(np.mean(np.array(values, dtype=np.int64)))  # as np.median averages them


def _device_clock(session: Path, read_offset):
    """Map wall-clock nanoseconds to the device clock, through the recorder's own system/wall clock pairs: linear
    between neighbouring pairs (one a minute), and with the outermost slope beyond them. ``read_offset()`` gives the
    system clock minus the device clock; it is read only for a session with clock pairs."""
    start = _json(session / "gaze" / "recording_meta.json").get("clock_start")
    end = _json(session / "gaze" / "clock_end.json")
    if not start:
        return None
    pairs = [pair_from_json(start), *clock_pairs(session / "gaze"), *([pair_from_json(end)] if end else [])]
    pairs = sorted(
        {pair.wall_ns: pair for pair in pairs if pair.device_us >= start["device_us"]}.values(),
        key=lambda pair: pair.wall_ns,
    )
    wall = np.array([pair.wall_ns - start["wall_ns"] for pair in pairs], dtype=np.float64)
    system = np.array([pair.device_us - start["device_us"] for pair in pairs], dtype=np.float64)
    if len(pairs) > 1 and np.all(np.diff(system) > 0):
        slopes = np.diff(system) / np.diff(wall)
    else:  # one pair, or a wall clock set back: the start offset alone
        wall, system, slopes = wall[:1], system[:1], np.array([1e-3])
    offset = read_offset()

    def to_device(wall_ns: float) -> int:
        x = wall_ns - start["wall_ns"]
        if len(wall) > 1 and wall[0] <= x <= wall[-1]:
            y = float(np.interp(x, wall, system))
        elif x < wall[0]:
            y = system[0] + (x - wall[0]) * slopes[0]
        else:
            y = system[-1] + (x - wall[-1]) * slopes[-1]
        return int(round(start["device_us"] + y - offset))

    return to_device


def _sampling_frequency(meta: dict, stamps) -> tuple[float, str] | None:
    """The gaze sampling rate in Hz, with a note when it was measured; None when it cannot be known.

    It is the rate StudyTrace set (``capture.gaze_rate_hz``; 0 keeps the model's own rate), else the rate the tracker
    reported when the recording began (``device.frequency_hz``). Without a rate, it is measured from the timestamps: the
    mean interval between consecutive samples, leaving out intervals more than half the middle interval away from it
    (lost samples).
    """
    capture, device = (meta.get(key) if isinstance(meta.get(key), dict) else {} for key in ("capture", "device"))
    for rate in (capture.get("gaze_rate_hz"), device.get("frequency_hz")):
        if isinstance(rate, int | float) and not isinstance(rate, bool) and 0 < rate < float("inf"):
            return float(rate), ""
    steps = np.diff(stamps[:].astype(np.int64, copy=False))  # read only when no rate was recorded
    steps = steps[steps > 0]
    if not len(steps):
        return None
    middle = np.partition(steps, len(steps) // 2)[len(steps) // 2]
    regular = steps[np.abs(steps - middle) <= middle / 2]
    return round(1e6 / float(regular.mean()), 2), MEASURED


def _quality(record: dict, eye: str) -> dict:
    """The record's quality for one eye. Precision only when it is RMS-S2S and STD: Titta's own figures are not."""
    values = record.get(eye) or {}
    out = (
        {"AverageError": round(values["accuracy_deg"], 4)}
        if isinstance(values.get("accuracy_deg"), int | float)
        else {}
    )
    for name, value in zip(("PrecisionRMS", "PrecisionSTD"), precision(record, eye), strict=True):
        if value is not None:
            out[name] = round(value, 4)
    if isinstance(values.get("data_loss_pct"), int | float):
        out["DataLossPercent"] = round(values["data_loss_pct"], 2)
    return out


def _sample_at(stamps, system, system_us: int) -> int | None:
    """The export clock's timestamp of the sample whose tracker system time is ``system_us`` (absences start and end
    at real samples), found by bisection so an 8-hour file is never read whole; None if no sample has it."""
    lo, hi = 0, len(system)
    while lo < hi:
        mid = (lo + hi) // 2
        if int(system[mid]) < system_us:
            lo = mid + 1
        else:
            hi = mid
    return int(stamps[lo]) if lo < len(system) and int(system[lo]) == system_us else None


def _samples_at(stamps, system, system_us: np.ndarray) -> list:
    """``_sample_at`` for many sorted times, in one pass over the file part by part."""
    found: list = [None] * len(system_us)
    k = 0
    for part in parts(len(system)):
        if k >= len(system_us):
            break
        times = system[part].astype(np.int64)
        until = int(np.searchsorted(system_us, times[-1], side="right"))
        if until > k:
            at = np.searchsorted(times, system_us[k:until])
            hit = at < len(times)
            hit[hit] = times[at[hit]] == system_us[k:until][hit]
            device = stamps[part].astype(np.int64)
            for j in np.flatnonzero(hit).tolist():
                found[k + j] = int(device[at[j]])
        k = until
    return found


def _fixations(session: Path) -> tuple[list, str] | None:
    """``(start system us, duration s)`` of each fixation ``studytrace fixations`` classified, and the algorithm;
    None without them. Their code lines stay out: the export carries no IDE content. A damaged file raises
    ValueError, so that the session is noted rather than exported with fixations missing."""
    report = _json(session / "derived" / "fixations.json")
    path = session / "derived" / "fixations.csv"
    algorithm = str(report.get("algorithm") or "")
    if not algorithm.startswith("I2MC") or not path.is_file() or path.is_symlink():
        return None
    rows = []
    with path.open(encoding="utf-8", newline="") as source:
        for number, row in enumerate(csv.DictReader(source), start=2):
            try:
                start, duration_ms = int(row.get("start_system_us") or ""), float(row.get("duration_ms") or "")
            except ValueError:
                duration_ms = math.nan
            if not math.isfinite(duration_ms) or duration_ms <= 0:
                raise ValueError(f"derived/fixations.csv: line {number} is damaged; run `studytrace fixations` again")
            rows.append((start, duration_ms / 1000))
    return sorted(rows), algorithm


def _sidecar(
    meta: dict,
    calibration: dict,
    validation: dict,
    eye: str,
    width: int,
    height: int,
    *,
    rate: float,
    rate_note: str,
    clock: str,
    pupil: bool,
    tracker_mm: int | None = None,
) -> dict:
    device = meta.get("device") or {}
    versions = meta.get("software_versions") or {}
    targets = [t for t in calibration.get("targets") or [] if t.get("eye") == eye]
    positions = sorted({(round(t["x_norm"] * width), round(t["y_norm"] * height)) for t in targets if "x_norm" in t})
    errors = [t["accuracy_deg"] for t in targets if isinstance(t.get("accuracy_deg"), int | float)]
    sidecar = {
        "PhysioType": "eyetrack",
        "RecordedEye": eye,
        "SampleCoordinateSystem": "gaze-on-screen",
        "SamplingFrequency": rate,
        "StartTime": 0,
        "Columns": ["timestamp", "x_coordinate", "y_coordinate", *(["pupil_size"] if pupil else [])],
        "timestamp": {"Description": clock, "Units": "us"},
        "x_coordinate": {
            "Description": "Horizontal gaze position on the participant display, from its left edge.",
            "Units": "pixel",
        },
        "y_coordinate": {
            "Description": "Vertical gaze position on the participant display, from its top edge.",
            "Units": "pixel",
        },
        **(
            {"pupil_size": {"Description": "Pupil diameter as reported by the tracker.", "Units": "mm"}}
            if pupil
            else {}
        ),
        "Manufacturer": "Tobii"
        if "tobii" in str(device.get("model", "")).lower()
        else str(device.get("model") or "unknown"),
        "ManufacturersModelName": str(device.get("model") or "unknown"),
        "SoftwareVersions": ", ".join(f"{k} {v}" for k, v in sorted(versions.items())),
        "RawDataFilters": "None applied by StudyTrace.",
    }
    if device.get("serial_number") or device.get("serial"):
        sidecar["DeviceSerialNumber"] = str(device.get("serial_number") or device.get("serial"))
    if tracker_mm is not None:  # from the eyes to the tracker, which the distance to the screen is not
        sidecar["EyeTrackerDistance"] = round(tracker_mm / 1000, 3)
    if calibration:
        points = (calibration.get("settings") or {}).get("n_calibration_points")
        if points:
            sidecar["CalibrationType"] = f"{points}-point"
        if isinstance(calibration.get("attempts"), int):
            sidecar["CalibrationCount"] = calibration["attempts"]
        if positions:
            sidecar["CalibrationPosition"] = [list(p) for p in positions]
            sidecar["CalibrationUnit"] = "pixel"
        average = _quality(calibration, eye).get("AverageError")
        if average is not None:
            sidecar["AverageCalibrationError"] = average
        if errors:
            sidecar["MaximalCalibrationError"] = round(max(errors), 4)
    after = _quality(validation, eye)
    if after:
        sidecar["StudyTraceValidationAfterRecording"] = {
            **after,
            "Units": "degrees of visual angle; data loss in percent",
        }
    if rate_note:
        sidecar["StudyTraceSamplingFrequencySource"] = rate_note
    if meta.get("simulated"):
        sidecar["StudyTraceSimulated"] = "simulated gaze"
    if meta.get("pilot"):
        sidecar["StudyTracePilot"] = True
    if meta.get("excluded"):
        sidecar["StudyTraceExcluded"] = meta["excluded"]
    return sidecar


def _place(session: Path, out: Path, task: str) -> tuple:
    """The session's folder in the dataset and the start of its file names."""
    sub, ses = label(session.parent.name, "unknown"), label(session.name, "1")
    return out / f"sub-{sub}" / f"ses-{ses}" / "beh", f"sub-{sub}_ses-{ses}_task-{task}"


def export_session(session: Path, out: Path, task: str, task_name: str = "") -> list:
    """Write one session; returns the files written. A session that cannot be exported raises ValueError with the
    reason, which ``export`` notes under the session's name, and leaves none of its files: a gaze file cut short by
    a read error would otherwise look complete."""
    try:
        return _export_session(session, out, task, task_name)
    except BaseException:
        folder, stem = _place(session, out, task)
        if folder.is_dir():
            for partial in folder.glob(f"{stem}_*"):
                partial.unlink(missing_ok=True)
        raise


def _export_session(session: Path, out: Path, task: str, task_name: str) -> list:
    meta = _json(session / "metadata.json")
    study = _json(session / "studygaze-study.json")
    if reason := exclusion_reason(session, meta, study):
        raise ValueError(reason)
    if marked_simulated(meta, _json(session / "calibration.json"), _json(session / "gaze/recording_meta.json")):
        meta["simulated"] = True
    if study.get("role") == "pilot":
        meta["pilot"] = True
    meta["excluded"] = study.get("excluded")
    h5 = session / "gaze" / "gaze.h5"
    if not h5.is_file():
        raise ValueError("no gaze.h5")
    width, height = (meta.get("display_px") or [None, None])[:2]
    if not width or not height:
        raise ValueError("the display size is not recorded")
    calibration = _json(session / "calibration.json")
    validation = _json(session / "validation_post.json")
    folder, stem = _place(session, out, task)
    written = []
    measured = viewing_distance(h5) or {}
    with h5py.File(h5, "r") as f:
        stamps = f["device_time_stamp"]
        if not len(stamps):
            raise ValueError("no gaze samples")
        first_us = int(stamps[:1].astype(np.int64)[0])  # as a whole-column cast did, also for a NaN
        if (rate := _sampling_frequency(meta, stamps)) is None:
            raise ValueError(
                "gaze sampling rate unknown: the session records no rate and has too few samples to measure one, "
                "and BIDS requires it"
            )
        hz, rate_note = rate
        clock = "Tracker device clock (Tobii device_time_stamp)."
        folder.mkdir(parents=True, exist_ok=True)
        to_device = _device_clock(session, lambda: _clock_offset(f))
        messages = []
        if to_device:
            for key, text in (("flash_start_ns", "SYNC_MARKER_START"), ("flash_end_ns", "SYNC_MARKER_END")):
                if meta.get(key):
                    messages.append((to_device(meta[key][0]), f"{text} screen flash marker shown"))
        for name, record in (("CALIBRATION", calibration), ("VALIDATION_AFTER_RECORDING", validation)):
            if record and to_device and isinstance(record.get("timestamp_unix_ms"), int | float):
                parts = [f"{eye} {_quality(record, eye).get('AverageError', 'n/a')} deg" for eye in ("left", "right")]
                accepted = "accepted" if record.get("accepted") else "not accepted"
                messages.append(
                    (
                        to_device(record["timestamp_unix_ms"] * 1e6),
                        f"{name} {accepted}; average error {', '.join(parts)}",
                    )
                )
        for check in checks(session):
            if to_device and isinstance((check.get("shown_unix_ms") or [None])[0], int | float):
                parts = [f"{eye} {_quality(check, eye).get('AverageError', 'n/a')} deg" for eye in ("left", "right")]
                messages.append(
                    (
                        to_device(check["shown_unix_ms"][0] * 1e6),
                        f"ACCURACY_CHECK {check.get('check')} during recording; average error {', '.join(parts)}",
                    )
                )
        if "system_time_stamp" in f:
            for absence in absences(session / "gaze", until_stop=True):
                ends = [absence.get("from_system_us"), absence.get("to_system_us")]
                if not all(isinstance(v, int) and not isinstance(v, bool) for v in ends):
                    continue
                onset, until = (_sample_at(stamps, f["system_time_stamp"], v) for v in ends)
                if onset is not None and until is not None:
                    messages.append(
                        (
                            onset,
                            "NO_EYES the tracker found no eyes (participant away or looking off the recorded screen)",
                            (until - onset) / 1e6,
                        )
                    )
        events = [(m[0], m[1], m[2] if len(m) == 3 else None, None) for m in messages]
        fixations = _fixations(session)
        if fixations:
            starts = np.array([start for start, _ in fixations[0]], dtype=np.int64)
            for onset, (_, duration) in zip(
                _samples_at(stamps, f["system_time_stamp"], starts), fixations[0], strict=True
            ):
                if onset is not None:
                    events.append((onset, None, duration, "fixation"))
        fixated = any(e[3] == "fixation" for e in events)  # a trial_type column only with a fixation to fill it
        events.sort(key=lambda e: (e[0], e[1] or ""))
        columns = ["onset", "duration"] + (["trial_type"] if fixated else []) + ["message"]
        cells = [
            [str(e[0]) for e in events],
            ["n/a" if e[2] is None else f"{e[2]:.3f}" for e in events],
            *([[e[3] or "n/a" for e in events]] if fixated else []),
            [e[1] or "n/a" for e in events],
        ]
        events_json = {
            "Columns": columns,
            "OnsetSource": "timestamp",
            "duration": {"Description": "How long the event lasted; n/a for a message.", "Units": "s"},
            "message": {"Description": "Messages StudyTrace logged during the recording."},
        }
        if fixated:
            events_json["trial_type"] = {
                "Description": "Event type.",
                "Levels": {
                    "fixation": f"A fixation {fixations[1]} classified from the mean of the eyes found (Hessels et al., "
                    "2017, doi:10.3758/s13428-016-0822-1); the settings are in the session's derived/fixations.json."
                },
            }
        for recording, eye in EYES:
            pupil = f"{eye}_pupil_diameter" in f and f"{eye}_pupil_valid" in f
            base = folder / f"{stem}_recording-{recording}"
            _write_tsv_gz(Path(f"{base}_physio.tsv.gz"), _gaze_rows(f, eye, stamps, width, height, pupil))
            sidecar = _sidecar(
                meta,
                calibration,
                validation,
                eye,
                width,
                height,
                rate=hz,
                rate_note=rate_note,
                clock=clock,
                pupil=pupil,
                tracker_mm=measured.get("tracker_median_mm"),
            )
            _write_json(Path(f"{base}_physio.json"), sidecar)
            _write_tsv_gz(Path(f"{base}_physioevents.tsv.gz"), [_rows(cells)])
            _write_json(Path(f"{base}_physioevents.json"), events_json)
            written += [Path(f"{base}_physio.tsv.gz"), Path(f"{base}_physio.json"), Path(f"{base}_physioevents.tsv.gz")]
    first_wall_ms = meta["created_unix_ms"]
    if to_device:  # onsets of task events are seconds from the first gaze sample
        first_wall_ms = meta["created_unix_ms"] + (first_us - to_device(meta["created_unix_ms"] * 1e6)) / 1e3
    rows = []
    fg = session / "foreground.jsonl"
    if fg.is_file() and not fg.is_symlink():
        last = None
        for line in fg.read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            app = row.get("app_name")
            if app and app != last and isinstance(row.get("unix_ms"), int | float):
                onset = max((row["unix_ms"] - first_wall_ms) / 1000, 0.0)
                if rows and rows[-1][0] == 0.0 and onset == 0.0:
                    rows.pop()  # only the app in front when the first sample arrived starts at 0
                rows.append((onset, app))
                last = app
    lines = [(onset, "n/a", "front_app", app.replace("\t", " "), "n/a") for onset, app in rows]
    trials = read(session, meta["created_unix_ms"], meta["ended_unix_ms"])
    for name, since, until in trials:  # one that began before the first sample has a negative onset, as BIDS allows
        lines.append(((since - first_wall_ms) / 1000, f"{(until - since) / 1000:.3f}", "trial", "n/a", name))
    columns = 5 if trials else 4  # a trial column only with a trial to fill it
    events = folder / f"{stem}_events.tsv"
    events.write_text(
        "".join(
            "\t".join(line[:columns]) + "\n"
            for line in [
                ("onset", "duration", "trial_type", "app", "trial"),
                *((f"{onset:.3f}", *rest) for onset, *rest in sorted(lines, key=lambda line: line[0])),
            ]
        ),
        encoding="utf-8",
    )
    display = calibration.get("display") or {}
    area = display.get("tracker_stored_area_mm") or [display.get("width_mm"), display.get("height_mm")]
    presentation = {"ScreenOrigin": ["top", "left"], "ScreenResolution": [width, height], "OperatingSystem": "macOS"}
    if all(isinstance(v, int | float) for v in area):
        presentation["ScreenSize"] = [round(area[0] / 1000, 4), round(area[1] / 1000, 4)]
    # BIDS asks for the shortest distance from the eye to the screen: the tracker's measurement, where there is one.
    distance_source = None
    if measured:
        presentation["ScreenDistance"] = round(measured["median_mm"] / 1000, 3)
        distance_source = "Median distance from the eyes to the screen the tracker measured during the recording."
    elif isinstance(meta.get("viewing_distance_cm"), int | float):
        presentation["ScreenDistance"] = round(meta["viewing_distance_cm"] / 100, 3)
        distance_source = "Distance entered before calibration."
    presentation.update(SoftwareName="StudyTrace", SoftwareVersion=__version__)
    _write_json(
        folder / f"{stem}_events.json",
        {
            "TaskName": task_name or task,
            "StimulusPresentation": presentation,
            "trial_type": {
                "Description": "Kind of event.",
                "Levels": {
                    "front_app": "An app came to the front on macOS.",
                    **({"trial": "The experiment began a trial, which lasted until the next one."} if trials else {}),
                },
            },
            "app": {"Description": "Name of the app in front, from StudyTrace's foreground log."},
            **({"trial": {"Description": "Name the experiment's script gave the trial."}} if trials else {}),
            **({"StudyTraceScreenDistanceSource": distance_source} if distance_source else {}),
        },
    )
    return [*written, events]


def export(
    root: Path, out: Path, study_id: str | None = None, include_simulated: bool = False, authors=()
) -> tuple[list, list]:
    """Export every finished session under ``root``; returns (participants, notes)."""
    out.mkdir(parents=True, exist_ok=True)
    participants, notes = set(), []
    for session in sorted(p for p in Path(root).glob("*/*") if p.is_dir()):
        if not (_SESSION.fullmatch(session.parent.name) and _SESSION.fullmatch(session.name)):
            continue
        study = _json(session / "studygaze-study.json")
        if study_id and study.get("studyId") != study_id:
            continue
        meta = _json(session / "metadata.json")
        if not include_simulated and marked_simulated(
            meta, _json(session / "calibration.json"), _json(session / "gaze/recording_meta.json")
        ):
            notes.append(f"{session.parent.name}/{session.name}: simulated, left out")
            continue
        try:
            task = label(study.get("taskId") or "", "studytrace")
            export_session(session, out, task, str(study.get("studyName") or ""))
        except (OSError, ValueError, KeyError) as exc:
            notes.append(f"{session.parent.name}/{session.name}: {exc}")
            continue
        participants.add(label(session.parent.name, "unknown"))
    _write_json(
        out / "dataset_description.json",
        {
            "Name": study_id or "StudyTrace recordings",
            "BIDSVersion": BIDS_VERSION,
            "DatasetType": "raw",
            "GeneratedBy": [{"Name": "StudyTrace", "Version": __version__}],
            **({"Authors": list(authors)} if authors else {}),
        },
    )
    (out / "participants.tsv").write_text("participant_id\n" + "".join(f"sub-{p}\n" for p in sorted(participants)))
    readme = out / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Eye-tracking recordings\n\nExported by StudyTrace. Gaze is in pixels of the participant display "
            "(origin top left), in microseconds on the tracker's device clock. "
            "Validation after recording is kept "
            "under `StudyTraceValidationAfterRecording` in each `_physio.json`, because BIDS has no field for it.\n"
        )
    return sorted(participants), notes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, required=True, help="the BIDS dataset folder to write")
    parser.add_argument("--study", help="export only sessions of this StudyLoop study ID")
    parser.add_argument(
        "--include-simulated", action="store_true", help="also export simulated sessions (marked as such)"
    )
    parser.add_argument("--author", action="append", default=[], help="a dataset author (repeatable)")
    args = parser.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        parser.error(f"{args.out} is not empty; choose a new folder")
    participants, notes = export(args.root, args.out, args.study, args.include_simulated, args.author)
    print(f"{len(participants)} participants written to {args.out}")
    for note in notes:
        print(f"note: {note}")


if __name__ == "__main__":
    main()
