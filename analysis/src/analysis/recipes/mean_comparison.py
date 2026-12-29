"""Fixed normal-theory two-arm analysis with optional pre-treatment ANCOVA."""

import math
import warnings
from types import SimpleNamespace

import numpy as np
import pandas as pd
from protocol.design_card import TIME_FIELD, measure_name
from scipy import stats

from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.outcomes import outcome_unit, participant_outcomes
from analysis.recipes._common import (
    CLEAR_METHODS,
    ORDER_METHODS,
    first_conditions,
    without_passing_run,
)
from analysis.stats import (
    CLEAR,
    SMALL_N,
    OrderAdjusted,
    difference_text,
    finding_text,
    order_adjusted,
    p_text,
    split_people,
)

MS_PER_MINUTE = 60_000
CI_LEVEL = 0.95
METHODS = (
    "Two-sided paired t-test for a within-subjects design, otherwise a "
    "pooled-variance two-sample t-test. A declared pre-task covariate uses OLS ANCOVA "
    "with condition and covariate; no interactions. Each interval comes from the same "
    "model as its test. The difference is the first condition minus the second. On the "
    "log scale, means are geometric means and the difference is a ratio. Times are in "
    "minutes. The tests assume independent participants and roughly normal "
    "differences (paired) or outcomes with equal spread in both conditions (two "
    "samples). No check of these assumptions is run. Incomplete data are not imputed."
    f"{CLEAR_METHODS}"
)


def _ancova(values: dict, covariates: dict, a: str, b: str) -> SimpleNamespace | None:
    """The covariate-adjusted ``a`` minus ``b`` difference, or None if undetermined."""
    keys = sorted(k for k in values if k[0] in covariates and k[1] in {a, b})
    if len({p for p, _ in keys}) != len(keys):
        raise ValueError("ANCOVA requires independent participants in the two arms")
    x = np.array([[1, int(c == a), covariates[p]] for p, c in keys], dtype=float)
    y = np.array([values[k] for k in keys])
    df = len(keys) - 3
    if df <= 0 or np.linalg.matrix_rank(x) < 3:
        return None
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    residual = y - x @ beta
    se = math.sqrt(float(residual @ residual / df * np.linalg.inv(x.T @ x)[1, 1]))
    if not se:
        return None
    statistic = float(beta[1] / se)
    margin = float(stats.t.ppf((1 + CI_LEVEL) / 2, df)) * se
    return SimpleNamespace(
        test="ancova",
        statistic=statistic,
        p=float(2 * stats.t.sf(abs(statistic), df)),
        df=df,
        a=[values[k] for k in keys if k[1] == a],
        b=[values[k] for k in keys if k[1] == b],
        difference=float(beta[1]),
        ci=(float(beta[1]) - margin, float(beta[1]) + margin),
        n=len(keys),
        order=None,
    )


def _t_test(a: list[float], b: list[float], paired: bool) -> SimpleNamespace | None:
    if min(len(a), len(b)) < 2:
        return None
    with warnings.catch_warnings():
        # Identical values give an infinite or undefined t, which the text states.
        warnings.simplefilter("ignore", RuntimeWarning)
        res = stats.ttest_rel(a, b) if paired else stats.ttest_ind(a, b, equal_var=True)
        interval = res.confidence_interval(CI_LEVEL)
    return SimpleNamespace(
        test="paired-t" if paired else "two-sample-t",
        statistic=float(res.statistic),
        p=float(res.pvalue),
        df=int(res.df),
        a=a,
        b=b,
        difference=float(np.mean(a) - np.mean(b)),
        ci=(float(interval.low), float(interval.high)),
        n=len(a) if paired else len(a) + len(b),
        order=None,
    )


def _compare(dataset: Dataset, proto: dict, measure: dict, field: str):
    """The planned test for one field, or the counts that made it impossible."""
    a, b = proto["conditions"]
    scale = measure.get("analysisScale", "raw")
    values = participant_outcomes(
        dataset.analysis_rows, proto, field, measure["instrument"], scale
    )
    if field.endswith("Ms"):  # recorded in milliseconds, read in minutes
        values = {
            k: v - math.log(MS_PER_MINUTE) if scale == "log" else v / MS_PER_MINUTE
            for k, v in values.items()
        }
    found = {c: sum(k[1] == c for k in values) for c in (a, b)}
    if proto["participants"]["design"] == "within-subjects":
        ids = sorted({p for p, _ in values if (p, a) in values and (p, b) in values})
        aa, bb = ([values[(p, c)] for p in ids] for c in (a, b))
        result = _t_test(aa, bb, paired=True)
        if result:
            first = first_conditions(dataset, (a, b))
            result.order = order_adjusted(
                aa, bb, [first.get(p) for p in ids], (a, b), parametric=True
            )
        return result, found
    people = split_people(values, (a, b), paired=False)
    both = {p for p, c in values if c == a} & {p for p, c in values if c == b}
    values = {k: v for k, v in values.items() if k[0] not in both}
    found = {c: sum(k[1] == c for k in values) for c in (a, b)}
    if covariate := proto.get("covariate"):
        pre = participant_outcomes(
            dataset.analysis_rows, proto, covariate["field"], covariate["instrument"]
        )
        covariates: dict = {}
        for (pid, _), value in pre.items():
            covariates.setdefault(pid, value)
        found = {c: sum(p in covariates and k == c for p, k in values) for c in (a, b)}
        result = _ancova(values, covariates, a, b)
        if result:
            result.note = people.note
        return result, found
    result = _t_test(people.a, people.b, paired=False)
    if result:
        result.note = people.note
    return result, found


def _record(measure: dict, field: str, result, conditions: list[str]) -> dict:
    log = measure.get("analysisScale", "raw") == "log"
    a, b = conditions
    centre = (lambda v: math.exp(np.mean(v))) if log else (lambda v: float(np.mean(v)))
    order: OrderAdjusted | None = result.order
    return {
        "measureId": measure["id"],
        "field": field,
        "test": result.test,
        "statistic": result.statistic,
        "p_value": result.p,
        "n": result.n,
        "df": result.df,
        "unit": outcome_unit(field) or "",
        "scale": "log" if log else "raw",
        "condition_a": a,
        "condition_b": b,
        "n_a": len(result.a),
        "n_b": len(result.b),
        "mean_a": centre(result.a),
        "mean_b": centre(result.b),
        "difference": result.difference,
        "ci_low": result.ci[0],
        "ci_high": result.ci[1],
        "ci_level": CI_LEVEL,
        "effect_name": "ratio of geometric means" if log else "mean difference",
        "effect": math.exp(result.difference) if log else result.difference,
        "finding": finding_text(
            (a, b),
            result.difference,
            result.ci,
            outcome_unit(field) or "",
            higher=int(result.difference < 0),
            clear=result.p < CLEAR,
            ratio=log,
        ),
        "people": f"{result.n} in both conditions"
        if result.test == "paired-t"
        else f"{len(result.a)} in {a}, {len(result.b)} in {b}",
        **(
            {
                "ratio": math.exp(result.difference),
                "ratio_ci_low": math.exp(result.ci[0]),
                "ratio_ci_high": math.exp(result.ci[1]),
            }
            if log
            else {}
        ),
        **(order.row() if order else {}),
    }


NAMES = {
    "paired-t": "Paired t-test",
    "two-sample-t": "Two-sample t-test",
    "ancova": "ANCOVA, adjusted for the pre-task covariate",
}


def _sentence(name: str, row: dict, result) -> str:
    log, unit = row["scale"] == "log", row["unit"]
    a, b = row["condition_a"], row["condition_b"]
    kind = f"{a} over {b}, ratio" if log else f"{a} minus {b}:"
    p = (
        "p undefined because the values do not vary"
        if math.isnan(row["p_value"])
        else p_text(row["p_value"])
    )
    n = (
        f"n={row['n']} pairs"
        if result.test == "paired-t"
        else f"{a} n={row['n_a']}, {b} n={row['n_b']}"
    )
    means = "geometric means" if log else "means"
    shown = difference_text(result.difference, result.ci, unit, ratio=log)
    text = (
        f"{name}: {row['finding']}. {kind} {shown}. "
        f"{means.capitalize()}{f' in {unit}' if unit else ''}: "
        f"{a} {row['mean_a']:.4g}, {b} {row['mean_b']:.4g}. "
        f"{NAMES[result.test]}, t({result.df})={row['statistic']:.3g}, "
        f"{p} ({n})."
    )
    if min(row["n_a"], row["n_b"]) < SMALL_N:
        text += " Small sample: the estimate is imprecise."
    if result.order:
        text += f" {result.order.line(unit, ratio=log)}"
    if note := getattr(result, "note", ""):
        text += f" {note[0].upper()}{note[1:]}."
    return text


@recipe(
    id="mean-comparison", answers=["RQ-P1"], title="Mean comparison (t-test or ANCOVA)"
)
def run(dataset: Dataset) -> RecipeResult:
    proto = dataset.meta.get("protocol", {})
    conditions = proto.get("conditions", [])
    measures = [
        m
        for m in proto.get("measures", [])
        if isinstance(m, dict) and m["analysisRecipe"] == "mean-comparison"
    ]
    if not measures or len(conditions) != 2:
        return RecipeResult(summary="No declared typed two-arm mean comparison.")
    paired = proto["participants"]["design"] == "within-subjects"
    adjusted = bool(proto.get("covariate")) and not paired
    tests, sentences = [], []
    for measure in measures:
        for field in measure["fields"]:
            result, found = _compare(dataset, proto, measure, field)
            name = measure_name(measure)
            if len(measure["fields"]) > 1:
                name += f" ({field})"
            if result is None:
                people = ", ".join(f"{c} n={n}" for c, n in found.items())
                which = (
                    " in both conditions"
                    if paired
                    else " and a pre-task value, or those do not vary"
                    if adjusted
                    else ""
                )
                sentences.append(
                    f"{name}: no test, there are too few people with a value{which} "
                    f"({people})."
                )
            else:
                row = _record(measure, field, result, conditions)
                tests.append(row)
                sentences.append(_sentence(name, row, result))
                if adjusted:
                    sentences[-1] += (
                        " People without a pre-task value are not in this test."
                    )
            if field == TIME_FIELD:
                sentences.append(without_passing_run(dataset, paired=paired))
    ordered = any("order_adjusted_test" in row for row in tests)
    return RecipeResult(
        tables={"tests": pd.DataFrame(tests)},
        summary="\n\n".join(sentences),
        methods=METHODS + (ORDER_METHODS if ordered else ""),
    )
