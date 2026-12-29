import subprocess
import sys
from pathlib import Path

import pytest
from helpers_config import make_config

from studytrace.config import DisplayConfig
from studytrace.device import (
    DeviceInfo,
    DisplayInfo,
    compare_display_area,
    evaluate_setup,
    expected_area_mm,
    participant_display,
    read_device_info,
)

SRC = str(Path(__file__).resolve().parents[1] / "src")


class _Area:
    def __init__(self, width, height):
        self.width, self.height = width, height


class FakeTracker:
    model = "Some Tobii Tracker"
    serial_number = "TPE01-TEST"
    firmware_version = "b05c12f988"
    address = "tobii-prp://TPE01-TEST"

    def __init__(self, area=(430.8292694091797, 242.3414680499703)):
        self._area = area

    def get_gaze_output_frequency(self):
        return 60.0

    def get_display_area(self):
        return _Area(*self._area)


def monitor(name="External 27", is_main=False, physical=(596.7, 335.7)):
    return DisplayInfo(name, 3840, 2160, 2.0, is_main, physical)


def laptop(is_main=True):
    return DisplayInfo("Built-in Display", 2560, 1664, 2.0, is_main, (286.0, 179.0))


def cfg(name="External 27", width=597.0, height=336.0, tol=3.0):
    return make_config(display=DisplayConfig(name=name, width_mm=width, height_mm=height), display_tolerance_mm=tol)


STORED_NOW = (430.8, 242.3)  # a tracker still set up for a ~19.5" 16:9 screen


# ---- display area comparison ---------------------------------------------------------------


def test_compare_flags_a_wrong_stored_area():
    check = compare_display_area(STORED_NOW, (597.0, 336.0), 3.0)
    assert check.ok is False
    assert check.width_delta_mm == pytest.approx(430.8 - 597.0) and check.height_delta_mm == pytest.approx(
        242.3 - 336.0
    )


def test_compare_accepts_a_match_and_respects_the_given_tolerance():
    assert compare_display_area((596.5, 335.9), (597.0, 336.0), 3.0).ok is True
    assert compare_display_area((600.0, 336.0), (597.0, 336.0), 3.0).ok is True
    assert compare_display_area((600.1, 336.0), (597.0, 336.0), 3.0).ok is False
    assert compare_display_area((600.1, 336.0), (597.0, 336.0), 4.0).ok is True


# ---- device info ---------------------------------------------------------------------------


def test_read_device_info_from_a_tracker_of_any_model():
    info = read_device_info(FakeTracker())
    assert info == DeviceInfo(
        "Some Tobii Tracker",
        "TPE01-TEST",
        "b05c12f988",
        60.0,
        (430.8292694091797, 242.3414680499703),
        "tobii-prp://TPE01-TEST",
    )


# ---- which display is the participant's ----------------------------------------------------


def test_participant_display_is_found_by_name_case_insensitively():
    displays = [laptop(), monitor("DELL P2725QE")]
    assert participant_display(displays, cfg(name="dell p27")).name == "DELL P2725QE"


def test_without_a_configured_name_the_main_display_is_used():
    displays = [laptop(is_main=False), monitor(is_main=True)]
    assert participant_display(displays, cfg(name="")).name == "External 27"


def test_unknown_or_ambiguous_names_are_errors_not_guesses():
    displays = [monitor("Dell A"), monitor("Dell B")]
    with pytest.raises(ValueError, match="no connected display"):
        participant_display(displays, cfg(name="LG"))
    with pytest.raises(ValueError, match="matches 2"):
        participant_display(displays, cfg(name="Dell"))


# ---- the screen's size ---------------------------------------------------------------------


def test_expected_area_prefers_the_measured_config_values():
    assert expected_area_mm(monitor(physical=(598.0, 341.0)), cfg(width=597.0, height=336.0)) == (597.0, 336.0)


def test_expected_area_falls_back_to_what_the_display_reports():
    assert expected_area_mm(monitor(physical=(598.0, 341.0)), cfg(width=None, height=None)) == (598.0, 341.0)


def test_expected_area_without_any_source_is_an_error():
    with pytest.raises(ValueError, match="width_mm"):
        expected_area_mm(monitor(physical=None), cfg(width=None, height=None))


# ---- whole-setup verdict -------------------------------------------------------------------


def test_evaluate_setup_reports_a_wrong_area_and_a_non_main_participant_screen():
    report = evaluate_setup(read_device_info(FakeTracker()), [laptop(True), monitor(is_main=False)], cfg())
    assert report.ok is False and report.display_found is True and report.display_is_main is False
    joined = " ".join(report.problems).lower()
    assert "display area" in joined and "main display" in joined


def test_evaluate_setup_ok_when_area_matches_and_the_participant_screen_is_main():
    report = evaluate_setup(
        read_device_info(FakeTracker(area=(596.8, 335.8))), [laptop(False), monitor(is_main=True)], cfg()
    )
    assert report.ok is True and report.problems == []


def test_evaluate_setup_flags_a_missing_participant_monitor():
    report = evaluate_setup(read_device_info(FakeTracker(area=(597.0, 336.0))), [laptop()], cfg())
    assert report.ok is False and report.display_found is False
    assert any("not found" in p.lower() for p in report.problems)


def test_evaluate_setup_allows_rounding_in_a_size_the_display_reports():
    # A 27" panel whose EDID says 602.1 x 338.7 mm against a tracker set up for its real 596.8 x 335.7 mm area.
    reported = DisplayInfo("Q27B3CF2", 2560, 1440, 2.0, True, (602.1, 338.7))
    unmeasured = make_config(
        display=DisplayConfig(name="Q27"), display_tolerance_mm=3.0, reported_size_tolerance_mm=10.0
    )
    assert evaluate_setup(read_device_info(FakeTracker(area=(596.8, 335.7))), [reported], unmeasured).ok is True
    # The wider tolerance still catches a tracker set up for another monitor size.
    assert evaluate_setup(read_device_info(FakeTracker(area=(531.4, 298.9))), [reported], unmeasured).ok is False
    # A measured size keeps the strict tolerance.
    measured = make_config(display=DisplayConfig(name="Q27", width_mm=602.1, height_mm=338.7), display_tolerance_mm=3.0)
    assert evaluate_setup(read_device_info(FakeTracker(area=(596.8, 335.7))), [reported], measured).ok is False


def test_evaluate_setup_uses_the_configured_tolerance():
    info = read_device_info(FakeTracker(area=(602.0, 336.0)))  # 5 mm too wide
    assert evaluate_setup(info, [monitor(is_main=True)], cfg(tol=3.0)).ok is False
    assert evaluate_setup(info, [monitor(is_main=True)], cfg(tol=6.0)).ok is True


def test_evaluate_setup_says_when_the_expected_size_is_only_what_the_display_reports():
    report = evaluate_setup(read_device_info(FakeTracker()), [monitor(is_main=True)], cfg(width=None, height=None))
    assert any("as reported by the display" in p for p in report.problems)
    measured = evaluate_setup(read_device_info(FakeTracker()), [monitor(is_main=True)], cfg())
    assert not any("as reported by the display" in p for p in measured.problems)


def test_evaluate_setup_reports_a_display_that_gives_no_size_and_has_none_configured():
    report = evaluate_setup(
        read_device_info(FakeTracker()), [monitor(is_main=True, physical=None)], cfg(width=None, height=None)
    )
    assert report.ok is False and any("width_mm" in p for p in report.problems)


# ---- isolation and the real machine --------------------------------------------------------


def test_importing_device_pulls_in_no_tobii_sdk_and_no_os_framework():
    code = (
        f"import sys; sys.path.insert(0, {SRC!r}); import studytrace.device; "
        "assert 'TittaPy_v2' not in sys.modules and 'tobii_research' not in sys.modules, 'SDK imported at import time'; "
        "assert 'AppKit' not in sys.modules, 'the OS framework must be imported lazily'"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_list_displays_real_machine():
    pytest.importorskip("AppKit")
    from studytrace.device import list_displays

    displays = list_displays()
    assert displays and sum(d.is_main for d in displays) == 1
    assert all(d.width_px > 0 and d.height_px > 0 and d.scale >= 1.0 for d in displays)
