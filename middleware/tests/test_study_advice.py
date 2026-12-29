"""What the assistant asks, fills in and warns about, whatever the model says."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest
from analysis.power import people_to_relate, weakest_relation
from middleware.study_advice import TOPICS, concerns, next_topic, people_for, settle
from middleware.study_plan import Plan

from middleware import study_advice


def _plan(**values) -> Plan:
    return Plan(values=values)


TASKS = [
    {"description": "Find the opening hours", "minutes": 10},
    {"description": "Renew a book", "minutes": 10},
]


def test_whatever_somebody_answers_the_questions_come_to_an_end():
    """No topic is asked about twice, so no conversation can go round in circles."""
    for answered in itertools.product((True, False), repeat=len(TOPICS)):
        plan = Plan()
        asked = []
        while topic := next_topic(plan):
            asked.append(topic.name)
            plan.notes["asked"] = list(asked)
            if answered[[t.name for t in TOPICS].index(topic.name)]:
                plan.values.update(
                    {
                        "goal": {"researchQuestions": ["Is it better?"]},
                        "comparison": {"conditions": ["old", "new"]},
                        "people": {"plannedParticipants": 20},
                        "outcome": {"measureIds": ["E14"]},
                        "task": {"tasks": TASKS},
                    }.get(topic.name, {})
                )
                if topic.name == "spoils":
                    plan.notes["spoils"] = "no"
        assert len(set(asked)) == len(asked)


def test_a_condition_without_an_ai_is_watched_and_not_asked_about_trust():
    def said(*measures, without=("Without AI",)):
        draft = {
            "conditions": ["With AI", "Without AI"],
            "controlConditions": list(without),
            "measures": [{"id": ident, "construct": ident} for ident in measures],
        }
        return " ".join(f"{c.text} {c.fix}" for c in concerns(draft))

    assert "“Without AI” may use an AI anyway" in said("E14")
    assert "Also count the prompts to the AI" in said("E14")
    assert "anyway" not in said("E14", "E17") + said("S32") + said("E14", without=())
    assert "no AI to trust" in said("S46", "E17")
    assert "trust" not in said("E17") + said("S46", without=())


def test_a_researcher_who_wants_a_draft_is_asked_nothing_more():
    assert next_topic(Plan(notes={"handedOver": True})) is None


@pytest.mark.parametrize(
    ("conditions", "within", "people"),
    [(2, True, 34), (3, True, 48), (4, True, 52), (2, False, 128), (3, False, 258)],
)
def test_people_for_a_medium_difference(conditions, within, people):
    """Brysbaert (2019), table 1: 34 within and 2 x 64 between for d = .5. With more
    conditions each pair is tested at 5% divided by the number of pairs."""
    assert people_for(conditions, within) == people


def test_the_smallest_noticeable_difference_shrinks_with_more_people():
    sizes = [study_advice.noticeable(n, 2, True) for n in (12, 20, 34)]
    assert [round(size, 2) for size in sizes] == [0.89, 0.66, 0.5]


def test_everyone_does_everything_unless_one_condition_spoils_the_next():
    plan = _plan(conditions=["old", "new"])
    plan.notes["spoils"] = "no"
    settle(plan, finish=False)
    assert plan.values["design"] == "within-subjects"
    assert plan.values["counterbalanced"] is True

    plan = _plan(conditions=["lesson A", "lesson B"])
    plan.notes["spoils"] = "yes"
    settle(plan, finish=True)
    assert plan.values["design"] == "between-subjects"
    assert plan.values["plannedParticipants"] == 128
    assert "counterbalanced" not in plan.values


def test_the_researchers_own_choices_stand():
    plan = _plan(conditions=["old", "new"], design="between-subjects")
    plan.values |= {"plannedParticipants": 20, "sessionMinutes": 30, "tasks": TASKS}
    plan.notes["spoils"] = "no"
    settle(plan, finish=True)
    assert plan.values["design"] == "between-subjects"
    assert plan.values["plannedParticipants"] == 20
    assert plan.values["sessionMinutes"] == 30
    assert plan.values["tasks"] == TASKS


def test_results_need_studygaze():
    """StudyCode asks only the participant, so nobody could enter them."""
    plan = _plan(measureIds=["E1"], results=[{"name": "Bugs left", "highest": 9}])
    settle(plan, finish=False)
    assert "results" not in plan.values
    assert plan.notes["notMeasured"] == ["Bugs left"]
    # Nobody has to hear that an idea of the assistant's own can't be recorded.
    plan = _plan(measureIds=["E1"])
    plan.suggest("results", [{"name": "Tests pass", "highest": 1}], "")
    settle(plan, finish=False)
    assert not plan.has("results") and not plan.notes
    plan = _plan(measureIds=["E14"], results=[{"name": "Finished", "highest": 1}])
    settle(plan, finish=False)
    assert plan.has("results") and not plan.notes


def test_areas_need_studygaze():
    plan = _plan(measureIds=["E1"], areas=["Price tag"])
    settle(plan, finish=False)
    assert "areas" not in plan.values and plan.notes["notMeasured"] == ["Price tag"]
    plan = _plan(measureIds=["E14"], areas=["Price tag"])
    settle(plan, finish=False)
    assert plan.has("areas") and not plan.notes


def test_one_measure_carries_the_conclusion():
    found = [{"name": "Mistakes found", "highest": 20}]
    question = "With which layout do people find more mistakes?"
    several = {"measureIds": ["S9"], "results": found, "conditions": ["old", "new"]}
    plan = _plan(**several, researchQuestions=[question])
    settle(plan, finish=False)
    assert "mainMeasure" not in plan.values
    settle(plan, finish=True)  # the result the question names, not the first measure
    assert plan.values["mainMeasure"] == "Mistakes found"
    assert not plan.said("mainMeasure")

    plan = _plan(**several, researchQuestions=["Which layout do people like more?"])
    settle(plan, finish=True)
    assert plan.values["mainMeasure"] == "S9"
    plan.state("mainMeasure", "Mistakes found")
    settle(plan, finish=True)
    assert plan.values["mainMeasure"] == "Mistakes found"
    plan.values.pop("results")
    settle(plan, finish=True)  # one measure left needs no choice
    assert "mainMeasure" not in plan.values


def test_a_visit_is_as_long_as_its_parts():
    plan = _plan(conditions=["old", "new"], tasks=TASKS, measureIds=["S9"])
    settle(plan, finish=True)
    # Two tasks, a questionnaire after each, and ten minutes to settle in.
    assert plan.values["sessionMinutes"] == 40


def test_suggested_tasks_fit_the_time_people_have():
    tasks = [{**task, "minutes": 40} for task in TASKS]
    plan = _plan(conditions=["old", "new"], tasks=tasks, sessionMinutes=60)
    plan.suggested["tasks"] = ""
    settle(plan, finish=True)
    assert sum(task["minutes"] for task in plan.values["tasks"]) <= 50
    assert plan.values["sessionMinutes"] == 60


@pytest.mark.parametrize("told", [1, 2])
def test_times_the_researcher_gave_are_not_changed_but_questioned(told):
    tasks = [{**task, "minutes": 40} for task in TASKS]
    plan = _plan(conditions=["old", "new"], tasks=tasks[:told], sessionMinutes=60)
    settle(plan, finish=True)
    assert [task["minutes"] for task in plan.values["tasks"]] == [40, 40]
    assert plan.said("sessionMinutes") and plan.values["sessionMinutes"] == 60
    rows = [{"id": f"t{i}", **task} for i, task in enumerate(tasks)]
    draft = _draft(tasks=rows, session={"durationMinutes": 60})
    assert "take one person 80 minutes, and a visit has 60" in _says(draft)
    assert "alone" not in _says({**draft, "session": {"durationMinutes": 80}})


SHORT = [{"title": t, "description": f"{t}."} for t in ("Find it", "Renew", "Pay")]


@pytest.mark.parametrize("text", ["Rate 40 paintings", "Rate paintings"])
def test_a_number_in_a_task_is_said_to_count_for_each_condition(text):
    plan = _plan(conditions=["human", "AI"], tasks=[{"description": text}])
    plan.notes["spoils"] = "no"
    settle(plan, finish=False)
    assert len(plan.values["tasks"]) == 2 and study_advice.named(plan)
    said = "count for each condition" in plan.suggested["tasks"]
    assert said is ("40" in text)


def test_short_tasks_for_every_condition_become_one_set_each():
    """Three things to do on two websites: two sessions, each with all three."""
    plan = _plan(conditions=["old", "new"], tasks=SHORT, design="within-subjects")
    settle(plan, finish=False)
    first, second = plan.values["tasks"]
    assert (first["title"], second["title"]) == ("Set 1", "Set 2")
    assert first["description"] == "1. Find it. 2. Renew. 3. Pay."
    assert "material of its own" in plan.suggested["tasks"]
    settle(plan, finish=True)
    assert len(plan.values["tasks"]) == 2


def test_a_task_they_named_is_numbered_in_their_words_never_replaced():
    """Everyone uses both websites. Only the researcher knows what else there is to
    find on them, so the program adds a number and says to prepare it."""
    theirs = {"title": "Find a book", "description": "Find a book and renew it"}
    plan = _plan(conditions=["old", "new"], design="within-subjects", tasks=[theirs])
    settle(plan, finish=False)
    assert plan.values["tasks"] == [
        {**theirs, "title": f"Find a book {n}"} for n in (1, 2)
    ]
    assert "material of its own" in plan.suggested["tasks"]
    # One of each for a third condition, and just the one for separate groups.
    plan.state("conditions", ["old", "new", "app"])
    settle(plan, finish=True)
    assert [t["title"][-1] for t in plan.values["tasks"]] == ["1", "2", "3"]
    plan.state("design", "between-subjects")
    settle(plan, finish=True)
    assert plan.values["tasks"] == [theirs] and plan.said("tasks")


def test_long_tasks_are_numbered_one_by_one():
    long = [{**task, "minutes": 30} for task in TASKS]
    plan = _plan(
        conditions=["old", "new"],
        design="within-subjects",
        tasks=long,
        tasksPerCondition=2,
    )
    settle(plan, finish=False)
    first, second = (task["description"] for task in TASKS)
    assert [t["title"] for t in plan.values["tasks"]] == [
        f"{first} 1",
        f"{second} 1",
        f"{first} 2",
        f"{second} 2",
    ]
    assert plan.values["tasksPerCondition"] == 2


@pytest.mark.parametrize(
    ("said", "minutes", "set_of", "in_all"),
    [
        ("Read a text", 2, "Read a text (4 in each condition)", 8),
        # Their own words count the texts already.
        ("Read four short texts", 8, "Read four short texts", 8),
        ("Lies 4 kurze Texte", 8, "Lies 4 kurze Texte", 8),
        ("Read 400 words", 2, "Read 400 words (4 in each condition)", 8),
    ],
)
def test_several_short_items_a_condition_are_one_session(said, minutes, set_of, in_all):
    """Four texts in each of two typefaces, described once."""
    plan = _plan(
        conditions=["serif", "sans"],
        tasks=[{"title": "Read a text", "description": said, "minutes": minutes}],
        design="within-subjects",
        tasksPerCondition=4,
    )
    settle(plan, finish=False)
    assert [(t["description"], t["minutes"]) for t in plan.values["tasks"]] == [
        (set_of, in_all)
    ] * 2
    assert "tasksPerCondition" not in plan.values


@pytest.mark.parametrize(
    "values",
    [
        {"tasks": TASKS},
        {"tasks": SHORT, "design": "between-subjects"},
        {"tasks": [{**task, "minutes": 30} for task in SHORT]},
        {"tasks": SHORT[:1], "design": "between-subjects"},
    ],
)
def test_tasks_that_fit_or_are_long_stay_as_they_were_told(values):
    plan = _plan(**{"conditions": ["old", "new"], "design": "within-subjects"} | values)
    settle(plan, finish=False)
    assert plan.values["tasks"] == values["tasks"]


def test_tasks_nobody_asked_for_go_when_people_do_only_one_condition():
    plan = _plan(conditions=["old", "new"], tasks=TASKS, design="between-subjects")
    settle(plan, finish=False)
    assert plan.values["tasks"] == TASKS
    plan.suggested["tasks"] = ""
    settle(plan, finish=False)
    assert plan.values["tasks"] == TASKS[:1]


def _draft(planned=34, design="within-subjects", conditions=("old", "new"), **more):
    people = {"design": design, "planned": planned, "counterbalanced": True}
    return {
        "protocolVersion": 7,
        "participants": people | more.pop("participants", {}),
        "conditions": list(conditions),
        "tasks": [{"id": f"t{i}", "description": f"Task {i}"} for i in conditions],
        "measures": [{"id": "E14", "construct": "time on task"}],
        "session": {"durationMinutes": 45},
        **more,
    }


def _says(draft) -> str:
    return " ".join(concern.text for concern in concerns(draft))


def test_an_order_that_has_to_stay_is_not_argued_with():
    said = _says(_draft(participants={"counterbalanced": False}))
    assert "same order" in said and "Balance the order" not in said


def test_a_sound_plan_raises_nothing():
    assert concerns(_draft()) == []


def test_a_recruitment_plan_of_their_own_settles_how_many_people():
    small = _draft(planned=24)
    assert "large differences" in _says(small)
    assert concerns(small, {"within-subjects": 24}) == []
    assert concerns(small, {"within-subjects": 26}) == concerns(small)
    assert concerns(small, {"between-subjects": 20}) == concerns(small)


def test_a_warning_appears_only_when_its_threat_applies():
    assert "large differences" in _says(_draft(planned=20))
    assert not concerns(_draft(planned=20))[0].fix
    assert "can’t show a difference" in _says(_draft(planned=2))
    assert "Nothing to compare".lower() in _says(_draft(conditions=["app"])).lower()
    groups = _draft(design="between-subjects", participants={"groups": True})
    assert "exist already" in _says(groups)
    assert "can’t be shared equally" in _says(_draft(planned=35))
    gaze = _draft(instruments={"recorders": ["gaze"]}, session={"durationMinutes": 75})
    assert "calibrate again" in _says(gaze) and "a degree or more" in _says(gaze)
    assert "break" in _says(_draft(session={"durationMinutes": 120}))
    many = [{"id": f"m{i}", "construct": f"m{i}"} for i in range(4)]
    assert "4 measures" in _says(_draft(measures=many))


@pytest.mark.parametrize(
    ("name", "warned"),
    [("Reaktionszeit in ms", True), ("Reaction time", True), ("Pages reached", False)],
)
def test_a_reaction_time_needs_an_experiment_program(name, warned):
    row = {"id": "results-x", "construct": name, "instrument": "results"}
    assert ("PsychoPy" in _says(_draft(measures=[row]))) == warned


def test_doing_every_condition_is_advised_only_where_it_is_fair():
    """Separate groups were chosen because one lesson gives the other away."""
    apart = _draft(design="between-subjects", planned=60)
    said = "34 if everyone does every condition"
    assert "needs 128." in concerns(apart)[0].text
    fair = concerns(apart, fair=True)[0]
    assert said in fair.text and fair.fix == "Let everyone do every condition"
    exist = _draft(design="between-subjects", planned=60, participants={"groups": True})
    assert not any(said in concern.text for concern in concerns(exist, fair=True))


def test_relating_measures_takes_more_people_and_shows_no_cause():
    plan = _plan(conditions=["Everyone"], relate=True, measureIds=["E14", "S9"])
    settle(plan, finish=True)
    assert plan.values["plannedParticipants"] == people_to_relate() == 90
    assert plan.values["mainMeasure"] in ("E14", "S9")
    assert study_advice.tasks_needed(plan) == 1
    many = [{"id": f"m{i}", "construct": f"m{i}"} for i in range(5)]
    related = {
        "conditions": ["Everyone"],
        "design": "between-subjects",
        "measures": many,
        "mainMeasure": "m0",
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["typed-measures", "correlation"]}],
    }
    said = _says(_draft(planned=40, **related))
    assert "not what causes it" in said and "nothing to compare" not in said
    seen, needed = weakest_relation(40, 4), people_to_relate(4)
    assert seen == 0.51 and needed > people_to_relate()
    assert f"{seen} or stronger" in said and f"as one of 4, needs {needed}" in said
    assert "by chance" not in said  # corrected for their number
    assert "needs" not in _says(_draft(planned=needed, **related))
    assert "can’t show a relation" in _says(_draft(planned=4, **related))


def test_the_page_that_explains_the_rules_says_what_they_do():
    """Researchers cite docs/platform/how-the-assistant-plans.md for their design."""
    page = Path(__file__).parents[2] / "docs/platform/how-the-assistant-plans.md"
    said = re.sub(r"\s+", " ", page.read_text("utf-8"))
    advice = study_advice
    assert len(TOPICS) == 6 and "Six questions at most" in said
    for number in (
        f"{people_for(2, True)} if everyone does two conditions, "
        f"{people_for(2, False)} in two groups",
        f"{people_for(3, True)} and {people_for(3, False)} with three conditions",
        f"a medium difference (d = {advice.MEDIUM})",
    ):
        assert number in said
    assert advice._WATCHED == 8 and "Eight, as a first round" in said
    assert advice._SHORT_MINUTES == 10 and "short tasks, of ten minutes or less" in said
    assert (advice._WELCOME_MINUTES, advice._CALIBRATION_MINUTES) == (10, 5)
    assert "ten minutes to welcome people, with five more to calibrate" in said
    # The limits it names are the ones at which a warning appears.
    assert "longer than 90 minutes, or 60 with an eye tracker" in said
    gaze = {"instruments": {"recorders": ["gaze"]}}
    for minutes, more in ((90, {}), (60, gaze)):
        session = {"durationMinutes": minutes}
        assert "Plan a break" not in _says(_draft(session=session, **more))
        session = {"durationMinutes": minutes + 1}
        assert "Plan a break" in _says(_draft(session=session, **more))
    assert "more than three measures" in said
    rows = [{"id": f"m{i}"} for i in range(4)]
    assert "differ by chance" in _says(_draft(measures=rows))
    assert "differ by chance" not in _says(_draft(measures=rows[:3]))
