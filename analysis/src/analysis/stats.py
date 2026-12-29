"""Honest statistics for tiny samples."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from itertools import combinations, permutations, product

import numpy as np
from protocol.assignment import ANSWERS, combined
from scipy import stats as sps

SMALL_N = 12
ODDS_RATIO = "odds ratio"
PERCENTAGE_POINTS = "percentage points"
#: A difference is called clear when its p-value, corrected if it is one of several, is
#: below this.
CLEAR = 0.05


def difference_text(
    effect: float, ci: tuple[float, float] | None, unit: str = "", ratio: bool = False
) -> str:
    """A difference with its 95% interval, or a ratio when both are logarithms."""
    if ratio:
        shown, form = math.exp(effect), "{:.3g}"
        ci = ci and (math.exp(ci[0]), math.exp(ci[1]))
    else:
        shown, form = effect, "{:+.4g}"
    text = form.format(shown) + (f" {unit}" if unit and not ratio else "")
    if ci and all(math.isfinite(x) for x in ci):
        text += f", 95% CI [{form.format(ci[0])}, {form.format(ci[1])}]"
    return text


def p_text(p: float) -> str:
    """A p-value to three decimals. Ties, as 0.0625, round up as in the browser."""
    if p < 0.001:
        return "p<0.001"
    return f"p={Decimal(p).quantize(Decimal('0.001'), ROUND_HALF_UP)}"


def _numbers(*values: float) -> list[str]:
    """Numbers that stand together, with as many decimals as three digits of the largest
    need, or two digits below 1, and no zeros that all of them end in."""
    largest = max(map(abs, values))
    digits = 2 if largest >= 1 else 1
    decimals = max(0, digits - math.floor(math.log10(largest))) if largest else 0
    while decimals and all(
        round(v, decimals) == round(v, decimals - 1) for v in values
    ):
        decimals -= 1
    return [
        f"{round(v, decimals) + 0.0:,.{decimals}f}".replace("-", "\N{MINUS SIGN}")
        for v in values
    ]


def _size(
    difference: float, ci: tuple[float, float] | None, unit: str
) -> tuple[str, str]:
    """How large a difference is, whichever way it goes, and its interval seen from the
    higher side: "1.9 minutes" and " (95% interval 0.8 to 3.1)"."""
    if ci and difference < 0:
        ci = -ci[1], -ci[0]
    size, *ends = _numbers(abs(difference), *(ci or ()))
    unit = unit.removesuffix("s") if size == "1" and unit.endswith("s") else unit
    return f"{size} {unit}".rstrip(), (
        f" (95% interval {ends[0]} to {ends[1]})" if ends else ""
    )


def _more(unit: str) -> str:
    """The word for the larger of two values: a time is longer, not higher."""
    if unit in ("minutes", "milliseconds"):
        return "longer"
    return "more" if unit == "prompts" else "higher"


def _in(name: str) -> str:
    """A condition as a sentence says it: "in Chat", but "without AI"."""
    if re.match(r"with(out)?\b", name, re.IGNORECASE):
        return name[0].lower() + name[1:]
    return f"in {name}"


def finding_text(
    names: tuple[str, str],
    difference: float,
    ci: tuple[float, float] | None = None,
    unit: str = "",
    *,
    higher: int = 0,
    clear: bool = True,
    of_several: bool = False,
    ratio: bool = False,
    corrected: str = "",
) -> str:
    """
    What a comparison of two conditions found: which one is higher, given as an index,
    by how much, and first of all whether that is clear. ``difference`` is the first
    minus the second, or NaN when only the direction is known. ``ratio`` reads it as a
    difference of logarithms, ``of_several`` names both conditions, and ``corrected``
    says why a difference isn't clear although its interval leaves out none at all.
    """
    top, other = names[higher], names[1 - higher]
    if ratio:
        sign = -1 if higher else 1
        ends = sorted(math.exp(sign * x) for x in ci or ())
        size, *ends = _numbers(math.exp(sign * difference), *ends)
        size = f"{size} times {other}"
        interval = f" (95% interval {ends[0]} to {ends[1]})" if ends else ""
        by, where = f", {size}", f": {top} is {size}"
    elif math.isnan(difference):
        by = where = interval = ""
    else:
        size, interval = _size(difference, ci, unit)
        by = f" by {size}" if difference else f", though typically by {size}"
        same = (
            "the same share in both" if unit == PERCENTAGE_POINTS else "typically none"
        )
        where = f": {size} {_more(unit)} {_in(top)}" if difference else f": {same}"
    if clear:
        than = f" than {_in(other)}" if of_several else ""
        return f"{_more(unit).capitalize()} {_in(top)}{than}{by}{interval}"
    between = f" between {names[0]} and {names[1]}" if of_several else ""
    return f"No clear difference{between}{corrected}{where}{interval}"


def relation_text(
    to: str, rho: float, ci: tuple[float, float] | None, clear: bool
) -> str:
    """What a correlation found: whether a measure goes with another, and which way."""
    said = (f"{x:.2f}".replace("-", "\N{MINUS SIGN}") for x in (rho, *(ci or ())))
    size, *ends = said
    interval = f" (95% interval {ends[0]} to {ends[1]})" if ends else ""
    way = f"Goes up with {to}" if rho > 0 else f"Goes down as {to} goes up"
    return f"{way if clear else f'No clear relation with {to}'}: rho {size}{interval}"


@dataclass(frozen=True)
class OrderAdjusted:
    """
    First minus second condition in a two-session crossover, adjusted for order.

    ``n`` counts people by the condition they met first. ``effect`` is NaN when an
    order has fewer than two people.
    """

    test: str
    statistic: float
    p: float
    effect: float
    n: dict[str, int]
    unknown: int = 0
    ci: tuple[float, float] | None = None

    def line(self, unit: str = "", ratio: bool = False) -> str:
        """``ratio`` reads the effect as a difference of logarithms."""
        a, b = self.n
        counts = f"{a} first n={self.n[a]}, {b} first n={self.n[b]}"
        if self.unknown:
            counts += f", order unknown n={self.unknown}"
        if math.isnan(self.effect):
            reason = (
                "it needs at least two people in each order"
                if min(self.n.values()) < 2
                else "some paired differences are missing or not finite"
            )
            text = f"Order-adjusted difference not computed: {reason} ({counts})."
        else:
            p = (
                "p undefined, all differences are equal"
                if math.isnan(self.p)
                else p_text(self.p)
            )
            shown = difference_text(self.effect, self.ci, unit, ratio)
            name = f"ratio, {a} over {b}" if ratio else f"difference, {a} minus {b}"
            text = (
                f"Order-adjusted {name}: {shown}, "
                f"{self.test} {p} ({counts}). Carryover is not removed."
            )
        if self.n[a] != self.n[b]:
            text += (
                " The numbers per order are unequal, so the planned test is "
                "biased if order or task matters."
            )
        return text

    def row(self) -> dict:
        """Columns that sit beside the planned test's."""
        return {
            "order_adjusted_test": self.test,
            "order_adjusted_statistic": self.statistic,
            "order_adjusted_p_value": self.p,
            "order_adjusted_effect": self.effect,
            **(
                {
                    "order_adjusted_ci_low": self.ci[0],
                    "order_adjusted_ci_high": self.ci[1],
                }
                if self.ci
                else {}
            ),
            **{f"n_{k}_first": v for k, v in self.n.items()},
            "n_order_unknown": self.unknown,
        }


@dataclass(frozen=True)
class TestResult:
    """One comparison, formatted honestly."""

    test: str
    statistic: float
    p: float
    effect_name: str
    effect: float
    n: dict[str, int]
    note: str = ""
    adjusted: OrderAdjusted | None = None
    #: How much higher the first condition is than the second, in the measure's own
    #: unit, with its 95% interval where there are enough people for one.
    difference: float = math.nan
    ci: tuple[float, float] | None = None
    unit: str = ""
    #: For an overall test of several conditions, the comparison of every pair. With
    #: two factors there is no overall test, only the three answers.
    pairs: tuple[TestResult, ...] = ()
    #: For one of those pairs, the p-value before ``p`` was adjusted for their number.
    p_unadjusted: float | None = None
    #: When it isn't the measure that is compared but how much two conditions differ in
    #: it: these two, and how much higher the first is under each of the ones in ``n``.
    between: tuple[str, str] | None = None
    each: tuple[float, float] = (math.nan, math.nan)
    #: The 95% intervals of these two, where there are enough people.
    each_ci: tuple[tuple[float, float] | None, ...] = (None, None)
    #: Whose values it uses, where the sizes in ``n`` don't say it.
    whose: str = ""
    #: What a correlation relates the measure to.
    about: str = ""

    @property
    def small_n(self) -> bool:
        return not self.n or min(self.n.values()) < SMALL_N

    @property
    def direction(self) -> str:
        """Which condition the effect favours; empty when it compares no conditions."""
        if len(self.n) != 2:
            return ""
        middle = 1 if self.effect_name == ODDS_RATIO else 0
        return f"above {middle} means higher {_in(next(iter(self.n)))}"

    @property
    def _corrected(self) -> str:
        """Said of what would be clear if it were the only comparison: its interval is
        not corrected, so it can leave out a difference of none."""
        alone = self.p if self.p_unadjusted is None else self.p_unadjusted
        return " once corrected for several" if alone < CLEAR <= self.p else ""

    @property
    def finding(self) -> str:
        """What it found, in words; empty when it compares no conditions."""
        clear = self.p < CLEAR
        if self.pairs:
            these = f"{len(self.n)} conditions"
            return (
                f"The {these} differ"
                if clear
                else f"No clear difference among the {these}"
            )
        if self.about and not math.isnan(self.effect):
            return relation_text(self.about, self.effect, self.ci, clear)
        # Where everyone gave the same answer there is no odds ratio, but a difference.
        if len(self.n) != 2 or (
            math.isnan(self.effect) and math.isnan(self.difference)
        ):
            return ""
        if self.between:
            return self._change(clear)
        return finding_text(
            tuple(self.n),
            self.difference,
            self.ci,
            self.unit,
            higher=int(self.effect < (1 if self.effect_name == ODDS_RATIO else 0)),
            clear=clear,
            of_several=self.p_unadjusted is not None or bool(self.whose),
            corrected=self._corrected,
        )

    def _change(self, clear: bool) -> str:
        """Whether two conditions differ more under one of the others."""
        a, b = self.between
        x, y = self.n
        size, interval = _size(self.difference, self.ci, self.unit)
        same_way = self.each[0] * self.each[1]
        # Where both differences go one way, the one further that way is the larger.
        up = sum(self.each) >= 0
        more, less = (x, y) if up == (self.effect > 0) else (y, x)
        higher = f"{_more(self.unit)} {_in(a if up else b)}" if same_way > 0 else ""
        if same_way < 0:
            found = f"{size} apart"
            clearly = (
                f"{a} and {b} differ in opposite ways {_in(x)} and {_in(y)}, {found}"
            )
        elif higher:
            found = f"{higher} for both, by {size} more {_in(more)}"
            clearly = f"{found[0].upper()}{found[1:]} than {_in(less)}"
        else:
            found = f"{size} more {_in(more)}"
            clearly = f"{a} and {b} differ by {found} than {_in(less)}"
        if clear:
            return clearly + interval
        return (
            f"No clear sign that {a} and {b} differ more {_in(x)} or {_in(y)}"
            + self._corrected
            + (f": {found}" if self.difference else "")
            + interval
        )

    @property
    def remarks(self) -> str:
        """The note, after how much the two conditions differ under each other one."""
        if not self.between:
            return self.note
        a, b = self.between
        found = []
        for name, difference, ci in zip(self.n, self.each, self.each_ci, strict=True):
            size, interval = _size(difference, ci, self.unit)
            top = a if difference > 0 else b
            where = f" {_more(self.unit)} {_in(top)}" if difference else ""
            found.append(f"{_in(name)}, {size}{where}{interval}")
        return "; ".join(x for x in (*found, self.note) if x)

    @property
    def people(self) -> str:
        """How many people the test used."""
        if self.whose:
            return self.whose
        sizes = list(self.n.values())
        if self.test.startswith(("Friedman", "Cochran")):
            return f"{sizes[0]} in every condition"
        if len(sizes) == 2 and self.test.startswith(("Wilcoxon", "McNemar", "Sign")):
            return f"{sizes[0]} in both conditions"
        return (
            ", ".join(f"{size} in {name}" for name, size in self.n.items())
            if len(sizes) == 2 or self.pairs
            else str(sum(sizes))
        )

    @property
    def _strength(self) -> str:
        """The effect, unless the finding gives the same number. The finding says which
        way it goes, so no sign does."""
        said = ("mean difference", "difference in shares", "ratio", "rho")
        if math.isnan(self.effect) or (self.finding and self.effect_name in said):
            return ""
        size = self.effect
        if self.finding:
            odds = self.effect_name == ODDS_RATIO and size
            size = max(size, 1 / size) if odds else abs(size)
        sign = "" if self.finding or self.effect_name == ODDS_RATIO else "+"
        return f", {self.effect_name}={size:{sign}.2f}"

    def line(self) -> str:
        """The one honest sentence recipes put in summaries and tables."""
        if not self.test:
            people = ", ".join(x for x in (self.whose, self.note) if x)
            text = f"Two factors ({people}). "
            return text + self._pairs_line("Answers")
        cells = ", ".join(f"{k} n={v}" for k, v in self.n.items())
        said = math.isnan(self.statistic) or self.statistic == self.effect  # as rho
        statistic = "" if said else f"={self.statistic:g}, "
        shown = "exact " * ("exact" in self.test.lower()) + p_text(self.p)
        text = f"{self.finding}. " if self.finding else ""
        text += (
            f"{self.test}: {statistic and 'statistic' + statistic}{shown}"
            f"{self._strength} ({cells})"
        )
        if self.note:
            text += f"; {self.note}"
        if self.small_n:
            text += ". Small sample: the estimate is imprecise."
        if self.adjusted:
            text = f"{text.rstrip('.')}. {self.adjusted.line()}"
        if self.pairs:
            text = f"{text.rstrip('.')}. {self._pairs_line('Pairs')}"
        return text

    def _pairs_line(self, name: str) -> str:
        found = "; ".join(
            f"{pair.finding}, {p_text(pair.p)}{pair._strength}"
            + (f" ({pair.remarks})" if self.whose and pair.remarks else "")
            for pair in self.pairs
        )
        several = sum(pair.p_unadjusted is not None for pair in self.pairs)
        which = "" if several == len(self.pairs) else "after the main question, "
        return f"{name}: {found} ({which}p adjusted for {several} comparisons, Holm)."

    def rows(self) -> list[dict]:
        """This result, if it is one of its own, and below it its pairs."""
        return [self.row()] * bool(self.test) + [pair.row() for pair in self.pairs]

    def row(self) -> dict:
        """Table-friendly dict (one row per comparison)."""
        return {
            "test": self.test,
            "statistic": self.statistic,
            "p_value": self.p,
            **(
                {} if self.p_unadjusted is None else {"p_unadjusted": self.p_unadjusted}
            ),
            "p_method": "exact" if "exact" in self.test.lower() else "asymptotic",
            "effect_name": self.effect_name,
            "effect": self.effect,
            **({"effect_direction": self.direction} if self.direction else {}),
            "difference": self.difference,
            **({"ci_low": self.ci[0], "ci_high": self.ci[1]} if self.ci else {}),
            "unit": self.unit,
            "finding": self.finding,
            "people": self.people,
            **{f"n_{k}": v for k, v in self.n.items()},
            "note": self.remarks,
            **(self.adjusted.row() if self.adjusted else {}),
        }


def cliffs_delta(a: list[float], b: list[float]) -> float:
    """Cliff's delta: P(a > b) - P(a < b) over all pairs."""
    if not a or not b:
        return float("nan")
    gt = sum(1 for x in a for y in b if x > y)
    lt = sum(1 for x in a for y in b if x < y)
    return (gt - lt) / (len(a) * len(b))


def _moved(chances: np.ndarray, by: np.ndarray) -> np.ndarray:
    """Each row's chances moved to the right, by a distance of its own."""
    at = np.arange(chances.shape[-1]) - by[:, None]
    return np.where(
        at >= 0, np.take_along_axis(chances, np.maximum(at, 0), axis=-1), 0.0
    )


def _two_sided(chances: np.ndarray, observed: np.ndarray) -> np.ndarray:
    """Twice the smaller tail of each row's distribution, at most 1."""
    at, chances = observed[:, None], chances / chances.sum(axis=1, keepdims=True)
    below = np.take_along_axis(np.cumsum(chances, axis=1), at, axis=1)
    above = np.take_along_axis(np.cumsum(chances[:, ::-1], axis=1)[:, ::-1], at, axis=1)
    return np.minimum(1.0, 2 * np.minimum(below, above))[:, 0]


def _tied(ordered: np.ndarray) -> np.ndarray:
    """Which rows of sorted values hold a finite one twice."""
    same = ordered[:, 1:] == ordered[:, :-1]
    return np.any(same & np.isfinite(ordered[:, 1:]), axis=1)


# Half ranks happen with ties, so the exact distributions count in halves.


def _signed_sums(ranks: np.ndarray) -> np.ndarray:
    """For each row of whole ranks, the chance of every sum of those that got a plus."""
    chances = np.zeros((len(ranks), int(ranks.sum(axis=1).max()) + 1))
    chances[:, 0] = 1
    for column in ranks.T:
        chances = (chances + _moved(chances, column)) / 2
    return chances


def _signed_rank_tied(rows: np.ndarray) -> np.ndarray:
    """Exact Wilcoxon signed-rank p-values, whose ties share their mean rank."""
    nonzero = rows != 0
    ranks = sps.rankdata(np.where(nonzero, np.abs(rows), np.inf), axis=1) * nonzero
    halves = np.rint(2 * ranks).astype(int)
    return _two_sided(_signed_sums(halves), (halves * (rows > 0)).sum(axis=1))


def _drawn_sums(ranks: np.ndarray, size: int) -> np.ndarray:
    """For each row of whole ranks, the ways to draw ``size`` of them, by their sum."""
    most = int(np.sort(ranks, axis=1)[:, -size:].sum(axis=1).max())
    # By how many are drawn, then by their sum.
    ways = np.zeros((size + 1, len(ranks), most + 1))
    ways[0, :, 0] = 1
    for column in ranks.T:
        for drawn in range(size, 0, -1):
            ways[drawn] += _moved(ways[drawn - 1], column)
    return ways[size]


def _rank_sum_tied(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Exact Mann-Whitney p-values, whose ties share their mean rank."""
    if a.shape[1] > b.shape[1]:
        a, b = b, a
    size = a.shape[1]
    ranks = sps.rankdata(np.concatenate([a, b], axis=1), axis=1)
    halves = np.rint(2 * ranks).astype(int)
    return _two_sided(_drawn_sums(halves, size), halves[:, :size].sum(axis=1))


def wilcoxon_method(differences) -> str:
    """Exact for up to 50 differences that aren't zero, or 25 when some are tied."""
    absolute = np.sort(np.abs([d for d in differences if d != 0]))
    tied = len(np.unique(absolute)) < len(absolute)
    return "exact" if len(absolute) <= (25 if tied else 50) else "asymptotic"


def wilcoxon_pvalues(differences):
    """Two-sided p-values, one per row, by the same rule in the recipes and in the
    simulation: zeros are dropped, and small samples are exact, with ties too."""
    arr = np.asarray(differences, dtype=float)
    rows = np.atleast_2d(arr)
    result = np.ones(len(rows))
    counts = np.count_nonzero(rows, axis=1)
    tied = _tied(np.sort(np.where(rows == 0, np.inf, np.abs(rows)), axis=1))
    small = tied & (counts <= 25)
    if small.any():
        result[small] = _signed_rank_tied(rows[small])
    exact = (counts > 0) & (counts <= 50) & ~tied
    for mask, method in (
        (exact, "exact"),
        ((counts > 0) & ~exact & ~small, "asymptotic"),
    ):
        if mask.any():
            values = np.where(rows[mask] == 0, np.nan, rows[mask])
            result[mask] = sps.wilcoxon(
                values,
                axis=1,
                alternative="two-sided",
                method=method,
                nan_policy="omit",
            ).pvalue
    return float(result[0]) if arr.ndim == 1 else result


def mann_whitney_method(a, b) -> str:
    """Exact when either group has at most 8 people, with ties too."""
    return "exact" if min(np.shape(a)[-1], np.shape(b)[-1]) <= 8 else "asymptotic"


def mann_whitney_pvalues(a, b):
    """Two-sided p-values, one per row, by the same rule in the recipes and in the
    simulation."""
    x, y = np.atleast_2d(np.asarray(a, float)), np.atleast_2d(np.asarray(b, float))
    if mann_whitney_method(x, y) == "asymptotic":
        result = sps.mannwhitneyu(x, y, axis=1, method="asymptotic").pvalue
    else:
        tied = _tied(np.sort(np.concatenate([x, y], axis=1), axis=1))
        result = np.ones(len(x))
        if tied.any():
            result[tied] = _rank_sum_tied(x[tied], y[tied])
        if not tied.all():
            result[~tied] = sps.mannwhitneyu(
                x[~tied], y[~tied], axis=1, method="exact"
            ).pvalue
    return float(result[0]) if np.ndim(a) == 1 else result


def _from_ends(chances: np.ndarray) -> int:
    """How far from both ends a 95% interval stops, among the ordered differences whose
    signs a rank test counts, by the chances of each count."""
    return int(np.searchsorted(np.cumsum(chances) / chances.sum(), 0.025 - 1e-12))


def _from_ends_of_many(differences: int, variance: float) -> int:
    """The same from the normal approximation, with continuity correction."""
    return math.ceil(differences / 2 - 0.5 - sps.norm.ppf(0.975) * variance**0.5)


@cache
def _paired_ends(n: int) -> int:
    if n > 50:
        return _from_ends_of_many(n * (n + 1) // 2, n * (n + 1) * (2 * n + 1) / 24)
    return _from_ends(_signed_sums(np.arange(1, n + 1)[None])[0])


@cache
def _separate_ends(m: int, n: int) -> int:
    if m + n > 50:
        return _from_ends_of_many(m * n, m * n * (m + n + 1) / 12)
    ways = _drawn_sums(np.arange(1, m + n + 1)[None], m)[0]
    return _from_ends(ways[m * (m + 1) // 2 :])


def _middle(differences: np.ndarray, ends: int) -> dict:
    """The median of a rank test's differences and the 95% interval that inverts the
    test: the ordered values as far from both ends as it takes to reject. None with too
    few people, where even the smallest and largest are not far enough apart."""
    ordered = np.sort(differences)
    return {
        "difference": float(np.median(ordered)),
        "ci": (float(ordered[ends - 1]), float(ordered[-ends])) if ends > 0 else None,
    }


def _typical_difference(differences: list[float]) -> dict:
    """The Hodges-Lehmann estimate for the same people: the median of the averages of
    every two people's differences, each person with themselves included."""
    values = np.asarray(differences, float)
    i, j = np.triu_indices(len(values))
    return _middle((values[i] + values[j]) / 2, _paired_ends(len(values)))


def _typical_gap(a: list[float], b: list[float]) -> dict:
    """The Hodges-Lehmann estimate for separate groups: the median of the differences
    between everyone in one and everyone in the other."""
    m, n = sorted((len(a), len(b)))
    return _middle(np.subtract.outer(a, b).ravel(), _separate_ends(m, n))


def mann_whitney(
    a: list[float], b: list[float], labels: tuple[str, str], shares: bool = False
) -> TestResult:
    """Mann-Whitney U with Cliff's delta (independent cells). For ``shares``, where most
    differences between two people are 0 or 1, the averages are subtracted."""
    method = mann_whitney_method(a, b)
    return TestResult(
        **(_gap_in_shares(a, b) if shares else _typical_gap(a, b)),
        test=f"Mann-Whitney U ({method}, two-sided)",
        statistic=float(sps.mannwhitneyu(a, b, method="asymptotic").statistic),
        p=mann_whitney_pvalues(a, b),
        effect_name="Cliff's delta",
        effect=cliffs_delta(a, b),
        n={labels[0]: len(a), labels[1]: len(b)},
    )


def order_adjusted(
    a: list[float],
    b: list[float],
    first: list[str | None],
    labels: tuple[str, str],
    parametric: bool = False,
) -> OrderAdjusted:
    """
    The ``a`` minus ``b`` effect with session order removed.

    ``first`` names the condition each person met first, None when unknown. Each
    person contributes first-session minus second-session value. Order shifts those
    differences equally in both order groups and the condition shifts them in opposite
    directions, so half the gap between the group means is the condition effect.
    """
    if labels[0] == labels[1]:
        raise ValueError("order_adjusted requires two distinct condition labels")
    groups = {label: [] for label in labels}
    for x, y, start in zip(a, b, first, strict=True):
        if start in groups:
            groups[start].append(x - y if start == labels[0] else y - x)
    a_first, b_first = groups.values()
    n = {label: len(values) for label, values in groups.items()}
    unknown = len(first) - sum(n.values())
    if min(n.values()) < 2:
        nan = float("nan")
        return OrderAdjusted("not computed", nan, nan, nan, n, unknown)
    ci = None
    if parametric:
        if np.ptp(a_first) == 0 and np.ptp(b_first) == 0:
            test, statistic, p = "two-sample-t", float("nan"), float("nan")
        else:
            res = sps.ttest_ind(a_first, b_first, equal_var=True)
            test, statistic, p = "two-sample-t", float(res.statistic), float(res.pvalue)
            interval = res.confidence_interval(0.95)
            ci = float(interval.low) / 2, float(interval.high) / 2
    else:
        res = mann_whitney(a_first, b_first, labels)
        test, statistic, p = res.test, res.statistic, res.p
    effect = float(np.mean(a_first) - np.mean(b_first)) / 2
    return OrderAdjusted(test, statistic, p, effect, n, unknown, ci)


def _differences(a: list[float], b: list[float]) -> list[float]:
    """Each person's difference, without the last digits that calculating with decimal
    numbers gets wrong: 0.3 - 0.1 and 0.2 - 0.0 are a tie."""
    size = max((abs(float(x)) for x in (*a, *b)), default=0)
    digits = 12 - math.ceil(math.log10(size)) if size else 12
    return [round(float(x - y), digits) for x, y in zip(a, b, strict=True)]


def wilcoxon_paired(
    a: list[float],
    b: list[float],
    labels: tuple[str, str],
    first: list[str | None] | None = None,
) -> TestResult:
    """
    Exact Wilcoxon signed-rank on paired values (within-subjects), with the
    order-adjusted result beside it when ``first`` is given.
    """
    adjusted = order_adjusted(a, b, first, labels) if first is not None else None
    diffs = _differences(a, b)
    nonzero = [d for d in diffs if d != 0]
    note = ""
    if len(nonzero) < len(diffs):
        same = len(diffs) - len(nonzero)
        note = f"{same} {_people(same)} without a difference left out of the ranks"
    if not nonzero:
        return TestResult(
            test="Wilcoxon signed-rank (exact, two-sided)",
            statistic=float("nan"),
            p=1.0,
            effect_name="rank-biserial r",
            effect=0.0,
            n={labels[0]: len(a), labels[1]: len(b)},
            note="all paired differences are zero",
            adjusted=adjusted,
            difference=0.0,
        )
    ranks = sps.rankdata([abs(d) for d in nonzero])
    w_plus = sum(r for r, d in zip(ranks, nonzero, strict=True) if d > 0)
    w_minus = sum(r for r, d in zip(ranks, nonzero, strict=True) if d < 0)
    total = len(nonzero) * (len(nonzero) + 1) / 2
    return TestResult(
        test=f"Wilcoxon signed-rank ({wilcoxon_method(nonzero)}, two-sided)",
        statistic=float(min(w_plus, w_minus)),
        p=wilcoxon_pvalues(nonzero),
        effect_name="rank-biserial r",
        effect=(w_plus - w_minus) / total,
        n={labels[0]: len(a), labels[1]: len(b)},
        note=note,
        adjusted=adjusted,
        **_typical_difference(diffs),
    )


def _gap_in_shares(a: list[float], b: list[float]) -> dict:
    return {
        "difference": 100 * float(np.mean(a) - np.mean(b)),
        "unit": PERCENTAGE_POINTS,
    }


def _shares_interval(yes: tuple[int, int], people: tuple[int, int]) -> dict:
    """The difference between two groups' shares with Newcombe's hybrid score interval,
    built from each share's Wilson interval."""
    p, q = (y / n for y, n in zip(yes, people, strict=True))
    (l1, u1), (l2, u2) = (
        sps.binomtest(y, n).proportion_ci(0.95, "wilson")
        for y, n in zip(yes, people, strict=True)
    )
    low, high = math.hypot(p - l1, u2 - q), math.hypot(u1 - p, q - l2)
    return {
        "difference": 100 * (p - q),
        "ci": (100 * (p - q - low), 100 * (p - q + high)),
        "unit": PERCENTAGE_POINTS,
    }


def fisher_2x2(
    table: list[list[int]], cells: dict[str, int], note: str = ""
) -> TestResult:
    """Fisher's exact test on a 2x2 count table (e.g. pass/fail x condition)."""
    odds, p = sps.fisher_exact(table, alternative="two-sided")
    yes, people = zip(*((row[0], sum(row)) for row in table), strict=True)
    return TestResult(
        **_shares_interval(yes, people),
        test="Fisher's exact (two-sided)",
        statistic=float("nan"),
        p=float(p),
        effect_name=ODDS_RATIO,
        effect=float(odds),
        n=cells,
        note=note,
    )


def paired_proportion_ci(only_a: int, only_b: int, pairs: int) -> tuple[float, float]:
    """
    95% interval for the difference between two paired proportions: Wald with the
    Bonett-Price adjustment, one pseudo-pair on each side. Same formula as
    ``Wald_CI_BonettPrice_paired_2x2`` in the R package contingencytables.
    """
    a, b, n = (only_a + 1) / (pairs + 2), (only_b + 1) / (pairs + 2), pairs + 2
    margin = sps.norm.ppf(0.975) * math.sqrt((a + b - (a - b) ** 2) / n)
    return max(-1.0, a - b - margin), min(1.0, a - b + margin)


def paired_pass_rates(
    a: list[float], b: list[float], labels: tuple[str, str], single: bool
) -> TestResult:
    """
    Shares of the same people in two conditions, such as pass rates: the exact sign test
    on the people whose shares differ. With a ``single`` result per person and condition
    this is the McNemar exact conditional test (Fagerland et al. 2013,
    doi 10.1186/1471-2288-13-91).
    """
    more_a = sum(d > 0 for d in _differences(a, b))
    more_b = sum(d < 0 for d in _differences(a, b))
    changed = more_a + more_b
    interval = paired_proportion_ci(more_a, more_b, len(a)) if single else None
    return TestResult(
        test="McNemar's test (exact, two-sided)"
        if single
        else "Sign test (exact, two-sided)",
        statistic=float(more_a),
        p=float(sps.binomtest(more_a, changed).pvalue) if changed else 1.0,
        effect_name="difference in shares",
        effect=float(np.mean(a) - np.mean(b)),
        n={labels[0]: len(a), labels[1]: len(b)},
        note=f"{changed} of {len(a)} {_people(len(a))} differed between conditions: "
        f"{more_a} higher in {labels[0]}, {more_b} in {labels[1]}",
        **_gap_in_shares(a, b),
        ci=interval and (100 * interval[0], 100 * interval[1]),
    )


#: Up to this many people every order of the values is counted for the p-value.
_EVERY_ORDER = 8


def spearman_interval(rho: float, n: int) -> tuple[float, float] | None:
    """Bonett and Wright's 95% interval (Psychometrika, 2000), on Fisher's z scale."""
    if n < 4 or abs(rho) > 1 - 1e-9:
        return None
    half = sps.norm.ppf(0.975) * math.sqrt((1 + rho**2 / 2) / (n - 3))
    return math.tanh(math.atanh(rho) - half), math.tanh(math.atanh(rho) + half)


def _orders_as_extreme(a: list[float], b: list[float]) -> float:
    """The share of all orders of ``b`` whose ranks go with ``a``'s at least as much."""
    x, y = (sps.rankdata(values) for values in (a, b))
    x, y = x - x.mean(), y - y.mean()
    sums = np.abs(np.array(list(permutations(y))) @ x)
    return float(np.mean(sums >= abs(x @ y) - 1e-9))


def spearman(
    a: list[float],
    b: list[float],
    label: str,
    about: str = "",
) -> TestResult:
    """Spearman's rank correlation: whether two measures of the same people rise and
    fall together. ``about`` says what the second one is."""
    if len(set(a)) < 2 or len(set(b)) < 2:
        return TestResult(
            test="Spearman rank correlation",
            statistic=float("nan"),
            p=float("nan"),
            effect_name="rho",
            effect=float("nan"),
            n={label: len(a)},
            note="undefined - one input is constant",
        )
    res = sps.spearmanr(a, b)
    rho, few = float(res.statistic), len(a) <= _EVERY_ORDER
    return TestResult(
        test=f"Spearman rank correlation{' (exact)' if few else ''}",
        statistic=rho,
        p=_orders_as_extreme(a, b) if few else float(res.pvalue),
        effect_name="rho",
        effect=rho,
        n={label: len(a)},
        ci=spearman_interval(rho, len(a)),
        about=about,
        whose=f"{len(a)} people" if about else "",
    )


def median_interval(values: list[float]) -> tuple[float, float] | None:
    """
    The distribution-free 95% interval for a median: the pair of ordered values, equally
    far from both ends, that covers it with at least 95% probability. None below six
    values, where even the smallest and largest do not.
    """
    ordered = sorted(values)
    rank = int(sps.binom.ppf(0.025, len(ordered), 0.5))
    if rank < 1:
        return None
    return ordered[rank - 1], ordered[-rank]


def describe_people(values: list[float], unit: str = "") -> str:
    """One group in a sentence, for a study that compares nothing."""
    known = [float(v) for v in values if not math.isnan(v)]
    if not known:
        return "No values were recorded."
    median = f"{np.median(known):.4g} {unit}".strip()
    text = f"Median {median} over {len(known)} {_people(len(known))}"
    if interval := median_interval(known):
        return f"{text}, 95% interval {interval[0]:.4g} to {interval[1]:.4g}."
    return (
        f"{text}, from {min(known):.4g} to {max(known):.4g}. "
        "A 95% interval for a median needs at least six people."
    )


def describe_passes(passed: int, people: int) -> str:
    """The exact 95% interval for a share of people."""
    low, high = sps.binomtest(passed, people).proportion_ci(0.95, "exact")
    return f"The exact 95% interval is {low:.0%} to {high:.0%}."


def _people(n: int) -> str:
    return "person" if n == 1 else "people"


@dataclass(frozen=True)
class Compared:
    """The values one test compares, with the number of people it leaves out."""

    paired: bool
    a: list[float]
    b: list[float]
    ids: list[str]
    left_out: int

    @property
    def note(self) -> str:
        """Who is not in the test, or nothing when everyone is."""
        if not self.left_out:
            return ""
        who = f"{self.left_out} {_people(self.left_out)}"
        left = f"{who} {'is' if self.left_out == 1 else 'are'} not in this test: "
        return left + (
            "they have a value in only one condition"
            if self.paired
            else "they have a value in both conditions, and the groups must be "
            "independent"
        )

    def refusal(self, labels: tuple[str, str]) -> str:
        """Why there are too few people to test."""
        if self.paired:
            text = (
                "No test: it needs at least two people with a value in both "
                f"conditions, and there {'is' if len(self.ids) == 1 else 'are'} "
                f"{len(self.ids)}."
            )
        else:
            text = (
                "No test: it needs people with a value in each condition "
                f"({labels[0]} n={len(self.a)}, {labels[1]} n={len(self.b)})."
            )
        return f"{text} {self.note}." if self.note else text


def split_people(
    values: dict[tuple[str, str], float],
    conditions: tuple[str, str],
    paired: bool | None = None,
) -> Compared:
    """
    Whose values a test compares, from one value per person and condition. A paired
    test uses people with both conditions, an independent one people with only one, so
    nobody counts on both sides. ``paired`` is the design; None reads it off the data.
    """
    a, b = ({p for p, c in values if c == name} for name in conditions)
    both = a & b
    if paired is None:
        paired = len(both) >= 2
    groups = (both, both) if paired else (a - both, b - both)
    first, second = (
        [values[(p, c)] for p in sorted(group)]
        for group, c in zip(groups, conditions, strict=True)
    )
    return Compared(
        paired=paired,
        a=first,
        b=second,
        ids=sorted(both) if paired else [],
        left_out=len((a | b) - both) if paired else len(both),
    )


def compare_people(
    values: dict[tuple[str, str], float],
    conditions: tuple[str, ...],
    paired: bool | None = None,
    first: dict[str, str] | None = None,
) -> tuple[TestResult | None, str]:
    """
    The rank test for the conditions with its sentence, or None and the reason.
    ``first`` maps people to the condition they met first, for the order-adjusted
    result of two conditions.
    """
    if len(conditions) > 2:
        return compare_several(
            values,
            conditions,
            paired,
            lambda pair, same: compare_people(values, pair, same)[0],
        )
    people = split_people(values, conditions, paired)
    if min(len(people.a), len(people.b)) < (2 if people.paired else 1):
        return None, people.refusal(conditions)
    if people.paired:
        order = None if first is None else [first.get(p) for p in people.ids]
        test = wilcoxon_paired(people.a, people.b, conditions, order)
    else:
        test = mann_whitney(people.a, people.b, conditions)
    test = with_note(test, people.note)
    return test, test.line()


def with_note(test: TestResult, note: str) -> TestResult:
    """The same result with one more remark."""
    return replace(test, note="; ".join(n for n in (test.note, note) if n))


def in_unit(test: TestResult, unit: str) -> TestResult:
    """The same result with what its differences are measured in."""
    pairs = tuple(in_unit(pair, unit) for pair in test.pairs)
    return replace(test, unit=test.unit or unit, pairs=pairs)


def holm(p_values: list[float]) -> list[float]:
    """The p-values adjusted for being several (Holm's step-down procedure)."""
    adjusted, highest = [0.0] * len(p_values), 0.0
    for done, i in enumerate(sorted(range(len(p_values)), key=p_values.__getitem__)):
        highest = max(highest, min(1.0, (len(p_values) - done) * p_values[i]))
        adjusted[i] = highest
    return adjusted


def friedman(
    table: list[list[float]], labels: tuple[str, ...], shares: bool = False
) -> TestResult:
    """
    Friedman's test on one row per person and one column per condition, with Kendall's
    W. The p-value comes from the F distribution, as an analysis of variance of the
    ranks gives it and ``friedmanTest(dist = "FDist")`` in the R package PMCMRplus. For
    ``shares``, one of two answers per person and condition, it is Cochran's Q test.
    """
    people, k = len(table), len(labels)
    ranks = sps.rankdata(np.asarray(table, float), axis=1)
    middle = (k + 1) / 2
    total = float(np.sum((ranks - middle) ** 2))
    between = people * float(np.sum((ranks.mean(axis=0) - middle) ** 2))
    w = between / total if total else 0.0
    q, error = people * (k - 1) * w, total - between
    if not total:
        p = 1.0
    elif shares:
        p = float(sps.chi2.sf(q, k - 1))
    elif error <= 1e-9 * total:  # everyone has the conditions in the same order
        p = math.factorial(k) ** float(1 - people)
    else:
        p = float(
            sps.f.sf(between * (people - 1) / error, k - 1, (k - 1) * (people - 1))
        )
    return TestResult(
        test="Cochran's Q test" if shares else "Friedman test (F approximation)",
        statistic=q,
        p=p,
        effect_name="Kendall's W",
        effect=w,
        n=dict.fromkeys(labels, people),
    )


def kruskal(
    groups: list[list[float]], labels: tuple[str, ...], shares: bool = False
) -> TestResult:
    """
    The Kruskal-Wallis test of separate groups, with epsilon squared. For ``shares``,
    one of two answers per person, it is the N - 1 chi-squared test.
    """
    everyone = [value for group in groups for value in group]
    same = len(set(everyone)) == 1
    h, p = (0.0, 1.0) if same else sps.kruskal(*groups)
    return TestResult(
        test="Chi-squared test of the shares (N - 1)"
        if shares
        else "Kruskal-Wallis test",
        statistic=float(h),
        p=float(p),
        effect_name="epsilon squared",
        effect=float(h) / (len(everyone) - 1),
        n={label: len(group) for label, group in zip(labels, groups, strict=True)},
    )


def _too_few(people: int) -> str:
    return (
        "No test: it needs at least two people with a value in every condition, and "
        f"there {'is' if people == 1 else 'are'} {people}."
    )


def _without(people: int, why: str) -> str:
    return f"{people} {_people(people)} left out who {why}"


def compare_several(
    values: dict[tuple[str, str], float],
    conditions: tuple[str, ...],
    paired: bool | None,
    compare_pair: Callable[[tuple[str, str], bool], TestResult | None],
    shares: bool = False,
) -> tuple[TestResult | None, str]:
    """
    Three or more conditions: one test of all of them, then every pair with p-values
    adjusted by Holm's method. The overall test uses people with a value in every
    condition or, for separate groups, in only one.
    """
    met: dict[str, list[str]] = {}
    for person, condition in values:
        if condition in conditions:
            met.setdefault(person, []).append(condition)
    complete = sorted(p for p, seen in met.items() if len(seen) == len(conditions))
    if paired is None:
        paired = len(complete) >= 2
    if paired:
        if len(complete) < 2:
            return None, _too_few(len(complete))
        test = friedman(
            [[values[(p, c)] for c in conditions] for p in complete], conditions, shares
        )
        without, why = len(met) - len(complete), "have no value in some condition"
    else:
        alone = {p: seen[0] for p, seen in met.items() if len(seen) == 1}
        groups = [
            [values[(p, c)] for p, own in alone.items() if own == c] for c in conditions
        ]
        if not all(groups):
            counts = zip(conditions, groups, strict=True)
            return None, (
                "No test: it needs people with a value in each condition ("
                + ", ".join(f"{c} n={len(group)}" for c, group in counts)
                + ")."
            )
        values = {(p, c): values[(p, c)] for p, c in alone.items()}
        test = kruskal(groups, conditions, shares)
        without, why = len(met) - len(alone), "have values in several conditions"
    if without:
        test = with_note(test, _without(without, why))
    test = _with_pairs(
        test,
        [
            found
            for pair in combinations(conditions, 2)
            if (found := compare_pair(pair, paired))
        ],
    )
    return test, test.line()


def _with_pairs(test: TestResult, pairs: list[TestResult]) -> TestResult:
    """The result with its comparisons, their p-values adjusted by Holm's method."""
    adjusted = holm([found.p for found in pairs])
    return replace(
        test,
        pairs=tuple(
            replace(found, p=p, p_unadjusted=found.p)
            for found, p in zip(pairs, adjusted, strict=True)
        ),
    )


def compare_factors(
    values: dict[tuple[str, str], float],
    factors: list[list[str]],
    compare: Callable[[list[float], list[float], tuple[str, str]], TestResult],
    main: str = "",
) -> tuple[TestResult | None, str]:
    """
    Two factors with two levels each, for the same people in all four combinations:
    whether the difference one factor makes depends on the other, which decides how the
    rest can be read, then each factor averaged over the other. Each is two numbers per
    person, so ``compare``, a test for two conditions, answers all three. The p-values
    are adjusted by Holm's method, except that of the ``main`` one of the ``ANSWERS``.
    """
    names = combined(factors)
    met = {p for p, c in values if c in names}
    people = sorted(p for p in met if all((p, c) in values for c in names))
    if len(people) < 2:
        return None, _too_few(len(people))
    first, second = map(tuple, factors)
    cell = {
        levels: np.array([values[(p, c)] for p in people])
        for levels, c in zip(product(first, second), names, strict=True)
    }
    (a, b), (x, y) = first, second
    under = [compare(cell[a, level], cell[b, level], first) for level in second]
    pairs = [
        replace(
            compare(cell[a, x] - cell[b, x], cell[a, y] - cell[b, y], second),
            between=first,
            each=tuple(test.difference for test in under),
            each_ci=tuple(test.ci for test in under),
        ),
        compare((cell[a, x] + cell[a, y]) / 2, (cell[b, x] + cell[b, y]) / 2, first),
        compare((cell[a, x] + cell[b, x]) / 2, (cell[a, y] + cell[b, y]) / 2, second),
    ]
    whose = f"{len(people)} in all four conditions"
    return _three_answers(
        [replace(pair, whose=whose) for pair in pairs],
        dict.fromkeys(names, len(people)),
        f"n={len(people)}",
        len(met) - len(people),
        main,
    )


def compare_groups(
    values: dict[tuple[str, str], float],
    factors: list[list[str]],
    compare: Callable[[list[float], list[float], tuple[str, str]], TestResult],
    apart: Callable[..., TestResult] = mann_whitney,
    main: str = "",
) -> tuple[TestResult | None, str]:
    """
    Two factors with two levels each, where each person has one level of the second:
    whether the difference the first factor makes depends on the group, that difference
    over everyone, and the groups' averages. ``compare``, a test for two conditions of
    the same people, answers the second, and ``apart``, one for separate groups, the
    others. The p-values are adjusted as in ``compare_factors``.
    """
    first, second = map(tuple, factors)
    own = {level: combined([first, [level]]) for level in second}
    met: dict[str, set[str]] = {}
    for person, condition in values:
        if condition in combined(factors):
            met.setdefault(person, set()).add(condition)
    x, y = (
        np.array(
            [
                [values[(p, c)] for c in own[level]]
                for p in sorted(met)
                if met[p] == {*own[level]}
            ]
        ).reshape(-1, 2)
        for level in second
    )
    sizes = f"{second[0]} n={len(x)}, {second[1]} n={len(y)}"
    if not (len(x) and len(y)):
        return None, (
            "No test: it needs people from both groups with a value for "
            f"{first[0]} and {first[1]} ({sizes})."
        )
    both = np.concatenate([x, y])
    # Half a rounded sum ties where the sums do, which an average may not.
    averages = [[s / 2 for s in _differences(g[:, 0], -g[:, 1])] for g in (x, y)]
    under = [compare(*group.T, first) for group in (x, y)]
    pairs = [
        replace(
            apart(_differences(*x.T), _differences(*y.T), second),
            between=first,
            each=tuple(test.difference for test in under),
            each_ci=tuple(test.ci for test in under),
        ),
        compare(both[:, 0], both[:, 1], first),
        apart(*averages, second),
    ]
    n = {
        c: len(group)
        for level, group in zip(second, (x, y), strict=True)
        for c in own[level]
    }
    people = ", ".join(
        f"{len(group)} in {level}" for level, group in zip(second, (x, y), strict=True)
    )
    pairs = [replace(pair, whose=people) for pair in pairs]
    return _three_answers(pairs, n, sizes, len(met) - len(both), main)


def _three_answers(
    pairs: list[TestResult], n: dict[str, int], whose: str, without: int, main: str
) -> tuple[TestResult, str]:
    """The ``ANSWERS`` of a study with two factors, which has no overall test. The main
    one comes first and is not adjusted for the others."""
    test = TestResult(
        test="",
        statistic=math.nan,
        p=math.nan,
        effect_name="",
        effect=math.nan,
        n=n,
        whose=whose,
    )
    if without:
        test = with_note(test, _without(without, "have no value in some condition"))
    first = [pairs.pop(ANSWERS.index(main))] if main else []
    test = _with_pairs(test, pairs)
    pairs = [*first, *test.pairs]
    # A factor is averaged over the other one, which hides that it depends on it.
    depends = next(pair for pair in pairs if pair.between)
    if depends.p < CLEAR:
        levels = {depends.between: tuple(depends.n), tuple(depends.n): depends.between}
        pairs = [
            pair
            if pair.between
            else with_note(
                pair,
                "on average over {} and {}, which differ in this".format(
                    *levels[tuple(pair.n)]
                ),
            )
            for pair in pairs
        ]
    test = replace(test, pairs=tuple(pairs))
    return test, test.line()
