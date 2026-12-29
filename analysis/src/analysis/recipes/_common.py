"""Shared recipe plumbing: graceful degradation to descriptives."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from protocol.assignment import combined, main_answer, one_level_each
from protocol.questionnaires import questions_of, score_range

from analysis import figures, stats
from analysis.core import RecipeResult
from analysis.dataset import Dataset
from analysis.outcomes import outcome_unit, session_value

RANK_METHODS = (
    "Conditions are compared with the two-sided Wilcoxon signed-rank test (rank- "
    "biserial correlation, zero differences left out) for the same people or the "
    "Mann-Whitney U test (Cliff's delta) for separate groups. Small samples use exact "
    "tests, with ties too; larger ones the asymptotic approximation with tie "
    "correction."
)
DIFFERENCE_METHODS = (
    " The difference is given in the measure's own unit: the Hodges-Lehmann estimate, "
    "which is the median of the averages of every two people's differences (same "
    "people) or of the differences between everyone in one group and everyone in the "
    "other. Its 95% interval takes the same values as far from both ends as the test "
    "needs to reject, and stands for one comparison each, not adjusted for several. "
    "It counts people without a difference, whom the signed-rank test leaves out, so "
    "the two can disagree close to the cut-off. It needs six people, or two groups of "
    "four."
)
CLEAR_METHODS = (
    " A difference is called clear when its p-value is below 0.05, after the "
    "correction for several comparisons if there is one."
)
UNIT_METHODS = (
    f"{DIFFERENCE_METHODS}{CLEAR_METHODS}"
    " Each session gives one value: the mean of what it recorded, or the first time to "
    "a passing test. A person's sessions in one condition are then averaged, so every "
    "person counts once per condition. The tables with n per condition count people. A "
    "study where the same people work in both conditions gets the paired test and uses "
    "only people with both values; a study with separate groups leaves out anyone "
    "recorded in both. Data without a protocol are paired when at least two people "
    "have both. A study with one condition gets no test: the median comes with a "
    "distribution-free 95% interval from the ordered values, a pass rate with the "
    "exact binomial one."
)
ONE_CONDITION_METHODS = (
    " Each session gives one value, and a person's sessions are averaged, so every "
    "person counts once. The study has one condition, so nothing is compared and no "
    "test is run: the median comes with a distribution-free 95% interval from the "
    "ordered values, a share with the exact binomial one."
)
VERDICT_METHODS = (
    "The unit is one result per person and condition. A session passed when every test "
    "passed in its last test run; a run that ran no tests has no result. Same people "
    "in both conditions: McNemar's exact test, two-sided, on the people who passed in "
    "only one. It keeps the false positive rate at or below the chosen level and is "
    "conservative (Fagerland et al. 2013, doi 10.1186/1471-2288-13-91). The effect is "
    "the difference in pass rates with a 95% Wald interval, Bonett-Price adjusted, as "
    "in the R package contingencytables. The interval and the test are different "
    "methods and can disagree close to the cut-off. This test is not adjusted for "
    "session order. Separate groups: Fisher's exact test on people, two-sided, with "
    "the odds ratio and the difference in pass rates with Newcombe's hybrid score "
    "interval. With several sessions per person and condition the value is each "
    "person's share of passed sessions, compared with the exact sign test (same "
    f"people) or the Mann-Whitney U test (separate groups).{CLEAR_METHODS}"
)
ORDER_METHODS = (
    " Order-adjusted difference, reported beside the planned paired test: each "
    "participant's value under the condition met first minus the value under the "
    "condition met second; half the gap between the two order groups' means, with "
    "the named test comparing the groups. Order is the stored block index or, "
    "without one, the session start times. This removes an order effect that is "
    "the same in both groups, and a task effect when each position always has the "
    "same task. It does not remove carryover."
)


SEVERAL_METHODS = (
    " Three or more conditions: one test asks whether any of them differ, Friedman's "
    "for the same people (p from the F distribution, as an analysis of variance of "
    "the ranks gives it, with Kendall's W) or Kruskal-Wallis for separate groups "
    "(with epsilon squared). Shares of a question with two answers get Cochran's Q or "
    "the N - 1 chi-squared test. Then every pair of conditions is compared with the "
    "test for two, and its p-value is adjusted for the number of pairs with Holm's "
    "method. The overall test for the same people uses those with a value in every "
    "condition, each pair those with a value in both."
)
FACTORS_METHODS = (
    " Two factors with two levels each: every person counts once per question. For "
    "each factor, a person's values are averaged over the other factor and its two "
    "levels compared. For the interaction, the person's difference between the levels "
    "of one factor is taken at each level of the other, and these two differences are "
    "compared. All three use the test for two conditions of the same people. If the "
    "protocol names the one the conclusion rests on, it is tested as it is, and the "
    "p-values of the other two are adjusted with Holm's method; otherwise those of all "
    "three are (Cramer et al. 2016, doi 10.3758/s13423-015-0913-5). The intervals are "
    "not adjusted. Where each person has only one level of the second "
    "factor, that factor and the interaction compare two groups of people with the "
    "Mann-Whitney U test. Only people with a value in every condition they were to "
    "work under count. An interaction in which one difference is only smaller than the "
    "other can come from the scale the outcome is measured on."
)
#: What the methods of several recipes have in common; the report says it once.
SHARED_METHODS = (UNIT_METHODS, ORDER_METHODS, SEVERAL_METHODS, FACTORS_METHODS)


def one_condition(dataset: Dataset) -> bool:
    """Whether the protocol declares a single condition, so nothing is compared."""
    return len((dataset.meta.get("protocol") or {}).get("conditions") or []) == 1


def _study_conditions(dataset: Dataset) -> list[str]:
    """The protocol's declared conditions, or those in the data without one."""
    protocol = dataset.meta.get("protocol") or {}
    return list(protocol.get("conditions") or dataset.conditions)


def compared_conditions(df: pd.DataFrame, dataset: Dataset) -> tuple[str, ...]:
    """The conditions to compare, in the protocol's order; none until each has data."""
    study = _study_conditions(dataset)
    present = [c for c in dataset.conditions if (df["condition"] == c).any()]
    declared = [c for c in study if c in present]
    # Sessions keep the name their condition had, so after a rename the data's own
    # conditions are the ones to compare.
    names = declared if len(declared) == len(study) else present
    return tuple(names) if len(study) == len(names) >= 2 else ()


def _factor_test(dataset: Dataset, conditions: tuple[str, ...]) -> Callable | None:
    """The comparison of a study's two factors, from the values and a test for two
    conditions, when these conditions are their combinations."""
    protocol = dataset.meta.get("protocol") or {}
    factors = protocol.get("factors") or []
    if combined(factors) != list(conditions):
        return None
    split = one_level_each(protocol)
    compare = stats.compare_groups if split else stats.compare_factors
    return partial(compare, factors=factors, main=main_answer(protocol))


def nothing_to_compare(df: pd.DataFrame, dataset: Dataset) -> str:
    """Why there is no test when ``compared_conditions`` finds none."""
    missing = [
        c for c in _study_conditions(dataset) if not (df["condition"] == c).any()
    ]
    if missing:
        return f"No test: there is no data for {', '.join(missing)}."
    return "No test: there is only one condition with data."


def first_conditions(dataset: Dataset, conditions: tuple[str, str]) -> dict[str, str]:
    """
    The condition each participant met first, by stored block index if the rows carry
    one, otherwise by session start. Participants whose order is unknown are absent.
    """
    first = {}
    metrics = dataset.metrics
    for frame, column in (
        (metrics[metrics["level"] == "session"], "ts"),
        (dataset.session_spans, "start"),
        (dataset.events, "blockIndex"),
    ):
        if column not in frame:
            continue
        wide = (
            frame.groupby(["participantId", "condition"])[column]
            .min()
            .unstack()
            .reindex(columns=list(conditions))
            .dropna()
        )
        a, b = (wide[c] for c in conditions)
        first |= dict.fromkeys(wide.index[a < b], conditions[0])
        first |= dict.fromkeys(wide.index[b < a], conditions[1])
    return first


def without_passing_run(
    dataset: Dataset, timed: set[str] | None = None, paired: bool = False
) -> str:
    """
    How many sessions per condition have no time to a first passing test. Every summary
    that uses that time says so: people who never pass would otherwise vanish from it.
    ``timed`` names the sessions that have a time, when it isn't just the recorded one.
    """
    if timed is None:
        timed = {
            r["sessionId"]
            for r in dataset.analysis_rows
            if r.get("type") == "task_outcome"
            and pd.notna(
                pd.to_numeric(
                    (r.get("payload") or {}).get("firstGreenMs"), errors="coerce"
                )
            )
        }
    sessions: dict[str, set[str]] = {c: set() for c in _study_conditions(dataset)}
    for r in dataset.analysis_rows:
        sessions.setdefault(r["condition"], set()).add(r["sessionId"])
    tested = set(test_runs(dataset)["sessionId"])

    def counted(ids: set[str]) -> str:
        untested = len(ids - tested - timed)
        return f" ({untested} with no test result)" if untested else ""

    text = "Sessions with no passing run: " + ", ".join(
        f"{condition or 'no condition'} {len(ids - timed)} of {len(ids)}{counted(ids)}"
        for condition, ids in sessions.items()
    )
    if all(ids <= timed for ids in sessions.values()):
        return f"{text}."
    return (
        f"{text}. They have no time to compare, so they are not in this test"
        + (
            ". "
            if not paired
            else ", and neither is the same person's other session. "
            if len(sessions) == 2
            else ", and the test of all conditions leaves these people out. "
        )
        + "If one condition has more of them, the comparison can be biased."
    )


def test_rows(tests: list[tuple[dict, stats.TestResult | None, str]]) -> pd.DataFrame:
    """A row per comparison, or per measure without one, with what is known instead."""
    return pd.DataFrame(
        [
            {**named, **row}
            for named, test, sentence in tests
            for row in (
                test.rows() if test else [{"test": "", "finding": "", "note": sentence}]
            )
        ]
    )


def more_methods(*tests: stats.TestResult | None) -> str:
    """Methods text for what only some studies get: the order-adjusted result, and the
    comparison of several conditions."""
    ordered = any(t and t.adjusted for t in tests)
    several = any(t and t.pairs and t.test for t in tests)
    factors = any(t and t.pairs and not t.test for t in tests)
    return (
        ORDER_METHODS * ordered + SEVERAL_METHODS * several + FACTORS_METHODS * factors
    )


def paired_design(dataset: Dataset) -> bool | None:
    """Whether the same people work in both conditions, or None without a protocol."""
    participants = (dataset.meta.get("protocol") or {}).get("participants") or {}
    return {"within-subjects": True, "between-subjects": False}.get(
        participants.get("design")
    )


def per_hour(count: pd.Series, minutes: pd.Series) -> pd.Series:
    """Events per hour; undefined for a session without any duration."""
    return count / (minutes / 60).where(minutes > 0)


def _sessions(df: pd.DataFrame, value: str, field: str = "") -> pd.DataFrame:
    """One row per session, with one number."""
    keys = ["participantId", "condition", "sessionId"]
    if "ts" in df:
        df = df.sort_values("ts", kind="stable")
    recorded = df[value] if value in df else pd.Series(np.nan, index=df.index)
    data = df[keys].assign(**{value: pd.to_numeric(recorded, errors="coerce")})
    data = data[np.isfinite(data[value])]
    return (
        data.groupby(keys)[value]
        .agg(lambda recorded: session_value(field, recorded.tolist()))
        .reset_index()
    )


def person_values(
    df: pd.DataFrame, value: str, field: str = ""
) -> dict[tuple[str, str], float]:
    """
    ``{(participant, condition): value}`` by the same rule as
    ``outcomes.participant_outcomes``; ``field`` is the event field ``value`` holds.
    """
    sessions = _sessions(df, value, field)
    return sessions.groupby(["participantId", "condition"])[value].mean().to_dict()


def describe_cells(df: pd.DataFrame, value: str, field: str = "") -> pd.DataFrame:
    """
    Per-condition descriptives of the values a test uses, one per person: n, min,
    median, mean, max (always reported next to any test).
    """
    people = pd.DataFrame(
        [(c, v) for (_, c), v in person_values(df, value, field).items()],
        columns=["condition", value],
    )
    return (
        people.groupby("condition")[value]
        .agg(n="count", min="min", median="median", mean="mean", max="max")
        .reset_index()
    )


def compare_or_describe(
    df: pd.DataFrame,
    value: str,
    dataset: Dataset,
    field: str = "",
    paired: bool | None = None,
    unit: str | None = None,
) -> tuple[stats.TestResult | None, pd.DataFrame, str]:
    """
    Standard comparison of the conditions with honest degradation. ``paired`` overrides
    the study's design, and ``unit`` the one ``field`` is measured in.
    """
    cells = describe_cells(df, value, field)
    known = outcome_unit(field or value) or "" if unit is None else unit
    if one_condition(dataset):
        people = person_values(df, value, field).values()
        # A difference is in points, a score is not.
        unit = known if known != "points" else ""
        return None, cells, stats.describe_people(list(people), unit)
    conds = compared_conditions(df, dataset)
    if not conds:
        return None, cells, nothing_to_compare(df, dataset)
    if (by_factor := _factor_test(dataset, conds)) and paired is not False:
        values = person_values(df, value, field)
        test, sentence = by_factor(values, compare=stats.wilcoxon_paired)
    else:
        test, sentence = stats.compare_people(
            person_values(df, value, field),
            conds,
            paired=paired_design(dataset) if paired is None else paired,
            first=first_conditions(dataset, conds) if len(conds) == 2 else None,
        )
    if test:
        test = stats.in_unit(test, known)
        sentence = test.line()
    return test, cells, sentence


def ends_of(survey: dict, field: str) -> tuple[float, float] | None:
    """The lowest and the highest value an outcome can have, if they are known."""
    asked = {question["id"]: question for question in questions_of(survey["items"])}
    ident = field.rsplit(".", 1)[-1]
    if ident in asked and ".responses." in field:
        group = {"items": [ident]}
    elif ".scoreGroups." in field:
        group = next(row for row in survey["scales"] if row["id"] == ident)
    elif survey["scoring"] == "sus":
        return 0, 100
    else:
        rated = [i for i, q in asked.items() if "scale" in q and not q.get("attention")]
        group = {"items": rated, "rule": survey["scoring"]}
    ends = score_range(survey, group)
    # A result without a highest value has one that nobody reaches.
    return ends if ends and ends[1] - ends[0] <= 1000 else None


def draw_people(
    df: pd.DataFrame,
    value: str,
    dataset: Dataset,
    label: str,
    field: str = "",
    paired: bool | None = None,
    ends: tuple[float, float] | None = None,
) -> Figure | None:
    """The values a test uses, or nothing when there are none. Arguments as in
    ``compare_or_describe``; ``ends`` are the lowest and the highest possible value."""
    people = person_values(df, value, field)
    if not people:
        return None
    wide = pd.Series(people).unstack()
    present = [c for c in dataset.conditions if c in wide]
    declared = [c for c in _study_conditions(dataset) if c in present]
    names = declared if len(declared) == len(present) else present
    factors = (dataset.meta.get("protocol") or {}).get("factors") or []
    return figures.by_person(
        wide[names],
        label,
        joined=bool(paired_design(dataset) if paired is None else paired),
        factors=factors if combined(factors) == names else None,
        ends=ends,
    )


def compare_first_pass(dataset: Dataset, paired: bool) -> RecipeResult:
    """Time to the first passing test, for the same people or for separate groups."""
    value, field = "firstGreenMinutes", "task_outcome.firstGreenMs"
    df = dataset.of_type("task_outcome")
    if df.empty:
        return RecipeResult(summary="No task outcome was recorded.")
    recorded = df.get("firstGreenMs", np.nan)  # no column when nobody's tests passed
    df[value] = pd.to_numeric(recorded, errors="coerce") / 60_000
    test, cells, sentence = compare_or_describe(df, value, dataset, field, paired)
    tables = {"descriptives": cells}
    if test:
        tables["test"] = pd.DataFrame(test.rows())
    label = "Time to the first passing test (minutes)"
    figure = draw_people(df, value, dataset, label, field, paired)
    unfinished = without_passing_run(dataset, paired=paired)
    return RecipeResult(
        tables=tables,
        figures={"comparison": figure} if figure else {},
        summary=f"{sentence}\n\n{unfinished}",
        methods=(RANK_METHODS + UNIT_METHODS + more_methods(test)).strip(),
    )


def correlate_people(
    df: pd.DataFrame, x: str, y: str, label: str = "people", prefix: str = ""
) -> tuple[stats.TestResult | None, pd.DataFrame]:
    """
    Spearman's correlation over people, with the pairs it used. Each person's sessions
    that have both values are averaged first, because sessions of one person are not
    independent. No test with fewer than three people. ``prefix`` names the event the
    columns come from.
    """
    sessions = _sessions(df, x, prefix + x).merge(_sessions(df, y, prefix + y))
    pairs = sessions.dropna().groupby("participantId")[[x, y]].mean().reset_index()
    if len(pairs) < 3:
        return None, pairs
    return stats.spearman(pairs[x].tolist(), pairs[y].tolist(), label), pairs


@dataclass(frozen=True)
class PassRates:
    """Pass rates per condition, one result per person."""

    sessions: pd.DataFrame
    people: pd.DataFrame
    rates: pd.DataFrame
    test: stats.TestResult | None
    sentence: str


def _pass_test(
    people: pd.DataFrame,
    conds: tuple[str, ...],
    paired: bool | None,
    by_factor: Callable | None = None,
) -> tuple[stats.TestResult | None, str]:
    keys = list(zip(people["participantId"], people["condition"], strict=True))
    values = dict(zip(keys, people["passRate"], strict=True))
    if by_factor:
        # Several sessions can stand behind each level, so shares are compared.
        shares = {"compare": partial(stats.paired_pass_rates, single=False)}
        if by_factor.func is stats.compare_groups:
            shares["apart"] = partial(stats.mann_whitney, shares=True)
        return by_factor(values, **shares)
    single = bool((people["sessions"] == 1).all())
    if len(conds) > 2:
        return stats.compare_several(
            values,
            conds,
            paired,
            lambda pair, same: _pass_test(people, pair, same)[0],
            shares=single,
        )
    split = stats.split_people(values, conds, paired)
    if min(len(split.a), len(split.b)) < (2 if split.paired else 1):
        return None, split.refusal(conds)
    if split.paired:
        test = stats.paired_pass_rates(split.a, split.b, conds, single)
    elif single:
        test = stats.fisher_2x2(
            [[int(sum(v)), len(v) - int(sum(v))] for v in (split.a, split.b)],
            cells={conds[0]: len(split.a), conds[1]: len(split.b)},
        )
    else:
        test = stats.mann_whitney(split.a, split.b, conds, shares=True)
    if not single:
        test = stats.with_note(
            test,
            "some people have several sessions in a condition, so each person's share "
            "of them is compared",
        )
    test = stats.with_note(test, split.note)
    return test, test.line()


def test_runs(dataset: Dataset, column: str = "passed") -> pd.DataFrame:
    """
    The test runs with a result, in time order: ``column`` is a true/false verdict and
    the run ran at least one test.
    """
    runs = dataset.of_type("task_outcome").sort_values("ts", kind="stable")
    result = runs.get(column, pd.Series(index=runs.index, dtype=object))
    known = result.map(lambda v: isinstance(v, (bool, np.bool_))).astype(bool)
    if "total" in runs:
        known &= pd.to_numeric(runs["total"], errors="coerce") != 0
    return runs[known].assign(**{column: result[known].astype(bool)})


def _compare_shares(
    sessions: pd.DataFrame, column: str, dataset: Dataset
) -> tuple[pd.DataFrame, pd.DataFrame, str, stats.TestResult | None, str]:
    """
    One of two results per session: people, shares per condition in a table and in
    words, and the comparison with its sentence.
    """
    people = (
        sessions.groupby(["participantId", "condition"])[column]
        .agg(sessions="count", passRate="mean")
        .reset_index()
    )
    rates = (
        people.groupby("condition")
        .agg(
            people=("participantId", "count"),
            sessions=("sessions", "sum"),
            passRate=("passRate", "mean"),
        )
        .reset_index()
    )
    observed = "; ".join(
        f"{r.condition} {r.passRate:.0%} (n={r.people})" for r in rates.itertuples()
    )
    test, sentence = None, ""
    if conds := compared_conditions(sessions, dataset):
        test, sentence = _pass_test(
            people, conds, paired_design(dataset), _factor_test(dataset, conds)
        )
    elif not one_condition(dataset):
        sentence = nothing_to_compare(sessions, dataset)
    elif len(people) and (people["sessions"] == 1).all():
        sentence = stats.describe_passes(int(people["passRate"].sum()), len(people))
    return people, rates, observed, test, sentence


def compare_answers(
    df: pd.DataFrame, value: str, dataset: Dataset, field: str, answer: str
) -> tuple[stats.TestResult | None, pd.DataFrame, str]:
    """Compare how many people gave ``answer``, the one of two that counts 1."""
    _, _, observed, test, sentence = _compare_shares(df, value, dataset)
    text = f"Share of “{answer}”: {observed}. {sentence}".strip()
    return test, describe_cells(df, value, field), text


def compare_pass_rates(dataset: Dataset, column: str = "passed") -> PassRates:
    """Compare how many people passed, following the study's design."""
    sessions = test_runs(dataset, column).groupby("sessionId").tail(1)
    people, rates, observed, test, sentence = _compare_shares(sessions, column, dataset)
    text = f"Pass rate over people: {observed}." if observed else "No test results."
    everyone = {r["sessionId"]: r["condition"] for r in dataset.analysis_rows}
    missing = [c for s, c in everyone.items() if s not in set(sessions["sessionId"])]
    if missing:
        counts = ", ".join(
            f"{c or 'no condition'} {missing.count(c)}" for c in dict.fromkeys(missing)
        )
        text += (
            f" {len(missing)} of {len(everyone)} sessions have no test result "
            f"({counts}). They count neither as passed nor as failed."
        )
    return PassRates(sessions, people, rates, test, f"{text} {sentence}".strip())
