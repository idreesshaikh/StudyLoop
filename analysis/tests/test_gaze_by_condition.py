"""Gaze measures from the session rows StudyGaze exports."""

import analysis.recipes  # noqa: F401 - registers recipes
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.notebook import data_dictionary_markdown
from analysis.outcome_checks import check_outcome_capture
from analysis.outcomes import participant_outcomes
from analysis.planned import planned_analyses
from analysis.results import result_rows

RUN = REGISTRY["gaze-by-condition"].run


def protocol(*fields, design="within-subjects", recorders=("gaze",)):
    return {
        "protocolVersion": 7,
        "study": {"id": "example"},
        "conditions": ["control", "assisted"],
        "participants": {"design": design},
        "tasks": [{"id": "bug"}],
        "instruments": {"recorders": list(recorders)},
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["gaze-by-condition"]}],
        "measures": [
            {
                "id": f"E{i}",
                "construct": field,
                "instrument": "gaze",
                "fields": [f"session.{field}"],
                "analysisRecipe": "gaze-by-condition",
            }
            for i, field in enumerate(fields or ["fixationMedianMs"])
        ],
    }


def session(person, condition, minute=0, **payload):
    return {
        "source": "metrics",
        "type": "session",
        "sessionId": f"example-{person}-{condition}",
        "participantId": person,
        "condition": condition,
        "taskId": "bug",
        "ts": f"2026-01-01T10:{minute:02d}:00Z",
        "schemaVersion": 6,
        "seq": None,
        "flags": [],
        "payload": {
            "durationMinutes": 30.0,
            "fixationMedianMs": 220.0,
            "gazeLossPct": 4.0,
            "maxDataLossPct": 20.0,
            **payload,
        },
    }


def paired(n=6):
    """People alternate which condition comes first; assisted is always longer."""
    return [
        session(
            f"P{i:02d}",
            condition,
            minute=(condition == "assisted") ^ (i % 2),
            fixationMedianMs=200.0 + 3 * i + (condition == "assisted") * (10 + i),
        )
        for i in range(n)
        for condition in ("control", "assisted")
    ]


def test_people_are_compared_and_gaze_quality_is_shown():
    result = RUN(Dataset(paired(), meta={"protocol": protocol()}))
    test = result.tables["tests"].iloc[0]
    assert test["p_value"] == pytest.approx(
        0.03125
    )  # 2 / 2**6, every pair the same way
    assert "12 of 12 sessions" in result.summary
    quality = result.tables["gaze_quality"]
    assert quality["quality"].unique().tolist() == ["gaze data lost (%)"]
    assert quality["n"].tolist() == [6, 6]
    assert "I2MC" in result.methods and "workload" in result.methods
    assert set(result.figures) == {"fixationMedianMs"}


def test_the_order_of_conditions_is_read_from_the_sessions():
    result = RUN(Dataset(paired(8), meta={"protocol": protocol()}))
    assert "order" in result.methods.lower()


def test_code_metric_rows_are_not_gaze_sessions():
    rows = paired(2)
    code = {**rows[0], "type": "file_metrics", "payload": {"fixationMedianMs": 9000}}
    result = RUN(Dataset([*rows, code], meta={"protocol": protocol()}))
    assert len(result.tables["sessions"]) == 4


def test_a_measure_without_values_says_so_and_draws_nothing():
    dataset = Dataset(paired(), meta={"protocol": protocol("suggestionsLookedAtPct")})
    result = RUN(dataset)
    assert "0 of 12 sessions: No test" in result.summary
    [row] = result.tables["tests"].to_dict("records")
    assert row["test"] == "" and row["note"].startswith("No test")
    assert result.figures == {}


def test_pilot_spread_uses_the_same_values():
    values = participant_outcomes(paired(2), protocol(), "session.fixationMedianMs")
    assert values[("P01", "assisted")] == 214.0


def check(doc, rows):
    return check_outcome_capture(doc, rows)["outcomes"][0]


def codes(outcome):
    return [issue["code"] for issue in outcome["issues"]]


def test_complete_gaze_sessions_pass_the_outcome_check():
    outcome = check(protocol(), paired())
    assert outcome["status"] == "observed", outcome["issues"]
    assert outcome["producer"] == "studygaze"
    assert outcome["pairedParticipants"] == 6


def test_missing_fixations_and_poor_gaze_are_named():
    rows = paired(2)
    rows[0]["payload"].pop("fixationMedianMs")
    rows[1]["payload"]["gazeLossPct"] = 35.0
    outcome = check(protocol(), rows)
    assert set(codes(outcome)) == {"gaze-fixations", "gaze-quality"}
    assert outcome["observedUnits"] == 3


def test_a_session_without_suggestions_has_no_share():
    outcome = check(protocol("suggestionsLookedAtPct"), paired(1))
    assert "gaze-value" in codes(outcome)


def test_each_measure_is_looked_for_in_its_own_recorders_sessions():
    """StudyCode's sessions aren't missing gaze, nor StudyGaze's a test result."""
    doc = protocol()
    doc["instruments"]["taskHarness"] = {"enabled": True}
    doc["measures"].append(
        {
            "id": "E9",
            "construct": "Time to first green",
            "instrument": "taskHarness",
            "fields": ["task_outcome.firstGreenMs"],
            "analysisRecipe": "paired-nonparametric",
        }
    )
    tests = [
        {
            **row,
            "sessionId": f"S-{i}",
            "source": "task-harness",
            "type": "task_outcome",
            "seq": 0,
            "payload": {"passed": True, "total": 1, "failed": 0, "firstGreenMs": 5},
        }
        for i, row in enumerate(paired())
    ]
    report = check_outcome_capture(doc, [*paired(), *tests])
    assert [o["status"] for o in report["outcomes"]] == ["observed", "observed"]


def test_time_on_task_needs_no_eye_tracker():
    doc = protocol("durationMinutes", recorders=("screen",))
    rows = paired()
    for row in rows:
        row["payload"] = {"durationMinutes": 20.0 + (row["condition"] == "assisted")}
    result = RUN(Dataset(rows, meta={"protocol": doc}))
    assert "Time on task (minutes), 12 of 12 sessions" in result.summary
    assert "gaze_quality" not in result.tables and "tests" in result.tables
    assert "started and stopped with the task" in result.methods
    assert "I2MC" not in result.methods
    assert check(doc, rows)["status"] == "observed"


def test_the_use_of_an_ai_needs_no_eye_tracker_and_is_counted_in_prompts():
    doc = protocol("aiPrompts", "aiMinutes", recorders=("browser",))
    rows = paired()
    for i, row in enumerate(rows):
        used = row["condition"] == "assisted"
        ai = {"aiPrompts": used * (4 + i // 2), "aiMinutes": used * (3.0 + i // 2)}
        row["payload"] = {"durationMinutes": 20.0, **ai}
    result = RUN(Dataset(rows, meta={"protocol": doc}))
    assert "More in assisted by 6.5 prompts" in result.summary
    assert "Longer in assisted by 5.5 minutes" in result.summary
    assert "used in another way" in result.methods
    assert "I2MC" not in result.methods and "gaze_quality" not in result.tables
    assert check(doc, rows)["status"] == "observed"
    rows[0]["payload"]["aiPrompts"] = None  # nobody was looking
    report = check_outcome_capture(doc, rows)
    assert [one["status"] for one in report["outcomes"]] != ["observed", "observed"]


def test_poor_gaze_says_nothing_about_the_time_on_task():
    rows = paired()
    rows[0]["payload"]["gazeLossPct"] = 35.0
    assert check(protocol("durationMinutes"), rows)["status"] == "observed"
    assert "gaze-quality" in codes(check(protocol(), rows))


def test_the_data_dictionary_does_not_call_gaze_a_code_metric():
    text = data_dictionary_markdown(Dataset(paired(1)))
    assert "median fixation duration" in text
    assert "the lost gaze samples the study accepts" in text
    assert "static code metric" not in text


def test_a_question_gets_only_the_results_of_its_own_measures():
    study = protocol("durationMinutes", "fixationMedianMs")
    study["measures"][0]["rq"], study["measures"][1]["rq"] = "RQ-1", "RQ-2"
    study["analysisPlan"].append({"rq": "RQ-2", "recipes": ["gaze-by-condition"]})
    result = RUN(Dataset(paired(), meta={"protocol": study}))
    found = [
        (row["rq"], row["measure"])
        for planned in planned_analyses(study)
        for row in result_rows(planned, result, study)
    ]
    assert found == [("RQ-1", "DurationMinutes"), ("RQ-2", "FixationMedianMs")]
