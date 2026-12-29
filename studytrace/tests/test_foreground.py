import json
import os
from pathlib import Path

import pytest

from studytrace import foreground
from studytrace.foreground import ForegroundLogger, ide_areas, ide_layouts


class Apps:
    """A getter that returns whatever 'is frontmost' right now."""

    def __init__(self, name="IntelliJ IDEA", bundle="com.jetbrains.intellij"):
        self.value = (name, bundle)
        self.fail = False

    def __call__(self):
        if self.fail:
            raise RuntimeError("workspace not ready")
        return self.value


def rows(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_logs_only_changes_and_heartbeat(tmp_path: Path):
    apps = Apps()
    log = ForegroundLogger(tmp_path / "foreground.jsonl", poll_hz=4.0, heartbeat_s=10.0, get_frontmost=apps)
    log.poll_once(1_000)
    log.poll_once(1_250)  # unchanged: not logged
    log.poll_once(1_500)  # unchanged: not logged
    apps.value = ("Google Chrome", "com.google.Chrome")
    log.poll_once(1_750)  # changed: logged
    log.poll_once(5_000)  # unchanged: not logged
    log.poll_once(11_800)  # unchanged but 10 s since the last row: heartbeat
    got = rows(tmp_path / "foreground.jsonl")
    assert [(r["unix_ms"], r["app_name"]) for r in got] == [
        (1_000, "IntelliJ IDEA"),
        (1_750, "Google Chrome"),
        (11_800, "Google Chrome"),
    ]


def test_rows_contain_only_app_name_and_bundle_id_never_titles(tmp_path: Path):
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=Apps())
    log.poll_once(1_000)
    assert set(rows(tmp_path / "foreground.jsonl")[0]) == {"unix_ms", "app_name", "bundle_id"}


def test_row_is_on_disk_immediately(tmp_path: Path):
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=Apps())
    log.poll_once(1_000)
    assert len(rows(tmp_path / "foreground.jsonl")) == 1  # read through a second handle, logger still open


def test_getter_failure_is_skipped_not_fatal(tmp_path: Path):
    apps = Apps()
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=apps)
    apps.fail = True
    log.poll_once(1_000)  # must not raise
    apps.fail = False
    log.poll_once(1_250)
    assert [r["unix_ms"] for r in rows(tmp_path / "foreground.jsonl")] == [1_250]
    assert log.n_errors == 1


def test_missing_bundle_id_is_kept_as_empty_string(tmp_path: Path):
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=Apps("Some App", None))
    log.poll_once(1_000)
    assert rows(tmp_path / "foreground.jsonl")[0]["bundle_id"] == ""


def test_refuses_to_append_to_an_existing_log(tmp_path: Path):
    path = tmp_path / "foreground.jsonl"
    path.write_text('{"unix_ms": 1, "app_name": "x", "bundle_id": "y"}\n')
    with pytest.raises(FileExistsError):
        ForegroundLogger(path, 4.0, 10.0, get_frontmost=Apps())
    assert len(path.read_text().splitlines()) == 1


def test_real_frontmost_app_has_a_name():
    pytest.importorskip("AppKit")
    from studytrace.desktop import frontmost_app

    name, bundle = frontmost_app()
    assert isinstance(name, str) and name
    assert isinstance(bundle, str)


def test_records_whether_the_front_window_is_on_the_participant_display(tmp_path: Path):
    apps = Apps()
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij", True)
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=apps)
    log.poll_once(1_000)
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij", False)  # same app, window moved to the laptop screen
    log.poll_once(2_000)
    apps.value = ("Terminal", "com.apple.Terminal", None)  # position unknown: no flag written
    log.poll_once(3_000)
    got = rows(tmp_path / "foreground.jsonl")
    assert [r.get("on_participant_display") for r in got] == [True, False, None]


def test_off_display_time_counts_only_known_off_display_rows(tmp_path: Path):
    from studytrace.foreground import off_display_seconds

    path = tmp_path / "foreground.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": True},
                {"unix_ms": 10_000, "app_name": "B", "bundle_id": "b", "on_participant_display": False},
                {"unix_ms": 25_000, "app_name": "B", "bundle_id": "b", "on_participant_display": False},
                {"unix_ms": 100_000, "app_name": "A", "bundle_id": "a"},  # the 75 s gap counts only up to 15 s
            ]
        )
    )
    assert off_display_seconds(path, end_ms=110_000, max_gap_ms=15_000) == 30.0
    assert off_display_seconds(tmp_path / "missing.jsonl", 0, 15_000) == 0.0


def test_off_display_time_survives_a_last_line_cut_inside_a_character(tmp_path: Path):
    """stop reads this log first: a crash in the middle of a write must cost only the torn line."""
    from studytrace.foreground import off_display_seconds

    path = tmp_path / "foreground.jsonl"
    whole = {"unix_ms": 0, "app_name": "A", "bundle_id": "a", "on_participant_display": False}
    torn = json.dumps({"unix_ms": 5_000, "app_name": "Aperçu"}, ensure_ascii=False).encode()[:-4]  # ends inside ç
    path.write_bytes(json.dumps(whole).encode() + b"\n" + torn)
    assert off_display_seconds(path, end_ms=10_000, max_gap_ms=15_000) == 10.0


def test_a_window_on_no_screen_is_unknown_not_off_display():
    """Windows slide past the screen edge while switching apps or Spaces; only another screen counts as off."""
    from studytrace.desktop import display_of_point

    main, other = (0, 0, 1470, 956), (1470, 0, 2560, 1440)
    assert display_of_point(700, 400, main, [other]) is True
    assert display_of_point(2000, 400, main, [other]) is False
    assert display_of_point(2000, 400, main, []) is None
    assert display_of_point(-300, 400, main, [other]) is None


def test_recent_location_uses_last_complete_heartbeat(tmp_path):
    from studytrace.foreground import currently_off_display, off_display_seconds

    log = tmp_path / "foreground.jsonl"
    log.write_text('{"unix_ms":5000,"on_participant_display":false}\n{"unix_ms":6000,')
    assert currently_off_display(log, 6010, 15000)
    assert not currently_off_display(log, 22000, 15000)
    with log.open("a") as out:
        out.write('"on_participant_display":true}\n')
    assert not currently_off_display(log, 6050, 15000)
    # The researcher's own window, on their display.
    log.write_text('{"unix_ms":5000,"bundle_id":"org.studygaze.desktop","on_participant_display":false}\n')
    assert not currently_off_display(log, 5010, 15000)
    assert off_display_seconds(log, 10_000, 15_000) == 0.0


def test_off_display_time_is_unknown_for_invalid_input(tmp_path):
    from studytrace.foreground import off_display_seconds

    path = tmp_path / "foreground.jsonl"
    path.write_text('{"unix_ms": 0, "on_participant_display": false}\n')
    assert off_display_seconds(path, 10_000, -1) is None
    assert off_display_seconds(path, 10_000, float("nan")) is None
    path.write_text('{"unix_ms": 1e999, "on_participant_display": false}\n')
    assert off_display_seconds(path, 10_000, 15_000) is None


class Layouts:
    """The bridge's answers: a layout taken ``age_ms`` before the poll and first seen at ``since``, or None."""

    def __init__(self):
        self.areas = [{"name": "editor", "box": [300, 80, 1700, 900], "layer": 1}]
        self.since = 500
        self.age_ms = 300
        self.answer = True
        self.calls = []

    def __call__(self):
        now = self.now
        self.calls.append(now)
        if not self.answer:
            return None
        return {
            "taken_ms": now - self.age_ms,
            "since_ms": min(self.since, now - self.age_ms),
            "screen": [0, 0, 2560, 1440],
            "frame": [0, 25, 2560, 1415],
            "areas": list(self.areas),
        }


def test_the_ide_layout_is_logged_while_the_ide_is_in_front_when_it_changes(tmp_path: Path):
    apps, layouts = Apps(), Layouts()
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=apps,
        ide_bundle_id="com.jetbrains.intellij",
        layout=layouts,
        layout_path=tmp_path / "ide_layout.jsonl",
    )

    def poll(now):
        layouts.now = now
        log.poll_once(now)

    poll(1_000)  # the snapshot was taken before the first poll, when IntelliJ may have been just activated: wait
    poll(1_250)  # a second has not passed: not asked
    poll(2_000)
    layouts.areas.append({"name": "tool:Terminal", "box": [0, 1000, 2560, 400], "layer": 1})
    layouts.since = 2_400  # opened then: the bridge's snapshot at 2,400 first showed it
    poll(3_000)
    apps.value = ("Google Chrome", "com.google.Chrome")
    poll(4_000)  # another app in front: not asked
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij")
    poll(4_250)  # back in front: asked at once (its snapshot predates that, so it waits)
    poll(5_250)
    poll(6_250)
    layouts.age_ms = 2_500  # IntelliJ's UI thread is busy: the layout may have changed since
    poll(7_250)
    poll(8_250)  # still unknown: no second row
    layouts.age_ms, layouts.answer = 300, False  # IntelliJ closed
    poll(9_250)
    layouts.answer = True
    poll(10_250)  # unchanged since 2,400 by the bridge, but the log said "unknown" from 7,250

    assert layouts.calls == [1_000, 2_000, 3_000, 4_250, 5_250, 6_250, 7_250, 8_250, 9_250, 10_250]
    got = rows(tmp_path / "ide_layout.jsonl")
    assert [(r["unix_ms"], [a["name"] for a in r["areas"]] if r["areas"] is not None else None) for r in got] == [
        (1_000, ["editor"]),  # shown since 500, before this logger's first poll: dated from that poll
        (2_400, ["editor", "tool:Terminal"]),
        (7_250, None),
        (7_250, ["editor", "tool:Terminal"]),  # never before the row above it
    ]
    assert got[0]["screen"] == [0, 0, 2560, 1440] and got[0]["frame"] == [0, 25, 2560, 1415]
    assert len(rows(tmp_path / "foreground.jsonl")) == 3  # the app log itself is unchanged
    later = ide_areas(ide_layouts(tmp_path / "ide_layout.jsonl"), [(9_000, 0.5, 0.3), (5_000, 0.5, 0.3)])
    assert later == ["editor", "editor"]  # the known layout stays in force after the unknown stretch


def test_on_wayland_the_ide_layout_is_where_the_window_is_not_where_java_says(tmp_path: Path):
    layouts, ide = Layouts(), "jetbrains-idea"
    window = {"app": "IntelliJ IDEA", "bundle_id": ide, "layer": 0, "box": [66, 57, 2494, 1383], "adrift": True}
    menu = {**window, "layer": 2, "box": [70, 90, 200, 300]}
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=lambda: ("IntelliJ IDEA", ide, True, {"screen": [0, 0, 2560, 1440], "windows": [menu, window]}),
        ide_bundle_id=ide,
        layout=layouts,
        layout_path=tmp_path / "ide_layout.jsonl",
    )
    for layouts.now in (1_000, 2_000):
        log.poll_once(layouts.now)
    (row,) = rows(tmp_path / "ide_layout.jsonl")
    assert row["frame"][:2] == [66, 57]
    assert row["areas"] == [{"name": "editor", "box": [366, 112, 1700, 900], "layer": 1}]


def test_a_layout_from_an_earlier_session_or_from_before_intellij_came_back_is_not_logged_as_new(tmp_path: Path):
    """The bridge keeps snapshotting for five minutes after the last request and dates a layout from the first snapshot
    that showed it, so a session started right after another gets a ``since_ms`` from that one: the row is dated from
    this logger's first poll instead. And a snapshot taken while IntelliJ was inactive marks every window of its own
    as behind the project window (layer 0): the first poll after IntelliJ comes back can get one, and waits."""
    apps, layouts = Apps(), Layouts()
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=apps,
        ide_bundle_id="com.jetbrains.intellij",
        layout=layouts,
        layout_path=tmp_path / "ide_layout.jsonl",
    )

    def poll(now):
        layouts.now = now
        log.poll_once(now)

    run = {"name": "tool:Run", "box": [2000, 100, 500, 400], "layer": 4}
    layouts.since, layouts.areas = -240_000, [*layouts.areas, run]  # unchanged since the session before
    poll(1_000)
    poll(2_000)
    apps.value = ("Google Chrome", "com.google.Chrome")
    poll(3_000)
    layouts.areas, layouts.since = [layouts.areas[0], {**run, "layer": 0}], 3_200  # IntelliJ inactive: behind
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij")
    poll(4_000)  # back in front; the bridge's latest snapshot is from 3,700, before that: not logged
    layouts.areas, layouts.since = [layouts.areas[0], run], 4_100  # the Run window active again: layer 4
    poll(5_000)
    got = rows(tmp_path / "ide_layout.jsonl")
    assert [(r["unix_ms"], [a["layer"] for a in r["areas"]]) for r in got] == [(1_000, [1, 4])]  # the first poll
    assert layouts.calls == [1_000, 2_000, 4_000, 5_000]

    layouts.age_ms = 2_500  # IntelliJ's UI thread busy since before it came back: unknown once its 2 s are up
    apps.value = ("Google Chrome", "com.google.Chrome")
    poll(6_000)
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij")
    for now in (7_000, 8_000, 9_000, 10_000):
        poll(now)
    assert [r["unix_ms"] for r in rows(tmp_path / "ide_layout.jsonl")] == [1_000, 10_000]
    assert rows(tmp_path / "ide_layout.jsonl")[-1]["areas"] is None


def test_a_layout_that_cannot_be_written_never_stops_the_app_log(tmp_path: Path, monkeypatch):
    layouts = Layouts()
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=Apps(),
        ide_bundle_id="com.jetbrains.intellij",
        layout=layouts,
        layout_path=tmp_path / "ide_layout.jsonl",
    )
    real = foreground._append

    def append(path, row):
        if path.name == "ide_layout.jsonl":
            raise OSError("disk full")
        real(path, row)

    monkeypatch.setattr(foreground, "_append", append)
    for now in (1_000, 2_000, 3_000):  # the first poll's snapshot predates it: not written, not tried
        layouts.now = now
        log.poll_once(now)
    assert log.n_errors == 2  # tried again: nothing was written, so the layout still counts as new
    assert len(rows(tmp_path / "foreground.jsonl")) == 1 and rows(tmp_path / "ide_layout.jsonl") == []


def test_no_layout_log_without_an_ide_or_the_bridge(tmp_path: Path):
    layouts = Layouts()
    layouts.now = 1_000
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=Apps(),
        layout=layouts,
        layout_path=tmp_path / "ide_layout.jsonl",
    )  # no IDE named
    log.poll_once(1_000)
    assert not (tmp_path / "ide_layout.jsonl").exists() and layouts.calls == []

    def broken():
        raise OSError("bridge gone")

    log = ForegroundLogger(
        tmp_path / "f2.jsonl",
        4.0,
        10.0,
        get_frontmost=Apps(),
        ide_bundle_id="com.jetbrains.intellij",
        layout=broken,
        layout_path=tmp_path / "ide_layout.jsonl",
    )
    log.poll_once(1_000)  # must not raise, and writes nothing it never knew
    assert (tmp_path / "ide_layout.jsonl").read_text() == ""  # an empty log: asked, and the bridge never answered
    with pytest.raises(FileExistsError):
        ForegroundLogger(
            tmp_path / "f3.jsonl",
            4.0,
            10.0,
            get_frontmost=Apps(),
            ide_bundle_id="com.jetbrains.intellij",
            layout=broken,
            layout_path=tmp_path / "ide_layout.jsonl",
        )


def test_the_command_logs_the_layout_only_when_given_an_ide_and_a_file(tmp_path: Path, monkeypatch):
    from studytrace import codegrits_control, foreground

    made = []
    monkeypatch.setattr(foreground.ForegroundLogger, "run", lambda self, stop, sleep: made.append(self))
    monkeypatch.setattr(foreground.signal, "signal", lambda *args: None)  # keep pytest's own Ctrl-C handling
    base = ["--out", str(tmp_path / "a.jsonl"), "--poll-hz", "4", "--heartbeat-s", "10"]
    foreground.main([*base, "--ide-bundle", "com.jetbrains.intellij", "--ide-layout", str(tmp_path / "ide.jsonl")])
    foreground.main(["--out", str(tmp_path / "b.jsonl"), "--poll-hz", "4", "--heartbeat-s", "10"])
    assert made[0]._ide == "com.jetbrains.intellij" and made[0]._layout is codegrits_control.ide_layout
    assert made[0]._layout_path == tmp_path / "ide.jsonl"
    assert made[1]._ide == "" and made[1]._layout is None


def test_the_windows_on_the_participant_display_are_logged_when_they_change(tmp_path: Path):
    """The logger reads the window list once a poll: whether the front window is on the participant display, and the
    windows on it, front to back. A row is written only when they change, and one null row when they cannot be read."""
    editor = {"app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [0, 25, 900, 931]}
    chat = {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [900, 25, 570, 931]}
    snapshot = {"screen": [0, 0, 1470, 956], "windows": [editor, chat]}
    apps = Apps()
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij", True, snapshot)
    path = tmp_path / "windows.jsonl"
    log = ForegroundLogger(tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=apps, windows_path=path)
    assert path.read_text() == ""  # made at once, as the layout log is
    log.poll_once(1_000)
    log.poll_once(1_250)  # the same windows: no row
    apps.value = ("Google Chrome", "com.google.Chrome", True, {**snapshot, "windows": [chat, editor]})
    log.poll_once(1_500)  # the chat window brought to the front: same places, new order
    apps.value = ("Google Chrome", "com.google.Chrome", None, None)
    log.poll_once(1_750)  # the window list could not be read
    log.poll_once(2_000)
    apps.fail = True
    log.poll_once(2_250)  # a failed poll writes nothing
    apps.fail, apps.value = False, ("Google Chrome", "com.google.Chrome", True, snapshot)
    log.poll_once(2_500)
    assert rows(path) == [
        {"unix_ms": 1_000, **snapshot},
        {"unix_ms": 1_500, "screen": [0, 0, 1470, 956], "windows": [chat, editor]},
        {"unix_ms": 1_750, "windows": None},
        {"unix_ms": 2_500, **snapshot},
    ]
    assert [r.get("on_participant_display") for r in rows(tmp_path / "foreground.jsonl")] == [True, True, None, True]
    with pytest.raises(FileExistsError):
        ForegroundLogger(tmp_path / "other.jsonl", 4.0, 10.0, get_frontmost=apps, windows_path=path)

    # A reading in another shape is an unknown row, and one that cannot be written is counted; the logger goes on.
    errors = log.n_errors
    apps.value = ("Google Chrome", "com.google.Chrome", True, {"screen": [0, 0, 1470, 956]})
    log.poll_once(2_750)
    apps.value = ("Google Chrome", "com.google.Chrome", True, {**snapshot, "windows": [{"box": object()}]})
    log.poll_once(3_000)
    assert rows(path)[-1] == {"unix_ms": 2_750, "windows": None} and log.n_errors == errors + 1
    assert rows(tmp_path / "foreground.jsonl")[-1]["unix_ms"] == 2_500  # the foreground log was not disturbed


def test_the_default_reading_takes_one_window_list_for_the_front_window_and_the_participant_display(monkeypatch):
    from studytrace import desktop

    found = [
        {
            "pid": 7,
            "app": "IntelliJ IDEA",
            "bundle_id": "com.jetbrains.intellij",
            "layer": 0,
            "box": [-1920, 0, 900, 900],
        }
    ]
    monkeypatch.setattr(desktop, "frontmost_app", lambda with_pid: ("IntelliJ IDEA", "com.jetbrains.intellij", 7))
    monkeypatch.setattr(desktop, "displays", lambda name: ((-1920, -200, 1920, 1080), [(0, 0, 1470, 956)]))
    monkeypatch.setattr(desktop, "windows", lambda: found)
    get = foreground._default_getter("DELL")
    assert get() == (
        "IntelliJ IDEA",
        "com.jetbrains.intellij",
        True,
        {
            "screen": [-1920, -200, 1920, 1080],
            "windows": [{k: found[0][k] for k in ("app", "bundle_id", "box", "layer")}],
        },
    )
    monkeypatch.setattr(desktop, "windows", lambda: 1 / 0)  # the window list unreadable: the app still counts
    assert get() == ("IntelliJ IDEA", "com.jetbrains.intellij", None, None)
    monkeypatch.setattr(desktop, "displays", lambda name: (None, [(0, 0, 1470, 956)]))  # the display not found
    assert get() == ("IntelliJ IDEA", "com.jetbrains.intellij", None, None)


def fake_macos(monkeypatch, screens, windows, running):
    """Quartz and AppKit as far as ``macos.displays`` and ``macos.windows`` use them."""
    import sys
    import types

    from studytrace import macos

    levels = {"dock": 20, "menus": 101}
    quartz = types.SimpleNamespace(
        CGMainDisplayID=lambda: 1,
        CGDisplayBounds=lambda i: types.SimpleNamespace(
            origin=types.SimpleNamespace(x=screens[i][1][0], y=screens[i][1][1]),
            size=types.SimpleNamespace(width=screens[i][1][2], height=screens[i][1][3]),
        ),
        kCGDockWindowLevelKey="dock",
        kCGPopUpMenuWindowLevelKey="menus",
        CGWindowLevelForKey=levels.__getitem__,
        kCGWindowListOptionOnScreenOnly=1,
        kCGWindowListExcludeDesktopElements=16,
        kCGNullWindowID=0,
        CGWindowListCopyWindowInfo=lambda options, window: windows,
        kCGWindowLayer="kCGWindowLayer",
        kCGWindowAlpha="kCGWindowAlpha",
        kCGWindowBounds="kCGWindowBounds",
        kCGWindowOwnerPID="kCGWindowOwnerPID",
        kCGWindowOwnerName="kCGWindowOwnerName",
    )

    class Screen:
        def __init__(self, i):
            self.i = i

        def deviceDescription(self):
            return {"NSScreenNumber": self.i}

        def localizedName(self):
            return screens[self.i][0]

    lookups = []

    def lookup(pid):
        lookups.append(pid)
        bundle = running.get(pid)
        return None if bundle is None else types.SimpleNamespace(bundleIdentifier=lambda: bundle)

    appkit = types.SimpleNamespace(
        NSScreen=types.SimpleNamespace(screens=lambda: [Screen(i) for i in screens]),
        NSRunningApplication=types.SimpleNamespace(runningApplicationWithProcessIdentifier_=lookup),
    )
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr(macos, "_require_macos", lambda what: None)
    monkeypatch.setattr(macos, "_BUNDLES", {})
    return lookups


def test_the_participant_display_is_found_by_name_or_is_the_main_one(monkeypatch):
    from studytrace import macos

    screens = {
        1: ("Built-in Retina Display", (0, 0, 1470, 956)),
        2: ("DELL P2725QE", (-2560, -300, 2560, 1440)),
        3: ("DELL U2720Q", (1470, 0, 2560, 1440)),
        4: ("Gone", (0, 0, 0, 0)),  # still listed after it was unplugged
    }
    fake_macos(monkeypatch, screens, [], {})
    assert macos.displays("p2725") == ((-2560, -300, 2560, 1440), [(0, 0, 1470, 956), (1470, 0, 2560, 1440)])
    assert macos.displays("") == ((0, 0, 1470, 956), [(-2560, -300, 2560, 1440), (1470, 0, 2560, 1440)])
    participant, others = macos.displays("dell")  # two fit: none is chosen
    assert participant is None and len(others) == 3
    assert macos.displays("gone")[0] is None


def test_the_window_list_keeps_ordinary_floating_and_menu_windows_and_asks_again_for_an_unknown_bundle(monkeypatch):
    from studytrace import macos

    def window(pid, layer, box, alpha=1.0):
        bounds = dict(zip(("X", "Y", "Width", "Height"), box, strict=True))
        return {
            "kCGWindowLayer": layer,
            "kCGWindowAlpha": alpha,
            "kCGWindowBounds": bounds,
            "kCGWindowOwnerPID": pid,
            "kCGWindowOwnerName": f"app{pid}",
        }

    windows = [
        window(1, 101, [10, 10, 200, 300]),  # an open menu
        window(2, 24, [0, 0, 1470, 24]),  # the menu bar
        window(3, 21, [0, 0, 1470, 956]),  # a system overlay over the whole display
        window(4, 20, [300, 900, 800, 56]),  # the Dock
        window(5, 3, [1000, 600, 400, 300]),  # a floating panel (Picture in Picture)
        window(6, 0, [0, 25, 1470, 931], alpha=0.0),  # drawn fully transparent
        window(7, 0, [0, 25, 0, 931]),  # no size
        window(8, 0, [0, 25, 1470, 931]),
    ]
    lookups = fake_macos(monkeypatch, {1: ("Built-in", (0, 0, 1470, 956))}, windows, {1: "com.a", 5: "com.e"})
    found = macos.windows()
    assert [(w["pid"], w["layer"], w["bundle_id"]) for w in found] == [(1, 101, "com.a"), (5, 3, "com.e"), (8, 0, "")]
    macos.windows()
    assert lookups == [1, 5, 8, 8]  # found once each; the app that could not be looked up is asked again


def test_the_windows_logged_leave_out_hidden_windows_and_overlays_over_the_whole_display():
    from studytrace.desktop import front_window_on, on_display

    participant = (0, 0, 1470, 956)
    found = [
        {"pid": 1, "app": "Menu", "bundle_id": "", "layer": 101, "box": [100, 100, 200, 300]},
        {"pid": 2, "app": "Overlay", "bundle_id": "", "layer": 3, "box": [0, 0, 1400, 900]},
        {"pid": 3, "app": "IntelliJ IDEA", "bundle_id": "i", "layer": 0, "box": [0, 25, 1470, 931]},
        {"pid": 4, "app": "Notes", "bundle_id": "n", "layer": 0, "box": [200, 200, 400, 400]},  # behind IntelliJ
    ]
    assert [w["app"] for w in on_display(participant, found)] == ["Menu", "IntelliJ IDEA"]
    assert front_window_on(1, participant, [], found) is None  # an open menu is not the app's window


def test_a_full_disk_stops_the_windows_log_not_the_foreground_log(tmp_path: Path, monkeypatch):
    apps = Apps()
    apps.value = ("IntelliJ IDEA", "com.jetbrains.intellij", True, {"screen": [0, 0, 10, 10], "windows": []})
    log = ForegroundLogger(
        tmp_path / "foreground.jsonl", 4.0, 10.0, get_frontmost=apps, windows_path=tmp_path / "windows.jsonl"
    )
    real = foreground._append

    def append(path, row):
        if path.name == "windows.jsonl":
            raise OSError(28, "No space left on device")
        real(path, row)

    monkeypatch.setattr(foreground, "_append", append)
    log.poll_once(1_000)
    log.poll_once(1_250)  # tried again: nothing was written
    assert log.n_errors == 2 and len(rows(tmp_path / "foreground.jsonl")) == 1


def test_the_front_window_and_the_windows_on_the_participant_display_come_from_one_window_list():
    from studytrace.desktop import front_window_on, on_display

    participant, other = (1470, 0, 2560, 1440), (0, 0, 1470, 956)  # the participant display is not the main one
    found = [
        {"pid": 5, "app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [2000, 950, 300, 200], "layer": 3},
        # a popup over the edge, centred on the other display: too small to say where IntelliJ's window is
        {"pid": 7, "app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [1440, 300, 40, 20]},
        {"pid": 7, "app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [1470, 25, 1800, 1415]},
        {"pid": 9, "app": "Notes", "bundle_id": "com.apple.Notes", "box": [100, 100, 600, 500]},
        {"pid": 5, "app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [1000, 100, 1200, 800]},
    ]
    assert front_window_on(7, participant, [other], found) is True  # the small popup is skipped
    assert front_window_on(9, participant, [other], found) is False
    assert front_window_on(5, participant, [other], found) is True  # centred at 1600: on the participant display
    assert front_window_on(3, participant, [other], found) is None
    assert on_display(participant, found) == [  # front to back, without process IDs; Notes is on the other display
        {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [2000, 950, 300, 200], "layer": 3},
        {"app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [1440, 300, 40, 20], "layer": 0},
        {"app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [1470, 25, 1800, 1415], "layer": 0},
        {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [1000, 100, 1200, 800], "layer": 0},
    ]
    assert on_display((0, 0, 1000, 100), [{"pid": 1, "app": "A", "bundle_id": "", "box": [1000, 0, 5, 5]}]) == []


def test_the_app_under_a_point_is_the_window_on_top_there(tmp_path: Path):
    from studytrace.foreground import NO_WINDOW, apps_under, switches, window_logs

    path = tmp_path / "windows.jsonl"
    screen = [1470, 0, 2560, 1440]
    side_by_side = [
        {"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": [2750, 25, 1280, 1415]},  # in front
        {"app": "IntelliJ IDEA", "bundle_id": "com.jetbrains.intellij", "box": [1470, 25, 1600, 1415]},  # behind
    ]
    path.write_text(
        "".join(
            json.dumps(row) + "\n"
            for row in [
                {"unix_ms": 2_000, "windows": None},
                {"unix_ms": 1_000, "screen": screen, "windows": side_by_side},  # out of order: sorted
                {"unix_ms": 3_000, "screen": screen, "windows": [{"app": "x", "box": [0, 0, 0, 5]}]},  # damaged
                {"unix_ms": 4_000, "screen": screen, "windows": side_by_side[1:]},
            ]
        )
        + "{torn"
    )
    logs = window_logs(path)
    assert [row["unix_ms"] for row in logs] == [1_000, 2_000, 3_000, 4_000]
    assert logs[2]["windows"] is None  # a damaged row with a time: unknown from then, so the row before stops holding
    points = [
        (500, 0.5, 0.5),  # before the first row
        (1_100, 0.1, 0.5),  # IntelliJ's left part
        (1_100, 0.6, 0.5),  # where the two overlap: Chrome is on top
        (1_100, 0.5, 0.005),  # the menu bar
        (1_100, float("nan"), 0.5),
        (2_500, 0.1, 0.5),  # the windows could not be read
        (3_500, 0.1, 0.5),  # the damaged row
        (4_500, 0.6, 0.5),  # Chrome closed
    ]
    assert apps_under(logs, points) == [
        ("", ""),
        ("IntelliJ IDEA", "com.jetbrains.intellij"),
        ("Google Chrome", "com.google.Chrome"),
        (NO_WINDOW, ""),
        ("", ""),
        ("", ""),
        ("", ""),
        ("IntelliJ IDEA", "com.jetbrains.intellij"),
    ]
    link = tmp_path / "link.jsonl"
    link.symlink_to(path)
    assert window_logs(link) == [] and window_logs(tmp_path / "none.jsonl") == []

    sequence = ["IntelliJ IDEA", "Google Chrome", "Google Chrome", "IntelliJ IDEA", "", "Google Chrome", "Terminal"]
    assert switches(sequence) == {  # most first, then by name; nothing counted across the unknown fixation
        "Google Chrome > IntelliJ IDEA": 1,
        "Google Chrome > Terminal": 1,
        "IntelliJ IDEA > Google Chrome": 1,
    }
    assert switches([]) == {} and switches(["a"]) == {}


class Bridge:
    """A bridge that keeps its suggestion events until told they were stored and lets the oldest go past ``keep``, as
    BridgeStartup does, and those from before ``since``. ``add`` records events (numbered, from editor 1); each item
    of ``down`` makes one call fail (None for no answer, or an exception to raise) without touching what it holds;
    ``restart`` starts another."""

    def __init__(self, keep=4096, per_reply=100, boot_ms=500):
        self.keep, self.per_reply, self.down, self.calls, self.rejected = keep, per_reply, [], 0, 0
        self.restart(boot_ms)

    def restart(self, boot_ms):
        self.boot_ms, self.held, self.next, self.evicted = boot_ms, [], 1, 0

    def add(self, *events):
        for event in events:
            if len(self.held) >= self.keep:
                self.evicted = self.held.pop(0)["unix_ms"]
            self.held.append({"seq": self.next, "editor": 1, **event})
            self.next += 1

    def __call__(self, boot_ms, stored, since):
        self.calls += 1
        if self.down:
            failure = self.down.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return None
        while self.held and (
            (boot_ms == self.boot_ms and self.held[0]["seq"] <= stored) or self.held[0]["unix_ms"] < since
        ):
            self.held.pop(0)
        sent = [dict(event) for event in self.held[: self.per_reply]]
        rejected, self.rejected = self.rejected, 0
        return {
            "boot_ms": self.boot_ms,
            "evicted_until_ms": self.evicted,
            "first_seq": sent[0]["seq"] if sent else 0,
            "last_seq": sent[-1]["seq"] if sent else 0,
            "rejected": rejected,
            "events": sent,
        }


def _suggestion_logger(tmp_path: Path, bridge: Bridge, apps=None) -> ForegroundLogger:
    return ForegroundLogger(
        tmp_path / "foreground.jsonl",
        4.0,
        10.0,
        get_frontmost=apps or Apps(),
        ide_bundle_id="com.jetbrains.intellij",
        suggestions=bridge,
        suggestions_path=tmp_path / "suggestions.jsonl",
    )


def _events(path: Path) -> list:
    return [(row.get("event"), row.get("seq")) for row in rows(path) if "event" in row]


def test_suggestion_events_are_logged_each_second_whatever_app_is_in_front(tmp_path: Path):
    apps, bridge = Apps(), Bridge()
    bridge.add({"unix_ms": 900, "event": "hide", "reason": "TYPED"})  # from before this session
    bridge.add({"unix_ms": 1_000, "event": "show", "plugin": "com.github.copilot"})
    log = _suggestion_logger(tmp_path, bridge, apps)
    log.poll_once(1_000)
    assert [event["seq"] for event in bridge.held] == [2]  # the bridge let go of the one from before
    log.poll_once(1_250)  # under a second since the bridge was asked
    bridge.down = [None]
    log.poll_once(2_000)  # no answer: asked again only after 10 s
    log.poll_once(3_000)
    log.poll_once(11_999)
    bridge.add({"unix_ms": 2_900, "event": "hide", "reason": "ESCAPE_PRESSED"})
    bridge.down = [RuntimeError("socket gone")]
    apps.value = ("Notes", "com.apple.Notes")  # a suggestion can end as IntelliJ leaves the front
    log.poll_once(12_000)  # an exception is no answer either
    bridge.rejected = 1
    log.poll_once(22_000)
    log.poll_once(23_000)
    bridge.restart(600)  # IntelliJ restarted
    bridge.add({"unix_ms": 23_500, "event": "insert"})
    log.poll_once(24_000)
    assert bridge.calls == 6
    written = [
        {k: v for k, v in row.items() if k not in ("plugin", "reason", "editor")}
        for row in rows(tmp_path / "suggestions.jsonl")
    ]
    assert written == [
        {"unix_ms": 1_000, "listening": True},
        {"seq": 2, "unix_ms": 1_000, "event": "show"},
        {"unix_ms": 2_000, "listening": False},
        {"unix_ms": 22_000, "listening": True},
        {"unix_ms": 2_900, "rejected": 1},  # before the events kept
        {"seq": 3, "unix_ms": 2_900, "event": "hide"},
        {"unix_ms": 24_000, "restarted": True},
        {"seq": 1, "unix_ms": 23_500, "event": "insert"},
    ]
    assert log.n_errors == 0 and len(bridge.held) == 1  # the bridge lets the last go at the next ask
    log.poll_once(25_000)
    assert not bridge.held and bridge.calls == 7


def test_a_reply_that_never_arrives_loses_no_suggestion_event(tmp_path: Path):
    bridge = Bridge(per_reply=2)
    bridge.add(*({"unix_ms": 1_000 + i, "event": "insert"} for i in range(5)))
    log = _suggestion_logger(tmp_path, bridge)
    log.poll_once(1_000)  # events 1 and 2 stored
    bridge.down = [None]  # a reply lost on the way (a pause in IntelliJ, a slow start): the bridge keeps 3 to 5
    log.poll_once(2_000)
    log.poll_once(12_000)
    log.poll_once(13_000)
    assert _events(tmp_path / "suggestions.jsonl") == [("insert", n) for n in range(1, 6)]
    assert not any("dropped" in row for row in rows(tmp_path / "suggestions.jsonl"))


def test_events_the_bridge_let_go_unstored_are_counted_where_they_were(tmp_path: Path):
    bridge = Bridge(keep=2)
    bridge.add({"unix_ms": 900, "event": "insert"})  # before this session: its loss is not this session's
    bridge.add({"unix_ms": 1_000, "event": "insert"}, {"unix_ms": 1_001, "event": "insert"})
    log = _suggestion_logger(tmp_path, bridge)
    log.poll_once(1_000)
    bridge.add(*({"unix_ms": 1_100 + i, "event": "insert"} for i in range(5)))  # three let go before the next ask
    log.poll_once(2_000)
    assert [row for row in rows(tmp_path / "suggestions.jsonl") if "event" not in row] == [
        {"unix_ms": 1_000, "listening": True},
        {"unix_ms": 1_103, "dropped": 3},  # before the first event kept
    ]
    assert _events(tmp_path / "suggestions.jsonl") == [("insert", n) for n in (2, 3, 7, 8)]

    skewed = tmp_path / "skewed"
    skewed.mkdir()
    bridge = Bridge()
    bridge.add({"unix_ms": 1_000, "event": "insert"})
    log = _suggestion_logger(skewed, bridge)
    log.poll_once(1_000)
    # One dated before the session (the clock set back) is let go by the bridge: a gap, but none evicted from it
    bridge.add({"unix_ms": 500, "event": "insert"}, {"unix_ms": 2_100, "event": "insert"})
    log.poll_once(3_000)
    assert _events(skewed / "suggestions.jsonl") == [("insert", 1), ("insert", 3)]
    assert not any("dropped" in row for row in rows(skewed / "suggestions.jsonl"))

    other = tmp_path / "late"
    other.mkdir()
    bridge = Bridge(keep=2)
    bridge.add(*({"unix_ms": 1_000 + i, "event": "insert"} for i in range(4)))  # let go before it first answered
    log = _suggestion_logger(other, bridge)
    bridge.down = [None]
    log._started_ms = 1_000
    log.poll_once(1_000)
    log.poll_once(11_000)
    assert {"unix_ms": 1_002, "dropped": None} in rows(other / "suggestions.jsonl")  # how many is not known
    bridge.restart(600)  # IntelliJ restarted, and its new bridge let some go before it first answered
    bridge.add(*({"unix_ms": 12_000 + i, "event": "insert"} for i in range(4)))
    log.poll_once(12_000)
    assert rows(other / "suggestions.jsonl")[-4:-2] == [
        {"unix_ms": 12_000, "restarted": True},
        {"unix_ms": 12_000, "dropped": None},
    ]


def test_the_last_suggestion_events_are_taken_as_the_logger_stops(tmp_path: Path):
    import threading

    bridge = Bridge(per_reply=1)
    log = _suggestion_logger(tmp_path, bridge)
    stop = threading.Event()
    log._started_ms = 0

    def sleep(_):
        bridge.add(*({"unix_ms": 1_000 + i, "event": "insert"} for i in range(3)))
        stop.set()

    log.run(stop, sleep=sleep)
    assert _events(tmp_path / "suggestions.jsonl") == [("insert", 1), ("insert", 2), ("insert", 3)]
    assert bridge.calls == 5  # the poll in the loop, then one reply each until one has none
    assert "dropped" not in rows(tmp_path / "suggestions.jsonl")[-1]

    more = tmp_path / "more"
    more.mkdir()
    bridge = Bridge(per_reply=1)
    log = _suggestion_logger(more, bridge)
    stop.clear()
    log._started_ms = 0

    def busy(_):
        bridge.add(*({"unix_ms": 1_000 + i, "event": "insert"} for i in range(foreground.FINAL_SUGGESTION_POLLS + 5)))
        stop.set()

    log.run(stop, sleep=busy)
    assert len(_events(more / "suggestions.jsonl")) == foreground.FINAL_SUGGESTION_POLLS
    assert rows(more / "suggestions.jsonl")[-1]["dropped"] is None  # the rest are left behind, uncounted


def test_a_suggestion_log_that_cannot_be_written_never_stops_the_app_log(tmp_path: Path, monkeypatch):
    real = foreground._append_rows
    full = [True]

    def append(path, rows_):
        if path.name == "suggestions.jsonl" and rows_ and full[0]:
            raise OSError("disk full")
        real(path, rows_)

    monkeypatch.setattr(foreground, "_append_rows", append)
    bridge = Bridge()
    bridge.add({"unix_ms": 1_000, "event": "insert"})
    log = _suggestion_logger(tmp_path, bridge)
    log.poll_once(1_000)
    assert log.n_errors == 1 and len(rows(tmp_path / "foreground.jsonl")) == 1
    assert bridge.held  # not stored, so not let go
    full[0] = False
    log.poll_once(2_000)  # asked again after 10 s, as when the bridge does not answer
    log.poll_once(11_000)
    assert _events(tmp_path / "suggestions.jsonl") == [("insert", 1)]
    assert rows(tmp_path / "suggestions.jsonl")[0] == {"unix_ms": 11_000, "listening": True}  # written once it can be
    bridge.restart(600)
    bridge.add({"unix_ms": 11_500, "event": "insert"})
    full[0] = True
    log.poll_once(12_000)
    full[0] = False
    log.poll_once(13_000)
    assert rows(tmp_path / "suggestions.jsonl")[-2:] == [
        {"unix_ms": 13_000, "restarted": True},
        {"seq": 1, "editor": 1, "unix_ms": 11_500, "event": "insert"},
    ]
    with pytest.raises(FileExistsError):
        _suggestion_logger(tmp_path, bridge)


def test_the_command_logs_suggestions_only_with_an_ide_and_a_file(tmp_path: Path, monkeypatch):
    from studytrace import codegrits_control

    made = []
    monkeypatch.setattr(foreground.ForegroundLogger, "run", lambda self, stop, sleep: made.append(self))
    monkeypatch.setattr(foreground.signal, "signal", lambda *args: None)
    base = ["--poll-hz", "4", "--heartbeat-s", "10", "--suggestions", str(tmp_path / "s.jsonl")]
    foreground.main(["--out", str(tmp_path / "a.jsonl"), *base, "--ide-bundle", "com.jetbrains.intellij"])
    foreground.main(["--out", str(tmp_path / "b.jsonl"), *base[:4], "--suggestions", str(tmp_path / "t.jsonl")])
    assert made[0]._suggestions is codegrits_control.suggestion_events
    assert made[0]._suggestions_path == tmp_path / "s.jsonl" and (tmp_path / "s.jsonl").read_text() == ""
    assert made[1]._suggestions is None and not (tmp_path / "t.jsonl").exists()


def test_rows_that_cannot_all_be_written_leave_none_behind(tmp_path: Path, monkeypatch):
    path = tmp_path / "suggestions.jsonl"
    foreground._append_rows(path, [{"seq": 1}])
    real = os.write

    def half(fd, data):  # the disk fills part way through the second row
        if len(data) > 20:
            real(fd, bytes(data[: len(data) // 2]))
            raise OSError(28, "No space left on device")
        return real(fd, data)

    monkeypatch.setattr(foreground.os, "write", half)
    with pytest.raises(OSError):
        foreground._append_rows(path, [{"seq": 2}, {"seq": 3, "event": "insert"}])
    monkeypatch.setattr(foreground.os, "write", real)
    foreground._append_rows(path, [{"seq": 2}, {"seq": 3, "event": "insert"}])
    assert rows(path) == [{"seq": 1}, {"seq": 2}, {"seq": 3, "event": "insert"}]
