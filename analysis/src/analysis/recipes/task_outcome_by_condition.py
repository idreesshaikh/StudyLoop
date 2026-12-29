"""
task-outcome-by-condition (RQ-P1..P5 ground truth): acceptance-test pass rates and
time-to-first-green (needs's task harness).
"""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import (
    UNIT_METHODS,
    VERDICT_METHODS,
    compare_or_describe,
    compare_pass_rates,
    describe_cells,
    more_methods,
    test_runs,
    without_passing_run,
)

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "`task_outcome` events carry the task harness's acceptance-test "
    "verdict (`passed`) and, when the run first turned green, "
    "`firstGreenMs` (otherwise the time from session start to the first "
    "passing run). Pass rates: " + VERDICT_METHODS + " Time to first green: "
    "the two-sided Wilcoxon signed-rank test (rank-biserial correlation) for "
    "the same people or the Mann-Whitney U test (Cliff's delta) for separate "
    "groups." + UNIT_METHODS + " Fatigue and paste size split by whether "
    "the session passed are descriptive only."
)


@recipe(
    id="task-outcome-by-condition",
    answers=["RQ-P1", "RQ-P2", "RQ-P3", "RQ-P4", "RQ-P5"],
    requires_events=["task_outcome"],
    title="Task outcomes: pass rates and time-to-first-green",
)
def run(dataset: Dataset) -> RecipeResult:
    runs = test_runs(dataset)
    spans = dataset.session_spans.set_index("sessionId")
    rates = compare_pass_rates(dataset)
    last = rates.sessions.copy()

    def first_green_minutes(sid: str) -> float:
        g = runs[(runs["sessionId"] == sid) & runs["passed"]]
        if g.empty:
            return float("nan")
        row = g.iloc[0]
        ms = pd.to_numeric(row.get("firstGreenMs"), errors="coerce")
        if pd.notna(ms):
            return float(ms) / 60_000
        return (row["ts"] - spans.loc[sid, "start"]).total_seconds() / 60

    last["firstGreenMinutes"] = [first_green_minutes(s) for s in last["sessionId"]]

    tables: dict[str, pd.DataFrame] = {
        "per_session": last,
        "per_person": rates.people,
        "pass_rates": rates.rates,
    }
    if rates.test:
        tables["pass_rate_test"] = pd.DataFrame(rates.test.rows())
    sentences = [f"Pass rates: {rates.sentence}"]
    figs = {}

    greens = last.dropna(subset=["firstGreenMinutes"])
    ttg_test = None
    if len(greens):
        ttg_test, ttg_cells, ttg_sentence = compare_or_describe(
            greens, "firstGreenMinutes", dataset
        )
        tables["first_green_per_condition"] = ttg_cells
        if ttg_test:
            tables["first_green_test"] = pd.DataFrame(ttg_test.rows())
        sentences.append(f"Time-to-first-green: {ttg_sentence}")
        figs["first_green"] = figures.strip_by_condition(
            greens,
            "firstGreenMinutes",
            dataset.conditions,
            "Time to first green by condition",
            "minutes to first passing test run",
            unit_label="session",
        )
    else:
        sentences.append("Time-to-first-green: no passing sessions yet.")
    sentences.append(
        without_passing_run(
            dataset,
            set(greens["sessionId"]),
            paired=bool(
                ttg_test and ttg_test.test.startswith(("Wilcoxon", "Friedman"))
            ),
        )
    )

    # Outcome-conditioned splits (descriptive only, deliberately).
    verdicts = last.set_index("sessionId")["passed"]
    for measure, events, column in [
        ("fatigue", dataset.of_type("fatigue_response"), "value"),
        ("paste_size", dataset.of_type("clipboard_paste"), "charCount"),
    ]:
        if events.empty:
            continue
        joined = events.join(verdicts.rename("passed"), on="sessionId").dropna(
            subset=["passed"]
        )
        if joined.empty:
            continue
        verdict_label = joined["passed"].map({True: "passed", False: "failed"})
        split = (
            joined.drop(columns=["condition"])
            .assign(outcome=verdict_label)
            .rename(columns={"outcome": "condition"})
        )
        tables[f"{measure}_by_outcome"] = describe_cells(split, column)

    return RecipeResult(
        tables=tables,
        figures=figs,
        summary="Task outcomes (ground truth). " + " ".join(sentences),
        methods=METHODS + more_methods(rates.test, ttg_test),
    )
