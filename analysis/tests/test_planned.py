"""The analysis plan as the Data page and the notebook show it."""

from __future__ import annotations

import pytest
from analysis.core import REGISTRY
from analysis.planned import planned_analyses


def protocol(design: str, *recipes: str, conditions: int = 2, **more) -> dict:
    return {
        "participants": {"design": design},
        "conditions": [{"id": f"c{i}"} for i in range(conditions)],
        "analysisPlan": [{"rq": "RQ1", "recipes": list(recipes)}],
        **more,
    }


def only(design: str, recipe: str, **more) -> dict:
    (row,) = planned_analyses(protocol(design, recipe, **more))
    return row


def test_a_protocol_without_a_plan_has_no_rows():
    assert planned_analyses({}) == []


@pytest.mark.parametrize(
    ("design", "recipe", "test"),
    [
        ("within-subjects", "mean-comparison", "Paired t-test"),
        ("between-subjects", "mean-comparison", "Pooled-variance two-sample t-test"),
        ("within-subjects", "paired-nonparametric", "Wilcoxon signed-rank test"),
        ("between-subjects", "two-group-nonparametric", "Mann-Whitney U test"),
        ("within-subjects", "two-proportion", "McNemar's exact test"),
        ("between-subjects", "two-proportion", "Fisher's exact test"),
    ],
)
def test_the_design_decides_the_test(design, recipe, test):
    assert only(design, recipe)["test"].startswith(test)


def test_a_covariate_makes_the_group_comparison_an_ancova():
    row = only("between-subjects", "mean-comparison", covariate={"id": "pre"})
    assert row["test"].startswith("OLS ANCOVA")


def test_each_question_has_the_measures_that_answer_it():
    """Two questions can use the same analysis on different measures."""
    measures = [
        {"id": "E14", "construct": "time on task", "rq": "RQ1"},
        {"id": "E11", "construct": "fixation duration", "rq": "RQ2"},
        {"id": "E12", "construct": "gaze on code"},
    ]
    study = protocol(
        "within-subjects",
        measures=[
            {**m, "fields": ["session.x"], "analysisRecipe": "gaze-by-condition"}
            for m in measures
        ],
    )
    study["analysisPlan"] = [
        {"rq": rq, "recipes": ["gaze-by-condition"]} for rq in ("RQ1", "RQ2")
    ]
    assert [(row["rq"], row["outcomes"]) for row in planned_analyses(study)] == [
        ("RQ1", ["Time on task", "Gaze on code"]),
        ("RQ2", ["Fixation duration", "Gaze on code"]),
    ]


def test_the_main_measure_comes_first_and_is_named():
    ids = {"S9": "typed-measures", "E11": "gaze-by-condition"}
    study = protocol(
        "within-subjects",
        measures=[
            {"id": ident, "construct": ident, "fields": ["x"], "analysisRecipe": recipe}
            for ident, recipe in ids.items()
        ],
    )
    study["analysisPlan"] = [{"rq": "RQ1", "recipes": list(ids.values())}]
    rows = planned_analyses(study)
    assert [(*row["outcomes"], row["main"]) for row in rows] == [
        ("S9", ""),
        ("E11", ""),
    ]
    rows = planned_analyses({**study, "mainMeasure": "E11"})
    assert [(*r["outcomes"], r["main"]) for r in rows] == [("E11", "E11"), ("S9", "")]


@pytest.mark.parametrize("conditions", [1, 3])
def test_the_mean_comparison_needs_two_conditions(conditions):
    row = only("between-subjects", "mean-comparison", conditions=conditions)
    assert row["test"].startswith("No test")


def test_every_built_in_recipe_is_described():
    """A new recipe would otherwise read "Not a built-in analysis" on the Data page."""
    for recipe in REGISTRY:
        assert only("within-subjects", recipe)["test"] != "Not a built-in analysis"
