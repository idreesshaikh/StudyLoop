"""tlx-debrief (RQ-P1): end-of-session NASA-TLX-style subscales."""

from __future__ import annotations

import math

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.figures import condition_colors, new_axes
from analysis.recipes._common import (
    UNIT_METHODS,
    compare_or_describe,
    more_methods,
)

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "The end survey (`end_survey_response`) records TLX-style subscales under "
    "its `responses` object (e.g. mental demand, effort, frustration), one "
    "response per session; a dismissed survey (`end_survey_skipped`) is a "
    "non-response, counted but not rated. Each subscale is compared on its own "
    "with the two-sided Wilcoxon signed-rank test (rank-biserial correlation) "
    "for the same people or the Mann-Whitney U test (Cliff's delta) for "
    "separate groups, with no correction for testing several subscales." + UNIT_METHODS
)


@recipe(
    id="tlx-debrief",
    answers=["RQ-P1"],
    requires_events=["end_survey_response"],
    title="TLX debrief subscales by condition",
)
def run(dataset: Dataset) -> RecipeResult:
    surveys = dataset.of_type("end_survey_response")
    # The per-item ratings live in the nested ``responses`` object; ``comments`` and
    # ``msToComplete`` share the payload but are not ratings. Select the
    # ``responses.*`` columns explicitly rather than "any numeric column", so free-text
    # and timing never leak in as a subscale, and strip the prefix for display.
    prefix = "responses."
    subscale_cols = {
        c: c[len(prefix) :]
        for c in surveys.columns
        if c.startswith(prefix)
        and pd.to_numeric(surveys[c], errors="coerce").notna().any()
    }
    surveys = surveys.rename(columns=subscale_cols)
    subscales = list(subscale_cols.values())
    # A dismissed survey counts as a non-response, never as a rating (#67).
    n_responded = len(surveys)
    n_skipped = len(dataset.of_type("end_survey_skipped"))

    rows = []
    cells = []
    sentences = []
    tests = []
    for sub in subscales:
        df = surveys[["participantId", "condition", "sessionId", "ts", sub]].copy()
        df[sub] = pd.to_numeric(df[sub], errors="coerce")
        # Condition-specific items have no ratings in the other arm.
        # Compare observed cells rather than testing against an empty sample.
        df = df.dropna(subset=[sub])
        test, desc, sentence = compare_or_describe(
            df, sub, dataset, field="survey_response"
        )
        cells.append(desc.assign(subscale=sub))
        sentences.append(f"{sub}: {sentence}")
        tests.append(test)
        if test and math.isfinite(test.statistic):
            rows += [{"subscale": sub, **row} for row in test.rows()]

    colors = condition_colors(dataset.conditions)
    fig, ax = new_axes(
        "TLX debrief subscales by condition",
        "subscale",
        "rating",
        figsize=(7.2, 4.2),
    )
    import numpy as np

    rng = np.random.default_rng(0)
    width = min(0.36, 0.8 / max(1, len(dataset.conditions)))
    for i, sub in enumerate(subscales):
        for j, cond in enumerate(dataset.conditions):
            vals = pd.to_numeric(
                surveys.loc[surveys["condition"] == cond, sub], errors="coerce"
            ).dropna()
            x = i + (j - (len(dataset.conditions) - 1) / 2) * width
            ax.scatter(
                x + rng.uniform(-0.05, 0.05, len(vals)),
                vals,
                s=28,
                color=colors[cond],
                edgecolors=figures.SURFACE,
                linewidths=1.2,
                zorder=3,
                label=cond if i == 0 else None,
            )
    ax.set_xticks(range(len(subscales)))
    ax.set_xticklabels(subscales, fontsize=8)
    ax.legend(fontsize=8, frameon=False, labelcolor=figures.SECONDARY)
    figures.from_zero(ax)
    fig.tight_layout()

    tables: dict[str, pd.DataFrame] = {
        "per_condition": pd.concat(cells, ignore_index=True)
        if cells
        else pd.DataFrame(),
        "responses": surveys,
    }
    if rows:
        tables["tests"] = pd.DataFrame(rows)

    return RecipeResult(
        tables=tables,
        figures={"subscales": fig},
        summary=f"TLX debrief; {n_responded} responded, {n_skipped} skipped. "
        + " ".join(sentences),
        methods=METHODS + more_methods(*tests),
    )
