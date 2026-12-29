"""What a questionnaire asks and which answers it can have, from the plan a session was recorded with (``surveys``, the
format StudyLoop and StudyGaze share)."""

import re

ONCE = ("before-study", "after-study")  # asked once per participant
OTHER = "other"
#: Languages questionnaires are often asked in, by their code.
LANGUAGES = dict(
    re.findall(
        r"(\w+):(\w+)",
        "af:Afrikaans ar:Arabic bg:Bulgarian bn:Bangla ca:Catalan cs:Czech da:Danish de:German el:Greek en:English "
        "es:Spanish et:Estonian eu:Basque fa:Persian fi:Finnish fil:Filipino fr:French ga:Irish gl:Galician he:Hebrew "
        "hi:Hindi hr:Croatian hu:Hungarian id:Indonesian is:Icelandic it:Italian ja:Japanese ko:Korean lt:Lithuanian "
        "lv:Latvian mi:Māori ms:Malay nb:Norwegian nl:Dutch pl:Polish pt:Portuguese ro:Romanian ru:Russian sk:Slovak "
        "sl:Slovenian sq:Albanian sr:Serbian sv:Swedish sw:Swahili ta:Tamil th:Thai tr:Turkish uk:Ukrainian ur:Urdu "
        "vi:Vietnamese zh:Chinese zu:Zulu",
    )
)


def language(code: str) -> str:
    return LANGUAGES.get(code, code)


def join(text: str, more: str) -> str:
    """Two sentences as one text: the first one's end is there already or is a full stop."""
    return f"{text}{'' if text[-1:] in '.?!:…' else '.'} {more}" if text else more


def questions(survey: dict) -> dict[str, dict]:
    """Its questions by their ID in the data. Each statement of a set is one, with the words and answers they share."""
    return {
        row.get("id", item["id"]): {**item, **row, "text": join(item["text"], row["text"]) if row else item["text"]}
        for item in survey.get("items") or []
        if not item.get("page") and not item.get("passage")
        for row in item.get("rows") or [{}]
    }


def scored(survey: dict, given: dict) -> dict:
    """The scores that a questionnaire's ratings make, as StudyLoop counts them: one ``score``, or ``scores`` by their
    names. One that misses an answer isn't there."""
    asked = questions(survey)

    def total(names: list, rule: str | None) -> float | None:
        values = []
        for name in names:
            scale = asked.get(name, {}).get("scale")
            if not scale or name not in given:
                return None
            values.append(scale["min"] + scale["max"] - given[name] if asked[name].get("reverse") else given[name])
        return round(sum(values) / (1 if rule == "sum" else len(values)), 4) if values else None

    rule = survey.get("scoring")
    if rule == "scales":
        named = {
            one["id"]: total(one["items"], one.get("rule")) for one in survey["scales"] if one.get("rule") != "right"
        }
        return {"scores": {name: value for name, value in named.items() if value is not None}}
    rated = [name for name, one in asked.items() if "scale" in one and not one.get("attention")]
    score = total(rated, "sum" if rule == "sus" else rule) if rule in ("mean", "sum", "sus") else None
    if score is not None and rule == "sus":
        score = round((score - sum(asked[name]["scale"]["min"] for name in rated)) * 2.5, 4)
    return {} if score is None else {"score": score}


def options(question: dict) -> dict[str, str]:
    """The answers people choose from, by their ID."""
    found = {option["id"]: option["text"] for option in question.get("options") or []}
    return found | ({OTHER: "Other"} if question.get("other") else {})


def points(scale: dict) -> list[tuple[float, str]]:
    """The points of a scale that have words, lowest first."""
    between = [(float(point), words) for point, words in (scale.get("labels") or {}).items()]
    inside = sorted((int(p) if p.is_integer() else p, words) for p, words in between if scale["min"] < p < scale["max"])
    return [(scale["min"], scale["lowLabel"]), *inside, (scale["max"], scale["highLabel"])]
