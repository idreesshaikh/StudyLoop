"""The eye tracker's identity and stored display area versus the real participant screen.

Uses ``tobii_research`` (imported lazily, inside ``read_device_info``) and never ``TittaPy``, so the two SDKs
never meet in one process. Display enumeration is the only OS-specific part and lives in ``macos.py``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from .config import Config

NO_TRACKER = (
    "No Tobii eye tracker found. Check its cable and power. Tobii Pro Eye Tracker Manager has to be installed too."
)


class NoTrackerFound(RuntimeError):
    """No Tobii eye tracker answered on this machine."""


@dataclass(frozen=True)
class DeviceInfo:
    model: str
    serial: str
    firmware: str
    frequency_hz: float
    display_area_mm: tuple  # (width, height) of the display area stored on the tracker
    address: str


@dataclass(frozen=True)
class DisplayInfo:
    name: str
    width_px: int  # rendered pixels (points x scale)
    height_px: int
    scale: float
    is_main: bool
    physical_mm: tuple | None  # (width, height) as the display reports it (approximate), None if unreported


@dataclass(frozen=True)
class DisplayAreaCheck:
    ok: bool
    width_delta_mm: float  # stored minus expected
    height_delta_mm: float


@dataclass(frozen=True)
class SetupReport:
    area_check: DisplayAreaCheck | None
    display_found: bool
    display_is_main: bool
    problems: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def find_tracker():
    """The first Tobii eye tracker on this machine (``tobii_research`` is imported here, lazily, never TittaPy)."""
    import tobii_research as tr  # lazy: keeps this module SDK-free at import time

    found = tr.find_all_eyetrackers()
    if not found:
        raise NoTrackerFound(NO_TRACKER)
    return found[0]


def read_device_info(tracker=None) -> DeviceInfo:
    """Read identity, frequency and stored display area. ``tracker`` may be injected (tests)."""
    tracker = tracker or find_tracker()
    area = tracker.get_display_area()
    return DeviceInfo(
        model=tracker.model,
        serial=tracker.serial_number,
        firmware=tracker.firmware_version,
        frequency_hz=float(tracker.get_gaze_output_frequency()),
        display_area_mm=(float(area.width), float(area.height)),
        address=tracker.address,
    )


def list_displays() -> list:
    from . import macos

    return [DisplayInfo(**screen) for screen in macos.screens()]


def participant_display(displays: Sequence[DisplayInfo], cfg: Config) -> DisplayInfo:
    """The configured monitor (by name), or the main display when no name is configured."""
    if not cfg.display.name:
        main = [d for d in displays if d.is_main]
        if not main:
            raise ValueError("no main display found")
        return main[0]
    needle = cfg.display.name.lower()
    hits = [d for d in displays if needle in d.name.lower()]
    if not hits:
        raise ValueError(f"no connected display matches display.name = {cfg.display.name!r}")
    if len(hits) > 1:
        raise ValueError(f"display.name = {cfg.display.name!r} matches {len(hits)} displays: make it more specific")
    return hits[0]


def expected_area_mm(display: DisplayInfo, cfg: Config) -> tuple:
    """The screen's visible size: measured values from the config, else what the display reports."""
    if cfg.display.width_mm is not None and cfg.display.height_mm is not None:
        return (cfg.display.width_mm, cfg.display.height_mm)
    if display.physical_mm is not None:
        return display.physical_mm
    raise ValueError("the display does not report its size: set display.width_mm and display.height_mm in config.toml")


def measured_size(cfg: Config) -> bool:
    return cfg.display.width_mm is not None and cfg.display.height_mm is not None


def area_tolerance_mm(cfg: Config) -> float:
    """Measured sizes use the strict tolerance. A size the display reports itself is often rounded to the centimetre."""
    if measured_size(cfg):
        return cfg.quality.display_tolerance_mm
    return max(cfg.quality.display_tolerance_mm, cfg.quality.reported_size_tolerance_mm)


def compare_display_area(stored_mm, expected_mm, tol_mm: float) -> DisplayAreaCheck:
    dw = stored_mm[0] - expected_mm[0]
    dh = stored_mm[1] - expected_mm[1]
    return DisplayAreaCheck(ok=abs(dw) <= tol_mm and abs(dh) <= tol_mm, width_delta_mm=dw, height_delta_mm=dh)


def evaluate_setup(info: DeviceInfo, displays: Sequence[DisplayInfo], cfg: Config) -> SetupReport:
    try:
        display = participant_display(displays, cfg)
    except ValueError as exc:
        return SetupReport(None, False, False, [f"Participant monitor not found: {exc}."])
    problems = []
    if not display.is_main:
        problems.append(
            f"{display.name} is not the main display: in System Settings > Displays, select it and choose Use as > Main display."
        )
    try:
        expected = expected_area_mm(display, cfg)
    except ValueError as exc:
        return SetupReport(None, True, display.is_main, [*problems, str(exc)])
    area = compare_display_area(info.display_area_mm, expected, area_tolerance_mm(cfg))
    if not area.ok:
        measured = measured_size(cfg)
        problems.append(
            f"Stored display area {info.display_area_mm[0]:.1f} x {info.display_area_mm[1]:.1f} mm differs from the screen "
            f"({expected[0]:.1f} x {expected[1]:.1f} mm{'' if measured else ', as reported by the display: measure it and set display.width_mm / height_mm'}) "
            f"by {area.width_delta_mm:+.1f} x {area.height_delta_mm:+.1f} mm: set it in the tracker's display setup."
        )
    return SetupReport(area, True, display.is_main, problems)
