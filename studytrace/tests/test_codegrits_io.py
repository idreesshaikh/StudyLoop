import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from studytrace.codegrits_io import (
    CodegritsSettings,
    check_codegrits_setup,
    line_degrees,
    parse_eye_tracking,
    parse_ide_tracking,
    read_codegrits_settings,
)

FIX = Path(__file__).parent / "fixtures"


# ---- parse_ide_tracking --------------------------------------------------------------------


def test_parse_ide_tracking_real_fixture():
    ide = parse_ide_tracking(FIX / "ide_tracking.xml")
    assert ide.environment["ide_name"] == "IntelliJ IDEA"
    assert float(ide.environment["scale_x"]) == 2.0
    ev = ide.events
    assert {"kind", "id", "unix_ms", "path", "detail"} <= set(ev.columns)
    assert {"action", "mouse", "caret", "selection", "visible_area", "file", "archive"} <= set(ev["kind"])
    assert (ev["unix_ms"] > 1.7e12).all() and ev["unix_ms"].is_monotonic_increasing
    mouse = ev[ev["kind"] == "mouse"]
    assert {"mouseMoved", "mousePressed", "mouseClicked"} <= set(mouse["id"])
    # coordinates are relative to the editor component, so negative values occur in real recordings
    assert mouse["detail"].str.fullmatch(r"-?\d+,-?\d+").all()


def test_parse_ide_tracking_never_leaks_selected_text_or_file_content():
    ide = parse_ide_tracking(FIX / "ide_tracking.xml")
    assert not ide.events["detail"].str.contains("redacted", case=False).any()
    sel = ide.events[ide.events["kind"] == "selection"]
    assert sel["detail"].str.fullmatch(r"\d+:\d+-\d+:\d+").all()  # positions only


# ---- parse_eye_tracking --------------------------------------------------------------------


def test_parse_eye_tracking_real_fixture_without_code_mapping():
    df = parse_eye_tracking(FIX / "eye_tracking.xml")
    assert len(df) == 12
    assert list(df.columns) == [
        "unix_ms",
        "left_x",
        "left_y",
        "left_valid",
        "right_x",
        "right_y",
        "right_valid",
        "path",
        "line",
        "column",
        "editor_y",
        "token",
        "token_type",
        "scope",
        "remark",
    ]
    assert df["unix_ms"].is_monotonic_increasing and (df["unix_ms"] > 1.7e12).all()
    assert df["left_valid"].dtype == bool and df["left_valid"].all()
    assert 0.0 < df["left_x"].iloc[0] < 1.0
    assert (df["remark"] == "Fail | Out of Text Editor").all()
    assert (df["path"] == "").all() and df["line"].isna().all()


EYE_WITH_LOCATION = """<?xml version="1.0"?>
<eye_tracking>
  <setting eye_tracker="Tobii Pro Fusion" sample_frequency="60.0"/>
  <gazes>
    <gaze timestamp="1000">
      <left_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3.1" pupil_validity="1"/>
      <right_eye gaze_point_x="0.52" gaze_point_y="0.41" gaze_validity="0" pupil_diameter="3.2" pupil_validity="0"/>
      <location path="/src/Foo.java" line="41" column="7" x="500" y="300"/>
      <ast_structure token="count" type="IDENTIFIER"/>
    </gaze>
    <gaze timestamp="1017" remark="Fail | No Editor">
      <left_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3.1" pupil_validity="1"/>
      <right_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3.1" pupil_validity="1"/>
    </gaze>
  </gazes>
</eye_tracking>
"""  # structure from CodeGRITS's Data Format page and the pilot P44


def test_parse_eye_tracking_location_and_validity(tmp_path: Path):
    path = tmp_path / "eye_tracking.xml"
    path.write_text(EYE_WITH_LOCATION)
    df = parse_eye_tracking(path)
    first, second = df.iloc[0], df.iloc[1]
    assert (first["path"], first["line"], first["column"], first["token"]) == ("/src/Foo.java", 41, 7, "count")
    assert first["token_type"] == "IDENTIFIER" and second["token_type"] == ""
    assert bool(first["left_valid"]) is True and bool(first["right_valid"]) is False
    assert first["remark"] == ""
    assert second["path"] == "" and np.isnan(second["line"]) and second["remark"] == "Fail | No Editor"


def test_parse_eye_tracking_retains_function_scope(tmp_path):
    path = tmp_path / "eye.xml"
    path.write_text(
        EYE_WITH_LOCATION.replace(
            '<ast_structure token="count" type="IDENTIFIER"/>',
            '<ast_structure token="count" type="IDENTIFIER"><level tag="CLASS"/><level tag="FUN"/></ast_structure>',
        )
    )
    assert parse_eye_tracking(path).iloc[0]["scope"] == "FUN"


def test_parse_eye_tracking_finds_javas_method_scope(tmp_path):
    # IntelliJ's Java PSI names an element "PsiMethod:name", innermost level first (P44's eye_tracking.xml)
    path = tmp_path / "eye.xml"

    def scope(levels):
        ast = f'<ast_structure token="count" type="IDENTIFIER">{levels}</ast_structure>'
        path.write_text(EYE_WITH_LOCATION.replace('<ast_structure token="count" type="IDENTIFIER"/>', ast))
        return parse_eye_tracking(path).iloc[0]["scope"]

    inner = '<level tag="PsiIdentifier:count"/><level tag="PsiCodeBlock"/>'
    assert scope(inner + '<level tag="PsiMethod:main"/><level tag="PsiClass:Foo"/>') == "PsiMethod:main"
    assert scope(inner + '<level tag="PsiClass:Foo"/>') == "PsiClass:Foo"
    assert scope(inner) == ""


def test_parse_eye_tracking_keeps_every_sample_in_order_with_its_types(tmp_path):
    two = EYE_WITH_LOCATION.split("<gazes>")[1].split("</gazes>")[0]
    body = "".join(
        two.replace('timestamp="1000"', f'timestamp="{2 * i}"').replace('timestamp="1017"', f'timestamp="{2 * i + 1}"')
        for i in range(300)
    )
    path = tmp_path / "eye.xml"
    path.write_text(EYE_WITH_LOCATION.split("<gazes>")[0] + f"<gazes>{body}</gazes></eye_tracking>")
    df = parse_eye_tracking(path)
    assert list(df["unix_ms"]) == list(range(600))
    assert list(df["path"][:4]) == ["/src/Foo.java", "", "/src/Foo.java", ""]
    assert list(df["line"][:2].fillna(-1)) == [41, -1] and list(df["right_valid"][:2]) == [False, True]
    assert (df.loc[1::2, "remark"] == "Fail | No Editor").all() and (df.loc[::2, "token"] == "count").all()

    path.write_text(EYE_WITH_LOCATION.split("<gazes>")[0] + "<gazes/></eye_tracking>")
    empty = parse_eye_tracking(path)
    assert len(empty) == 0 and (empty.dtypes == df.dtypes).all()


# ---- settings check ------------------------------------------------------------------------


def write_config(tmp_path: Path, interpreter: str, boxes="[true, true, false]", output="/x", device=1) -> Path:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "pythonInterpreter": interpreter,
                "sampleFreq": 60.0,
                "labels": "[]",
                "checkBoxes": boxes,
                "dataOutputPath": output,
                "eyeTrackerDevice": device,
            }
        )
    )
    return path


def test_read_codegrits_settings_follows_the_dialog_order(tmp_path: Path):
    s = read_codegrits_settings(write_config(tmp_path, "/p/python3", boxes="[true, false, true]", device=0))
    assert (s.ide_tracking, s.eye_tracking, s.screen_recording) == (True, False, True)
    assert s.python_interpreter == "/p/python3" and s.eye_tracker_device == 0 and s.output_path == "/x"


def test_check_flags_a_wrong_interpreter_screen_recording_and_output_folder(tmp_path: Path):
    env = tmp_path / "project" / ".venv" / "bin"
    s = CodegritsSettings("/elsewhere/.venvs/other/bin/codegrits-python", True, True, True, str(tmp_path), 1)
    problems = " | ".join(check_codegrits_setup(s, env, tmp_path / "out"))
    assert "interpreter" in problems and "screen recording" in problems.lower() and "output" in problems.lower()


def test_check_accepts_the_intended_configuration_whatever_the_python_is_called(tmp_path: Path):
    env, out = tmp_path / "project" / ".venv" / "bin", tmp_path / "out"
    for name in ("python3", "python"):
        good = CodegritsSettings(str(env / name), True, True, False, str(out), 1)
        assert check_codegrits_setup(good, env, out) == []


def test_check_uses_the_configured_output_folder_not_a_hard_coded_one(tmp_path: Path):
    env = tmp_path / ".venv" / "bin"
    s = CodegritsSettings(str(env / "python3"), True, True, False, str(tmp_path / "somewhere_else"), 1)
    assert check_codegrits_setup(s, env, tmp_path / "somewhere_else") == []  # matches the configured folder
    assert any("output" in p for p in check_codegrits_setup(s, env, tmp_path / "codegrits_out"))


def test_check_flags_mouse_device_and_tracking_off(tmp_path: Path):
    env, out = tmp_path / ".venv" / "bin", tmp_path / "out"
    s = CodegritsSettings(str(env / "python3"), False, False, False, str(out), 0)
    problems = " | ".join(check_codegrits_setup(s, env, out)).lower()
    assert "mouse" in problems and "ide tracking" in problems and "eye tracking" in problems


# ---- locating the plugin's config.json -----------------------------------------------------


def test_find_plugin_config_picks_the_most_recently_written(tmp_path: Path):
    from studytrace.codegrits_io import find_plugin_config

    for version, t in (("IntelliJIdea2025.1", 1_000_000_000), ("IntelliJIdea2026.1", 1_700_000_000)):
        folder = tmp_path / version / "plugins"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        os.utime(folder / "config.json", (t, t))
    assert find_plugin_config(tmp_path) == tmp_path / "IntelliJIdea2026.1" / "plugins" / "config.json"


def test_find_plugin_config_none_when_absent(tmp_path: Path):
    from studytrace.codegrits_io import find_plugin_config

    assert find_plugin_config(tmp_path) is None


@pytest.mark.parametrize(
    "platform,expected_tail",
    [("darwin", ("Library", "Application Support", "JetBrains")), ("linux", (".config", "JetBrains"))],
)
def test_jetbrains_config_dir_follows_the_platform_convention(monkeypatch, platform, expected_tail):
    from studytrace import codegrits_io

    monkeypatch.setattr(codegrits_io.sys, "platform", platform)
    assert codegrits_io.jetbrains_config_dir().parts[-len(expected_tail) :] == expected_tail


def test_jetbrains_config_dir_on_windows_uses_appdata(monkeypatch, tmp_path):
    from studytrace import codegrits_io

    monkeypatch.setattr(codegrits_io.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert codegrits_io.jetbrains_config_dir() == tmp_path / "JetBrains"


# ---- find_codegrits_runs (a session may contain several CodeGRITS runs) --------------------


def test_finds_an_older_run_that_contains_session_events(tmp_path):
    from studytrace.codegrits_io import find_codegrits_runs

    run = tmp_path / "100"
    run.mkdir()
    (run / "ide_tracking.xml").write_text('<root><event timestamp="2050" /></root>')
    assert find_codegrits_runs(tmp_path, 2000, 2100, 100) == [run]


def test_find_runs_returns_every_run_started_during_the_session(tmp_path: Path):
    from studytrace.codegrits_io import find_codegrits_runs

    for name in ("1794569000000", "1794569900000", "1794570400000", "1790000000000", "1794571000000", "notes"):
        (tmp_path / name).mkdir()
    # session from ...000000 (+ the 120 s the researcher may have started CodeGRITS early) to ...500000
    runs = find_codegrits_runs(tmp_path, 1794569000000, 1794570500000, 120_000)
    assert [r.name for r in runs] == ["1794569000000", "1794569900000", "1794570400000"]


def test_find_runs_includes_a_run_started_shortly_before_the_session(tmp_path: Path):
    from studytrace.codegrits_io import find_codegrits_runs

    (tmp_path / "1794568950000").mkdir()  # 50 s before the session start
    assert [r.name for r in find_codegrits_runs(tmp_path, 1794569000000, 1794569600000, 120_000)] == ["1794568950000"]


def test_find_runs_empty_when_codegrits_was_not_used(tmp_path: Path):
    from studytrace.codegrits_io import find_codegrits_runs

    assert find_codegrits_runs(tmp_path, 1794569000000, 1794569600000, 120_000) == []
    assert find_codegrits_runs(tmp_path / "does_not_exist", 1794569000000, 1794569600000, 120_000) == []


def _mapped(seconds: int, height: float, seed: int = 0) -> pd.DataFrame:
    """Gaze CodeGRITS placed on lines `height` points tall: within each second a few lines are read; what sits above
    the code (folds, inlays) changes every 10 s, which moves every line, and every 9th second is mapped elsewhere."""
    rng = np.random.default_rng(seed)
    rows = []
    for s in range(seconds):
        above = 40.0 * (s // 10)
        first = int(rng.integers(1, 200))
        for k in range(60):
            line = first + int(rng.integers(0, 5))
            y = above + line * height + rng.uniform(0, height)
            if s % 9 == 8:
                y = rng.uniform(0, 5000)  # a stretch where another editor's lines were mapped
            rows.append((1_700_000_000_000 + s * 1000 + k * 16, "/src/A.java", float(line), y))
    return pd.DataFrame(rows, columns=["unix_ms", "path", "line", "editor_y"])


def test_code_line_height_is_the_one_that_holds_in_most_stretches():
    from studytrace.codegrits_io import code_line_height

    found = code_line_height(_mapped(120, 20.5))
    assert found["height_pt"] == pytest.approx(20.5, abs=0.05)
    assert 0.85 < found["share"] < 0.95 and found["stretches"] == 120  # every 9th stretch is mapped elsewhere
    assert code_line_height(_mapped(10, 20.5)) is None  # too few stretches to say
    assert code_line_height(_mapped(120, 20.5).iloc[0:0]) is None


def test_screen_points_come_from_the_environment_only(tmp_path):
    from studytrace.codegrits_io import screen_points

    ide = tmp_path / "ide_tracking.xml"
    ide.write_text('<ide_tracking><environment screen_size="(1512,982)" scale_x="2.0"/><archives/></ide_tracking>')
    assert screen_points(ide) == [1512, 982]
    ide.write_text('<ide_tracking><archives/><environment screen_size="(1512,982)"/></ide_tracking>')
    assert screen_points(ide) is None
    ide.write_text('<ide_tracking><environment screen_size="unknown"/></ide_tracking>')
    assert screen_points(ide) is None


def test_line_degrees_needs_every_measure():
    lines = {"height_pt": 24.0, "screen_pt": [2560, 1440]}
    assert line_degrees(lines, 336.2, 544) == pytest.approx(0.590, abs=1e-3)
    assert line_degrees(lines, None, 544) is None
    assert line_degrees(lines, 336.2, float("nan")) is None
    assert line_degrees({"height_pt": 24.0, "screen_pt": [2560, 0]}, 336.2, 544) is None
    assert line_degrees({"height_pt": 24.0}, 336.2, 544) is None
    assert line_degrees({"height_pt": "24", "screen_pt": "x"}, 336.2, 544) is None
