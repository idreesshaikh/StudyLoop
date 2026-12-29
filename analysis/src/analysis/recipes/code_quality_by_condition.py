"""code-quality-by-condition (RQ-P2): static code characteristics by condition."""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.figures import condition_colors
from analysis.recipes._common import UNIT_METHODS, compare_or_describe, more_methods

MATRIX = [
    "nesting_penalty",
    "cognitive_complexity",
    "parameter_count",
    "halstead_effort",
    "mean_scope_distance",
    "max_scope_distance",
    "avg_identifier_length",
    "indentation_variance",
    "mean_line_width",
    "max_line_width",
    "comment_ratio",
]

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "Static metrics describe code characteristics in workspace snapshots "
    "(function- and file-level rows), not measured mental workload. Each "
    "session's value is the mean over its rows. For each metric, conditions "
    "are compared with the two-sided Wilcoxon signed-rank test (rank-biserial "
    "correlation) for the same people or the Mann-Whitney U test (Cliff's "
    "delta) for separate groups, with no correction for testing several "
    "metrics." + UNIT_METHODS
)


@recipe(
    id="code-quality-by-condition",
    answers=["RQ-P2"],
    requires_metrics=["nesting_penalty"],
    title="Static code metrics by condition (effect sizes first)",
)
def run(dataset: Dataset) -> RecipeResult:
    metrics = dataset.metrics
    available = [m for m in MATRIX if m in dataset.metric_columns]

    tests = []
    cells_frames = []
    lines = {}
    for metric in available:
        vals = metrics[["participantId", "condition", "sessionId", "ts", metric]]
        test, desc, sentence = compare_or_describe(vals, metric, dataset)
        cells_frames.append(desc.assign(metric=metric))
        lines[metric] = sentence
        if test:
            tests.append((metric, test))

    tables: dict[str, pd.DataFrame] = {
        "per_condition_descriptives": pd.concat(cells_frames, ignore_index=True)
    }
    if tests:
        tests.sort(key=lambda named: -abs(named[1].effect))
        tables["effects"] = pd.DataFrame(
            [{"metric": name, **row} for name, test in tests for row in test.rows()]
        )
        top = tests[0][0]
        sentence = f"Largest effect of {len(tests)} metrics, {top}: {lines[top]}"
    else:
        sentence = next(iter(lines.values()), "No static metrics in this dataset.")

    colors = condition_colors(dataset.conditions)
    ncols = min(3, len(available))
    nrows = -(-len(available) // ncols)
    import numpy as np

    fig, axes = figures.plt.subplots(
        nrows, ncols, figsize=(3.4 * ncols, 2.8 * nrows), dpi=150
    )
    fig.patch.set_facecolor(figures.SURFACE)
    rng = np.random.default_rng(0)
    axes_flat = list(axes.flat) if nrows * ncols > 1 else [axes]
    for ax in axes_flat[len(available) :]:
        ax.set_visible(False)
    for ax, metric in zip(axes_flat, available, strict=False):
        ax.set_facecolor(figures.SURFACE)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.grid(axis="y", color=figures.GRID, linewidth=0.7)
        ax.set_axisbelow(True)
        ax.tick_params(colors=figures.MUTED, labelsize=7)
        for i, cond in enumerate(dataset.conditions):
            vals = pd.to_numeric(
                metrics.loc[metrics["condition"] == cond, metric],
                errors="coerce",
            ).dropna()
            x = i + rng.uniform(-0.13, 0.13, len(vals))
            ax.scatter(
                x,
                vals,
                s=16,
                color=colors[cond],
                edgecolors=figures.SURFACE,
                linewidths=0.9,
                zorder=3,
            )
            if len(vals):
                ax.hlines(
                    vals.median(),
                    i - 0.2,
                    i + 0.2,
                    color=colors[cond],
                    linewidth=1.8,
                    zorder=4,
                )
        ax.set_xticks(range(len(dataset.conditions)))
        ax.set_xticklabels(dataset.conditions, fontsize=6.5)
        ax.set_title(metric, fontsize=8, color=figures.INK, loc="left")
        figures.from_zero(ax)
    for ax in axes_flat[len(available) :]:
        ax.axis("off")
    fig.suptitle(
        "Static code metrics by condition (every measurement drawn)",
        fontsize=10,
        color=figures.INK,
        x=0.02,
        ha="left",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.96))

    return RecipeResult(
        tables=tables,
        figures={"metrics_by_condition": fig},
        summary=f"Static code quality. {sentence}",
        methods=METHODS + more_methods(*(test for _, test in tests)),
    )
