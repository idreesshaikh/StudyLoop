import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studytrace.config import CodegritsConfig, Config, DisplayConfig, QualityConfig, load_config
from studytrace.device import DisplayInfo

BRIDGE = Path(__file__).resolve().parents[1] / "src/main/bridge/studygaze_bridge.py"
spec = importlib.util.spec_from_file_location("studygaze_bridge", BRIDGE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class StreamTests(unittest.TestCase):
    def test_requires_five_distinct_samples_and_always_unsubscribes(self):
        sdk = SimpleNamespace(EYETRACKER_GAZE_DATA="gaze")
        for times in ([1, 2, 3, 4, 5], [1, 1, 2, 3, 4], []):
            with self.subTest(times=times):
                subscriptions = []

                def subscribe(topic, callback, *, as_dictionary):
                    self.assertTrue(as_dictionary)
                    subscriptions.append((topic, callback))
                    for stamp in times:
                        callback({"system_time_stamp": stamp})

                tracker = SimpleNamespace(
                    subscribe_to=subscribe, unsubscribe_from=lambda *args: subscriptions.remove(args)
                )
                if len(set(times)) == 5:
                    bridge.stream_check(tracker, sdk, timeout=0)
                else:
                    with self.assertRaisesRegex(RuntimeError, "five fresh samples"):
                        bridge.stream_check(tracker, sdk, timeout=0)
                self.assertEqual(subscriptions, [])


class ParticipantDisplayTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.dell = DisplayInfo("DELL P2725QE", 3840, 2160, 1, False, (600, 340))
        self.built_in = DisplayInfo("Built-in Retina Display", 2560, 1664, 2, True, (286, 186))
        self.cfg = Config(
            DisplayConfig("DELL P2725QE", 597.0, 336.0),
            QualityConfig(**{key: 1 for key in QualityConfig.__dataclass_fields__}),
            CodegritsConfig(self.directory / 'IntelliJ "study" output', 1.0),
        )

    def test_unplugged_or_secondary_dell_does_not_override_current_main_display(self):
        for displays in ([self.built_in], [self.dell, self.built_in]):
            selected, main = bridge.participant_display_config(self.cfg, displays)
            self.assertEqual(main, self.built_in)
            self.assertEqual(selected.display, DisplayConfig(self.built_in.name))
        self.assertEqual(self.cfg.display.width_mm, 597)

    def test_main_display_keeps_its_named_measurements_and_round_trips_for_the_cli(self):
        from dataclasses import replace

        selected, _ = bridge.participant_display_config(self.cfg, [replace(self.dell, is_main=True)])
        self.assertEqual(selected.display, self.cfg.display)
        config_path = self.directory / "effective.toml"
        bridge.studytrace_config_file(selected, config_path)
        self.assertEqual(load_config(config_path), selected)

    def test_identically_named_displays_use_macos_primary_with_reported_sizes(self):
        from dataclasses import replace

        main = replace(self.dell, is_main=True)
        selected, display = bridge.participant_display_config(self.cfg, [self.dell, main])
        self.assertIs(display, main)
        self.assertEqual(selected.display, DisplayConfig(self.dell.name))
        with self.assertRaisesRegex(RuntimeError, "No connected displays detected"):
            bridge.participant_display_config(self.cfg, [])

    def test_explicit_display_selection_keeps_measurements_only_for_the_named_screen(self):
        selected, display = bridge.participant_display_config(self.cfg, [self.built_in, self.dell], 1)
        self.assertIs(display, self.dell)
        self.assertEqual(selected.display, self.cfg.display)
        selected, display = bridge.participant_display_config(self.cfg, [self.built_in, self.dell], 0)
        self.assertIs(display, self.built_in)
        self.assertEqual(selected.display, DisplayConfig(self.built_in.name))
        with self.assertRaisesRegex(ValueError, "no longer connected"):
            bridge.participant_display_config(self.cfg, [self.built_in], 1)

    def test_health_passes_the_disk_countdown_to_the_app(self):
        import contextlib
        import io

        config_path = self.directory / "config.toml"
        bridge.studytrace_config_file(self.cfg, config_path)
        folder = self.directory / "P01" / "S01"
        folder.mkdir(parents=True)
        (folder / "session.json").write_text("{}")
        out = io.StringIO()
        with (
            patch(
                "studytrace.session.gaze_status",
                return_value={
                    "ok": True,
                    "problems": [],
                    "n_samples_saved": 9,
                    "exited": False,
                    "disk_minutes_left": 210,
                },
            ),
            contextlib.redirect_stdout(out),
        ):
            bridge.main(["health", "P01", "S01", "--root", str(self.directory), "--config", str(config_path)])
        self.assertEqual(
            json.loads(out.getvalue()),
            {
                "running": True,
                "ok": True,
                "problems": [],
                "samplesSaved": 9,
                "exited": False,
                "diskMinutesLeft": 210,
                "away": None,
            },
        )
        out = io.StringIO()
        with (
            patch(
                "studytrace.session.gaze_status",
                return_value={
                    "ok": True,
                    "problems": [],
                    "n_samples_saved": 9,
                    "exited": False,
                    "disk_minutes_left": 210,
                    "away": {"n": 2, "s": 400.0, "last": [1_000, 241_000]},
                },
            ),
            contextlib.redirect_stdout(out),
        ):
            bridge.main(["health", "P01", "S01", "--root", str(self.directory), "--config", str(config_path)])
        self.assertEqual(json.loads(out.getvalue())["away"], {"count": 2, "lastFrom": 1_000, "lastTo": 241_000})

    def test_accuracy_check_refuses_a_session_that_is_not_recording(self):
        import contextlib
        import io

        config_path = self.directory / "config.toml"
        bridge.studytrace_config_file(self.cfg, config_path)
        (self.directory / "P01" / "S01").mkdir(parents=True)
        err = io.StringIO()
        with patch("studytrace.desktop.show_targets") as show, contextlib.redirect_stderr(err):
            code = bridge.main(
                ["check-accuracy", "P01", "S01", "--root", str(self.directory), "--config", str(config_path)]
            )
        self.assertEqual(code, 1)
        self.assertIn("Check failed: this session is not recording", err.getvalue())
        show.assert_not_called()

    def test_accuracy_check_shows_targets_on_the_recorded_display(self):
        import contextlib
        import io

        config_path = self.directory / "config.toml"
        bridge.studytrace_config_file(self.cfg, config_path)
        folder = self.directory / "P01" / "S01"
        folder.mkdir(parents=True)
        (folder / "metadata.json").write_text('{"capture": {"gaze": "tobii"}}')
        record = {"check": 1, "shown_unix_ms": [0, 9500], "left": {"accuracy_deg": 0.5}, "right": {"accuracy_deg": 1.4}}
        out = io.StringIO()
        with (
            patch("studytrace.accuracy_check.refusal", return_value=None),
            patch.object(bridge, "recording_display", return_value=(1, 2560, 1440)),
            patch("studytrace.device.list_displays", return_value=[]),
            patch("studytrace.replay.load_clock_map"),
            patch("studytrace.accuracy_check.run_check", return_value=record) as run,
            contextlib.redirect_stdout(out),
        ):
            code = bridge.main(
                ["check-accuracy", "P01", "S01", "--root", str(self.directory), "--config", str(config_path)]
            )
        self.assertEqual(run.call_args.args, (folder, 1))
        self.assertEqual(code, 2)  # the right eye is over the 1 deg limit
        self.assertIn("right eye accuracy 1.40 deg is over the", out.getvalue())

    def test_agent_log_folders_survive_the_runtime_config(self):
        from dataclasses import replace

        logs = ("~/other home/.claude", 'a "quoted" folder')
        cfg = replace(self.cfg, capture=replace(self.cfg.capture, agent_logs=logs))
        bridge.studytrace_config_file(cfg, self.directory / "agents.toml")
        self.assertEqual(load_config(self.directory / "agents.toml").capture.agent_logs, logs)

    def test_calibration_cli_uses_the_same_resolved_display_as_the_guard(self):
        config_path = self.directory / "config.toml"
        runtime_path = self.directory / "runtime.toml"
        bridge.studytrace_config_file(self.cfg, config_path)
        with (
            patch("studytrace.device.list_displays", return_value=[self.built_in]),
            patch.object(bridge, "tracker_setup") as guard,
            patch.object(bridge.os, "execv") as execute,
        ):
            bridge.main(
                [
                    "calibrate",
                    "P123",
                    "S01",
                    "--distance",
                    "60",
                    "--config",
                    str(config_path),
                    "--root",
                    str(self.directory),
                    "--runtime-config",
                    str(runtime_path),
                ]
            )
        argv = execute.call_args.args[1]
        self.assertEqual(argv[argv.index("--config") + 1], str(runtime_path))
        self.assertNotIn("--runtime-config", argv)
        self.assertEqual(guard.call_args.args[0], load_config(runtime_path))
        self.assertEqual(load_config(config_path), self.cfg)

    def test_end_flash_targets_the_original_display_after_a_primary_change(self):
        (self.directory / "calibration.json").write_text(
            json.dumps({"display": {"name": self.dell.name}}), encoding="utf-8"
        )
        self.assertEqual(bridge.recording_display(self.directory, [self.built_in, self.dell]), (1, 3840, 2160))
        with self.assertRaisesRegex(RuntimeError, "original participant display"):
            bridge.recording_display(self.directory, [self.built_in])


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.blob = self.directory / "calibration.bin"
        self.blob.write_bytes(b"tracker calibration")
        self.record_path = self.directory / "calibration.json"
        self.report = {
            "accepted": True,
            "device": {"serial": "spark-1", "display_area_mm": [597, 336]},
            "display": {"name": "Participant display"},
            "left": {"accuracy_deg": 0.45, "data_loss_pct": 2},
            "right": {"accuracy_deg": 0.52, "data_loss_pct": 3},
            "calibration_blob": {
                "file": self.blob.name,
                "sha256": hashlib.sha256(self.blob.read_bytes()).hexdigest(),
                "bytes": self.blob.stat().st_size,
            },
        }
        self.config = SimpleNamespace(
            quality=SimpleNamespace(
                display_tolerance_mm=3,
                reported_size_tolerance_mm=10,
                max_accuracy_deg=1.0,
                max_data_loss_pct=20,
            )
        )
        self.tracker = SimpleNamespace(serial="spark-1", display_area_mm=(597, 336))
        self.display = SimpleNamespace(name="Participant display")

    def check_calibration(self):
        self.record_path.write_text(json.dumps(self.report), encoding="utf-8")
        bridge.check_session_calibration(self.directory, self.config, self.tracker, self.display)

    def test_uses_selected_recordings_volume_and_protocol_minimum(self):
        with patch.object(bridge.shutil, "disk_usage", return_value=SimpleNamespace(free=2_400_000_000)) as usage:
            with self.assertRaisesRegex(RuntimeError, "2.4 GB.*10 GB"):
                bridge.recordings_drive(self.directory / "pilot", 10)
            usage.assert_called_once_with(self.directory)

    def test_says_how_long_a_recording_the_drive_holds(self):
        root = self.directory / "recordings"
        session = root / "P01" / "S01"
        session.mkdir(parents=True)
        (session / "metadata.json").write_text(json.dumps({"created_unix_ms": 0, "ended_unix_ms": 600_000}))
        (session / "screen.mov").write_bytes(b"x" * 10_000)
        with patch.object(bridge.shutil, "disk_usage", return_value=SimpleNamespace(free=20_000_000_000)):
            self.assertRegex(
                bridge.recordings_drive(root, 10), r"^20\.0 GB free, room for about \d+ h \d\d min of recording\.$"
            )
            self.assertEqual(bridge.recordings_drive(self.directory / "empty", 10), "20.0 GB free.")  # no session yet

    def test_accepts_matching_tracker_display_and_quality(self):
        self.check_calibration()

    def test_refuses_a_swapped_tracker_or_display(self):
        self.tracker.serial = "spark-2"
        with self.assertRaisesRegex(RuntimeError, "connected tracker"):
            self.check_calibration()
        self.tracker.serial = "spark-1"
        self.display.name = "Other display"
        with self.assertRaisesRegex(RuntimeError, "display changed"):
            self.check_calibration()

    def test_refuses_changed_tracker_geometry(self):
        self.tracker.display_area_mm = (610, 350)
        with self.assertRaisesRegex(RuntimeError, "display setup changed"):
            self.check_calibration()

    def test_refuses_metrics_over_the_current_threshold_and_damaged_blob(self):
        self.report["right"]["data_loss_pct"] = 25
        with self.assertRaisesRegex(RuntimeError, "quality limits"):
            self.check_calibration()
        self.blob.write_bytes(b"wrong calibration")
        with self.assertRaisesRegex(RuntimeError, "recorded fingerprint"):
            self.check_calibration()

    def test_stop_never_blocks_on_a_missing_original_display(self):
        from types import SimpleNamespace

        with (
            patch.object(bridge, "recording_display", side_effect=RuntimeError("display unplugged")),
            patch("studytrace.session.stop_session", return_value=SimpleNamespace(gaze={}, warnings=[])) as stop,
        ):
            bridge.stop_recording(self.directory, self.config)
        services = stop.call_args.kwargs["services"]
        with self.assertRaisesRegex(RuntimeError, "end flash"):
            services.display(self.config)


if __name__ == "__main__":
    unittest.main()
