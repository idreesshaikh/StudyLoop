"""Reproducible power planning. Pure functions; effect/SD units are explicit.

Normal: location shift in SD units; paired SD is the SD of differences.
Log-normal: effect/SD are on the log scale. Ordinal: latent normal shift,
cut at equally spaced quantiles into the declared number of categories.
Period/order effects use the same scale as the shift; no carryover model.
Binary: one of two answers per person and condition; the assumptions are the two
shares, and an effect is their difference in percentage points.
Three or more conditions: the effect is the smallest difference between any two that
should be found, and each pair is planned at the strictest step of Holm's method.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np
from scipy import stats

from analysis.power import (
    fisher_power,
    mcnemar_power,
    paired_power,
    two_sample_power,
)
from analysis.stats import mann_whitney_pvalues, wilcoxon_pvalues

SIMULATED = {"mann-whitney", "wilcoxon"}
ON_SHARES = {"mcnemar", "fisher"}


@dataclass(frozen=True)
class PlanInput:
    design: str = "between-subjects"
    test: str = "mann-whitney"
    distribution: str = "normal"
    effect: float = 0.5
    sd: float = 1.0
    alpha: float = 0.05
    target_power: float = 0.8
    dropout: float = 0.0
    covariate_correlation: float = 0.0
    period_effect: float = 0.0
    order_effect: float = 0.0
    counterbalanced: bool = True
    planned_n: int = 40
    max_n: int = 1000
    simulations: int = 1000
    seed: int = 20261007
    ordinal_levels: int = 7
    # Binary only: the share of the counted answer in the first and second condition.
    share_a: float = 0.5
    share_b: float = 0.5
    conditions: int = 2
    #: The four conditions are the combinations of two factors.
    factors: bool = False
    #: Each person has only one level of the second.
    split: bool = False
    #: The effect is how much one factor changes the difference the other one makes.
    interaction: bool = False
    #: How many of the three answers share the significance level with this one.
    answers: int = 3

    @property
    def arms(self) -> int:
        """How many separate groups of people the study has."""
        return self.conditions if self.design == "between-subjects" else 1

    @property
    def comparisons(self) -> int:
        """Every pair of conditions or, for two factors, the answers that share."""
        return self.answers if self.factors else math.comb(self.conditions, 2)

    @property
    def level(self) -> float:
        """The significance level that is enough for one whatever the others show."""
        return self.alpha / self.comparisons

    @property
    def orders(self) -> int:
        """How many orders of the conditions need the same number of people."""
        if self.design == "between-subjects" or not self.counterbalanced:
            return 1
        return self.conditions * (1 + self.conditions % 2)

    def validate(self) -> None:
        numeric = (
            self.effect,
            self.sd,
            self.alpha,
            self.target_power,
            self.dropout,
            self.covariate_correlation,
            self.period_effect,
            self.order_effect,
            self.share_a,
            self.share_b,
        )
        if not all(math.isfinite(v) for v in numeric):
            raise ValueError("All assumptions must be finite numbers")
        if self.effect <= 0 or self.sd <= 0:
            raise ValueError("effect and sd must be positive")
        if not 0 < self.alpha < 1 or not 0 < self.target_power < 1:
            raise ValueError("alpha and target_power must lie strictly between 0 and 1")
        if not 0 <= self.dropout < 1 or not -0.95 <= self.covariate_correlation <= 0.95:
            raise ValueError(
                "dropout must be in [0,1); covariate correlation in [-.95,.95]"
            )
        if not 4 <= self.planned_n <= 1000 or not 4 <= self.max_n <= 1000:
            raise ValueError("planned_n and max_n must be between 4 and 1000")
        if not 200 <= self.simulations <= 10000 or not 2 <= self.ordinal_levels <= 11:
            raise ValueError("simulations must be 200–10000; ordinal_levels 2–11")
        if not 2 <= self.conditions <= 12:
            raise ValueError("A sample size needs 2 to 12 conditions to compare")
        if self.interaction and (not self.factors or self.test in ON_SHARES):
            raise ValueError("Only two factors can depend on each other in a plan")
        if self.conditions > 2 and (
            self.test.endswith("-t") or self.period_effect or self.order_effect
        ):
            raise ValueError(
                "The mean comparison and effects of order can be planned only for two "
                "conditions"
            )
        if not 0 <= self.seed <= 2**32 - 1:
            raise ValueError("seed must be an unsigned 32-bit integer")
        if self.design == "crossover":
            raise ValueError(
                "A crossover analysis with terms for session order isn’t built "
                "in, so no sample size is given"
            )
        if self.design not in {"between-subjects", "within-subjects"}:
            raise ValueError("Unsupported design")
        allowed = {
            "between-subjects": {"two-sample-t", "mann-whitney", "fisher"},
            "within-subjects": {"paired-t", "wilcoxon", "mcnemar"},
        }
        if self.test not in allowed[self.design]:
            raise ValueError("The planned test does not support this design")
        if self.distribution not in {"normal", "log-normal", "ordinal", "binary"}:
            raise ValueError("Unsupported outcome distribution")
        if (self.distribution == "binary") != (self.test in ON_SHARES):
            raise ValueError("The planned test does not support this distribution")
        if self.distribution == "binary":
            if not 0 <= self.share_a <= 1 or not 0 <= self.share_b <= 1:
                raise ValueError("Enter shares from 0% to 100%.")
            if self.share_a == self.share_b:
                raise ValueError("Enter two different shares.")
            if self.period_effect or self.order_effect:
                raise ValueError("A plan for two answers has no period or order effect")
        if self.covariate_correlation and self.test != "two-sample-t":
            raise ValueError(
                "Covariate adjustment is supported only for between-subjects ANCOVA"
            )
        if self.test in {"two-sample-t", "paired-t"} and (
            self.distribution not in {"normal", "log-normal"}
            or self.period_effect
            or self.order_effect
        ):
            raise ValueError(
                "Analytic t planning requires normal outcomes (or normal "
                "log-transformed outcomes) and zero period/order effects"
            )
        if self.design == "between-subjects" and (
            self.period_effect or self.order_effect
        ):
            raise ValueError("Period/order effects apply only to within-subjects plans")
        if self.test == "wilcoxon" and self.distribution == "log-normal":
            raise ValueError(
                "Paired log-normal outcomes need a joint distribution; "
                "this combination is not supported"
            )


def simulate_power(plan: PlanInput, n: int, effect: float | None = None) -> dict:
    """Monte Carlo rejection rate with a Wilson interval.

    Every sample size draws the same simulated people, so a larger one adds people
    to the smaller and the curve doesn't jump about between neighbours."""
    plan.validate()
    if n < 2:
        raise ValueError("n must be at least 2")
    d = (plan.effect if effect is None else effect) / plan.sd
    a, b = (
        np.random.default_rng(stream).normal(size=(n, plan.simulations)).T
        for stream in np.random.SeedSequence(plan.seed).spawn(2)
    )
    if plan.design == "within-subjects":
        # The input SD describes differences, not marginal observations.
        signs = (
            np.where(np.arange(n) % 2, -1, 1) if plan.counterbalanced else np.ones(n)
        )
        groups = plan.interaction and plan.split
        if groups:  # the second half of the people change by that much more
            d = np.where(np.arange(n) % 2, d, 0)
        elif plan.interaction:  # a difference of two differences varies twice as much
            d = d / 2
        differences = a + d + signs * plan.period_effect / plan.sd
        differences += (signs > 0) * plan.order_effect / plan.sd
        if plan.distribution == "ordinal":
            cuts = stats.norm.ppf(
                np.arange(1, plan.ordinal_levels) / plan.ordinal_levels
            )
            base = b
            a = np.digitize(base + differences / 2, cuts).astype(float)
            b = np.digitize(base - differences / 2, cuts).astype(float)
            differences = a - b
        p = (
            mann_whitney_pvalues(differences[:, ::2], differences[:, 1::2])
            if groups
            else wilcoxon_pvalues(differences)
        )
    else:
        b = b + d
        if plan.distribution == "log-normal":
            # Ranking is invariant to exp; avoid overflow without changing the test.
            pass
        elif plan.distribution == "ordinal":
            cuts = stats.norm.ppf(
                np.arange(1, plan.ordinal_levels) / plan.ordinal_levels
            )
            a = np.digitize(a, cuts)
            b = np.digitize(b, cuts)
        p = mann_whitney_pvalues(a, b)
    count = int(np.count_nonzero(p < plan.level))
    interval = stats.binomtest(count, plan.simulations).proportion_ci(method="wilson")
    return {
        "power": count / plan.simulations,
        "ci": [float(interval.low), float(interval.high)],
        "rejections": count,
    }


def power_at(plan: PlanInput, n: int, effect: float | None = None) -> dict:
    if plan.test in ON_SHARES:
        power = mcnemar_power if plan.test == "mcnemar" else fisher_power
        share = plan.share_b
        if effect is not None:
            share = plan.share_a + math.copysign(effect / 100, share - plan.share_a)
        return {"power": power(n, plan.share_a, share, plan.level), "ci": None}
    d = (plan.effect if effect is None else effect) / plan.sd
    if plan.test == "two-sample-t":
        # Standard ANCOVA variance reduction, an approximation for recruitment.
        p = two_sample_power(
            n, d / math.sqrt(1 - plan.covariate_correlation**2), plan.alpha
        )
    elif plan.test == "paired-t":
        p = paired_power(n, d, plan.alpha)
    else:
        return simulate_power(plan, n, effect)
    return {"power": float(p), "ci": None}


def _multiple(people: float, orders: int) -> int:
    """The smallest multiple of ``orders`` with at least this many people.

    The tolerance keeps 21 / 0.7 at 30 instead of rounding 30.000000000000004 up."""
    return math.ceil(people / orders - 1e-9) * orders


def plan_study(plan: PlanInput, *, pilot: dict | None = None) -> dict:
    plan.validate()
    arms = plan.arms
    limit = plan.max_n // arms
    minimum = 2
    planned = min(limit, max(minimum, plan.planned_n // arms))
    # Only sizes that share the orders equally, besides the planned one: every one when
    # it is computed. A simulated one steps by about a fifth, then searches between two
    # steps for the size that reaches the target.
    step = plan.orders
    first = _multiple(minimum, step)
    last = max(first, limit // step * step)
    sizes = sorted(
        {
            planned,
            *(
                range(first, last + 1, step)
                if plan.test.endswith("-t")
                else (
                    min(last, _multiple(n, step)) for n in np.geomspace(first, last, 36)
                )
            ),
        }
    )
    cache: dict[int, dict] = {}

    def at(n: int) -> dict:
        if n not in cache:
            cache[n] = power_at(plan, n)
        return cache[n]

    ns = []
    for n in sizes:
        ns.append(n)
        # Past this the curve is flat.
        if at(n)["power"] >= 0.995 and n >= planned:
            break
    shared = [n for n in ns if n % step == 0]
    reached = next((n for n in shared if at(n)["power"] >= plan.target_power), None)
    if reached is not None and plan.test not in {"two-sample-t", "paired-t"}:
        low = max((n for n in shared if n < reached), default=first - step)
        high = reached
        while high - low > step:
            mid = low + (high - low) // step // 2 * step
            if at(mid)["power"] >= plan.target_power:
                high = mid
            else:
                low = mid
        reached = high
    if reached is not None and plan.test in ON_SHARES:
        # The power of an exact test dips between neighbouring sizes: take the size
        # from which it stays at the target.
        for n in range(reached + 1, min(limit, reached + 40) + 1):
            if power_at(plan, n)["power"] < plan.target_power:
                reached = min(limit, n + 1)
    sensitivity = []
    for total in sorted(
        {max(4, plan.planned_n // 2), plan.planned_n, min(1000, plan.planned_n * 2)}
    ):
        n = max(minimum, total // arms)
        low, high = 0.0, plan.sd * 8
        if plan.test in ON_SHARES:
            room = 1 - plan.share_a if plan.share_b > plan.share_a else plan.share_a
            high = 100 * room
        supported = power_at(plan, n, high)["power"] >= plan.target_power
        if supported:
            for _ in range(12):
                mid = (low + high) / 2
                if power_at(plan, n, mid)["power"] >= plan.target_power:
                    high = mid
                else:
                    low = mid
        sensitivity.append(
            {
                "totalN": n * arms,
                "smallestDetectableEffect": high if supported else None,
            }
        )
    warnings = []
    if plan.factors:
        warnings.append(
            "The plan is for how much one factor changes the difference that the "
            "other one makes."
            if plan.interaction
            else "The plan is for the difference the first factor makes, over "
            "everyone. "
            "The groups of the second factor are compared with half the people "
            "each, so a difference between them has to be larger to show."
            if plan.split
            else "The plan is for the difference one factor makes, averaged over "
            "the other."
        )
    elif plan.conditions > 2:
        warnings.append(
            f"The {plan.conditions} conditions make {plan.comparisons} pairs, and the "
            "plan is enough for each, whatever the others show."
        )
    if plan.test in SIMULATED:
        warnings.append("The shaded band is the simulation’s 95% interval.")
    if plan.test == "mcnemar":
        warnings.append(
            "The plan takes a person’s two answers as unrelated. When they go "
            "together, which is usual, the power is higher."
        )
    if plan.distribution == "ordinal":
        warnings.append(
            "For ratings, the effect is a shift on a hidden normal scale, in "
            "standard deviations, not a difference in rating points."
        )
    if plan.covariate_correlation:
        warnings.append(
            "The pre-task adjustment is approximate: it shrinks the outcome’s "
            "variance by the squared correlation you entered. Record the "
            "pre-task measure before the first condition starts."
        )
    if plan.design == "within-subjects":
        warnings.append(
            "The plan doesn’t model carry-over from one session to the next."
        )
        if not plan.counterbalanced and not (plan.split and plan.interaction):
            warnings.append(
                "Everyone meets the conditions in the same order, so a "
                "difference between conditions can’t be told apart from a "
                "difference between first and second sessions."
            )
    null_power = None
    if plan.test in SIMULATED:
        null_power = simulate_power(plan, max(2, plan.planned_n // arms), 0)
        if null_power["ci"][0] > plan.level:
            warnings.append(
                "The simulation gives false positives more often than the "
                "significance level allows: it finds a difference where there is "
                "none. Don’t use this plan until that is resolved."
            )
    required_withheld = None
    if reached is not None and plan.test in SIMULATED:
        null_at_required = simulate_power(plan, reached, 0)
        if null_at_required["ci"][0] > plan.level:
            # Bias-driven rejections would otherwise count as power and make a flawed
            # design look cheaper than a sound one.
            required_withheld = {
                "code": "inflated-null-rejection",
                "message": (
                    "No sample size: with these order effects, the test finds a "
                    "difference where there is none more often than the "
                    "significance level allows. Balance the order of conditions "
                    "before planning."
                ),
                "nullRejection": null_at_required,
            }
            reached = None
    if pilot:
        warnings.extend(pilot.get("warnings", []))
    if reached is not None:
        reached = _multiple(reached, plan.orders)
    recruit = reached and _multiple(reached / (1 - plan.dropout), plan.orders)
    required = (
        None
        if reached is None
        else {
            "nPerArm": reached,
            "totalN": reached * arms,
            "recruitPerArm": recruit,
            "recruitTotal": recruit * arms,
            "power": at(reached)["power"],
            "ci": at(reached)["ci"],
        }
    )
    return {
        "inputs": asdict(plan),
        "basis": "pilot-data" if pilot else "assumptions",
        "method": "simulation" if plan.test in SIMULATED else "analytic",
        "effectUnits": "latent SD"
        if plan.distribution == "ordinal"
        else "log units"
        if plan.distribution == "log-normal"
        else "percentage points"
        if plan.distribution == "binary"
        else "outcome units (paired difference SD for within-subjects)",
        "required": required,
        "requiredWithheld": required_withheld,
        "curve": [{"totalN": n * arms, "nPerArm": n, **at(n)} for n in sorted(cache)],
        "sensitivity": sensitivity,
        "warnings": warnings,
        "pilot": pilot,
        "nullPower": null_power,
    }


def estimate_variance(squares: float, df: int, people: int) -> dict:
    """The variance with its normal-theory CI, from a sum of squares on ``df``."""
    if not squares > 0:  # not a number either
        raise ValueError(
            "Every pilot value is the same, so a sample size can’t be estimated"
        )
    variance = squares / df
    ci = [squares / float(stats.chi2.ppf(q, df)) for q in (0.975, 0.025)]
    few = "Fewer than 8 pilot participants: the range for the spread is too wide to "
    return {
        "participants": people,
        "variance": variance,
        "sd": math.sqrt(variance),
        "varianceCI": ci,
        "sdCI": [math.sqrt(x) for x in ci],
        "actionable": people >= 8,
        "warnings": [f"{few}plan with."] * (people < 8)
        + [
            "The range for the spread assumes each person’s value is "
            "independent and roughly normal. It does not cover doubt about "
            "the effect size you entered."
        ],
    }
