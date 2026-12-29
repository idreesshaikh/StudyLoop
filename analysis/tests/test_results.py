"""The one table of every planned test, and the exact p-values behind it."""

import csv
import itertools
from functools import partial

import numpy as np
import pytest
from analysis.core import RecipeResult
from analysis.dataset import Dataset
from analysis.recipes.mean_comparison import run
from analysis.results import COLUMNS, result_rows
from analysis.runner import run_plan
from scipy import stats as sps
from test_analysis_runner import PROTOCOL
from test_mean_comparison import protocol, rows
from tests_support import synthetic_rows

from analysis import stats


def _both_tails(every, observed):
    every = np.array(every)
    tails = (every <= observed + 1e-9).mean(), (every >= observed - 1e-9).mean()
    return min(1.0, 2 * min(tails))


def test_small_samples_get_the_exact_p_value_with_ties_and_zeros():
    rng = np.random.default_rng(1)
    for _ in range(40):
        differences = rng.integers(-4, 5, rng.integers(2, 10)).astype(float)
        moved = differences[differences != 0]
        if len(moved):
            ranks = sps.rankdata(abs(moved))
            signs = itertools.product((0, 1), repeat=len(moved))
            every = [ranks @ np.array(chosen) for chosen in signs]
            expected = _both_tails(every, ranks[moved > 0].sum())
            assert stats.wilcoxon_pvalues(differences) == pytest.approx(expected)
        a = rng.integers(0, 4, rng.integers(1, 6)).astype(float)
        b = rng.integers(0, 4, rng.integers(1, 7)).astype(float)
        ranks = sps.rankdata(np.r_[a, b])
        groups = itertools.combinations(range(len(ranks)), len(a))
        every = [ranks[list(chosen)].sum() for chosen in groups]
        expected = _both_tails(every, ranks[: len(a)].sum())
        assert stats.mann_whitney_pvalues(a, b) == pytest.approx(expected)


def test_six_equal_differences_are_one_chance_in_thirty_two():
    result = stats.wilcoxon_paired([1.0] * 6, [16.0] * 6, ("a", "b"))
    assert result.p == pytest.approx(2 / 2**6)
    assert "(exact" in result.test
    assert result.finding == "Higher in b by 15 (95% interval 15 to 15)"
    assert result.people == "6 in both conditions"


def test_a_p_value_is_printed_as_the_browser_prints_it():
    """Exact tests give ties: 0.0625 is 0.063 in JavaScript, 0.062 in Python."""
    printed = [stats.p_text(p) for p in (0.0625, 0.3125, 0.0004, 1.0)]
    assert printed == ["p=0.063", "p=0.313", "p<0.001", "p=1.000"]


def test_an_interval_ends_where_its_test_stops_rejecting():
    rng, none, by = np.random.default_rng(3), set(), 1e-7
    for _ in range(120):
        m, n = rng.integers(2, 9, 2)
        a, b = rng.normal(0.3, 1, m), rng.normal(0, 1.4, n)
        same, apart = rng.normal(0.3, 1, rng.integers(4, 30)), (a, b)
        for people, found, p_value in (
            (
                len(same),
                stats.wilcoxon_paired(list(same), [0.0] * len(same), ("a", "b")),
                lambda d, x=same: stats.wilcoxon_pvalues(x - d),
            ),
            (
                (min(m, n), max(m, n)),
                stats.mann_whitney(list(a), list(b), ("a", "b")),
                lambda d, x=apart: stats.mann_whitney_pvalues(x[0] - d, x[1]),
            ),
        ):
            if not found.ci:
                none.add(people)
                continue
            low, high = found.ci
            assert low < found.difference < high
            assert p_value(low - by) < 0.05 <= p_value(low + by)
            assert p_value(high + by) < 0.05 <= p_value(high - by)
    assert {4, 5} < none and max(n for n in none if isinstance(n, int)) == 5
    assert (3, 4) in none and (4, 4) not in none


def test_estimates_are_those_of_published_examples():
    # Hollander & Wolfe's depression data, as wilcox.test's own example in R uses them.
    first = [1.83, 0.50, 1.62, 2.48, 1.68, 1.88, 1.55, 3.06, 1.30]
    second = [0.878, 0.647, 0.598, 2.05, 1.06, 1.29, 1.06, 3.14, 1.29]
    result = stats.wilcoxon_paired(first, second, ("first", "second"))
    assert result.p == pytest.approx(0.0390625)
    assert result.difference == pytest.approx(0.46)
    assert result.ci == pytest.approx((0.010, 0.786))
    # Newcombe's: 56 of 70 against 48 of 80.
    shares = stats.fisher_2x2([[56, 14], [48, 32]], {"a": 70, "b": 80})
    assert shares.difference == pytest.approx(20)
    assert shares.ci == pytest.approx((5.24, 33.39), abs=0.01)


def test_a_finding_says_first_whether_it_is_clear():
    text = partial(stats.finding_text, ("A", "B"))
    assert text(-1.93, (-3.12, -0.84), "minutes", higher=1) == (
        "Longer in B by 1.93 minutes (95% interval 0.84 to 3.12)"
    )
    assert text(0.3, (-0.61, 1.14), "minutes", clear=False) == (
        "No clear difference: 0.30 minutes longer in A "
        "(95% interval \N{MINUS SIGN}0.61 to 1.14)"
    )
    assert text(1, (0, 2), "points") == "Higher in A by 1 point (95% interval 0 to 2)"
    assert text(0, (-1, 1), clear=False) == (
        "No clear difference: typically none (95% interval \N{MINUS SIGN}1 to 1)"
    )
    assert text(0, (0, 0.5)) == (
        "Higher in A, though typically by 0.0 (95% interval 0.0 to 0.5)"
    )
    assert text(float("nan"), of_several=True) == "Higher in A than in B"
    names = ("Without AI", "with Copilot")
    assert stats.finding_text(names, 4, unit="minutes", of_several=True) == (
        "Longer without AI than with Copilot by 4 minutes"
    )
    assert text(-np.log(2), (-np.log(4), 0), higher=1, ratio=True) == (
        "Higher in B, 2 times A (95% interval 1 to 4)"
    )


def test_a_change_in_a_difference_says_which_way_it_goes():
    def found(each, clear=True):
        gap = each[0] - each[1]
        return stats.TestResult(
            test="Mann-Whitney U",
            statistic=1,
            p=0.01 if clear else 0.4,
            effect_name="Cliff's delta",
            effect=np.sign(gap),
            n={"Novices": 12, "Experts": 12},
            difference=gap,
            unit="minutes",
            between=("Usual", "AI"),
            each=each,
        )

    more = "for both, by 3 minutes more in Novices than in Experts"
    assert found((5, 2)).finding == f"Longer in Usual {more}"
    assert found((-5, -2)).finding == f"Longer in AI {more}"
    assert found((3, 0)).finding == (
        "Usual and AI differ by 3 minutes more in Novices than in Experts"
    )
    assert found((5, 2)).remarks == (
        "in Novices, 5 minutes longer in Usual; in Experts, 2 minutes longer in Usual"
    )
    assert found((5, -2)).finding == (
        "Usual and AI differ in opposite ways in Novices and in Experts, "
        "7 minutes apart"
    )
    assert found((2, 5), clear=False).finding == (
        "No clear sign that Usual and AI differ more in Novices or in Experts: "
        "longer in Usual for both, by 3 minutes more in Experts"
    )


def test_every_planned_analysis_has_a_row_or_says_why_not(tmp_path):
    dataset = Dataset(rows=synthetic_rows(), study_id="synthetic-study")
    run_plan(PROTOCOL, dataset, "synthetic-study", out_root=tmp_path)
    folder = tmp_path / "synthetic-study"
    assert "[`results.csv`](results.csv)" in (folder / "report.md").read_text()
    with (folder / "results.csv").open() as file:
        found = list(csv.DictReader(file))
    assert list(found[0]) == COLUMNS
    assert [(r["rq"], r["recipe"]) for r in found if r["recipe"] != "tlx-debrief"] == [
        ("RQ-P1", "fatigue-by-condition"),
        ("RQ-P4", "ai-review-behavior"),
        ("RQ-P4", "ziegler-acceptance-rate"),
        ("RQ-P5", "agent-interaction-dynamics"),
    ]
    fatigue = found[0]
    assert float(fatigue["p_value"]) == pytest.approx(0.125)
    assert fatigue["finding"].startswith("No clear difference: ")
    assert fatigue["finding"].endswith("points higher in unassisted")
    assert fatigue["people"] == "4 in both conditions"
    assert found[-1]["test"] == "" and "agent_turn" in found[-1]["note"]


def test_a_comparison_of_logarithms_is_given_as_a_ratio():
    proto = protocol("within-subjects")
    proto["measures"][0] |= {"construct": "Time", "analysisScale": "log"}
    minutes = 60_000
    a, b = [10, 12, 9, 14], [21, 23, 19, 27]
    data = rows([x * minutes for x in a], [x * minutes for x in b], paired=True)
    planned = {"rq": "RQ", "recipe": "mean-comparison", "outcomes": ["Time"]}
    planned["measures"] = [m["id"] for m in proto["measures"]]
    (row,) = result_rows(planned, run(Dataset(data, meta={"protocol": proto})), proto)
    ratio = np.exp(np.mean(np.log(a) - np.log(b)))
    assert row["effect_name"] == "ratio of geometric means"
    assert row["effect"] == pytest.approx(ratio)
    assert row["ci_low"] < ratio < row["ci_high"] < 1
    assert 0 < row["order_adjusted_effect"] < 1
    assert row["finding"].startswith("Longer in b, 2.0")
    assert row["unit"] == "ratio" and row["difference"] == pytest.approx(ratio)
    assert row["measure"] == "Time to first passing test"


def test_without_a_test_the_row_keeps_what_was_found():
    planned = {"rq": "RQ", "recipe": "typed-measures", "outcomes": ["Workload"]}
    planned["measures"] = ["load"]
    (row,) = result_rows(planned, RecipeResult(summary="Median 4,\nn=6."), {})
    assert (row["measure"], row["test"]) == ("Workload", None)
    assert row["note"] == "Median 4, n=6."
