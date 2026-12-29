"""Control CodeGRITS through the private local bridge in the JetBrains IDE."""

import json
import os
import pwd
import socket
import stat
import struct
import sys
import time
from contextlib import contextmanager
from pathlib import Path


class CodegritsControlError(RuntimeError):
    """The plugin state could not be checked or changed safely."""


def _socket_path() -> Path:
    return Path("/tmp") / f"studytrace-{pwd.getpwuid(os.getuid()).pw_name}" / "codegrits.sock"


def _request(action: str, *, timeout_s: float = 30.0) -> str:
    """Send one command to the IDE and return the resulting state, ``running`` or ``stopped``."""
    if action not in {"status", "start", "stop"}:
        raise ValueError("invalid bridge command")
    line = _exchange(action, timeout_s)
    if line.startswith("error "):
        raise CodegritsControlError(line[6:])
    if line not in {"ok running", "ok stopped"}:
        raise CodegritsControlError(f"Unexpected StudyTrace bridge response: {line!r}")
    return line.split()[1]


def ide_memory(*, timeout_s: float = 2.0) -> tuple[int, int] | None:
    """IntelliJ's heap in use after its last garbage collection, and its limit, in bytes. None when the bridge cannot
    say (IntelliJ closed, or a bridge older than this command): CodeGRITS keeps a session's gaze in that heap."""
    try:
        parts = _exchange("memory", timeout_s).split()
    except CodegritsControlError:
        return None
    if len(parts) != 4 or parts[:2] != ["ok", "memory"] or not all(p.isdigit() for p in parts[2:]):
        return None
    live, limit = int(parts[2]), int(parts[3])
    return (live, limit) if limit > 0 else None


SOL_LOCAL, LOCAL_PEERPID = 0, 2  # macOS's <sys/un.h>; Python's socket module has no names for them


def _other_end(client) -> int:
    """The process at the other end of a local socket."""
    if sys.platform == "linux":
        return struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
    return client.getsockopt(SOL_LOCAL, LOCAL_PEERPID)


def hosting_ide(*, timeout_s: float = 2.0) -> str:
    """The bundle id of the IDE the bridge runs in (``com.jetbrains.pycharm``), which is the IDE CodeGRITS tracks. ""
    when it can't be told."""
    from .desktop import bundle_id

    try:
        with _bridge(timeout_s) as client:
            pid = _other_end(client)
            _ask(client, "status", 1024)  # a whole request: the bridge logs one that breaks off
        return bundle_id(pid)
    except (CodegritsControlError, NotImplementedError):
        return ""


MAX_LAYOUT_AREAS = 64
# Where areas overlap, the bridge's layer says which is on top; AWT gives no stacking order, so it follows from how
# IntelliJ shows them. Within a layer the smaller area wins.
LAYERS = {
    4: "IntelliJ's active window, when it is a window of its own: a floating or windowed tool window, a detached editor",
    3: "a floating tool window that is not active: it stays above the project window that owns it",
    2: "a sliding tool window, over the docked ones and the editor",
    1: "a docked tool window or an editor in the project window",
    0: "a window of its own that is not active, taken to be behind the project window",
}


def ide_layout(*, timeout_s: float = 0.3) -> dict | None:
    """Where IntelliJ's window, editors and visible tool windows were on the screen, in points, as the bridge's last
    snapshot (at most 0.5 s old) shows them: ``{"taken_ms", "since_ms", "screen", "frame", "areas": [{"name", "box",
    "layer"}]}``, each box ``[x, y, width, height]``. ``since_ms`` is the first snapshot that showed this layout;
    ``layer`` says which area is on top where they overlap (``LAYERS``). None when the bridge cannot say (IntelliJ busy
    or closed, no project, an older bridge)."""
    try:
        line = _exchange("layout", timeout_s, limit=16_384)
    except CodegritsControlError:
        return None
    if not line.startswith("ok layout "):
        return None
    try:
        layout = json.loads(line[len("ok layout ") :])
    except ValueError:
        return None
    return _checked_layout(layout)


SUGGESTION_EVENTS = ("request", "show", "drawn", "change", "switch", "insert", "hide")
MAX_SUGGESTION_BOXES = 4


def suggestion_events(boot_ms: int = 0, stored: int = 0, since_ms: int = 0, *, timeout_s: float = 0.3) -> dict | None:
    """The inline-suggestion events the bridge holds that the caller has not stored, oldest first, as IntelliJ reported
    them, with the times the bridge read them (wall clock, ms): ``{"boot_ms", "evicted_until_ms", "first_seq",
    "last_seq", "rejected", "events"}``. ``stored`` is the number of the last event the caller has stored from the
    bridge that started at ``boot_ms``: the bridge lets those go, and those recorded before ``since_ms`` (the session's
    start: IntelliJ may have stayed open since the last one), and keeps the rest until a later call says they were
    stored, so a reply that never arrives loses nothing. ``boot_ms`` is when the bridge started (a new one: IntelliJ
    restarted, and the events it had are gone). The bridge numbers its events without a gap (``seq``, ``first_seq`` and
    ``last_seq`` of this reply; 0 with none) and, when more than 4,096 wait, lets the oldest go; ``evicted_until_ms`` is
    when the newest let go that way was recorded (0 when none was). Each event is ``{"seq", "unix_ms", "editor",
    "event", ...}``, ``editor`` numbering the editor it came from (each has its own suggestion): ``request`` with
    ``plugin`` (the ID of the plugin whose provider was asked) and ``trigger`` (what asked it: ``DocumentChange``,
    Copilot's ``Cycling`` for its next suggestion, ...), ``show`` with ``plugin``, ``drawn`` with where its text was
    drawn (``boxes`` in screen points, none while it is scrolled out of sight or its editor is not on the screen), the
    bounds of the display it is on (``screen``), the editor's ``line_height`` in points, and its ``chars`` and ``lines``
    (never the text), ``change`` with ``chars_change`` (how much shorter it became) and ``trigger`` (``DocumentChange``
    when the participant typed into it, ``InsertNextWord`` or ``InsertNextLine`` when they took part of it), ``switch``
    (they chose another variant), ``insert`` (accepted with Tab) and ``hide`` with IntelliJ's ``reason`` (``SELECTED``,
    ``TYPED``, ``ESCAPE_PRESSED`` and others). ``rejected`` counts events whose shape was wrong. None when the bridge
    cannot say (IntelliJ closed, or a bridge older than 0.5.0)."""
    try:
        line = _exchange(f"suggestions {int(boot_ms)} {int(stored)} {int(since_ms)}", timeout_s, limit=16_384)
    except CodegritsControlError:
        return None
    if not line.startswith("ok suggestions "):
        return None
    try:
        reply = json.loads(line[len("ok suggestions ") :])
    except ValueError:
        return None
    if not isinstance(reply, dict) or not isinstance(reply.get("events"), list):
        return None
    numbers = [reply.get(key) for key in ("boot_ms", "evicted_until_ms", "first_seq", "last_seq")]
    if not all(_int(n) and n >= 0 for n in numbers) or numbers[0] == 0:
        return None
    if (numbers[2] == 0) != (numbers[3] == 0) or numbers[2] > numbers[3]:
        return None
    if len(reply["events"]) != (numbers[3] - numbers[2] + 1 if numbers[2] else 0):
        return None  # the bridge sends each event between the two, and none outside them
    events = [_checked_suggestion(event) for event in reply["events"]]
    kept = [event for event in events if event is not None]
    return {
        "boot_ms": numbers[0],
        "evicted_until_ms": numbers[1],
        "first_seq": numbers[2],
        "last_seq": numbers[3],
        "rejected": len(events) - len(kept),
        "events": kept,
    }


def _checked_suggestion(event) -> dict | None:
    """One event with only the fields its kind has, names made safe by ``_name``; None when its shape is wrong."""
    if not isinstance(event, dict) or event.get("event") not in SUGGESTION_EVENTS:
        return None
    if not all(_int(event.get(key)) and event[key] > 0 for key in ("seq", "unix_ms", "editor")):
        return None
    kind = event["event"]
    kept = {key: event[key] for key in ("seq", "unix_ms", "editor", "event")}
    if kind in ("request", "show"):
        if not isinstance(event.get("plugin"), str):
            return None
        kept["plugin"] = _name(event["plugin"])
    if kind in ("request", "change"):
        if not _word(event.get("trigger"), allow_empty=True):
            return None
        kept["trigger"] = event["trigger"]
    if kind == "drawn":
        boxes = event.get("boxes")
        counts = [event.get(key) for key in ("line_height", "chars", "lines")]
        if not (isinstance(boxes, list) and len(boxes) <= MAX_SUGGESTION_BOXES and all(_box(b) for b in boxes)):
            return None
        if not all(_int(v) and v >= 0 for v in counts) or counts[0] == 0 or not _box(event.get("screen")):
            return None
        kept.update(boxes=boxes, screen=event["screen"], line_height=counts[0], chars=counts[1], lines=counts[2])
    elif kind == "change":
        if not _int(event.get("chars_change")):
            return None
        kept["chars_change"] = event["chars_change"]
    elif kind == "hide":
        if not _word(event.get("reason")):
            return None
        kept["reason"] = event["reason"].upper()
    return kept


def _word(value, *, allow_empty: bool = False) -> bool:
    """A name from IntelliJ's own code (a hide reason, an event's class): ASCII letters, digits and ``_``, at most 80."""
    if not isinstance(value, str) or len(value) > 80 or (not value and not allow_empty):
        return False
    return value.isascii() and (not value or value.replace("_", "").isalnum())


def _box(value) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 4
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        and value[2] > 0
        and value[3] > 0
    )


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _name(value: str) -> str:
    """An area's name as it can be written as UTF-8 and read on one line: tool window IDs are the IDE's or a plugin's
    own text, so a character that is not printable (a lone surrogate the bridge escaped, a non-breaking space, a
    newline) becomes "?", and a name longer than 200 characters is cut."""
    return "".join(c if c.isprintable() else "?" for c in value[:200])


def _checked_layout(layout) -> dict | None:
    """The bridge's layout with each area's name made safe by ``_name``, or None when its shape is wrong anywhere: a box
    or layer that is not valid comes from a broken or mismatched bridge, and a guess there would place gaze wrongly."""
    if not isinstance(layout, dict):
        return None
    areas = layout.get("areas")
    valid = (
        _int(layout.get("taken_ms"))
        and _int(layout.get("since_ms"))
        and layout["since_ms"] <= layout["taken_ms"]
        and _box(layout.get("screen"))
        and _box(layout.get("frame"))
        and isinstance(areas, list)
        and len(areas) <= MAX_LAYOUT_AREAS
        and all(
            isinstance(a, dict)
            and isinstance(a.get("name"), str)
            and a["name"] != ""
            and _box(a.get("box"))
            and _int(a.get("layer"))
            and a["layer"] in LAYERS
            for a in areas
        )
    )
    if not valid:
        return None
    for area in areas:
        area["name"] = _name(area["name"])
        if "class" in area:  # the Java class that drew a popup, dialog or window (0.5.0): evidence, never required
            if isinstance(area["class"], str) and area["class"]:
                area["class"] = _name(area["class"])
            else:
                del area["class"]
    return layout


@contextmanager
def _bridge(timeout_s: float):
    """A connection to the bridge, over a socket only this user can reach."""
    path = _socket_path()
    try:
        directory = path.parent.lstat()
        endpoint = path.lstat()
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != os.getuid()
            or stat.S_IMODE(directory.st_mode) != 0o700
            or not stat.S_ISSOCK(endpoint.st_mode)
            or endpoint.st_uid != os.getuid()
            or stat.S_IMODE(endpoint.st_mode) != 0o600
        ):
            raise CodegritsControlError("The StudyTrace bridge socket is not private; refusing to connect")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout_s)
            client.connect(str(path))
            yield client
    except (OSError, TimeoutError) as exc:
        raise CodegritsControlError(
            "The StudyTrace bridge in the JetBrains IDE is not responding. Close any open dialog there. If that does not help, "
            "install the StudyTrace bridge plugin, restart the IDE, and open exactly one project. "
            f"Details: {exc}"
        ) from exc


def _ask(client: socket.socket, command: str, limit: int) -> str:
    client.sendall((command + "\n").encode("ascii"))
    response = bytearray()
    while b"\n" not in response and len(response) < limit:
        chunk = client.recv(limit - len(response))
        if not chunk:
            break
        response.extend(chunk)
    return response.decode("utf-8", errors="replace").strip()


def _exchange(command: str, timeout_s: float, *, limit: int = 1024) -> str:
    """One line to the bridge and its one-line answer."""
    with _bridge(timeout_s) as client:
        return _ask(client, command, limit)


def check_ready(cfg) -> None:
    """Check the configured plugin and refuse to take ownership of an existing run."""
    import sys

    from .codegrits_io import check_codegrits_setup, find_plugin_config, read_codegrits_settings

    path = find_plugin_config()
    if path is None:
        raise CodegritsControlError("CodeGRITS configuration not found; configure the plugin in the JetBrains IDE")
    problems = check_codegrits_setup(
        read_codegrits_settings(path), Path(sys.executable).parent, cfg.codegrits.output_root
    )
    if problems:
        raise CodegritsControlError("CodeGRITS configuration: " + "; ".join(problems))
    if _request("status") != "stopped":
        raise CodegritsControlError("CodeGRITS is already tracking; finish that run before starting this session")


def change_tracking(action: str, *, menu=_request, timeout_s=30.0) -> None:
    """Start or stop only from the expected state and confirm the resulting state."""
    if action not in {"start", "stop"}:
        raise ValueError("action must be start or stop")
    wanted = "running" if action == "start" else "stopped"
    previous = "stopped" if action == "start" else "running"
    current = menu("status")
    if action == "stop" and current == "stopped":
        return
    if current != previous:
        raise CodegritsControlError(f"CodeGRITS is already {wanted}; refusing to change another tracking run")
    try:
        menu(action)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if menu("status") == wanted:
                return
            time.sleep(0.5)
        raise CodegritsControlError(f"CodeGRITS did not confirm it is {wanted}")
    except BaseException as exc:
        if action == "start":
            try:
                if menu("status") == "running":
                    menu("stop")
            except Exception as cleanup_exc:
                raise CodegritsControlError(
                    f"CodeGRITS start failed and its state could not be cleaned up ({cleanup_exc}); "
                    "check CodeGRITS in the JetBrains IDE before retrying"
                ) from exc
        raise
