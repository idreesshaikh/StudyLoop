"""What desktop.py asks of Linux, answered by the X server. This is the only module that imports Xlib.

On Wayland the X server that runs there for older apps still answers for the displays and what is shown over them.
wayland.py has the rest: the others' windows and the video of the screen."""

import contextlib
import os
import time
from functools import cache
from pathlib import Path

CAPTURE = "x11grab"  # FFmpeg's name for what records the screen
NOTICE_S = 2.5
TARGET_PX, TARGET_INNER_PX = 30, 5  # Titta's validation target, in pixels (its TARGET_SIZE and a sixth)
# Windows that are part of the desktop, or that only point at something.
NOT_APPS = ("DESKTOP", "DOCK", "SPLASH", "TOOLTIP", "NOTIFICATION", "DND")


@cache
def _server():
    from Xlib.display import Display

    return Display()


def _wayland():
    """wayland.py when this computer is logged in with Wayland, else None."""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        from . import wayland

        return wayland
    return None


def screen_problem() -> str | None:
    """Why the screen can't be recorded and what to do about it, None when it can. May ask for the permission."""
    from Xlib.error import DisplayError

    try:
        _server()
        return wayland.problem() if (wayland := _wayland()) else None
    except DisplayError:
        return "No screen was found. Record on the computer itself, not over the network."


def _values(window, name: str) -> list:
    """A property's values, [] when the window doesn't have it."""
    from Xlib import X

    found = window.get_full_property(_server().get_atom(name), X.AnyPropertyType)
    return [] if found is None else list(found.value)


def _value(window, name: str, default: int = 0) -> int:
    return int(next(iter(_values(window, name)), default))


def _monitor_name(output: int) -> str:
    """What the monitor calls itself in its EDID, else the connector it is on, such as DP-1."""
    from Xlib import Xatom

    server = _server()
    edid = server.xrandr_get_output_property(output, server.get_atom("EDID"), Xatom.INTEGER, 0, 32)
    block = bytes(value & 255 for value in edid.value)
    for start in (54, 72, 90, 108):
        if block[start : start + 4] == b"\0\0\0\xfc":
            return block[start + 5 : start + 18].split(b"\n")[0].decode("latin-1").strip()
    root = server.screen().root
    resources = root.xrandr_get_screen_resources_current()
    return str(server.xrandr_get_output_info(output, resources.config_timestamp).name)


def _monitors() -> list[dict]:
    server = _server()
    found = []
    for m in server.screen().root.xrandr_get_monitors().monitors:
        connector = server.get_atom_name(m.name)
        found.append(
            {
                "name": next((_monitor_name(output) for output in m.crtcs), "") or connector,
                "connector": connector,
                "box": (m.x, m.y, m.width_in_pixels, m.height_in_pixels),
                "main": bool(m.primary),
                "mm": (float(m.width_in_millimeters), float(m.height_in_millimeters)),
            }
        )
    names = [m["name"] for m in found]
    for m in found:  # two of the same model
        if names.count(m["name"]) > 1:
            m["name"] += f" ({m['connector']})"
    if found and not any(m["main"] for m in found):
        found[0]["main"] = True
    return found


def screens() -> list:
    """One dict per display: name, width_px/height_px, scale, is_main, physical_mm. An X server has only pixels."""
    return [
        {
            "name": m["name"],
            "width_px": m["box"][2],
            "height_px": m["box"][3],
            "scale": 1.0,
            "is_main": m["main"],
            "physical_mm": m["mm"] if min(m["mm"]) > 0 else None,
        }
        for m in _monitors()
    ]


def displays(display_name: str = "") -> tuple[tuple | None, list]:
    """The participant display's bounds ``(x, y, width, height)`` in pixels, and the other displays', chosen as
    ``device.participant_display`` chooses it. None for it when it is not connected or the name fits more than one."""
    needle = display_name.lower()
    found, others = [], []
    monitors = sorted(_monitors(), key=lambda m: m["box"][:2])
    boxes = [m["box"] for m in monitors]
    if wayland := _wayland():  # its own bounds, as those of the windows; with scaling the X server has others
        boxes = sorted(tuple(screen["box"]) for screen in wayland.desktop()["screens"])
    for m, box in zip(monitors, boxes, strict=True):
        chosen = needle in m["name"].lower() if needle else m["main"]
        (found if chosen else others).append(box)
    return (found[0], others) if len(found) == 1 else (None, others + found)


@cache
def _names() -> dict[str, str]:
    """The installed apps' names, by the class of their windows."""
    data = [
        os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share",
        "/var/lib/flatpak/exports/share",
        "/var/lib/snapd/desktop",
    ]
    data += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    found: dict[str, str] = {}
    for file in (file for folder in data for file in Path(folder).glob("applications/*.desktop")):
        entry: dict[str, str] = {}
        for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            entry.setdefault(key.strip(), value.strip())  # the first group is the app, the others its actions
        for key in (file.stem, entry.get("StartupWMClass", "")):
            if key and entry.get("Name"):
                found.setdefault(key.lower(), entry["Name"])
    return found


def _app(pid: int, name: str) -> dict:
    """The app a window belongs to, as ``{"pid", "app", "bundle_id"}``. Linux knows apps by the class of their windows,
    such as ``google-chrome``."""
    return {"pid": pid, "app": _names().get(name.lower(), name), "bundle_id": name.lower()}


def _owner(window) -> dict:
    names = window.get_wm_class() or ("", "")
    return _app(_value(window, "_NET_WM_PID", -1), names[1] or names[0])


def _window(number: int):
    return _server().create_resource_object("window", number)


def frontmost_app(with_pid: bool = False) -> tuple:
    """(app name, window class) of the app with the keyboard, and its process ID with ``with_pid`` (None when there is
    none)."""
    from Xlib.error import XError

    if wayland := _wayland():
        app = next((_app(w["pid"], w["class"]) for w in wayland.desktop()["windows"] if w["front"]), None)
    else:
        number = _value(_server().screen().root, "_NET_ACTIVE_WINDOW")
        try:
            app = _owner(_window(number)) if number else None
        except XError:  # it closed meanwhile
            app = None
    found = ("", "") if app is None else (app["app"], app["bundle_id"])
    return (*found, None if app is None else app["pid"]) if with_pid else found


def bundle_id(pid: int) -> str:
    """The class of the windows of a process, "" when it has none."""
    return next((window["bundle_id"] for window in windows() if window["pid"] == pid), "")


def windows() -> list[dict]:
    """The apps' windows on screen, front to back: ``{"pid", "app", "bundle_id", "layer", "box"}``, ``box`` as
    ``[x, y, width, height]`` in pixels with the title bar and without the shadow. Open menus come first, then the
    windows; ``layer`` is 0 for an ordinary window. Panels, the desktop and hidden windows are left out. ``adrift`` marks
    a window whose app isn't told where on the screen it is (Wayland), and so takes its top left for the screen's. Reads
    only owners and bounds, never titles or contents."""
    from Xlib import X
    from Xlib.error import XError

    if wayland := _wayland():
        return [
            {
                **_app(w["pid"], w["class"]),
                "layer": w["layer"],
                "box": w["box"],
                **({"adrift": True} if w["wayland"] else {}),
            }
            for w in wayland.desktop()["windows"]
        ]
    server = _server()
    root = server.screen().root
    workspace, everywhere = _value(root, "_NET_CURRENT_DESKTOP"), 0xFFFFFFFF
    menus = [(window, True) for window in reversed(root.query_tree().children)]
    managed = [(_window(number), False) for number in reversed(_values(root, "_NET_CLIENT_LIST_STACKING"))]
    found = []
    for window, menu in menus + managed:  # both front to back
        try:
            shown = window.get_attributes()
            if shown.map_state != X.IsViewable or bool(shown.override_redirect) != menu or not window.get_wm_class():
                continue
            kinds = [server.get_atom_name(kind) for kind in _values(window, "_NET_WM_WINDOW_TYPE")]
            if any(kind == f"_NET_WM_WINDOW_TYPE_{name}" for kind in kinds for name in NOT_APPS):
                continue
            if _value(window, "_NET_WM_DESKTOP", workspace) not in (workspace, everywhere):
                continue
            states = [server.get_atom_name(state) for state in _values(window, "_NET_WM_STATE")]
            size, corner = window.get_geometry(), root.translate_coords(window, 0, 0)
            left, right, top, bottom = _values(window, "_NET_FRAME_EXTENTS")[:4] or (0, 0, 0, 0)
            shadow = _values(window, "_GTK_FRAME_EXTENTS")[:4] or (0, 0, 0, 0)
            left, right, top, bottom = left - shadow[0], right - shadow[1], top - shadow[2], bottom - shadow[3]
            box = [corner.x - left, corner.y - top, size.width + left + right, size.height + top + bottom]
            if min(box[2:]) > 0 and "_NET_WM_STATE_HIDDEN" not in states:
                layer = 2 if menu else int("_NET_WM_STATE_ABOVE" in states)
                found.append({**_owner(window), "layer": layer, "box": box})
        except XError:  # it closed meanwhile
            continue
    return found


pump = time.sleep


def _overlay(box: tuple, **attributes):
    """A window of our own above the others that takes neither clicks nor the keyboard."""
    from Xlib import X
    from Xlib.ext import shape

    window = _server().screen().root.create_window(*box, 0, X.CopyFromParent, override_redirect=True, **attributes)
    window.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, [])
    return window


@contextlib.contextmanager
def cover(display_index: int):
    """A window over the whole display. Gives what fills it with "white" or "black"; the first colour shows it."""
    server = _server()
    colors = {"white": server.screen().white_pixel, "black": server.screen().black_pixel}
    window = _overlay(_monitors()[display_index]["box"], background_pixel=colors["black"])

    def fill(color: str) -> None:
        window.change_attributes(background_pixel=colors[color])
        window.map()
        window.raise_window()
        window.clear_area()
        server.sync()

    if _wayland():  # which shows a new window up to 70 ms late: it opens before the flash
        fill("black")
        pump(0.2)
    try:
        yield fill
    finally:
        window.destroy()
        server.sync()


def _notice(x: float, y: float):
    """A dark label around (x, y) that says what is coming. A participant in the middle of their work otherwise misses
    the first targets."""
    import cv2
    from Xlib import X

    server = _server()
    picture = cv2.cvtColor(cv2.imread(str(Path(__file__).with_name("notice.png"))), cv2.COLOR_BGR2BGRA)
    height, width = picture.shape[:2]
    image = server.screen().root.create_pixmap(width, height, server.screen().root_depth)
    pen = image.create_gc()
    for row in range(height):  # one request can't hold the whole picture
        image.put_image(pen, 0, row, width, 1, X.ZPixmap, server.screen().root_depth, 0, picture[row].tobytes())
    return _overlay((round(x - width / 2), round(y - height / 2), width, height), background_pixmap=image)


@contextlib.contextmanager
def target(display_index: int):
    """The participant is told what is coming for ``NOTICE_S``. Then gives what puts Titta's validation target, a black
    disc crossed by a white cross with a black dot at the centre, at a display-area position ((0, 0) the top left)."""
    from Xlib import X
    from Xlib.ext import shape

    server = _server()
    root, white, black = server.screen().root, server.screen().white_pixel, server.screen().black_pixel
    left, top, width, height = _monitors()[display_index]["box"]
    outer, inner, middle = TARGET_PX, TARGET_INNER_PX, (TARGET_PX - TARGET_INNER_PX) // 2

    image = root.create_pixmap(outer, outer, server.screen().root_depth)
    pen = image.create_gc(foreground=black)
    image.fill_rectangle(pen, 0, 0, outer, outer)
    pen.change(foreground=white)
    image.poly_fill_rectangle(pen, [(middle, 0, inner, outer), (0, middle, outer, inner)])
    pen.change(foreground=black)
    image.fill_arc(pen, middle, middle, inner, inner, 0, 360 * 64)
    disc = root.create_pixmap(outer, outer, 1)
    pen = disc.create_gc(foreground=0)
    disc.fill_rectangle(pen, 0, 0, outer, outer)
    pen.change(foreground=1)
    disc.fill_arc(pen, 0, 0, outer, outer, 0, 360 * 64)
    dot = _overlay((0, 0, outer, outer), background_pixmap=image)
    dot.shape_mask(shape.SO.Set, shape.SK.Bounding, 0, 0, disc)

    def place(x: float, y: float) -> None:
        dot.configure(x=round(left + x * width - outer / 2), y=round(top + y * height - outer / 2), stack_mode=X.Above)
        dot.map()
        server.sync()

    notice = _notice(left + width / 2, top + height / 2)
    try:
        notice.map()
        notice.raise_window()
        server.sync()
        pump(NOTICE_S)
        notice.unmap()
        yield place
    finally:
        notice.destroy()
        dot.destroy()
        server.sync()


def capture_input(display: int) -> tuple[list[str], int, int]:
    """FFmpeg's input for a display, counted from one as in ``screens``, and its size in pixels."""
    if problem := screen_problem():
        raise RuntimeError(problem)
    monitors = _monitors()
    if not 1 <= display <= len(monitors):
        raise ValueError(f"No display {display} connected")
    x, y, width, height = monitors[display - 1]["box"]
    if wayland := _wayland():
        pictures = ["-f", "rawvideo", "-pixel_format", "bgr0", "-video_size", f"{width}x{height}", "-framerate", "30"]
        return [*pictures, "-i", f"pipe:{wayland.video(width, height)}"], width, height
    source = f"{_server().get_display_name()}+{x},{y}"
    size = ["-framerate", "30", "-video_size", f"{width}x{height}"]
    return ["-f", CAPTURE, "-draw_mouse", "1", *size, "-i", source], width, height


def keep_awake(pid: int) -> list[str]:
    """The command that keeps the computer from sleeping until a process ends."""
    waiting = ["tail", f"--pid={pid}", "-f", "/dev/null"]
    return ["systemd-inhibit", "--what=idle:sleep", "--who=StudyTrace", "--why=Recording a session", *waiting]
