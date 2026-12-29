"""two-proportion  -  how many people passed, compared between conditions."""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import (
    VERDICT_METHODS,
    compare_pass_rates,
    compared_conditions,
    more_methods,
)


@recipe(
    id="two-proportion",
    answers=["RQ-F3", "RQ-P1", "RQ-P2", "RQ-P3", "RQ-P4"],
    requires_events=["task_outcome"],
    requires_metrics=[],
    title="Share of people who passed",
)
def run(dataset: Dataset) -> RecipeResult:
    if dataset.of_type("task_outcome").empty:
        return RecipeResult(summary="No task outcome was recorded.")
    rates = compare_pass_rates(dataset)
    tables = {"proportions": rates.rates, "per_person": rates.people}
    if rates.test:
        tables["test"] = pd.DataFrame(rates.test.rows())
    figure = figures.grouped_bar_proportion(
        rates.people,
        "passRate",
        list(compared_conditions(rates.people, dataset)) or dataset.conditions,
        title="Pass rate by condition",
        ylabel="share of people who passed",
    )
    return RecipeResult(
        tables=tables,
        figures={"comparison": figure},
        summary=rates.sentence,
        methods=VERDICT_METHODS + more_methods(rates.test),
    )
