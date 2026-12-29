"""Score declared instruments from captured responses, never trust a client score."""

import pandas as pd
from protocol.conduct import count
from protocol.design_card import outcome_name
from protocol.measures import (
    AREAS,
    RESULTS,
    answered,
    counted_answer,
    normalized_measures,
)
from protocol.questionnaires import score_survey, score_survey_scales

from analysis import figures
from analysis.core import Part, RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import (
    ONE_CONDITION_METHODS,
    UNIT_METHODS,
    compare_answers,
    compare_or_describe,
    draw_people,
    ends_of,
    more_methods,
    person_values,
    test_rows,
)

COMPARED_METHODS = (
    " Conditions are compared with the two-sided Wilcoxon signed-rank test "
    "(rank-biserial correlation) for the same people or the Mann-Whitney U test "
    "(Cliff's delta) for separate groups. A question with two answers, given once per "
    "person and condition, is compared with McNemar's exact test (difference in "
    "shares) for the same people or Fisher's exact test (odds ratio) for separate "
    f"groups.{UNIT_METHODS}"
)
AREA_METHODS = (
    " The share of gaze on an area is the time of the fixations whose centre lies in "
    "it, of the time of all fixations while it was there; it was looked at when at "
    "least one fixation fell on it. No margin is added around an area, so report how "
    "large the areas and the measured gaze error are."
)


@recipe(
    id="typed-measures",
    answers=["RQ-P1"],
    title="Questionnaires, results and areas",
)
def run(dataset: Dataset) -> RecipeResult:
    protocol = dataset.meta.get("protocol", {})
    instruments = {
        i["id"]: i for i in protocol.get("instruments", {}).get("surveys", [])
    }
    last = {}  # of what a session answered several times, the last counts
    for event in sorted(
        dataset.analysis_rows, key=lambda r: (r.get("ts") or "", r.get("seq") or 0)
    ):
        p = event.get("payload") or {}
        instrument = instruments.get(p.get("instrumentId"))
        if (
            event.get("type") not in {"survey_response", "pre_task_covariate"}
            or not instrument
        ):
            continue
        answers = answered(instrument, p)
        if answers is None:
            continue
        score = score_survey(instrument, answers)
        for measure in normalized_measures(protocol):
            if (
                measure["instrument"] != instrument["id"]
                or measure["analysisRecipe"] != "typed-measures"
            ):
                continue
            for field in measure["fields"]:
                if field.endswith(".score"):
                    value = score
                elif ".scoreGroups." in field:
                    group_id = field.split(".scoreGroups.", 1)[1]
                    value = score_survey_scales(instrument, answers).get(group_id)
                else:
                    value = answers.get(field.split(".responses.")[-1])
                key = (event["sessionId"], measure["id"], field)
                last.pop(key, None)  # a result can be taken out again
                if value is not None:
                    last[key] = {
                        "participantId": event["participantId"],
                        "condition": event["condition"],
                        "sessionId": event["sessionId"],
                        "ts": event.get("ts"),
                        "measureId": measure["id"],
                        "field": field,
                        "value": value,
                    }
    frame = pd.DataFrame(list(last.values()))
    tests, cells, parts, plots = [], [], [], {}
    declared = [
        (measure, field)
        for measure in normalized_measures(protocol)
        if measure["analysisRecipe"] == "typed-measures"
        for field in measure["fields"]
    ]
    for measure, field in declared:
        named = {"measureId": measure["id"], "field": field}
        name = outcome_name(measure, field, protocol)
        group = frame
        if last:
            group = frame[
                (frame["measureId"] == measure["id"]) & (frame["field"] == field)
            ]
        if group.empty:
            tests.append((named, None, "No values yet."))
            parts.append(Part(measure["id"], name, "No values yet."))
            continue
        several = len(measure["fields"]) > 1
        plot = measure["id"] + f"-{measure['fields'].index(field) + 1}" * several
        if answer := counted_answer(protocol, measure):
            test, desc, sentence = compare_answers(
                group, "value", dataset, field, answer
            )
            people = person_values(group, "value", field).items()
            plots[plot] = figures.grouped_bar_proportion(
                pd.DataFrame([{"condition": c, "share": v} for (_, c), v in people]),
                "share",
                dataset.conditions,
                title="",
                ylabel=f"{name}: “{answer}”",
                xlabel="",
            )
        else:
            # What a researcher enters can be counted in anything.
            unit = "" if measure["instrument"] == RESULTS else None
            test, desc, sentence = compare_or_describe(
                group, "value", dataset, field, unit=unit
            )
            ends = ends_of(instruments[measure["instrument"]], field)
            figure = draw_people(group, "value", dataset, name, field, ends=ends)
            if figure:
                plots[plot] = figure
        cells.append(desc.assign(**named))
        parts.append(Part(measure["id"], name, sentence, plot if plot in plots else ""))
        tests.append((named, test, sentence))
    tables = {"scores": frame, "tests": test_rows(tests)}
    if cells:
        tables["per_condition"] = pd.concat(cells, ignore_index=True)
    return RecipeResult(
        tables=tables,
        figures=plots,
        parts=tuple(parts),
        summary="\n\n".join(
            [
                f"{count(len(frame), 'value')} from "
                f"{count(frame['sessionId'].nunique() if last else 0, 'session')}.",
                *(f"{part.name}: {part.text}" for part in parts),
            ]
        ),
        methods="Answers are scored as the protocol says: reversed questions are "
        "turned round, then the questionnaire's scoring rule applies. Answers to "
        "another version of a questionnaire don't count."
        + (
            ONE_CONDITION_METHODS
            if len(protocol.get("conditions") or []) == 1
            else COMPARED_METHODS
        )
        + (AREA_METHODS if AREAS in instruments else "")
        + more_methods(*(test for _, test, _ in tests)),
    )
