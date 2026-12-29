import json
import sys

import pytest

from studytrace import doctor
from studytrace.config import load_config
from studytrace.device import DeviceInfo, DisplayAreaCheck, SetupReport
from studytrace.doctor import (
    Check,
    check_codegrits,
    check_disk,
    check_imports,
    check_screen,
    checks_from_setup,
    exit_code,
    recording_rate,
    render,
)


def test_only_what_cannot_be_loaded_is_said_and_in_one_line():
    assert check_imports("StudyTrace", ("json",)) == []
    (bad,) = check_imports("StudyTrace", ("json", "not_a_module_xyz", "nor_this_one"))
    assert bad.status == "fail" and "not_a_module_xyz" in bad.detail and "nor_this_one" in bad.detail


def test_imports_are_tried_in_a_separate_process():
    assert check_imports("StudyTrace", ("wave",)) == [] and "wave" not in sys.modules


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS asks before an app may record the screen")
def test_a_terminal_that_may_not_record_the_screen_is_told_where_to_allow_it(monkeypatch):
    import Quartz

    asked = []
    monkeypatch.setattr(Quartz, "CGPreflightScreenCaptureAccess", lambda: False)
    monkeypatch.setattr(Quartz, "CGRequestScreenCaptureAccess", lambda: asked.append(1) and False)
    check = check_screen()
    assert check.status == "fail" and "Screen & System Audio Recording" in check.detail
    assert asked == [1]  # macOS lists the terminal there once it has asked
    monkeypatch.setattr(Quartz, "CGPreflightScreenCaptureAccess", lambda: True)
    assert check_screen().status == "ok" and asked == [1]


def test_disk_check_thresholds():
    assert check_disk(500e9, 10.0).status == "ok"
    low = check_disk(3e9, 10.0)
    assert low.status == "fail" and "3.0 GB" in low.detail
    tight = check_disk(15e9, 10.0)
    assert tight.status == "warn"  # above the minimum but under 2x: one 90-minute session may not fit twice


def test_room_is_estimated_from_the_last_sessions_here(tmp_path):
    def session(name, minutes, size, end):
        folder = tmp_path / "P01" / name
        (folder / "gaze").mkdir(parents=True)
        (folder / "metadata.json").write_text(
            json.dumps({"created_unix_ms": end - minutes * 60_000, "ended_unix_ms": end})
        )
        (folder / "gaze" / "gaze.h5").write_bytes(b"x" * size)

    assert recording_rate(tmp_path) is None
    session("S01", 10, 20_000, end=1_000_000)
    session("S02", 2, 99_000_000, end=2_000_000)  # too short to tell a rate: left out
    session("S03", 30, 40_000, end=3_000_000)
    (tmp_path / "P01" / "S04").mkdir()
    (tmp_path / "P01" / "S04" / "metadata.json").write_text("{")  # unreadable: left out
    assert abs(recording_rate(tmp_path) - (20_000 + 40_000 + 2 * 59) / 40) < 1  # the two metadata files count too
    assert abs(recording_rate(tmp_path, last=1) - (40_000 + 59) / 30) < 1
    detail = check_disk(1e9 + 2 * 16e6 * 185, 6.0, 16e6).detail  # 16 MB a minute, saved twice
    assert detail == "6.9 GB free, room for about 3 h 05 min of recording"


def setup_report(ok_area=True, found=True, main=True):
    problems = []
    if not ok_area:
        problems.append("Stored display area 430.8 x 242.3 mm differs from the DELL: set it in Eye Tracker Manager.")
    if found and not main:
        problems.append("DELL is not the main display: set it in System Settings > Displays.")
    if not found:
        problems.append("DELL not found among the connected displays.")
    return SetupReport(DisplayAreaCheck(ok_area, 0.0, 0.0), found, found and main, problems)


INFO = DeviceInfo("Tobii Pro Spark", "TPE01-TEST", "fw", 60.0, (597.0, 336.0), "tobii-prp://x")


def test_setup_checks_all_green():
    checks = checks_from_setup(INFO, setup_report())
    assert [c.status for c in checks] == ["ok", "ok"]
    assert any("Tobii Pro Spark" in c.detail for c in checks)


def test_setup_checks_report_each_problem_with_a_fix():
    checks = checks_from_setup(INFO, setup_report(ok_area=False, main=False))
    failed = {c.name: c for c in checks if c.status == "fail"}
    assert set(failed) == {"Display setup", "Participant monitor"}
    assert "Eye Tracker Manager" in failed["Display setup"].fix
    assert "display settings" in failed["Participant monitor"].fix


def test_codegrits_is_checked_only_when_asked_for(monkeypatch, tmp_path):
    from studytrace import codegrits_control

    def wrong(cfg):
        raise codegrits_control.CodegritsControlError("Screen Recording is ON in CodeGRITS (it must be OFF).")

    monkeypatch.setattr(codegrits_control, "check_ready", wrong)
    bad = check_codegrits(load_config(None))
    assert bad.status == "fail" and "Screen Recording" in bad.detail and "setup.md" in bad.fix
    monkeypatch.setattr(codegrits_control, "check_ready", lambda cfg: None)
    assert check_codegrits(load_config(None)).status == "ok"
    monkeypatch.setattr(doctor, "check_imports", lambda name, modules: [])
    monkeypatch.setattr(doctor, "check_screen", lambda: Check("Screen recording", "ok", "allowed"))
    monkeypatch.setattr(doctor, "check_eye_tracking", lambda cfg: [])
    names = [[c.name for c in doctor.run_doctor(load_config(None), tmp_path, asked)] for asked in (False, True)]
    assert names == [
        ["StudyTrace", "Screen recording", "Disk"],
        ["StudyTrace", "Screen recording", "CodeGRITS", "Disk"],
    ]


def test_exit_code_fails_on_any_fail_but_not_on_warnings():
    assert exit_code([Check("a", "ok", ""), Check("b", "warn", "")]) == 0
    assert exit_code([Check("a", "ok", ""), Check("b", "fail", "")]) == 1


def test_render_puts_the_fix_under_what_is_wrong():
    text = render([Check("Eye tracker", "fail", "none found", "Plug it in."), Check("Disk", "ok", "90 GB free")])
    assert (
        text == "Eye tracker  none found\n             Plug it in.\nDisk         90 GB free\n\n1 thing to fix first.\n"
    )
    assert render([Check("Disk", "ok", "90 GB free")]) == "Disk  90 GB free\n\nReady to record.\n"


def test_a_mac_without_the_eye_tracking_part_gets_one_line_about_it(monkeypatch):
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    (check,) = doctor.check_eye_tracking(load_config(None))
    assert (check.name, check.status) == ("Eye tracker", "warn")
    assert "sessions without gaze work" in check.detail


def test_the_tracker_is_looked_for_only_when_its_part_works(monkeypatch):
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(doctor, "check_imports", lambda name, modules: [Check(name, "fail", "broken")])
    monkeypatch.setattr(doctor, "read_device_info", lambda: 1 / 0)
    assert [c.detail for c in doctor.check_eye_tracking(load_config(None))] == ["broken"]

    def nothing():
        raise doctor.NoTrackerFound

    monkeypatch.setattr(doctor, "check_imports", lambda name, modules: [])
    monkeypatch.setattr(doctor, "read_device_info", nothing)
    assert doctor.check_eye_tracking(load_config(None))[-1].detail.startswith("none found")
