"""StudyGaze carries StudyTrace without the eye-tracking part: what its base dependencies install has to be enough."""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# What `dependencies` in pyproject.toml puts beside the standard library, by the names Python imports.
BASE = (
    "AppKit Cocoa CoreFoundation Foundation PyObjCTools Quartz cv2 dateutil h5py imageio_ffmpeg jeepney numpy objc pandas "
    "pytz six tomli tzdata studytrace"
)

CHECK = """
import importlib, pkgutil, sys

class Refuse:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] not in allowed:
            raise ModuleNotFoundError(f"{name} is not in the base install")

allowed = set(sys.argv[1].split()) | set(sys.stdlib_module_names)
import numpy, pandas, cv2, h5py  # they try optional packages themselves
sys.meta_path.insert(0, Refuse())
import studytrace
for module in pkgutil.iter_modules(studytrace.__path__):
    if module.name == "wayland" and sys.platform != "linux":
        continue
    importlib.import_module(f"studytrace.{module.name}")
"""


def test_every_module_loads_without_the_eye_tracking_part():
    result = subprocess.run([sys.executable, "-c", CHECK, BASE], cwd=REPO / "src", capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
