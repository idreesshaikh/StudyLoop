"""Two conditions in both orders get an order-adjusted effect beside the test."""

import analysis.recipes  # noqa: F401 - register built-in recipes
import pytest
from analysis.core import REGISTRY
from analysis.dataset import Dataset

from analysis import stats


def _outcome(participant, condition, minute, value):
    return {
        "sessionId": f"s-{participant}-{condition}",
        "participantId": participant,
        "condition": condition,
        "ts": f"2026-08-24T{9 + minute // 60:02d}:{minute % 60:02d}:00.000Z",
        "type": "task_outcome",
        "seq": 0,
        "source": "studycode",
        "flags": [],
        "payload": {"passed": True, "firstGreenMs": value},
    }


def _crossover(a_first: int, b_first: int) -> list[dict]:
    """True effect A minus B is +10; the second session is 20 faster for everyone."""
    rows = []
    for i in range(a_first + b_first):
        person, base = f"P{i:02d}", 100 + 7 * i
        order = ("A", "B") if i < a_first else ("B", "A")
        for position, condition in enumerate(order):
            value = base + (10 if condition == "A" else 0) - 20 * position
            rows.append(_outcome(person, condition, 2 * i + position, value))
    return rows


def test_unequal_orders_bias_the_paired_test_and_the_adjustment_recovers_it():
    result = REGISTRY["paired-nonparametric"].run(Dataset(_crossover(5, 2)))
    test = result.tables["test"].iloc[0]
    assert test["order_adjusted_effect"] == pytest.approx(10 / 60_000)  # in minutes
    assert test["n_A_first"] == 5 and test["n_B_first"] == 2
    assert "unequal" in result.summary
    assert "Order-adjusted" in result.methods


def test_order_adjustment_needs_two_people_per_order():
    adjusted = stats.order_adjusted([1, 2, 3], [0, 0, 0], ["A", "A", "B"], ("A", "B"))
    assert adjusted.n == {"A": 2, "B": 1}
    assert "not computed" in adjusted.line()


def test_order_adjusted_edge_cases():
    with pytest.raises(ValueError, match="distinct"):
        stats.order_adjusted(
            [1, 2, 3, 4], [2, 3, 4, 5], ["A", "A", "A", "A"], ("A", "A")
        )

    nan_result = stats.order_adjusted(
        [float("nan"), 1.0, 2.0, 3.0],
        [1.0, 2.0, 3.0, 4.0],
        ["A", "A", "B", "B"],
        ("A", "B"),
    )
    assert "missing or not finite" in nan_result.line()
    assert "needs at least two people" not in nan_result.line()

    zero_var = stats.order_adjusted(
        [5.0, 5.0, 5.0, 5.0],
        [5.0, 5.0, 5.0, 5.0],
        ["A", "A", "B", "B"],
        ("A", "B"),
        parametric=True,
    )
    assert "all differences are equal" in zero_var.line()
