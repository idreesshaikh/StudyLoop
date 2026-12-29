"""One value per session, then per participant: the rule every analysis shares."""

import math
from collections import defaultdict

from protocol.design_card import RULES, SCORING, TIME_FIELD, answer_text, right_text
from protocol.measures import ONCE, answered
from protocol.questionnaires import (
    OTHER,
    language_name,
    missed_checks,
    option_text,
    question_text,
    questions_of,
    score_survey,
    score_survey_scales,
    words_id,
)

SURVEY_EVENTS = ("survey_response", "pre_task_covariate")
PASSED = "task_outcome.passed"


def outcome_unit(field: str | None, scale: str = "raw") -> str | None:
    """What a difference in an outcome is in, as Data shows it.

    Work is recorded in milliseconds but shown and planned in minutes; the
    length of a fixation stays in milliseconds."""
    if not field or scale != "raw":
        return None
    if field == "session.fixationMedianMs":
        return "milliseconds"
    if field.endswith(("Ms", "Minutes")):
        return "minutes"
    if field == "session.aiPrompts":
        return "prompts"
    if field.endswith("PerHour"):
        return "per hour"
    if field.endswith("Pct") or field.startswith("survey_response"):
        return "points"
    return None


def session_value(field: str, values: list[float]) -> float:
    """
    One number for a session from its recorded ones, in time order: the first time to
    pass, the last test run and the last complete answer to a survey, and the mean of
    anything else.
    """
    if field == TIME_FIELD:
        return values[0]
    if field == PASSED or field.startswith(SURVEY_EVENTS):
        return values[-1]
    return sum(values) / len(values)


def _finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _question_columns(question: dict, answers: dict, entered: bool):
    """One question's columns: name, value and answers. An option that was chosen is
    told by its words; where people can choose several, each has a column."""
    ident, right = question["id"], question.get("correct")
    value = answers.get(ident)
    if question.get("several"):
        ids = [option["id"] for option in question["options"]]
        for option in [*ids, OTHER] if question.get("other") else ids:
            chosen = None if value is None else int(option in value)
            words = f"1 if “{option_text(question, option)}” was chosen, else 0"
            if option in (right or []):
                words += "; right"
            yield f"{ident}_{option}", chosen, words
    else:
        if "options" in question and value is not None:
            value = option_text(question, value)
        how = answer_text(question, entered)
        if question.get("reverse"):
            how += "; reversed only in the scores"
        if right is not None:
            how += f"; right: {right_text(question, right)}"
        yield ident, value, how
    if question.get("other"):
        yield f"{ident}_{OTHER}_words", answers.get(words_id(ident)), "What “Other” was"


def answer_columns(survey: dict, answers: dict) -> list[tuple[str, object, str, str]]:
    """
    Everything one filled-in questionnaire says: the column it has in a table of
    sessions, its value, what was asked and how it was answered. StudyTrace's tables
    have the same columns (``study_tables.py``).
    """
    prefix, asked = survey["id"].replace("-", "_"), questions_of(survey["items"])
    ids = {question["id"] for question in asked}
    columns = []

    def named(key: str) -> str:
        key = key.replace("-", "_")  # a question named after its questionnaire keeps it
        return key if key.startswith(f"{prefix}_") else f"{prefix}_{key}"

    def add(key: str, value: object, what: str, how: str) -> None:
        columns.append((named(key), value, what, how))

    if survey["scoring"] not in ("none", "scales"):
        add("score", score_survey(survey, answers), "Score", SCORING[survey["scoring"]])
    scores = score_survey_scales(survey, answers)
    for group in survey.get("scales") or []:
        key = f"{group['id']}_score" if group["id"] in ids else group["id"]
        rule = RULES[group.get("rule", "mean")]
        rests = f"{rule} {', '.join(map(named, group['items']))}"
        add(key, scores.get(group["id"]), group["label"], rests[0].upper() + rests[1:])
    if any(question.get("attention") for question in asked):
        missed = len(missed_checks(survey, answers))
        add(
            "checks_missed",
            missed,
            "Attention checks",
            "How many were wrong or left out",
        )
    for question in asked:
        for name, value, how in _question_columns(
            question, answers, bool(survey.get("answeredBy"))
        ):
            add(name, value, question_text(question), how)
    return columns


def session_values(rows: list[dict], protocols: list[dict]) -> dict[str, dict]:
    """
    What a session has one value of, by the column it gets in a table of sessions: the
    first time to a passing test and the last test run's verdict, what StudyGaze
    measured over the whole session, and the scores and answers of its last
    questionnaires. What a participant is asked once stands with all their sessions.
    ``protocols`` are the current version and all others the sessions ran under.
    """
    surveys = [
        survey
        for protocol in protocols
        for survey in (protocol.get("instruments") or {}).get("surveys") or []
    ]
    sessions: dict[str, dict] = defaultdict(dict)
    once: dict[str, dict] = defaultdict(dict)
    people = {}
    for row in sorted(rows, key=lambda r: (r.get("ts") or "", r.get("seq") or 0)):
        payload, values = row.get("payload") or {}, sessions[row["sessionId"]]
        people[row["sessionId"]] = row.get("participantId")
        # An editor's event has a programming language there.
        asked = row["type"] == "session" or row["type"] in SURVEY_EVENTS
        if asked and (language := payload.get("language")):
            values["language"] = language_name(language)
        if row["type"] == "session":
            values |= {
                name: value
                for name, value in payload.items()
                if _finite(value) and name not in ("schemaVersion", "protocolVersion")
            }
            values |= {k: payload[k] for k in ("place", "gazeSource") if payload.get(k)}
        elif row["type"] == "task_outcome":
            if _finite(payload.get("firstGreenMs")):
                values.setdefault("firstGreenMs", payload["firstGreenMs"])
            if isinstance(payload.get("passed"), bool) and payload.get("total") != 0:
                values["passed"] = payload["passed"]
        elif row["type"] in SURVEY_EVENTS:
            for survey in surveys:
                if (answers := answered(survey, payload)) is not None:
                    break
            else:
                continue
            if survey["timing"] in ONCE:
                values = once[row.get("participantId")]
            for column, value, *_ in answer_columns(survey, answers):
                values.pop(column, None)  # a result can be taken out again
                if value is not None:
                    values[column] = value
    return {
        session: values | once.get(people[session], {})
        for session, values in sessions.items()
    }


def participant_outcomes(
    rows: list[dict],
    protocol: dict,
    field: str,
    instrument_id: str | None = None,
    scale: str = "raw",
) -> dict:
    """
    ``{(participant, condition): value}``: a person's sessions in one condition count
    equally, however often each session recorded the outcome.
    """
    event_type, path = field.split(".", 1)
    instruments = {
        i["id"]: i for i in protocol.get("instruments", {}).get("surveys", [])
    }
    sessions = defaultdict(list)
    for row in sorted(rows, key=lambda r: (r.get("ts") or "", r.get("seq") or 0)):
        if row.get("type") != event_type:
            continue
        payload = row.get("payload") or {}
        if event_type in SURVEY_EVENTS:
            inst = instruments.get(instrument_id)
            answers = answered(inst, payload) if inst else None
            if answers is None:
                continue
            if path == "score":
                value = score_survey(inst, answers)
            elif path.startswith("scoreGroups."):
                value = score_survey_scales(inst, answers).get(path.split(".", 1)[1])
            else:
                value = {**payload, "responses": answers}
                for key in path.split("."):
                    value = value.get(key) if isinstance(value, dict) else None
        else:
            value = payload
            for key in path.split("."):
                value = value.get(key) if isinstance(value, dict) else None
            if (
                field == PASSED
                and isinstance(value, bool)
                and payload.get("total") != 0
            ):
                value = int(value)
        session = (
            row.get("participantId"),
            row.get("condition"),
            row.get("sessionId"),
        )
        if not _finite(value):
            if event_type in SURVEY_EVENTS:  # a result can be taken out again
                sessions.pop(session, None)
            continue
        if scale == "log":
            if value <= 0:
                continue
            value = math.log(value)
        sessions[session].append(value)
    people = defaultdict(list)
    for (pid, condition, _), recorded in sessions.items():
        if pid:
            people[(pid, condition)].append(session_value(field, recorded))
    return {key: sum(vals) / len(vals) for key, vals in people.items()}
