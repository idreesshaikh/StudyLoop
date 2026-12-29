"""What a questionnaire asks, which answers fit, and its scores.

The questions are rated on a scale, answered with one or several options, a number or
the participant's own words. StudyGaze asks them and computes the same from the same
cases (``platform/src/questionnaire/model.ts``, ``cases.json`` beside it).
"""

import math
import re
from collections.abc import Callable

OTHER = "other"
RIGHT = "right"
EACH_PICTURE = "each-picture"
#: The longest answer in a participant's own words.
LONGEST = 10_000


#: Languages questionnaires are often asked in, by their code.
LANGUAGES = dict(
    re.findall(
        r"(\w+):(\w+)",
        "af:Afrikaans ar:Arabic bg:Bulgarian bn:Bangla ca:Catalan cs:Czech da:Danish "
        "de:German el:Greek en:English es:Spanish et:Estonian eu:Basque fa:Persian "
        "fi:Finnish fil:Filipino fr:French ga:Irish gl:Galician he:Hebrew hi:Hindi "
        "hr:Croatian hu:Hungarian id:Indonesian is:Icelandic it:Italian ja:Japanese "
        "ko:Korean lt:Lithuanian lv:Latvian mi:Māori ms:Malay nb:Norwegian nl:Dutch "
        "pl:Polish pt:Portuguese ro:Romanian ru:Russian sk:Slovak sl:Slovenian "
        "sq:Albanian sr:Serbian sv:Swedish sw:Swahili ta:Tamil th:Thai tr:Turkish "
        "uk:Ukrainian ur:Urdu vi:Vietnamese zh:Chinese zu:Zulu",
    )
)


def language_name(code: str) -> str:
    return LANGUAGES.get(code, code)


def asks(item: dict) -> bool:
    """Whether an item is a question, not a page or a text to read."""
    return not item.get("page") and not item.get("passage")


def questions_of(items: list[dict]) -> list[dict]:
    """Everything that gets an answer: each question, or each statement of one that
    has several, with the scale or options they share. Of several statements, those with
    a right answer are the attention checks."""
    questions = []
    for item in filter(asks, items):
        shared = {k: v for k, v in item.items() if k != "rows"}
        for row in item.get("rows") or [{}]:
            question = {**shared, "lead": item["text"], **row}
            if item.get("rows") and "correct" not in row:
                question.pop("attention", None)
            questions.append(question)
    return questions


def question_text(question: dict) -> str:
    """A question as a table names it: a statement with what stands above it."""
    lead, text = question.get("lead", ""), question["text"]
    return text if lead in ("", text) else f"{lead} {text}"


def question_ids(survey: dict) -> set[str]:
    return {question["id"] for question in questions_of(survey["items"])}


def is_number(question: dict) -> bool:
    """Whether its answer is a number, which has a mean."""
    return "scale" in question or "number" in question


def words_id(ident: str) -> str:
    """Where the words of an "other" answer are kept."""
    return f"{ident}_{OTHER}"


def option_text(question: dict, ident: str) -> str:
    """The words of one of its options."""
    if ident == OTHER:
        return "Other"
    return next((o["text"] for o in question["options"] if o["id"] == ident), ident)


def point_text(scale: dict, value: float) -> str:
    """The words at one point of a scale, or its number where it has none."""
    ends = {scale["min"]: scale.get("lowLabel"), scale["max"]: scale.get("highLabel")}
    return ends.get(value) or (scale.get("labels") or {}).get(str(value)) or str(value)


def on_scale(scale: dict, value: object, between: bool = False) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not scale["min"] <= value <= scale["max"]:
        return False
    steps = (value - scale["min"]) / scale.get("step", 1)
    return between or math.isclose(steps, round(steps), abs_tol=1e-6)


def has_keys(scale: dict) -> bool:
    """Whether every answer has a key of its own, by which pictures are rated: a
    digit, or one of two arrows."""
    low, high, step = scale["min"], scale["max"], scale.get("step", 1)
    if high - low == step:
        return True
    return low >= 0 and high <= 9 and all(v == int(v) for v in (low, high, step))


def _option_ids(question: dict) -> list[str]:
    ids = [option["id"] for option in question["options"]]
    return [*ids, OTHER] if question.get("other") else ids


def fits(question: dict, value: object, between: bool = False) -> bool:
    """Whether an answer fits its question."""
    if "scale" in question:
        return on_scale(question["scale"], value, between)
    if "options" in question:
        ids = _option_ids(question)
        if not question.get("several"):
            return isinstance(value, str) and value in ids
        if not isinstance(value, list) or not value or len(set(value)) != len(value):
            return False
        alone = {option["id"] for option in question["options"] if option.get("alone")}
        return set(value) <= set(ids) and (len(value) == 1 or not alone & set(value))
    if "number" in question:
        limits = question["number"]
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and limits.get("min", -math.inf) <= value <= limits.get("max", math.inf)
        )
    return isinstance(value, str) and bool(value.strip()) and len(value) <= LONGEST


def _given(value: object) -> list:
    return [] if value is None else value if isinstance(value, list) else [value]


def shown_items(items: list[dict], responses: dict) -> list[dict]:
    """The items people saw after these answers. A page takes its questions with it."""
    hidden, page_hidden, shown = set(), False, []
    for item in items:
        rule = item.get("showIf")
        met = not rule or (
            rule["item"] not in hidden
            and any(
                value in rule["is"] for value in _given(responses.get(rule["item"]))
            )
        )
        if item.get("page"):
            page_hidden = not met
        if met and not page_hidden:
            shown.append(item)
        else:
            hidden |= {item["id"], *(row["id"] for row in item.get("rows") or [])}
    return shown


def _between(survey: dict) -> bool:
    """Ratings after each picture arrive as the session's mean over them, which can lie
    between two points."""
    return survey.get("timing") == EACH_PICTURE


def valid_answers(survey: dict, responses: object) -> bool:
    """Whether every answer fits the question it is to. Some can be missing."""
    return isinstance(responses, dict) and all(
        fits(question, responses[question["id"]], _between(survey))
        for question in questions_of(survey["items"])
        if question["id"] in responses
    )


def is_right(question: dict, value: object) -> bool:
    """Whether an answer is the right one: of several answers all right ones and no
    other."""
    right = question.get("correct")
    if isinstance(value, (int, float)) and isinstance(right, (int, float)):
        return value == right  # 2 and 2.0 are one number
    return value is not None and sorted(map(str, _given(value))) == sorted(
        map(str, _given(right))
    )


def _total(
    survey: dict, questions: list[dict], responses: dict, rule: str
) -> float | None:
    if rule == RIGHT:
        return sum(is_right(q, responses.get(q["id"])) for q in questions)
    values = []
    for question in questions:
        value = responses.get(question["id"])
        if not is_number(question) or not fits(question, value, _between(survey)):
            return None
        if question.get("reverse") and "scale" in question:
            value = question["scale"]["min"] + question["scale"]["max"] - value
        values.append(value)
    if not values:
        return None
    return sum(values) if rule == "sum" else sum(values) / len(values)


def score_survey(survey: dict, responses: dict) -> float | None:
    """The one score of a questionnaire that has one, once every question it rests on
    is answered. Reversed questions are turned round first."""
    scoring = survey["scoring"]
    rated = [
        question
        for question in questions_of(survey["items"])
        if "scale" in question and not question.get("attention")
    ]
    if scoring in ("none", "scales"):
        return None
    if scoring != "sus":
        return _total(survey, rated, responses, scoring)
    total = _total(survey, rated, responses, "sum")
    lowest = sum(question["scale"]["min"] for question in rated)
    return None if total is None else (total - lowest) * 2.5


def score_survey_scales(survey: dict, responses: dict) -> dict[str, float]:
    """The named scores, without those that miss an answer."""
    if survey.get("scoring") != "scales":
        return {}
    asked = {question["id"]: question for question in questions_of(survey["items"])}
    found = {}
    for group in survey.get("scales", []):
        questions = [asked[ident] for ident in group["items"] if ident in asked]
        value = _total(survey, questions, responses, group.get("rule", "mean"))
        if value is not None:
            found[group["id"]] = value
    return found


def missed_checks(survey: dict, responses: dict) -> list[dict]:
    """The attention checks that were answered wrongly or left out."""
    return [
        question
        for question in questions_of(shown_items(survey["items"], responses))
        if question.get("attention")
        and not is_right(question, responses.get(question["id"]))
    ]


def score_range(survey: dict, group: dict) -> tuple[float, float] | None:
    """The lowest and highest value a named score can have."""
    asked = {question["id"]: question for question in questions_of(survey["items"])}
    questions = [asked[ident] for ident in group["items"] if ident in asked]
    if group.get("rule") == RIGHT:
        return 0, len(questions)
    if not questions or any("scale" not in question for question in questions):
        return None
    ends = [(q["scale"]["min"], q["scale"]["max"]) for q in questions]
    low, high = sum(low for low, _ in ends), sum(high for _, high in ends)
    return (
        (low, high)
        if group.get("rule") == "sum"
        else (low / len(ends), high / len(ends))
    )


def _always_after(items: list[dict]) -> Callable[[str, str], bool]:
    """Whether one item always comes after another, also where pages change places. A
    page that closes the one before it stays behind it."""
    place, part, moving = {}, 0, []
    for item in items:
        if item.get("page") and "before" not in item:
            part += 1
            moving += [part] if item.get("random") else []
        place[item["id"]] = part

    def after(name: str, other: str) -> bool:
        own, its = place[name], place[other]
        return own == its or (moving[-1] if its in moving else its) < (
            moving[0] if own in moving else own
        )

    return after


def survey_errors(survey: dict) -> list[str]:
    """What keeps a questionnaire from being asked, beyond what the schema checks."""
    errors, earlier = [], {}
    ids = [
        ident
        for item in survey["items"]
        for ident in (
            item["id"],
            *([words_id(item["id"])] if item.get("other") else []),
            *(row["id"] for row in item.get("rows") or []),
        )
    ]
    if len(set(ids)) != len(ids):
        errors.append("duplicate item IDs")
    if not questions_of(survey["items"]):
        errors.append("a questionnaire needs a question")
    after = _always_after(survey["items"])
    for item in survey["items"]:
        name = item["id"]
        if not item["text"].strip() and not item.get("page") and not item.get("rows"):
            errors.append(f"{name}: a question needs words")
        if "conditions" in item and not item.get("passage"):
            errors.append(f"{name}: only a text to read can differ between conditions")
        if "before" in item and not item.get("page"):
            errors.append(f"{name}: only a page can close the page before it")
        if item.get("random") and not (
            "before" not in item
            if item.get("page")
            else item.get("rows") or "options" in item
        ):
            errors.append(f"{name}: has nothing that can come in a random order")
        options = [option["id"] for option in item.get("options") or []]
        if "options" in item and (
            len(set(options)) != len(options)
            or OTHER in options
            or len(options) + bool(item.get("other")) < 2
        ):
            errors.append(f"{name}: needs at least two different answers")
        limits = item.get("number") or {}
        if limits.get("min", -math.inf) >= limits.get("max", math.inf):
            errors.append(f"{name}: the highest number must be above the lowest")
        rule = item.get("showIf")
        if rule:
            asked = earlier.get(rule["item"])
            known = asked and (
                all(on_scale(asked["scale"], value) for value in rule["is"])
                if "scale" in asked
                else set(rule["is"]) <= set(_option_ids(asked))
                if "options" in asked
                else False
            )
            if not known:
                errors.append(
                    f"{name}: is shown after an answer that no earlier question has"
                )
            elif not after(name, rule["item"]):
                errors.append(
                    f"{name}: in a random order, the question it depends on can come "
                    "after it"
                )
        if item.get("attention") and not any(
            "correct" in question for question in questions_of([item])
        ):
            errors.append(f"{name}: an attention check needs its answer")
        for question in questions_of([item]):
            right = question.get("correct")
            if right is not None and not fits(question, right):
                errors.append(
                    f"{question['id']}: its right answer isn’t one of its own"
                )
        if asks(item) and not item.get("rows"):
            earlier[name] = item
    return errors
