"""Separate timeline of sync markers, foreground-app changes, CodeGRITS records and browser evidence.

CodeGRITS timestamps are corrected only when a measured alignment report is available. Code locations are marked
suppressed outside the IDE or while its window is off the participant display (the tracker sees gaze only there), and
unverified when foreground-app data is unavailable.
"""

import json
import math
import os
import tempfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

import numpy as np
import pandas as pd

from .codegrits_io import parse_eye_tracking, parse_ide_tracking
from .foreground import apps_under, ide_layouts, window_logs
from .gaze_recorder import absences
from .plugins import plugin_rows
from .suggestions import read as read_suggestions

COLUMNS = ["unix_ms", "source", "kind", "detail", "time_basis"]
_XML_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError, ParseError)


def _integer_ms(value):
    """Return an int64-safe millisecond timestamp, rounding fractional values like browser rows."""
    if type(value) is int:
        return value if -(2**63) <= value < 2**63 else None
    if type(value) is not float or not math.isfinite(value):
        return None
    rounded = int(round(value))
    return rounded if -(2**63) <= rounded < 2**63 else None


def _jsonl(path: Path, warnings: list | None = None, name: str = "") -> list:
    """Read object rows, reporting damaged JSONL instead of losing the whole timeline.

    In particular, an interrupted writer commonly leaves one unterminated final row. It is ignored, but the warning
    remains visible through ``timeline_warnings``. Other malformed rows are also skipped explicitly rather than
    silently changing the meaning of the remaining evidence. Warnings name the file relative to the session folder
    (``name``, by default the file name): an absolute path would carry the researcher's home folder into them.
    """
    name = name or path.name
    try:
        if path.is_symlink() or path.parent.is_symlink():
            if warnings is not None:
                warnings.append(f"{name}: linked JSONL input ignored")
            return []
        if not path.exists():
            return []
        lines = path.read_bytes().splitlines(keepends=True)
    except OSError as error:
        if warnings is not None:
            reason = getattr(error, "strerror", None) or type(error).__name__
            warnings.append(f"Timeline inputs verification failed ({name}: {reason})")
        return []
    rows = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            if warnings is not None:
                torn = number == len(lines) and not line.endswith((b"\n", b"\r"))
                warnings.append(f"{name}: {'torn final' if torn else 'invalid'} JSONL row {number} ignored")
            continue
        if not isinstance(row, dict):
            if warnings is not None:
                warnings.append(f"{name}: JSONL row {number} is not an object; ignored")
            continue
        rows.append(row)
    return rows


def _events(session: Path, warnings: list | None = None) -> list:
    """The session's events.jsonl rows that have a time and a name."""
    rows = _jsonl(session / "events.jsonl", warnings)
    kept = []
    for event in rows:
        ms = _integer_ms(event.get("unix_ms"))
        if ms is None or not isinstance(event.get("name"), str):
            continue
        kept.append({**event, "unix_ms": ms})
    if warnings is not None and len(kept) < len(rows):
        warnings.append("events.jsonl: invalid event row ignored")
    return kept


def _foreground(session: Path, warnings: list | None = None) -> list:
    """The foreground log's rows that have a time, an app name and a bundle id, oldest first."""
    rows = _jsonl(session / "foreground.jsonl", warnings)
    kept = []
    for row in rows:
        ms = _integer_ms(row.get("unix_ms"))
        if ms is None or not isinstance(row.get("app_name"), str) or not isinstance(row.get("bundle_id"), str):
            continue
        kept.append({**row, "unix_ms": ms})
    if warnings is not None and len(kept) < len(rows):
        warnings.append("foreground.jsonl: invalid foreground row ignored")
    return sorted(kept, key=lambda row: row["unix_ms"])


def _session_window(session: Path) -> tuple[dict, float, float, str | None]:
    """Read metadata and its inclusive window, returning a path-free warning for invalid input."""
    path = session / "metadata.json"
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("linked metadata")
        meta = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(meta, dict):
            raise ValueError("metadata is not an object")
        start = _integer_ms(meta["created_unix_ms"]) if "created_unix_ms" in meta else -float("inf")
        end = _integer_ms(meta["ended_unix_ms"]) if "ended_unix_ms" in meta else float("inf")
        if start is None or end is None:
            raise ValueError("invalid session timestamp")
        if start > end:
            raise ValueError("session ends before it starts")
    except (OSError, ValueError, TypeError, OverflowError):
        return {}, 0, -1, "metadata.json: invalid session metadata ignored"
    return meta, start, end, None


def _place(path: str, line: float, column: float) -> str:
    """path:line:column as CodeGRITS wrote them (zero-based); a number it left out stays empty."""
    return ":".join([path, *(str(int(n)) if math.isfinite(n) else "" for n in (line, column))])


def codegrits_runs(session: Path) -> list[Path]:
    """The session's CodeGRITS run folders, linked ones left out."""
    raw = session / "codegrits_raw"
    try:
        if not raw.exists() or raw.is_symlink():
            return []
        return sorted(path for path in raw.iterdir() if path.is_dir() and not path.is_symlink())
    except OSError:
        return []


def _xml_or_none(parser, path: Path):
    try:
        if path.is_symlink() or not path.exists():
            return None
        return parser(path)
    except _XML_ERRORS:
        return None


def _codegrits_warnings(session: Path) -> list[str]:
    """Report linked or damaged CodeGRITS XML without exposing absolute paths."""
    raw = session / "codegrits_raw"
    if raw.is_symlink():
        return ["codegrits_raw: linked directory ignored"]
    try:
        if not raw.exists():
            return []
        runs = sorted(path for path in raw.iterdir() if path.is_dir() and not path.is_symlink())
    except OSError:
        return ["codegrits_raw: unreadable directory ignored"]
    warnings = []
    for run in runs:
        for name, parser in (("ide_tracking.xml", parse_ide_tracking), ("eye_tracking.xml", parse_eye_tracking)):
            path = run / name
            if not path.exists():
                continue
            try:
                if path.is_symlink():
                    raise ValueError("linked XML")
                parser(path)
            except _XML_ERRORS:
                warnings.append(f"codegrits_raw/{run.name}/{name}: invalid or linked XML ignored")
    return warnings


def timeline_warnings(session_dir: Path) -> list[str]:
    """Warnings for damaged timeline inputs, without rebuilding or modifying the session.

    The timeline skips the same rows; ``plugin_warnings`` lists these, so stop, recover and ``studytrace timeline``
    report them. ``build_timeline`` does not collect them itself, so this module reads each input once to build the
    timeline and once to report.
    """
    session = Path(session_dir)
    warnings: list[str] = []
    _, _, _, metadata_problem = _session_window(session)
    if metadata_problem:
        warnings.append(metadata_problem)
    _events(session, warnings)
    _foreground(session, warnings)
    _browser_rows(session / "browser" / "events.jsonl", warnings)
    warnings.extend(_codegrits_warnings(session))
    return warnings


# Browser evidence written by StudyGaze (browser/events.jsonl). Keystroke-level input, focus, scroll and periodic
# page-text snapshots stay in that file; the timeline keeps the events an analyst aligns with gaze and IDE activity.
# While Chrome has a tab frozen (Energy Saver) or discarded, its page runs nothing: a chat reply in it is dated when
# the tab runs again, so those marks bound the times to distrust.
TAB_STATES = ("frozen", "unfrozen", "discarded")
BROWSER_KINDS = {
    "nav",
    "click",
    "submit",
    "change",
    "selection",
    "copy",
    "paste",
    "chat",
    "visible",
    "hidden",
    "closed",
    "left",  # the tab's page was replaced by another, which may be one StudyBrowser does not watch (from 0.5.0)
    *TAB_STATES,
}


def _browser_rows(path: Path, warnings: list | None = None) -> list:
    """Timeline rows from StudyGaze's browser trace, with damaged rows explicitly reported."""
    rows = []
    for event in _jsonl(path, warnings, f"{path.parent.name}/{path.name}"):
        kind = event.get("k") or ("gap" if event.get("kind") == "gap" else None)
        if kind not in BROWSER_KINDS and kind != "gap":
            continue
        unix_ms = (
            event.get("t") if isinstance(event.get("t"), (int, float)) else event.get("receivedAt", event.get("at"))
        )
        ms = _integer_ms(unix_ms)
        if ms is None:
            continue
        detail = {"url": event.get("url")}
        if kind == "chat":
            detail.update(role=event.get("role"), site=event.get("site"), text=str(event.get("text", ""))[:300])
            # History already in the conversation, or a later change to a message, is not a new turn.
            if event.get("initial") is True:
                detail["earlier"] = True
            if isinstance(event.get("revision"), int) and event["revision"] > 0:
                detail["revision"] = event["revision"]
        elif kind in ("selection", "copy", "paste"):
            detail["text"] = str(event.get("text", ""))[:300]
        elif kind == "gap":
            detail["reason"] = event.get("reason")
        elif kind in TAB_STATES:
            detail["tab"] = event.get("tabId")
        elif isinstance(event.get("el"), dict):
            detail["label"] = event["el"].get("label")
        if kind in ("change", "submit") and isinstance(event.get("value"), str):
            detail["value"] = event["value"][:300]
        detail = {key: value for key, value in detail.items() if value not in (None, "")}
        rows.append((ms, "browser", kind, json.dumps(detail, ensure_ascii=False), "wall_clock"))
    return rows


def codegrits_offset(session_dir: Path) -> tuple[float, str]:
    """How far CodeGRITS's timestamps are ahead of StudyTrace's (ms), from the measured alignment report, and on what
    basis: ``codegrits_corrected``, ``codegrits_corrected_outside_tolerance``, or ``codegrits_raw_unverified`` (offset 0)
    when there is no usable report."""
    path = Path(session_dir) / "derived" / "alignment_report.json"
    if not path.exists() or path.is_symlink():
        return 0.0, "codegrits_raw_unverified"
    try:
        alignment = json.loads(path.read_text(encoding="utf-8"))
        offset_ms = float(alignment["offset_ms"])
        if not np.isfinite(offset_ms):
            raise ValueError("non-finite offset")
        within_tolerance = alignment["within_tolerance"]
        if not isinstance(within_tolerance, bool):
            raise ValueError("invalid alignment tolerance flag")
    except (OSError, ValueError, KeyError, TypeError, OverflowError, json.JSONDecodeError):
        return 0.0, "codegrits_raw_unverified"
    return offset_ms, "codegrits_corrected" if within_tolerance else "codegrits_corrected_outside_tolerance"


def _recorded_ide(session: Path) -> str:
    try:
        ide = json.loads((session / "metadata.json").read_text(encoding="utf-8")).get("ide")
    except (OSError, ValueError, AttributeError):
        return ""
    return ide if isinstance(ide, str) else ""


def code_gate(
    session_dir: Path,
    ide_bundle_id: str,
    foreground_stale_s: float,
    foreground: list | None = None,
    windows: list | None = None,
):
    """A function from StudyTrace times (unix ms, an array) and, optionally, where the gaze was then (normalised x and
    y on the participant display, arrays) to whether a code location CodeGRITS gave can be trusted. CodeGRITS maps
    gaze into the editor even where another window covers it, so: ``code_location`` while IntelliJ's window was on
    top under the gaze, ``code_location_suppressed`` while another app's window was, by the windows logged on the
    participant display (``windows.jsonl``, from 12-24). Without that log or a position, by the app in front instead:
    ``code_location`` while the IDE was in front on the participant display, ``code_location_suppressed`` while another
    app was or the IDE's window was elsewhere. ``code_location_ungated`` without an IDE id, before the first
    foreground reading, or once the foreground logger has been quiet for ``foreground_stale_s``: a window row, like a
    front-app row, holds only while that logger runs. ``foreground`` and ``windows`` are those logs when already read;
    ``gate.by_window`` says whether any window row could be used, so whether the window rule applied anywhere.
    The IDE is the one the recorder found CodeGRITS in; ``ide_bundle_id`` (config.toml's) counts only where it found
    none, as when CodeGRITS was started by hand."""
    ide_bundle_id = _recorded_ide(Path(session_dir)) or ide_bundle_id
    rows = _foreground(Path(session_dir)) if foreground is None else foreground
    times = np.array([f["unix_ms"] for f in rows], dtype=np.int64)
    ide = np.array([f["bundle_id"] == ide_bundle_id for f in rows], dtype=bool)
    elsewhere = np.array([f.get("on_participant_display") is False for f in rows], dtype=bool)
    can_gate = bool(ide_bundle_id) and times.size > 0
    if windows is None:
        windows = window_logs(Path(session_dir) / "windows.jsonl") if can_gate else []

    def gate(unix_ms, x_norm=None, y_norm=None) -> np.ndarray:
        at = np.asarray(unix_ms, dtype=np.int64)
        kinds = np.full(at.shape, "code_location_ungated", dtype=object)
        if not can_gate:
            return kinds
        i = np.searchsorted(times, at, side="right") - 1
        known = (i >= 0) & (at - times[np.maximum(i, 0)] <= foreground_stale_s * 1000)
        j = i[known]
        kinds[known] = np.where(ide[j] & ~elsewhere[j], "code_location", "code_location_suppressed")
        if windows and x_norm is not None and y_norm is not None:
            under = apps_under(
                windows, zip(at.tolist(), np.asarray(x_norm, float).tolist(), np.asarray(y_norm, float).tolist())
            )
            seen = known & np.array([bool(app) for app, _ in under], dtype=bool)
            on_ide = np.array([bundle == ide_bundle_id for _, bundle in under], dtype=bool)
            kinds[seen] = np.where(on_ide[seen], "code_location", "code_location_suppressed")
        return kinds

    gate.by_window = can_gate and any(row["windows"] is not None for row in windows)
    return gate


def build_timeline(session_dir: Path, ide_bundle_id: str, foreground_stale_s: float) -> pd.DataFrame:
    session = Path(session_dir)
    rows = []
    meta, start, end, _ = _session_window(session)
    offset_ms, time_basis = codegrits_offset(session)
    ready_ms = _integer_ms(meta.get("recorders_ready_unix_ms"))
    if ready_ms is not None and start <= ready_ms <= end:
        rows.append((ready_ms, "event", "RECORDERS_READY", "", "wall_clock"))
    for e in _events(session):
        if start <= e["unix_ms"] <= end:
            rows.append((e["unix_ms"], "event", e["name"], e.get("note", ""), "wall_clock"))
    foreground = _foreground(session)
    for f in foreground:
        if start <= f["unix_ms"] <= end:
            rows.append((f["unix_ms"], "foreground", "app", f"{f['app_name']} ({f['bundle_id']})", "wall_clock"))
    for layout in ide_layouts(session / "ide_layout.jsonl"):  # IntelliJ's editors and tool windows, when they changed
        if start <= layout["unix_ms"] <= end:
            names = "unknown" if layout["areas"] is None else ", ".join(a["name"] for a in layout["areas"])
            rows.append((layout["unix_ms"], "foreground", "ide_layout", names, "wall_clock"))
    for event in read_suggestions(session / "suggestions.jsonl"):  # an inline suggestion shown, accepted or hidden
        if event.get("event") in ("show", "insert", "hide") and start <= event["unix_ms"] <= end:
            detail = event.get("plugin") or event.get("reason") or ""
            rows.append((event["unix_ms"], "foreground", f"suggestion_{event['event']}", detail, "wall_clock"))
    rows.extend(plugin_rows(session, start, end))
    for absence in absences(session / "gaze", until_stop=True):  # a minute or more without eyes: accuracy after it
        detail = json.dumps({"s": absence.get("s")})  # can differ; one running at the stop has no "back"
        ends = [("away", absence["from_unix_ms"])] + (
            [] if absence.get("until_stop") else [("back", absence["to_unix_ms"])]
        )
        for kind, unix_ms in ends:
            if start <= unix_ms <= end:
                rows.append((unix_ms, "gaze", kind, detail, "wall_clock"))
    gate = code_gate(session, ide_bundle_id, foreground_stale_s, foreground)

    for run in codegrits_runs(session):
        ide_file, eye_file = run / "ide_tracking.xml", run / "eye_tracking.xml"
        ide = _xml_or_none(parse_ide_tracking, ide_file)
        if ide is not None:
            for r in ide.events.itertuples(index=False):
                unix_ms = int(round(r.unix_ms - offset_ms))
                if not start <= unix_ms <= end:
                    continue
                detail = " ".join(x for x in (r.id, r.detail, r.path) if x)
                rows.append((unix_ms, "ide", r.kind, detail, time_basis))
        gaze = _xml_or_none(parse_eye_tracking, eye_file)
        if gaze is not None:
            located = gaze[gaze["path"] != ""]
            at = np.round(located["unix_ms"].to_numpy(dtype=float) - offset_ms).astype(np.int64)
            inside = (at >= start) & (at <= end)
            located, at = located[inside], at[inside]
            x = (located["left_x"].to_numpy(dtype=float) + located["right_x"].to_numpy(dtype=float)) / 2
            y = (located["left_y"].to_numpy(dtype=float) + located["right_y"].to_numpy(dtype=float)) / 2
            for r, unix_ms, kind in zip(located.itertuples(index=False), at.tolist(), gate(at, x, y), strict=True):
                rows.append((unix_ms, "codegrits_gaze", kind, _place(r.path, r.line, r.column), time_basis))

    timeline = pd.DataFrame(rows, columns=COLUMNS)
    timeline = timeline.sort_values("unix_ms", kind="stable").reset_index(drop=True)
    derived = session / "derived"
    derived.mkdir(exist_ok=True)
    destination = derived / "timeline.csv"
    fd, temp_name = tempfile.mkstemp(prefix=".timeline.", suffix=".csv.tmp", dir=derived)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            timeline.to_csv(output, index=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, destination)  # derived data: regenerated, may be overwritten
        try:
            dir_fd = os.open(derived, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        temp.unlink(missing_ok=True)
    return timeline
