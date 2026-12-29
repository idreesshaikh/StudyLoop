"""Three or more conditions: one test of all of them, then every pair, adjusted."""

import analysis.recipes  # noqa: F401 - registers recipes
import numpy as np
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from scipy import stats as sps
from test_shares import answered, study

from analysis import stats

ABC = ("A", "B", "C")


def _rows(minutes: dict[str, list[float]], same_people: bool = True) -> list[dict]:
    return [
        {
            "sessionId": f"{condition}-{i}",
            "participantId": f"P{i}" if same_people else f"{condition}{i}",
            "condition": condition,
            "ts": f"2026-12-28T{9 + k:02d}:{i:02d}:00Z",
            "type": "task_outcome",
            "seq": 0,
            "source": "studycode",
            "flags": [],
            "payload": {"passed": True, "firstGreenMs": value},
        }
        for k, (condition, values) in enumerate(minutes.items())
        for i, value in enumerate(values)
    ]


@pytest.mark.parametrize("ties", [False, True])
def test_the_test_of_all_conditions_is_an_analysis_of_variance_of_the_ranks(ties):
    values = np.random.default_rng(3).normal(size=(9, 4))
    values = np.round(values) if ties else values
    result = stats.friedman(values.tolist(), ("a", "b", "c", "d"))
    ranks = sps.rankdata(values, axis=1)
    n, k = ranks.shape
    centred = (ranks - ranks.mean(axis=0) - ranks.mean(axis=1)[:, None]) + ranks.mean()
    between = n * np.sum((ranks.mean(axis=0) - ranks.mean()) ** 2) / (k - 1)
    f = between / (np.sum(centred**2) / ((k - 1) * (n - 1)))
    assert result.p == pytest.approx(sps.f.sf(f, k - 1, (k - 1) * (n - 1)))
    chi2 = sps.friedmanchisquare(*values.T).statistic
    assert result.statistic == pytest.approx(chi2)
    assert result.effect == pytest.approx(chi2 / (n * (k - 1)))


def test_everyone_in_the_same_order_or_without_any_difference():
    assert stats.friedman([[1, 2, 3]] * 3, ABC).p == pytest.approx(1 / 36)
    assert stats.friedman([[5, 5, 5]] * 3, ABC).p == 1
    assert stats.kruskal([[5, 5], [5, 5], [5, 5]], ABC).p == 1


def test_shares_are_cochran_and_chi_squared():
    # Cochran (1950): Q = (k-1)(k*sum(C^2) - N^2) / (k*N - sum(R^2))
    table = np.random.default_rng(1).integers(0, 2, size=(12, 3)).astype(float)
    c, r, k = table.sum(axis=0), table.sum(axis=1), 3
    q = (k - 1) * (k * np.sum(c**2) - r.sum() ** 2) / (k * r.sum() - np.sum(r**2))
    result = stats.friedman(table.tolist(), ABC, shares=True)
    assert result.statistic == pytest.approx(q)
    assert result.p == pytest.approx(sps.chi2.sf(q, 2))
    groups = [column.tolist() for column in table.T]
    counts = [[sum(g), len(g) - sum(g)] for g in groups]
    chi2 = sps.chi2_contingency(counts, correction=False).statistic
    assert stats.kruskal(groups, ABC, True).statistic == pytest.approx(chi2 * 35 / 36)


def test_holm_steps_down_and_never_falls():
    assert stats.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert stats.holm([0.5, 0.9]) == [1, 1]
    assert stats.holm([]) == []


@pytest.mark.parametrize(
    ("recipe", "same", "overall", "pair"),
    [
        ("paired-nonparametric", True, "Friedman", "Wilcoxon"),
        ("two-group-nonparametric", False, "Kruskal", "Mann-Whitney"),
        ("task-outcome-by-condition", True, "Friedman", "Wilcoxon"),
    ],
)
def test_every_pair_follows_the_test_of_all(recipe, same, overall, pair):
    minutes = {c: [10 * k + i for i in range(6)] for k, c in enumerate("ABCD")}
    result = REGISTRY[recipe].run(Dataset(_rows(minutes, same)))
    table = result.tables.get("test", result.tables.get("first_green_test"))
    assert table["test"][0].startswith(overall)
    assert table["test"][1:].str.startswith(pair).all() and len(table) == 7
    overall, first = table["finding"][:2]
    assert overall == "The 4 conditions differ"
    assert first.startswith(
        "No clear difference between A and B once corrected for several: "
        if same
        else ("Longer in B than in A by ", "Higher in B than in A by ")
    )
    alone = stats.compare_people(
        {(f"P{i}", c): v for c in "AB" for i, v in enumerate(minutes[c])}, ("A", "B")
    )[0]
    if same:  # the largest possible difference in every pair: six times the smallest p
        assert table["p_value"][1] == pytest.approx(6 * alone.p)
        assert table["p_unadjusted"][1] == pytest.approx(alone.p)
    assert first in result.summary
    assert "Holm" in result.methods and "Order-adjusted" not in result.summary


def test_a_pair_uses_people_who_miss_another_condition():
    minutes = {"A": [1, 2, 3, 4, 5, 6], "B": [2, 3, 4, 5, 6, 7], "C": [3, 4, 5, 6]}
    result = REGISTRY["paired-nonparametric"].run(Dataset(_rows(minutes)))
    assert result.tables["test"]["people"].tolist() == [
        "4 in every condition",
        "6 in both conditions",
        "4 in both conditions",
        "4 in both conditions",
    ]
    assert "2 people left out who have no value in some condition" in result.summary


def test_answers_are_compared_as_shares():
    survey = {**study(), "conditions": list(ABC)}
    answers = [
        (f"P{i}", c, int(i < yes))
        for c, yes in zip(ABC, (1, 4, 7), strict=True)
        for i in range(8)
    ]
    tests = answered(survey, answers).tables["tests"]
    assert tests["test"].str.split(" ").str[0].tolist() == [
        "Cochran's",
        "McNemar's",
        "McNemar's",
        "McNemar's",
    ]


@pytest.mark.parametrize(
    ("design", "recipe", "start"),
    [
        ("within-subjects", "paired-nonparametric", "Friedman test of all 3"),
        ("between-subjects", "gaze-by-condition", "Kruskal-Wallis test of all 3"),
        ("within-subjects", "two-proportion", "Cochran's Q test of all 3"),
        (
            "between-subjects",
            "task-outcome-by-condition",
            "Kruskal-Wallis test and chi-squared test of the shares of all 3",
        ),
    ],
)
def test_the_plan_names_the_tests_and_the_correction(design, recipe, start):
    (row,) = planned_analyses(
        {
            "participants": {"design": design},
            "conditions": list(ABC),
            "analysisPlan": [{"rq": "RQ1", "recipes": [recipe]}],
        }
    )
    assert row["test"].startswith(start)
    assert row["correction"] == "Holm, over the 3 pairs of conditions"
    assert "session order" not in row["effect"]
