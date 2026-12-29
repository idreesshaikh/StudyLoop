"""The report and every summary say which sessions a comparison does not hold."""

import analysis.recipes  # noqa: F401
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from analysis.runner import run_plan
from protocol.conduct import study_conduct
from protocol.versioning import version_record

TIME_RECIPES = [
    "two-group-nonparametric",
    "paired-nonparametric",
    "task-outcome-by-condition",
]


def _rows(minutes: dict[str, list], same_people: bool = True) -> list[dict]:
    """
    One session per person and condition; None never passed. Without ``same_people``
    each condition has its own people, as in a between-subjects study.
    """
    return [
        {
            "sessionId": f"{k}-{condition}-{i}",
            "participantId": f"P{i}" if same_people else f"P{k}{i}",
            "condition": condition,
            "ts": f"2026-07-11T{9 + k}:00:00Z",
            "seq": 0,
            "flags": [],
            "source": "task-harness",
            "type": "task_outcome",
            "payload": {"passed": m is not None}
            | ({"firstGreenMs": m * 60_000} if m else {}),
        }
        for k, (condition, values) in enumerate(minutes.items())
        for i, m in enumerate(values)
    ]


@pytest.mark.parametrize("recipe_id", TIME_RECIPES)
def test_time_summaries_count_sessions_with_no_passing_run(recipe_id):
    data = Dataset(
        _rows(
            {"no AI": [30, 40, 35], "AI": [20, None, 25]},
            same_people=recipe_id != "two-group-nonparametric",
        )
    )
    summary = REGISTRY[recipe_id].run(data).summary
    assert "Sessions with no passing run: no AI 0 of 3, AI 1 of 3." in summary
    assert "not in this test" in summary


@pytest.mark.parametrize("recipe_id", TIME_RECIPES)
@pytest.mark.parametrize("ai", [[None, None, None], [20, 25, 22]])
def test_time_summaries_hold_when_nobody_or_everybody_passed(recipe_id, ai):
    data = Dataset(
        _rows({"no AI": ai, "AI": ai}, recipe_id != "two-group-nonparametric")
    )
    summary = REGISTRY[recipe_id].run(data).summary
    missing = sum(v is None for v in ai)
    assert f"no AI {missing} of 3, AI {missing} of 3" in summary
    assert ("not in this test" in summary) == bool(missing)


def _session(sid, condition, digest, **changes):
    return {
        "sessionId": sid,
        "participantId": sid,
        "condition": condition,
        "startedAt": "2026-07-11T09:00:00.000+00:00",
        "finished": True,
        "recorded": True,
        "pilot": False,
        "inclusionDecision": "undecided",
        "protocolHash": digest,
        **changes,
    }


def test_the_report_prints_the_flow_and_a_protocol_changed_after_the_first_session(
    tmp_path,
):
    rows = _rows({"no AI": [30, 40, 35], "AI": [20, None, 25]})
    protocol = {
        "conditions": ["no AI", "AI"],
        "researchQuestions": [{"id": "RQ-1", "text": "Faster?"}],
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["two-group-nonparametric"]}],
    }
    links = [
        {"conditions": [c], "connected": True, "revoked": False}
        for c in protocol["conditions"]
        for _ in range(3)
    ]
    conduct = study_conduct(
        protocol["conditions"],
        links,
        [_session(r["sessionId"], r["condition"], "a" * 64) for r in rows],
        {},
        protocol_hash="b" * 64,
        applied_at="2026-07-12T09:00:00.000+00:00",
    )
    run_plan(protocol, Dataset(rows, conduct=conduct), "s", out_root=tmp_path)
    report = (tmp_path / "s" / "report.md").read_text()
    assert "Analysed: 6 of 6 sessions. They come from " in report
    assert "A test can use fewer sessions than the analysis holds." in report
    assert report.count("rank-biserial correlation (matched pairs)") <= 1
    assert "no AI 0 of 3, AI 1 of 3" in report
    assert "| no AI | 3 | 3 | 3 | 3 | 3 | None |" in report
    assert "6 under `aaaaaaaa`" in report
    assert "The protocol changed after data collection started." in report
    assert "## AI use" not in report


def test_a_question_names_its_own_measures_when_a_recipe_serves_two(tmp_path):
    def measure(ident, construct, field, rq):
        return {
            "id": ident,
            "construct": construct,
            "instrument": "gaze",
            "fields": [field],
            "analysisRecipe": "gaze-by-condition",
            "version": "1.3",
            "rq": rq,
        }

    protocol = {
        "conditions": ["Design A", "Design B"],
        "researchQuestions": [
            {"id": "RQ-1", "text": "Quicker?"},
            {"id": "RQ-2", "text": "Longer looks?"},
        ],
        "measures": [
            measure("E14", "time on task", "session.durationMs", "RQ-1"),
            measure("E11", "fixation duration", "session.fixationMedianMs", "RQ-2"),
        ],
        "analysisPlan": [
            {"rq": rq, "recipes": ["gaze-by-condition"]} for rq in ("RQ-1", "RQ-2")
        ],
    }
    run_plan(protocol, Dataset([]), "s", out_root=tmp_path)
    first, second = (tmp_path / "s" / "report.md").read_text().split("## RQ-")[1:]
    assert "### Time on task\n" in first and "Fixation duration" not in first
    assert "### Fixation duration\n" in second and "Time on task" not in second


def test_the_report_starts_with_the_measure_the_conclusion_rests_on(tmp_path):
    protocol = {
        "conditions": ["Design A", "Design B"],
        "researchQuestions": [{"id": "RQ-1", "text": "Quicker?"}],
        "measures": [
            {
                "id": "E14",
                "construct": "time on task",
                "instrument": "gaze",
                "fields": ["session.durationMs"],
                "analysisRecipe": "gaze-by-condition",
                "version": "1.3",
            }
        ],
        "mainMeasure": "E14",
        "analysisPlan": [
            {"rq": "RQ-1", "recipes": ["typed-measures", "gaze-by-condition"]}
        ],
    }
    run_plan(protocol, Dataset([]), "s", out_root=tmp_path)
    text = (tmp_path / "s" / "report.md").read_text()
    assert "The conclusion rests on the main measure (Time on task)." in text
    assert text.index("### Time on task") < text.index("### Questionnaires, results")


def test_each_measure_has_its_section_and_a_figure_of_the_people_in_it(tmp_path):
    """A line joins what one person did; the axis of a scale runs from end to end."""
    survey = {
        "id": "liking",
        "version": "1.0",
        "title": "Liking",
        "timing": "post-task",
        "scoring": "none",
        "items": [
            {"id": "nice", "text": "Nice?", "scale": {"min": 1, "max": 7, "step": 1}},
            {
                "id": "seen",
                "text": "Seen before?",
                "scale": {"min": 0, "max": 1, "step": 1, "highLabel": "Yes"},
            },
        ],
    }

    def measure(ident, item):
        return {
            "id": ident,
            "construct": ident,
            "instrument": "liking",
            "fields": [f"survey_response.responses.{item}"],
            "analysisRecipe": "typed-measures",
        }

    protocol = {
        "study": {"title": "Two designs"},
        "conditions": ["Design A", "Design B"],
        "participants": {"design": "within-subjects"},
        "researchQuestions": [{"id": "RQ-1", "text": "Nicer?"}],
        "instruments": {"surveys": [survey]},
        "measures": [measure("seen before", "seen"), measure("niceness", "nice")],
        "mainMeasure": "niceness",
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["typed-measures"]}],
    }
    answers = {"Design A": (2, 1), "Design B": (5, 0)}
    rows = [
        {
            "sessionId": f"P{person}-{condition}",
            "participantId": f"P{person}",
            "condition": condition,
            "ts": f"2026-10-08T12:0{person}:00Z",
            "seq": 0,
            "type": "survey_response",
            "flags": [],
            "source": "studycode",
            "payload": {
                "instrumentId": "liking",
                "instrumentVersion": "1.0",
                "instrumentHash": version_record(survey)["sha256"],
                "responses": {"nice": nice, "seen": seen},
            },
        }
        for person in range(1, 7)
        for condition, (nice, seen) in answers.items()
    ]
    data = Dataset(rows, meta={"protocol": protocol})
    result = REGISTRY["typed-measures"].run(data)
    assert [(p.name, bool(p.figure)) for p in result.parts] == [
        ("Seen before", True),
        ("Niceness", True),
    ]
    axes = result.figures[result.parts[1].figure].axes[0]
    low, high = axes.get_ylim()
    assert 0.5 < low < 1 and 7 < high < 7.5
    # Two medians and the axis's own lines aside, there is one line per person.
    assert len(axes.get_lines()) == 6
    run_plan(protocol, data, "s", out_root=tmp_path)
    text = (tmp_path / "s" / "report.md").read_text()
    assert text.startswith("# Two designs: analysis report\n")
    assert text.index("### Niceness") < text.index("### Seen before")
    for part in result.parts:
        path = f"typed-measures/{part.figure}.png"
        assert f"![{part.name}]({path})" in text
        assert (tmp_path / "s" / path).exists()


def test_every_recipe_says_what_it_tests():
    for design in ("within-subjects", "between-subjects"):
        rows = planned_analyses(
            {
                "conditions": ["a", "b"],
                "participants": {"design": design},
                "analysisPlan": [{"rq": "RQ-1", "recipes": sorted(REGISTRY)}],
            }
        )
        assert sorted(r["recipe"] for r in rows) == sorted(REGISTRY)
        assert not [r for r in rows if r["test"] == "Not a built-in analysis"]


@pytest.mark.parametrize(
    ("declared", "tested"),
    [
        (["no AI", "AI", "agent"], False),  # nobody has run the third one yet
        (["no AI", "Copilot"], True),  # "AI" was renamed after the sessions
    ],
)
def test_the_report_tests_what_the_plan_says(tmp_path, declared, tested):
    protocol = {
        "conditions": declared,
        "participants": {"design": "between-subjects"},
        "researchQuestions": [{"id": "RQ-1", "text": "Faster?"}],
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["two-group-nonparametric"]}],
    }
    data = Dataset(
        _rows({"no AI": [30, 40, 35], "AI": [20, 21, 25]}, same_people=False),
        study_id="s",
    )
    run_plan(protocol, data, "s", out_root=tmp_path)
    report = (tmp_path / "s" / "report.md").read_text()
    assert ("Mann-Whitney U (exact" in report) == tested
    assert ("No test: there is no data for agent." in report) != tested


def test_the_plan_names_the_order_adjusted_result_the_report_prints():
    # Odd people meet AI first, so both orders have enough pairs to compare.
    minutes = {"no AI": [30, 40, 35, 28], "AI": [20, 25, 22, 27]}
    rows = _rows(minutes)
    for row in rows:
        late = (row["condition"] == "AI") ^ (int(row["participantId"][1:]) % 2)
        row["ts"] = f"2026-07-11T{9 + late:02d}:00:00Z"
    plan = planned_analyses(
        {
            "conditions": list(minutes),
            "participants": {"design": "within-subjects"},
            "analysisPlan": [{"rq": "RQ-1", "recipes": TIME_RECIPES}],
        }
    )
    for row in plan:
        summary = REGISTRY[row["recipe"]].run(Dataset(rows)).summary
        assert ("Order-adjusted difference" in summary) == (
            "adjusted for session order" in row["effect"]
        )
