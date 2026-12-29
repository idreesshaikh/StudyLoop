"""gaze-by-condition: what StudyGaze measured in each session: time, gaze, AI use."""

from __future__ import annotations

import pandas as pd
from protocol.design_card import measure_name
from protocol.measures import normalized_measures

from analysis.core import Part, RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.outcome_checks import WITHOUT_GAZE
from analysis.recipes._common import (
    UNIT_METHODS,
    compare_or_describe,
    describe_cells,
    draw_people,
    more_methods,
    test_rows,
)

LABELS = {
    "durationMinutes": "time on task (minutes)",
    "fixationMedianMs": "median fixation duration (ms)",
    "codeLineFixationPct": "fixations on a line of code (%)",
    "suggestionsLookedAtPct": "shown suggestions looked at (%)",
    "pagePartsLookedAtPct": "parts of the opened web pages looked at (%)",
    "pageMinutes": "time looking at web pages (minutes)",
    "aiPrompts": "prompts to the AI",
    "aiMinutes": "time with the AI (minutes)",
}
QUALITY = {
    "gazeLossPct": "gaze data lost (%)",
    "validationAccuracyDeg": "accuracy after the task (degrees)",
}

METHODS = "StudyGaze's measures are one value per session, computed by StudyTrace. "
TIME_METHODS = (
    "Time on task runs from the start to the end of the recording, so it is only right "
    "when the recording was started and stopped with the task. "
)
GAZE_METHODS = (
    "Fixations are "
    "classified with I2MC (Hessels et al., 2017, doi:10.3758/s13428-016-0822-1); its "
    "settings follow the tracker's sampling rate and are kept with each recording. "
    "Report them: the classifier and its settings can change the result. What a "
    "fixation means depends on the task, so a difference in fixation duration alone "
    "says nothing about workload. Data loss and accuracy are shown per condition, "
    "because a difference in gaze quality can look like a difference in gaze. "
)
AI_METHODS = (
    "Use of the AI is what the browser recorder saw on pages with an AI chat and what "
    "coding agents logged: a prompt that several of them saw counts once, and the "
    "time with the AI is that with its page on the screen and its browser in front. AI "
    "used in another way, such as on a phone, isn't in it. "
)
TEST_METHODS = (
    "Conditions are compared with the two-sided Wilcoxon signed-rank test "
    "(rank-biserial correlation) for the same people or the Mann-Whitney U test "
    "(Cliff's delta) for separate groups, with no correction for testing several "
    "measures. Small samples use exact tests, with ties too; larger ones the "
    "asymptotic approximation with tie correction." + UNIT_METHODS
)


def _measured(dataset: Dataset) -> dict[str, dict | None]:
    """The declared fields, each with its measure, or every one the catalog has
    without a protocol."""
    declared = {
        field.removeprefix("session."): measure
        for measure in normalized_measures(dataset.meta.get("protocol") or {})
        if measure.get("analysisRecipe") == "gaze-by-condition"
        for field in measure.get("fields", [])
    }
    return declared or dict.fromkeys(LABELS)


@recipe(
    id="gaze-by-condition",
    answers=["RQ-P2"],
    requires_metrics=["durationMinutes"],
    title="Time and gaze",
)
def run(dataset: Dataset) -> RecipeResult:
    metrics = dataset.metrics
    sessions = metrics[metrics["level"] == "session"]
    measured = _measured(dataset)
    cells, tests, plots, sentences, parts = [], [], {}, [], []
    for field, measure in measured.items():
        label = LABELS.get(field, field)
        title = f"{label[0].upper()}{label[1:]}"
        test, described, sentence = compare_or_describe(
            sessions, field, dataset, f"session.{field}"
        )
        cells.append(described.assign(measure=label))
        with_value = (
            int(pd.to_numeric(sessions[field], errors="coerce").notna().sum())
            if field in sessions
            else 0
        )
        recorded = f"{with_value} of {len(sessions)} sessions"
        sentences.append(f"{title}, {recorded}: {sentence}")
        ident = measure["id"] if measure else None
        named = {"measureId": ident, "field": f"session.{field}", "measure": label}
        tests.append((named, test, sentence))
        if with_value:
            plots[field] = draw_people(
                sessions, field, dataset, title, f"session.{field}"
            )
        parts.append(
            Part(
                ident,
                measure_name(measure) if measure else title,
                sentence
                + f" Measured in {recorded}." * (0 < with_value < len(sessions)),
                field if with_value else "",
            )
        )

    tables = {
        "sessions": sessions.dropna(axis=1, how="all"),
        "per_condition": pd.concat(cells, ignore_index=True),
        "tests": test_rows(tests),
    }
    methods = METHODS
    if "durationMinutes" in measured:
        methods += TIME_METHODS
    if {"aiPrompts", "aiMinutes"} & set(measured):
        methods += AI_METHODS
    if {f"session.{field}" for field in measured} - WITHOUT_GAZE:
        methods += GAZE_METHODS
        tables["gaze_quality"] = pd.concat(
            [
                describe_cells(sessions, field).assign(quality=label)
                for field, label in QUALITY.items()
            ],
            ignore_index=True,
        )
    return RecipeResult(
        tables=tables,
        figures=plots,
        parts=tuple(parts),
        summary="\n\n".join(sentences),
        methods=methods + TEST_METHODS + more_methods(*(test for _, test, _ in tests)),
    )
