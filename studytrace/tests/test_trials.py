"""The trials an experiment's script wrote down, and the sessions they belong to."""

import json

import pytest

from studytrace import trials

T0 = 1_800_000_000_000  # Unix ms


@pytest.fixture
def study(tmp_path):
    """Two sessions of a minute, an hour apart, and one that never ended."""
    for who, start, end in (("P01", 0, 60), ("P02", 3600, 3660), ("P03", 7200, None)):
        folder = tmp_path / "study" / who / "S01"
        folder.mkdir(parents=True)
        times = {"created_unix_ms": T0 + 1000 * start} | ({"ended_unix_ms": T0 + 1000 * end} if end else {})
        (folder / "metadata.json").write_text(json.dumps(times))
    return tmp_path / "study"


def script(tmp_path, *lines, name="experiment.csv"):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def seconds(after):
    return f"{T0 / 1000 + after:.6f}"


def test_every_row_goes_to_the_session_it_falls_in(study, tmp_path, monkeypatch, capsys):
    one = script(tmp_path, *(f"{seconds(at)},{name}" for at, name in ((10, "cat"), (20.5, "dog"), (90, "nobody"))))
    two = script(tmp_path, f"{seconds(3610)},dog", f"{seconds(3620)},", f"{seconds(7210)},cat", name="two.csv")
    monkeypatch.setattr("sys.argv", ["trials", str(one), str(two), "--root", str(study)])
    assert trials.main() == 0
    assert capsys.readouterr().out == "3 trials in 2 sessions; 2 rows outside every session\n"
    assert trials.read(study / "P01" / "S01", T0, T0 + 60_000) == [
        ("cat", T0 + 10_000, T0 + 20_500),
        ("dog", T0 + 20_500, T0 + 60_000),  # until the session ended
    ]
    later = T0 + 3_600_000
    assert trials.read(study / "P02" / "S01", later, later + 60_000) == [("dog", later + 10_000, later + 20_000)]
    assert not (study / "P03" / "S01" / "trials.csv").exists()


def test_importing_again_replaces_only_the_sessions_in_the_file(study, tmp_path):
    trials.assign(study, [script(tmp_path, f"{seconds(10)},cat", f"{seconds(3610)},dog")])
    trials.assign(study, [script(tmp_path, f"{seconds(12)},cow")])
    assert [name for name, _, _ in trials.read(study / "P01" / "S01", T0, T0 + 60_000)] == ["cow"]
    assert (study / "P02" / "S01" / "trials.csv").exists()


@pytest.mark.parametrize(
    "time",
    [
        "1800000010",
        "1800000010000",
        "2027-01-15T08:00:10Z",
        "2027-01-15T09:00:10.000+01:00",
        "2027-01-15_09:00:10.000000+0100",
    ],
)
def test_the_ways_to_write_a_time(tmp_path, time):
    assert trials.rows(script(tmp_path, f"{time},cat")) == [(T0 + 10_000, "cat")]


def test_a_header_names_the_columns_and_other_columns_are_left_alone(tmp_path):
    path = script(tmp_path, "\ufeff", "key;Trial;Time", f"x;  image   3 ;{seconds(1)}", "", f"y;;{seconds(2)}")
    assert trials.rows(path) == [(T0 + 1000, "image 3"), (T0 + 2000, "")]


def test_what_is_wrong_is_said(study, tmp_path, monkeypatch, capsys):
    def fails(*lines):
        monkeypatch.setattr("sys.argv", ["trials", str(script(tmp_path, *lines)), "--root", str(study)])
        with pytest.raises(SystemExit):
            trials.main()
        return capsys.readouterr().err

    # A clock that starts with the experiment can't be placed.
    assert "row 2: “12.5” is not a time on this computer's clock, such as Python's time.time()" in fails(
        "time,trial", "12.5,cat"
    )
    assert "there are no trials in experiment.csv" in fails("time,trial")
    assert "none of these times falls in a session of this study" in fails(f"{seconds(-500)},cat")
