"""linux.py on a real desktop: an X server with a window manager, as `xvfb-run` gives one, or GNOME on Wayland, as
on_gnome.sh does."""

import os
import signal
import sys
import threading
import time

import pytest

if sys.platform != "linux" or not os.environ.get("DISPLAY"):
    pytest.skip("needs Linux with a desktop", allow_module_level=True)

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


@pytest.fixture
def record(tmp_path, monkeypatch):
    """Records the screen while something happens, and gives the video's file."""

    def recording(during, name="screen"):
        out, ready = tmp_path / name / "screen.mov", tmp_path / f"{name}.ready"
        out.parent.mkdir()
        main_one = str(main_display()[0] + 1)
        command = ["recorder", "--display", main_one, "--quality", "native", "--out", str(out), "--ready", str(ready)]
        monkeypatch.setattr(sys, "argv", command)
        handlers = {}
        monkeypatch.setattr("studytrace.screen_recorder.signal.signal", handlers.setdefault)

        def session():
            while not ready.exists():
                time.sleep(0.05)
            try:
                during()
            finally:
                handlers[signal.SIGTERM](0, None)

        thread = threading.Thread(target=session)
        thread.start()
        assert main() == 0
        thread.join()
        return out

    return recording


def main_display() -> tuple:
    """The number of the main display among all, the display, and its pixels per unit of the windows' bounds, which is
    more than 1 where GNOME enlarges everything."""
    index, display = next((i, display) for i, display in enumerate(list_displays()) if display.is_main)
    return index, display, display.width_px / desktop.displays()[0][2]


def test_the_main_display_is_the_one_that_is_recorded():
    _, display, scale = main_display()
    whole = (0, 0, display.width_px / scale, display.height_px / scale)
    assert display.name and desktop.displays()[0] == whole == desktop.displays(display.name)[0]
    assert len(desktop.displays()[1]) == len(list_displays()) - 1
    assert desktop.displays("another")[0] is None
    with pytest.raises(ValueError, match="No display 9"):
        desktop.capture_input(9)


def test_windows_come_front_to_back_with_their_app(server):
    show(server, "Behind", (100, 100, 300, 200))
    front = show(server, "Front", (200, 150, 300, 200))
    found = desktop.windows()
    assert [window["bundle_id"] for window in found] == ["front", "behind"]
    scale = main_display()[2]
    x, y, width, height = (side * scale for side in found[0]["box"])
    at = server.screen().root.translate_coords(front, 0, 0)
    assert x <= at.x and y < at.y and x + width >= at.x + 300 and y + height >= at.y + 200  # with its title bar
    for _ in range(20):
        if desktop.frontmost_app()[0]:
            break
        time.sleep(0.1)
    assert desktop.frontmost_app(with_pid=True) == ("Front", "front", os.getpid())
    assert desktop.bundle_id(os.getpid()) == "front" and desktop.bundle_id(1) == ""
    show(server, "Menu", (250, 200, 80, 100), menu=True)
    top = desktop.windows()[0]
    assert (top["bundle_id"], top["layer"], top["box"]) == ("menu", 2, [side / scale for side in (250, 200, 80, 100)])


def test_both_flashes_are_found_in_the_recording_as_far_apart_as_they_were(record):
    index, display, _ = main_display()
    flashed = []

    def session():
        time.sleep(1)
        flashed.append(desktop.show_flash_marker(index, MARKER_PATTERN))
        time.sleep(3)  # nothing moves
        flashed.append(desktop.show_flash_marker(index, MARKER_PATTERN))
        time.sleep(1)

    out = record(session)
    assert [len(times) for times in flashed] == [len(MARKER_PATTERN)] * 2
    video = cv2.VideoCapture(str(out))
    assert (video.get(3), video.get(4)) == (display.width_px, display.height_px)
    first, second = (found.video_s for found in find_markers(out, 60)[0])
    assert second - first == pytest.approx((flashed[1][0] - flashed[0][0]) / 1e9, abs=0.05)


def test_the_target_lies_over_the_screen_and_takes_no_clicks(server, record):
    root, under, times = server.screen().root, [], []
    index, display, _ = main_display()
    x, y = round(display.width_px * 0.25), round(display.height_px * 0.75)

    def look():
        time.sleep(desktop.system.NOTICE_S + 1)
        root.warp_pointer(x, y)
        server.sync()
        under.append(root.query_pointer().child)

    def session():
        time.sleep(0.5)
        thread = threading.Thread(target=look)
        thread.start()
        times.extend(desktop.show_targets(index, [(0.25, 0.75)], [2.5]))
        thread.join()

    video = cv2.VideoCapture(str(record(session)))

    def grey(at_s: float, *points):
        video.set(cv2.CAP_PROP_POS_MSEC, at_s * 1000)
        picture = video.read()[1]
        return [int(picture[py, px].mean()) for px, py in points]

    seconds = video.get(cv2.CAP_PROP_FRAME_COUNT) / video.get(cv2.CAP_PROP_FPS)
    (before,) = grey(0.1, (x + 14, y + 14))
    (notice,) = grey(seconds - 3.8, (display.width_px // 2 - 200, display.height_px // 2))
    # Before the pointer is on it
    cross, disc, corner = grey(seconds - 2.2, (x, y + 8), (x + 7, y + 7), (x + 14, y + 14))
    assert notice == pytest.approx(0x26, abs=8)
    assert cross > 200 and disc < 60 and corner == pytest.approx(before, abs=12)
    ours = desktop.system._server().display.info
    assert (
        under[0] == X.NONE or under[0].id & ~ours.resource_id_mask != ours.resource_id_base
    )  # it is over what is below
    assert 2.4e9 < times[0][1] - times[0][0] < 3e9
