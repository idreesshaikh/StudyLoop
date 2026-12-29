"""The exact power behind sample-size planning."""

import math
from itertools import pairwise

import numpy as np
import pytest
from analysis.power import paired_power, relation_power, two_sample_power
from scipy.stats import spearmanr


@pytest.mark.parametrize(
    ("power", "n", "d"),
    [
        (two_sample_power, 26, 0.8),  # per group
        (two_sample_power, 64, 0.5),
        (paired_power, 34, 0.5),
        (paired_power, 15, 0.8),
    ],
)
def test_textbook_sample_sizes(power, n, d):
    """The smallest n that reaches 80% at alpha 0.05, as every methods text lists it."""
    assert power(n - 1, d, 0.05) < 0.8 <= power(n, d, 0.05)


def test_a_relation_is_noticed_as_often_as_the_plan_says():
    """Against the test itself, on data with that relation."""
    rng = np.random.default_rng(5)
    n, rho = 60, 0.35
    pearson = 2 * math.sin(math.pi * rho / 6)  # of normal data with this Spearman's
    x = rng.standard_normal((4000, n))
    y = pearson * x + math.sqrt(1 - pearson**2) * rng.standard_normal((4000, n))
    noticed = np.mean(
        [spearmanr(a, b).pvalue < 0.05 for a, b in zip(x, y, strict=True)]
    )
    assert relation_power(n, rho, 0.05) == pytest.approx(noticed, abs=0.03)
    assert relation_power(3, rho, 0.05) < 0.1 and relation_power(500, rho, 0.05) > 0.99


@pytest.mark.parametrize("power", [two_sample_power, paired_power])
def test_power_is_finite_and_grows_with_n_and_effect(power):
    """Regression: scipy's nct returned NaN/plunged near n~110-120 for d=0.8."""
    curves = [[power(n, d, 0.05) for n in range(2, 601)] for d in (0.2, 0.5, 0.8, 1.2)]
    for curve in curves:
        assert all(math.isfinite(p) and 0.0 <= p <= 1.0 for p in curve)
        assert all(b >= a - 1e-9 for a, b in pairwise(curve))
    for smaller, larger in pairwise(curves):
        assert all(b >= a - 1e-9 for a, b in zip(smaller, larger, strict=True))
