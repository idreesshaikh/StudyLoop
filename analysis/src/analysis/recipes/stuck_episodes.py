"""stuck-episodes (RQ-P1): frequency and duration of stuck episodes."""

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
    "StudyCode asks whether someone is stuck when it sees them dwell or scroll "
    "back and forth. A stuck episode is a prompt (`stuck_response`) answered "
    "with yes or a request for a hint; `no`, dismissed and unanswered prompts "
    "are counted but are not episodes. Its duration is how long the pattern "
    "lasted before the prompt (`region.evidenceMs`). Episodes per hour use the "
    "time from a session's first to last event, an upper bound on active time. "
    "Conditions are compared with the two-sided Wilcoxon signed-rank test "
    "(rank-biserial correlation) for the same people or the Mann-Whitney U "
    "test (Cliff's delta) for separate groups." + UNIT_METHODS
)

STUCK_ANSWERS = {"yes", "hint"}


@recipe(
    id="stuck-episodes",
    answers=["RQ-P1"],
    requires_events=["stuck_response"],
    title="Stuck episodes: frequency and duration by condition",
)
def run(dataset: Dataset) -> RecipeResult:
    prompts = dataset.of_type("stuck_response")
    prompts["durationMinutes"] = (
        pd.to_numeric(prompts.get("region.evidenceMs"), errors="coerce") / 60_000
    )
    episodes = prompts[prompts["answer"].isin(STUCK_ANSWERS)]

    spans = dataset.session_spans
    counted = episodes.groupby("sessionId").agg(
        episodes=("type", "count"), stuckMinutes=("durationMinutes", "sum")
    )
    all_sessions = (
        spans.join(prompts.groupby("sessionId").size().rename("prompts"), "sessionId")
        .join(counted, "sessionId")
        .fillna({"prompts": 0, "episodes": 0, "stuckMinutes": 0.0})
    )
    all_sessions["episodesPerHour"] = per_hour(
        all_sessions["episodes"], all_sessions["durationMinutes"]
    )

    rate_test, rate_cells, rate_sentence = compare_or_describe(
        all_sessions, "episodesPerHour", dataset
    )
    dur_test, dur_cells, dur_sentence = compare_or_describe(
        episodes, "durationMinutes", dataset
    )

    fig = figures.strip_by_condition(
        all_sessions,
        "episodesPerHour",
        dataset.conditions,
        "Stuck episodes per hour by condition",
        "episodes / hour",
        unit_label="session",
    )
    dur_fig = figures.strip_by_condition(
        episodes,
        "durationMinutes",
        dataset.conditions,
        "Stuck episode durations by condition",
        "minutes before the prompt",
        unit_label="episode",
    )

    tables = {
        "per_session": all_sessions,
        "rate_per_condition": rate_cells,
        "duration_per_condition": dur_cells,
    }
    tests = {"episodesPerHour": rate_test, "durationMinutes": dur_test}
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
        figures={"rate_by_condition": fig, "duration_by_condition": dur_fig},
        summary=f"Stuck episodes: {len(episodes)} of {len(prompts)} prompts were "
        "answered with yes or a request for a hint. "
        f"Rate: {rate_sentence} Duration: {dur_sentence}",
        methods=METHODS + more_methods(rate_test, dur_test),
    )
