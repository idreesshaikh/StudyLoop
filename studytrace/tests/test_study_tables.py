"""A study as tables: one row per session, with a meaning for every column; and the design in the methods draft."""

import csv
import json
from pathlib import Path

import h5py
import numpy as np
import pytest

from studytrace import design_methods, methods_report, study_tables
from studytrace.studyloop_export import session_rows

T0 = 1_796_731_200_000
PLAN = {
    "studyId": "here",
    "local": True,
    "sha256": "a" * 64,
    "conditions": ["With AI", "Without AI"],
    "tasks": [{"id": "fix-the-bug", "title": "Fix the bug"}, {"id": "add", "title": "Add the feature"}],
    "participants": {"design": "within-subjects", "counterbalanced": True, "tasksPerCondition": 1},
    "levels": {"With AI": {"help": "yes"}, "Without AI": {"help": "no"}},
    "surveys": [
        {
            "id": "sus",
            "title": "System Usability Scale",
            "items": [
                {
                    "id": "sus_1",
                    "text": "Easy?",
                    "scale": {"min": 1, "max": 5, "lowLabel": "No", "highLabel": "Yes"},
                    "reverse": True,
                }
            ],
        }
    ],
}


@pytest.fixture
def add(tmp_path):
    root = tmp_path / "study"

    def session(participant, name="S01", condition="With AI", at=0, score=None, meta=(), **study):
        folder = root / participant / name
        folder.mkdir(parents=True)
        start = T0 + at * 60_000
        meta = {"created_unix_ms": start, "ended_unix_ms": start + 600_000, "capture": {"gaze": "none"}, **dict(meta)}
        (folder / "metadata.json").write_text(json.dumps(meta))
        saved = {"participant": participant, "session": name, "condition": condition, "taskId": "add", "plan": PLAN}
        (folder / "studygaze-study.json").write_text(json.dumps({**saved, "role": "participant", **study}))
        front = [(0, "Editor"), (300, "Chrome"), (590, "Chrome")]
        (folder / "foreground.jsonl").write_text(
            "".join(
                json.dumps({"unix_ms": start + 1000 * s, "app_name": app, "bundle_id": app}) + "\n" for s, app in front
            )
        )
        lines = [("survey_skipped", {})]
        if score is not None:
            lines.append(("survey_response", {"responses": {"sus_1": 4}, "msToComplete": 900, "score": score}))
        (folder / "questionnaires.jsonl").write_text(
            "".join(
                json.dumps(
                    {
                        **{"v": 6, "source": "studytrace-questionnaires", "seq": i, "ts": "2026-12-08T12:20:00.000Z"},
                        **{"type": kind, "participantId": participant, "sessionId": f"{participant}-{name}"},
                        "payload": {
                            **{"instrumentId": "sus", "instrumentVersion": "1.0", "instrumentHash": "b" * 64},
                            "timing": "post-task",
                            **payload,
                        },
                    }
                )
                + "\n"
                for i, (kind, payload) in enumerate(lines)
            )
        )
        return folder

    session.root = root
    return session


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_a_study_becomes_a_folder_of_tables(add, tmp_path, capsys, monkeypatch):
    add("P002", at=30, score=62.5)
    add("P002", "S02", "Without AI", at=60, taskId="fix-the-bug")
    add("P01", condition="Without AI", at=0, score=80)
    add("P03", role="pilot")
    add("P04", excluded="too much gaze lost")
    out = tmp_path / "Füße export"
    monkeypatch.setattr("sys.argv", ["export", "--root", str(add.root), "--out", str(out)])
    assert study_tables.main() == 0
    said = capsys.readouterr().out
    assert said.startswith(f"3 sessions saved to {out}\n")
    assert "\nLeft out: P03 S01 (pilot)\nLeft out: P04 S01 (excluded, too much gaze lost)\n" in said
    assert sorted(path.name for path in out.iterdir()) == ["apps.csv", "columns.csv", "methods.md", "sessions.csv"]

    rows = read(out / "sessions.csv")
    who = [[row[name] for name in ("participant", "session", "order", "condition", "task")] for row in rows]
    assert who == [
        ["P01", "S01", "1", "Without AI", "Add the feature"],
        ["P02", "S01", "1", "With AI", "Add the feature"],
        ["P02", "S02", "2", "Without AI", "Fix the bug"],
    ]
    assert [(row["sus_score"], row["sus_1"], row["factor_help"]) for row in rows] == [
        ("80", "4", "no"),
        ("62.5", "4", "yes"),
        ("", "", "no"),  # chose not to answer
    ]
    # No gaze was recorded: empty, not zero. Nothing here could have seen AI use, so the table doesn't speak of it.
    assert {rows[0][name] for name in ("accuracy_deg", "gaze_loss_pct")} == {""}
    assert not [name for name in rows[0] if name.startswith("ai_")]
    assert rows[0]["minutes"] == "10"
    assert {row["app"] for row in read(out / "apps.csv")} == {"Editor", "Chrome"}

    # The codebook names every column of every table, once.
    meanings = read(out / "columns.csv")
    assert [(row["file"], row["column"]) for row in meanings] == [
        (f"{name}.csv", column) for name in ("sessions", "apps") for column in read(out / f"{name}.csv")[0]
    ]
    texts = {row["column"]: row["meaning"] for row in meanings}
    assert all(texts.values())
    assert (
        texts["sus_1"]
        == "System Usability Scale: Easy? From 1 (No) to 5 (Yes); as answered, reversed only in the score"
    )
    assert texts["sus_score"] == "System Usability Scale, score, asked after the session"

    with pytest.raises(SystemExit):
        study_tables.main()  # never over an older export
    assert "exists; choose a new folder" in capsys.readouterr().err


def test_trials_get_a_table_and_split_the_areas(add, tmp_path):
    folder = add("P01")
    (folder / "trials.csv").write_text(f"time,trial\n{T0 + 60_000},cat\n{T0 + 90_000},dog\n{T0 + 100_000},\n")
    study_tables.export(add.root, tmp_path / "before")
    cat, dog = read(tmp_path / "before" / "trials.csv")
    assert [cat[name] for name in ("trial", "position", "start_ms", "shown_ms")] == ["cat", "1", "60000", "30000"]
    assert (dog["position"], dog["task"], dog["fixations"], dog["gaze_loss_pct"]) == ("2", "Add the feature", "", "")

    (folder / "derived").mkdir()
    (folder / "derived" / "fixations.csv").write_text(
        f"start_unix_ms,duration_ms,x_norm,y_norm\n{T0 + 70_000},200,0.2,0.2\n{T0 + 71_000},400,0.8,0.8\n"
    )
    area = {"name": "Left", "x": 0, "y": 0, "width": 0.5, "height": 1, "trial": "cat"}
    (folder / "areas.json").write_text(json.dumps({"areas": [area]}))
    study_tables.export(add.root, tmp_path / "after")
    cat, dog = read(tmp_path / "after" / "trials.csv")
    assert [cat[name] for name in ("fixations", "fixation_ms", "mean_fixation_ms")] == ["2", "600", "300"]
    assert [dog[name] for name in ("fixations", "fixation_ms", "mean_fixation_ms")] == ["0", "0", ""]
    (left,) = read(tmp_path / "after" / "areas.csv")
    assert (left["area"], left["trial"], left["dwell_ms"], left["shown_ms"]) == ("Left", "cat", "200", "30000")
    assert (left["order"], left["task"], left["size"]) == ("1", "Add the feature", "0.5")
    assert "The time on 1 area was measured: “Left”. " in (tmp_path / "after" / "methods.md").read_text()
    asks = {(row["file"], row["column"]) for row in read(tmp_path / "after" / "columns.csv")}
    assert ("trials.csv", "position") in asks and ("areas.csv", "trial") in asks


def test_a_picture_has_its_place_and_what_outlasted_it_does_not_count(add, tmp_path):
    folder = add("P01", meta={"display_px": [1000, 500]})
    (folder / "trials.csv").write_text(
        f"time,trial,x,y,width,height\n{T0 + 60_000},cat,0.25,0,0.5,1\n{T0 + 61_000},,,,,\n"
    )
    (folder / "derived").mkdir()
    (folder / "derived" / "fixations.csv").write_text(
        f"start_unix_ms,duration_ms,x_norm,y_norm\n{T0 + 60_100},200,0.5,0.5\n{T0 + 60_900},400,0.5,0.5\n"
    )
    study_tables.export(add.root, tmp_path / "out")
    (cat,) = read(tmp_path / "out" / "trials.csv")
    assert [cat[name] for name in study_tables.PLACES] == ["250", "0", "500", "500"]
    assert [cat[name] for name in ("fixations", "fixation_ms", "mean_fixation_ms")] == ["2", "300", "300"]
    lengths = [row["duration_ms"] for row in read(tmp_path / "out" / "fixations.csv")]
    assert lengths == ["200", "400"]


def look(folder, start, pupils=(3.0, 4.0)):
    """A minute of gaze at the middle of the screen, ten samples a second, whose pupil changes size after 15 s."""
    (folder / "gaze").mkdir()
    ts = np.arange(0, 60_000_000, 100_000)
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = ts
        for side in ("left", "right"):
            f[f"{side}_gaze_point_valid"] = f[f"{side}_pupil_valid"] = np.ones(len(ts), dtype=bool)
            f[f"{side}_pupil_diameter"] = np.where(ts < 15_000_000, *pupils)
            for axis in ("x", "y"):
                f[f"{side}_gaze_point_on_display_area_{axis}"] = np.full(len(ts), 0.5)
    clock = {"wall_ns": start * 1_000_000, "device_us": 0, "uncertainty_ns": 0}
    (folder / "gaze" / "recording_meta.json").write_text(json.dumps({"clock_start": clock}))


def test_what_each_picture_was_rated_with_gets_a_column_in_its_trial(add, tmp_path):
    agree = {"min": 1, "max": 7, "lowLabel": "Strongly disagree", "highLabel": "Strongly agree"}
    items = [{"id": "i_like_it", "text": "I like it", "scale": agree}]
    own = {"id": "statements", "title": "Statements", "timing": "each-picture", "items": items}
    folder = add("P01", plan={**PLAN, "surveys": [own]})
    shown = f"time,trial,x,y,width,height\n{T0 + 5_000},cat,,,,\n{T0 + 9_000},,,,,\n{T0 + 12_000},dog,,,,\n{T0 + 15_000},,,,,\n"
    (folder / "trials.csv").write_text(shown)
    (folder / "ratings.csv").write_text(f'time,trial,statement,rating\n{T0 + 10_000},"cat",i_like_it,6\n')
    study_tables.export(add.root, tmp_path / "out")
    cat, dog = read(tmp_path / "out" / "trials.csv")
    assert (cat["statements_i_like_it"], dog["statements_i_like_it"]) == ("6", "")  # Esc came before the dog's
    meanings = {row["column"]: row["meaning"] for row in read(tmp_path / "out" / "columns.csv")}
    assert meanings["statements_i_like_it"] == (
        "Statements: I like it. From 1 (Strongly disagree) to 7 (Strongly agree)"
    )
    text = design(add)
    assert (
        "After each picture, participants answered “Statements” (1 question; answered from 1 (Strongly disagree) to 7 "
        "(Strongly agree)) by pressing a key." in text
    )
    assert "After each session" not in text


def test_a_question_with_two_answers_is_told_by_its_words(add, tmp_path):
    scale = {"min": 0, "max": 1, "step": 1, "lowLabel": "No", "highLabel": "Yes"}
    own = {
        "id": "statements",
        "title": "Statements",
        "items": [{"id": "buy", "text": "Would you buy it?", "scale": scale}],
    }
    folder = add("P01", plan={**PLAN, "surveys": [{**own, "timing": "each-picture"}]})
    (folder / "trials.csv").write_text(
        f"time,trial\n{T0 + 5_000},cat\n{T0 + 9_000},\n{T0 + 12_000},dog\n{T0 + 15_000},\n"
    )
    (folder / "ratings.csv").write_text(
        f'time,trial,statement,rating\n{T0 + 10_000},"cat",buy,1\n{T0 + 16_000},"dog",buy,0\n'
    )
    rows, columns, _ = study_tables.tables(add.root)
    assert [row["statements_buy"] for row in rows["trials"]] == [1, 0]
    assert rows["sessions"][0]["statements_buy"] == 0.5  # the share of Yes
    assert columns["trials"]["statements_buy"] == "Statements: Would you buy it? 0 is “No”, 1 is “Yes”"
    said = "participants answered “Statements” (1 question; answered with “No” or “Yes”)"
    assert f"After each picture, {said} by pressing a key." in design(add)
    note = folder / "studygaze-study.json"
    note.write_text(note.read_text().replace("each-picture", "post-task"))
    assert f"After each session, {said}." in design(add)


def test_a_session_counts_with_the_mean_of_its_ratings_here_and_in_studyloop(add, tmp_path):
    scale = {"min": 1, "max": 7, "lowLabel": "No", "highLabel": "Yes"}
    items = [{"id": name, "text": name, "scale": scale} for name in ("nice", "calm")]
    own = {"id": "statements", "title": "Statements", "timing": "each-picture", "items": items}
    folder = add("P01", plan={**PLAN, "surveys": [{**own, "version": "1.0", "sha256": "b" * 64}]})
    asked = len((folder / "questionnaires.jsonl").read_text().splitlines())
    lines = ["cat,nice,6", "cat,calm,2", "dog,nice,3", "dog,calm,3", "owl,nice,3", "owl,calm,"]  # it stopped at the owl
    (folder / "ratings.csv").write_text(
        "time,trial,statement,rating\n" + "".join(f"{T0 + 9_000},{line}\n" for line in lines)
    )
    study_tables.export(add.root, tmp_path / "out")
    (row,) = read(tmp_path / "out" / "sessions.csv")
    assert (row["statements_nice"], row["statements_calm"]) == ("4", "2.5")
    meanings = {row["column"]: row["meaning"] for row in read(tmp_path / "out" / "columns.csv")}
    assert (
        meanings["statements_calm"] == "Statements: calm. From 1 (No) to 7 (Yes); the mean over the session's pictures"
    )
    (given,) = [r for r in session_rows(folder)[0] if r["payload"].get("instrumentId") == "statements"]
    assert (given["type"], given["seq"], given["payload"]["timing"]) == ("survey_response", asked, "each-picture")
    assert given["payload"]["responses"] == {"nice": 4.0, "calm": 2.5}


def test_every_fixation_gets_a_row_with_its_trial_area_and_app(add, tmp_path):
    folder, later = add("P01"), add("P02", at=20)
    (folder / "trials.csv").write_text(f"time,trial\n{T0 + 5_000},cat\n{T0 + 20_000},\n")
    for session, start in ((folder, T0), (later, T0 + 20 * 60_000)):
        (session / "derived").mkdir()
        look(session, start)
        fields = "start_system_us,end_system_us,start_unix_ms,duration_ms,x_px,y_px,x_norm,y_norm,flanked_by_loss"
        # The second starts with four samples of the smaller pupil and ends with one of the larger.
        found = [(10_000, 200.4, "192.5,108,0.1,0.1,false"), (14_600, 500, "960,108,0.5,0.1,true")]
        found.append((100_000, 400, "960,108,0.5,0.1,true"))
        rows = "".join(f"{at * 1000},{(at + ms) * 1000:.0f},{start + at},{ms},{row}\n" for at, ms, row in found)
        (session / "derived" / "fixations.csv").write_text(f"{fields}\n{rows}")
    drawn = [
        {"name": "Left", "x": 0, "y": 0, "width": 0.3, "height": 1},
        {"name": "Top", "x": 0, "y": 0, "width": 1, "height": 0.2},
    ]
    (folder / "areas.json").write_text(json.dumps({"areas": drawn}))
    study_tables.export(add.root, tmp_path / "out")
    first, second, third, other, *_ = read(tmp_path / "out" / "fixations.csv")
    assert first == {
        **{"participant": "P01", "session": "S01", "order": "1", "condition": "With AI", "task": "Add the feature"},
        **{"trial": "cat", "area": "Left; Top", "app": "Editor", "start_ms": "10000", "duration_ms": "200"},
        **{"x_px": "192.5", "y_px": "108", "pupil_mm": "3", "flanked_by_loss": "false"},
    }
    assert (second["trial"], second["area"], second["pupil_mm"], second["flanked_by_loss"]) == (
        *("cat", "Top", "3.2", "true"),
    )
    assert (third["trial"], third["app"], third["pupil_mm"]) == ("", "", "")
    assert (other["participant"], other["trial"], other["area"]) == ("P02", "", "")


def test_a_session_left_out_had_its_turn(add, tmp_path):
    add("P01", excluded="a technical problem")
    add("P01", "S02", at=20, meta={"startup_failed": True})
    add("P01", "S03", at=40, meta={"ended_unix_ms": None})  # broken off
    add("P01", "S04", at=60, role="pilot")
    add("P01", "S05", at=80, meta={"simulated": True})
    add("P01", "S06", at=100)
    add("P02", "S01", at=100)
    add("P02", "S02", at=0)
    study_tables.export(add.root, tmp_path / "out")
    for table in ("sessions", "apps"):
        turns = {(row["participant"], row["session"]): row["order"] for row in read(tmp_path / "out" / f"{table}.csv")}
        assert turns == {("P01", "S06"): "3", ("P02", "S01"): "2", ("P02", "S02"): "1"}


def test_a_session_that_lacks_its_fixations_or_cannot_be_read_is_named(add, tmp_path):
    good, lacks, broken = add("P01"), add("P02", at=20), add("P03", at=40, score=70)
    (good / "derived").mkdir()
    (good / "derived" / "fixations.csv").write_text(
        f"start_unix_ms,duration_ms,x_norm,y_norm\n{T0 + 1000},200,0.5,0.5\n"
    )
    look(lacks, T0 + 20 * 60_000)
    (broken / "gaze").mkdir()
    (broken / "gaze" / "gaze.h5").write_bytes(b"not gaze")
    count, (first, second) = study_tables.export(add.root, tmp_path / "out")
    assert first == "P02/S01: detect the session's fixations first (fixations.csv)"
    assert second.startswith("P03/S01: its recording can't be read: ")
    assert study_tables.grouped([first, first.replace("P02", "P04"), second, "pilot P9 has no sessions here"]) == [
        "Not in fixations.csv: P02 S01, P04 S01 (detect the session's fixations first)",
        f"Not in apps.csv, trials.csv and fixations.csv: P03 S01 ({second[9:].rpartition(' (')[0]})",
        "pilot P9 has no sessions here",
    ]
    # Nothing it did hold is lost, and the columns nothing could fill are left out.
    assert count == 3 and read(tmp_path / "out" / "sessions.csv")[2]["sus_score"] == "70"
    (row,) = read(tmp_path / "out" / "fixations.csv")
    assert row["participant"] == "P01" and "trial" not in row and "area" not in row


def test_nothing_is_left_behind_when_it_fails(add, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="no finished participant sessions"):
        study_tables.export(add.root, tmp_path / "out")
    add("P01")
    monkeypatch.setattr(study_tables, "markdown", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        study_tables.export(add.root, tmp_path / "out")
    assert [path.name for path in tmp_path.iterdir()] == ["study"]


def test_every_area_column_has_a_meaning():
    from studytrace.areas import FIELDS
    from studytrace.page_parts import FIELDS as PART_FIELDS

    assert tuple(name for name in study_tables.AREAS if name != "order") == FIELDS
    assert (*study_tables.WHO, *PART_FIELDS) == tuple(study_tables.PAGE_PARTS)


def test_what_was_looked_at_on_a_web_page_gets_a_table(add, tmp_path):
    folder = add("P01")
    (folder / "derived").mkdir()
    (folder / "derived" / "fixations.csv").write_text(
        "start_system_us,end_system_us,start_unix_ms,duration_ms,x_px,y_px,x_norm,y_norm,flanked_by_loss,page_part\n"
        f"0,200000,{T0 + 1000},200,960,108,0.5,0.1,false,docs.example.org/start#2\n"
    )
    (folder / "derived" / "page_parts.csv").write_text(
        "page,part,section,kind,text,words,shown_ms,fixations,dwell_ms,dwell_low_ms,dwell_high_ms,visits,first_fixation_ms\n"
        "docs.example.org/start,1,Install,heading,Install,1,4000,0,0,0,200,0,\n"
        "docs.example.org/start,2,Install,code,npm install,2,4000,1,200,200,200,1,500\n"
    )
    study_tables.export(add.root, tmp_path / "out")
    unseen, seen = read(tmp_path / "out" / "page_parts.csv")
    assert (unseen["participant"], unseen["kind"], unseen["fixations"], unseen["first_fixation_ms"]) == (
        *("P01", "heading", "0", ""),
    )
    assert (seen["text"], seen["dwell_ms"], seen["dwell_low_ms"]) == ("npm install", "200", "200")
    assert read(tmp_path / "out" / "fixations.csv")[0]["page_part"] == "docs.example.org/start#2"
    meanings = {(row["file"], row["column"]) for row in read(tmp_path / "out" / "columns.csv")}
    assert ("page_parts.csv", "shown_ms") in meanings and ("fixations.csv", "page_part") in meanings


def design(add):
    _, notes = methods_report.collect(add.root)
    return "\n".join(design_methods.section(methods_report.collect_all(add.root), notes))


def test_the_draft_describes_the_design(add):
    add("P01")
    add("P01", "S02", "Without AI", at=20)
    add("P02", condition="Without AI", at=40)
    text = design(add)
    assert text.startswith(
        "## Design\n\nThe study compared 2 conditions: With AI and Without AI. Every participant worked"
    )
    assert "balanced across participants with a Williams design. The tasks took turns" in text
    assert "There were 2 tasks: Fix the bug and Add the feature." in text
    assert "2 participants completed 3 sessions (With AI 1, Without AI 2) on 8 December 2026." in text
    assert "the System Usability Scale (Brooke, 1996)" in text
    assert "Researcher" not in text


def test_the_researchers_own_statements_are_described_and_get_a_column_each(add):
    agree = {"min": 1, "max": 7, "lowLabel": "Strongly disagree", "highLabel": "Strongly agree"}
    items = [
        {"id": "i_felt_in_control", "text": "I felt in control", "scale": agree},
        {"id": "i_trusted_it", "text": "I trusted it", "scale": agree},
    ]
    own = {"id": "statements", "title": "Statements", "items": items}
    folder = add("P01", plan={**PLAN, "surveys": [*PLAN["surveys"], own]}, score=70)
    answered = (folder / "questionnaires.jsonl").read_text().splitlines()[-1]
    row = json.loads(answered)
    row["payload"] |= {
        "instrumentId": "statements",
        "responses": {"i_felt_in_control": 6, "i_trusted_it": 2},
        "score": None,
    }
    row["seq"] = 2
    with (folder / "questionnaires.jsonl").open("a") as out:
        out.write(json.dumps(row) + "\n")
    said = "(Brooke, 1996) and “Statements” (2 questions; answered from 1 (Strongly disagree) to 7 (Strongly agree))."
    assert said in design(add)
    rows, columns, _ = study_tables.tables(add.root)
    assert (
        rows["sessions"][0]["statements_i_felt_in_control"] == 6 and rows["sessions"][0]["statements_i_trusted_it"] == 2
    )
    assert "statements_score" not in columns["sessions"]
    assert columns["sessions"]["statements_i_trusted_it"].startswith(
        "Statements: I trusted it. From 1 (Strongly disagree)"
    )


ABOUT = {
    "id": "about-you",
    "version": "1.0",
    "sha256": "b" * 64,
    "title": "About you",
    "language": "en",
    "timing": "before-study",
    "items": [
        {"id": "age", "text": "How old are you?", "number": {"min": 18, "unit": "years"}},
        {
            "id": "tools",
            "text": "Which tools do you use?",
            "several": True,
            "other": True,
            "options": [{"id": "1", "text": "A chatbot"}, {"id": "2", "text": "A search engine"}],
        },
        {"id": "habits", "text": "Your habits", "page": True},
        {
            "id": "trust",
            "text": "How much do you agree?",
            "scale": {
                "min": 1,
                "max": 5,
                "lowLabel": "Not at all",
                "highLabel": "Completely",
                "labels": {"3": "Partly"},
            },
            "rows": [
                {"id": "trust_1", "text": "I check it"},
                {"id": "trust_2", "text": "I believe it", "reverse": True},
            ],
        },
        {
            "id": "key",
            "text": "How often is a key made?",
            "options": [{"id": "1", "text": "Once"}, {"id": "2", "text": "For every message"}],
            "correct": "2",
        },
        {
            "id": "read",
            "text": "Choose 2.",
            "scale": {"min": 1, "max": 2, "lowLabel": "1", "highLabel": "2"},
            "correct": 2,
            "attention": True,
        },
        {"id": "more", "text": "Anything else", "write": "lines"},
    ],
    "scoring": "scales",
    "scales": [
        {"id": "care", "label": "Care", "items": ["trust_1", "trust_2"]},
        {"id": "right", "label": "Knowledge", "items": ["key"], "rule": "right"},
    ],
    "translations": {"de": {"key/1": "Einmal", "key/2": "Für jede Nachricht"}},
}


def answer(folder, survey, responses, kind="survey_response", **more):
    """Adds a questionnaire's answers to a session, as StudyGaze writes them."""
    file = folder / "questionnaires.jsonl"
    asked = {"instrumentId": survey["id"], "instrumentVersion": "1.0", "instrumentHash": "b" * 64}
    row = {
        **{"v": 6, "source": "studytrace-questionnaires", "seq": len(file.read_text().splitlines()), "type": kind},
        **{"ts": "2026-12-08T12:21:00.000Z", "participantId": folder.parent.name},
        "sessionId": f"{folder.parent.name}-{folder.name}",
        "payload": {**asked, "timing": survey["timing"], "responses": responses, "msToComplete": 5, **more},
    }
    with file.open("a") as out:
        out.write(json.dumps(row) + "\n")


GIVEN = {
    "age": 31,
    "tools": ["1", "other"],
    "tools_other": "A colleague",
    "trust_1": 4,
    "trust_2": 1,
    "key": "2",
    "read": 1,
}


def test_every_kind_of_question_has_columns_a_statistics_program_can_use(add, tmp_path):
    plan = {**PLAN, "surveys": [ABOUT]}
    folder = add("P01", plan=plan, language="de")
    more = {"scores": {"care": 4.5, "right": 1}, "checksMissed": 1, "order": ["age", "trust_2", "trust_1"]}
    answer(folder, ABOUT, GIVEN, "pre_task_covariate", language="de", **more)
    study_tables.export(add.root, tmp_path / "out")
    (row,) = read(tmp_path / "out" / "sessions.csv")
    mine = {name.removeprefix("about_you_"): value for name, value in row.items() if name.startswith("about_you_")}
    assert mine == {
        **{"care": "4.5", "right": "1", "checks_missed": "1"},
        **{"random_order": "age trust_2 trust_1", "age": "31"},
        **{"tools_1": "1", "tools_2": "0", "tools_other": "1", "tools_other_words": "A colleague"},
        # In the questionnaire's own language, whichever it was asked in; what wasn't answered is empty.
        **{"trust_1": "4", "trust_2": "1", "key": "For every message", "read": "1", "more": ""},
    }
    assert row["language"] == "German"
    said = {row["column"].removeprefix("about_you_"): row["meaning"] for row in read(tmp_path / "out" / "columns.csv")}
    assert said["age"] == "About you: How old are you? In years"
    assert said["tools_2"] == "About you: Which tools do you use? 1 if “A search engine” was checked, 0 if not"
    assert said["tools_other_words"] == "About you: Which tools do you use? What “other” was"
    assert said["trust_2"] == (
        "About you: How much do you agree? I believe it. 1 is “Not at all”, 3 is “Partly”, 5 is “Completely”; "
        "as answered, reversed only in the score"
    )
    assert said["key"] == "About you: How often is a key made? The right answer is “For every message”"
    assert said["more"] == "About you: Anything else."
    assert said["care"].startswith(
        "About you, Care, the mean of about_you_trust_1, about_you_trust_2; asked once, before"
    )
    assert said["right"].startswith("About you, Knowledge, the right answers of about_you_key;")
    # StudyLoop gets the answers as they were given.
    (sent,) = [r["payload"] for r in session_rows(folder)[0] if r["type"] == "pre_task_covariate"]
    assert (sent["responses"], sent["language"], sent["scores"]["care"]) == (GIVEN, "de", 4.5)
    assert sent["order"] == more["order"]


CASES = Path(__file__).parents[2] / "studygaze/src/shared/questionnaire/cases.json"


def test_every_answer_has_the_column_that_studyloop_gives_it():
    cases = json.loads(CASES.read_text())
    survey, whole = cases["survey"], cases["answers"][0]
    given = {"instrumentId": survey["id"], "timing": survey["timing"], "responses": whole["checked"]}
    payload = {**given, "scores": whole["scores"], "checksMissed": len(whole["missed"])}
    values, meanings = study_tables._answers([{"type": "survey_response", "payload": payload}], [survey])
    assert list(values.items()) == list(whole["columns"].items())
    assert list(meanings) == list(values)


def test_what_is_asked_once_stands_in_each_of_the_participants_sessions(add):
    plan = {**PLAN, "surveys": [ABOUT]}
    first = add("P01", plan=plan, excluded="Fire alarm")
    answer(first, ABOUT, {"age": 31}, "pre_task_covariate")
    add("P01", "S02", at=20, plan=plan)
    add("P01", "S03", at=40, plan=plan)
    add("P02", at=60, plan=plan)
    rows, columns, _ = study_tables.tables(add.root)
    assert [(row["session"], row.get("about_you_age")) for row in rows["sessions"]] == [
        ("S02", 31),
        ("S03", 31),
        ("S01", None),
    ]
    assert not {"language", "place"} & set(columns["sessions"])


def test_the_draft_says_what_was_asked_when_and_in_which_language(add):
    after = {
        **ABOUT,
        "id": "after",
        "title": "Afterwards",
        "timing": "after-study",
        "conditions": ["With AI"],
        "source": "Doe (2020)",
    }
    [known, *others] = PLAN["surveys"]
    known = {**known, "tasks": [PLAN["tasks"][0]["id"]]}
    asked = [
        {**ABOUT, "id": "half", "title": "Halfway", "timing": "during-task", "minutes": 45},
        {**ABOUT, "id": "part", "title": "First part", "timing": "during-task"},
    ]
    plan = {**PLAN, "surveys": [ABOUT, *asked, known, *others, after]}
    for i, (language, place) in enumerate((("de", "Hamburg"), ("de", "Hamburg"), ("en", "Christchurch")), 1):
        folder = add(f"P0{i}", at=20 * i, plan=plan, language=language, place=place)
    text = design(add)
    assert (
        "Before the first session, participants answered “About you” (7 questions). During each session, participants "
        "answered “Halfway” (7 questions; 45 minutes after the start) and “First part” (7 questions; when the "
        "researcher opened it). After each session, " in text
    )
    assert f"(only with “{PLAN['tasks'][0]['title']}”)" in text
    assert (
        "After the last session, participants answered “Afterwards” (7 questions; only in With AI; Doe (2020))." in text
    )
    assert "The questionnaires were asked in German (2 participants) and English (1 participant)." in text
    assert "They took place in Hamburg (2 participants) and Christchurch (1 participant)." in text
    assert (
        "[Researcher: say where “About you”, “Halfway” and “First part” come from, and how they were translated.]"
        in text
    )
    rows, columns, _ = study_tables.tables(add.root)
    assert [row["place"] for row in rows["sessions"]] == ["Hamburg", "Hamburg", "Christchurch"]
    assert columns["sessions"]["place"] == "Where it took place"
    payload = session_rows(folder)[0][-1]["payload"]
    assert (payload["place"], payload["language"]) == ("Christchurch", "en")


def test_pictures_can_be_rated_with_the_statements_of_several_questionnaires(add):
    scale = {"min": 1, "max": 7, "lowLabel": "No", "highLabel": "Yes"}
    rows = [{"id": "looks_1", "text": "Nice"}, {"id": "looks_2", "text": "Calm", "reverse": True}]
    looks = {
        "id": "looks",
        "title": "Looks",
        "items": [{"id": "looks", "text": "How is it?", "scale": scale, "rows": rows}],
        "scoring": "scales",
        "scales": [{"id": "beauty", "label": "Beauty", "items": ["looks_1", "looks_2"]}],
    }
    trust = {
        "scoring": "sum",
        "id": "trust",
        "title": "Trust",
        "items": [{"id": "sure", "text": "Would you trust it?", "scale": scale}],
    }
    asked = [{**one, "version": "1.0", "sha256": "b" * 64, "timing": "each-picture"} for one in (looks, trust)]
    folder = add("P01", plan={**PLAN, "surveys": asked})
    (folder / "trials.csv").write_text(
        f"time,trial\n{T0 + 5_000},cat\n{T0 + 9_000},\n{T0 + 12_000},dog\n{T0 + 15_000},\n"
    )
    given = ["cat,looks,looks_1,6", "cat,looks,looks_2,2", "cat,trust,sure,5", "dog,looks,looks_1,3"]
    lines = "".join(f"{T0 + 10_000},{line}\n" for line in given)
    (folder / "ratings.csv").write_text(f"time,trial,questionnaire,question,rating\n{lines}")
    rows, columns, _ = study_tables.tables(add.root)
    assert [(row.get("looks_1"), row.get("looks_2"), row.get("trust_sure")) for row in rows["trials"]] == [
        (6, 2, 5),
        (3, None, None),
    ]
    assert columns["trials"]["looks_2"].startswith("Looks: How is it? Calm. From 1 (No) to 7 (Yes)")
    assert (rows["sessions"][0]["looks_1"], rows["sessions"][0]["trust_sure"]) == (4.5, 5)
    # Their scores too, though a mean over the pictures can lie between two points of the scale.
    assert (rows["sessions"][0]["looks_beauty"], rows["sessions"][0]["trust_score"]) == ((4.5 + 8 - 2) / 2, 5)
    assert columns["sessions"]["looks_beauty"] == (
        "Looks, Beauty, the mean of looks_1, looks_2; asked after each picture, the mean over them"
    )
    sent = [r["payload"] for r in session_rows(folder)[0] if r["payload"].get("timing") == "each-picture"]
    assert [one["responses"] for one in sent] == [{"looks_1": 4.5, "looks_2": 2.0}, {"sure": 5.0}]


def test_the_draft_follows_the_newest_setup_and_says_that_it_changed(add):
    add("P01")
    between = {**PLAN, "sha256": "c" * 64, "participants": {"design": "between-subjects", "counterbalanced": False}}
    add("P02", at=20, plan={**between, "surveys": []})
    text = design(add)
    assert "assigned at random in blocks of 2 participants" in text
    assert "Everyone had the same order." in text
    assert "Brooke" not in text
    assert "setup changed after the first session" in text


def test_the_draft_says_who_did_both_versions_and_how_they_came_to_their_group(add):
    arms = [["Old + Novices", "New + Novices"], ["Old + Experts", "New + Experts"]]
    people = {"design": "within-subjects", "counterbalanced": True, "arms": arms}
    names = [name for pair in zip(*arms, strict=True) for name in pair]
    plan = {**PLAN, "conditions": names, "participants": people}
    add("P01", condition="Old + Novices", plan=plan)
    text = design(add)
    assert (
        "all conditions of one of 2 groups (Old + Novices and New + Novices; Old + Experts and New + Experts)" in text
    )
    assert "The groups were assigned at random in blocks of 2 participants." in text
    add("P02", condition="New + Experts", at=20, plan={**plan, "participants": {**people, "groups": True}})
    assert "They belonged to their group already. [Researcher: say how" in design(add)


def test_a_design_corrected_after_the_last_session_holds_for_the_draft(add):
    between = {**PLAN, "participants": {"design": "between-subjects", "counterbalanced": True}}
    add("P01", plan=between)
    groups = {**between, "sha256": "d" * 64, "participants": {**between["participants"], "groups": True}}

    def draft(plan):
        (add.root / "study.json").write_text(json.dumps({"plan": plan}))
        recorded = methods_report.collect_all(add.root)
        return methods_report.markdown(None, [], recorded, methods_report.setup(add.root))

    assert "assigned at random" in draft(between) and "setup changed" not in draft(between)
    assert "belonged to these groups already" in draft(groups) and "at random" not in draft(groups)
    assert "setup changed after the first session" in draft(groups)
    # Another study's file, or conditions the sessions never had, say nothing about them.
    assert "assigned at random" in draft({**groups, "studyId": "other"})
    assert "assigned at random" in draft({**groups, "conditions": ["A", "B"]})


def test_the_draft_never_says_that_existing_groups_were_assigned(add):
    groups = {"design": "between-subjects", "counterbalanced": True, "groups": True}
    add("P01", plan={**PLAN, "participants": groups})
    text = design(add)
    assert "The study compared 2 groups: With AI and Without AI. Participants" in text
    assert "belonged to these groups already and were not assigned to them (between-subjects). [Researcher:" in text
    assert "at random" not in text


def test_the_draft_counts_the_sessions_the_researcher_excluded(add):
    add("P01")
    add("P02", at=20)
    add("P03", at=30, excluded="Moved too much")
    text = design(add)
    assert "2 participants completed 2 sessions" in text
    assert "1 more session was excluded: P03/S01 (Moved too much)." in text


def test_the_draft_describes_a_studyloop_study_too(add):
    plan = {**PLAN, "local": False, "protocolVersion": 7}
    add("P01", plan=plan)
    assert "balanced across participants with a Williams design. The tasks took turns" in design(add)
    one = {**plan, "participants": {"design": "between-subjects", "counterbalanced": False}}
    add("P02", at=20, plan=one)
    assert "assigned at random in blocks of 2 participants" in design(add)
    add("P05", at=30, plan={**one, "linked": True})  # their condition came with a link
    assert "one of them (between-subjects), drawn at random by StudyLoop." in design(add)
    # The study file names the condition each participant was given, as a table.
    given = {"file": "a-study.yaml", "rows": [{"participant": "P03", "condition": "With AI", "taskId": "fix"}]}
    people = {"design": "between-subjects", "counterbalanced": True, "table": given}
    add("P03", at=40, plan={**plan, "linked": True, "participants": people})
    text = design(add)
    assert "drawn at random by StudyLoop." in text and "The order of the tasks was balanced" in text
    assert "set in a table" not in text
    add("P04", at=60, plan={**plan, "participants": {**people, "groups": True}})
    assert "belonged to these groups already" in design(add) and "at random" not in design(add)


def test_an_older_protocol_leaves_its_design_to_the_researcher(add):
    add("P01", plan={**PLAN, "local": False, "protocolVersion": 6})  # its orders were made in another way
    assert design(add) == ""


def test_the_draft_asks_how_the_researchers_own_schedule_was_made(add):
    rows = [{"participant": "P01", "condition": "With AI", "taskId": "fix"}]
    for design_name, says in (
        ("within-subjects", "Participants worked in several of them (within-subjects)."),
        ("between-subjects", "Each participant worked in one of them (between-subjects). There were"),
    ):
        own = {"design": design_name, "counterbalanced": False, "table": {"file": "order.csv", "rows": rows}}
        add("P01" if design_name.startswith("within") else "P02", plan={**PLAN, "participants": own})
        text = design(add)
        assert says in text
        assert "set in a table before the study. [Researcher: say how the table was made" in text
        assert "random in blocks of 2" not in text and "same order" not in text


def test_a_study_that_compares_nothing_says_so_by_leaving_it_out(add):
    add(
        "P01", condition="Everyone", plan={**PLAN, "conditions": ["Everyone"], "tasks": PLAN["tasks"][:1], "levels": {}}
    )
    text = design(add)
    assert text.startswith("## Design\n\nThere was one task: Fix the bug. 1 participant completed 1 session on 8 ")
    unnamed = [{**PLAN["tasks"][0], "title": "Read the guide and build a small program with…"}]
    add("P02", at=20, condition="Everyone", plan={**PLAN, "conditions": ["Everyone"], "tasks": unnamed, "levels": {}})
    assert "There was one task. [Researcher: say what participants did.] 2 participants" in design(add)


def test_planned_areas_have_a_column_each_with_what_it_says():
    scales = {"Price tag": 100, "Warning sign?": 1}
    items = [
        {"id": name.split()[0].lower(), "text": name, "scale": {"min": 0, "max": most, "step": 1}}
        for name, most in scales.items()
    ]
    survey = {"id": "areas", "title": "Areas", "timing": "post-task", "answeredBy": "gaze", "items": items}
    payload = {"instrumentId": "areas", "timing": "post-task", "responses": {"price": 12.5}}
    values, meanings = study_tables._answers([{"type": "survey_response", "payload": payload}], [survey])
    assert values == {"areas_price": 12.5, "areas_warning": None}
    assert meanings == {
        "areas_price": "Looking time on the area “Price tag”, in %",
        "areas_warning": "1 if the area “Warning sign” was looked at, else 0",
    }


def test_what_the_researcher_entered_counts_as_it_stands_last_and_in_the_studys_words(add, tmp_path):
    folder = add("P01")
    yes = {"min": 0, "max": 1, "step": 1, "lowLabel": "No", "highLabel": "Yes"}
    number = {"min": 0, "max": 100_000, "step": 0.01, "lowLabel": "Lowest", "highLabel": "Highest"}
    items = [
        {"id": "errors", "text": "Errors", "scale": number},
        {"id": "finished_it", "text": "Finished it?", "scale": yes},
        {"id": "hints", "text": "Hints", "scale": number},
    ]
    results = {"id": "results", "title": "Results", "timing": "post-task", "answeredBy": "researcher", "items": items}
    note = folder / "studygaze-study.json"  # newer than the plan the session was recorded with
    note.write_text(json.dumps({**json.loads(note.read_text()), "results": results}))
    answers = folder / "questionnaires.jsonl"
    line = json.loads(answers.read_text().splitlines()[-1])
    payload = {"instrumentId": "results", "instrumentVersion": "1.0", "instrumentHash": "c" * 64, "timing": "post-task"}
    with answers.open("a") as out:
        for given in ({"errors": 3, "hints": 1}, {"errors": 2.5, "finished_it": 0}):
            line = {
                **line,
                "seq": line["seq"] + 1,
                "type": "survey_response",
                "payload": {**payload, "responses": given},
            }
            out.write(json.dumps(line) + "\n")
    study_tables.export(add.root, tmp_path / "out")
    (row,) = read(tmp_path / "out" / "sessions.csv")
    assert (row["results_errors"], row["results_finished_it"]) == ("2.5", "0")
    assert "results_hints" not in row  # taken out again
    meanings = {row["column"]: row["meaning"] for row in read(tmp_path / "out" / "columns.csv")}
    assert meanings["results_errors"] == "Entered by the researcher: Errors."
    assert meanings["results_finished_it"] == "Entered by the researcher: Finished it? 0 is “No”, 1 is “Yes”"
    # StudyLoop gets every correction, and takes the last.
    assert [r["payload"]["responses"] for r in session_rows(folder)[0] if r["type"] == "survey_response"] == [
        {"errors": 3, "hints": 1},
        {"errors": 2.5, "finished_it": 0},
    ]
    note.write_text(json.dumps({**json.loads(note.read_text()), "plan": {**PLAN, "surveys": [results]}}))
    assert "the researcher entered “Errors”, “Finished it?” and “Hints”. [Researcher: say how" in design(add)
