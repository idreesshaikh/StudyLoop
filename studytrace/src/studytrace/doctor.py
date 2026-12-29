"""``studytrace doctor``: what this computer records with, and what has to be fixed first.

A check is a line, with the fix under it when there is something to do. Imports are tested in separate processes so TittaPy and tobii_research are never loaded together.
"""

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .config import Config
from .device import DeviceInfo, NoTrackerFound, SetupReport, evaluate_setup, list_displays, read_device_info

INSTALL_AGAIN = "Install StudyTrace again; docs/setup.md says how."
IMPORTS = ("cv2", "h5py")
EYE_TRACKING_IMPORTS = (
    "TittaPy_v2",
    "titta.Titta",
    "psychopy.visual",
    "scipy.sparse.linalg",
    "tobii_research",
    "pyautogui",
    "screeninfo",
)


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # "ok" | "warn" | "fail"
    detail: str
    fix: str = ""


def check_imports(name: str, modules: tuple) -> list:
    """What can't be loaded, as one line; nothing when all of it can."""
    failed = []
    for module in modules:
        result = subprocess.run(
            [sys.executable, "-I", "-c", f"import {module}"], capture_output=True, text=True, timeout=180
        )
        if result.returncode:
            failed.append(f"{module} ({(result.stderr.strip().splitlines() or ['no reason given'])[-1]})")
    return [Check(name, "fail", f"can't load {', '.join(failed)}", INSTALL_AGAIN)] if failed else []


def versions() -> Check:
    """For a report of a problem."""
    mac = platform.mac_ver()[0]
    system = f"macOS {mac}" if mac else platform.freedesktop_os_release().get("PRETTY_NAME", platform.platform())
    detail = f"{__version__}, {system}, Python {platform.python_version()}"
    return Check("StudyTrace", "ok", detail)


def check_screen() -> Check:
    from .desktop import SCREEN_ACCESS, screen_access

    if screen_access():
        return Check("Screen recording", "ok", "allowed")
    return Check("Screen recording", "fail", "not allowed for this terminal", SCREEN_ACCESS)


def check_codegrits(cfg: Config) -> Check:
    from .codegrits_control import check_ready

    try:
        check_ready(cfg)
    except (RuntimeError, OSError, ValueError) as error:
        return Check("CodeGRITS", "fail", str(error), "docs/setup.md says how CodeGRITS is set up.")
    return Check("CodeGRITS", "ok", "can be started and stopped")


RESERVE = 1e9  # bytes left free after a session's video is saved, as while recording (session.DISK_RESERVE)


def recording_rate(root: Path, last: int = 5) -> float | None:
    """Bytes a minute the last ``last`` finished sessions under ``root`` of at least five minutes take on disk. None
    when there is none."""
    found = []
    for meta_file in Path(root).glob("*/*/metadata.json"):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        start, end = (meta.get(key) if isinstance(meta, dict) else None for key in ("created_unix_ms", "ended_unix_ms"))
        if all(isinstance(t, int | float) and not isinstance(t, bool) for t in (start, end)) and end - start >= 300_000:
            found.append((end, (end - start) / 60_000, meta_file.parent))
    sessions = sorted(found, key=lambda item: item[0], reverse=True)[:last]
    if not sessions:
        return None
    return sum(_size(folder) for _, _, folder in sessions) / sum(m for _, m, _ in sessions)


def _size(folder: Path) -> int:
    total = 0
    for parent, _, names in os.walk(folder):  # links are not followed
        for name in names:
            try:
                total += os.lstat(os.path.join(parent, name)).st_size
            except OSError:
                pass
    return total


def room(free_bytes: float, rate: float | None) -> str:
    """What is free, and how long a recording it holds at ``rate`` (``recording_rate``). Saving the video at the stop
    copies it once more, so a minute of recording is counted twice."""
    free = f"{free_bytes / 1e9:.1f} GB free"
    if not rate:
        return free
    hours, rest = divmod(max(0, int((free_bytes - RESERVE) / (2 * rate))), 60)
    return f"{free}, room for about {f'{hours} h {rest:02d} min' if hours else f'{rest} min'} of recording"


def check_disk(free_bytes: float, min_gb: float, rate: float | None = None) -> Check:
    if free_bytes < min_gb * 1e9:
        fix = "Free some space, or record to another drive with --root."
        return Check("Disk", "fail", f"{room(free_bytes, None)}, and a session needs {min_gb:g} GB", fix)
    detail = room(free_bytes, rate)
    if free_bytes < 2 * min_gb * 1e9:
        return Check("Disk", "warn", detail, "Free some space before a long session.")
    return Check("Disk", "ok", detail)


def checks_from_setup(info: DeviceInfo, report: SetupReport) -> list:
    checks = [Check("Eye tracker", "ok", f"{info.model} {info.serial}, {info.frequency_hz:g} Hz")]
    area = next((p for p in report.problems if "display area" in p), None)
    if area:
        fix = "Run the display setup for this monitor in Tobii Pro Eye Tracker Manager."
        checks.append(Check("Display setup", "fail", area, fix))
    if not report.display_found:
        fix = "Connect the monitor named in config.toml."
        checks.append(Check("Participant monitor", "fail", "not connected", fix))
    elif not report.display_is_main:
        fix = "Make it the main display in the system's display settings."
        checks.append(Check("Participant monitor", "fail", "not the main display", fix))
    else:
        checks.append(Check("Participant monitor", "ok", "the main display"))
    return checks


def exit_code(checks: list) -> int:
    return 1 if any(c.status == "fail" for c in checks) else 0


def render(checks: list) -> str:
    width = max(len(c.name) for c in checks) + 2
    lines = []
    for c in checks:
        lines.append(f"{c.name:<{width}}{c.detail}")
        if c.fix:
            lines.append(f"{'':<{width}}{c.fix}")
    fails = sum(c.status == "fail" for c in checks)
    end = "Ready to record." if not fails else f"{fails} thing{'s' if fails != 1 else ''} to fix first."
    return "\n".join([*lines, "", end]) + "\n"


def check_eye_tracking(cfg: Config) -> list:
    """The tracker, once the part that records gaze works. Without that part, only what to add."""
    if not any(importlib.util.find_spec(module.partition(".")[0]) for module in EYE_TRACKING_IMPORTS):
        missing = "software not installed; sessions without gaze work"
        return [Check("Eye tracker", "warn", missing, "docs/setup.md says how to add it.")]
    if broken := check_imports("Eye tracker", EYE_TRACKING_IMPORTS):
        return broken
    try:
        info = read_device_info()
    except NoTrackerFound:
        fix = "Check its cable and power. Tobii Pro Eye Tracker Manager has to be installed too."
        return [Check("Eye tracker", "fail", "none found; sessions without gaze work", fix)]
    return checks_from_setup(info, evaluate_setup(info, list_displays(), cfg))


def run_doctor(cfg: Config, recordings: Path, codegrits: bool = False) -> list:
    checks = [*(check_imports("StudyTrace", IMPORTS) or [versions()]), check_screen(), *check_eye_tracking(cfg)]
    if codegrits:
        checks.append(check_codegrits(cfg))
    measured = recordings
    while not measured.exists() and measured != measured.parent:  # a recordings folder not made yet: its drive
        measured = measured.parent
    checks.append(check_disk(shutil.disk_usage(measured).free, cfg.quality.min_free_gb, recording_rate(recordings)))
    return checks
