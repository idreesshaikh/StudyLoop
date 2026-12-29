"""Screen-only capture through the desktop bridge, with an inert display."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studytrace.config import load_config
from studytrace.device import DisplayInfo

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bridge", ROOT / "src/main/bridge/studygaze_bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class CaptureBridgeTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.common = ["--config", str(ROOT.parent / "studytrace/config.toml"), "--root", str(self.root)]
        display = DisplayInfo("Mock display", 2560, 1440, 1, True, (600, 340))
        for target, result in [
            ("studytrace.device.list_displays", [display]),
            ("studytrace.screen_recorder.check_encoder", "Video encoder"),
            ("studytrace.device.find_tracker", None),
        ]:
            stub = patch(target, return_value=result)
            setattr(self, target.split(".")[-1], stub.start())
            self.addCleanup(stub.stop)
        for key in ("screen_permission", "recordings_drive"):
            stub = patch.object(bridge, key, return_value="OK")
            stub.start()
            self.addCleanup(stub.stop)

    def test_a_screen_only_check_needs_no_tracker(self):
        args = ["preflight", *self.common]
        self.assertEqual(bridge.main([*args, "--gaze", "none"]), 0)
        self.check_encoder.assert_called_once()
        self.find_tracker.assert_not_called()

    def test_screen_only_start_transfers_quality_and_segments(self):
        runtime = self.root / "runtime.toml"
        with patch.object(bridge.os, "execv") as run:
            bridge.main(
                [
                    "start",
                    "P100",
                    "S02",
                    *self.common,
                    "--runtime-config",
                    str(runtime),
                    "--gaze",
                    "none",
                    "--video-quality",
                    "720p",
                    "--segment-seconds",
                    "12",
                ]
            )
        run.assert_called_once()
        self.find_tracker.assert_not_called()
        capture = load_config(runtime).capture
        self.assertEqual((capture.gaze, capture.video, capture.segment_seconds), ("none", "720p", 12))
