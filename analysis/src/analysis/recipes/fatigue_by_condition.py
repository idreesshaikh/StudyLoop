"""fatigue-by-condition (RQ-P1): self-reported fatigue under AI assistance."""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.figures import condition_colors, new_axes
from analysis.recipes._common import UNIT_METHODS, compare_or_describe, more_methods

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "Fatigue probes are answers from 1 (completely fresh) to 7 (exhausted) "
    "(`fatigue_response.value`); a skipped probe has no value. Conditions are "
    "compared with the two-sided Wilcoxon signed-rank test (rank-biserial "
    "correlation) for the same people or the Mann-Whitney U test (Cliff's delta) "
    "for separate groups." + UNIT_METHODS
)


@recipe(
    id="fatigue-by-condition",
    answers=["RQ-P1"],
    requires_events=["fatigue_response"],
    title="Self-reported fatigue by condition",
)
def run(dataset: Dataset) -> RecipeResult:
    df = dataset.of_type("fatigue_response")
    df["value"] = pd.to_numeric(df.get("value"), errors="coerce")
    test, cells, sentence = compare_or_describe(df, "value", dataset, unit="points")

    spans = dataset.session_spans.set_index("sessionId")
    traj = df.join(spans["start"], on="sessionId")
    traj["minute"] = (traj["ts"] - traj["start"]).dt.total_seconds() / 60
    colors = condition_colors(dataset.conditions)
    fig, ax = new_axes(
        "Fatigue trajectories over the session",
        "minutes into session",
        "fatigue score (1-7)",
    )
    for (sid, cond), g in traj.groupby(["sessionId", "condition"]):
        g = g.sort_values("minute")
        ax.plot(
            g["minute"],
            g["value"],
            marker="o",
            markersize=4.5,
            markeredgecolor=figures.SURFACE,
            markeredgewidth=1,
            linewidth=1.4,
            color=colors[cond],
            label=f"{sid} ({cond})",
        )
    ax.set_ylim(0, 7.4)
    ax.legend(fontsize=7, frameon=False, labelcolor=figures.SECONDARY)
    fig.tight_layout()

    strip = figures.strip_by_condition(
        df,
        "value",
        dataset.conditions,
        "Fatigue responses by condition",
        "fatigue score (1-7)",
        unit_label="response",
    )

    tables = {"per_condition": cells, "responses": df.drop(columns=["seq"])}
    if test:
        tables["test"] = pd.DataFrame(test.rows())

    return RecipeResult(
        tables=tables,
        figures={"trajectories": fig, "by_condition": strip},
        summary=f"Self-reported fatigue. {sentence}",
        methods=METHODS + more_methods(test),
    )
