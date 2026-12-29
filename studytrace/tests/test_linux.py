"""linux.py against a real X server with a window manager, as `xvfb-run` gives one."""

import os
import sys
import threading
import time

import pytest

if sys.platform != "linux" or not os.environ.get("DISPLAY"):
    pytest.skip("needs Linux with an X server", allow_module_level=True)

import cv2
from Xlib import X, Xatom
from Xlib.display import Display

from studytrace import desktop
from studytrace.device import list_displays
from studytrace.screen_recorder import main
from studytrace.sync import MARKER_PATTERN, find_markers


@pytest.fixture
def server():
    server = Display()
    yield server
    server.close()


def show(server, name: str, box: tuple, menu: bool = False):
    """A window as an app makes one: it names its class and its process."""
    window = server.screen().root.create_window(*box, 0, X.CopyFromParent, override_redirect=menu, background_pixel=0)
    window.set_wm_class(name.lower(), name)
    window.set_wm_normal_hints(flags=1 << 0, x=box[0], y=box[1])
    window.change_property(server.get_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
    window.map()
    server.sync()
    listed = server.get_atom("_NET_CLIENT_LIST_STACKING")
    for _ in range(100):  # the window manager puts its frame around it, and may only be starting itself
        found = server.screen().root.get_full_property(listed, X.AnyPropertyType)
        if menu or (found and window.id in found.value):
            break
        time.sleep(0.1)
    time.sleep(0.2)
    return window


def pixel(server, x: int, y: int) -> int:
    image = server.screen().root.get_image(x, y, 1, 1, X.ZPixmap, 0xFFFFFF)
    return int.from_bytes(image.data[:3], "little")


def test_the_main_display_is_the_one_that_is_recorded():
    (display,) = list_displays()
    assert display.is_main and display.name
    source, width, height = desktop.capture_input(1)
    assert (width, height) == (display.width_px, display.height_px)
    assert desktop.displays()[0] == (0, 0, width, height) == desktop.displays(display.name)[0]
    assert desktop.displays("another")[0] is None
    with pytest.raises(ValueError, match="No display 2"):
        desktop.capture_input(2)


def test_windows_come_front_to_back_with_their_app(server):
    show(server, "Behind", (100, 100, 300, 200))
    front = show(server, "Front", (200, 150, 300, 200))
    found = desktop.windows()
    assert [window["bundle_id"] for window in found] == ["front", "behind"]
    x, y, width, height = found[0]["box"]
    at = server.screen().root.translate_coords(front, 0, 0)
    assert x <= at.x and y < at.y and x + width >= at.x + 300 and y + height >= at.y + 200  # with its title bar
    assert desktop.frontmost_app(with_pid=True) == ("Front", "front", os.getpid())
    assert desktop.bundle_id(os.getpid()) == "front" and desktop.bundle_id(1) == ""
    show(server, "Menu", (250, 200, 80, 100), menu=True)
    top = desktop.windows()[0]
    assert (top["bundle_id"], top["layer"], top["box"]) == ("menu", 2, [250, 200, 80, 100])


def test_the_flash_is_found_in_the_recording(tmp_path, monkeypatch):
    out, ready = tmp_path / "screen.mov", tmp_path / "ready"
    monkeypatch.setattr(sys, "argv", ["recorder", "--display", "1", "--out", str(out), "--ready", str(ready)])
    handlers = {}
    monkeypatch.setattr(
        "studytrace.screen_recorder.signal.signal", lambda number, stop: handlers.setdefault(number, stop)
    )
    flashed = []

    def session():
        while not ready.exists():
            time.sleep(0.05)
        time.sleep(1)
        flashed.extend(desktop.show_flash_marker(0, MARKER_PATTERN))
        time.sleep(1)
        next(iter(handlers.values()))(0, None)

    thread = threading.Thread(target=session)
    thread.start()
    assert main() == 0
    thread.join()
    assert len(flashed) == len(MARKER_PATTERN)
    video = cv2.VideoCapture(str(out))
    assert (video.get(3), video.get(4)) == desktop.capture_input(1)[1:]
    assert find_markers(out, 1.5)[0] is not None


def test_the_target_lies_over_the_screen_and_takes_no_clicks(server):
    root = server.screen().root
    _, width, height = desktop.capture_input(1)
    seen = []

    def look():
        time.sleep(1)
        seen.append(pixel(server, width // 2 - 200, height // 2))  # the notice
        time.sleep(2.5)
        x, y = round(width * 0.25), round(height * 0.75)
        seen.extend(pixel(server, x + dx, y + dy) for dx, dy in ((0, 0), (0, 8), (7, 7), (14, 14)))
        root.warp_pointer(x, y)
        server.sync()
        seen.append(root.query_pointer().child)

    before = pixel(server, round(width * 0.25) + 14, round(height * 0.75) + 14)
    thread = threading.Thread(target=look)
    thread.start()
    times = desktop.show_targets(0, [(0.25, 0.75)], [2.5])
    thread.join()
    notice, centre, cross, disc, corner, under = seen
    assert notice == 0x262626
    assert (centre, cross, disc, corner) == (0x000000, 0xFFFFFF, 0x000000, before)
    assert under == X.NONE or under.get_wm_class()  # the pointer is over whatever is below the target
    assert 2.4e9 < times[0][1] - times[0][0] < 3e9
