"""paste-behavior (RQ-P3): paste size and frequency by condition."""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import (
    UNIT_METHODS,
    compare_or_describe,
    more_methods,
    per_hour,
)

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "Each `clipboard_paste` event carries the pasted size in characters, "
    "never the content. Pastes per hour use the time from a session's first to "
    "last event. Conditions are compared with the two-sided Wilcoxon "
    "signed-rank test (rank-biserial correlation) for the same people or the "
    "Mann-Whitney U test (Cliff's delta) for separate groups." + UNIT_METHODS
)


@recipe(
    id="paste-behavior",
    answers=["RQ-P3"],
    requires_events=["clipboard_paste"],
    title="Paste size and frequency by condition",
)
def run(dataset: Dataset) -> RecipeResult:
    pastes = dataset.of_type("clipboard_paste")
    pastes["charCount"] = pd.to_numeric(pastes["charCount"], errors="coerce")

    spans = dataset.session_spans
    per_session = spans.merge(
        pastes.groupby("sessionId", as_index=False).agg(pastes=("type", "count")),
        on="sessionId",
        how="left",
    ).fillna({"pastes": 0})
    per_session["pastesPerHour"] = per_hour(
        per_session["pastes"], per_session["durationMinutes"]
    )

    size_test, size_cells, size_sentence = compare_or_describe(
        pastes, "charCount", dataset, unit="characters"
    )
    rate_test, rate_cells, rate_sentence = compare_or_describe(
        per_session, "pastesPerHour", dataset
    )

    size_fig = figures.strip_by_condition(
        pastes,
        "charCount",
        dataset.conditions,
        "Paste sizes by condition",
        "characters per paste",
        unit_label="paste",
    )
    rate_fig = figures.strip_by_condition(
        per_session,
        "pastesPerHour",
        dataset.conditions,
        "Paste frequency by condition",
        "pastes / hour",
        unit_label="session",
    )

    tables = {
        "per_session": per_session,
        "size_per_condition": size_cells,
        "rate_per_condition": rate_cells,
    }
    tests = {"charCount": size_test, "pastesPerHour": rate_test}
    if any(tests.values()):
        tables["tests"] = pd.DataFrame(
            [
                {"measure": name, **row}
                for name, test in tests.items()
                if test
                for row in test.rows()
            ]
        )

    return RecipeResult(
        tables=tables,
        figures={"size_by_condition": size_fig, "rate_by_condition": rate_fig},
        summary=f"Paste behavior. Size: {size_sentence} Frequency: {rate_sentence}",
        methods=METHODS + more_methods(size_test, rate_test),
    )
