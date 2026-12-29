"""Figure helpers following the project's data-viz conventions."""

from __future__ import annotations

import os
import textwrap

import matplotlib

if "MPLBACKEND" not in os.environ:  # a notebook sets its own, which shows the figures
    matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.ticker import PercentFormatter

from analysis.dataset import Dataset

PALETTE = [
    "#2a78d6",
    "#1baf7a",
    "#eda100",
    "#008300",
    "#4a3aa7",
    "#e34948",
    "#e87ba4",
    "#eb6834",
]
INK = "#0b0b0b"
SECONDARY = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
BASELINE = "#c3c2b7"
SURFACE = "#fcfcfb"


def condition_colors(conditions: list[str]) -> dict[str, str]:
    """
    Fixed slot per condition, in dataset order - color follows the entity, never its
    rank.
    """
    return {c: PALETTE[i % len(PALETTE)] for i, c in enumerate(conditions)}


def new_axes(
    title: str, xlabel: str, ylabel: str, figsize: tuple[float, float] = (6.4, 4.2)
) -> tuple[Figure, plt.Axes]:
    """A styled figure: recessive chrome, labeled axes, surface background."""
    fig, ax = plt.subplots(figsize=figsize, dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(BASELINE)
        ax.spines[side].set_linewidth(0.8)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.set_title(title, color=INK, fontsize=10, loc="left", pad=10)
    ax.set_xlabel(xlabel, color=SECONDARY, fontsize=8)
    ax.set_ylabel(ylabel, color=SECONDARY, fontsize=8)
    fig.tight_layout()
    return fig, ax


def with_room(low: float, high: float) -> tuple[float, float]:
    """The ends of an axis, so that a dot at either is drawn whole."""
    room = 0.03 * (high - low)
    return low - room, high + room


def from_zero(ax: plt.Axes) -> None:
    """Zero on the value axis, for an honest scale, and room for the highest dot."""
    lo, hi = ax.get_ylim()
    lo = min(0, lo)
    ax.set_ylim(lo, hi + 0.04 * (hi - lo))


def strip_by_condition(
    df: pd.DataFrame,
    value: str,
    conditions: list[str],
    title: str,
    ylabel: str,
    unit_label: str = "observation",
    xlabel: str = "condition",
) -> Figure:
    """
    The house small-n distribution plot: every observation as a jittered point, a median
    tick per cell, per-cell n on the axis, zero included on the value axis (honest
    scale).
    """
    colors = condition_colors(conditions)
    fig, ax = new_axes(title, xlabel, ylabel)
    rng = np.random.default_rng(0)
    for i, cond in enumerate(conditions):
        values = pd.to_numeric(
            df.loc[df["condition"] == cond, value], errors="coerce"
        ).dropna()
        x = i + rng.uniform(-0.14, 0.14, size=len(values))
        ax.scatter(
            x,
            values,
            s=26,
            color=colors[cond],
            edgecolors=SURFACE,
            linewidths=1.2,
            zorder=3,
        )
        if len(values):
            ax.hlines(
                values.median(),
                i - 0.22,
                i + 0.22,
                color=colors[cond],
                linewidth=2,
                zorder=4,
            )
    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels(
        [
            f"{c}\nn={int((df['condition'] == c).sum())} {unit_label}s"
            for c in conditions
        ]
    )
    from_zero(ax)
    fig.tight_layout()
    return fig


def session_timeline(
    dataset: Dataset,
    session_id: str,
    figsize: tuple[float, float] = (8.6, 4.2),
) -> Figure:
    """
    One session's events on a shared timeline: a lane per event type (ordered by first
    appearance, the platform swimlane's lane order), marks at event times, x in minutes
    from the session's first event.
    """
    events = dataset.events
    session = events[events["sessionId"] == session_id]
    if session.empty:
        fig, ax = new_axes(f"Session {session_id}", "minutes from session start", "")
        ax.text(
            0.5,
            0.5,
            "no events recorded",
            transform=ax.transAxes,
            ha="center",
            va="center",
        )
        fig.tight_layout()
        return fig

    start = session["ts"].min()
    minutes = (session["ts"] - start).dt.total_seconds() / 60.0
    lane_order: list[str] = []
    for t in session["type"]:
        if t not in lane_order:
            lane_order.append(t)
    colors = {t: PALETTE[i % len(PALETTE)] for i, t in enumerate(lane_order)}
    title = (
        f"Session {session_id}  -  "
        f"{session['condition'].iloc[0]}, {session['participantId'].iloc[0]}"
    )
    fig, ax = new_axes(title, "minutes from session start", "", figsize=figsize)
    for i, t in enumerate(lane_order):
        lane = session[session["type"] == t]
        ax.scatter(
            minutes[lane.index],
            [i] * len(lane),
            s=24,
            color=colors[t],
            edgecolors=SURFACE,
            linewidths=1.1,
            zorder=3,
        )
        flagged = lane[lane["flags"].apply(bool)]
        if len(flagged):
            ax.scatter(
                minutes[flagged.index],
                [i] * len(flagged),
                s=44,
                facecolors="none",
                edgecolors=INK,
                linewidths=1.2,
                marker="D",
                zorder=4,
            )
    ax.set_yticks(range(len(lane_order)))
    ax.set_yticklabels(
        [f"{t} ({int((session['type'] == t).sum())})" for t in lane_order]
    )
    ax.set_ylim(-0.6, len(lane_order) - 0.4)
    fig.tight_layout()
    return fig


def grouped_bar_proportion(
    df: pd.DataFrame,
    outcome_col: str,
    conditions: list[str],
    title: str,
    ylabel: str = "proportion",
    xlabel: str = "condition",
) -> Figure:
    """Grouped bar chart for binary outcome proportions per condition."""
    colors = condition_colors(conditions)
    width = 2.6 + 1.3 * len(conditions)
    fig, ax = new_axes(title, xlabel, ylabel, figsize=(width, 4.2))
    props = {}
    for i, cond in enumerate(conditions):
        subset = df[df["condition"] == cond]
        n = len(subset)
        p = float(subset[outcome_col].mean()) if n else 0.0
        props[cond] = (p, n)
        ax.bar(
            i,
            p,
            width=0.5,
            color=colors[cond],
            edgecolor=SURFACE,
            linewidth=1.2,
            zorder=3,
        )
    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels([f"{textwrap.fill(c, 18)}\nn={props[c][1]}" for c in conditions])
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    fig.tight_layout()
    return fig


def scatter_fit(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    label: str,
    title: str = "",
    xlabel: str = "",
    ylabel: str = "",
    x_ends: tuple[float, float] | None = None,
    y_ends: tuple[float, float] | None = None,
) -> Figure:
    """
    Scatter plot of complete, finite observation pairs with a descriptive OLS line.
    Non-numeric values are excluded by row; no confidence interval is implied. The ends
    are the lowest and the highest value there can be.
    """
    fig, ax = new_axes(title, "", ylabel or y_col)
    pairs = (
        pd.DataFrame(
            {
                "x": pd.to_numeric(df[x_col], errors="coerce"),
                "y": pd.to_numeric(df[y_col], errors="coerce"),
            }
        )
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )
    x, y = pairs["x"].to_numpy(), pairs["y"].to_numpy()
    n = len(pairs)
    ax.set_xlabel(f"{xlabel or x_col}\nn={n} {label}")
    if n:
        ax.scatter(
            x,
            y,
            s=30,
            color=PALETTE[0],
            edgecolors=SURFACE,
            linewidths=1.2,
            zorder=3,
            alpha=0.7,
        )
    if n >= 2 and x.min() != x.max():
        from numpy.polynomial import polynomial as poly

        coeffs, _stats = poly.polyfit(x, y, 1, full=True)
        x_sorted = np.sort(x)
        y_fit = poly.polyval(x_sorted, coeffs)
        ax.plot(x_sorted, y_fit, color=INK, linewidth=1.5, zorder=4)
        ax.set_xlim(with_room(x.min(), x.max()))
    else:
        ax.text(
            0.5,
            0.5,
            "too few points for a fit" if n < 2 else "constant x; no fit",
            transform=ax.transAxes,
            ha="center",
            va="center",
        )
    if x_ends:
        ax.set_xlim(with_room(*x_ends))
    if y_ends:
        ax.set_ylim(with_room(*y_ends))
    else:
        from_zero(ax)
    fig.tight_layout()
    return fig


def by_person(
    wide: pd.DataFrame,
    ylabel: str,
    joined: bool,
    factors: list[list[str]] | None = None,
    ends: tuple[float, float] | None = None,
) -> Figure:
    """
    A dot per person in each condition, the columns of ``wide``, and a bar at the
    median. ``joined`` draws a line through each person's dots. With two factors the
    levels of the first stand side by side, once for each level of the second. ``ends``
    are the lowest and the highest value there can be.
    """
    groups, colors = [list(wide.columns)], condition_colors(list(wide.columns))
    if factors:
        first, second = factors
        groups = [[f"{a} + {b}" for a in first] for b in second]
        level = condition_colors(first)
        colors = {f"{a} + {b}": level[a] for a in first for b in second}
    conditions = [c for group in groups for c in group]
    fig, ax = new_axes("", "", ylabel, figsize=(2.6 + 1.3 * len(conditions), 4.2))
    rng = np.random.default_rng(0)
    for group in groups if joined else []:
        places = [conditions.index(c) for c in group]
        for row in wide[group].itertuples(index=False):
            ax.plot(places, row, color=BASELINE, linewidth=0.8, zorder=2)
    for i, cond in enumerate(conditions):
        values = wide[cond].dropna()
        spread = 0 if joined else 0.12
        ax.scatter(
            i + rng.uniform(-spread, spread, size=len(values)),
            values,
            s=26,
            color=colors[cond],
            edgecolors=SURFACE,
            linewidths=1.2,
            zorder=3,
        )
        if len(values):
            ax.hlines(
                values.median(),
                i - 0.2,
                i + 0.2,
                color=colors[cond],
                linewidth=2,
                zorder=4,
            )
    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels(
        [f"{textwrap.fill(c, 18)}\nn={wide[c].count()}" for c in conditions]
    )
    ax.set_xlim(-0.5, len(conditions) - 0.5)
    if ends:
        ax.set_ylim(with_room(*ends))
    else:
        from_zero(ax)
    fig.tight_layout()
    return fig
