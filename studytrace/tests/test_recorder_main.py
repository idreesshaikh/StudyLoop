import json
import signal

import pytest

from studytrace import recorder_main
from studytrace.clocks import ClockPair
from studytrace.gaze_recorder import GazeDiskError, RecordingSummary

SUMMARY = RecordingSummary(
    n_samples=180,
    n_missing=3,
    missing_pct=1.7,
    effective_rate_hz=59.9,
    duration_s=3.0,
    n_chunks=3,
    status="complete",
)


class FakeSource:
    instances = []

    def __init__(self, address=None, rate_hz=0):
        self.address = address
        self.rate_hz = rate_hz
        FakeSource.instances.append(self)

    def device_info(self):
        return {"model": "Fake Spark", "serial": "X"}

    def now_us(self):
        return 123


def setup(monkeypatch, run):
    handlers, seen = {}, {}

    def fake_run(out_dir, source, metadata, stop_event, flush_interval, after_stop=None, restore=None, clock=None):
        seen.update(
            out_dir=out_dir,
            source=source,
            metadata=metadata,
            stop_event=stop_event,
            flush_interval=flush_interval,
            after_stop=after_stop,
            restore=restore,
            clock=clock,
        )
        if after_stop is not None:
            after_stop()
        return run(seen)

    monkeypatch.setattr(recorder_main, "TittaPyGazeSource", FakeSource)
    monkeypatch.setattr(recorder_main, "run", fake_run)
    monkeypatch.setattr(recorder_main, "paired_clock_reads", lambda now: ClockPair(1_000, 500, 20))
    monkeypatch.setattr(recorder_main, "software_versions", lambda: {"studytrace": "test"})
    monkeypatch.setattr(recorder_main.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))
    return handlers, seen


def invoke(argv):
    return recorder_main.main(argv)


def test_recorder_main_writes_metadata_clock_end_and_a_complete_summary(tmp_path, monkeypatch, capsys):
    handlers, seen = setup(monkeypatch, lambda seen: SUMMARY)

    code = invoke(["--out", str(tmp_path), "--flush-interval", "0.5"])

    assert code == 0
    assert json.loads(capsys.readouterr().out)["status"] == "complete"
    assert seen["out_dir"] == tmp_path and seen["flush_interval"] == 0.5
    assert seen["metadata"]["device"] == {"model": "Fake Spark", "serial": "X"}
    assert seen["metadata"]["software_versions"] == {"studytrace": "test"}
    assert seen["metadata"]["clock_start"] == {"wall_ns": 1_000, "device_us": 500, "uncertainty_ns": 20}
    assert json.loads((tmp_path / "clock_end.json").read_text())["wall_ns"] == 1_000
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}


def test_recorder_main_stops_on_sigint_and_sigterm(tmp_path, monkeypatch):
    handlers, seen = setup(monkeypatch, lambda seen: SUMMARY)

    invoke(["--out", str(tmp_path), "--flush-interval", "0.5"])

    for signum in (signal.SIGINT, signal.SIGTERM):
        assert not seen["stop_event"].is_set()
        handlers[signum](signum, None)
        assert seen["stop_event"].is_set()
        seen["stop_event"].clear()


def test_recorder_main_exits_1_for_an_interrupted_recording(tmp_path, monkeypatch, capsys):
    interrupted = RecordingSummary(10, 0, 0.0, 60.0, 0.2, 1, "interrupted")
    setup(monkeypatch, lambda seen: interrupted)

    assert invoke(["--out", str(tmp_path), "--flush-interval", "0.5"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "interrupted"


def test_recorder_main_reports_a_disk_error_as_json_and_exits_2(tmp_path, monkeypatch, capsys):
    def fail(seen):
        raise GazeDiskError("disk full", SUMMARY)

    setup(monkeypatch, fail)

    assert invoke(["--out", str(tmp_path), "--flush-interval", "0.5"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "disk full" and payload["summary"]["n_samples"] == 180


def test_recorder_main_passes_a_requested_tracker_address(tmp_path, monkeypatch):
    setup(monkeypatch, lambda seen: SUMMARY)
    FakeSource.instances.clear()

    invoke(["--out", str(tmp_path), "--flush-interval", "0.5", "--address", "aa:bb"])

    assert FakeSource.instances[-1].address == "aa:bb"


def test_recorder_main_passes_the_sampling_rate_and_by_default_keeps_the_trackers(tmp_path, monkeypatch):
    setup(monkeypatch, lambda seen: SUMMARY)
    FakeSource.instances.clear()

    invoke(["--out", str(tmp_path), "--flush-interval", "0.5", "--gaze-rate", "250"])
    invoke(["--out", str(tmp_path), "--flush-interval", "0.5"])

    assert [source.rate_hz for source in FakeSource.instances] == [250, 0]


@pytest.mark.parametrize("missing", ["--out", "--flush-interval"])
def test_recorder_main_requires_its_arguments(missing):
    argv = ["--out", "x", "--flush-interval", "1"]
    index = argv.index(missing)
    del argv[index : index + 2]
    with pytest.raises(SystemExit) as exc:
        recorder_main.main(argv)
    assert exc.value.code == 2


def test_after_an_outage_the_recorder_puts_the_sessions_own_calibration_back(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from studytrace import tracker_calibration

    handlers, seen = setup(monkeypatch, lambda seen: SUMMARY)
    blob = tmp_path / "calibration_raw" / "calibration_tracker_calibration.bin"
    monkeypatch.setattr(tracker_calibration, "load_session_calibration", lambda folder: SimpleNamespace(file=blob))
    calls = []
    monkeypatch.setattr(
        tracker_calibration, "run_tool", lambda args, timeout: calls.append((args, timeout)) or {"reapplied": True}
    )
    invoke(["--out", str(tmp_path / "gaze"), "--flush-interval", "0.5"])
    assert seen["clock"]() == {"wall_ns": 1_000, "device_us": 500, "uncertainty_ns": 20}  # the minute pairs
    assert seen["restore"]() == {"reapplied": True}
    assert calls == [(["ensure", "--blob", str(blob)], recorder_main.RESTORE_TIMEOUT_S)]


def test_a_simulated_tracker_has_no_calibration_to_restore(tmp_path, monkeypatch):
    handlers, seen = setup(monkeypatch, lambda seen: SUMMARY)
    monkeypatch.setenv("STUDYTRACE_SIMULATE", "synthetic")
    invoke(["--out", str(tmp_path / "gaze"), "--flush-interval", "0.5"])
    assert seen["restore"] is None


def test_the_simulated_tracker_records_the_display_area_its_calibration_stored(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYTRACE_SIMULATE", "synthetic")
    session = tmp_path / "P900" / "S01"
    (session / "gaze").mkdir(parents=True)
    (session / "calibration.json").write_text(json.dumps({"device": {"display_area_mm": [597.0, 336.0]}}))
    seen = setup(monkeypatch, lambda seen: SUMMARY)[1]

    invoke(["--out", str(session / "gaze"), "--flush-interval", "0.5"])

    assert seen["metadata"]["device"]["model"] == "Simulated tracker"
    assert seen["metadata"]["device"]["display_area_mm"] == [597.0, 336.0]  # what fixations and replay read


def test_the_app_that_runs_the_recorder_is_among_the_versions(monkeypatch):
    from studytrace.versions import software_versions

    monkeypatch.setenv("STUDYGAZE_VERSION", "0.4.0")
    assert software_versions()["studygaze"] == "0.4.0"
    monkeypatch.delenv("STUDYGAZE_VERSION")
    assert "studygaze" not in software_versions()
