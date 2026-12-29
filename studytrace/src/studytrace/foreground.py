"""Foreground-application log: which app is in front, a few times a second.

Only the app name, bundle id and whether its front window is on the participant (main) display are recorded: the
eye tracker sees gaze only there, so time with the front window elsewhere explains gaze loss. Never window titles,
URLs or any content. Rows
are written when the app changes and as a heartbeat every ``heartbeat_s`` so the log proves it
was alive.

With the StudyTrace bridge in IntelliJ, it also logs where the IDE's window, editors and tool windows were on the
screen (``ide_layout.jsonl``), once a second while the IDE is in front and only when that changes: CodeGRITS calls all
gaze outside the text editor "Out of Text Editor", and the layout tells a terminal, a run console or a chat panel apart,
as Weber et al. (2023, doi:10.1145/3603555.3603571) told Visual Studio's windows apart from its API.
"""

import argparse
import bisect
import contextlib
import json
import math
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .codegrits_control import LAYERS, MAX_LAYOUT_AREAS, _box

STUDYGAZE = ("org.studygaze.desktop", "studygaze")  # as macOS and as Linux know it


def _default_getter(display_name: str = "") -> Callable[[], tuple]:
    """A poll's reading: the front app's name and bundle ID, whether its front window is on the participant display
    (chosen as the recorder chooses it, by ``display_name``), and the windows on that display with its bounds
    (``{"screen", "windows"}``), from one read of the window list. The last two are None when they cannot be read."""

    def get() -> tuple:
        from . import desktop

        name, bundle, pid = desktop.frontmost_app(with_pid=True)
        try:
            participant, others = desktop.displays(display_name)
            found = desktop.windows() if participant else []
        except Exception:  # the app name still counts without the windows
            participant = None
        if participant is None:
            return name, bundle, None, None
        on = None if pid is None else desktop.front_window_on(pid, participant, others, found)
        screen = [int(round(v)) for v in participant]
        return name, bundle, on, {"screen": screen, "windows": desktop.on_display(participant, found)}

    return get


def _where_shown(layout: dict, windows: list[dict], ide: str) -> dict:
    """The layout moved to where the IDE's window is. On Wayland an app isn't told that (``adrift``), and Java takes the
    window for being at the top left of its screen."""
    window = next((w for w in windows if w["bundle_id"] == ide and not w["layer"]), {})
    if not window.get("adrift"):
        return layout
    dx, dy = (at - said for at, said in zip(window["box"][:2], layout["frame"][:2]))

    def moved(box: list) -> list:
        return [box[0] + dx, box[1] + dy, *box[2:]]

    areas = [{**area, "box": moved(area["box"])} for area in layout["areas"]]
    return {**layout, "frame": moved(layout["frame"]), "areas": areas}


def _off_display(row: dict) -> bool:
    """StudyGaze's own window belongs on another display: the researcher's."""
    return row.get("on_participant_display") is False and row.get("bundle_id") not in STUDYGAZE


def currently_off_display(path: Path, now_ms: int, max_age_ms: float) -> bool:
    """Check only the newest complete heartbeat. A stale or unknown location is inconclusive."""
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, stream.seek(0, os.SEEK_END) - 8192))
            lines = stream.read().split(b"\n")
        if len(lines) < 2:
            return False
        row = json.loads(lines[-2])
        return isinstance(row, dict) and _off_display(row) and 0 <= now_ms - row["unix_ms"] <= max_age_ms
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False


def off_display_seconds(path: Path, end_ms: int, max_gap_ms: float) -> float | None:
    """Seconds off the participant display, or ``None`` when the log cannot support a measurement.

    A row holds until the next one, but never longer than ``max_gap_ms``. Empty or missing logs retain the historical
    zero result; malformed-only logs, invalid caps, and invalid end times are unknown rather than a measured zero.
    """
    if type(end_ms) is not int:
        return None
    try:
        valid_gap = math.isfinite(max_gap_ms) and max_gap_ms >= 0
    except (TypeError, ValueError, OverflowError):
        valid_gap = False
    if not valid_gap:
        return None
    try:
        lines = Path(path).read_bytes().splitlines()
    except OSError:
        return 0.0
    if not lines:
        return 0.0
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
            value = row["unix_ms"]
            if type(value) not in (int, float):
                continue
            if type(value) is float and not math.isfinite(value):
                continue
            ms = value if type(value) is int else int(round(value))
            rows.append((ms, _off_display(row)))
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    if not rows:
        return None
    rows.sort(key=lambda row: row[0])
    try:
        total = 0.0
        for (ms, off), (next_ms, _) in zip(rows, rows[1:] + [(end_ms, None)]):
            if off:
                total += min(max(next_ms - ms, 0), max_gap_ms)
        if not math.isfinite(total):
            return None
        return total / 1000.0
    except (OverflowError, ValueError):
        return None


LAYOUT_EVERY_MS = 1000
SUGGESTIONS_RETRY_MS = (
    10_000  # while the bridge does not answer: an older one sends each request to IntelliJ's UI thread
)
FINAL_SUGGESTION_POLLS = 20  # at stop: 20 replies of up to 12,000 characters each, about 2,000 events
LAYOUT_STALE_MS = 2000  # the bridge snapshots every 0.5 s; an older one means IntelliJ's UI thread is busy


class ForegroundLogger:
    def __init__(
        self,
        path: Path,
        poll_hz: float,
        heartbeat_s: float,
        get_frontmost: Callable[[], tuple] | None = None,
        *,
        ide_bundle_id: str = "",
        layout: Callable[[], dict | None] | None = None,
        layout_path: Path | None = None,
        windows_path: Path | None = None,
        suggestions: Callable[[int, int], dict | None] | None = None,
        suggestions_path: Path | None = None,
    ):
        self.path = Path(path)
        if self.path.exists():
            raise FileExistsError(f"{self.path} already exists; refusing to append to an existing log")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._poll_s = 1.0 / poll_hz
        self._heartbeat_ms = heartbeat_s * 1000.0
        self._get = get_frontmost or _default_getter()
        self._last: tuple | None = None
        self._last_write_ms: int | None = None
        self.n_errors = 0
        self._ide = ide_bundle_id if layout and layout_path else ""
        self._layout = layout
        self._layout_path = Path(layout_path) if layout_path else None
        if self._ide:  # created at once, so that an empty file says the bridge never answered (the audit warns)
            try:
                self._layout_path.open("x").close()
            except FileExistsError:
                raise FileExistsError(
                    f"{self._layout_path} already exists; refusing to append to an existing log"
                ) from None
        self._windows_path = Path(windows_path) if windows_path else None
        if self._windows_path:
            try:
                self._windows_path.open("x").close()
            except FileExistsError:
                raise FileExistsError(
                    f"{self._windows_path} already exists; refusing to append to an existing log"
                ) from None
        self._windows_key: str | None = None  # the last windows row written
        self._suggestions = suggestions if suggestions_path else None
        self._suggestions_path = Path(suggestions_path) if suggestions_path else None
        if self._suggestions:
            try:
                self._suggestions_path.open("x").close()
            except FileExistsError:
                raise FileExistsError(
                    f"{self._suggestions_path} already exists; refusing to append to an existing log"
                ) from None
        self._suggestions_polled: int | None = None
        self._listening: bool | None = None  # whether the bridge answered the last time it was asked
        self._boot_ms: int | None = None  # when the bridge that answered started
        self._seq: int | None = None  # the number of the last of its events stored; None before its first reply
        self._started_ms: int | None = None  # the first poll: the bridge's events from before it are not this session's
        self._layout_polled: int | None = None
        self._layout_key: str | None = None  # the last layout written; "" after an unknown row
        # Rows never go back in time, so the file's order is the order of time, and never before the first poll: the
        # bridge dates a layout from the first snapshot that showed it, which can be in an earlier session.
        self._layout_row_ms: int | None = None
        self._ide_since: int | None = None  # when the IDE last came to front

    def poll_once(self, now_ms: int | None = None) -> None:
        now = now_ms if now_ms is not None else time.time_ns() // 1_000_000
        self._started_ms = now if self._started_ms is None else self._started_ms
        every = LAYOUT_EVERY_MS if self._listening else SUGGESTIONS_RETRY_MS
        if self._suggestions and (self._suggestions_polled is None or now - self._suggestions_polled >= every):
            # whatever app is in front: a suggestion can end as IntelliJ leaves the front
            self._suggestions_polled = now
            self._poll_suggestions(now)
        try:
            name, bundle, *rest = self._get()
        except Exception:  # a failed poll is skipped, never fatal
            self.n_errors += 1
            return
        on_display = rest[0] if rest else None
        shown = rest[1] if len(rest) > 1 else None
        if self._windows_path:
            self._log_windows(now, shown)
        current = (name or "", bundle or "", on_display)
        previous, self._layout_row_ms = self._last, now if self._layout_row_ms is None else self._layout_row_ms
        due = self._last_write_ms is not None and now - self._last_write_ms >= self._heartbeat_ms
        if current != self._last or due:
            row = {"unix_ms": now, "app_name": current[0], "bundle_id": current[1]}
            if on_display is not None:
                row["on_participant_display"] = bool(on_display)
            _append(self.path, row)
            self._last, self._last_write_ms = current, now
        if self._ide and current[1] == self._ide:
            if previous is None or previous[1] != self._ide:
                self._ide_since = now
            if self._layout_polled is None or now - self._layout_polled >= LAYOUT_EVERY_MS:
                self._layout_polled = now
                self._poll_layout(now, (shown or {}).get("windows") or [])

    def _log_windows(self, now: int, snapshot: dict | None) -> None:
        """One row whenever the windows on the participant display change, and one ``"windows": null`` row when they
        can no longer be read. A row holds until the next, while the foreground log goes on."""
        if isinstance(snapshot, dict) and isinstance(snapshot.get("windows"), list):
            row = {"unix_ms": now, "screen": snapshot.get("screen"), "windows": snapshot["windows"]}
        else:
            row = {"unix_ms": now, "windows": None}
        try:
            key = json.dumps([row.get("screen"), row["windows"]])
            if key == self._windows_key:
                return
            _append(self._windows_path, row)
        except (OSError, ValueError, TypeError):  # secondary, as the layout is
            self.n_errors += 1
            return
        self._windows_key = key

    def _poll_layout(self, now: int, windows: list[dict]) -> None:
        """One layout row when it changed, or one ``"areas": null`` row when it can no longer be known."""
        try:
            layout = self._layout()
        except Exception:  # like a failed foreground poll: skipped, never fatal
            layout = None
        if layout is not None and layout["taken_ms"] < self._ide_since and now - self._ide_since <= LAYOUT_STALE_MS:
            return  # taken before the IDE came to front, when none of its windows was active: wait for the next
        if layout is not None and now - layout["taken_ms"] > LAYOUT_STALE_MS:
            layout = None
        if layout is None:
            if self._layout_key:
                self._write_layout({"unix_ms": now, "areas": None}, "")
            return
        layout = _where_shown(layout, windows, self._ide)
        key = json.dumps([layout["screen"], layout["frame"], layout["areas"]])
        if key != self._layout_key:  # dated from the first snapshot that showed it, never before the last row
            row = {"unix_ms": layout["since_ms"], "screen": layout["screen"], "frame": layout["frame"]}
            self._write_layout({**row, "areas": layout["areas"]}, key)

    def _write_layout(self, row: dict, key: str) -> None:
        row["unix_ms"] = max(row["unix_ms"], self._layout_row_ms)
        try:
            _append(self._layout_path, row)
        except (OSError, ValueError):  # the layout is secondary: the foreground log must go on
            self.n_errors += 1
            return
        self._layout_row_ms, self._layout_key = row["unix_ms"], key

    def _poll_suggestions(self, now: int) -> bool:
        """The bridge's inline-suggestion events not yet stored, one row each as it gave them, never from before this
        logger started (the bridge lets those go when asked); True when it gave any. The bridge keeps them until the
        next request says they were stored, so a reply that never arrives, or rows that could not be written, lose
        nothing: what this logger knows changes only once they are. Also a ``listening`` row whenever the bridge starts
        or stops answering (an older bridge never does), a ``restarted`` row when another bridge answers (IntelliJ
        restarted, and the events the last one had are gone), and before the events a ``dropped`` row when the bridge
        let go of some of this session's events unstored (more than it keeps waited): their number, or null when it is
        not known (before the bridge first answered this logger), and a ``rejected`` row counting those of the wrong
        shape."""
        try:
            reply = self._suggestions(self._boot_ms or 0, self._seq or 0, self._started_ms)
        except Exception:  # like a failed layout poll: never fatal
            reply = None
        listening, boot_ms, seq = reply is not None, self._boot_ms, self._seq
        rows: list[dict] = []
        if listening != self._listening:
            rows.append({"unix_ms": now, "listening": listening})
        if reply is not None:
            if reply["boot_ms"] != boot_ms:
                if boot_ms is not None:
                    rows.append({"unix_ms": now, "restarted": True})
                boot_ms, seq = reply["boot_ms"], None
            events = reply["events"]  # none from before the session: the bridge let those go
            at = min([now] + [e["unix_ms"] for e in events])  # what was lost came before what was kept
            # Evicted oldest first: when the newest evicted came before the session, none of its events were.
            if reply["first_seq"] and reply["evicted_until_ms"] >= self._started_ms:
                if seq is None:
                    rows.append({"unix_ms": at, "dropped": None})  # some of this session's, before the first reply
                elif reply["first_seq"] > seq + 1:
                    rows.append({"unix_ms": at, "dropped": reply["first_seq"] - seq - 1})
            if reply["rejected"]:
                rows.append({"unix_ms": at, "rejected": reply["rejected"]})
            rows += events
            seq = reply["last_seq"] or seq
        try:
            _append_rows(self._suggestions_path, rows)
        except (OSError, ValueError):  # secondary, as the layout is; the bridge keeps what was not stored
            self.n_errors += 1
            return False
        self._listening, self._boot_ms, self._seq = listening, boot_ms, seq
        return reply is not None and bool(reply["last_seq"])

    def run(self, stop_event: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        while not stop_event.is_set():
            self.poll_once()
            sleep(self._poll_s)
        if self._suggestions:  # the last events, which the next session would not take: until none are left
            for _ in range(FINAL_SUGGESTION_POLLS):
                if not self._poll_suggestions(time.time_ns() // 1_000_000):
                    break
            else:  # the last reply still had events, so some may be left behind: how many is not known
                try:
                    _append_rows(self._suggestions_path, [{"unix_ms": time.time_ns() // 1_000_000, "dropped": None}])
                except (OSError, ValueError):
                    self.n_errors += 1


def ide_layouts(path: Path) -> list[dict]:
    """``ide_layout.jsonl``'s rows, oldest first: a layout (``unix_ms``, ``screen``, ``frame``, ``areas``), or
    ``"areas": None`` from when it could not be known, as from a row with a time but no usable layout. Rows without a
    time are left out; a linked file is not read."""
    if path.is_symlink() or not path.is_file():
        return []
    kept = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("unix_ms"), int) or isinstance(row["unix_ms"], bool):
                continue
            areas = row.get("areas")
            if (
                areas is not None
                and _box(row.get("screen"))
                and _box(row.get("frame"))
                and isinstance(areas, list)
                and len(areas) <= MAX_LAYOUT_AREAS
                and all(
                    isinstance(a, dict)
                    and isinstance(a.get("name"), str)
                    and _box(a.get("box"))
                    and a.get("layer") in LAYERS
                    and not isinstance(a["layer"], bool)
                    for a in areas
                )
            ):
                kept.append({key: row[key] for key in ("unix_ms", "screen", "frame", "areas")})
            else:  # so the layout before it does not hold on
                kept.append({"unix_ms": row["unix_ms"], "areas": None})
    return sorted(kept, key=lambda row: row["unix_ms"])  # stable: rows of one time keep the file's order


def _inside(box: list, x: float, y: float) -> bool:
    return box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


def ide_areas(layouts: list[dict], points) -> list[str]:
    """The IDE area under each gaze point ``(unix_ms, x_norm, y_norm)`` on the display the IDE's window is on, from
    the layout in force then: the top area by ``LAYERS`` (``tool:<id>`` or ``editor``), else ``ide`` for the rest of
    the project window (toolbar, tabs, status bar), else a window of its own behind it, else ``outside``; "" when the
    layout is unknown."""
    times = [row["unix_ms"] for row in layouts]
    found = []
    for unix_ms, x_norm, y_norm in points:
        i = bisect.bisect_right(times, unix_ms) - 1
        if i < 0 or layouts[i]["areas"] is None or not (math.isfinite(x_norm) and math.isfinite(y_norm)):
            found.append("")
            continue
        layout = layouts[i]
        sx, sy, sw, sh = layout["screen"]
        x, y = sx + x_norm * sw, sy + y_norm * sh
        under = [a for a in layout["areas"] if _inside(a["box"], x, y)]

        def top(layer: int, under=under) -> str | None:
            on = [a for a in under if a["layer"] == layer]
            return min(on, key=lambda a: a["box"][2] * a["box"][3])["name"] if on else None

        in_frame = "ide" if _inside(layout["frame"], x, y) else None
        found.append(top(4) or top(3) or top(2) or top(1) or in_frame or top(0) or "outside")
    return found


NO_WINDOW = "(no window)"  # gaze on the desktop, the menu bar or the Dock


def window_logs(path: Path) -> list[dict]:
    """``windows.jsonl``'s rows, oldest first: the participant display's bounds and the windows on it front to back
    (``unix_ms``, ``screen``, ``windows``: ``{"app", "bundle_id", "box"}``, and ``layer`` from 12-24 14:30), or
    ``"windows": None`` from when they could
    not be read, as from a row with a time but no usable windows. Rows without a time are left out; a linked file is
    not read."""
    if path.is_symlink() or not path.is_file():
        return []
    kept = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("unix_ms"), int) or isinstance(row["unix_ms"], bool):
                continue
            found = row.get("windows")
            if (
                found is not None
                and _box(row.get("screen"))
                and isinstance(found, list)
                and all(isinstance(w, dict) and isinstance(w.get("app"), str) and _box(w.get("box")) for w in found)
            ):
                kept.append({"unix_ms": row["unix_ms"], "screen": row["screen"], "windows": found})
            else:  # so the windows before it do not hold on
                kept.append({"unix_ms": row["unix_ms"], "windows": None})
    return sorted(kept, key=lambda row: row["unix_ms"])


def apps_under(logs: list[dict], points) -> list[tuple[str, str]]:
    """The app (name, bundle ID) whose window was on top under each gaze point ``(unix_ms, x_norm, y_norm)`` on the
    participant display, by the windows logged then; ``(NO_WINDOW, "")`` where none was, ``("", "")`` when the windows
    are not known."""
    times = [row["unix_ms"] for row in logs]
    found = []
    for unix_ms, x_norm, y_norm in points:
        i = bisect.bisect_right(times, unix_ms) - 1
        if i < 0 or logs[i]["windows"] is None or not (math.isfinite(x_norm) and math.isfinite(y_norm)):
            found.append(("", ""))
            continue
        sx, sy, sw, sh = logs[i]["screen"]
        x, y = sx + x_norm * sw, sy + y_norm * sh
        top = next((w for w in logs[i]["windows"] if _inside(w["box"], x, y)), None)
        found.append((NO_WINDOW, "") if top is None else (top["app"], str(top.get("bundle_id") or "")))
    return found


def switches(names) -> dict:
    """How often attention moved from one area to another between consecutive fixations, as ``"a > b"`` counts, most
    first: Sharafi et al. (2015) count "a switch ... whenever the participant's focus of attention changes between any
    AOIs". A fixation whose area is not known ("") breaks the sequence, so no switch is counted across it. Fixations
    are consecutive however far apart they are: across a stretch of lost gaze, where the eyes may have visited other
    areas between the two, the count is a lower bound."""
    counts: dict[str, int] = {}
    for a, b in zip(names, names[1:]):
        if a and b and a != b:
            counts[f"{a} > {b}"] = counts.get(f"{a} > {b}", 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _append(path: Path, row: dict) -> None:
    _append_rows(path, [row])


def _append_rows(path: Path, rows: list[dict]) -> None:
    """The rows at the end of the file, on the disk before this returns (one write and one sync for all), or none of
    them: a write that fails part way (the disk full) is cut off again, so that the rows written again later are
    neither doubled nor glued to half a line."""
    if not rows:
        return
    data = memoryview("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8"))
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
    try:
        size = os.fstat(fd).st_size
        try:
            while data:
                data = data[os.write(fd, data) :]
            os.fsync(fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.ftruncate(fd, size)
            raise
    finally:
        os.close(fd)


def main(argv=None) -> int:
    """``python -m studytrace.foreground --out PATH --poll-hz N --heartbeat-s N``: poll on the MAIN thread while
    pumping the run loop, because the OS only reports activation changes to a run loop that is actually running."""
    ap = argparse.ArgumentParser(description="Log the frontmost application until SIGINT/SIGTERM.")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--poll-hz", required=True, type=float)
    ap.add_argument("--heartbeat-s", required=True, type=float)
    ap.add_argument("--ide-bundle", default="", help="the IDE whose layout the StudyTrace bridge reports")
    ap.add_argument("--ide-layout", type=Path, help="where to log that layout")
    ap.add_argument("--display-name", default="", help="part of the participant display's name; empty: the main one")
    ap.add_argument("--windows", type=Path, help="where to log the windows on the participant display")
    ap.add_argument(
        "--suggestions", type=Path, help="where to log the IDE's inline-suggestion events (with --ide-bundle)"
    )
    args = ap.parse_args(argv)
    from . import desktop
    from .codegrits_control import ide_layout, suggestion_events

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    ForegroundLogger(
        args.out,
        args.poll_hz,
        args.heartbeat_s,
        _default_getter(args.display_name),
        ide_bundle_id=args.ide_bundle,
        layout=ide_layout if args.ide_bundle and args.ide_layout else None,
        layout_path=args.ide_layout,
        windows_path=args.windows,
        suggestions=suggestion_events,  # asked only with a file to log to
        suggestions_path=args.suggestions if args.ide_bundle else None,
    ).run(stop, sleep=desktop.pump)
    return 0


if __name__ == "__main__":
    sys.exit(main())
