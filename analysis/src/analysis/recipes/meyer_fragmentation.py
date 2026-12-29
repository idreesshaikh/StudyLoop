"""
meyer-fragmentation (RQ-P3): work fragmentation as a recipe - the second published-paper
replication.
"""

from __future__ import annotations

import pandas as pd

from analysis import figures
from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import (
    UNIT_METHODS,
    compare_or_describe,
    correlate_people,
    more_methods,
    per_hour,
)

METHODS = (
    "Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction. "
    "Replication of Meyer et al. (IEEE TSE 43(12), 2017, DOI "
    "10.1109/TSE.2017.2656886) at session scale. A switch is a change of "
    "file in consecutive file-bearing `editor_focus` events (instrument- "
    "debounced; same-file repeats collapsed). Fragmentation per session: "
    "switches per hour over the session event span (an upper bound on "
    "active time - the paper's active-window denominators arrive with "
    "idle-corrected denominators) and focus-segment durations (minutes "
    "between consecutive switches). Conditions are compared with the "
    "two-sided Wilcoxon signed-rank test (rank-biserial correlation) for the "
    "same people or the Mann-Whitney U test (Cliff's delta) for separate "
    "groups. Where the paper correlates switching with experience-sampled "
    "perceived productivity, this recipe correlates switch rate with fatigue "
    "(Spearman, over people: each person's mean over the sessions that have "
    "both, pooled over conditions), an explicit stand-in." + UNIT_METHODS
)


@recipe(
    id="meyer-fragmentation",
    answers=["RQ-P3"],
    requires_events=["editor_focus"],
    title="Work fragmentation per Meyer et al. 2017",
)
def run(dataset: Dataset) -> RecipeResult:
    focus = dataset.of_type("editor_focus")
    spans = dataset.session_spans

    sentences = []
    if "file" not in focus.columns:
        focus = focus.assign(file=pd.NA)
    switches_rows = []
    segment_rows = []
    for sid, g in focus.dropna(subset=["file"]).groupby("sessionId"):
        g = g.sort_values("seq")
        changed = g[g["file"] != g["file"].shift()]
        switches_rows.append(
            {
                "sessionId": sid,
                "participantId": g["participantId"].iloc[0],
                "condition": g["condition"].iloc[0],
                "switches": max(len(changed) - 1, 0),
            }
        )
        seg = changed["ts"].diff().dt.total_seconds().dropna() / 60
        segment_rows += [
            {
                "sessionId": sid,
                "participantId": g["participantId"].iloc[0],
                "condition": g["condition"].iloc[0],
                "segmentMinutes": s,
            }
            for s in seg
        ]

    per_session = spans.merge(
        pd.DataFrame(
            switches_rows,
            columns=[
                "sessionId",
                "participantId",
                "condition",
                "switches",
            ],
        )[["sessionId", "switches"]],
        on="sessionId",
        how="left",
    ).fillna({"switches": 0})
    per_session["switchesPerHour"] = per_hour(
        per_session["switches"], per_session["durationMinutes"]
    )

    rate_test, rate_cells, rate_sentence = compare_or_describe(
        per_session, "switchesPerHour", dataset
    )
    sentences.append(f"Switch rate: {rate_sentence}")

    tables: dict[str, pd.DataFrame] = {
        "per_session": per_session,
        "rate_per_condition": rate_cells,
    }
    if rate_test:
        tables["rate_test"] = pd.DataFrame(rate_test.rows())

    segments = pd.DataFrame(
        segment_rows,
        columns=["sessionId", "participantId", "condition", "segmentMinutes"],
    )
    seg_test = None
    if len(segments):
        seg_test, seg_cells, seg_sentence = compare_or_describe(
            segments, "segmentMinutes", dataset
        )
        tables["segments"] = segments
        tables["segment_per_condition"] = seg_cells
        if seg_test:
            tables["segment_test"] = pd.DataFrame(seg_test.rows())
        sentences.append(f"Focus segments: {seg_sentence}")
    else:
        sentences.append(
            "Focus segments: no file-bearing editor_focus switches in this "
            "dataset (single-file sessions or capture off) - rates are 0, "
            "segment durations not computable."
        )

    fatigue = dataset.of_type("fatigue_response")
    if not fatigue.empty:
        t, pairs = correlate_people(
            pd.concat([per_session, fatigue]), "switchesPerHour", "value"
        )
        if t:
            tables["rate_vs_fatigue_test"] = pd.DataFrame([t.row()])
            sentences.append(
                "Switch rate vs mean fatigue (paper's perceived-productivity "
                f"stand-in): {t.line()}"
            )
        else:
            sentences.append(
                "Switch rate vs fatigue: no correlation, it needs at least 3 people "
                f"with both measures in the same session (there are {len(pairs)})."
            )

    figs = {
        "switch_rate": figures.strip_by_condition(
            per_session,
            "switchesPerHour",
            dataset.conditions,
            "File-switch rate per session (Meyer et al. 2017)",
            "switches / hour",
            unit_label="session",
        )
    }
    if len(segments):
        figs["focus_segments"] = figures.strip_by_condition(
            segments,
            "segmentMinutes",
            dataset.conditions,
            "Focus-segment durations (Meyer et al. 2017)",
            "minutes between file switches",
            unit_label="segment",
        )

    return RecipeResult(
        tables=tables,
        figures=figs,
        summary="Work fragmentation. " + " ".join(sentences),
        methods=METHODS + more_methods(rate_test, seg_test),
    )
