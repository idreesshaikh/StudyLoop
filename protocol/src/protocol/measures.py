"""Typed measures and protocol-declared survey scoring. Legacy data is untyped."""

import re
import unicodedata

from protocol.assignment import arms, sessions_per_participant
from protocol.questionnaires import (
    EACH_PICTURE,
    fits,
    is_number,
    questions_of,
    valid_answers,
)
from protocol.versioning import version_record

STATEMENTS = "statements"
RESULTS = "results"
AREAS = "areas"
#: The questionnaires that no participant answers, and who does.
ANSWERED_BY = {RESULTS: "researcher", AREAS: "gaze"}
#: The highest number a researcher can enter when nothing says what it is.
HIGHEST = 100_000
#: Asked once per participant, before their first session or after their last.
ONCE = ("before-study", "after-study")
#: Asked before the work, so that it describes people, not what they did.
BEFORE = ("before-study", "pre-task")


def normalized_measures(protocol: dict) -> list[dict]:
    return [
        m
        if isinstance(m, dict)
        else {
            "id": f"legacy-{i + 1}",
            "construct": m,
            "instrument": None,
            "fields": [],
            "analysisRecipe": None,
            "legacy": True,
        }
        for i, m in enumerate(protocol.get("measures", []))
    ]


def counted_answer(protocol: dict, measure: dict) -> str | None:
    """The answer whose share is compared between conditions: "Yes", or "Passed" for
    tests. Only for a measure with two possible answers that every person gives once per
    condition; with more sessions a person's share is a number like any other."""
    each = max(map(len, arms(protocol).values()), default=1)
    if sessions_per_participant(protocol) > each:
        return None
    if measure["analysisRecipe"] == "two-proportion":
        return "Passed"
    surveys = (protocol.get("instruments") or {}).get("surveys") or []
    survey = next((s for s in surveys if s["id"] == measure["instrument"]), {})
    if survey.get("timing") == EACH_PICTURE:
        return None
    scales = {
        f"survey_response.responses.{question['id']}": question.get("scale")
        for question in questions_of(survey.get("items", []))
    }
    asked = [scales.get(field) or {} for field in measure["fields"]]
    if not asked or any((s.get("min"), s.get("max")) != (0, 1) for s in asked):
        return None
    return asked[0].get("highLabel") or "1"


def measures_answering(protocol: dict, rq: str, recipe: str) -> list[dict]:
    """The measures ``recipe`` analyses for a question: those that name it, and those
    that name none."""
    return [
        m
        for m in protocol.get("measures", [])
        if isinstance(m, dict)
        and m["analysisRecipe"] == recipe
        and m.get("rq", rq) == rq
    ]


def shipped_instruments() -> list[dict]:
    """Candidate instruments with explicit wording, licence and validation notes."""
    import json
    from importlib import resources

    return json.loads(
        resources.files("protocol")
        .joinpath("schema/survey-instruments.json")
        .read_text("utf-8")
    )


# The scales a study's own statements can have, by their number of answers, with the
# words at the ends unless the researcher types others.
AGREE = ("Strongly disagree", "Strongly agree")
ENDS = {2: ("No", "Yes"), 5: AGREE, 7: AGREE, 9: AGREE}


def own_statements(
    texts: list[str],
    per_picture: bool = False,
    points: int = 7,
    low: str = "",
    high: str = "",
) -> tuple[dict, dict]:
    """The questionnaire a study's own statements make, and the measure of its answers.

    StudyGaze writes the same questionnaire for the same statements (``surveysOf`` in
    its ``setup.ts``), so both have one hash and their answers belong together.
    """
    ends = (low.strip() or ENDS[points][0], high.strip() or ENDS[points][1])
    # Of two answers the second counts 1, so that their mean is its share.
    first = 0 if points == 2 else 1
    scale = {
        "min": first,
        "max": first + points - 1,
        "step": 1,
        "lowLabel": ends[0],
        "highLabel": ends[1],
    }
    items = _items([(text, scale) for text in texts], "statement")
    survey = {
        "id": STATEMENTS,
        "version": "1.0",
        "title": "Statements",
        "timing": EACH_PICTURE if per_picture else "post-task",
        "scoring": "none",
        "items": items,
    }
    if ends == AGREE:
        survey["instructions"] = "How much do you agree with each statement?"
    measure = {
        "id": STATEMENTS,
        "construct": "agreement with statements"
        if ends == AGREE
        else "answers to own questions",
        "instrument": STATEMENTS,
        "fields": [f"survey_response.responses.{item['id']}" for item in items],
        "analysisRecipe": "typed-measures",
    }
    return survey, measure


def question_name(text: str, texts: list[str]) -> str:
    """A question as a measure's name: without the explanation that follows it, unless
    another question begins the same way."""
    asked = re.match(r"(.+?[?？؟])\s", text)
    if asked and sum(other.startswith(asked[1]) for other in texts) == 1:
        return asked[1]
    return text.removesuffix(".")


def questionnaire_measures(survey: dict) -> list[dict]:
    """The measures a study's own questionnaire gives: one for each of its scores and
    each number that is in none of them. Without scores there is also one for all its
    numbers. The form offers the same (``measuresOf`` in ``questionnaire/model.ts``)."""
    ident, title = survey["id"], survey["title"]
    numbers = {
        question["id"]: question["text"]
        for question in questions_of(survey["items"])
        if is_number(question) and not question.get("attention")
    }
    groups = (survey.get("scales") or []) if survey["scoring"] == "scales" else []
    scored = {item for group in groups for item in group["items"]}
    each = [
        (
            f"{ident}_{item}",
            f"{title}: {question_name(text, list(numbers.values()))}",
            [f"responses.{item}"],
        )
        for item, text in numbers.items()
        if item not in scored
    ]
    if survey["scoring"] == "scales":
        found = [
            *(
                (
                    f"{ident}-{g['id']}",
                    title if g["label"] == title else f"{title}: {g['label']}",
                    [f"scoreGroups.{g['id']}"],
                )
                for g in groups
            ),
            *each,
        ]
    elif survey["scoring"] != "none":
        found = [(ident, title, ["score"])]
    else:
        parts = [part for *_, [part] in each]
        found = [(ident, title, parts)] if parts else []
        found += each if len(each) > 1 else []
    event = "pre_task_covariate" if survey["timing"] in BEFORE else "survey_response"
    return [
        {
            "id": measure,
            "construct": name,
            "instrument": ident,
            "fields": [f"{event}.{part}" for part in parts],
            "analysisRecipe": "typed-measures",
        }
        for measure, name, parts in found
    ]


def own_statements_in(protocol: dict) -> dict | None:
    """The questionnaire that lines of statements on one scale made, if the study has
    one. Made into anything else, it is a questionnaire like any other."""
    surveys = (protocol.get("instruments") or {}).get("surveys") or []
    asked = next((s for s in surveys if s.get("id") == STATEMENTS), None)
    measures = [m for m in protocol.get("measures") or [] if isinstance(m, dict)]
    if any(m.get("instrument") == STATEMENTS != m.get("id") for m in measures):
        return None  # some of them were chosen one by one
    scale = (asked or {}).get("items", [{}])[0].get("scale")
    points = scale["max"] - scale["min"] + 1 if scale else 0
    if points not in ENDS:
        return None
    made, _ = own_statements(
        [item["text"] for item in asked["items"]],
        asked["timing"] == EACH_PICTURE,
        points,
        scale["lowLabel"],
        scale["highLabel"],
    )
    same = version_record(made)["sha256"] == version_record(asked)["sha256"]
    return asked if same else None


def _highest_in(name: str) -> int:
    """The highest number that a result's own name states: "Score (out of 20)",
    "Score /20" or "Score (0 to 20)". StudyGaze reads it the same way."""
    found = re.search(r"\bout of (\d{1,5})\b", name, re.IGNORECASE) or re.search(
        r"(?:/|\b0 ?(?:to|[-–—])) ?(\d{1,5})(?: ?points)?\)?$", name, re.IGNORECASE
    )
    highest = int(found[1]) if found else 0
    return highest if highest > 1 else HIGHEST


def own_results(results: list[tuple[str, int]]) -> tuple[dict, list[dict]]:
    """What the researcher enters after each session, by its name and highest number,
    and a measure for each: a score, how many errors, or, with 1 as the highest,
    whether something happened. A name can state the highest number itself.

    StudyGaze has a box for each beside the session's video. It makes the same
    questionnaire of the same results (``surveysOf`` in its ``setup.ts``)."""
    items = _items(
        [
            (
                name,
                {
                    "min": 0,
                    "max": _highest_in(name) if highest == HIGHEST else highest,
                    "step": 1 if highest == 1 else 0.01,  # half points are common
                    "lowLabel": "No" if highest == 1 else "Lowest",
                    "highLabel": "Yes" if highest == 1 else "Highest",
                },
            )
            for name, highest in results
        ],
        "result",
    )
    return _not_asked(RESULTS, "Results", items, [item["text"] for item in items])


def own_areas(names: list[str]) -> tuple[dict, list[dict]]:
    """The study's areas of interest by name, and a measure for each: the share of the
    looking time that was spent on it or, for a name with a question mark, whether it
    was looked at.

    They are drawn in StudyGaze, on the study's pictures or a session's video, and
    StudyTrace measures them (``_looked`` in its ``studyloop_export.py``)."""
    items = _items(
        [
            (
                name,
                {
                    "min": 0,
                    "max": 1 if asks(name) else 100,
                    "step": 1 if asks(name) else 0.01,
                    "lowLabel": "No" if asks(name) else "Never",
                    "highLabel": "Yes" if asks(name) else "All the time",
                },
            )
            for name in names
        ],
        "area",
    )
    return _not_asked(AREAS, "Areas", items, [area_measure(name) for name in names])


def asks(name: str) -> bool:
    """Whether what is typed for a result or an area is a question: yes or no."""
    return name.rstrip().endswith(("?", "？", "؟"))


def area_measure(name: str) -> str:
    """What is measured on an area (``areaMeasure`` in manualProtocol.ts)."""
    if asks(name):
        return f"{name.rstrip().rstrip('?？؟').rstrip()} looked at?"
    return f"Share of gaze on {name}"


def _not_asked(
    ident: str, title: str, items: list[dict], names: list[str]
) -> tuple[dict, list[dict]]:
    """A questionnaire that no participant answers, and a measure for each item."""
    survey = {
        "id": ident,
        "version": "1.0",
        "title": title,
        "timing": "post-task",
        "answeredBy": ANSWERED_BY[ident],
        "scoring": "none",
        "items": items,
    }
    measures = [
        {
            "id": f"{ident}-{item['id']}",
            "construct": name,
            "instrument": ident,
            "fields": [f"survey_response.responses.{item['id']}"],
            "analysisRecipe": "typed-measures",
        }
        for item, name in zip(items, names, strict=True)
    ]
    return survey, measures


def _items(rows: list[tuple[str, dict]], fallback: str) -> list[dict]:
    """Questionnaire items with IDs made of their words."""
    items: dict[str, dict] = {}
    for text, scale in rows:
        plain = "".join(
            c
            for c in unicodedata.normalize("NFKD", text)
            if not unicodedata.category(c).startswith("M")
        )
        words = re.findall(r"[a-z0-9]+", plain.lower()) or [fallback]
        slug = ident = "_".join(words)[:40]
        number = 2
        while ident in items:
            ident = f"{slug}_{number}"
            number += 1
        items[ident] = {"id": ident, "text": text, "scale": scale}
    return list(items.values())


#: The analysis that relates each other measure to the main one.
RELATIONS = "correlation"


def relation_count(protocol: dict) -> int:
    """How many relations it tests: every number of the main measure with every number
    of the others."""
    numbers = {
        m["id"]: len(m.get("fields") or [m])
        for m in protocol.get("measures") or []
        if isinstance(m, dict)
    }
    main = numbers.pop(protocol.get("mainMeasure"), 1)
    return max(1, main * sum(numbers.values()))


def relates(protocol: dict) -> bool:
    """Whether a study asks how its other measures go with the main one."""
    plan = protocol.get("analysisPlan") or []
    return any(RELATIONS in (entry.get("recipes") or []) for entry in plan)


def not_compared(survey: dict, protocol: dict) -> str | None:
    """Why this questionnaire's answers can't be compared between the conditions."""
    conditions = protocol.get("conditions") or []
    if len(conditions) < 2:
        return None
    within = (protocol.get("participants") or {}).get("design") == "within-subjects"
    if survey["timing"] in ONCE and within:
        return (
            "participants are asked once, so their answers can't differ between the "
            "conditions they all work in"
        )
    if set(conditions) - set(survey.get("conditions") or conditions):
        return "it isn't asked in every condition, so it can't be compared between them"
    # Nobody does a task twice while there are enough of them.
    enough = len(conditions) <= len(protocol.get("tasks") or [])
    if within and enough and 0 < len(survey.get("tasks") or []) < len(conditions):
        return (
            "it is asked with fewer tasks than there are conditions, so nobody answers "
            "it in all of them"
        )
    return None


def is_asked(survey: dict, condition: str | None, task: str | None) -> bool:
    """Whether every such session has this questionnaire. What is asked once is only in
    one of a participant's sessions."""
    return survey["timing"] not in ONCE and all(
        not survey.get(names) or name in survey[names]
        for names, name in (("conditions", condition), ("tasks", task))
    )


def answered(instrument: dict, payload: dict) -> dict | None:
    """A recorded questionnaire's answers, if they are to this very version of it.
    Questions can be left out, and one without an answer has none here.

    Results and areas go by those the study has now, which can be added to later: each
    counts by itself, whichever others there were at the time."""
    responses = payload.get("responses")
    if payload.get("instrumentId") != instrument["id"] or not isinstance(
        responses, dict
    ):
        return None
    if instrument.get("answeredBy"):
        return {
            question["id"]: responses[question["id"]]
            for question in questions_of(instrument["items"])
            if fits(question, responses.get(question["id"]))
        }
    same = (
        payload.get("instrumentVersion") == instrument["version"]
        and payload.get("instrumentHash") == version_record(instrument)["sha256"]
    )
    return responses if same and valid_answers(instrument, responses) else None
