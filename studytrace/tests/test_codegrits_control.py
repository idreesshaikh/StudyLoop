import json
import os
import socket
import threading
from pathlib import Path

import pytest

from studytrace import codegrits_control, desktop
from studytrace.codegrits_control import CodegritsControlError, _request, change_tracking


def test_start_and_stop_only_toggle_from_expected_state():
    state = ["stopped"]
    events = []

    def menu(action):
        events.append(action)
        old = state[0]
        if action == "start":
            state[0] = "running"
        elif action == "stop":
            state[0] = "stopped"
        return old

    change_tracking("start", menu=menu)
    with pytest.raises(CodegritsControlError, match="already running"):
        change_tracking("start", menu=menu)
    change_tracking("stop", menu=menu)
    change_tracking("stop", menu=menu)
    assert events.count("start") == events.count("stop") == 1


def test_local_bridge_request_uses_private_unix_socket(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    directory = Path("private")
    directory.mkdir(mode=0o700)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)
    received = []

    def serve():
        with server:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(100))
                conn.sendall(b"ok stopped\n")

    thread = threading.Thread(target=serve)
    thread.start()
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
    assert _request("status") == "stopped"
    thread.join(timeout=3)
    assert received == [b"status\n"]


def test_the_ide_is_found_from_the_process_that_answers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    directory = Path("private")
    directory.mkdir(mode=0o700)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)

    def serve():
        with server:
            conn, _ = server.accept()
            with conn:
                conn.recv(100)
                conn.sendall(b"ok stopped\n")

    thread = threading.Thread(target=serve)
    thread.start()
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
    monkeypatch.setattr(desktop, "bundle_id", lambda pid: "com.jetbrains.pycharm" if pid == os.getpid() else "")
    assert codegrits_control.hosting_ide() == "com.jetbrains.pycharm"
    thread.join(timeout=3)
    assert codegrits_control.hosting_ide() == ""  # the IDE has closed


def test_bridge_rejects_insecure_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    directory = Path("public")
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(path))
        os.chmod(path, 0o600)
        monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
        with pytest.raises(CodegritsControlError, match="not private"):
            _request("status")
    finally:
        server.close()


def test_missing_bridge_has_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: tmp_path / "missing.sock")
    with pytest.raises(CodegritsControlError, match="restart the IDE"):
        _request("status")


@pytest.mark.parametrize(
    "reply,expected",
    [
        (b"ok memory 734003200 2147483648\n", (734003200, 2147483648)),
        (b"error Unknown command\n", None),  # a bridge built before the command
        (b"ok memory lots\n", None),
        (b"ok memory 1 0\n", None),
    ],
)
def test_bridge_reports_intellij_heap_or_nothing(tmp_path, monkeypatch, reply, expected):
    monkeypatch.chdir(tmp_path)
    directory = Path("private")
    directory.mkdir(mode=0o700)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)
    received = []

    def serve():
        with server:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(100))
                conn.sendall(reply)

    thread = threading.Thread(target=serve)
    thread.start()
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
    assert codegrits_control.ide_memory() == expected
    thread.join(timeout=3)
    assert received == [b"memory\n"]


def test_heap_reading_is_none_without_intellij(tmp_path, monkeypatch):
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: tmp_path / "missing.sock")
    assert codegrits_control.ide_memory() is None


LAYOUT = (
    '{"taken_ms":1797862893167,"since_ms":1797862890000,"screen":[0,0,2560,1440],"frame":[0,25,2560,1415],"areas":['
    '{"name":"editor","box":[310,90,1700,900],"layer":1},{"name":"tool:Terminal","box":[0,1000,2560,400],"layer":1},'
    '{"name":"tool:GitHub Copilot Chat","box":[2010,90,550,900],"layer":2},'
    '{"name":"tool:Caf\\u00e9 \\"x\\"","box":[0,90,300,900],"layer":3}'
    "]}"
)  # as the bridge writes it: ASCII, with JSON escapes


def _areas(n: int) -> str:
    return json.dumps(
        {
            "taken_ms": 1,
            "since_ms": 1,
            "screen": [0, 0, 10, 10],
            "frame": [0, 0, 10, 10],
            "areas": [{"name": f"tool:Window {i}", "box": [0, 0, 5, 5], "layer": 1} for i in range(n)],
        }
    )


@pytest.mark.parametrize(
    "reply,expected",
    [
        (f"ok layout {LAYOUT}\n", "four areas"),
        (f"ok layout {_areas(40)}\n", "forty areas"),  # 1,600 bytes: more than the other commands' replies may be
        ("error No layout yet\n", None),  # the snapshots have just started
        ("error Unknown command\n", None),  # a bridge built before the command
        ("ok layout {not json\n", None),
        ("ok layout [1, 2]\n", None),
        (f"ok layout {LAYOUT.replace('[310,90,1700,900]', '[310,90,0,900]')}\n", None),  # an empty box
        (f"ok layout {LAYOUT.replace('[310,90,1700,900]', '[310,90,1.5,900]')}\n", None),
        (f"ok layout {LAYOUT.replace('1797862893167', 'true')}\n", None),
        (f"ok layout {_areas(65)}\n", None),  # more areas than any IDE shows
        ("ok layout " + LAYOUT.replace("1797862890000", "1797862899999") + "\n", None),  # since after taken
        ("ok layout " + LAYOUT.replace(',"since_ms":1797862890000', "") + "\n", None),  # a bridge before since_ms
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":4') + "\n", "active window"),
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":5') + "\n", None),
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":true') + "\n", None),
        ("ok layout " + LAYOUT.replace(',"layer":2', "") + "\n", None),
        (
            "ok layout " + LAYOUT.replace("Terminal", "\\ud800") + "\n",
            "tool:?",
        ),  # lone surrogate: not writable as UTF-8
        ("ok layout " + LAYOUT.replace("Terminal", "Term\\ninal") + "\n", "tool:Term?inal"),  # a newline in a name
        ("ok layout " + LAYOUT.replace("Terminal", "Term\\u00a0inal") + "\n", "tool:Term?inal"),  # no-break space
        ("ok layout " + LAYOUT.replace("Terminal", "T" * 300) + "\n", "tool:" + "T" * 195),  # cut at 200 characters
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":2,"class":"javax.swing.JDialog"') + "\n", "class kept"),
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":2,"class":"a\\nb"') + "\n", "class made safe"),
        ("ok layout " + LAYOUT.replace('"layer":2', '"layer":2,"class":7') + "\n", "class dropped"),
        ("ok layout " + LAYOUT.replace('"tool:Terminal"', '""') + "\n", None),
        ("ok layout " + LAYOUT.replace('"tool:Terminal"', "7") + "\n", None),
        (f"ok layout {LAYOUT}"[:-12], None),  # cut off before its end
    ],
)
def test_bridge_reports_the_ide_layout_or_nothing(tmp_path, monkeypatch, reply, expected):
    monkeypatch.chdir(tmp_path)
    directory = Path("private")
    directory.mkdir(mode=0o700)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)
    received = []

    def serve():
        with server:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(100))
                conn.sendall(reply.encode("ascii"))

    thread = threading.Thread(target=serve)
    thread.start()
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
    layout = codegrits_control.ide_layout()
    thread.join(timeout=3)
    assert received == [b"layout\n"]
    if expected is None:
        assert layout is None
    elif expected == "four areas":
        assert layout["screen"] == [0, 0, 2560, 1440] and layout["taken_ms"] == 1797862893167
        assert layout["since_ms"] == 1797862890000 and [a["layer"] for a in layout["areas"]] == [1, 1, 2, 3]
        assert [a["name"] for a in layout["areas"]] == [
            "editor",
            "tool:Terminal",
            "tool:GitHub Copilot Chat",
            'tool:Café "x"',
        ]
    elif expected == "forty areas":
        assert len(layout["areas"]) == 40 and len(reply) > 1024
    elif expected.startswith("class"):  # the class that drew an area is evidence: kept when it is text, else dropped
        classes = [a.get("class") for a in layout["areas"]]
        want = {"class kept": "javax.swing.JDialog", "class made safe": "a?b", "class dropped": None}[expected]
        assert classes == [None, None, want, None] and ("class" in layout["areas"][2]) == (want is not None)
    elif expected == "active window":
        assert [a["layer"] for a in layout["areas"]] == [1, 1, 4, 3]
    else:  # one area's name made safe; the layout and its other areas stay as they came
        assert [a["name"] for a in layout["areas"]] == ["editor", expected, "tool:GitHub Copilot Chat", 'tool:Café "x"']
        assert [a["layer"] for a in layout["areas"]] == [1, 1, 2, 3]


def test_layout_is_none_without_intellij(tmp_path, monkeypatch):
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: tmp_path / "missing.sock")
    assert codegrits_control.ide_layout() is None


SUGGESTIONS = {
    "boot_ms": 1797862000000,
    "evicted_until_ms": 0,
    "first_seq": 41,
    "last_seq": 47,
    "events": [
        {"unix_ms": 1797862893000, "event": "request", "plugin": "com.github.copilot", "trigger": "DocumentChange"},
        {"unix_ms": 1797862893400, "event": "show", "plugin": "com.github.copilot", "text": "never kept"},
        {
            "unix_ms": 1797862893420,
            "event": "drawn",
            "boxes": [[400, 300, 520, 22], [380, 322, 300, 44]],
            "screen": [0, 0, 2560, 1440],
            "line_height": 22,
            "chars": 61,
            "lines": 3,
        },
        {"unix_ms": 1797862893900, "event": "change", "chars_change": 2, "trigger": "InsertNextWord"},
        {"unix_ms": 1797862894000, "event": "switch"},
        {"unix_ms": 1797862894500, "event": "insert"},
        {"unix_ms": 1797862894510, "event": "hide", "reason": "selected"},
    ],
}
for _seq, _event in enumerate(SUGGESTIONS["events"], start=41):
    _event.update(seq=_seq, editor=2)


def _with(*events, boot_ms=1797862000000, evicted=0, first=1, **reply):
    """A reply holding these events, numbered from ``first`` and from editor 1 unless they say otherwise."""
    numbered = [{"seq": first + i, "editor": 1, **event} for i, event in enumerate(events)]
    fields = {
        "boot_ms": boot_ms,
        "evicted_until_ms": evicted,
        "first_seq": first if events else 0,
        "last_seq": first + len(events) - 1 if events else 0,
        "events": numbered,
        **reply,
    }
    return "ok suggestions " + json.dumps(fields) + "\n"


_DRAWN = {"unix_ms": 5, "event": "drawn", "boxes": [], "screen": [0, 0, 2560, 1440], "line_height": 22, "chars": 9}


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("ok suggestions " + json.dumps(SUGGESTIONS) + "\n", "all kinds"),
        ("error Unknown command\n", None),  # a bridge older than 0.5.0
        ("ok suggestions {not json\n", None),
        ("ok suggestions []\n", None),
        (_with(evicted=-1), None),
        (_with(evicted=True), None),
        (_with(events={}), None),
        ('ok suggestions {"evicted_until_ms": 0, "first_seq": 0, "last_seq": 0, "events": []}\n', None),
        (_with(boot_ms=0), None),
        (_with(boot_ms=1.5), None),
        (_with(first_seq=3), None),  # numbers with no events
        (_with(last_seq=5), None),  # taken as stored, five events never sent would be let go
        (_with({"unix_ms": 5, "event": "insert"}, last_seq=2), None),  # one event said, two numbered
        (_with({"unix_ms": 5, "event": "insert"}, first_seq=2, last_seq=1), None),
        (_with(evicted=1797862893000), (1797862893000, 0, [])),
        (_with({"unix_ms": 5, "event": "insert"}, first=9), (0, 0, [{"seq": 9, "editor": 1}])),
        (_with({"unix_ms": 5, "event": "shown", "plugin": "x"}), (0, 1, [])),  # no such kind
        (_with({"unix_ms": True, "event": "insert"}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "insert", "editor": 0}), (0, 1, [])),  # from no editor
        (_with({"unix_ms": 5, "event": "insert", "seq": "1"}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "show"}), (0, 1, [])),  # whose suggestion is not known
        (_with({"unix_ms": 5, "event": "show", "plugin": "co\npilot"}), (0, 0, [{"plugin": "co?pilot"}])),
        (_with({"unix_ms": 5, "event": "request", "plugin": "x"}), (0, 1, [])),  # what asked is not said
        (_with({"unix_ms": 5, "event": "request", "plugin": "x", "trigger": "Doc Change"}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "request", "plugin": "x", "trigger": ""}), (0, 0, [{"trigger": ""}])),
        (_with({"unix_ms": 5, "event": "change", "chars_change": 1}), (0, 1, [])),
        (_with({**_DRAWN, "boxes": [[1, 1, 1, 1]] * 5, "lines": 1}), (0, 1, [])),
        (_with({**_DRAWN, "line_height": 0, "lines": 1}), (0, 1, [])),
        (_with({**_DRAWN, "chars": -1, "lines": 1}), (0, 1, [])),
        (_with({**_DRAWN, "boxes": [[1, 1, 0, 1]], "lines": 1}), (0, 1, [])),
        (_with({**_DRAWN, "lines": 1}), (0, 0, [{"boxes": [], "chars": 9}])),  # out of sight: drawn nowhere
        (_with({**_DRAWN, "screen": [0, 0, 0, 0], "lines": 1}), (0, 1, [])),  # on no display
        (_with(_DRAWN), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "change", "chars_change": 1.5, "trigger": "DocumentChange"}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "hide", "reason": "ESCAPE PRESSED"}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "hide", "reason": "X" * 81}), (0, 1, [])),
        (_with({"unix_ms": 5, "event": "hide", "reason": "focus_lost"}), (0, 0, [{"reason": "FOCUS_LOST"}])),
        (_with({"unix_ms": 5, "event": "insert"}, {"unix_ms": 6, "event": "hide"}), (0, 1, [{"event": "insert"}])),
    ],
)
def test_bridge_reports_inline_suggestion_events_or_nothing(tmp_path, monkeypatch, reply, expected):
    monkeypatch.chdir(tmp_path)
    directory = Path("private")
    directory.mkdir(mode=0o700)
    path = directory / "bridge.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)
    received = []

    def serve():
        with server:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(100))
                conn.sendall(reply.encode("ascii"))

    thread = threading.Thread(target=serve)
    thread.start()
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: path)
    got = codegrits_control.suggestion_events(1797862000000, 40, 1797862400000)
    thread.join(timeout=3)
    # the events up to 40 were stored, and those from before the session are not wanted: let them go
    assert received == [b"suggestions 1797862000000 40 1797862400000\n"]
    if expected is None:
        assert got is None
    elif expected == "all kinds":  # each kind with its own fields only: never the suggestion's text
        assert got["evicted_until_ms"] == 0 and got["rejected"] == 0 and got["boot_ms"] == 1797862000000
        assert (got["first_seq"], got["last_seq"]) == (41, 47)
        assert got["events"] == [
            {
                "seq": 41,
                "unix_ms": 1797862893000,
                "editor": 2,
                "event": "request",
                "plugin": "com.github.copilot",
                "trigger": "DocumentChange",
            },
            {"seq": 42, "unix_ms": 1797862893400, "editor": 2, "event": "show", "plugin": "com.github.copilot"},
            {
                "seq": 43,
                "unix_ms": 1797862893420,
                "editor": 2,
                "event": "drawn",
                "boxes": [[400, 300, 520, 22], [380, 322, 300, 44]],
                "screen": [0, 0, 2560, 1440],
                "line_height": 22,
                "chars": 61,
                "lines": 3,
            },
            {
                "seq": 44,
                "unix_ms": 1797862893900,
                "editor": 2,
                "event": "change",
                "trigger": "InsertNextWord",
                "chars_change": 2,
            },
            {"seq": 45, "unix_ms": 1797862894000, "editor": 2, "event": "switch"},
            {"seq": 46, "unix_ms": 1797862894500, "editor": 2, "event": "insert"},
            {"seq": 47, "unix_ms": 1797862894510, "editor": 2, "event": "hide", "reason": "SELECTED"},
        ]
    else:
        evicted, rejected, kept = expected
        assert (got["evicted_until_ms"], got["rejected"], len(got["events"])) == (evicted, rejected, len(kept))
        for event, fields in zip(got["events"], kept):
            assert fields.items() <= event.items()


def test_suggestion_events_are_none_without_intellij(tmp_path, monkeypatch):
    monkeypatch.setattr(codegrits_control, "_socket_path", lambda: tmp_path / "missing.sock")
    assert codegrits_control.suggestion_events() is None
