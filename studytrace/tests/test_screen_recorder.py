import signal
import subprocess

import pytest

from studytrace import screen_recorder
from studytrace.screen_recorder import _stop_capture


class FakeProcess:
    def __init__(self, waits):
        self.waits = iter(waits)
        self.calls = []

    def poll(self):
        return None

    def send_signal(self, signum):
        self.calls.append(("signal", signum))

    def terminate(self):
        self.calls.append(("terminate",))

    def kill(self):
        self.calls.append(("kill",))

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        result = next(self.waits)
        if isinstance(result, BaseException):
            raise result
        return result


def timeout(seconds):
    return subprocess.TimeoutExpired("screencapture", seconds)


def test_screen_stop_allows_graceful_movie_finalization():
    process = FakeProcess([0])

    _stop_capture(process)

    assert process.calls == [("signal", signal.SIGINT), ("wait", 10)]


def test_screen_stop_escalates_only_after_graceful_stop_times_out():
    process = FakeProcess([timeout(10), 0])

    _stop_capture(process)

    assert process.calls == [("signal", signal.SIGINT), ("wait", 10), ("terminate",), ("wait", 3)]


def test_screen_stop_kills_a_child_that_ignores_both_stop_signals():
    process = FakeProcess([timeout(10), timeout(3), -signal.SIGKILL])

    _stop_capture(process)

    assert process.calls == [
        ("signal", signal.SIGINT),
        ("wait", 10),
        ("terminate",),
        ("wait", 3),
        ("kill",),
        ("wait", None),
    ]


def test_screen_stop_does_nothing_when_the_process_already_exited():
    process = FakeProcess([])
    process.poll = lambda: 0

    _stop_capture(process)

    assert process.calls == []


def test_screen_stop_treats_a_vanished_process_as_stopped():
    process = FakeProcess([ProcessLookupError()])

    _stop_capture(process)

    assert process.calls == [("signal", signal.SIGINT), ("wait", 10)]


# ---- the recorder process itself -----------------------------------------------------------


class CaptureProcess:
    pid = 4242

    def __init__(self, startup_returncode=None, final_code=0):
        self.startup_returncode = startup_returncode
        self.final_code = final_code
        self.returncode = startup_returncode
        self.calls = []
        self.waited = False

    def poll(self):
        return self.final_code if self.waited else self.startup_returncode

    def wait(self, timeout=None):
        self.calls.append("wait")
        self.waited = True
        self.returncode = self.final_code
        return self.final_code


def invoke_main(monkeypatch, argv):
    monkeypatch.setattr(screen_recorder.sys, "argv", ["screen_recorder", "--legacy", *argv])
    return screen_recorder.main()


def test_screen_recorder_writes_ready_and_removes_it_when_the_capture_ends(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    process = CaptureProcess(final_code=0)
    spawned, handlers = [], {}
    monkeypatch.setattr(screen_recorder.time, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_recorder.subprocess, "Popen", lambda argv: spawned.append(argv) or process)
    monkeypatch.setattr(screen_recorder.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    assert invoke_main(monkeypatch, ["--display", "2", "--out", str(out), "--ready", str(ready)]) == 0

    assert spawned == [["/usr/sbin/screencapture", "-v", "-x", "-C", "-D2", str(out)]]
    assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
    assert not ready.exists()  # removed after the capture finished
    assert process.calls == ["wait"]


def test_screen_recorder_signal_stops_capture_from_the_main_loop(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    handlers, stopped, calls = {}, [], []

    class SignalledProcess(CaptureProcess):
        returncode = 0

        def __init__(self):
            super().__init__(final_code=0)
            self.returncode = 0
            self.stopped = self.signalled = False

        def poll(self):
            return self.returncode if self.stopped else None

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            if not self.signalled:
                self.signalled = True
                handlers[signal.SIGTERM](signal.SIGTERM, None)  # delivered while wait holds the subprocess lock
                raise subprocess.TimeoutExpired("screencapture", timeout)
            return self.returncode

    process = SignalledProcess()
    monkeypatch.setattr(screen_recorder.time, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_recorder.subprocess, "Popen", lambda argv: process)
    monkeypatch.setattr(screen_recorder.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    def stop_capture(proc):
        stopped.append(proc)
        proc.stopped = True

    monkeypatch.setattr(screen_recorder, "_stop_capture", stop_capture)

    assert invoke_main(monkeypatch, ["--display", "1", "--out", str(out), "--ready", str(ready)]) == 0
    assert calls == [("wait", 0.2)]
    assert stopped == [process]  # the handler only flagged; the main loop did the waiting
    assert not ready.exists()


def test_screen_recorder_reports_a_startup_exit_without_ready(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    process = CaptureProcess(startup_returncode=1)
    monkeypatch.setattr(screen_recorder.time, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_recorder.subprocess, "Popen", lambda argv: process)
    monkeypatch.setattr(screen_recorder.signal, "signal", lambda *a: None)

    with pytest.raises(RuntimeError, match="Screen Recording permission"):
        invoke_main(monkeypatch, ["--display", "1", "--out", str(out), "--ready", str(ready)])
    assert not ready.exists()


def test_screen_recorder_refuses_to_overwrite_an_existing_recording(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    out.write_bytes(b"earlier recording")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        invoke_main(monkeypatch, ["--display", "1", "--out", str(out), "--ready", str(ready)])
    assert out.read_bytes() == b"earlier recording"


def test_screen_recorder_requires_macos(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    monkeypatch.setattr(screen_recorder.sys, "platform", "linux")

    with pytest.raises(RuntimeError, match="requires macOS"):
        invoke_main(monkeypatch, ["--display", "1", "--out", str(out), "--ready", str(ready)])
