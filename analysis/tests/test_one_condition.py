"""A study with one condition is described with intervals and compared with nothing."""

import analysis.recipes  # noqa: F401 - registers recipes
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from scipy.stats import binom
from test_gaze_by_condition import protocol, session

from analysis import stats


def dataset(rows, recipe, design="between-subjects"):
    study = {**protocol(design=design), "conditions": ["Everyone"]}
    study["analysisPlan"] = [{"rq": "RQ-1", "recipes": [recipe]}]
    return Dataset(rows, meta={"protocol": study})


def outcome(person, passed, minutes):
    row = session(person, "Everyone")
    return {
        **row,
        "source": "task-harness",
        "type": "task_outcome",
        "payload": {
            "passed": passed,
            "total": 3,
            "firstGreenMs": minutes * 60_000 if passed else None,
        },
    }


@pytest.mark.parametrize("n", [6, 9, 17, 40])
def test_the_interval_is_the_narrowest_that_covers_the_median(n):
    low, high = stats.median_interval([float(i) for i in range(1, n + 1)])
    assert low + high == n + 1  # equally far from both ends
    assert 1 - 2 * binom.cdf(low - 1, n, 0.5) >= 0.95
    assert 1 - 2 * binom.cdf(low, n, 0.5) < 0.95


def test_five_people_get_a_range_and_no_interval():
    assert stats.median_interval([1, 2, 3, 4, 5]) is None
    text = stats.describe_people([5, 1, 2, 4, float("nan")])
    assert text.startswith("Median 3 over 4 people, from 1 to 5.")


def test_gaze_is_described():
    rows = [
        session(f"P0{i}", "Everyone", i, fixationMedianMs=200.0 + 10 * i)
        for i in range(1, 8)
    ]
    result = REGISTRY["gaze-by-condition"].run(dataset(rows, "gaze-by-condition"))
    assert (
        "Median 240 milliseconds over 7 people, 95% interval 210 to 270."
        in result.summary
    )
    assert "No test" not in result.summary
    assert "test" not in result.tables


@pytest.mark.parametrize("recipe", ["two-group-nonparametric", "paired-nonparametric"])
def test_time_is_described_and_says_who_never_passed(recipe):
    rows = [outcome(f"P0{i}", i < 7, 10 + i) for i in range(1, 9)]
    result = REGISTRY[recipe].run(dataset(rows, recipe))
    assert "over 6 people, 95% interval" in result.summary
    assert "2 of 8" in result.summary
    assert "possible" not in result.summary and result.figures


def test_a_pass_rate_has_an_exact_interval():
    rows = [outcome(f"P0{i}", i < 7, 10 + i) for i in range(1, 9)]
    result = REGISTRY["two-proportion"].run(dataset(rows, "two-proportion"))
    assert "Everyone 75% (n=8)" in result.summary
    assert "The exact 95% interval is 35% to 97%." in result.summary


def test_the_design_card_names_what_is_reported():
    study = dataset([], "gaze-by-condition").meta["protocol"]
    (row,) = planned_analyses(study)
    assert "nothing is compared" in row["test"] and row["effect"] == "Median"
