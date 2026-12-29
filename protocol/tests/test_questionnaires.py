"""StudyLoop and StudyGaze read one set of cases, so that both see the same questions,
accept the same answers and compute the same scores."""

import copy
import json
from pathlib import Path

import pytest
from protocol.design_card import surveys_markdown
from protocol.loader import load_protocol, validate_protocol
from protocol.measures import questionnaire_measures, shipped_instruments
from protocol.versioning import version_record

from protocol import questionnaires as q

ROOT = Path(__file__).parents[2]
CASES = json.loads((ROOT / "platform/src/questionnaire/cases.json").read_text("utf-8"))
SURVEY = CASES["survey"]


def _study(survey: dict) -> dict:
    """A study without StudyCode that asks it."""
    study = load_protocol(ROOT / "protocol/examples/planner-v6.yaml")
    study = copy.deepcopy(study) | {"protocolVersion": 7}
    study["instruments"] = {
        "recorders": ["screen"],
        "surveys": [*study["instruments"]["surveys"], survey],
    }
    return study


@pytest.mark.parametrize("case", CASES["answers"], ids=lambda case: case["name"])
def test_answers_are_checked_and_scored_as_studygaze_does(case):
    given = case["responses"]
    shown = q.questions_of(q.shown_items(SURVEY["items"], given))
    counted = {}
    for question in shown:
        ident, words = question["id"], q.words_id(question["id"])
        if ident in given:
            counted[ident] = given[ident]
        if words in given and q.OTHER in given.get(ident, []):
            counted[words] = given[words].strip()
    assert q.valid_answers(SURVEY, counted) is (case["checked"] is not None)
    if case["checked"] is None:
        return
    assert counted == case["checked"]
    assert q.score_survey_scales(SURVEY, counted) == case["scores"]
    assert [m["id"] for m in q.missed_checks(SURVEY, counted)] == case["missed"]


@pytest.mark.parametrize("case", CASES["wrong"], ids=lambda case: case["name"])
def test_a_questionnaire_that_can_not_be_asked_is_refused(case):
    survey = {**SURVEY, "scoring": "none", **case["change"]}
    del survey["scales"], survey["translations"]
    assert q.survey_errors(survey)


def test_only_what_people_read_can_differ_between_conditions():
    study = _study(SURVEY)
    one, *_ = study["conditions"]
    items = [
        {"id": "first", "text": "Is it real?", "write": "line"},
        {"id": "again", "text": "", "page": True, "before": "closed"},
        {"id": "advice", "text": "The AI says no.", "passage": True},
        {"id": "why", "text": "No detail.", "passage": True, "conditions": [one]},
        {"id": "second", "text": "And now?", "write": "line"},
    ]
    survey = {**SURVEY, "items": items, "scoring": "none"}
    del survey["scales"], survey["translations"]
    study["instruments"]["surveys"][-1] = survey
    assert [e for e in validate_protocol(study) if "about-you" in e] == []
    lines = "\n".join(surveys_markdown({**study, "instruments": [survey]}))
    assert "| 1 | Is it real?" in lines
    assert (
        "|  | The AI says no. | A text to read | "
        "the answers before can't be changed any more |" in lines
    )
    assert f"|  | No detail. | A text to read | only under {one} |" in lines
    assert "| 2 | And now?" in lines
    items[3]["conditions"] = ["Nowhere"]
    assert any("undeclared condition" in e for e in validate_protocol(study))
    for wrong in ({"conditions": [one]}, {"before": "closed"}):
        asked = {**survey, "items": [items[0] | wrong]}
        assert len(q.survey_errors(asked)) == 1


def test_pages_statements_and_answers_can_come_in_a_random_order():
    yes = {"options": [{"id": "1", "text": "Yes"}, {"id": "2", "text": "No"}]}
    sure = {"min": 1, "max": 5, "lowLabel": "No", "highLabel": "Yes"}
    page = {"text": "", "page": True, "random": True}
    items = [
        {"id": "first", "text": "Do you use an AI?", **yes},
        {"id": "case_1", **page},
        {"id": "a", "text": "Is it real?", **yes, "random": True},
        {"id": "again", "text": "", "page": True, "before": "closed"},
        {"id": "b", "text": "And now?", **yes, "showIf": {"item": "a", "is": ["1"]}},
        {"id": "case_2", **page, "showIf": {"item": "first", "is": ["1"]}},
        {
            "id": "c",
            "text": "How sure are you?",
            "scale": sure,
            "random": True,
            "rows": [{"id": "c_1", "text": "Now"}, {"id": "c_2", "text": "Later"}],
        },
        {"id": "end", "text": "", "page": True},
        {
            "id": "d",
            "text": "Why?",
            "write": "line",
            "showIf": {"item": "a", "is": ["2"]},
        },
    ]
    study = _study(SURVEY)
    survey = {**SURVEY, "items": items, "scoring": "none"}
    del survey["scales"], survey["translations"]
    study["instruments"]["surveys"][-1] = survey
    assert [e for e in validate_protocol(study) if "about-you" in e] == []
    lines = "\n".join(surveys_markdown({**study, "instruments": [survey]}))
    assert (
        "this page and the others marked so come in a random order; "
        "its answers come in a random order |" in lines
    )
    assert lines.count("its statements come in a random order") == 1
    for place, wrong in (
        (3, {"random": True}),  # it stays behind the page it closes
        (8, {"random": True}),  # nothing in it has an order
        (4, {"showIf": {"item": "c", "is": [1]}}),
        (5, {"showIf": {"item": "a", "is": ["1"]}}),
    ):
        changed = [i | wrong if n == place else i for n, i in enumerate(items)]
        assert len(q.survey_errors({**survey, "items": changed})) == 1, wrong


def test_an_attention_check_can_stand_among_the_statements_of_a_table():
    agree = {"min": 1, "max": 5, "lowLabel": "No", "highLabel": "Yes"}
    rows = [
        {"id": "a", "text": "I plan ahead."},
        {"id": "read", "text": "Choose 2 here.", "correct": 2},
    ]
    table = {"id": "t", "text": "", "scale": agree, "attention": True, "rows": rows}
    survey = {**SURVEY, "items": [table], "scoring": "mean"}
    del survey["scales"], survey["translations"]
    assert q.survey_errors(survey) == []
    assert q.score_survey(survey, {"a": 4, "read": 5}) == 4
    assert [m["id"] for m in q.missed_checks(survey, {"a": 4, "read": 5})] == ["read"]
    assert q.missed_checks(survey, {"a": 4, "read": 2.0}) == []
    table["rows"] = rows[:1]
    assert q.survey_errors(survey) == ["t: an attention check needs its answer"]


def test_its_numbers_can_be_chosen_as_measures():
    given = [
        {"id": measure["id"], "name": measure["construct"]}
        for measure in questionnaire_measures(SURVEY)
    ]
    assert given == CASES["measures"]
    plain = {**SURVEY, "timing": "post-task", "scoring": "none"}
    named = [{**SURVEY["scales"][0], "label": SURVEY["title"]}]
    first = questionnaire_measures({**SURVEY, "scales": named})[0]
    assert first["construct"] == SURVEY["title"], "its name isn't said twice"
    whole, *each = questionnaire_measures(plain)
    assert (whole["id"], whole["construct"]) == ("about-you", "About you")
    assert "survey_response.responses.trust_1" in whole["fields"]
    assert not any("reading" in field for field in whole["fields"])  # only a check
    assert [field for one in each for field in one["fields"]] == whole["fields"]
    assert "about-you_age" in {one["id"] for one in each}
    asked = {**plain, "items": CASES["unscored"]["items"]}
    names = [
        {"id": m["id"], "name": m["construct"]} for m in questionnaire_measures(asked)
    ]
    assert names == CASES["unscored"]["measures"]
    lone = [next(item for item in SURVEY["items"] if item["id"] == "age")]
    (one,) = questionnaire_measures({**plain, "items": lone})
    assert (one["id"], one["construct"]) == ("about-you", "About you")


def test_both_apps_have_the_library_questionnaires():
    copied = (ROOT / "platform/src/questionnaire/library.json").read_text("utf-8")
    assert json.loads(copied) == shipped_instruments()


def test_a_protocol_holds_every_kind_of_question():
    study = _study(SURVEY)
    assert [e for e in validate_protocol(study) if "about-you" in e] == []
    # Asked once, an answer can't differ between the conditions one person works in.
    once = {
        **study,
        "measures": [*study["measures"], questionnaire_measures(SURVEY)[0]],
    }
    compared = [e for e in validate_protocol(once) if "asked once" in e]
    assert bool(compared) is (study["participants"]["design"] == "within-subjects")
    # StudyCode shows ratings only, so a study that uses it can't ask this one.
    coding = load_protocol(ROOT / "protocol/examples/planner-v6.yaml")
    coding = copy.deepcopy(coding)
    coding["instruments"]["surveys"].append(SURVEY)
    assert any("Everything else needs" in e for e in validate_protocol(coding))


@pytest.mark.parametrize(
    ("asked", "wrong"),
    [
        ({"tasks": ["read"]}, "fewer tasks than there are conditions"),
        ({"tasks": ["read", "code"]}, None),
        ({"tasks": ["gone"]}, "undeclared task"),
        ({"tasks": ["read"], "timing": "before-study"}, "asked once, so not with"),
        ({"conditions": ["A"]}, "isn't asked in every condition"),
        ({"conditions": ["A", "B"]}, None),
        ({}, None),
    ],
)
def test_a_questionnaire_can_be_for_some_tasks_or_conditions(asked, wrong):
    survey = {**SURVEY, "timing": "post-task", **asked}
    (measure, *_) = questionnaire_measures(survey)
    study = {
        **_study(survey),
        "conditions": ["A", "B"],
        "tasks": [{"id": i, "title": i} for i in ("read", "code", "test")],
        "measures": [measure],
    }
    study["participants"] = {**study["participants"], "design": "within-subjects"}
    said = [
        e
        for e in validate_protocol(study)
        if survey["id"] in e and ("ask" in e or "undeclared" in e)
    ]
    assert (wrong is None and not said) or any(wrong in e for e in said), said


@pytest.mark.parametrize(
    ("scale", "keys"),
    [
        ({"min": 1, "max": 7}, True),
        ({"min": 0, "max": 9}, True),
        ({"min": 0, "max": 20, "step": 20}, True),  # two answers: the arrow keys
        ({"min": 1, "max": 10}, False),
        ({"min": 1, "max": 5, "step": 0.5}, False),
        ({"min": -3, "max": 3}, False),
    ],
)
def test_a_picture_is_rated_with_one_key(scale, keys):
    rated = {
        "id": "liked",
        "text": "I like it",
        "scale": {"lowLabel": "No", "highLabel": "Yes", **scale},
    }
    survey = {
        "id": "looks",
        "version": "1.0",
        "title": "Looks",
        "items": [rated],
        "timing": "each-picture",
        "scoring": "none",
    }
    refused = [e for e in validate_protocol(_study(survey)) if "one key" in e]
    assert bool(refused) is not keys


def test_the_mean_over_the_pictures_makes_a_score_too():
    scale = {"min": 1, "max": 7, "lowLabel": "Not at all", "highLabel": "Very much"}
    survey = {
        "id": "looks",
        "version": "1.0",
        "title": "Looks",
        "timing": "each-picture",
        "items": [
            {"id": "liked", "text": "I like it", "scale": scale},
            {"id": "dull", "text": "It is dull", "scale": scale, "reverse": True},
        ],
        "scales": [{"id": "liking", "label": "Liking", "items": ["liked", "dull"]}],
    }
    means = {"liked": 4.5, "dull": 2.25}  # over several pictures: between two points
    scored = {**survey, "scoring": "scales"}
    assert q.score_survey_scales(scored, means) == {"liking": (4.5 + 8 - 2.25) / 2}
    assert q.score_survey({**survey, "scoring": "mean"}, means) == (4.5 + 8 - 2.25) / 2
    assert not q.score_survey_scales({**scored, "timing": "post-task"}, means)


def test_a_questionnaire_can_come_during_a_session():
    def wrong(survey):
        return [e for e in validate_protocol(_study(survey)) if "surveys" in e]

    survey = {**SURVEY, "timing": "during-task", "minutes": 45}
    assert not wrong(survey)
    assert "during each session, 45 minutes after its start" in "\n".join(
        surveys_markdown({"instruments": [survey]})
    )
    at_once = {**survey, "minutes": 0}  # the questions are the task itself
    assert not wrong(at_once)
    assert "during each session, from its start" in "\n".join(
        surveys_markdown({"instruments": [at_once]})
    )
    for change in ({"timing": "post-task"}, {"minutes": -1}, {"minutes": 1.5}):
        assert wrong({**survey, **change}), change
    del survey["minutes"]
    assert not wrong(survey)


def test_a_translation_does_not_make_another_questionnaire():
    german = {**SURVEY, "translations": {"de": {"/title": "Zu Ihnen"}}}
    assert version_record(SURVEY)["sha256"] == version_record(german)["sha256"]
    assert version_record(SURVEY)["sha256"] == CASES["hash"]


def test_the_design_card_words_every_question_with_its_answers():
    text = "\n".join(surveys_markdown({"instruments": [SURVEY]}))
    for words in (
        "once, before the first session, in English and German",
        "Care is the mean of items 4 and 5; Effort is the sum of items 4 and 6; Right "
        "answers is the number of right answers to items 8 to 10.",
        "Any of: A chatbot; A search engine; None of these; other, in their own words",
        "A number from 18 to 99 years",
        "How much do you agree? I believe it at once",
        "1 (Not at all) to 5 (Completely); 3 (Partly)",
        "only after “A chatbot” to “Which tools do you use?”",
        "attention check; right: 3",
        "right: The sender and The key",
    ):
        assert words in text, words
