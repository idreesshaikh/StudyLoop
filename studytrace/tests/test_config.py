from pathlib import Path

import pytest

from studytrace import config
from studytrace.config import load_config

COMPLETE = (Path(__file__).parent / "fixtures" / "config.toml").read_text()


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_a_complete_file_loads_every_value_from_the_file(tmp_path: Path):
    cfg = load_config(write(tmp_path, COMPLETE))
    assert (
        cfg.quality.max_accuracy_deg == 1.0 and cfg.quality.max_gap_ms == 100.0 and cfg.quality.flush_interval_s == 5.0
    )
    assert cfg.quality.ready_timeout_s > 0 and cfg.quality.stop_timeout_s > 0 and cfg.quality.marker_edge_search_s > 0
    assert cfg.display.name and cfg.display.width_mm > 0 and cfg.codegrits.ide_bundle_id


def test_values_in_the_file_win(tmp_path: Path):
    text = COMPLETE.replace("max_accuracy_deg = 1.0", "max_accuracy_deg = 0.7").replace(
        'name = "DELL P2725QE"', 'name = "Test"'
    )
    cfg = load_config(write(tmp_path, text))
    assert cfg.quality.max_accuracy_deg == 0.7 and cfg.display.name == "Test"


def test_a_studys_file_only_says_what_it_changes(tmp_path: Path, monkeypatch):
    shipped = load_config()
    changed = load_config(write(tmp_path, "[quality]\nmax_accuracy_deg = 0.7\n"))
    assert changed.quality.max_accuracy_deg == 0.7 != shipped.quality.max_accuracy_deg
    assert changed.quality.max_drift_ms == shipped.quality.max_drift_ms and changed.capture == shipped.capture
    assert changed.codegrits.output_root == tmp_path / "codegrits_out"
    monkeypatch.chdir(tmp_path)
    assert load_config().codegrits.output_root == tmp_path / "codegrits_out"


def test_a_threshold_missing_from_studytraces_own_file_is_an_error_not_a_silent_default(tmp_path: Path, monkeypatch):
    text = "\n".join(line for line in COMPLETE.splitlines() if not line.startswith("max_drift_ms"))
    monkeypatch.setattr(config, "SHIPPED", write(tmp_path, text))
    with pytest.raises(ValueError, match=r"\[quality\]: missing keys \['max_drift_ms'\]"):
        load_config()


def test_display_values_are_optional_and_mean_nothing_is_assumed(tmp_path: Path):
    text = (
        COMPLETE.replace('name = "DELL P2725QE"', "").replace("width_mm = 597.0", "").replace("height_mm = 336.0", "")
    )
    cfg = load_config(write(tmp_path, text))
    assert cfg.display.name == "" and cfg.display.width_mm is None and cfg.display.height_mm is None


def test_the_calibration_background_is_a_colour_no_lighter_than_tittas_grey(tmp_path: Path):
    assert load_config(write(tmp_path, COMPLETE)).display.calibration_background == ""
    # IntelliJ 2026.1's Dark and Islands Dark editor backgrounds (its bundled schemes), Titta's own grey, black
    for colour in ("#1E1F22", "#191a1c", "#808080", "#000000"):
        text = COMPLETE.replace("[display]\n", f'[display]\ncalibration_background = "{colour}"\n')
        assert load_config(write(tmp_path, text)).display.calibration_background == colour
    for colour, reason in (
        ("#FFFFFF", "lighter than Titta's grey"),
        ("#818181", "lighter than Titta's grey"),
        ("#00FF00", "lighter than Titta's grey"),  # dark by its sum of channels, bright to the eye
        ("1E1F22", "a colour like"),
        ("#1E1F2", "a colour like"),
        ("#1E1F2G", "a colour like"),
        ("#1E1F22 ", "a colour like"),
        ("grey", "a colour like"),
    ):
        text = COMPLETE.replace("[display]\n", f'[display]\ncalibration_background = "{colour}"\n')
        with pytest.raises(ValueError, match=reason):
            load_config(write(tmp_path, text))
    with pytest.raises(ValueError, match="a colour like"):
        load_config(write(tmp_path, COMPLETE.replace("[display]\n", "[display]\ncalibration_background = 0\n")))


def test_relative_output_root_is_resolved_against_the_config_folder(tmp_path: Path):
    assert load_config(write(tmp_path, COMPLETE)).codegrits.output_root == tmp_path / "codegrits_out"


def test_unknown_keys_are_rejected_not_ignored(tmp_path: Path):
    with pytest.raises(ValueError, match="unknown keys"):
        load_config(write(tmp_path, COMPLETE.replace("[display]\n", "[display]\nscale = 2.0\n")))  # a removed key


def test_missing_config_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nope.toml")


def test_the_repository_config_is_complete_and_matches_the_test_fixture_keys():
    repo = load_config(Path(__file__).resolve().parents[1] / "config.toml")
    fixture = load_config(Path(__file__).parent / "fixtures" / "config.toml")
    assert repo.quality.__dataclass_fields__.keys() == fixture.quality.__dataclass_fields__.keys()


def test_agent_options_come_from_the_file_or_the_command_line(tmp_path: Path):
    import argparse

    from studytrace.config import capture_args, capture_config

    def with_capture(lines: str) -> str:
        return (
            COMPLETE.replace("[capture]\n", "[capture]\n" + lines, 1)
            if "[capture]" in COMPLETE
            else (COMPLETE + "\n[capture]\n" + lines)
        )

    cfg = load_config(write(tmp_path, with_capture('agent_logs = ["~/x/.claude"]\nagent_keep_raw = true\n')))
    assert cfg.capture.agent_logs == ("~/x/.claude",) and cfg.capture.agent_keep_raw is True
    parser = argparse.ArgumentParser()
    capture_args(parser)
    args = parser.parse_args(["--agent-project", "task", "--agent-content", "redacted"])
    capture = capture_config(cfg, args).capture
    assert capture.agents and capture.agent_content == "redacted"
    assert Path(capture.agent_project).is_absolute() and capture.agent_project.endswith("task")
    with pytest.raises(ValueError, match="agent_logs"):
        load_config(write(tmp_path, with_capture('agent_logs = "one folder"\n')))
