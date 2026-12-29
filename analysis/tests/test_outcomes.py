"""One value per session: what the table of sessions holds."""

import json
from pathlib import Path

import analysis.recipes  # noqa: F401
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.outcome_checks import check_outcome_capture
from analysis.outcomes import answer_columns, participant_outcomes, session_values
from protocol.measures import (
    own_areas,
    own_results,
    own_statements,
    shipped_instruments,
)
from protocol.versioning import version_record

STATEMENTS = own_statements(["I felt in control"])[0]
SUS = next(row for row in shipped_instruments() if row["id"] == "sus")
PROTOCOL = {"instruments": {"surveys": [STATEMENTS, SUS]}}


def _row(kind, payload, ts="10:00", session="S1"):
    return {"type": kind, "payload": payload, "ts": ts, "sessionId": session}


def _answered(survey, answers, ts="10:00"):
    payload = {
        "instrumentId": survey["id"],
        "instrumentVersion": survey["version"],
        "instrumentHash": version_record(survey)["sha256"],
        "responses": answers,
    }
    return _row("survey_response", payload, ts)


def test_every_answer_has_the_column_that_studytrace_gives_it():
    root = Path(__file__).parents[2]
    cases = json.loads((root / "platform/src/questionnaire/cases.json").read_text())
    whole = cases["answers"][0]
    columns = answer_columns(cases["survey"], whole["checked"])
    assert {name: value for name, value, *_ in columns} == whole["columns"]
    said = {name: (what, how) for name, _, what, how in columns}
    assert said["about_you_care"] == (
        "Care",
        "The mean of about_you_trust_1, about_you_trust_2",
    )
    assert said["about_you_tools_2"] == (
        "Which tools do you use?",
        "1 if “A search engine” was chosen, else 0",
    )
    assert said["about_you_trust_2"] == (
        "How much do you agree? I believe it at once",
        "1 (Not at all) to 5 (Completely); 3 (Partly); reversed only in the scores",
    )
    assert said["about_you_reading"][1].endswith("; right: 3")
    # What wasn't answered has its column, without a value.
    nothing = {name: value for name, value, *_ in answer_columns(cases["survey"], {})}
    assert list(nothing) == list(whole["columns"])
    assert nothing["about_you_tools_1"] is nothing["about_you_facts_1"] is None


def test_the_first_pass_the_last_verdict_and_the_last_complete_answers_count():
    likes = {item["id"]: 3 for item in SUS["items"]}
    rows = [
        _row("task_outcome", {"passed": True, "firstGreenMs": 60_000}, "10:05"),
        _row("task_outcome", {"passed": False, "firstGreenMs": 90_000}, "10:09"),
        _row("task_outcome", {"passed": True, "total": 0}, "10:10"),
        _answered(STATEMENTS, {"i_felt_in_control": 2}, "10:11"),
        _answered(STATEMENTS, {"i_felt_in_control": 6}, "10:12"),
        _answered(STATEMENTS, {"i_felt_in_control": 9}, "10:13"),
        _answered(SUS, likes),
        _answered({**SUS, "title": "Another version"}, likes),
        _row(
            "session",
            {
                "fixations": 80,
                "gazeSource": "tobii",
                "language": "de",
                "pilot": False,
                "apps": {"a": 1},
            },
            session="S2",
        ),
        _row("document_change", {"language": "python"}, "10:14"),
    ]
    found = session_values(rows, [PROTOCOL])
    assert found["S2"] == {
        "fixations": 80,
        "gazeSource": "tobii",
        "language": "German",
    }
    assert "language" not in found["S1"]
    one = found["S1"]
    assert (one["firstGreenMs"], one["passed"]) == (60_000, False)
    assert one["statements_i_felt_in_control"] == 6
    assert (one["sus_score"], one["sus_1"]) == (50, 3)
    assert "statements_score" not in one


def test_of_the_results_a_researcher_enters_the_last_entry_counts_whole():
    """Every correction holds all of them, so one that is gone was taken out."""
    survey, measures = own_results([("Errors", 100_000), ("Finished the task?", 1)])
    protocol = {
        "protocolVersion": 7,
        "conditions": ["a", "b"],
        "participants": {"design": "within-subjects"},
        "instruments": {"surveys": [survey], "recorders": ["screen"]},
        "tasks": [{"id": "t"}],
        "measures": measures,
        "analysisPlan": [{"rq": "RQ1", "recipes": ["typed-measures"]}],
    }

    def row(session, source, kind, seq, payload):
        person, condition = session.split("-")
        return {
            "sessionId": session,
            "participantId": person,
            "condition": condition,
            "taskId": "t",
            "source": source,
            "type": kind,
            "seq": seq,
            "flags": [],
            "ts": "2026-12-01T10:00:00Z",
            "schemaVersion": 6,
            "payload": payload,
        }

    def entered(session, *entries):
        about = {
            "instrumentId": "results",
            "instrumentVersion": "1.0",
            "instrumentHash": version_record(survey)["sha256"],
        }
        source = "studytrace-questionnaires"
        return [row(session, "metrics", "session", 0, {})] + [
            row(session, source, "survey_response", i, {**about, "responses": given})
            for i, given in enumerate(entries)
        ]

    errors, finished = (item["id"] for item in survey["items"])
    rows = [
        *entered("P01-a", {errors: 3}, {errors: 5, finished: 1}),
        *entered("P01-b", {errors: 2.5, finished: 1}, {finished: 0}),
        *entered("P02-a"),
    ]
    tables = session_values(rows, [protocol])
    assert tables["P01-a"] == {"results_errors": 5, "results_finished_the_task": 1}
    assert tables["P01-b"] == {"results_finished_the_task": 0}
    field = f"survey_response.responses.{errors}"
    assert participant_outcomes(rows, protocol, field, "results") == {("P01", "a"): 5}
    scores = (
        REGISTRY["typed-measures"]
        .run(Dataset(rows, meta={"protocol": protocol}))
        .tables["scores"]
    )
    assert sorted(zip(scores["sessionId"], scores["value"], strict=True)) == [
        ("P01-a", 1),
        ("P01-a", 5),
        ("P01-b", 0),
    ]
    first, second = check_outcome_capture(protocol, rows)["outcomes"]
    assert (first["observedUnits"], second["observedUnits"]) == (1, 2)
    missing = next(i for i in first["issues"] if i["code"] == "not-entered")
    assert missing["sessionIds"] == ["P01-b", "P02-a"]

    # A result added to the study later leaves those already entered as they are.
    more = {**survey["items"][0], "id": "score", "text": "Score"}
    before = check_outcome_capture(protocol, rows)
    protocol["instruments"]["surveys"] = [{**survey, "items": [more, *survey["items"]]}]
    assert session_values(rows, [protocol]) == tables
    assert participant_outcomes(rows, protocol, field, "results") == {("P01", "a"): 5}
    assert check_outcome_capture(protocol, rows) == before


def test_areas_count_like_answers_and_say_when_the_gaze_was_poor():
    survey, measures = own_areas(["Price tag", "Warning sign?"])
    protocol = {
        "protocolVersion": 7,
        "conditions": ["a", "b"],
        "participants": {"design": "between-subjects"},
        "instruments": {"surveys": [survey], "recorders": ["screen", "gaze"]},
        "tasks": [{"id": "t"}],
        "measures": measures,
        "analysisPlan": [{"rq": "RQ1", "recipes": ["typed-measures"]}],
    }

    def session(person, condition, loss, **looked):
        row = {
            "sessionId": f"{person}-S01",
            "participantId": person,
            "condition": condition,
            "taskId": "t",
            "flags": [],
            "ts": "2026-12-01T10:00:00Z",
            "schemaVersion": 6,
        }
        whole = {"gazeLossPct": loss, "maxDataLossPct": 20}
        about = {"instrumentId": "areas", "responses": looked}
        return [
            {**row, "source": "metrics", "type": "session", "seq": 0, "payload": whole},
            {
                **row,
                "source": "studytrace-questionnaires",
                "type": "survey_response",
                "seq": 0,
                "payload": about,
            },
        ]

    rows = [
        *session("P01", "a", 5, price_tag=12.5, warning_sign=1),
        *session("P02", "b", 45, price_tag=30, warning_sign=0),
        *session("P03", "a", 5, price_tag=20),
    ]
    share, seen = check_outcome_capture(protocol, rows)["outcomes"]
    assert (share["observedUnits"], seen["observedUnits"]) == (3, 2)
    poor = next(i for i in share["issues"] if i["code"] == "gaze-quality")
    assert poor["sessionIds"] == ["P02-S01"]
    undrawn = next(i for i in seen["issues"] if i["code"] == "no-area")
    assert undrawn["sessionIds"] == ["P03-S01"] and "StudyGaze" in undrawn["action"]
    result = REGISTRY["typed-measures"].run(Dataset(rows, meta={"protocol": protocol}))
    assert "the time of the fixations whose centre lies in it" in result.methods
    assert "Share of gaze on Price tag: " in result.summary
