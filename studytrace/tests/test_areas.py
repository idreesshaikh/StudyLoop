"""Time and fixations on the areas drawn on a session's video."""

import csv
import json
import shutil
import sys

import pytest

from studytrace import areas
from studytrace.studyloop_export import session_rows

T0 = 1_800_000_000_000  # Unix ms
PANEL = {"name": "Panel", "x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0}


@pytest.fixture
def session(tmp_path):
    s = tmp_path / "P07" / "S01"
    (s / "derived").mkdir(parents=True)
    (s / "metadata.json").write_text(
        json.dumps(
            {
                "created_unix_ms": T0,
                "ended_unix_ms": T0 + 100_000,
                "display_px": [1000, 500],
                "device": {"display_area_mm": [500, 250]},
                "viewing_distance_cm": 57.3,  # 1 degree is 1 cm, 20 px
            }
        )
    )
    eyes = {"left": {"accuracy_deg": 0.5}, "right": {"accuracy_deg": 1.5}}
    (s / "calibration.json").write_text(json.dumps({"timestamp_unix_ms": T0 - 60_000, **eyes}))
    front = [(0, "Editor"), (20, "Editor"), (40, "Browser"), (60, "Browser"), (80, "Browser")]
    (s / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": T0 + 1000 * at, "app_name": app, "bundle_id": app}) + "\n" for at, app in front)
    )
    return s


def fix(session, *rows, app=False):
    """Fixations of 200 ms at (seconds, x, y[, app])."""
    with (session / "derived" / "fixations.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["start_unix_ms", "duration_ms", "x_norm", "y_norm", *(["gaze_app"] if app else [])])
        writer.writerows((T0 + 1000 * at, 200, x, y, *rest) for at, x, y, *rest in rows)


def draw(session, *drawn):
    (session / "areas.json").write_text(json.dumps({"areas": drawn}))


def test_a_fixation_counts_where_its_centre_is(session):
    fix(session, (1, 0.4, 0.5), (2, 0.7, 0.5), (2.3, 0.8, 0.5), (3, 0.1, 0.1), (5, 0.9, 0.9))
    draw(session, PANEL)
    ((panel,), visits) = [a["row"] for a in areas.measure(session)], areas.measure(session)[0]["visits"]
    assert (panel["fixations"], panel["dwell_ms"], panel["visits"]) == (3, 600, 2)
    assert panel["dwell_share"] == 0.6 and panel["mean_fixation_ms"] == 200 and panel["first_fixation_ms"] == 2000
    assert panel["shown_ms"] == 100_000
    assert [panel[f"{side}_px"] for side in ("x", "y", "width", "height")] == [500, 0, 500, 500]
    assert [(v["start_ms"], v["end_ms"], v["fixations"]) for v in visits] == [(2000, 2500, 2), (5000, 5200, 1)]


def test_a_gap_without_fixations_ends_a_visit(session):
    fix(session, (1, 0.7, 0.5), (2.1, 0.7, 0.5), (3.4, 0.7, 0.5))
    draw(session, PANEL)
    assert areas.measure(session)[0]["row"]["visits"] == 2  # 0.9 s holds, 1.1 s does not


def test_the_measured_error_gives_the_range(session):
    """The error is 1 degree, 20 of 1000 px across: a fixation at 0.51 may have been outside, one at 0.49 inside."""
    fix(session, (1, 0.7, 0.5), (2, 0.51, 0.5), (3, 0.49, 0.5), (4, 0.4, 0.5), (5, 0.999, 0.001))
    draw(session, PANEL)
    row = areas.measure(session)[0]["row"]
    assert row["error_deg"] == 1.0
    # Nothing lies beyond the screen's edge, so the last fixation is certain.
    assert (row["dwell_low_ms"], row["dwell_ms"], row["dwell_high_ms"]) == (400, 600, 800)


def test_the_range_follows_the_error_through_the_session(session):
    """1 degree at the start and 3 at the end: 40 of 1000 px in the middle, 20 near the start."""
    for name, at, off in (("calibration", T0, 1.0), ("validation_post", T0 + 100_000, 3.0)):
        targets = [{"x_norm": x, "y_norm": 0.5, "offset_deg": [way * off, 0]} for x, way in ((0.2, 1), (0.8, -1))]
        (session / f"{name}.json").write_text(json.dumps({"timestamp_unix_ms": at, "targets": targets}))
    fix(session, (0.1, 0.47, 0.5), (50, 0.47, 0.5), (99, 0.545, 0.5))
    draw(session, PANEL)
    row = areas.measure(session)[0]["row"]
    assert (row["dwell_low_ms"], row["dwell_ms"], row["dwell_high_ms"]) == (0, 200, 400) and row["error_deg"] == 2.0


def test_without_a_measured_error_there_is_no_range(session):
    (session / "calibration.json").unlink()
    fix(session, (1, 0.7, 0.5))
    draw(session, PANEL)
    row = areas.measure(session)[0]["row"]
    assert row["dwell_low_ms"] is None and row["dwell_high_ms"] is None and row["error_deg"] is None


def test_an_area_counts_in_its_period_and_its_app(session):
    seen = [(at, 0.7, 0.5) for at in (5, 15, 30, 45, 70)]
    fix(session, *seen)
    draw(
        session,
        {**PANEL, "name": "Period", "from_ms": 10_000, "to_ms": 50_000},
        {**PANEL, "name": "App", "app": "Browser"},
        {**PANEL, "name": "Both", "app": "Browser", "to_ms": 60_000},
    )
    period, app, both = (area["row"] for area in areas.measure(session))
    assert (period["fixations"], period["shown_ms"], period["first_fixation_ms"]) == (3, 40_000, 5000)
    assert (app["fixations"], app["shown_ms"]) == (2, 60_000)
    assert (both["fixations"], both["shown_ms"], both["dwell_share"]) == (1, 20_000, 1.0)


def test_the_app_under_the_gaze_wins_over_the_app_in_front(session):
    """The window log says which app was looked at; the one in front may stand beside it."""
    fix(session, (5, 0.7, 0.5, "Browser"), (6, 0.7, 0.5, "Editor"), app=True)
    draw(session, {**PANEL, "app": "Browser"})
    assert areas.measure(session)[0]["row"]["fixations"] == 1


def test_one_name_is_one_area_that_moved(session):
    fix(session, (5, 0.7, 0.5), (15, 0.7, 0.5), (25, 0.2, 0.5))
    left = {**PANEL, "x": 0.0, "from_ms": 20_000}
    draw(session, {**PANEL, "to_ms": 20_000}, left)
    (area,) = areas.measure(session)
    assert area["row"]["fixations"] == 3 and area["row"]["shown_ms"] == 100_000
    assert area["row"]["size"] == PANEL["width"] * PANEL["height"]
    assert area["row"]["x_px"] is None  # it had two places


def test_an_area_counts_in_its_trial_whenever_that_was(session):
    fix(session, (5, 0.7, 0.5), (15, 0.7, 0.5), (25, 0.7, 0.5), (45, 0.7, 0.5), (95, 0.7, 0.5))
    rows = [(10, "cat"), (20, "dog"), (40, "cat"), (50, "")]
    (session / "trials.csv").write_text("time,trial\n" + "".join(f"{T0 + 1000 * at},{name}\n" for at, name in rows))
    draw(session, {**PANEL, "trial": "cat"}, {**PANEL, "name": "Always"}, {**PANEL, "name": "Never", "trial": "cow"})
    cat, always, never = areas.measure(session)
    assert cat["shown"] == [[10_000, 20_000], [40_000, 50_000]] and cat["row"]["dwell_ms"] == 400
    assert cat["row"]["first_fixation_ms"] == 5000 and cat["row"]["trial"] is None
    assert (always["row"]["fixations"], never["row"]["fixations"], never["row"]["shown_ms"]) == (5, 0, 0)
    # A table has a row for each trial and one for the rest, which add up to the whole.
    parts = [area["row"] for area in areas.measure(session, by_trial=True)]
    assert [(row["area"], row["trial"], row["shown_ms"], row["fixations"]) for row in parts] == [
        ("Panel", "cat", 20_000, 2),
        ("Always", None, 60_000, 2),
        ("Always", "cat", 20_000, 2),
        ("Always", "dog", 20_000, 1),
    ]
    assert sum(row["visits"] for row in parts[1:]) == always["row"]["visits"]


def test_the_next_trial_ends_a_visit(session):
    fix(session, (10, 0.7, 0.5), (10.3, 0.7, 0.5))
    draw(session, PANEL)
    assert areas.measure(session)[0]["row"]["visits"] == 1
    (session / "trials.csv").write_text(f"time,trial\n{T0 + 1000},cat\n{T0 + 10_250},dog\n")
    assert areas.measure(session)[0]["row"]["visits"] == 2


def test_a_picture_that_is_gone_is_no_longer_looked_at(session):
    fix(session, (10, 0.7, 0.5), (10.9, 0.7, 0.5), (11.2, 0.7, 0.5))
    (session / "trials.csv").write_text(f"time,trial\n{T0 + 10_000},cat\n{T0 + 11_000},\n")
    draw(session, {**PANEL, "trial": "cat"})
    (area,) = areas.measure(session)
    row = area["row"]
    assert (row["fixations"], row["dwell_ms"], row["dwell_high_ms"], row["shown_ms"]) == (2, 300, 300, 1000)
    assert row["mean_fixation_ms"] == 200 and area["visits"][0]["end_ms"] == 11_000
    assert [point[2] for point in area["points"]] == [200, 100]


def test_the_draft_names_the_areas_with_their_size(session):
    fix(session, (1, 0.7, 0.5))
    draw(session, PANEL, {**PANEL, "name": "Corner", "width": 0.1, "height": 0.1})
    text = "\n".join(areas.section(areas.measure(session)))
    assert "The time on 2 areas was measured: “Panel” (25.0° by 25.0°) and “Corner” (5.0° by 2.5°). The sizes" in text
    (session / "calibration.json").unlink()
    assert "measured: “Panel” and “Corner”. A fixation" in "\n".join(areas.section(areas.measure(session)))
    assert areas.section([]) == []


def test_the_fixations_come_with_the_error_to_spread_them_by(session):
    fix(session, (5, 0.7, 0.5), (6, 0.2, 0.5))
    draw(session, PANEL)
    (area,) = areas.measure(session)
    assert area["points"] == [[0.7, 0.5, 200, 5000, "Editor"]] and area["spread"] == [0.02, 0.04]  # 1 degree, 20 px
    (session / "calibration.json").unlink()
    assert areas.measure(session)[0]["spread"] is None


@pytest.fixture
def pictures(session):
    """Two pictures of the study: one over the middle half of the screen from second 10, one over all of it from 20."""
    (session / "studygaze-study.json").write_text(json.dumps({"plan": {"pictures": {"folder": "Art"}}}))
    rows = [f"{T0 + 10_000},lake,0.25,0.25,0.5,0.5", f"{T0 + 20_000},hill,0,0,1,1", f"{T0 + 30_000},,,,,"]
    (session / "trials.csv").write_text("\n".join(["time,trial,x,y,width,height", *rows]))
    fix(session, (5, 0.5, 0.5), (12, 0.3, 0.5), (13, 0.7, 0.5), (14, 0.1, 0.1), (21, 0.7, 0.9), (31, 0.7, 0.9))
    folder = session.parent.parent / "pictures" / "Art"
    folder.mkdir(parents=True)
    return folder


def test_an_area_on_a_picture_counts_where_the_picture_stood(session, pictures):
    right = {**PANEL, "name": "Right"}
    draw(pictures, {**right, "trial": "lake"}, {**PANEL, "name": "Left", "x": 0})
    draw(session, {**PANEL, "name": "Clock", "y": 0.9, "height": 0.1})
    rows = [area["row"] for area in areas.measure(session, by_trial=True)]
    assert [(row["area"], row["trial"], row["fixations"], row["first_fixation_ms"]) for row in rows] == [
        ("Clock", None, 1, 31_000),
        ("Clock", "lake", 0, None),
        ("Clock", "hill", 1, 1000),
        ("Right", "lake", 1, 3000),
        ("Left", "lake", 1, 2000),  # without a picture's name it is on every one of them
        ("Left", "hill", 0, None),
    ]
    (session / "areas.json").unlink()
    assert {area["row"]["area"] for area in areas.measure(session)} == {"Right", "Left"}


def test_what_everyone_looked_at_on_the_pictures(session, pictures, tmp_path, monkeypatch, capsys):
    (session / "ratings.csv").write_text('time,trial,statement,rating\n1,"lake",nice,6\n')
    other = shutil.copytree(session, tmp_path / "P08" / "S01")
    (other / "derived" / "fixations.csv").unlink()
    (other / "gaze").mkdir()
    (other / "gaze" / "gaze.h5").touch()
    unmeasured = shutil.copytree(session, tmp_path / "P09" / "S01")
    (unmeasured / "calibration.json").unlink()
    (shutil.copytree(session, tmp_path / "P10" / "S01") / "trials.csv").unlink()
    found = json.loads(run(monkeypatch, capsys, "--root", tmp_path, "--pictures", "Art", "--json"))
    assert [(one["participant"], one["pictures"]["hill"]["spread"]) for one in found["sessions"]] == [
        ("P07", [0.02, 0.04]),  # 1 degree, 20 px
        ("P09", None),
    ]
    assert found["sessions"][0]["pictures"]["lake"] == {
        "points": [[0.1, 0.5, 200, 2000], [0.9, 0.5, 200, 3000]],  # the one beside the picture isn't on it
        "spread": [0.04, 0.08],
        "ratings": {"statements/nice": 6},
    }
    assert found["sessions"][0]["pictures"]["hill"]["ratings"] == {}
    assert found["notes"] == [
        "P08/S01: detect the session's fixations first",
        "P09/S01: its gaze error was not measured, so it is not in the map",
        "P10/S01: no pictures were shown",
    ]
    other = areas.on_pictures(tmp_path, "Other")
    assert not other["sessions"] and other["notes"][0] == "P07/S01: other pictures were shown"


def test_a_study_that_planned_areas_gets_a_number_for_each(session, pictures):
    """The gaze answers as if asked, so StudyLoop takes them like any answer. One that isn't drawn has none."""
    draw(
        pictures, {**PANEL, "name": "right half", "trial": "lake"}, {**PANEL, "name": "Sign", "x": 0.95, "width": 0.05}
    )
    share, seen = {"min": 0, "max": 100, "step": 0.01}, {"min": 0, "max": 1, "step": 1}
    items = [
        {"id": "right_half", "text": "Right half", "scale": share},
        {"id": "right_half_2", "text": "Right half?", "scale": seen},
        {"id": "sign", "text": "Sign ?", "scale": seen},
        {"id": "logo", "text": "Logo", "scale": share},
    ]
    planned = {
        "id": "areas",
        "version": "1.0",
        "title": "Areas",
        "timing": "post-task",
        "answeredBy": "gaze",
        "items": items,
    }
    # They were planned after this session was recorded: areas can be drawn later.
    root = session.parent.parent
    (root / "study.json").write_text(json.dumps({"plan": {"surveys": [{**planned, "sha256": "a" * 64}]}}))
    rows, notes = session_rows(session)
    (looked,) = [row["payload"] for row in rows if row["type"] == "survey_response"]
    assert (looked["instrumentId"], looked["instrumentHash"], looked["timing"]) == ("areas", "a" * 64, "post-task")
    # Two fixations while the lake was there with its right half, one of them in it.
    assert looked["responses"] == {"right_half": 33.33, "right_half_2": 1, "sign": 0}
    assert "P07-S01: the area “Logo” isn't drawn" in notes
    (session / "derived" / "fixations.csv").unlink()
    rows, notes = session_rows(session)
    assert [row["payload"]["responses"] for row in rows if row["type"] == "survey_response"] == [{}]
    assert "P07-S01: areas not measured, no gaze was recorded" in notes


@pytest.mark.parametrize(
    ("drawn", "says"),
    [
        ([], "no areas"),
        ([{**PANEL, "name": " "}], "has no name"),
        ([{**PANEL, "width": 0.6}], "reaches past the screen"),
        ([{**PANEL, "x": "0"}], "shares of the screen"),
        ([{**PANEL, "from_ms": 5, "to_ms": 5}], "in order"),
    ],
)
def test_a_wrong_areas_file_says_what_is_wrong(session, drawn, says):
    draw(session, *drawn)
    with pytest.raises(areas.AreaError, match=says):
        areas.measure(session)


def test_areas_need_fixations(session):
    draw(session, PANEL)
    with pytest.raises(areas.AreaError, match="no gaze was recorded"):
        areas.measure(session)
    (session / "gaze").mkdir()
    (session / "gaze" / "gaze.h5").touch()
    with pytest.raises(areas.AreaError, match="detect the session's fixations first"):
        areas.measure(session)


def run(monkeypatch, capsys, *args) -> str:
    monkeypatch.setattr(sys, "argv", ["areas", *map(str, args)])
    assert areas.main() == 0
    return capsys.readouterr().out


def test_one_session_is_said_in_words_and_writes_nothing(session, monkeypatch, capsys):
    fix(session, (1, 0.7, 0.5), (3, 0.2, 0.5), (5, 0.7, 0.5))
    draw(session, PANEL)
    before = sorted(session.rglob("*"))
    said = run(monkeypatch, capsys, "P07", "S01", "--root", session.parent.parent)
    assert said == "Panel: 0.4 s (0.4 s to 0.4 s given the error), 2 fixations in 2 visits\n"
    (panel,) = json.loads(run(monkeypatch, capsys, "P07", "S01", "--root", session.parent.parent, "--json"))
    assert panel["shown"] == [[0, 100_000]] and len(panel["visits"]) == 2
    assert sorted(session.rglob("*")) == before


def test_a_study_is_one_table_with_what_was_left_out(session, tmp_path, monkeypatch, capsys):
    fix(session, (1, 0.7, 0.5), (3, 0.2, 0.5), (5, 0.7, 0.5))
    draw(session, PANEL)
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "with AI", "taskId": "a"}))
    for name, extra in (("P08", {"role": "participant"}), ("P09", {"role": "pilot"})):
        other = shutil.copytree(session, tmp_path / name / "S01")
        (other / "studygaze-study.json").write_text(json.dumps(extra))
    (tmp_path / "P08" / "S01" / "areas.json").unlink()
    out, visits = tmp_path / "areas.csv", tmp_path / "visits.csv"
    said = run(monkeypatch, capsys, "--root", tmp_path, "--out", out, "--visits", visits)
    assert "1 session saved to" in said and "P09/S01: pilot" in said
    assert "P08/S01: no areas are drawn on its video or pictures" in said
    with out.open() as f:
        (row,) = csv.DictReader(f)
    assert (row["participant"], row["condition"], row["task"], row["dwell_ms"]) == ("P07", "with AI", "a", "400")
    with visits.open() as f:
        assert [(visit["condition"], visit["start_ms"]) for visit in csv.DictReader(f)] == [
            ("with AI", "1000"),
            ("with AI", "5000"),
        ]
    monkeypatch.setattr(sys, "argv", ["areas", "--root", str(tmp_path), "--out", str(out)])
    with pytest.raises(SystemExit):
        areas.main()  # an existing file is never replaced
    assert "exists" in capsys.readouterr().err


def test_an_area_forgotten_in_one_session_is_said(session, tmp_path):
    fix(session, (1, 0.7, 0.5))
    draw(session, PANEL, {**PANEL, "name": "Text", "x": 0.0})
    for participant, condition, drawn in (("P08", "A", [PANEL]), ("P09", "B", [PANEL])):
        other = tmp_path / participant / "S01"
        shutil.copytree(session, other)
        draw(other, *drawn)
        (other / "studygaze-study.json").write_text(json.dumps({"condition": condition}))
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "A"}))
    assert areas.study(tmp_path)[1] == ['P08/S01: no area "Text", unlike others of its condition']
