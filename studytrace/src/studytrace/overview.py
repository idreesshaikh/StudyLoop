"""A recorded session at a glance: which app was in front, where gaze was lost, when the participant typed or asked an
AI, and which AI that was, as one JSON object. It only reads the session folder, and it holds times, counts and the
names of apps, tools, models and trials, never a window title, a page address or anything the participant wrote.

    studytrace session-overview P07 S01 --root recordings
"""

import argparse
import csv
import json
import math
from pathlib import Path

import h5py
import numpy as np

from .ai_use import ai_use
from .chat_areas import CHROMIUM
from .chat_areas import spans as pages
from .gaze_io import _eyes, parts
from .paths import validate_ids
from .replay import load_clock_map
from .timeline import _foreground, _session_window
from .trials import read as trials_of

BINS = 600  # at most this many steps, each a whole number of seconds, so a step always means the same length
STALE_S = 30.0  # as config.toml's foreground_stale_s, for sessions that did not save it


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if not path.is_symlink() else {}
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _apps(
    rows: list[dict], start: float, end: float, stale_ms: float, name: str = "app_name"
) -> dict[str, list[list[float]]]:
    """Each app's spans in front, in ms. A reading holds until the next one, or until it is stale. With no app in front,
    as on an empty Linux desktop, the time belongs to none."""
    spans: dict[str, list[list[float]]] = {}
    for i, row in enumerate(rows):
        until = min(rows[i + 1]["unix_ms"] if i + 1 < len(rows) else math.inf, row["unix_ms"] + stale_ms, end)
        since = max(row["unix_ms"], start)
        if until <= since or not row[name]:
            continue
        mine = spans.setdefault(row[name], [])
        if mine and mine[-1][1] >= since:
            mine[-1][1] = until
        else:
            mine.append([since, until])
    return spans


def _gaze(session: Path, meta: dict, start: float, step_ms: float, bins: int, spans: dict) -> tuple[list, dict]:
    """The share of samples with an eye in each step (None without samples), and each app's share lost in front."""
    h5 = session / "gaze" / "gaze.h5"
    if not h5.is_file() or h5.is_symlink():
        return [], {}
    quality = (meta.get("config") or {}).get("quality") or {}
    clock = load_clock_map(session / "gaze", quality.get("max_drift_ms", 5.0))
    seen, total = np.zeros(bins, dtype=np.int64), np.zeros(bins, dtype=np.int64)
    edges = sorted((since, until, app) for app, mine in spans.items() for since, until in mine)
    since = np.array([edge[0] for edge in edges], dtype=float)
    until = np.array([edge[1] for edge in edges], dtype=float)
    apps = list(spans)
    app_of = np.array([apps.index(edge[2]) for edge in edges], dtype=np.int64)
    in_front, lost = np.zeros(len(apps), dtype=np.int64), np.zeros(len(apps), dtype=np.int64)
    with h5py.File(h5, "r") as f:
        for part in parts(len(f["system_time_stamp"])):
            t = clock.device_us_to_unix_ms(f["system_time_stamp"][part].astype(np.int64))
            valid = _eyes(f, part)[2]
            at = np.floor((t - start) / step_ms).astype(np.int64)
            keep = (at >= 0) & (at < bins)
            total += np.bincount(at[keep], minlength=bins)
            seen += np.bincount(at[keep & valid], minlength=bins)
            if edges:
                row = np.maximum(np.searchsorted(since, t, side="right") - 1, 0)
                mine = (t >= since[row]) & (t < until[row])
                in_front += np.bincount(app_of[row[mine]], minlength=len(apps))
                lost += np.bincount(app_of[row[mine & ~valid]], minlength=len(apps))
    share = [round(float(s) / float(n), 3) if n else None for s, n in zip(seen, total, strict=True)]
    return share, {
        app: round(100 * float(lost[i]) / float(in_front[i]), 1) for i, app in enumerate(apps) if in_front[i]
    }


def _stale_ms(meta: dict) -> float:
    """How long the app in front still counts after its last reading, as the session was set up."""
    quality = (meta.get("config") or {}).get("quality") or {}
    return 1000 * quality.get("foreground_stale_s", STALE_S)


def ai_minutes(session: Path, meta: dict, start: float, end: float) -> float | None:
    """How long an AI chat page was shown while its browser was the app in front. None where the browser or the app in
    front was not recorded."""
    events, rows = Path(session) / "browser" / "events.jsonl", _foreground(Path(session))
    if not rows or not events.is_file():
        return None
    apps = _apps(rows, start, end, _stale_ms(meta), "bundle_id")
    front = sorted(span for app, mine in apps.items() if app.lower().startswith(CHROMIUM) for span in mine)
    shown: list[list[float]] = []  # two chats side by side are one stretch of time
    for chat in sorted((page for page in pages(events) if page["chat"] is not None), key=lambda page: page["start_ms"]):
        if shown and chat["start_ms"] <= shown[-1][1]:
            shown[-1][1] = max(shown[-1][1], chat["end_ms"])
        else:
            shown.append([chat["start_ms"], chat["end_ms"]])
    both = sum(max(0, min(a[1], b[1]) - max(a[0], b[0])) for a in front for b in shown)
    return round(both / 60_000, 2)


def _typing(session: Path) -> list[float]:
    """When the participant typed, from the timeline that stopping a session writes; a session without one has none."""
    times: list[float] = []
    timeline = session / "derived" / "timeline.csv"
    if timeline.is_file() and not timeline.is_symlink():
        with timeline.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                source, kind = row.get("source") or "", row.get("kind") or ""
                if kind == "typing" or (source == "vscode" and "edit" in kind):
                    try:
                        times.append(float(row["unix_ms"]))
                    except (KeyError, TypeError, ValueError):
                        continue
    return times


def _video_start(session: Path, meta: dict, start: float) -> dict:
    """When the screen video's first frame was taken. A finished replay measured it from the sync flash; otherwise the
    session's own start stands in, which is right to within a few seconds."""
    marker = ((_json(session / "derived" / "replay_report.json").get("markers") or {}).get("start")) or {}
    if isinstance(marker.get("unix_ms"), (int, float)) and isinstance(marker.get("video_s"), (int, float)):
        return {"startMs": round(marker["unix_ms"] - 1000 * marker["video_s"] - start), "measured": True}
    return {"startMs": 0, "measured": False}


def overview(session: Path) -> dict | None:
    """None for a session that has not ended: its length is not known yet."""
    session = Path(session)
    meta, start, end, warning = _session_window(session)
    if warning or not math.isfinite(start) or not math.isfinite(end) or end <= start:
        return None
    step_ms = 1000.0 * max(1, math.ceil((end - start) / 1000 / BINS))
    bins = math.ceil((end - start) / step_ms)
    rows = _foreground(session)
    spans = _apps(rows, start, end, _stale_ms(meta))
    share, lost = _gaze(session, meta, start, step_ms, bins, spans)
    ai = ai_use(session, start, end)
    marks = {name: [round(ms - start) for ms in ai.pop(name)] for name in ("prompts", "tools", "accepted")}
    typing = [0] * bins
    for ms in _typing(session):
        if start <= ms <= end:
            typing[min(bins - 1, int((ms - start) // step_ms))] += 1
    apps = [
        {
            "name": name,
            "ms": round(sum(until - since for since, until in mine)),
            "lossPct": lost.get(name),
            "spans": [[round(since - start), round(until - start)] for since, until in mine],
        }
        for name, mine in spans.items()
    ]
    trials: dict[str, list[list[int]]] = {}
    try:
        for name, since, until in trials_of(session, start, end):
            trials.setdefault(name, []).append([round(since - start), round(until - start)])
    except ValueError:
        pass  # measuring the areas says what is wrong with the file
    return {
        "durationMs": round(end - start),
        "stepMs": round(step_ms),
        "video": _video_start(session, meta, start),
        "apps": sorted(apps, key=lambda app: -app["ms"]),
        "trials": [{"name": name, "spans": mine} for name, mine in trials.items()],
        "gaze": share,
        "typing": typing if any(typing) else [],
        **marks,
        "ai": ai,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("participant")
    parser.add_argument("session")
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    args = parser.parse_args()
    validate_ids(args.participant, args.session)
    directory = args.root / args.participant / args.session
    if not directory.is_dir():
        parser.error(f"no session at {directory}")
    from .check_capture import audit

    seen = overview(directory)
    print(json.dumps(seen and {**seen, "problems": audit(directory)[1]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
