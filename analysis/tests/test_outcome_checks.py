from copy import deepcopy

import pytest
from analysis.outcome_checks import check_outcome_capture, without_value
from protocol.measures import shipped_instruments
from protocol.versioning import version_record


@pytest.fixture
def protocol():
    survey = next(i for i in shipped_instruments() if i["id"] == "raw-nasa-tlx")
    return {
        "protocolVersion": 6,
        "study": {"id": "example"},
        "conditions": ["control", "assisted"],
        "participants": {"design": "within-subjects"},
        "tasks": [{"id": "bug"}],
        "instruments": {
            "studycode": {},
            "taskHarness": {"enabled": True},
            "surveys": [survey],
        },
        "measures": [
            {
                "id": "first-green",
                "construct": "Time to first green",
                "instrument": "taskHarness",
                "fields": ["task_outcome.firstGreenMs"],
                "analysisRecipe": "paired-nonparametric",
            }
        ],
    }


def event(
    condition="control",
    *,
    participant="P1",
    source="task-harness",
    kind="task_outcome",
    seq=0,
    **payload,
):
    return {
        "sessionId": f"{participant}-{condition}",
        "participantId": participant,
        "condition": condition,
        "taskId": "bug",
        "source": source,
        "seq": seq,
        "schemaVersion": 4,
        "type": kind,
        "flags": [],
        "payload": {
            "passed": True,
            "total": 3,
            "failed": 0,
            "firstGreenMs": 1000,
            **payload,
        },
    }


def outcome(protocol, rows):
    return check_outcome_capture(protocol, rows)["outcomes"][0]


def codes(result):
    return {issue["code"] for issue in result["issues"]}


def test_observed_pairs_are_counted_without_changing_records(protocol):
    rows = [event(), event("assisted")]
    rows[0]["pilot"] = True
    before = deepcopy((protocol, rows))
    report = check_outcome_capture(protocol, rows)
    result = report["outcomes"][0]
    assert result["status"] == "observed"
    assert result["pairedParticipants"] == 1
    assert (protocol, rows) == before
    assert report == check_outcome_capture(protocol, rows)


@pytest.mark.parametrize(
    "value", [None, "1000", True, -1, float("nan"), float("inf"), 10**1000]
)
def test_bad_times_are_not_observed(protocol, value):
    result = outcome(protocol, [event(firstGreenMs=value)])
    assert result["observedUnits"] == 0
    assert "first-green" in codes(result)


def test_disabled_producer_and_custom_contract_abstention(protocol):
    protocol["instruments"]["taskHarness"]["enabled"] = False
    result = outcome(protocol, [event()])
    assert result["status"] == "configuration" and result["observedUnits"] == 0
    protocol["measures"][0]["fields"] = ["task_outcome.firstGreenSeconds"]
    result = outcome(protocol, [event(firstGreenSeconds=1)])
    assert result["status"] == "unverified" and result["observedUnits"] is None
    protocol["measures"] = ["Productivity"]
    assert outcome(protocol, [])["status"] == "unverified"


def test_no_data_is_distinct_from_missing_inputs(protocol):
    assert outcome(protocol, [])["status"] == "not-observed"
    assert (
        outcome(protocol, [event(source="studycode", kind="session_start")])["status"]
        == "missing"
    )
    protocol["measures"] = []
    assert check_outcome_capture(protocol, [])["outcomes"] == []


def test_current_event_schema_is_supported_and_source_identity_matters(protocol):
    row = event()
    row["schemaVersion"] = 6
    assert outcome(protocol, [row])["observedUnits"] == 1
    row["source"] = "agent-capture"
    assert outcome(protocol, [row])["observedUnits"] == 0


def test_failure_is_noncompletion_not_zero_or_a_fake_passing_test(protocol):
    failed = event(passed=False, failed=1)
    failed["payload"].pop("firstGreenMs")
    result = outcome(protocol, [failed])
    assert result["observedUnits"] == 0 and "no-passing-run" in codes(result)
    assert "no-passing-run" not in codes(outcome(protocol, [failed, event(seq=1)]))
    assert "test-result" in codes(outcome(protocol, [event(total=0)]))
    protocol["measures"][0].update(
        fields=["task_outcome.passed"], analysisRecipe="two-proportion"
    )
    for design in ("within-subjects", "between-subjects"):
        protocol["participants"]["design"] = design
        assert outcome(protocol, [failed])["observedUnits"] == 1


@pytest.mark.parametrize(
    "mutate,code",
    [
        (lambda r: r.update(seq=10**12), "sequence"),
        (lambda r: r.update(seq=True), "duplicate"),
        (lambda r: r.update(taskId="other"), "identity"),
        (lambda r: r.update(condition="unknown"), "identity"),
        (lambda r: r.update(sessionId=""), "identity"),
        (lambda r: r.update(participantId=""), "identity"),
        (lambda r: r.update(flags=["task-mismatch"]), "integrity"),
        (lambda r: r.update(inclusionDecision="exclude"), "excluded"),
        (lambda r: r.update(schemaVersion=999), "schema"),
    ],
)
def test_invalid_attribution_and_integrity_do_not_count(protocol, mutate, code):
    row = event()
    mutate(row)
    result = outcome(protocol, [row])
    assert result["observedUnits"] == 0 and code in codes(result)


def test_conflicting_identity_duplicates_and_incomplete_pairs(protocol):
    row = event()
    conflicting = {**event(seq=1), "participantId": "P2"}
    assert "identity" in codes(outcome(protocol, [row, conflicting]))
    assert codes(outcome(protocol, [row, row])) >= {"duplicate"}
    result = outcome(protocol, [row, event("assisted", participant="P2")])
    assert result["observedUnits"] == 2 and result["pairedParticipants"] == 0
    assert result["status"] == "review" and "pair-coverage" in codes(result)
    protocol["participants"]["design"] = "between-subjects"
    protocol["measures"][0]["analysisRecipe"] = "two-group-nonparametric"
    assert "independence" in codes(outcome(protocol, [row, event("assisted")]))


def survey_event(protocol, **payload):
    survey = protocol["instruments"]["surveys"][0]
    return event(
        source="studycode",
        kind="survey_response",
        instrumentId=survey["id"],
        instrumentVersion=survey["version"],
        instrumentHash=version_record(survey)["sha256"],
        responses={i["id"]: 50 for i in survey["items"]},
        **payload,
    )


def test_survey_scores_are_recomputed_and_versioned(protocol):
    survey = protocol["instruments"]["surveys"][0]
    protocol["measures"] = [
        {
            "id": "workload",
            "construct": "Workload",
            "instrument": survey["id"],
            "fields": ["survey_response.score"],
            "analysisRecipe": "typed-measures",
        }
    ]
    row = survey_event(protocol, score="untrusted-client-score")
    assert outcome(protocol, [row])["observedUnits"] == 1
    for key, value, expected in [
        ("instrumentVersion", "wrong", "survey-version"),
        ("instrumentHash", "wrong", "survey-version"),
        ("responses", {}, "survey-score"),
        ("responses", {i["id"]: True for i in survey["items"]}, "survey-response"),
        ("responses", {i["id"]: 51 for i in survey["items"]}, "survey-response"),
        ("responses", {i["id"]: 10**1000 for i in survey["items"]}, "survey-response"),
    ]:
        bad = deepcopy(row)
        bad["payload"][key] = value
        result = outcome(protocol, [bad])
        assert result["observedUnits"] == 0 and expected in codes(result)
    survey["scoring"] = "none"
    assert outcome(protocol, [row])["status"] == "unverified"


def test_answers_studygaze_asked_are_looked_for_in_its_sessions(protocol):
    survey = protocol["instruments"]["surveys"][0]
    protocol["instruments"] = {"surveys": [survey], "recorders": ["gaze"]}
    protocol["measures"] = [
        {
            "id": "workload",
            "construct": "Workload",
            "instrument": survey["id"],
            "fields": ["survey_response.score"],
            "analysisRecipe": "typed-measures",
        }
    ]
    answered = {**survey_event(protocol), "source": "studytrace-questionnaires"}
    summary = event(source="metrics", kind="session", seq=None)
    result = outcome(protocol, [answered, summary])
    assert result["observedUnits"] == 1 and result["producer"] == "studygaze"
    result = outcome(protocol, [summary])
    assert result["observedUnits"] == 0 and "missing-input" in codes(result)


def test_answers_are_missing_only_where_they_were_asked_for(protocol):
    protocol["tasks"] = [{"id": "bug"}, {"id": "feature"}]
    survey = protocol["instruments"]["surveys"][0]
    survey["tasks"] = ["bug"]
    protocol["measures"] = [
        {
            "id": "workload",
            "construct": "Workload",
            "instrument": survey["id"],
            "fields": ["survey_response.score"],
            "analysisRecipe": "typed-measures",
        }
    ]
    other = event(source="studycode", kind="session_end")
    other = {**other, "sessionId": "other", "taskId": "feature"}
    result = outcome(protocol, [survey_event(protocol), other])
    assert (result["observedUnits"], result["checkedUnits"]) == (1, 1)
    assert "missing-input" not in codes(result)
    result = outcome(protocol, [survey_event(protocol), {**other, "taskId": "bug"}])
    assert (result["observedUnits"], result["checkedUnits"]) == (1, 2)
    assert "missing-input" in codes(result)


def test_issue_samples_are_bounded_and_recipe_checks_abstain(protocol):
    rows = [event(participant=f"P{i}", firstGreenMs=None) for i in range(30)]
    issue = outcome(protocol, rows)["issues"][0]
    assert issue["units"] == 30 and len(issue["sessionIds"]) == 5
    protocol["measures"][0]["analysisRecipe"] = "custom"
    assert outcome(protocol, rows)["status"] == "unverified"


def test_baseline_covariates_do_not_get_repeated_outcome_warnings(protocol):
    survey = protocol["instruments"]["surveys"][0]
    survey["timing"] = "pre-task"
    protocol["measures"] = [
        {
            "id": "baseline",
            "construct": "Baseline response",
            "instrument": survey["id"],
            "fields": ["pre_task_covariate.responses.mental_demand"],
            "analysisRecipe": "typed-measures",
        }
    ]
    row = survey_event(protocol)
    row["type"] = "pre_task_covariate"
    result = outcome(protocol, [row])
    assert result["status"] == "unverified"
    assert codes(result) == {"unverified-contract"}
    assert "Baseline" in result["issues"][0]["message"]

    # With one condition what is asked beforehand is a measure like any other.
    protocol["conditions"] = protocol["conditions"][:1]
    protocol["controlConditions"] = []
    row["condition"] = protocol["conditions"][0]
    result = outcome(protocol, [row])
    assert result["observedUnits"] == 1 and "unverified-contract" not in codes(result)


def test_missing_and_repeated_events_promise_nothing_that_does_not_exist(protocol):
    """Only StudyCode's recording can be imported, and a repeated event is not a
    missing one."""

    def problem(result, code):
        issue = next(i for i in result["issues"] if i["code"] == code)
        return f"{issue['message']} {issue['action']}"

    late = problem(outcome(protocol, [event(seq=0), event(seq=2)]), "sequence")
    assert "never arrived" in late
    assert "computer" not in late, "only StudyCode keeps a recording on the computer"
    twice = problem(outcome(protocol, [event(), event()]), "duplicate")
    assert "never arrived" not in twice
    survey = protocol["instruments"]["surveys"][0]
    protocol["measures"][0].update(
        instrument=survey["id"],
        fields=["survey_response.score"],
        analysisRecipe="typed-measures",
    )
    gap = event(source="studycode", kind="survey_response", seq=3)
    editor = problem(outcome(protocol, [gap]), "sequence")
    assert "computer" in editor and "import in Run" in editor
    assert "import" not in late + twice


def test_issues_speak_to_the_researcher_not_in_field_names(protocol):
    """A failed run is explained in the measure's own name, with what to do."""
    from analysis.outcome_checks import _ACTIONS

    failed = event(passed=False, failed=1)
    failed["payload"].pop("firstGreenMs")
    issue = next(
        i
        for i in outcome(protocol, [failed])["issues"]
        if i["code"] == "no-passing-run"
    )
    assert "time to first passing test" in issue["message"]
    assert "zero" in issue["action"]
    jargon = ("first-green", "firstGreen", "producer", "censoring", "declared")
    for text in [issue["message"], *_ACTIONS.values()]:
        assert not any(word in text for word in jargon), text


def test_what_a_studygaze_session_has_nothing_for():
    def planned(construct, *fields):
        return {
            "construct": construct,
            "fields": [f"session.{field}" for field in fields],
            "analysisRecipe": "gaze-by-condition",
        }

    measures = [
        planned("time on task", "durationMinutes"),
        planned("page parts looked at", "pagePartsLookedAtPct"),
        planned("suggestions looked at", "suggestionsLookedAtPct"),
        {"construct": "usability", "fields": ["survey_response.score"]},
    ]
    seen = {"durationMinutes": 12.0, "fixationMedianMs": 210.0}
    assert without_value(seen, measures) == ["page parts looked at"]
    assert without_value({**seen, "pagePartsLookedAtPct": 0.0}, measures) == []
