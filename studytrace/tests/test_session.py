import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from helpers_config import make_config

from studytrace.agent_transcripts import NOTHING
from studytrace.gaze_recorder import consolidate
from studytrace.paths import SessionExistsError
from studytrace.session import (
    InsufficientDiskError,
    RecorderNotReady,
    SessionServices,
    _wait_for_codegrits_output,
    gaze_status,
    recover_session,
    start_session,
    stop_session,
)

FIX = Path(__file__).parent / "fixtures"
START_MS = 1_794_569_000_000
FLASH_START = [1_794_569_000_100_000_000 + i * 100_000_000 for i in range(6)]
FLASH_END = [1_794_569_900_000_000_000 + i * 100_000_000 for i in range(6)]


def write_chunk(gaze_dir: Path, n: int = 120):
    gaze_dir.mkdir(parents=True, exist_ok=True)
    ts = (1_000_000 + np.arange(n) * 16_667).astype(np.int64)
    valid = np.ones(n, dtype=bool)
    with open(gaze_dir / "chunk_000001.npz", "wb") as f:
        np.savez(
            f,
            system_time_stamp=ts,
            device_time_stamp=ts + 5,
            left_gaze_point_valid=valid,
            right_gaze_point_valid=valid,
            left_gaze_point_on_display_area_x=np.full(n, 0.5, np.float32),
            left_gaze_point_on_display_area_y=np.full(n, 0.5, np.float32),
            right_gaze_point_on_display_area_x=np.full(n, 0.5, np.float32),
            right_gaze_point_on_display_area_y=np.full(n, 0.5, np.float32),
        )


class Fake:
    """Stands in for processes, the flash, the clock and the disk."""

    def __init__(
        self,
        free_gb=500.0,
        streams=True,
        now_ms=START_MS,
        flash_fails_at=None,
        kill_needed=False,
        display=(1, 3840, 2160),
    ):
        self.spawned, self.terminated, self.flashes = [], [], 0
        self.free_gb, self.streams, self.now, self.flash_fails_at = free_gb, streams, now_ms, flash_fails_at
        self.kill_needed, self.display_value = kill_needed, display
        self.alive = set()
        self._pid = 900_000

    def spawn(self, argv, log_path, on_spawn=None):
        pid, self._pid = self._pid, self._pid + 1
        self.spawned.append((list(argv), pid))
        self.alive.add(pid)
        if on_spawn is not None:
            on_spawn(pid)
        if "studytrace.recorder_main" in argv and self.streams:
            out = Path(argv[argv.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "recording_meta.json").write_text(
                json.dumps({"device": {"model": "Some Tracker", "serial": "TPE01-TEST"}})
            )
            if self.streams is True:  # "meta_only": the recorder started but no gaze ever reached the disk
                write_chunk(out)
        return pid

    def terminate(self, pid, timeout_s):
        if pid not in self.alive:  # like the real one: a process that is already gone needs nothing
            return True
        self.terminated.append(pid)
        self.alive.discard(pid)
        for argv, p in self.spawned:
            if p == pid and "studytrace.recorder_main" in argv:  # the real recorder consolidates when told to stop
                out = Path(argv[argv.index("--out") + 1])
                if any(out.glob("chunk_*.npz")) and not self.kill_needed:  # one that is killed writes no ending
                    (out / "summary.json").write_text(json.dumps({"n_samples": 120, "status": "complete"}))
                    (out / "clock_end.json").write_text(
                        json.dumps({"wall_ns": START_MS * 1_000_000, "device_us": 1_000_000, "uncertainty_ns": 0})
                    )
                    consolidate(out)
                return not self.kill_needed
        return True

    def flash(self, display_index):
        self.flashes += 1
        if self.flash_fails_at == self.flashes:
            raise OSError("the display went away")
        return FLASH_START if self.flashes == 1 else FLASH_END

    def services(self) -> SessionServices:
        return SessionServices(
            spawn=self.spawn,
            terminate=self.terminate,
            flash=self.flash,
            is_alive=lambda pid: pid in self.alive,
            free_bytes=lambda path: int(self.free_gb * 1e9),
            now_ms=lambda: self.now,
            display=lambda cfg: self.display_value,
        )


def cfg(tmp_path: Path, **quality):
    base = make_config()
    codegrits = replace(base.codegrits, output_root=tmp_path / "codegrits_out", ide_bundle_id="com.example.ide")
    return make_config(codegrits=codegrits, **{"ready_timeout_s": 0.3, **quality})


def begin(tmp_path, fake=None, participant="P000", session="S01"):
    fake = fake or Fake()
    handle = start_session(
        participant, session, cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=fake.services()
    )
    return fake, handle


def session_dir(tmp_path) -> Path:
    return tmp_path / "recordings" / "P000" / "S01"


def test_screen_capture_surrounds_both_flashes_and_is_stopped(tmp_path):
    fake = Fake()
    services = fake.services()
    calls = []
    original_flash, original_terminate = services.flash, services.terminate

    def start_screen(sd, display, timeout):
        calls.append("screen start")
        pid = fake.spawn(["studytrace.screen_recorder"], sd / "logs" / "screen.log")
        (sd / "screen.mov").write_bytes(b"video")
        return pid

    def flash(display):
        calls.append("flash")
        return original_flash(display)

    def terminate(pid, timeout):
        if pid == screen_pid[0]:
            calls.append("screen stop")
        return original_terminate(pid, timeout)

    services.start_screen = start_screen
    services.flash = flash
    screen_pid = [None]
    services.terminate = terminate
    handle = start_session("P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=services)
    screen_pid[0] = json.loads((handle.session_dir / "session.json").read_text())["pids"]["screen"]
    stop_session(handle.session_dir, cfg(tmp_path), services=services)
    assert calls == ["screen start", "flash", "flash", "screen stop"]


def test_failed_screen_start_never_shows_start_flash(tmp_path):
    fake = Fake()
    services = fake.services()

    def fail(*args):
        raise RecorderNotReady("screen failed")

    services.start_screen = fail
    with pytest.raises(RecorderNotReady, match="screen failed"):
        start_session("P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=services)
    assert fake.flashes == 0 and not fake.alive


def test_session_does_not_start_or_stop_codegrits(tmp_path):
    fake = Fake()
    services = fake.services()
    events = []
    config = cfg(tmp_path)

    def start(_cfg):
        events.append("start")

    def stop(_cfg):
        events.append("stop")
        run = config.codegrits.output_root / str(START_MS + 10)
        run.mkdir(parents=True)
        (run / "ide_tracking.xml").write_text("<ide_tracking></ide_tracking>")
        (run / "eye_tracking.xml").write_text("<eye_tracking></eye_tracking>")

    services.start_codegrits = start
    services.stop_codegrits = stop
    handle = start_session("P000", "S01", config, 65, root=tmp_path / "recordings", services=services)
    fake.now += 1000
    summary = stop_session(handle.session_dir, config, services=services)
    assert events == []
    assert summary.codegrits_runs == []


def test_opt_in_starts_and_stops_codegrits_and_copies_output(tmp_path):
    fake = Fake()
    services = fake.services()
    config = cfg(tmp_path)
    calls = []
    services.check_codegrits = lambda cfg: calls.append("check")
    services.start_codegrits = lambda cfg: calls.append("start")

    def stop(cfg):
        calls.append("stop")
        run = cfg.codegrits.output_root / str(START_MS + 10)
        run.mkdir(parents=True)
        (run / "ide_tracking.xml").write_text("<ide_tracking></ide_tracking>")
        (run / "eye_tracking.xml").write_text("<eye_tracking></eye_tracking>")

    services.stop_codegrits = stop
    services.codegrits_ide = lambda: "com.jetbrains.pycharm"
    handle = start_session(
        "P000", "S01", config, 65, root=tmp_path / "recordings", services=services, with_codegrits=True
    )
    # the IDE CodeGRITS runs in, not the one in config.toml
    assert json.loads((handle.session_dir / "metadata.json").read_text())["ide"] == "com.jetbrains.pycharm"
    foreground = next(argv for argv, _ in fake.spawned if "studytrace.foreground" in argv)
    assert foreground[foreground.index("--ide-bundle") + 1] == "com.jetbrains.pycharm"
    fake.now += 1000
    summary = stop_session(handle.session_dir, config, services=services)
    assert calls == ["check", "start", "stop"]
    assert summary.codegrits_runs == [str(START_MS + 10)]


def test_codegrits_gaze_held_in_intellij_is_counted_down_before_the_heap_fills(tmp_path):
    """CodeGRITS keeps its gaze in IntelliJ's heap until it stops; at 60 Hz up to about 0.61 GB an hour."""
    from studytrace.session import CODEGRITS_BYTES_PER_SAMPLE

    fake = Fake()
    services = fake.services()
    config = cfg(tmp_path)
    heap = {"live": 600_000_000, "limit": 2 * 1024**3}
    services.check_codegrits = lambda cfg: None
    services.start_codegrits = lambda cfg: None
    services.stop_codegrits = lambda cfg: None
    services.codegrits_memory = lambda: (heap["live"], heap["limit"])
    services.codegrits_rate = lambda: 60.0
    handle = start_session(
        "P000", "S01", config, 65, root=tmp_path / "recordings", services=services, with_codegrits=True
    )
    per_minute = CODEGRITS_BYTES_PER_SAMPLE * 60.0 * 60
    full = 0.9 * heap["limit"]
    assert handle.codegrits_minutes == int((full - heap["live"]) / per_minute)  # about 2 h 11 min

    def problems(live):
        heap["live"] = live
        fake.now += 5000
        write_status(handle.session_dir, fake.now)
        return [
            p for p in gaze_status(handle.session_dir, config, services=services)["problems"] if "JetBrains IDE" in p
        ]

    assert problems(full - 60 * per_minute) == []
    assert problems(full - 25.5 * per_minute) == [
        "CodeGRITS will fill the JetBrains IDE's memory in about 25 minutes. Stop the session by then to save its gaze."
    ]
    assert problems(full) == [
        "The JetBrains IDE's memory is nearly full. CodeGRITS keeps its gaze there until the session stops: stop now to save it."
    ]

    def gone():
        raise OSError("IntelliJ quit")

    services.codegrits_memory = gone  # a reading that fails is no problem of the recording
    assert problems(full) == []


def test_a_bridge_without_heap_readings_starts_codegrits_as_before(tmp_path):
    fake = Fake()
    services = fake.services()
    services.check_codegrits = lambda cfg: None
    services.start_codegrits = lambda cfg: None
    services.stop_codegrits = lambda cfg: None
    services.codegrits_memory = lambda: None
    handle = start_session(
        "P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=services, with_codegrits=True
    )
    assert handle.codegrits_minutes is None
    assert "codegrits_memory" not in json.loads((handle.session_dir / "session.json").read_text())
    # The foreground logger also logs IntelliJ's layout through the bridge; without CodeGRITS it does not.
    argv = next(argv for argv, _ in fake.spawned if "studytrace.foreground" in argv)
    assert argv[argv.index("--ide-bundle") + 1] == "com.example.ide"
    assert argv[argv.index("--ide-layout") + 1] == str(handle.session_dir / "ide_layout.jsonl")
    assert argv[argv.index("--suggestions") + 1] == str(handle.session_dir / "suggestions.jsonl")
    plain, _ = begin(tmp_path, participant="P001")
    plain_argv = next(argv for argv, _ in plain.spawned if "studytrace.foreground" in argv)
    assert "--ide-layout" not in plain_argv and "--suggestions" not in plain_argv
    # The windows on the participant display are logged in every session, found as the recorder finds that display.
    assert (
        argv[argv.index("--display-name") + 1] == plain_argv[plain_argv.index("--display-name") + 1] == "DELL P2725QE"
    )
    assert argv[argv.index("--windows") + 1] == str(handle.session_dir / "windows.jsonl")


def test_opt_in_permission_failure_does_not_start_recording(tmp_path):
    fake = Fake()
    services = fake.services()

    def deny(cfg):
        raise RuntimeError("Accessibility denied")

    services.check_codegrits = deny
    services.start_codegrits = lambda cfg: None
    services.stop_codegrits = lambda cfg: None
    with pytest.raises(RuntimeError, match="Accessibility denied"):
        start_session(
            "P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=services, with_codegrits=True
        )
    assert not fake.spawned and fake.flashes == 0


# ---- the gaze sampling rate ----------------------------------------------------------------


def calibrated_at(tmp_path, rate_hz):
    folder = session_dir(tmp_path)
    folder.mkdir(parents=True)
    (folder / "calibration.json").write_text(json.dumps({"device": {"frequency_hz": rate_hz}, "accepted": True}))


def with_rate(tmp_path, rate_hz):
    config = cfg(tmp_path)
    return replace(config, capture=replace(config.capture, gaze_rate_hz=rate_hz))


def recorder_rate(fake):
    argv = next(argv for argv, _ in fake.spawned if "studytrace.recorder_main" in argv)
    return argv[argv.index("--gaze-rate") + 1] if "--gaze-rate" in argv else None


@pytest.mark.parametrize(
    ("chosen", "calibrated", "recorded"),
    [(250, None, "250"), (0, 120.0, "120"), (120, 120.0, "120"), (0, None, None)],
    ids=["chosen", "calibrated", "both, the same", "neither: the tracker's own"],
)
def test_the_recorder_holds_the_rate_the_session_was_calibrated_or_set_at(tmp_path, chosen, calibrated, recorded):
    if calibrated:
        calibrated_at(tmp_path, calibrated)
    fake = Fake()
    start_session(
        "P000", "S01", with_rate(tmp_path, chosen), 65.0, root=tmp_path / "recordings", services=fake.services()
    )
    assert recorder_rate(fake) == recorded


def test_a_rate_other_than_the_calibrations_is_refused_before_anything_runs(tmp_path):
    calibrated_at(tmp_path, 120.0)
    fake = Fake()
    with pytest.raises(ValueError, match="calibrated at 120 Hz but is set to record at 250 Hz. Calibrate it again"):
        start_session(
            "P000", "S01", with_rate(tmp_path, 250), 65.0, root=tmp_path / "recordings", services=fake.services()
        )
    assert fake.spawned == [] and fake.flashes == 0


def codegrits_at(fake, rate_hz):
    services = fake.services()
    services.check_codegrits = services.start_codegrits = services.stop_codegrits = lambda cfg: None
    services.codegrits_rate = lambda: rate_hz
    return services


def test_codegrits_set_to_another_rate_is_refused_before_anything_runs(tmp_path):
    """CodeGRITS sets the tracker to its own rate when it starts, and the tracker has one rate for every program."""
    calibrated_at(tmp_path, 120.0)
    fake = Fake()
    with pytest.raises(ValueError, match="CodeGRITS is set to record at 60 Hz, but this session records at 120 Hz"):
        start_session(
            "P000",
            "S01",
            cfg(tmp_path),
            65,
            root=tmp_path / "recordings",
            services=codegrits_at(fake, 60.0),
            with_codegrits=True,
        )
    assert fake.spawned == [] and fake.flashes == 0


def test_codegrits_at_the_sessions_rate_starts(tmp_path):
    calibrated_at(tmp_path, 120.0)
    fake = Fake()
    start_session(
        "P000",
        "S01",
        cfg(tmp_path),
        65,
        root=tmp_path / "recordings",
        services=codegrits_at(fake, 120.0),
        with_codegrits=True,
    )
    assert recorder_rate(fake) == "120"


def test_a_recorder_that_exits_at_start_says_why(tmp_path):
    fake = Fake(streams=False)
    services = fake.services()

    def spawn(argv, log_path, on_spawn=None):
        pid = fake.spawn(argv, log_path, on_spawn)
        if "studytrace.recorder_main" in argv:
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            Path(log_path).write_text(
                "Traceback (most recent call last):\n  ...\n"
                "ValueError: The Tobii Pro Fusion does not record at 90 Hz. It offers 60, 120, 250 Hz.\n\n"
            )
            fake.alive.discard(pid)
        return pid

    services.spawn = spawn
    with pytest.raises(RecorderNotReady, match=r"exited while starting \(ValueError: The Tobii Pro Fusion does not"):
        start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=services)


# ---- start ---------------------------------------------------------------------------------


def test_start_refuses_an_existing_session_and_starts_nothing(tmp_path):
    existing = session_dir(tmp_path) / "gaze"
    existing.mkdir(parents=True)
    (existing / "chunk_000001.npz").write_bytes(b"raw data")
    fake = Fake()
    with pytest.raises(SessionExistsError):
        start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=fake.services())
    assert fake.spawned == [] and fake.flashes == 0
    assert (existing / "chunk_000001.npz").read_bytes() == b"raw data"


def test_start_refuses_when_disk_space_is_low_and_creates_nothing(tmp_path):
    fake = Fake(free_gb=3.0)
    with pytest.raises(InsufficientDiskError, match="free"):
        start_session(
            "P000", "S01", cfg(tmp_path, min_free_gb=10.0), 65.0, root=tmp_path / "recordings", services=fake.services()
        )
    assert fake.spawned == [] and not (tmp_path / "recordings" / "P000").exists()


def test_start_reuses_a_folder_that_holds_only_calibration_files(tmp_path):
    cal = session_dir(tmp_path)
    cal.mkdir(parents=True)
    (cal / "calibration.json").write_text('{"accepted": true}')
    (cal / "calibration_2.json").write_text(
        '{"accepted": false}'
    )  # a rejected first attempt must not block the session
    (cal / "validation_pre.json").write_text("{}")
    begin(tmp_path)
    assert (cal / "calibration.json").read_text() == '{"accepted": true}' and (cal / "metadata.json").exists()


def test_start_flashes_first_then_spawns_recorder_and_foreground_logger(tmp_path):
    fake, handle = begin(tmp_path)
    sd = handle.session_dir
    argvs = {m: argv for argv, _ in fake.spawned for m in argv if m.startswith("studytrace.")}
    assert set(argvs) == {"studytrace.foreground", "studytrace.recorder_main"}
    assert (
        argvs["studytrace.foreground"][argvs["studytrace.foreground"].index("--poll-hz") + 1] == "4.0"
    )  # from the config
    events = [json.loads(line) for line in (sd / "events.jsonl").read_text().splitlines()]
    assert events[0]["name"] == "SYNC_MARKER_START" and json.loads(events[0]["note"])["flash_ns"] == FLASH_START
    session_json = json.loads((sd / "session.json").read_text())
    assert set(session_json["pids"]) == {"recorder", "foreground"} and session_json["start_unix_ms"] == START_MS
    meta = json.loads((sd / "metadata.json").read_text())
    assert (
        meta["flash_start_ns"] == FLASH_START
        and meta["viewing_distance_cm"] == 65.0
        and meta["display_px"] == [3840, 2160]
    )


def test_start_metadata_contains_no_paths_or_personal_data(tmp_path):
    _, handle = begin(tmp_path)
    text = (handle.session_dir / "metadata.json").read_text()
    assert str(tmp_path) not in text and "/Users/" not in text and str(Path.home()) not in text
    assert "studytrace" in json.loads(text)["software_versions"]  # StudyTrace's own version is recorded


@pytest.mark.parametrize(
    "streams", [False, "meta_only"], ids=["recorder never starts", "recorder starts but no gaze reaches the disk"]
)
def test_start_is_ready_only_when_gaze_is_on_disk_and_cleans_up_when_it_is_not(tmp_path, streams):
    fake = Fake(streams=streams)
    with pytest.raises(RecorderNotReady):
        start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=fake.services())
    assert len(fake.terminated) == len(fake.spawned) == 2  # nothing is left running
    sd = session_dir(tmp_path)
    assert (
        not (sd / "session.json").exists()
        and not (sd / "metadata.json").exists()
        and not (sd / "events.jsonl").exists()
    )
    begin(tmp_path, Fake())  # the same session id can be started again


def test_a_failed_start_removes_the_logs_the_foreground_logger_made_so_the_id_can_be_used_again(tmp_path):
    fake = Fake(streams=False)  # the recorder never reports gaze on disk
    services = fake.services()
    services.check_codegrits = services.start_codegrits = services.stop_codegrits = lambda cfg: None
    services.codegrits_memory = lambda: None
    made = []

    def spawn(argv, log_path, on_spawn=None):
        if "studytrace.foreground" in argv:  # as the logger does at once: each of its logs, empty
            for flag in ("--out", "--windows", "--ide-layout", "--suggestions"):
                made.append(Path(argv[argv.index(flag) + 1]))
                made[-1].write_text("")
        return fake.spawn(argv, log_path, on_spawn)

    services.spawn = spawn
    with pytest.raises(RecorderNotReady):
        start_session(
            "P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=services, with_codegrits=True
        )
    assert [path.name for path in made] == [
        "foreground.jsonl",
        "windows.jsonl",
        "ide_layout.jsonl",
        "suggestions.jsonl",
    ]
    assert not any(path.exists() for path in made)


def test_a_flash_failure_at_start_leaves_nothing_running_and_the_id_reusable(tmp_path):
    fake = Fake(flash_fails_at=1)
    with pytest.raises(OSError, match="display went away"):
        start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=fake.services())
    assert fake.spawned == [] and fake.alive == set()
    assert not (session_dir(tmp_path) / "metadata.json").exists()
    begin(tmp_path, Fake())


def test_a_display_problem_is_reported_before_anything_is_created(tmp_path):
    fake = Fake()
    fake.display_value = None  # services.display will raise below
    services = fake.services()

    def no_monitor(cfg_):
        raise ValueError("no connected display matches display.name")

    services.display = no_monitor
    with pytest.raises(ValueError, match="no connected display"):
        start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=services)
    assert not (tmp_path / "recordings" / "P000").exists() and fake.spawned == []


def test_start_terminates_a_child_if_its_pid_cannot_be_saved(tmp_path, monkeypatch):
    from studytrace import session as session_module

    fake = Fake()
    original = session_module._write_json

    def fail_pid(path, data, overwrite=False):
        if Path(path).name == "session.json" and data.get("pids", {}).get("recorder"):
            raise OSError("disk full while saving process id")
        return original(path, data, overwrite=overwrite)

    monkeypatch.setattr(session_module, "_write_json", fail_pid)
    with pytest.raises(OSError, match="saving process id"):
        start_session("P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=fake.services())

    assert fake.spawned and fake.terminated and fake.alive == set()
    assert not (session_dir(tmp_path) / "session.json").exists()


# ---- stop ----------------------------------------------------------------------------------


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_codegrits_run(tmp_path: Path, name=str(START_MS + 4000)) -> Path:
    run = tmp_path / "codegrits_out" / name
    run.mkdir(parents=True)
    shutil.copy(FIX / "ide_tracking.xml", run / "ide_tracking.xml")
    shutil.copy(FIX / "eye_tracking.xml", run / "eye_tracking.xml")
    return run


def test_optional_import_copies_codegrits_with_checksums_and_leaves_the_original_untouched(tmp_path):
    from studytrace.session import import_codegrits

    fake, handle = begin(tmp_path)
    run = make_codegrits_run(tmp_path)
    before = {p.name: sha(p) for p in run.iterdir()}
    alignment = handle.session_dir / "derived" / "alignment_report.json"
    alignment.parent.mkdir(parents=True, exist_ok=True)
    alignment.write_text(json.dumps({"offset_ms": -999.0, "within_tolerance": True}))
    fake.now = START_MS + 1_000_000
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert summary.codegrits_runs == []
    runs, (warning,) = import_codegrits(handle.session_dir, cfg(tmp_path))
    assert runs == [run.name] and "isn't aligned" in warning  # no gaze was recorded to compare it with
    copied = handle.session_dir / "codegrits_raw" / run.name
    assert {p.name: sha(p) for p in copied.iterdir()} == before
    assert {p.name: sha(p) for p in run.iterdir()} == before
    manifest = json.loads((handle.session_dir / "codegrits_raw" / "manifest.json").read_text())
    assert manifest[f"{run.name}/ide_tracking.xml"] == before["ide_tracking.xml"]
    assert not alignment.exists()
    assert "codegrits_raw_unverified" in (handle.session_dir / "derived" / "timeline.csv").read_text()


def test_stop_ends_the_session_cleanly(tmp_path):
    fake, handle = begin(tmp_path)
    fake.now = START_MS + 600_000
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    sd = handle.session_dir
    assert (
        not (sd / "session.json").exists()
        and (sd / "gaze" / "gaze.h5").exists()
        and summary.gaze["status"] == "complete"
    )
    assert fake.alive == set()
    events = [json.loads(line)["name"] for line in (sd / "events.jsonl").read_text().splitlines()]
    assert events == ["SYNC_MARKER_START", "SYNC_MARKER_END"]
    meta = json.loads((sd / "metadata.json").read_text())
    assert meta["flash_end_ns"] == FLASH_END and meta["device"]["model"] == "Some Tracker"
    assert str(tmp_path) not in (sd / "metadata.json").read_text()


def test_stop_warns_if_video_is_missing_but_does_not_require_codegrits(tmp_path):
    fake, handle = begin(tmp_path)
    fake.now = START_MS + 600_000
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert summary.codegrits_runs == [] and not any("CodeGRITS" in w for w in summary.warnings)
    assert "The screen video is missing" in summary.warnings


def test_stop_without_a_running_session_raises_and_points_to_recovery(tmp_path):
    session_dir(tmp_path).mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="recover"):
        stop_session(session_dir(tmp_path), cfg(tmp_path), services=Fake().services())


def test_stop_never_trusts_or_overwrites_a_different_existing_copy(tmp_path):
    from studytrace.session import import_codegrits

    fake, handle = begin(tmp_path)
    run = make_codegrits_run(tmp_path)
    (handle.session_dir / "codegrits_raw" / run.name).mkdir(parents=True)
    (handle.session_dir / "codegrits_raw" / run.name / "ide_tracking.xml").write_bytes(b"earlier copy")
    fake.now = START_MS + 600_000
    stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    with pytest.raises(FileExistsError, match="differs"):
        import_codegrits(handle.session_dir, cfg(tmp_path))
    assert (handle.session_dir / "codegrits_raw" / run.name / "ide_tracking.xml").read_bytes() == b"earlier copy"


def test_failed_atomic_codegrits_copy_never_leaves_a_partial_final_file(tmp_path, monkeypatch):
    from studytrace import session as session_module

    source = tmp_path / "source.xml"
    destination = tmp_path / "archive" / "source.xml"
    source.write_bytes(b"complete source data")

    def partial_copy(src, dst, length=0):
        dst.write(src.read(4))
        raise OSError("disk full")

    monkeypatch.setattr(session_module.shutil, "copyfileobj", partial_copy)
    with pytest.raises(OSError, match="disk full"):
        session_module._copy_file_atomically(source, destination)

    assert not destination.exists()
    assert list(destination.parent.iterdir()) == []


def test_a_failed_end_flash_still_stops_the_recorders_and_says_so(tmp_path):
    fake, handle = begin(tmp_path)
    fake.flash_fails_at = 2
    fake.now = START_MS + 600_000
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert fake.alive == set() and (handle.session_dir / "gaze" / "gaze.h5").exists()
    assert any(w.startswith("The flash at the end wasn't recorded") for w in summary.warnings)
    assert "flash_end_ns" not in json.loads((handle.session_dir / "metadata.json").read_text())


def test_end_marker_write_failure_does_not_leave_recording_processes_running(tmp_path, monkeypatch):
    from studytrace.events import EventLog

    fake, handle = begin(tmp_path)
    original = EventLog.log

    def fail_end_marker(self, name, note=""):
        if name == "SYNC_MARKER_END":
            raise OSError("disk full while writing marker")
        return original(self, name, note)

    monkeypatch.setattr(EventLog, "log", fail_end_marker)
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())

    assert fake.alive == set() and not (handle.session_dir / "session.json").exists()
    assert fake.flashes == 2 and any("flash at the end" in w for w in summary.warnings)


def test_stop_can_be_run_again_after_a_failure_without_flashing_twice(tmp_path, monkeypatch):
    from studytrace import session as session_module

    fake, handle = begin(tmp_path)
    original = session_module._gaze_summary

    def fail(*args, **kwargs):
        raise RuntimeError("temporary failure")

    monkeypatch.setattr(session_module, "_gaze_summary", fail)
    fake.now = START_MS + 600_000
    with pytest.raises(RuntimeError, match="temporary failure"):
        stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert fake.flashes == 2 and (handle.session_dir / "session.json").exists()
    monkeypatch.setattr(session_module, "_gaze_summary", original)
    stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())  # the researcher fixed it: re-run
    assert fake.flashes == 2  # the end flash was saved the first time and is not repeated
    assert not (handle.session_dir / "session.json").exists()
    assert json.loads((handle.session_dir / "metadata.json").read_text())["flash_end_ns"] == FLASH_END


def test_stop_recovers_a_saved_flash_marker_if_metadata_write_failed(tmp_path, monkeypatch):
    from studytrace import session as session_module

    fake, handle = begin(tmp_path)
    original = session_module._write_json

    def fail_metadata(path, data, overwrite=False):
        if Path(path).name == "metadata.json":
            raise OSError("disk temporarily unavailable")
        return original(path, data, overwrite=overwrite)

    monkeypatch.setattr(session_module, "_write_json", fail_metadata)
    with pytest.raises(OSError, match="disk temporarily unavailable"):
        stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert fake.flashes == 2 and (handle.session_dir / "session.json").exists()
    assert len((handle.session_dir / "events.jsonl").read_text().splitlines()) == 2

    monkeypatch.setattr(session_module, "_write_json", original)
    stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert fake.flashes == 2
    assert json.loads((handle.session_dir / "metadata.json").read_text())["flash_end_ns"] == FLASH_END


def test_stop_preserves_and_rebuilds_unreadable_metadata(tmp_path):
    fake, handle = begin(tmp_path)
    metadata = handle.session_dir / "metadata.json"
    metadata.write_text("{damaged metadata")

    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())

    rebuilt = json.loads(metadata.read_text())
    assert rebuilt["metadata_rebuilt"] is True
    assert rebuilt["flash_start_ns"] == FLASH_START and rebuilt["flash_end_ns"] == FLASH_END
    assert (handle.session_dir / "metadata.corrupt.json").read_text() == "{damaged metadata"
    assert any("metadata was unreadable" in warning for warning in summary.warnings)


def test_a_partly_copied_codegrits_run_is_completed_not_rejected(tmp_path):
    from studytrace.session import import_codegrits

    fake, handle = begin(tmp_path)
    run = make_codegrits_run(tmp_path)
    partial = handle.session_dir / "codegrits_raw" / run.name
    partial.mkdir(parents=True)
    shutil.copy(run / "ide_tracking.xml", partial / "ide_tracking.xml")  # identical, but eye_tracking.xml is missing
    fake.now = START_MS + 600_000
    stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    import_codegrits(handle.session_dir, cfg(tmp_path))
    assert sha(partial / "eye_tracking.xml") == sha(run / "eye_tracking.xml")


def test_codegrits_stop_waits_for_every_session_run_to_finish(tmp_path):
    root = tmp_path / "codegrits_out"
    complete = root / str(START_MS + 10)
    incomplete = root / str(START_MS + 20)
    complete.mkdir(parents=True)
    incomplete.mkdir()
    (complete / "ide_tracking.xml").write_text("<ide_tracking></ide_tracking>")
    (complete / "eye_tracking.xml").write_text("<eye_tracking></eye_tracking>")
    (incomplete / "ide_tracking.xml").write_text("<ide_tracking>")
    (incomplete / "eye_tracking.xml").write_text("<eye_tracking></eye_tracking>")

    with pytest.raises(RuntimeError, match="did not save both tracking files"):
        _wait_for_codegrits_output(root, START_MS, 0.02, START_MS + 100)


@pytest.mark.parametrize(
    "silent_s,said",
    [
        (5, []),  # killed at the stop, with all it had on the disk
        (60, ["The gaze recorder stopped early: the session's last minute has no gaze"]),
        (300, ["The gaze recorder stopped early: the session's last 5 minutes have no gaze"]),
    ],
)
def test_a_recorder_that_stopped_early_is_reported_with_what_is_missing(tmp_path, silent_s, said):
    fake, handle = begin(tmp_path, Fake(kill_needed=True))
    fake.now = START_MS + 600_000
    write_status(handle.session_dir, fake.now, last_samples_unix_ms=fake.now - silent_s * 1000)
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert [w for w in summary.warnings if "gaze recorder" in w] == said


@pytest.mark.parametrize(
    "missing_s,said",
    [
        (5, "The flash at the end wasn't recorded: the video is matched with the gaze by its start alone"),
        (300, "The screen recorder stopped early: the session's last 5 minutes have no video"),
    ],
)
def test_a_video_that_ended_early_is_reported_once_with_what_is_missing(tmp_path, monkeypatch, missing_s, said):
    fake, handle = begin(tmp_path)
    fake.now, fake.flash_fails_at = START_MS + 600_000, 2
    monkeypatch.setattr("studytrace.video_chunks.movie_seconds", lambda _: 600 - missing_s)
    (handle.session_dir / "screen.mov").write_bytes(b"video")
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert [w for w in summary.warnings if "video" in w] == [said]


# ---- recovery ------------------------------------------------------------------------------


def test_recover_after_a_crash_consolidates_the_chunks(tmp_path):
    sd = session_dir(tmp_path)
    write_chunk(sd / "gaze")
    (sd / "metadata.json").write_text(json.dumps({"participant": "P000"}))
    (sd / "session.json").write_text(
        json.dumps({"pids": {"recorder": 910_001, "foreground": 910_002}, "start_unix_ms": START_MS})
    )
    summary = recover_session(sd, cfg(tmp_path), services=Fake().services())  # none of those pids is alive
    assert (sd / "gaze" / "gaze.h5").exists() and summary.recovered is True
    assert json.loads((sd / "metadata.json").read_text())["recovered"] is True and not (sd / "session.json").exists()
    assert summary.gaze["n_samples"] == 120 and summary.gaze["status"] == "recovered"


def test_recover_reports_the_tracker_outages_the_recorder_logged(tmp_path):
    sd = session_dir(tmp_path)
    write_chunk(sd / "gaze")
    (sd / "gaze" / "outages.jsonl").write_text(
        json.dumps({"from_unix_ms": START_MS, "to_unix_ms": START_MS + 95_000, "calibration": "restored"})
        + "\nnot json\n"
    )
    (sd / "metadata.json").write_text(json.dumps({"participant": "P000"}))
    (sd / "session.json").write_text(json.dumps({"pids": {"recorder": 910_001}, "start_unix_ms": START_MS}))
    summary = recover_session(sd, cfg(tmp_path), services=Fake().services())
    assert "The tracker stream stopped once (1.6 min without gaze in all); see gaze/outages.jsonl." in summary.warnings
    assert any("drop the samples between" in w for w in summary.warnings)


def test_recovery_without_gaze_samples_finishes_and_reports_the_missing_data(tmp_path):
    sd = session_dir(tmp_path)
    sd.mkdir(parents=True)
    (sd / "session.json").write_text(
        json.dumps({"pids": {}, "start_unix_ms": START_MS, "participant": "P000", "session": "S01"})
    )

    summary = recover_session(sd, cfg(tmp_path), services=Fake().services())

    assert summary.gaze["n_samples"] == 0
    assert any("No gaze samples" in warning for warning in summary.warnings)
    assert sum("interrupted" in warning for warning in summary.warnings) == 1
    assert not (sd / "session.json").exists()
    assert (sd / "metadata.json").exists()


def test_failed_codegrits_start_preserves_gaze_and_can_be_recovered(tmp_path):
    fake = Fake()
    services = fake.services()
    config = cfg(tmp_path)
    services.check_codegrits = lambda _cfg: None

    def start_then_fail(_cfg):
        fake.now += 1000
        raise RuntimeError("bridge lost connection after start request")

    stops = []

    def stop_codegrits(_cfg):
        stops.append(True)
        run = config.codegrits.output_root / str(START_MS + 10)
        run.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIX / "ide_tracking.xml", run / "ide_tracking.xml")
        shutil.copy(FIX / "eye_tracking.xml", run / "eye_tracking.xml")

    services.start_codegrits = start_then_fail
    services.stop_codegrits = stop_codegrits
    with pytest.raises(RuntimeError, match="bridge lost"):
        start_session("P000", "S01", config, 65, root=tmp_path / "recordings", services=services, with_codegrits=True)

    sd = session_dir(tmp_path)
    state = json.loads((sd / "session.json").read_text())
    assert state["startup_failed"] and state["codegrits_start_pending"]
    assert (sd / "gaze" / "chunk_000001.npz").exists() and fake.alive == set()

    summary = recover_session(sd, config, services=services)
    assert summary.recovered and summary.gaze["n_samples"] == 120
    assert summary.codegrits_runs == [str(START_MS + 10)]
    assert len(stops) == 2 and not (sd / "session.json").exists()


def test_stop_keeps_recovery_state_if_process_exit_cannot_be_confirmed(tmp_path):
    fake, handle = begin(tmp_path)
    services = fake.services()
    services.terminate = lambda pid, timeout_s: False

    with pytest.raises(RuntimeError, match="safe retry"):
        stop_session(handle.session_dir, cfg(tmp_path), services=services)

    assert (handle.session_dir / "session.json").exists()
    assert fake.alive


def test_recover_refuses_while_the_session_is_still_running(tmp_path):
    sd = session_dir(tmp_path)
    write_chunk(sd / "gaze")
    (sd / "session.json").write_text(
        json.dumps({"pids": {"recorder": os.getpid(), "foreground": os.getpid()}, "start_unix_ms": START_MS})
    )
    fake = Fake()
    fake.alive.add(os.getpid())
    with pytest.raises(RuntimeError, match="still running"):
        recover_session(sd, cfg(tmp_path), services=fake.services())
    assert (sd / "session.json").exists() and not (sd / "gaze" / "gaze.h5").exists()


def test_stop_refuses_a_crashed_session_and_never_flashes(tmp_path):
    fake, handle = begin(tmp_path)
    fake.alive.clear()  # the Mac lost power: every process is gone, nothing began stopping
    before = (handle.session_dir / "metadata.json").read_text()
    with pytest.raises(RuntimeError, match="use `studytrace recover`"):
        stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    assert fake.flashes == 1 and (handle.session_dir / "metadata.json").read_text() == before
    assert gaze_status(handle.session_dir, cfg(tmp_path), services=fake.services())["exited"] is True


def test_recover_dates_the_end_from_the_last_saved_data_not_the_recovery(tmp_path):
    sd = session_dir(tmp_path)
    write_chunk(sd / "gaze")
    (sd / "foreground.jsonl").write_text("{}\n")
    (sd / "suggestions.jsonl").write_text("{}\n")
    (sd / "metadata.json").write_text(json.dumps({"participant": "P000", "created_unix_ms": START_MS}))
    (sd / "session.json").write_text(json.dumps({"pids": {"recorder": 910_001}, "start_unix_ms": START_MS}))
    crash = START_MS + 20 * 60_000
    os.utime(sd / "gaze" / "chunk_000001.npz", (crash / 1000 - 30, crash / 1000 - 30))
    os.utime(sd / "foreground.jsonl", (crash / 1000 - 10, crash / 1000 - 10))
    os.utime(sd / "suggestions.jsonl", (crash / 1000, crash / 1000))  # the last a session's processes wrote
    fake = Fake(now_ms=START_MS + 3 * 86_400_000)  # recovered three days later
    recover_session(sd, cfg(tmp_path), services=fake.services())
    assert json.loads((sd / "metadata.json").read_text())["ended_unix_ms"] == crash


def test_recover_of_a_session_that_saved_nothing_ends_at_its_start(tmp_path):
    sd = session_dir(tmp_path)
    sd.mkdir(parents=True)
    (sd / "metadata.json").write_text(json.dumps({"participant": "P000", "created_unix_ms": START_MS}))
    (sd / "session.json").write_text(json.dumps({"pids": {"recorder": 910_001}, "start_unix_ms": START_MS}))
    fake = Fake(now_ms=START_MS + 365 * 86_400_000)  # found a year later
    summary = recover_session(sd, cfg(tmp_path), services=fake.services())
    assert json.loads((sd / "metadata.json").read_text())["ended_unix_ms"] == START_MS
    assert "No gaze samples were saved" in summary.warnings


def test_recover_without_session_json_is_an_error(tmp_path):
    session_dir(tmp_path).mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        recover_session(session_dir(tmp_path), cfg(tmp_path), services=Fake().services())


# ---- is gaze still arriving? ---------------------------------------------------------------


def write_status(sd: Path, now, **override):
    status = {"unix_ms": now, "n_samples_saved": 1200, "n_unsaved": 0, "last_samples_unix_ms": now - 1000, "lost": None}
    status.update(override)
    (sd / "gaze" / "status.json").write_text(json.dumps(status))


def running(tmp_path):
    fake, handle = begin(tmp_path)
    return fake, handle.session_dir


def test_status_is_ok_while_gaze_arrives_and_is_saved(tmp_path):
    fake, sd = running(tmp_path)
    write_status(sd, fake.now)
    result = gaze_status(sd, cfg(tmp_path), services=fake.services())
    assert result["ok"] is True and result["problems"] == [] and result["n_samples_saved"] == 1200


@pytest.mark.parametrize(
    "override,advance_s,expected",
    [
        ({"lost": "TrackerLost: unplugged"}, 0, "The eye tracker is disconnected. Check its cable and power"),
        ({"calibration_problem": "Gaze from now on is not calibrated: stop and recalibrate."}, 0, "recalibrate"),
        ({"n_unsaved": 300}, 0, "300 gaze samples are not reaching the disk"),
        ({"last_samples_unix_ms": None, "recent_loss_pct": 90.0}, 0, "No gaze is arriving"),
        ({}, 60, "has not reported for 60 s"),  # the heartbeat itself went quiet
    ],
)
def test_status_reports_each_way_gaze_can_stop(tmp_path, override, advance_s, expected):
    fake, sd = running(tmp_path)
    write_status(sd, fake.now, **override)
    fake.now += int(advance_s * 1000)
    result = gaze_status(sd, cfg(tmp_path), services=fake.services())
    about_gaze = [p for p in result["problems"] if "app is in front" not in p]
    assert result["ok"] is False and len(about_gaze) == 1 and expected in about_gaze[0]


def test_status_says_when_the_participant_seems_away_and_passes_the_absences_on(tmp_path):
    fake, sd = running(tmp_path)
    away = {"n": 1, "s": 312.4, "last": [fake.now - 900_000, fake.now - 600_000]}
    write_status(sd, fake.now, recent_loss_pct=100.0, eyes_absent_s=185.0, away=away)
    result = gaze_status(sd, cfg(tmp_path), services=fake.services())
    assert result["problems"] == [
        "No eyes in view for 3 min. If the participant left the desk, check the accuracy when they are back."
    ]  # instead of the recent loss, which says the same less usefully
    assert result["away"] == away
    write_status(sd, fake.now, recent_loss_pct=100.0, eyes_absent_s=20.0, away=away)
    assert gaze_status(sd, cfg(tmp_path), services=fake.services())["problems"] == [
        "100% of the gaze is being lost right now. Check how the participant sits."
    ]


def test_after_a_break_the_status_judges_the_loss_at_the_desk(tmp_path):
    fake, sd = running(tmp_path)  # 2 h at 60 Hz, a 30 min break among them, the participant back
    away = {"n": 1, "s": 1800.0, "last": None, "n_samples": 108_000, "n_missing": 108_000}
    write_status(sd, fake.now, n_samples_saved=432_000, n_missing=111_240, recent_loss_pct=1.0, away=away)
    assert gaze_status(sd, cfg(tmp_path), services=fake.services())["ok"] is True  # 1% at the desk, 25.8% in all
    write_status(sd, fake.now, n_samples_saved=432_000, n_missing=200_000, recent_loss_pct=1.0, away=away)
    assert gaze_status(sd, cfg(tmp_path), services=fake.services())["problems"] == [
        "28% of the gaze was lost so far, leaving out the minutes without eyes. The limit is 20%."
    ]


def test_status_notices_a_dead_recorder_and_a_missing_heartbeat(tmp_path):
    fake, sd = running(tmp_path)
    assert gaze_status(sd, cfg(tmp_path), services=fake.services())["problems"] == [
        "The gaze recorder has not reported yet."
    ]
    fake.alive.clear()  # one sentence for each thing that is lost
    problems = gaze_status(sd, cfg(tmp_path), services=fake.services())["problems"]
    assert [problem.split(".")[0] for problem in problems] == [
        "Which app is in front is no longer recorded, so looks can't be told apart by app",
        "Gaze is no longer recorded",
    ]


def test_status_without_a_running_session(tmp_path):
    session_dir(tmp_path).mkdir(parents=True)
    result = gaze_status(session_dir(tmp_path), cfg(tmp_path), services=Fake().services())
    assert result["ok"] is False and "no running session" in result["problems"][0]


# ---- the real process helpers (no fakes) ---------------------------------------------------


def _spawn_sleeper(tmp_path: Path, code: str) -> int:
    from studytrace.session import _spawn_process

    # the extra "studytrace.sleeper" argument makes the command line look like one of ours (see _is_alive)
    return _spawn_process([sys.executable, "-c", code, "-m", "studytrace.sleeper"], tmp_path / "logs" / "sleeper.log")


def _wait_for(path: Path, text: str, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if path.exists() and text in path.read_text():
            return
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never appeared in {path}")


def test_real_process_is_alive_then_terminated_on_sigterm(tmp_path):
    from studytrace.session import _is_alive, _terminate_process

    pid = _spawn_sleeper(tmp_path, "import time; time.sleep(60)")
    assert _is_alive(pid)
    assert _terminate_process(pid, 10.0) is True
    assert not _is_alive(pid)


def test_process_that_ignores_sigterm_is_killed_after_the_timeout(tmp_path):
    from studytrace.session import _is_alive, _terminate_process

    code = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); time.sleep(60)"
    )
    pid = _spawn_sleeper(tmp_path, code)
    _wait_for(tmp_path / "logs" / "sleeper.log", "ready")
    assert _terminate_process(pid, 0.5) is False
    for _ in range(50):
        if not _is_alive(pid):
            break
        time.sleep(0.05)
    assert not _is_alive(pid)


def _log_lines(log: Path, count: int, timeout=10.0) -> list:
    end = time.time() + timeout
    while time.time() < end:
        lines = log.read_text().splitlines() if log.exists() else []
        if len(lines) >= count:
            return lines
        time.sleep(0.05)
    raise AssertionError(f"{log} has fewer than {count} lines")


def _child_code(ignore: str = "") -> str:
    """A recorder child that reports the signal that stopped it; it ignores the signals named in ``ignore``."""
    return (
        "import signal, sys, time\n"
        "def got(sig, _):\n"
        "    print('child got', signal.Signals(sig).name, flush=True); sys.exit(0)\n"
        "for name in ('SIGTERM', 'SIGINT'):\n"
        f"    signal.signal(getattr(signal, name), signal.SIG_IGN if name in {ignore!r} else got)\n"
        "print('child ready', flush=True)\n"
        "time.sleep(60)\n"
    )


def _leader_code(child: str, then: str) -> str:
    return (
        f"import signal, subprocess, sys, time\nchild = subprocess.Popen([sys.executable, '-c', {child!r}])\n{then}\n"
    )


def _stop_group(pgid: int) -> None:
    import signal

    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def test_sigterm_reaches_only_the_recorder_which_stops_its_own_children(tmp_path):
    from studytrace.session import _group_members, _terminate_process

    # The recorder forwards SIGINT, as the screen recorder does so its encoder writes the last fragment.
    then = (
        "def stop(*_):\n"
        "    child.send_signal(signal.SIGINT); child.wait(); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(60)"
    )
    pid = _spawn_sleeper(tmp_path, _leader_code(_child_code(), then))
    log = tmp_path / "logs" / "sleeper.log"
    try:
        _wait_for(log, "child ready")
        assert _terminate_process(pid, 10.0) is True
        assert "child got SIGINT" in log.read_text()
        assert "child got SIGTERM" not in log.read_text()
        assert not _group_members(pid)
    finally:
        _stop_group(pid)


def test_children_left_running_by_their_recorder_are_stopped_with_sigint(tmp_path):
    from studytrace.session import _group_members, _terminate_process

    # The recorder dies on SIGTERM without stopping its child: nothing else would ever stop that child.
    pid = _spawn_sleeper(tmp_path, _leader_code(_child_code(ignore="SIGTERM"), "time.sleep(60)"))
    log = tmp_path / "logs" / "sleeper.log"
    try:
        _wait_for(log, "child ready")
        assert _terminate_process(pid, 10.0) is True
        assert "child got SIGINT" in log.read_text()
        assert not _group_members(pid)
    finally:
        _stop_group(pid)


def test_a_child_that_ignores_sigterm_and_sigint_is_killed_with_its_group(tmp_path):
    from studytrace.session import _group_members, _terminate_process

    pid = _spawn_sleeper(tmp_path, _leader_code(_child_code(ignore="SIGTERM SIGINT"), "time.sleep(60)"))
    try:
        _wait_for(tmp_path / "logs" / "sleeper.log", "child ready")
        assert _terminate_process(pid, 0.5) is False
        assert not _group_members(pid)
    finally:
        _stop_group(pid)


def test_children_of_a_recorder_that_already_exited_are_still_stopped(tmp_path):
    from studytrace.session import _group_members, _is_alive, _terminate_process

    # The recorder crashed earlier in the session; its child kept running in the recorder's process group.
    pid = _spawn_sleeper(tmp_path, _leader_code(_child_code(), "print('leader done', flush=True)"))
    log = tmp_path / "logs" / "sleeper.log"
    try:
        _wait_for(log, "child ready")
        _wait_for(log, "leader done")
        for _ in range(100):
            if not _is_alive(pid):
                break
            time.sleep(0.05)
        assert not _is_alive(pid) and _group_members(pid)
        assert _terminate_process(pid, 10.0) is True
        assert "child got SIGINT" in log.read_text()
        assert not _group_members(pid)
    finally:
        _stop_group(pid)


def test_a_recycled_pid_that_leads_an_unrelated_group_is_never_signalled():
    from studytrace.session import _group_members, _terminate_process

    stranger = subprocess.Popen(["/bin/sh", "-c", "sleep 30 & wait"], start_new_session=True)
    try:
        for _ in range(100):
            if len(_group_members(stranger.pid) or []) >= 2:
                break
            time.sleep(0.05)
        assert _terminate_process(stranger.pid, 0.5) is True  # "nothing of ours to stop"
        time.sleep(0.2)
        assert stranger.poll() is None
        assert len(_group_members(stranger.pid)) >= 2
    finally:
        _stop_group(stranger.pid)
        stranger.wait()


def test_a_recycled_pid_belonging_to_an_unrelated_process_is_not_taken_for_ours():
    from studytrace.session import _is_alive

    stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert stranger.poll() is None
        assert _is_alive(stranger.pid) is False  # alive, but not a studytrace process
    finally:
        stranger.kill()
        stranger.wait()


def test_an_unrelated_process_is_never_signalled(tmp_path):
    from studytrace.session import _terminate_process

    stranger = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"]
    )  # no studytrace in its command line
    try:
        assert _terminate_process(stranger.pid, 0.5) is True  # "nothing of ours to stop"
        time.sleep(0.2)
        assert stranger.poll() is None  # and it was left alone
    finally:
        stranger.kill()
        stranger.wait()


def test_terminating_a_pid_that_is_already_gone_is_fine():
    from studytrace.session import _terminate_process

    assert _terminate_process(2_000_000_000, 0.2) is True


def test_process_control_fails_clearly_where_it_is_not_implemented(monkeypatch):
    from studytrace import session

    monkeypatch.setattr(session.os, "name", "nt")
    with pytest.raises(NotImplementedError, match="POSIX"):
        session._is_alive(1)


# ---- a session proves which calibration it was recorded with --------------------------------------------------------


def calibrated_session(tmp_path, accepted=True, stored_area=(597.0, 336.0), blob=b"calibration-bytes"):
    from studytrace.tracker_calibration import fingerprint

    sd = session_dir(tmp_path)
    (sd / "calibration_raw").mkdir(parents=True)
    rel = "calibration_raw/calibration_tracker_calibration.bin"
    (sd / rel).write_bytes(blob)
    record = {
        "accepted": accepted,
        "device": {"display_area_mm": list(stored_area)},
        "calibration_blob": {"file": rel, **fingerprint(blob)},
    }
    (sd / "calibration.json").write_text(json.dumps(record))
    return sd


def the_dell():
    from studytrace.device import DisplayInfo

    return [DisplayInfo(name="DELL P2725QE", width_px=3840, height_px=2160, scale=2.0, is_main=True, physical_mm=None)]


def test_start_checks_the_saved_calibration_with_the_configured_timeout_and_reports_its_provenance(tmp_path):
    from studytrace.session import _prepare_calibration
    from studytrace.tracker_calibration import fingerprint

    sd = calibrated_session(tmp_path)
    seen = []

    def run(args, timeout_s):
        seen.append((args, timeout_s))
        return {**fingerprint(b"calibration-bytes"), "reapplied": True}

    provenance = _prepare_calibration(sd, cfg(tmp_path, ready_timeout_s=12.5), displays=the_dell, run=run)
    assert provenance == {**fingerprint(b"calibration-bytes"), "reapplied": True, "accepted": True}
    assert seen == [(["ensure", "--blob", str(sd / "calibration_raw" / "calibration_tracker_calibration.bin")], 12.5)]


def test_start_refuses_a_calibration_that_did_not_pass_the_quality_limits(tmp_path):
    from studytrace.session import _prepare_calibration

    sd = calibrated_session(tmp_path, accepted=False)
    with pytest.raises(RuntimeError, match="quality"):
        _prepare_calibration(
            sd, cfg(tmp_path), displays=the_dell, run=lambda *a: pytest.fail("must not touch the tracker")
        )


def test_start_refuses_a_calibration_made_with_another_display_area(tmp_path):
    from studytrace.session import _prepare_calibration

    sd = calibrated_session(tmp_path, stored_area=(430.8, 242.3))
    with pytest.raises(RuntimeError, match="display area"):
        _prepare_calibration(
            sd, cfg(tmp_path), displays=the_dell, run=lambda *a: pytest.fail("must not touch the tracker")
        )


PROVENANCE = {"sha256": "ab" * 32, "bytes": 5, "reapplied": True, "accepted": True}


def test_the_calibration_a_session_started_with_is_written_to_its_metadata(tmp_path):
    fake = Fake()
    services = fake.services()
    services.prepare_calibration = lambda sd, c: PROVENANCE
    handle = start_session("P000", "S01", cfg(tmp_path), 65, root=tmp_path / "recordings", services=services)
    assert json.loads((handle.session_dir / "metadata.json").read_text())["calibration"] == PROVENANCE


def stopped_with_check(tmp_path, check):
    fake, handle = begin(tmp_path)
    services = fake.services()
    services.check_calibration = check
    meta_file = handle.session_dir / "metadata.json"
    meta = json.loads(meta_file.read_text())
    meta["calibration"] = PROVENANCE
    meta_file.write_text(json.dumps(meta))
    summary = stop_session(handle.session_dir, cfg(tmp_path), services=services)
    return handle, summary, json.loads(meta_file.read_text())


def test_stop_records_that_the_calibration_was_unchanged_during_the_session(tmp_path):
    handle, summary, meta = stopped_with_check(
        tmp_path, lambda sd, c: {"sha256": "ab" * 32, "bytes": 5, "matches": True}
    )
    assert meta["calibration_end"]["matches"] is True
    assert not any("calibration" in w for w in summary.warnings)


def test_stop_warns_when_the_calibration_changed_during_the_session(tmp_path):
    handle, summary, meta = stopped_with_check(
        tmp_path, lambda sd, c: {"sha256": "cd" * 32, "bytes": 9, "matches": False}
    )
    assert meta["calibration_end"]["matches"] is False
    assert any("calibration changed during the session" in w for w in summary.warnings)


def test_stop_warns_instead_of_failing_when_the_calibration_cannot_be_checked(tmp_path):
    def broken(sd, c):
        raise RuntimeError("tracker not answering")

    handle, summary, meta = stopped_with_check(tmp_path, broken)
    assert "calibration_end" not in meta and not (handle.session_dir / "session.json").exists()
    assert any("could not be checked" in w and "tracker not answering" in w for w in summary.warnings)


def test_a_stop_that_is_run_again_does_not_recheck_the_calibration(tmp_path):
    calls = []
    handle, _, _ = stopped_with_check(
        tmp_path, lambda sd, c: calls.append(1) or {"sha256": "ab" * 32, "bytes": 5, "matches": True}
    )
    (handle.session_dir / "session.json").write_text(json.dumps({"pids": {}, "start_unix_ms": START_MS}))
    services = Fake().services()
    services.check_calibration = lambda sd, c: calls.append(1) or {"sha256": "cd" * 32, "bytes": 9, "matches": False}
    stop_session(handle.session_dir, cfg(tmp_path), services=services)
    assert calls == [
        1
    ]  # a later run (after e.g. a validation reset the tracker) must not overwrite the end-of-session check


# ---- the supported option combinations, end to end -----------------------------------------


@pytest.mark.parametrize("with_codegrits", [False, True])
@pytest.mark.parametrize("screen", [False, True])
@pytest.mark.parametrize("calibration", [False, True])
def test_every_supported_start_stop_option_combination(tmp_path, with_codegrits, screen, calibration):
    fake = Fake()
    services = fake.services()
    config = cfg(tmp_path)
    calls = []

    if screen:

        def start_screen(session_dir, display_index, timeout_s):
            fake.alive.add(888)
            (session_dir / "screen.mov").write_bytes(b"video")
            return 888

        services.start_screen = start_screen

    if calibration:
        services.prepare_calibration = lambda sd, c: PROVENANCE
        services.check_calibration = lambda sd, c: {**PROVENANCE, "matches": True}

    if with_codegrits:
        services.check_codegrits = lambda c: calls.append("check")

        def start_codegrits(c):
            calls.append("start")

        def stop_codegrits(c):
            calls.append("stop")
            run = c.codegrits.output_root / str(START_MS + 10)
            run.mkdir(parents=True)
            (run / "ide_tracking.xml").write_text("<ide_tracking></ide_tracking>")
            (run / "eye_tracking.xml").write_text("<eye_tracking></eye_tracking>")

        services.start_codegrits = start_codegrits
        services.stop_codegrits = stop_codegrits

    handle = start_session(
        "P000",
        "S01",
        config,
        65,
        root=tmp_path / "recordings",
        services=services,
        with_codegrits=with_codegrits,
    )
    assert handle.session_dir == session_dir(tmp_path)
    meta = json.loads((handle.session_dir / "metadata.json").read_text())
    assert meta["codegrits_enabled"] is with_codegrits
    assert ("calibration" in meta) is calibration

    fake.now += 1000
    summary = stop_session(handle.session_dir, config, services=services)
    stopped = json.loads((handle.session_dir / "metadata.json").read_text())

    assert not (handle.session_dir / "session.json").exists()
    assert summary.gaze["status"] == "complete"
    assert (handle.session_dir / "gaze" / "gaze.h5").is_file()
    assert ("calibration_end" in stopped) is calibration
    if calibration:
        assert stopped["calibration_end"]["matches"] is True
    assert any("The screen video is missing" in w for w in summary.warnings) is not screen
    assert calls == (["check", "start", "stop"] if with_codegrits else [])
    assert bool(summary.codegrits_runs) is with_codegrits


def test_codegrits_cannot_be_requested_without_control(tmp_path):
    fake = Fake()
    with pytest.raises(RuntimeError, match="CodeGRITS control is unavailable"):
        start_session(
            "P000",
            "S01",
            cfg(tmp_path),
            65,
            root=tmp_path / "recordings",
            services=fake.services(),
            with_codegrits=True,
        )
    assert not fake.spawned and fake.flashes == 0


def test_stop_imports_agent_conversations_when_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # no agent logs here: the import records an empty session
    project = tmp_path / "task"
    project.mkdir()
    capture = replace(cfg(tmp_path).capture, agent_project=str(project))
    config = replace(cfg(tmp_path), capture=capture)
    fake = Fake()
    handle = start_session("P000", "S01", config, 65.0, root=tmp_path / "recordings", services=fake.services())
    fake.now = START_MS + 600_000
    summary = stop_session(handle.session_dir, config, services=fake.services())
    assert [w for w in summary.warnings if "agent" in w] == [NOTHING]
    assert (handle.session_dir / "agent" / "transcripts.jsonl").read_text() == ""
    assert json.loads((handle.session_dir / "metadata.json").read_text())["capture"]["agents"] is True


def test_recovery_still_imports_agent_conversations(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "task"
    project.mkdir()
    sd = session_dir(tmp_path)
    sd.mkdir(parents=True)
    state = {"pids": {}, "start_unix_ms": START_MS, "participant": "P000", "session": "S01"}
    state |= {"capture": {"agents": True}, "agent_project": str(project)}
    (sd / "session.json").write_text(json.dumps(state))

    summary = recover_session(sd, cfg(tmp_path), services=Fake().services())

    assert (sd / "agent" / "transcripts.jsonl").is_file()
    assert NOTHING in summary.warnings


def test_a_screen_only_session_records_without_a_tracker(tmp_path):
    from studytrace.config import CaptureConfig

    fake = Fake(now_ms=time.time_ns() // 1_000_000 - 100)
    services = fake.services()
    services.prepare_calibration = lambda *_: pytest.fail("unexpected tracker access")

    def start_screen(folder, *_):
        (folder / "screen.mov").write_bytes(b"fixture")
        return fake.spawn(["studytrace.screen_recorder"], None)

    services.start_screen = start_screen
    config = replace(cfg(tmp_path), capture=CaptureConfig(gaze="none", video="720p", vscode=True))
    folder = session_dir(tmp_path)
    start_session("P000", "S01", config, None, root=tmp_path / "recordings", services=services)
    assert gaze_status(folder, config, services=services) == {
        "ok": True,
        "problems": [],
        "n_samples_saved": None,
        "exited": False,
        "disk_minutes_left": None,
    }
    state = json.loads((folder / "session.json").read_text())
    assert state["vscode_enabled"] and not state["agents_enabled"] and "recorder" not in state["pids"]
    fake.now += 5000
    result = stop_session(folder, cfg(tmp_path), services=services)
    assert result.gaze == {"status": "disabled"}
    assert "VS Code recorded nothing" in result.warnings
    assert not any("gaze" in warning or "agents" in warning for warning in result.warnings)


def test_failed_checkpoint_publish_keeps_recoverable_session(tmp_path, monkeypatch):
    from studytrace import screen_recorder

    fake, handle = begin(tmp_path)
    folder = handle.session_dir
    (folder / "video_chunks").mkdir()
    (folder / "video_chunks/00000000-fixture.m4s").write_bytes(b"checkpoint")

    def no_space(_):
        raise OSError("disk full")

    monkeypatch.setattr(screen_recorder, "finalize_segments", no_space)
    with pytest.raises(OSError, match="disk full"):
        stop_session(folder, cfg(tmp_path), services=fake.services())
    assert (folder / "session.json").is_file() and not fake.alive
    monkeypatch.setattr(screen_recorder, "finalize_segments", lambda p: (p / "screen.mov").write_bytes(b"ok"))
    recover_session(folder, cfg(tmp_path), services=fake.services())
    assert (folder / "screen.mov").is_file() and not (folder / "session.json").exists()


def test_browser_is_armed_before_flash_and_no_flash_on_failure(tmp_path, monkeypatch):
    from studytrace import session

    monkeypatch.setenv("STUDYGAZE_ARM_BROWSER", "1")
    fake = Fake()

    def arm():
        assert not fake.flashes
        fake.now += 100

    monkeypatch.setattr(session, "_wait_for_browser", arm)
    _, handle = begin(tmp_path, fake)
    assert fake.flashes == 1
    assert json.loads((handle.session_dir / "metadata.json").read_text())["recorders_ready_unix_ms"] == fake.now
    stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    fake = Fake()

    def abort():
        raise RuntimeError("browser failed")

    monkeypatch.setattr(session, "_wait_for_browser", abort)
    with pytest.raises(RuntimeError, match="browser failed"):
        begin(tmp_path, fake, session="S02")
    assert not fake.flashes and not fake.alive


def test_a_started_session_holds_off_sleep_until_its_recorders_exit(tmp_path):
    fake = Fake()
    services = fake.services()
    held = []
    services.keep_awake = held.append
    handle = start_session("P000", "S01", cfg(tmp_path), 65.0, root=tmp_path / "recordings", services=services)
    pids = json.loads((handle.session_dir / "session.json").read_text())["pids"]
    assert held == [list(pids.values())] and pids


@pytest.mark.skipif(not (shutil.which("caffeinate") or shutil.which("systemd-inhibit")), reason="nothing to ask")
def test_the_computer_may_sleep_again_once_the_process_ends():
    from studytrace.session import _keep_awake

    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
    _keep_awake([sleeper.pid])
    watching = ["pgrep", "-f", f"caffeinate -dims -w {sleeper.pid}|tail --pid={sleeper.pid}"]
    assert subprocess.run(watching, capture_output=True).returncode == 0
    sleeper.wait()
    deadline = time.time() + 5
    while subprocess.run(watching, capture_output=True).returncode == 0 and time.time() < deadline:
        time.sleep(0.1)
    assert subprocess.run(watching, capture_output=True).returncode != 0


def test_disk_warning_counts_down_the_recording_time_the_disk_has_left(tmp_path):
    """Saving the video at stop copies it once more, so the room left shrinks at twice the video's rate."""
    fake, folder = running(tmp_path)
    chunks = folder / "video_chunks"
    chunks.mkdir()
    with (chunks / "00000000-a.m4s").open("wb") as f:
        f.truncate(700_000_000)  # sparse: 0.7 GB in an hour, about the pilot's 1080p rate

    def check(elapsed_s, free_gb):
        fake.now, fake.free_gb = START_MS + elapsed_s * 1000, free_gb
        write_status(folder, fake.now)
        status = gaze_status(folder, cfg(tmp_path), services=fake.services())
        return status["disk_minutes_left"], [p for p in status["problems"] if "disk" in p.lower()]

    assert check(60, 1.0) == (
        None,
        ["Low disk space. Stop now: saving the video needs as much space again as it has used."],
    )
    assert check(90, 5.0) == (None, ["Low disk space. Stop soon to leave space for video finalization."])
    assert check(3600, 1.7 + 2 * 0.7 * 25.5 / 60) == (
        25,
        ["Room on disk for about 25 minutes more recording. Stop by then or free space."],
    )
    assert check(3600, 1.7 + 0.01) == (
        0,
        ["Room on disk for less than a minute more recording. Stop by then or free space."],
    )
    assert check(3600, 1.7 + 2 * 0.7 * 3.51) == (210, [])  # 3 h 30 min: plenty, and shown in the app
    assert check(3600, 1.69)[1][0].startswith("Low disk space. Stop now")


def test_recent_loss_and_stalled_streams_trigger_live_alerts(tmp_path):
    fake, folder = running(tmp_path)
    fake.now += 120_000
    write_status(folder, fake.now, n_missing=10, recent_loss_pct=85.0)
    (folder / "video_chunks").mkdir()
    marker = folder / "session.json"
    state = json.loads(marker.read_text())
    state["pids"]["screen"] = state["pids"]["foreground"]
    state["vscode_enabled"] = True
    marker.write_text(json.dumps(state))
    status = gaze_status(folder, cfg(tmp_path), services=fake.services())
    assert not status["ok"]
    for expected in ["85% of the gaze is being lost", "Which app is in front", "The screen video", "VS Code"]:
        assert any(expected in issue for issue in status["problems"])


@pytest.mark.parametrize("finish", ["stop", "recover"])
def test_simulation_flag_survives_damaged_metadata_and_app_restart(tmp_path, monkeypatch, finish):
    monkeypatch.setenv("STUDYTRACE_SIMULATE", "synthetic")
    fake, handle = begin(tmp_path)
    monkeypatch.delenv("STUDYTRACE_SIMULATE")
    file = handle.session_dir / "metadata.json"
    file.write_text("null")
    if finish == "stop":
        stop_session(handle.session_dir, cfg(tmp_path), services=fake.services())
    else:
        recover_session(handle.session_dir, cfg(tmp_path), services=Fake().services())
    assert json.loads(file.read_text())["simulated"] == "synthetic"


def test_stop_warnings_carry_no_absolute_paths(tmp_path, monkeypatch):
    """StudyGaze saves the warnings in the session folder, which is shared with the data."""
    from studytrace.session import _without_paths

    folder = tmp_path / "recordings" / "P000" / "S01"
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    warnings = [
        f"the session timeline could not be verified ([Errno 13] Permission denied: '{folder / 'foreground.jsonl'}')",
        f"agent conversations could not be imported ([Errno 2] No such file: '{tmp_path / '.claude' / 'x.jsonl'}')",
        f"see {folder}",
    ]
    assert _without_paths(warnings, folder) == [
        "the session timeline could not be verified ([Errno 13] Permission denied: 'foreground.jsonl')",
        "agent conversations could not be imported ([Errno 2] No such file: '~/.claude/x.jsonl')",
        "see .",
    ]


def test_a_movie_that_could_not_be_checked_against_its_checkpoints_is_reported(tmp_path, monkeypatch):
    from studytrace import screen_recorder
    from studytrace.session import _finish_video

    folder = tmp_path / "video_chunks"
    folder.mkdir()
    (folder / "chunk_000001.m4s").write_bytes(b"")
    monkeypatch.setattr(screen_recorder, "finalize_segments", lambda d: (folder / "unverified.json").write_text("{}"))
    warnings = []
    _finish_video(tmp_path, {}, {}, warnings)
    assert warnings == [
        "screen.mov could not be checked against its video checkpoints, so they are kept. "
        "See video_chunks/unverified.json."
    ]


@pytest.mark.parametrize(("rate_hz", "extra_s"), [(1200.0, 8 * 18.0), (None, 8 * 2.8)])
def test_stop_gives_the_gaze_recorder_time_to_merge_a_long_session(tmp_path, rate_hz, extra_s):
    """Merging 8 hours at 1200 Hz takes about a minute: the recorder must not be killed for it (and stop then warn)."""
    if rate_hz:
        calibrated_at(tmp_path, rate_hz)
    fake = Fake()
    services = fake.services()
    timeouts = {}

    def terminate(pid, timeout_s):
        timeouts[pid] = timeout_s
        return fake.terminate(pid, timeout_s)

    services.terminate = terminate
    config = cfg(tmp_path)
    handle = start_session("P000", "S01", config, 65.0, root=tmp_path / "recordings", services=services)
    fake.now += 8 * 3_600_000
    stop_session(handle.session_dir, config, services=services)
    recorder = next(pid for argv, pid in fake.spawned if "studytrace.recorder_main" in argv)
    assert timeouts.pop(recorder) == pytest.approx(config.quality.stop_timeout_s + extra_s)
    assert set(timeouts.values()) == {config.quality.stop_timeout_s}


def test_the_stops_data_loss_warning_also_gives_the_loss_at_the_desk(tmp_path):
    import h5py

    from studytrace.session import _loss_at_desk

    gaze = tmp_path / "gaze"
    gaze.mkdir()
    assert _loss_at_desk(gaze) is None  # no absences
    valid = np.ones(100, bool)
    valid[10:40] = False
    with h5py.File(gaze / "gaze.h5", "w") as f:
        f["system_time_stamp"] = np.arange(100, dtype=np.int64) * 1_000_000
        f["left_gaze_point_valid"] = f["right_gaze_point_valid"] = valid
    row = {"from_unix_ms": 1, "to_unix_ms": 2, "from_system_us": 9_000_000, "to_system_us": 40_000_000}
    (gaze / "absences.jsonl").write_text(json.dumps(row) + "\n")
    assert _loss_at_desk(gaze) == 0.0
