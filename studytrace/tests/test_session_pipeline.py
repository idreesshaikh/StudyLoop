"""Hardware-free session rehearsal with the actual recorder, encoder, replay, and dataset export."""

import json
import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from helpers_config import make_config

from studytrace import simulator
from studytrace.check_capture import audit
from studytrace.device import DisplayInfo
from studytrace.fixations import classify
from studytrace.foreground import ForegroundLogger
from studytrace.replay import generate_replay
from studytrace.session import default_services, gaze_status, start_session, stop_session
from studytrace.studyloop_export import export
from studytrace.video_chunks import Checkpoints, encode_command


def test_simulated_record_to_studyloop(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYTRACE_SIMULATE", "synthetic")
    monkeypatch.delenv("STUDYGAZE_ARM_BROWSER", raising=False)
    display = DisplayInfo("DELL P2725QE", 320, 180, 1.0, True, (597.0, 336.0))
    monkeypatch.setattr("studytrace.device.list_displays", lambda: [display])
    cfg = make_config(flush_interval_s=0.25, ready_timeout_s=15, min_free_gb=0.01)
    cfg = replace(cfg, capture=replace(cfg.capture, segment_seconds=1))
    folder = tmp_path / "P900" / "S01"
    folder.mkdir(parents=True)
    (folder / "studygaze-study.json").write_text(json.dumps(dict(studyId="debug", condition="socratic", taskId="D03")))
    simulator.calibrate(folder, cfg, 65, "calibration.json")
    services = default_services()
    services.free_bytes = lambda _: 100e9  # as min_free_gb: the rehearsal must not depend on this disk's free space
    processes = {}
    logger_live = False
    markers = []

    # Screen and foreground are synthetic. No real desktop or network access.
    def flash(_):
        markers.append(time.time_ns())
        return [markers[-1] + i * 100_000_000 for i in range(6)]

    def spawn(argv, log_path, on_spawn):
        nonlocal logger_live
        if "studytrace.foreground" in argv:
            logger_live = True
            ForegroundLogger(folder / "foreground.jsonl", 4, 10, lambda: ("Editor", "example.ide", True)).poll_once()
            on_spawn(os.getpid())
            return os.getpid()
        log_path.parent.mkdir(exist_ok=True)
        with log_path.open("wb") as log:
            child = subprocess.Popen(
                argv,
                stdout=log,
                stderr=log,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
        processes[child.pid] = child
        on_spawn(child.pid)
        return child.pid

    def terminate(pid, timeout):
        nonlocal logger_live
        if pid == os.getpid():
            logger_live = False
            return True
        child = processes[pid]
        child.terminate()
        return child.wait(timeout=timeout) == 0

    services.start_screen = None
    services.display = lambda _: (0, 320, 180)
    services.flash = flash
    services.spawn = spawn
    services.is_alive = lambda pid: logger_live if pid == os.getpid() else processes[pid].poll() is None
    services.terminate = terminate
    try:
        start_session("P900", "S01", cfg, 65, root=tmp_path, services=services)
        status = gaze_status(folder, cfg, services=services)
        assert status["ok"] and status["n_samples_saved"] > 0, status
        time.sleep(1.2)

        # Generate the matching test pattern on stop with a real fragmented H.264 stream.
        def timed_flash(index):
            result = flash(index)
            spacing = round((markers[1] - markers[0]) * 30 / 1e9)
            source = f"color=gray:size=320x180:rate=30:duration={spacing / 30 + 2}"
            for first in (12, 12 + spacing):
                for i in range(6):
                    k = first + 3 * i
                    color = "black" if i % 2 else "white"
                    source += f",drawbox=color={color}:t=fill:enable='between(n,{k},{k + 2})'"
            cmd = encode_command(["-f", "lavfi", "-i", source], (320, 180))
            writer = Checkpoints(folder / "video_chunks", 1)
            writer.feed(subprocess.check_output(cmd))
            writer.finish()
            return result

        services.flash = timed_flash
        summary = stop_session(folder, cfg, services=services)
    finally:
        for child in processes.values():
            if child.poll() is None:
                child.kill()
                child.wait()
    assert summary.gaze["status"] == "complete"
    assert summary.warnings == []
    simulator.calibrate(folder, cfg, None, "validation_post.json")
    counts, issues = audit(folder)
    assert issues == []
    assert counts["gaze samples"] == summary.gaze["n_samples"]
    report = generate_replay(folder, cfg.quality)
    assert "end" in report["markers"] and report["gaze"]["n_valid"] > 0
    found = classify(folder, cfg.quality.max_drift_ms, workers=1)
    data, notes = export(tmp_path, "debug")
    assert not notes and len(data["rows"]) == 1
    assert found["fixations"] > 0 and data["rows"][-1]["payload"]["fixations"] == found["fixations"]
    assert all(row["payload"]["synthetic"] for row in data["rows"])
    assert data["rows"][-1]["payload"]["gazeStatus"] == "complete"
