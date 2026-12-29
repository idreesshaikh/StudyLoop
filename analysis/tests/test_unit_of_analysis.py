"""Analyses count people once per condition and read the fields StudyCode writes."""

import analysis.recipes  # noqa: F401
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.recipes._common import compare_pass_rates
from protocol.measures import shipped_instruments
from protocol.versioning import version_record


def _event(person, condition, session, type_, payload, minute=0):
    return {
        "source": "studycode",
        "ts": f"2026-07-11T10:{minute:02d}:00Z",
        "sessionId": session,
        "participantId": person,
        "condition": condition,
        "type": type_,
        "seq": minute,
        "flags": [],
        "payload": payload,
    }


def _protocol(design, conditions=("a", "b")):
    return {"conditions": list(conditions), "participants": {"design": design}}


def _runs(verdicts, design):
    """``verdicts`` maps (person, condition) to the passed values of its test runs."""
    rows = [
        _event(p, c, f"{p}-{c}", "task_outcome", {"passed": v}, minute)
        for (p, c), runs in verdicts.items()
        for minute, v in enumerate(runs)
    ]
    return Dataset(rows, meta={"protocol": _protocol(design)})


def test_a_session_counts_once_with_its_last_test_run():
    verdicts = {(f"P{i}", c): [False] * 5 + [True] for i in range(3) for c in "ab"}
    rates = compare_pass_rates(_runs(verdicts, "within-subjects"))
    assert rates.rates["people"].tolist() == [3, 3]
    assert rates.rates["passRate"].tolist() == [1.0, 1.0]


def test_runs_without_a_verdict_or_without_tests_have_no_result():
    rows = [
        _event("P1", "a", "S1", "task_outcome", {"passed": True}, 0),
        _event("P1", "a", "S1", "task_outcome", {"note": "harness crashed"}, 1),
        _event("P2", "b", "S2", "task_outcome", {"passed": False, "total": 0}, 0),
    ]
    rates = compare_pass_rates(Dataset(rows, meta={"protocol": _protocol(None)}))
    assert rates.sessions[["sessionId", "passed"]].values.tolist() == [["S1", True]]
    assert "1 of 2 sessions have no test result (b 1)" in rates.sentence


def test_same_people_get_mcnemar_and_separate_groups_get_fisher_on_people():
    paired = {(f"P{i}", c): [c == "a" or i < 2] for i in range(8) for c in "ab"}
    within = compare_pass_rates(_runs(paired, "within-subjects"))
    assert within.test.test == "McNemar's test (exact, two-sided)"
    assert within.test.p == pytest.approx(0.03125)  # 6 discordant, all one way
    assert within.test.ci is not None

    groups = {(f"P{i}", "a" if i < 4 else "b"): [True] * 3 for i in range(8)}
    between = compare_pass_rates(_runs(groups, "between-subjects"))
    assert between.test.test == "Fisher's exact (two-sided)"
    assert between.test.n == {"a": 4, "b": 4}  # people, not the 24 test runs


def test_separate_groups_leave_out_a_person_seen_in_both():
    groups = {(f"P{i}", "a" if i < 3 else "b"): [i % 2 == 0] for i in range(6)}
    groups[("P0", "b")] = [False]
    between = compare_pass_rates(_runs(groups, "between-subjects"))
    assert between.test.n == {"a": 2, "b": 3}
    assert "1 person is not in this test" in between.sentence


def test_fatigue_reads_the_answer_studycode_records():
    rows = [
        _event(p, c, f"{p}-{c}", "fatigue_response", {"value": v, "points": 7})
        for p, (a, b) in {"P1": (2, 5), "P2": (3, 6), "P3": (1, 7)}.items()
        for c, v in (("a", a), ("b", b))
    ]
    result = REGISTRY["fatigue-by-condition"].run(
        Dataset(rows, meta={"protocol": _protocol("within-subjects")})
    )
    assert result.tables["per_condition"]["mean"].tolist() == [2.0, 6.0]
    assert result.tables["test"].iloc[0]["test"].startswith("Wilcoxon")


def test_only_yes_and_hint_answers_are_stuck_episodes():
    rows = [_event("P1", "a", "S1", "session_start", {})]
    for minute, answer in enumerate(["yes", "hint", "no", "timeout", "dismissed"], 1):
        payload = {"answer": answer, "region": {"evidenceMs": 120_000}}
        rows.append(_event("P1", "a", "S1", "stuck_response", payload, minute * 10))
    result = REGISTRY["stuck-episodes"].run(Dataset(rows))
    assert result.tables["per_session"]["episodes"].tolist() == [2]
    assert result.tables["per_session"]["stuckMinutes"].tolist() == [4.0]
    assert "2 of 5 prompts" in result.summary


def test_a_condition_without_data_yet_means_no_test():
    survey = next(i for i in shipped_instruments() if i["id"] == "raw-nasa-tlx")
    protocol = {
        **_protocol("within-subjects", ("a", "b", "c")),
        "instruments": {"surveys": [survey]},
        "measures": [
            {
                "id": "workload",
                "construct": "Workload",
                "instrument": survey["id"],
                "fields": ["survey_response.score"],
                "analysisRecipe": "typed-measures",
            }
        ],
    }
    answer = {
        "instrumentId": survey["id"],
        "instrumentVersion": survey["version"],
        "instrumentHash": version_record(survey)["sha256"],
        "responses": {i["id"]: 50 for i in survey["items"]},
    }
    # Only two of the three conditions have data yet; this used to crash.
    rows = [
        _event(f"P{i}", c, f"P{i}-{c}", "survey_response", answer)
        for i in range(3)
        for c in "ab"
    ]
    result = REGISTRY["typed-measures"].run(Dataset(rows, meta={"protocol": protocol}))
    [row] = result.tables["tests"].to_dict("records")
    assert (row["test"], row["note"]) == ("", "No test: there is no data for c.")
    assert row["note"] in result.summary
    assert result.tables["per_condition"]["n"].tolist() == [3, 3]


def test_the_report_names_sessions_that_recorded_no_test_result():
    rows = [
        _event("P1", "a", "S1", "task_outcome", {"passed": False}),
        _event("P2", "a", "S2", "task_outcome", {"note": "offline, no tests ran"}),
        _event("P3", "b", "S3", "task_outcome", {"passed": True, "firstGreenMs": 60}),
    ]
    summary = REGISTRY["two-group-nonparametric"].run(Dataset(rows)).summary
    assert "a 2 of 2 (1 with no test result), b 0 of 1." in summary
