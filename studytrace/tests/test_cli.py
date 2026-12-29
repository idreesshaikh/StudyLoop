import json
import signal
from pathlib import Path
from types import SimpleNamespace

import pytest

from studytrace import cli
from studytrace.calibration import EyeMetrics, TargetResult
from studytrace.config import Config, load_config


def test_suspend_during_calibration_cancels_and_restores_signal_handler(monkeypatch, capsys):
    if not hasattr(signal, "SIGTSTP"):
        pytest.skip("SIGTSTP unavailable")
    previous = signal.getsignal(signal.SIGTSTP)
    monkeypatch.setattr(cli, "cmd_calibrate", lambda args: signal.raise_signal(signal.SIGTSTP))
    assert cli.main(["calibrate", "P000", "S01", "--distance", "65"]) == 130
    assert signal.getsignal(signal.SIGTSTP) == previous
    assert "interrupted" in capsys.readouterr().out


def run(argv, tmp_path, capsys):
    full = [*argv, "--root", str(tmp_path / "recordings")] if "--root" not in argv else argv
    return cli.main(full), capsys.readouterr().out


def test_help_lists_the_small_command_set(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    listed = [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
    assert listed[:4] == ["doctor", "smoke", "calibrate", "start"]  # in the order a study needs them
    assert all(len(line) <= 80 for line in out.splitlines())
    assert set(cli.TOOLS) - set(listed) == {"session-overview"}
    with pytest.raises(SystemExit):
        cli.main([])
    assert capsys.readouterr().out == out


@pytest.mark.parametrize("command", ["mark", "events", "permissions", "plugins"])
def test_researcher_event_commands_are_removed(command, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([command])
    assert exc.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_participant_ids_are_validated_before_anything_runs(tmp_path, capsys):
    code, out = run(["start", "Alice", "S01", "--distance", "65"], tmp_path, capsys)
    assert code == 1 and "P01" in out
    assert not (tmp_path / "recordings").exists()


def test_calibrate_requires_a_distance_unless_validating(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["calibrate", "P001", "S01"])
    assert exc.value.code == 2


def test_start_passes_ids_distance_root_and_config(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_start(participant, session, cfg, distance, *, root, with_codegrits=False, services=None):
        seen.update(
            participant=participant,
            session=session,
            distance=distance,
            root=root,
            cfg=cfg,
            with_codegrits=with_codegrits,
        )
        return type("Handle", (), {"session_dir": root / participant / session, "codegrits_minutes": 169})()

    monkeypatch.setattr(cli, "start_session", fake_start)
    code, out = run(["start", "P007", "S02", "--distance", "70", "--codegrits"], tmp_path, capsys)
    assert code == 0 and f"studytrace stop P007 S02 --root {tmp_path / 'recordings'}\n" in out
    assert "The JetBrains IDE has memory for about 2 h 49 min of CodeGRITS gaze" in out
    assert (seen["participant"], seen["session"], seen["distance"]) == ("P007", "S02", 70.0)
    assert seen["root"] == tmp_path / "recordings" and isinstance(seen["cfg"], Config)
    assert seen["with_codegrits"] is True


def test_start_reports_a_failed_start_as_an_error_not_a_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "start_session", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("only 3.0 GB free")))
    code, out = run(["start", "P007", "S02", "--distance", "70"], tmp_path, capsys)
    assert code == 1 and "3.0 GB free" in out


def test_stop_and_recover_pass_the_session_folder(tmp_path, monkeypatch, capsys):
    calls = []
    summary = type(
        "Summary", (), {"gaze": {"n_samples": 5400, "missing_pct": 3.14}, "codegrits_runs": [], "warnings": ["w1"]}
    )()
    monkeypatch.setattr(cli, "stop_session", lambda sd, cfg, **k: calls.append(("stop", sd)) or summary)
    monkeypatch.setattr(cli, "recover_session", lambda sd, cfg, **k: calls.append(("recover", sd)) or summary)
    assert run(["stop", "P001", "S01"], tmp_path, capsys)[0] == 2
    code, out = run(["recover", "P001", "S01"], tmp_path, capsys)
    expect = tmp_path / "recordings" / "P001" / "S01"
    assert code == 0
    assert out == f"Saved in {expect}\nGaze: 5,400 samples, 3.1% of them without eyes\nWARNING: w1\n"
    assert calls == [("stop", expect), ("recover", expect)]


def test_replay_passes_gaze_options_and_config(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_replay(session_dir, quality, **options):
        seen.update(session_dir=session_dir, quality=quality, **options)
        return {"overlay": {"n_frames": 3}, "warnings": []}

    monkeypatch.setattr(cli, "generate_replay", fake_replay)
    code, out = run(
        ["replay", "P001", "S01", "--dot-radius", "9", "--opacity", "0.7", "--color", "255,0,0", "--trail-ms", "300"],
        tmp_path,
        capsys,
    )
    repo = load_config()
    assert code == 0 and out == f"Saved in {seen['session_dir'] / 'derived' / 'gaze-replay.mp4'}\n"
    assert seen["dot_radius_px"] == 9 and seen["opacity"] == 0.7 and seen["trail_ms"] == 300
    assert seen["color_bgr"] == (0, 0, 255) and seen["max_gap_ms"] is None
    assert seen["session_dir"] == tmp_path / "recordings" / "P001" / "S01"
    assert seen["quality"] == repo.quality


def test_replay_rejects_variant_modes(tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(["replay", "P001", "S01", "--variants", "--root", str(tmp_path)])
    assert exc.value.code == 2


def test_replay_marker_failure_does_not_write_a_replay(tmp_path, monkeypatch, capsys):
    from studytrace.sync import MarkerNotFound

    monkeypatch.setattr(cli, "generate_replay", lambda *a, **k: (_ for _ in ()).throw(MarkerNotFound("no marker")))
    code, out = run(["replay", "P001", "S01"], tmp_path, capsys)
    assert code == 1 and "No replay was written" in out


def test_a_replay_with_warnings_exits_with_2_and_prints_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "generate_replay", lambda sd, q, **kw: {"warnings": ["inspect clock pair"]})
    code, out = run(["replay", "P001", "S01"], tmp_path, capsys)
    assert code == 2 and "WARNING: inspect clock pair" in out


def test_status_reports_ok_and_each_problem(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "gaze_status", lambda *a, **k: {"ok": True, "problems": [], "n_samples_saved": 4321})
    code, out = run(["status", "P001", "S01"], tmp_path, capsys)
    assert code == 0 and "4321" in out
    monkeypatch.setattr(
        cli,
        "gaze_status",
        lambda *a, **k: {"ok": False, "problems": ["no gaze samples are arriving"], "n_samples_saved": 9},
    )
    code, out = run(["status", "P001", "S01"], tmp_path, capsys)
    assert code == 1 and "PROBLEM: no gaze samples are arriving" in out


def test_align_prints_the_offset_and_fails_beyond_the_tolerance(tmp_path, monkeypatch, capsys):
    report = {"offset_ms": 60.0, "peak_corr": 0.97, "ci_ms": 8.0, "tolerance_ms": 100.0, "within_tolerance": True}
    calls = []
    monkeypatch.setattr(cli, "cross_stream_offset", lambda sd, q, **kw: calls.append(kw) or report)
    monkeypatch.setattr("studytrace.timeline.build_timeline", lambda *args: None)
    code, out = run(["align", "P001", "S01"], tmp_path, capsys)
    assert code == 0 and "+60 ms" in out and calls == [{"overwrite": True}]
    monkeypatch.setattr(
        cli,
        "cross_stream_offset",
        lambda sd, q, **kw: {**report, "offset_ms": 180.0, "within_tolerance": False},
    )
    code, out = run(["align", "P001", "S01"], tmp_path, capsys)
    assert code == 2 and "beyond the tolerance" in out


def test_doctor_prints_the_report_and_uses_its_exit_code(monkeypatch, capsys):
    from studytrace.doctor import Check

    checks = [Check("python", "ok", "fine")]
    seen = {}
    monkeypatch.setattr(
        cli, "run_doctor", lambda cfg, recordings, codegrits: seen.update(recordings=recordings) or checks
    )
    monkeypatch.setattr(cli, "render", lambda items: "python: fine\n")
    monkeypatch.setattr(cli, "exit_code", lambda items: 3)
    assert cli.main(["doctor", "--root", "/Volumes/Study/recordings"]) == 3
    assert capsys.readouterr().out == "python: fine\n"
    assert seen["recordings"] == Path("/Volumes/Study/recordings")  # the drive a session will be saved on


def test_smoke_passes_the_screen_and_duration(monkeypatch):
    from studytrace import calibration

    seen = {}
    monkeypatch.setattr(
        calibration,
        "corner_smoke_test",
        lambda cfg, *, screen_index, seconds: seen.update(cfg=cfg, screen=screen_index, seconds=seconds),
    )
    assert cli.main(["smoke", "--screen", "1", "--seconds", "3.5"]) == 0
    assert seen["screen"] == 1 and seen["seconds"] == 3.5 and isinstance(seen["cfg"], Config)


def calibration_record(accepted=True, targets=None, measured=True):
    from studytrace.calibration import PRECISION

    metrics = EyeMetrics(accuracy_deg=0.5, precision_rms_s2s_deg=0.2, precision_std_deg=0.3, data_loss_pct=1.0)
    return SimpleNamespace(
        accepted=accepted,
        attempts=2,
        settings={"precision": PRECISION if measured else "Titta 2.2.2's own figures, not RMS-S2S and STD"},
        left=metrics,
        right=metrics,
        targets=targets or [TargetResult(0.5, 0.5, (0.0, 0.0), 0.5)],
    )


def test_calibrate_creates_the_session_and_prints_quality(tmp_path, monkeypatch, capsys):
    from studytrace import calibration

    seen = {}
    monkeypatch.setattr(
        calibration,
        "run_calibration_and_validation",
        lambda session_dir, cfg, distance, **kw: (
            seen.update(session=session_dir, distance=distance, **kw) or calibration_record()
        ),
    )
    code, out = run(["calibrate", "P001", "S01", "--distance", "65", "--name", "cal.json"], tmp_path, capsys)
    assert code == 0
    assert "accepted=True attempts=2" in out
    assert "accuracy 0.50 deg | RMS-S2S 0.20 | STD 0.30 | data loss 1.0%" in out and "region center" in out
    assert seen["session"] == tmp_path / "recordings" / "P001" / "S01"
    assert seen["session"].is_dir()
    assert seen["distance"] == 65.0 and seen["name"] == "cal.json"


def test_validate_only_does_not_need_a_distance_and_can_fail_quality(tmp_path, monkeypatch, capsys):
    from studytrace import calibration

    seen = {}
    monkeypatch.setattr(
        calibration,
        "run_validation_only",
        lambda session_dir, cfg, **kw: (
            seen.update(session=session_dir, **kw) or calibration_record(accepted=False, measured=False)
        ),
    )
    code, out = run(["calibrate", "P001", "S01", "--validate-only"], tmp_path, capsys)
    assert code == 1 and "accepted=False" in out
    assert "RMS-S2S and STD not measured" in out and "0.20" not in out
    assert seen["session"] == tmp_path / "recordings" / "P001" / "S01"
    assert seen["name"] == "validation_post.json" and seen["viewing_distance_cm"] is None


def test_import_codegrits_names_the_runs_and_what_is_wrong_with_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "import_codegrits", lambda session_dir, cfg: (["run-1"], ["not aligned"]))
    code, out = run(["import-codegrits", "P001", "S01"], tmp_path, capsys)
    assert code == 0 and out == "Imported from CodeGRITS: run-1\nWARNING: not aligned\n"


def test_import_codegrits_exits_1_when_nothing_was_copied(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "import_codegrits", lambda session_dir, cfg: ([], []))
    code, out = run(["import-codegrits", "P001", "S01"], tmp_path, capsys)
    assert code == 1 and out.startswith("ERROR: CodeGRITS recorded nothing during this session in ")


def test_align_still_reports_when_the_timeline_cannot_be_rebuilt(tmp_path, monkeypatch, capsys):
    report = {"offset_ms": 10.0, "peak_corr": 0.9, "ci_ms": 5.0, "tolerance_ms": 100.0, "within_tolerance": True}
    monkeypatch.setattr(cli, "cross_stream_offset", lambda sd, q, **kw: report)
    monkeypatch.setattr(
        "studytrace.timeline.build_timeline", lambda *args: (_ for _ in ()).throw(RuntimeError("no rows"))
    )
    code, out = run(["align", "P001", "S01"], tmp_path, capsys)
    assert code == 2 and "timeline could not be refreshed (no rows)" in out


def test_studytrace_debug_reraises_instead_of_printing(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDYTRACE_DEBUG", "1")
    monkeypatch.setattr(cli, "start_session", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("debug me")))
    with pytest.raises(RuntimeError, match="debug me"):
        cli.main(["start", "P001", "S01", "--distance", "65", "--root", str(tmp_path)])


def test_timeline_reads_a_recorder_folder_added_after_the_session(tmp_path, capsys):
    session = tmp_path / "recordings" / "P001" / "S01"
    (session / "studyhelp").mkdir(parents=True)
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": 1_000_000, "ended_unix_ms": 2_800_000}))
    manifest = {
        "contract": 1,
        "recorder": "studyhelp",
        "title": "StudyHelp",
        "version": "1.0.0",
        "captures": ["When the participant opened the help panel."],
        "content": "metadata-only",
        "events": ["events.jsonl"],
    }
    (session / "studyhelp" / "recorder.json").write_text(json.dumps(manifest))
    event = {
        "v": 6,
        "ts": "1970-01-01T00:17:00.000Z",
        "sessionId": "P001-S01",
        "participantId": "P001",
        "condition": "",
        "seq": 0,
        "type": "help_opened",
        "payload": {},
        "source": "studyhelp",
    }
    (session / "studyhelp" / "events.jsonl").write_text(json.dumps(event) + "\n")
    code, out = run(["timeline", "P001", "S01"], tmp_path, capsys)
    assert (code, out.splitlines()[0]) == (0, f"1 timeline row saved to {session / 'derived' / 'timeline.csv'}")
    assert "studyhelp,help_opened" in (session / "derived" / "timeline.csv").read_text()
    (session / "session.json").write_text("{}")
    assert run(["timeline", "P001", "S01"], tmp_path, capsys)[0] == 1


def test_a_distance_in_the_wrong_unit_stops_calibrate_and_start_before_anything_runs(tmp_path, capsys):
    for command in ("calibrate", "start"):
        for distance in ("650", "0.65", "nan", "-5"):
            code, out = run([command, "P001", "S01", "--distance", distance], tmp_path, capsys)
            assert code == 1 and "20 to 200 cm" in out, (command, distance, out)
    assert not (tmp_path / "recordings").exists()


def test_calibrate_name_cannot_escape_session(tmp_path, capsys):
    code, out = run(["calibrate", "P001", "S01", "--distance", "65", "--name", "../escape.json"], tmp_path, capsys)
    assert code == 1 and "plain file name" in out
    assert not (tmp_path / "recordings").exists()


def test_every_command_runs_through_the_console_script(capsys):
    """`uv run studytrace` and `./studytrace` take the same commands: the tools with parsers of their own included."""
    for name in cli.TOOLS:
        with pytest.raises(SystemExit) as stop:
            cli.main([name, "--help"])
        assert stop.value.code == 0
        assert f"usage: studytrace {name}" in capsys.readouterr().out
