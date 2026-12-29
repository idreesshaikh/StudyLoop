"""
agent-interaction-dynamics (RQ-P5): how the conversation with the agent unfolds over a
session (needs the agent leg).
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
    "Agent turns (`agent_turn`) are ordered per session; cadence is the "
    "gap in seconds between consecutive turns, and prompt/response sizes "
    "come from the turn payloads (character counts only under a "
    "metadata-only content policy). Tool-call mix is the frequency of "
    "`tool_call.tool` values. Reliance loops (`reliance_loop`) are counted "
    "per session with their summed duration. Conversation share divides "
    "summed inter-turn engagement (gaps <= 120 s between consecutive agent "
    "events) by the session event span - an approximation stated as such. "
    "Turns per hour and fatigue: Spearman's rank correlation over people, "
    "from each person's mean over the sessions that have both, pooled over "
    "conditions; no test with fewer than three people. Conditions are "
    "compared with the two-sided Wilcoxon signed-rank test (rank-biserial "
    "correlation) for the same people or the Mann-Whitney U test (Cliff's "
    "delta) for separate groups." + UNIT_METHODS
)

ENGAGED_GAP_S = 120


@recipe(
    id="agent-interaction-dynamics",
    answers=["RQ-P5"],
    requires_events=["agent_turn"],
    title="Agent conversation dynamics",
)
def run(dataset: Dataset) -> RecipeResult:
    turns = dataset.of_type("agent_turn").sort_values(["sessionId", "seq"])
    spans = dataset.session_spans
    if "responseChars" not in turns.columns:
        turns["responseChars"] = float("nan")
    turns["responseChars"] = pd.to_numeric(turns["responseChars"], errors="coerce")

    turns["gapS"] = turns.groupby("sessionId")["ts"].diff().dt.total_seconds()

    per_session = (
        turns.groupby(["sessionId", "participantId", "condition"], as_index=False)
        .agg(
            turns=("type", "count"),
            medianGapS=("gapS", "median"),
            responseCharsMedian=("responseChars", "median"),
        )
        .merge(spans[["sessionId", "durationMinutes"]], on="sessionId")
    )
    per_session["turnsPerHour"] = per_hour(
        per_session["turns"], per_session["durationMinutes"]
    )

    engaged = (
        turns.assign(engaged=turns["gapS"].clip(upper=ENGAGED_GAP_S))
        .groupby("sessionId")["engaged"]
        .sum()
        .rename("engagedS")
    )
    per_session = per_session.join(engaged, on="sessionId")
    per_session["conversationShare"] = (
        per_session["engagedS"] / (per_session["durationMinutes"] * 60)
    ).clip(0, 1)

    cadence_test, cadence_cells, cadence_sentence = compare_or_describe(
        per_session, "turnsPerHour", dataset
    )

    tables: dict[str, pd.DataFrame] = {
        "per_session": per_session,
        "cadence_per_condition": cadence_cells,
    }
    sentences = [f"Turn cadence: {cadence_sentence}"]
    if cadence_test:
        tables["cadence_test"] = pd.DataFrame(cadence_test.rows())

    tools = dataset.of_type("tool_call")
    if not tools.empty and "tool" in tools.columns:
        mix = (
            tools.groupby(["condition", "tool"])
            .size()
            .rename("calls")
            .reset_index()
            .sort_values("calls", ascending=False)
        )
        tables["tool_mix"] = mix
        calls = tools["tool"].value_counts()
        sentences.append(
            f"Tool mix: {len(calls)} distinct tools, most used "
            f"{calls.index[0]!r} ({calls.iloc[0]} calls over all conditions)."
        )

    loops = dataset.of_type("reliance_loop")
    if not loops.empty:
        loops["durationMs"] = pd.to_numeric(loops.get("durationMs"), errors="coerce")
        loop_stats = loops.groupby(["sessionId", "condition"], as_index=False).agg(
            loops=("type", "count"), durationMs=("durationMs", "sum")
        )
        tables["reliance_loops"] = loop_stats
        sentences.append(
            f"Reliance loops: {int(loop_stats['loops'].sum())} across "
            f"{len(loop_stats)} session(s)."
        )
    else:
        sentences.append("Reliance loops: none detected in this dataset.")

    fatigue = dataset.of_type("fatigue_response")
    t, pairs = correlate_people(
        pd.concat([per_session, fatigue]), "turnsPerHour", "value"
    )
    if t:
        tables["turns_vs_fatigue_test"] = pd.DataFrame([t.row()])
        sentences.append(f"Turns/hour vs mean fatigue: {t.line()}")
    else:
        sentences.append(
            "Turns/hour vs fatigue: no correlation, it needs at least 3 people with "
            f"agent turns and fatigue answers in the same session (there are "
            f"{len(pairs)})."
        )

    figs = {}
    if turns["responseChars"].notna().any():
        figs["response_sizes"] = figures.strip_by_condition(
            turns,
            "responseChars",
            dataset.conditions,
            "Agent response sizes",
            "response size (chars)",
            unit_label="turn",
        )
    figs["cadence"] = figures.strip_by_condition(
        per_session,
        "turnsPerHour",
        dataset.conditions,
        "Agent turn cadence by condition",
        "turns / hour",
        unit_label="session",
    )

    return RecipeResult(
        tables=tables,
        figures=figs,
        summary="Agent interaction dynamics. " + " ".join(sentences),
        methods=METHODS + more_methods(cadence_test),
    )
