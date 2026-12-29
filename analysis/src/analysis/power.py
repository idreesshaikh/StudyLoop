"""Exact power of the tests behind sample-size planning that need no simulation."""

from __future__ import annotations

import math
from itertools import count

import numpy as np
from scipy import stats as sps
from scipy.special import gammaln


def _two_sided_power(df: int, noncentrality: float, alpha: float) -> float:
    """
    Two-sided power from the non-central t, clipped to [0, 1]. scipy's nct can return
    NaN or garbage for large df/noncentrality, so a non-finite result falls back to the
    normal approximation (accurate in exactly that regime).
    """
    t_crit = sps.t.ppf(1.0 - alpha / 2.0, df)
    p = float(
        sps.nct.sf(t_crit, df, noncentrality) + sps.nct.cdf(-t_crit, df, noncentrality)
    )
    if not math.isfinite(p):
        p = float(
            sps.norm.sf(t_crit - noncentrality) + sps.norm.cdf(-t_crit - noncentrality)
        )
    return min(1.0, max(0.0, p))


def two_sample_power(n_per_group: int, d: float, alpha: float) -> float:
    """Power of a two-sample t-test with equal groups."""
    return _two_sided_power(2 * n_per_group - 2, d * (n_per_group / 2) ** 0.5, alpha)


def paired_power(n: int, d: float, alpha: float) -> float:
    """Power of a paired t-test on ``n`` within-person differences."""
    return _two_sided_power(n - 1, d * n**0.5, alpha)


def relation_power(n: int, rho: float, alpha: float) -> float:
    """
    Power of the test of Spearman's correlation on ``n`` people, on Fisher's z scale
    with the variance that the interval has.
    """
    if n < 4:
        return 0.0
    spread, shift = math.sqrt(1 + rho**2 / 2), math.atanh(rho) * math.sqrt(n - 3)
    limit = sps.norm.ppf(1 - alpha / 2)
    return float(
        sps.norm.sf((limit - shift) / spread) + sps.norm.cdf((-limit - shift) / spread)
    )


#: What Cohen's conventions call a medium correlation.
MEDIUM_RELATION = 0.3


def weakest_relation(n: int, relations: int = 1) -> float | None:
    """The weakest relation that ``n`` people show four times in five, to the next
    hundredth, when the study tests this many; None when they can't show any."""
    return next(
        (
            hundredths / 100
            for hundredths in range(1, 100)
            if relation_power(n, hundredths / 100, 0.05 / relations) >= 0.8
        ),
        None,
    )


def people_to_relate(relations: int = 1) -> int:
    """How many people show a medium one as often, to the next five."""
    return next(
        n
        for n in count(5, 5)
        if relation_power(n, MEDIUM_RELATION, 0.05 / relations) >= 0.8
    )


def mcnemar_power(n: int, share_a: float, share_b: float, alpha: float) -> float:
    """
    Power of McNemar's exact test on ``n`` people who each give one of two answers in
    both conditions. A person's two answers are taken as unrelated: when they go
    together, fewer people change their answer and the power is higher.
    """
    only_a, only_b = share_a * (1 - share_b), share_b * (1 - share_a)
    changed = only_a + only_b
    if not changed:
        return 0.0
    m = np.arange(n + 1)
    # Up to ``low`` changes in one direction, the two-sided p-value is below alpha.
    low = sps.binom.ppf(alpha / 2, m, 0.5) - 1
    found = sps.binom.cdf(low, m, only_b / changed)
    found += sps.binom.sf(m - low - 1, m, only_b / changed)
    return float(np.sum(sps.binom.pmf(m, n, changed) * found))


def fisher_power(
    n_per_group: int, share_a: float, share_b: float, alpha: float
) -> float:
    """Power of Fisher's exact test on two equal groups, over every possible result."""
    n = n_per_group
    k = np.arange(n + 1)
    a, b = sps.binom.pmf(k, n, share_a), sps.binom.pmf(k, n, share_b)
    ways = gammaln(n + 1) - gammaln(k + 1) - gammaln(n - k + 1)
    power = 0.0
    for total in range(2 * n + 1):
        x = k[max(0, total - n) : min(n, total) + 1]
        chance = np.exp(ways[x] + ways[total - x] - np.max(ways[x] + ways[total - x]))
        chance /= chance.sum()
        ordered = np.sort(chance)
        # Two-sided: every result at most as likely, ties told apart from rounding.
        at_most = np.searchsorted(ordered, chance * (1 + 1e-9), side="right")
        p = np.cumsum(ordered)[at_most - 1]
        power += float(np.sum((a[x] * b[total - x])[p < alpha]))
    return power
