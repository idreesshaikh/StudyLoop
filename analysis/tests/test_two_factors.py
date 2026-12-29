"""Two factors with two levels each: three answers from everyone's four values."""

from dataclasses import replace

import analysis.recipes  # noqa: F401 - registers recipes
import numpy as np
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from analysis.planner import PlanInput, plan_study, power_at
from analysis.results import result_rows
from protocol.assignment import combined
from scipy import stats as sps

from analysis import stats

FACTORS = [["List", "Grid"], ["Small", "Large"]]
CONDITIONS = combined(FACTORS)
PROTOCOL = {
    "conditions": CONDITIONS,
    "factors": FACTORS,
    "participants": {"design": "within-subjects", "counterbalanced": True},
    "analysisPlan": [{"rq": "RQ-1", "recipes": ["paired-nonparametric"]}],
    "measures": [],
}


#: Each person has one size only, and tries both layouts with it.
SPLIT = {
    **PROTOCOL,
    "participants": {**PROTOCOL["participants"], "secondFactor": "between-subjects"},
}


def _values(table: np.ndarray) -> dict[tuple[str, str], float]:
    return {
        (f"P{i:02d}", c): float(v)
        for i, row in enumerate(table)
        for c, v in zip(CONDITIONS, row, strict=True)
    }


def _dataset(table: np.ndarray, passed: np.ndarray | None = None) -> Dataset:
    rows = [
        {
            "sessionId": f"{person} {condition}",
            "participantId": person,
            "condition": condition,
            "ts": f"2026-12-28T09:{CONDITIONS.index(condition):02d}:00Z",
            "type": "task_outcome",
            "seq": 0,
            "source": "studycode",
            "flags": [],
            "payload": {
                "passed": passed is None
                or bool(passed[int(person[1:]), CONDITIONS.index(condition)]),
                "firstGreenMs": value,
            },
        }
        for (person, condition), value in _values(table).items()
    ]
    return Dataset(rows, meta={"protocol": PROTOCOL})


def test_the_conditions_are_every_combination():
    assert CONDITIONS == [
        "List + Small",
        "List + Large",
        "Grid + Small",
        "Grid + Large",
    ]


def test_each_answer_is_a_signed_rank_test_of_one_number_per_person():
    table = np.random.default_rng(5).normal([10, 12, 15, 25], 4, size=(14, 4))
    test, line = stats.compare_factors(_values(table), FACTORS, stats.wilcoxon_paired)
    a, b, c, d = table.T
    numbers = [(a - c) - (b - d), (a + b - c - d) / 2, (a + c - b - d) / 2]
    alone = [sps.wilcoxon(x, method="exact").pvalue for x in numbers]
    assert [p.p_unadjusted for p in test.pairs] == pytest.approx(alone)
    assert [p.p for p in test.pairs] == pytest.approx(stats.holm(alone))
    change, layout, size = (p.finding for p in test.pairs)
    assert change == (
        "Higher in Grid for both, by 6.3 more in Large than in Small (95% interval 1.1 "
        "to 12.0)"
    )
    assert layout.startswith("Higher in Grid than in List by ")
    assert size.startswith("Higher in Large than in Small by ")
    by_size = [
        stats.wilcoxon_paired(x, y, ("List", "Grid")) for x, y in ((a, c), (b, d))
    ]
    assert test.pairs[0].each == tuple(alone.difference for alone in by_size)
    assert test.pairs[0].each_ci == tuple(alone.ci for alone in by_size)
    assert test.pairs[0].remarks.count("higher in Grid (95% interval ") == 2
    # What is averaged over a factor it depends on says so.
    assert [p.remarks for p in test.pairs[1:]] == [
        "on average over Small and Large, which differ in this",
        "on average over List and Grid, which differ in this",
    ]
    assert len(test.rows()) == 3
    assert line.startswith(f"Two factors (n=14). Answers: {change}, p=")


@pytest.mark.parametrize("main", stats.ANSWERS)
def test_the_main_question_comes_first_and_alone(main):
    table = np.random.default_rng(5).normal([10, 12, 15, 17], 4, size=(14, 4))
    values = _values(table)
    alike, _ = stats.compare_factors(values, FACTORS, stats.wilcoxon_paired)
    test, line = stats.compare_factors(values, FACTORS, stats.wilcoxon_paired, main)
    at = stats.ANSWERS.index(main)
    others = [p for i, p in enumerate(alike.pairs) if i != at]
    first, *rest = test.pairs
    assert first.p == alike.pairs[at].p_unadjusted and first.p_unadjusted is None
    alone = [p.p_unadjusted for p in others]
    assert [p.p_unadjusted for p in rest] == alone
    assert [p.p for p in rest] == pytest.approx(stats.holm(alone))
    assert "after the main question, p adjusted for 2 comparisons, Holm" in line
    # It is named although it stands alone in its correction.
    assert "Grid" in first.finding or "Large" in first.finding


def test_what_only_the_correction_takes_away_is_said():
    found = stats.TestResult(
        test="Wilcoxon signed-rank",
        statistic=1,
        p=0.08,
        effect_name="rank-biserial r",
        effect=-0.5,
        n={"A": 12, "B": 12},
        difference=-2,
        ci=(-3, -1),
        p_unadjusted=0.04,
    )
    assert found.finding == (
        "No clear difference between A and B once corrected for several: 2 higher in B "
        "(95% interval 1 to 3)"
    )
    assert "once corrected" not in replace(found, p_unadjusted=0.06).finding
    change = replace(found, between=("A", "B"), each=(-5.0, -3.0), n={"C": 6, "D": 6})
    assert change.finding == (
        "No clear sign that A and B differ more in C or in D once corrected for "
        "several: higher in B for both, by 2 more in C (95% interval 1 to 3)"
    )


def test_only_people_with_all_four_values_count():
    values = _values(np.arange(24.0).reshape(6, 4))
    del values["P00", CONDITIONS[3]]
    test, line = stats.compare_factors(values, FACTORS, stats.wilcoxon_paired)
    assert set(test.n.values()) == {5} and "1 person left out" in line
    few = {key: v for key, v in values.items() if key[0] in ("P00", "P01")}
    test, line = stats.compare_factors(few, FACTORS, stats.wilcoxon_paired)
    assert test is None and line.endswith("there is 1.")


def test_a_question_without_an_effect_is_answered_wrongly_one_time_in_twenty():
    # Both factors matter, but neither depends on the other: the usual trap.
    rng = np.random.default_rng(20261228)
    wrong = 0
    for _ in range(1000):
        own = rng.normal(0, 3, size=(20, 1))
        table = own + rng.normal([0, 2, 4, 6], 1, size=(20, 4))
        test, _ = stats.compare_factors(_values(table), FACTORS, stats.wilcoxon_paired)
        wrong += test.pairs[0].p_unadjusted < 0.05
    assert 0.03 < wrong / 1000 < 0.07


def test_differences_that_differ_only_by_rounding_are_ties():
    assert 0.3 - 0.1 != 0.2 - 0.0
    exact = stats.wilcoxon_paired([3, 2, 5], [1, 0, 1], ("A", "B"))
    tenths = stats.wilcoxon_paired([0.3, 0.2, 0.5], [0.1, 0.0, 0.1], ("A", "B"))
    assert (tenths.p, tenths.statistic) == (exact.p, exact.statistic)


def test_the_analysis_gives_three_answers_and_the_plan_names_them():
    table = np.random.default_rng(2).normal([10, 12, 15, 25], 2, size=(12, 4))
    result = REGISTRY["paired-nonparametric"].run(_dataset(table))
    (planned,) = planned_analyses(PROTOCOL)
    rows = result_rows(planned, result, PROTOCOL)
    assert ["more in Large" in rows[0]["finding"], rows[1]["finding"][:27]] == [
        True,
        "Longer in Grid than in List",
    ]
    assert {row["unit"] for row in rows} == {"minutes"}
    assert {row["people"] for row in rows} == {"12 in all four conditions"}
    assert planned["test"].endswith(
        "for each factor, and for whether one depends on the other"
    )
    assert planned["correction"] == "Holm, over the three answers"
    assert "interaction" in result.methods and "Friedman" not in result.methods
    # With a main question, that one answers it and the others are secondary.
    asked = {**PROTOCOL, "mainAnswer": "first"}
    data = _dataset(table)
    data.meta["protocol"] = asked
    (planned,) = planned_analyses(asked)
    assert planned["correction"] == (
        "Holm, over the two answers that aren’t the main question, List against Grid"
    )
    rows = result_rows(planned, REGISTRY["paired-nonparametric"].run(data), asked)
    assert rows[0]["finding"].startswith("Longer in Grid than in List")


def test_shares_are_compared_with_the_sign_test():
    passed = np.array([[1, 1, 0, 0]] * 9 + [[1, 0, 1, 0]])
    result = REGISTRY["two-proportion"].run(_dataset(np.ones((10, 4)), passed))
    tests = result.tables["test"]
    assert set(tests["test"]) == {"Sign test (exact, two-sided)"}
    assert tests["p_unadjusted"][1] == pytest.approx(2 / 2**9)
    assert tests["effect"].tolist() == pytest.approx([0, 0.9, 0.1])


def test_renamed_conditions_are_compared_as_they_are():
    data = _dataset(np.random.default_rng(1).normal(size=(6, 4)))
    data.meta["protocol"] = {**PROTOCOL, "conditions": ["A", "B", "C", "D"]}
    result = REGISTRY["paired-nonparametric"].run(data)
    assert result.tables["test"]["test"][0].startswith("Friedman")


def _one_size_each(table: np.ndarray) -> dict[tuple[str, str], float]:
    """Everyone's two values: the first half of the people has Small, the rest Large."""
    half, split = len(table) // 2, {}
    for i, row in enumerate(table):
        for layout, value in zip(*[FACTORS[0], row], strict=True):
            size = FACTORS[1][i >= half]
            split[f"P{i:02d}", f"{layout} + {size}"] = float(value)
    return split


def test_groups_of_people_get_the_three_answers_too():
    table = np.random.default_rng(5).normal([[10, 14]] * 9 + [[20, 32]] * 9, 4)
    test, line = stats.compare_groups(
        _one_size_each(table), FACTORS, stats.wilcoxon_paired
    )
    small, large = table[:9], table[9:]
    alone = [
        sps.mannwhitneyu(small @ [1, -1], large @ [1, -1]).pvalue,
        sps.wilcoxon(table[:, 0] - table[:, 1], method="exact").pvalue,
        sps.mannwhitneyu(small.mean(axis=1), large.mean(axis=1)).pvalue,
    ]
    assert [p.p_unadjusted for p in test.pairs] == pytest.approx(alone)
    assert [p.p for p in test.pairs] == pytest.approx(stats.holm(alone))
    assert {row["people"] for row in test.rows()} == {"9 in Small, 9 in Large"}
    middle = np.median(np.subtract.outer(small.mean(axis=1), large.mean(axis=1)))
    assert test.pairs[2].difference == pytest.approx(middle)
    assert line.startswith(
        "Two factors (Small n=9, Large n=9). Answers: Higher in Grid"
    )


def test_who_has_only_one_value_or_both_groups_is_left_out():
    values = _one_size_each(np.arange(16.0).reshape(8, 2))
    del values["P00", CONDITIONS[0]]
    values["P07", CONDITIONS[0]] = 1.0
    test, line = stats.compare_groups(values, FACTORS, stats.wilcoxon_paired)
    assert list(test.n.values()) == [3, 3, 3, 3] and "2 people left out" in line
    small = {key: v for key, v in values.items() if key[1].endswith("Small")}
    test, line = stats.compare_groups(small, FACTORS, stats.wilcoxon_paired)
    assert test is None and line.endswith("(Small n=3, Large n=0).")


def test_a_group_that_gains_as_much_is_rarely_said_to_differ():
    rng = np.random.default_rng(20261228)
    wrong = 0
    for _ in range(1000):
        own = rng.normal([[0]] * 12 + [[5]] * 12, 3)
        table = own + rng.normal([0, 2], 1, size=(24, 2))
        test, _ = stats.compare_groups(
            _one_size_each(table), FACTORS, stats.wilcoxon_paired
        )
        wrong += test.pairs[0].p_unadjusted < 0.05
    assert 0.03 < wrong / 1000 < 0.07


def test_the_analysis_and_the_plan_know_the_groups_of_people():
    rows = _dataset(np.random.default_rng(2).normal([10, 12, 15, 25], 2, (12, 4)))
    keep = rows.events["condition"].str.endswith("Small") == (
        rows.events["participantId"] < "P06"
    )
    data = Dataset(
        [row for row, own in zip(rows.analysis_rows, keep, strict=True) if own],
        meta={"protocol": SPLIT},
    )
    result = REGISTRY["paired-nonparametric"].run(data)
    (planned,) = planned_analyses(SPLIT)
    rows = result_rows(planned, result, SPLIT)
    assert [row["people"] for row in rows] == ["6 in Small, 6 in Large"] * 3
    assert planned["test"] == (
        "Wilcoxon signed-rank test (two-sided), and Mann-Whitney U test (two-sided) "
        "where groups of people are compared"
    )


def test_the_plan_is_for_three_answers():
    factors = {"design": "within-subjects", "test": "wilcoxon", "conditions": 4}
    three = plan_study(PlanInput(**factors, factors=True, planned_n=48))
    pairs = plan_study(PlanInput(**factors, planned_n=48))
    assert three["required"]["recruitTotal"] == 48 < pairs["required"]["recruitTotal"]
    assert "one factor makes" in three["warnings"][0]
    split = plan_study(PlanInput(**factors, factors=True, split=True, planned_n=48))
    assert split["required"] == three["required"]
    assert "half the people" in split["warnings"][0]
    main = plan_study(PlanInput(**factors, factors=True, answers=1, planned_n=48))
    assert main["required"]["recruitTotal"] < three["required"]["recruitTotal"]


@pytest.mark.parametrize("split", [True, False])
def test_a_plan_for_a_change_in_a_difference_has_the_power_of_its_analysis(split):
    plan = PlanInput(
        design="within-subjects",
        test="wilcoxon",
        conditions=4,
        factors=True,
        split=split,
        interaction=True,
        effect=8,
        sd=8,
        planned_n=48,
    )
    promised = power_at(plan, 48)["power"]
    rng, found = np.random.default_rng(20261228), 0
    for _ in range(400):
        if split:  # the SD is that of a person's difference between two values
            table = rng.normal([[0, 3]] * 24 + [[5, 16]] * 24, 8 / 2**0.5)
            test, _ = stats.compare_groups(
                _one_size_each(table), FACTORS, stats.wilcoxon_paired
            )
        else:  # and here of the difference one factor makes for them on average
            table = rng.normal([0, 3, 5, 16], 8, (48, 4))
            values = _values(table)
            test, _ = stats.compare_factors(values, FACTORS, stats.wilcoxon_paired)
        found += test.pairs[0].p_unadjusted < plan.level
    assert abs(found / 400 - promised) < 0.07
    one = plan_study(plan)
    other = plan_study(replace(plan, interaction=False))
    assert one["required"]["totalN"] > 2 * other["required"]["totalN"]
    assert one["nullPower"]["ci"][0] < plan.level
    with pytest.raises(ValueError, match="two factors"):
        replace(plan, factors=False).validate()
