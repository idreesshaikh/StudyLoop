"""wayland.py on a GNOME desktop that on_gnome.sh runs: what differs there from test_linux.py."""

import os
import subprocess
import time

import pytest

if not os.environ.get("WAYLAND_DISPLAY"):
    pytest.skip("needs Linux with Wayland", allow_module_level=True)

from studytrace import desktop, wayland


@pytest.fixture
def editor():
    """An app that talks to Wayland itself."""
    app = subprocess.Popen(["gnome-text-editor"], stderr=subprocess.DEVNULL)
    for _ in range(100):
        if desktop.windows():
            break
        time.sleep(0.1)
    yield app
    app.kill()
    app.wait()


def test_the_desktop_is_asked_once_which_screen_to_share():
    assert desktop.screen_problem() is None
    kept = wayland._token()
    assert kept.stat().st_mode & 0o777 == 0o600
    wayland.share()  # nobody answers the question any more, so it wasn't asked


def test_a_window_whose_app_is_not_told_where_it_is_says_so(editor):
    (window,) = desktop.windows()
    assert (window["pid"], window["app"], window["bundle_id"]) == (editor.pid, "Text Editor", "org.gnome.texteditor")
    assert window["adrift"] and window["layer"] == 0 and min(window["box"][2:]) > 0
    assert desktop.frontmost_app(with_pid=True) == ("Text Editor", "org.gnome.texteditor", editor.pid)


def test_the_extension_is_added_when_it_does_not_answer(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(wayland, "_answers", lambda: asked.append(1) and False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert "Log out and in again once" in wayland.problem()
    folder = tmp_path / "gnome-shell/extensions" / wayland._extension()
    assert {file.name for file in folder.iterdir()} == {"extension.js", "metadata.json"}
    monkeypatch.setattr(wayland, "OLDEST_GNOME", 1000)
    assert "X11" in wayland.problem()
