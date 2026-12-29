"""The plan a conversation keeps, and the protocol it becomes."""

from __future__ import annotations

import pytest
import yaml
from middleware.study_plan import Plan
from protocol.assignment import assign
from protocol.capture import uses_studycode
from protocol.loader import validate_protocol
from protocol.measures import questionnaire_measures

from middleware import compiler, protocol_form, study_plan

PLAN = {
    "title": "Copilot and bug fixing",
    "researchQuestions": [
        "Does Copilot shorten the time to fix bugs in unfamiliar Java code?",
        "Does Copilot change developers' perceived workload?",
    ],
    "conditions": ["without AI", "with Copilot"],
    "design": "within-subjects",
    "counterbalanced": True,
    "participantDescription": "Professional Java developers",
    "plannedParticipants": 24,
    "tasks": [
        {"title": "Billing", "description": "Fix two bugs in the billing service."},
        {"title": "Booking", "description": "Fix two bugs in the booking service."},
    ],
    "sessionMinutes": 60,
    "measureIds": ["E1", "S8"],
}


def _move(ident="m1", status="accepted", notes=None, suggested=None, **changes) -> dict:
    plan = Plan(
        values={**PLAN, **changes}, suggested=suggested or {}, notes=notes or {}
    )
    return {
        "moveId": ident,
        "kind": study_plan.PLAN_KIND,
        "status": status,
        "patch": plan.patch("s"),
    }


def test_a_complete_plan_becomes_the_protocol_it_states():
    built = compiler.compile_moves([_move()])
    assert built.valid, (built.errors, built.unresolved)
    protocol = yaml.safe_load(built.yaml)
    assert protocol["study"]["title"] == PLAN["title"]
    assert protocol["conditions"] == PLAN["conditions"]
    assert protocol["participants"]["planned"] == 24
    read = study_plan.plan_of(built.draft)
    tasks = [{**task, "id": None} for task in read.pop("tasks")]
    assert tasks == [{**task, "id": None} for task in PLAN["tasks"]]
    assert read == {name: value for name, value in PLAN.items() if name != "tasks"}


def test_the_latest_change_is_the_plan_and_undoing_it_brings_back_the_one_before():
    first, second = _move("m1"), _move("m2", plannedParticipants=30)
    assert study_plan.plan_state([first, second]).values["plannedParticipants"] == 30
    undone = {**second, "status": "rejected"}
    assert study_plan.plan_state([first, undone]).values["plannedParticipants"] == 24


def test_the_record_keeps_what_was_suggested_and_what_the_conversation_knows():
    move = _move(suggested={"title": "Short and clear."}, notes={"spoils": "no"})
    plan = study_plan.plan_state([move])
    assert plan.suggested == {"title": "Short and clear."}
    assert plan.notes == {"spoils": "no"}
    assert not plan.said("title") and plan.said("conditions")


def test_a_suggestion_never_replaces_the_researchers_value():
    plan = Plan()
    plan.state("title", "Mine")
    plan.suggest("title", "Yours", "Better.")
    plan.suggest("sessionMinutes", 45, "Usual.")
    plan.state("sessionMinutes", 30)
    assert plan.values == {"title": "Mine", "sessionMinutes": 30}
    assert plan.suggested == {}


def test_a_fixed_order_is_a_decision_not_a_gap():
    built = compiler.compile_moves([_move(counterbalanced=False)])
    assert built.draft["participants"]["counterbalanced"] is False
    assert study_plan.plan_of(built.draft)["counterbalanced"] is False


def test_an_unfinished_plan_is_shown_and_names_what_is_missing():
    built = compiler.compile_moves([_move(tasks=[], title="")])
    assert not built.valid
    assert built.unresolved == ["the study’s name", "what people do"]
    assert built.draft["conditions"] == PLAN["conditions"]


def test_a_study_that_cannot_run_here_shows_no_plan():
    built = compiler.compile_moves([_move(notes={"outside": "interviews"})])
    assert not built.valid
    assert not built.draft.get("conditions")


def test_cards_from_before_the_conversation_was_rebuilt_still_read():
    def card(ident, **values):
        kind = study_plan.PLAN_KIND
        patch = {"part": "study-design", "plan": values}
        return {"moveId": ident, "kind": kind, "status": "accepted", "patch": patch}

    design = {name: PLAN[name] for name in ("title", "researchQuestions", "design")}
    design |= {name: PLAN[name] for name in ("conditions", "measureIds")}
    built = compiler.compile_moves(
        [
            card("c1", **design),
            card(
                "c2",
                participantDescription="Developers",
                plannedParticipants=12,
                taskDescription="Fix two seeded bugs in a service.",
                sessionMinutes=45,
            ),
        ]
    )
    assert built.valid, (built.errors, built.unresolved)
    assert built.draft["tasks"][0]["description"] == "Fix two seeded bugs in a service."


def test_a_plan_that_cannot_be_built_says_why():
    built = compiler.compile_moves(
        [_move(design="between-subjects", plannedParticipants=4)]
    )
    assert built.errors == [
        "The plan can’t become a protocol: Plan at least 6 participants for a "
        "between-subjects study."
    ]


def test_with_one_condition_everyone_does_every_task():
    built = compiler.compile_moves([_move(conditions=["Everyone"], measureIds=["E14"])])
    assert built.valid, (built.errors, built.unresolved)
    first, second = (assign(built.draft, index) for index in (0, 1))
    assert [block.task_id for block in first] == [t["id"] for t in built.draft["tasks"]]
    assert first == second, "in the order they are listed"
    # An order chosen in the form outlives the next change in the conversation.
    built.draft["participants"]["counterbalanced"] = True
    values = {**study_plan.plan_of(built.draft), "plannedParticipants": 30}
    kept = study_plan.form_of(values, built.draft)
    assert kept.counterbalanced and kept.design == "between-subjects"


def test_another_design_brings_other_analyses():
    built = compiler.compile_moves([_move(), _move("m2", design="between-subjects")])
    assert built.valid, (built.errors, built.unresolved)
    recipes = {m["id"]: m["analysisRecipe"] for m in built.draft["measures"]}
    assert recipes["E1"] == "two-group-nonparametric"


@pytest.mark.parametrize(
    ("measures", "studycode", "recorders"),
    [
        (["E14", "E11", "S9"], False, ["gaze", "screen"]),
        (["E14"], False, ["screen"]),
        (["S9"], False, ["screen"]),
        (["E1", "S8"], True, []),
        (["E1", "E14"], True, ["screen"]),
    ],
)
def test_the_measures_decide_what_records_the_study(measures, studycode, recorders):
    result = compiler.compile_moves([_move(measureIds=measures)])
    assert result.errors == []
    assert uses_studycode(result.draft) is studycode
    instruments = result.draft["instruments"]
    assert sorted(instruments.get("recorders") or []) == recorders


def test_results_the_researcher_enters_are_measures_of_their_own():
    results = [
        {"name": "Correct answers", "highest": 10},
        {"name": "Finished", "highest": 1},
    ]
    built = compiler.compile_moves([_move(measureIds=["E14"], results=results)])
    assert built.valid, (built.errors, built.unresolved)
    [survey] = built.draft["instruments"]["surveys"]
    assert survey["answeredBy"] == "researcher"
    assert [m["construct"] for m in built.draft["measures"]][1:] == [
        "Correct answers",
        "Finished",
    ]
    plan = study_plan.plan_of(built.draft)
    assert plan["results"] == results and plan["measureIds"] == ["E14"]
    # Dropped again, nothing of them stays.
    again = study_plan.form_of({**PLAN, **plan, "results": []}, built.draft)
    moves = protocol_form.form_moves("s", again, built.draft)
    accepted = [
        {**m, "moveId": str(i), "status": "accepted"} for i, m in enumerate(moves)
    ]
    draft = compiler.compile_moves(accepted, base_yaml=built.yaml).draft
    assert "surveys" not in draft["instruments"]
    with pytest.raises(protocol_form.PlanError, match="results in StudyGaze"):
        study_plan.build(
            study_plan.Plan(values={**PLAN, "results": results, "studyCode": True}), "s"
        )


def test_areas_bring_the_eye_tracker_and_stay_when_the_chat_changes_the_plan():
    areas = ["Price tag", "Warning sign?"]
    main = "Warning sign looked at?"
    built = compiler.compile_moves(
        [_move(measureIds=["E14"], areas=areas, mainMeasure=main)]
    )
    assert built.valid, (built.errors, built.unresolved)
    assert "gaze" in built.draft["instruments"]["recorders"]
    again = study_plan.plan_of(built.draft)
    assert (again["areas"], again["mainMeasure"]) == (areas, main)
    kept = study_plan.form_of(again, built.draft)
    assert kept.areas == areas and not any(
        "areas" in i for i in kept.existingMeasureIds
    )


def test_one_statement_chosen_in_the_form_stays_when_the_chat_changes_the_plan():
    asked = ["It was easy", "I trusted it"]
    built = compiler.compile_moves([_move(measureIds=["E14"], statements=asked)])
    assert built.valid, (built.errors, built.unresolved)
    assert study_plan.plan_of(built.draft)["statements"] == asked
    draft = built.draft
    [survey] = draft["instruments"]["surveys"]
    _, single, _ = questionnaire_measures(survey)
    draft["measures"][-1] = single
    plan = study_plan.plan_of(draft)
    assert "statements" not in plan
    assert plan["measureIds"] == ["E14", "statements_it_was_easy"]
    body = study_plan.form_of({**plan, "plannedParticipants": 30}, draft)
    accepted = [
        {**move, "moveId": str(i), "status": "accepted"}
        for i, move in enumerate(protocol_form.form_moves("s", body, draft))
    ]
    changed = compiler.compile_moves(accepted, base_yaml=yaml.safe_dump(draft))
    assert changed.valid, (changed.errors, changed.unresolved)
    assert changed.draft["participants"]["planned"] == 30
    assert changed.draft["measures"][-1]["fields"] == single["fields"]
    assert changed.draft["instruments"]["surveys"] == [survey]


def test_a_measure_from_vs_code_brings_studycode_into_a_studygaze_study():
    draft = compiler.compile_moves([_move(measureIds=["E14", "S9"])]).draft
    assert not uses_studycode(draft)
    # Any StudyGaze recorder brings the screen video that the time is read from.
    draft["instruments"]["recorders"] = ["browser"]
    assert validate_protocol(draft) == []
    assert study_plan.form_of({**PLAN, "measureIds": ["E1"]}, draft).studyCode is True
    assert study_plan.form_of({**PLAN, "measureIds": ["S9"]}, draft).studyCode is None


def test_minutes_in_a_task_do_not_shorten_the_visit():
    tasks = [{"description": f"Find the {it}. Stop after 10 minutes."} for it in "ab"]
    built = compiler.compile_moves([_move(tasks=tasks)])
    assert built.draft["session"]["durationMinutes"] == 60


def test_a_starting_protocol_of_the_wrong_shape_reads_as_an_empty_plan():
    odd = {
        "study": "a title",
        "participants": "developers",
        "session": [45],
        "conditions": "AB",
        "measures": {"E1": {}},
    }
    assert study_plan.plan_of(odd) == {}
    assert study_plan.plan_state([], yaml.safe_dump(odd)).values == {}
