"""The bounded checklist path compiles without a conversational model."""

import json

import pytest
from fastapi.testclient import TestClient
from protocol.assignment import assign
from protocol.capture import uses_studycode
from protocol.design_card import design_card, measures_markdown
from protocol.measures import shipped_instruments
from study_helpers import design

from middleware import designs

BODY = {
    "title": "AI-assisted Python debugging",
    "researchQuestions": [
        "Does AI assistance change time and correctness when developers "
        "fix Python bugs?"
    ],
    "design": "within-subjects",
    "conditions": ["AI-assisted", "Unassisted"],
    "participantDescription": "novice Python developers",
    "plannedParticipants": 12,
    "taskDescription": "Fix a small Python bug in a provided repository.",
    "sessionMinutes": 45,
    "measures": ["task completion time", "solution correctness", "cognitive load"],
    "counterbalanced": True,
}


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", "broken \ud800 title"),
        ("researchQuestions", ["Does \udfff change debugging time?"]),
        ("conditions", ["AI-assisted", "without \ud800"]),
        ("participantDescription", "developers \ud800"),
        ("taskDescription", "Fix a Python bug \udfff"),
        ("additionalTaskDescription", "A task with \udfff"),
        ("measures", ["task completion time \ud800"]),
        ("measureIds", ["E1\ud800"]),
        ("existingMeasureIds", ["custom\udfff"]),
    ],
)
def test_checklist_rejects_broken_unicode_without_saving_a_draft(
    client_no_protocol, field, value
):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        content=json.dumps({**BODY, field: value}),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]
    assert client_no_protocol.get("/studies/pilot/protocol").status_code == 404


def test_checklist_creates_a_compiler_verified_draft(client_no_protocol: TestClient):
    response = client_no_protocol.post("/studies/pilot/quick-protocol", json=BODY)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["valid"] is True, result
    assert result["selectedMeasures"] == BODY["measures"]
    assert result["protocol"]["study"]["title"] == BODY["title"]
    assert (
        result["protocol"]["researchQuestions"][0]["text"]
        == BODY["researchQuestions"][0]
    )
    assert (
        result["protocol"]["participants"]["description"]
        == BODY["participantDescription"]
    )
    assert result["protocol"]["measures"] == BODY["measures"]
    assert result["protocol"]["tasks"][0]["description"] == BODY["taskDescription"]
    assert "minutes" not in result["protocol"]["tasks"][0]
    assert result["protocol"]["session"]["durationMinutes"] == BODY["sessionMinutes"]

    conversation = client_no_protocol.get("/studies/pilot/conversation").json()
    assert conversation["turns"][-1]["source"] == "scripted"
    assert all(
        move["status"] == "accepted" for move in conversation["turns"][-1]["moves"]
    )


def test_long_task_description_round_trips_without_truncation(client_no_protocol):
    task = "Debug the supplied repository and document each change.\n\n" * 20
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**BODY, "taskDescription": task.strip()}
    )
    assert response.status_code == 200, response.text
    assert response.json()["protocol"]["tasks"][0]["description"] == task.strip()


def test_manual_entry_adds_a_distinct_task_and_preserves_it_on_edit(client_no_protocol):
    second = "Review a different repository with a seeded defect."
    created = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={**BODY, "additionalTaskDescription": second, "additionalTaskMinutes": 30},
    )
    assert created.status_code == 200, created.text
    tasks = created.json()["protocol"]["tasks"]
    assert len(tasks) == 2
    assert tasks[1]["description"] == second
    assert tasks[1]["minutes"] == 30
    assert tasks[0]["id"] != tasks[1]["id"]
    from protocol.assignment import assign

    for participant in range(2):
        blocks = assign(created.json()["protocol"], participant)
        assert len({block.condition for block in blocks}) == 2
        assert len({block.task_id for block in blocks}) == 2

    edited = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**BODY, "title": "Revised study"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["protocol"]["tasks"] == tasks

    revised = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={**BODY, "taskDescription": "Fix a different Python bug."},
    )
    assert revised.status_code == 200, revised.text
    revised_tasks = revised.json()["protocol"]["tasks"]
    assert revised_tasks[0]["id"] == tasks[0]["id"]
    assert revised_tasks[0]["title"] == "Fix a different Python bug"
    assert revised_tasks[1] == tasks[1]


def test_additional_task_time_must_fit_session(client_no_protocol):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "additionalTaskDescription": "A second task",
            "additionalTaskMinutes": 46,
        },
    )
    assert response.status_code == 422


def test_renaming_a_condition_preserves_task_eligibility(client_no_protocol):
    url = "/studies/pilot/quick-protocol"
    created = client_no_protocol.post(url, json=BODY)
    assert created.status_code == 200, created.text
    task = created.json()["protocol"]["tasks"][0]
    response = client_no_protocol.post(
        url,
        json={
            **BODY,
            "conditions": ["Without assistance", "AI-assisted"],
            "taskEdits": [{"id": task["id"], "description": task["description"]}],
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()["protocol"]["tasks"][0]
    assert set(saved["conditions"]) == {"AI-assisted", "Without assistance"}
    assert "minutes" not in saved


def test_manual_task_list_can_reorder_and_remove_tasks(client_no_protocol):
    created = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "taskEdits": [
                {
                    "title": "First task",
                    "description": "Fix the first seeded bug.",
                    "minutes": 15,
                },
                {
                    "title": "Second task",
                    "description": "Fix the second seeded bug.",
                    "minutes": 15,
                },
                {
                    "title": "Third task",
                    "description": "Review a third code change.",
                    "minutes": 15,
                },
            ],
        },
    )
    assert created.status_code == 200, created.text
    original = created.json()["protocol"]["tasks"]
    assert [task["title"] for task in original] == [
        "First task",
        "Second task",
        "Third task",
    ]

    revised = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "taskDescription": original[1]["description"],
            "taskEdits": [
                {
                    "id": original[1]["id"],
                    "title": original[1]["title"],
                    "description": original[1]["description"],
                    "minutes": 15,
                },
                {
                    "id": original[0]["id"],
                    "title": original[0]["title"],
                    "description": original[0]["description"],
                    "minutes": 15,
                },
            ],
        },
    )
    assert revised.status_code == 200, revised.text
    tasks = revised.json()["protocol"]["tasks"]
    assert [task["id"] for task in tasks] == [original[1]["id"], original[0]["id"]]
    assert [task["title"] for task in tasks] == ["Second task", "First task"]
    turns = client_no_protocol.get("/studies/pilot/conversation").json()["turns"]
    assert any(
        turn["text"].startswith("Updated the manual protocol:") for turn in turns
    )
    assert any(turn["text"] == "Saved as a draft." for turn in turns)


def test_manual_task_times_account_for_tasks_per_participant(client_no_protocol):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "sessionMinutes": 45,
            "taskEdits": [
                {"description": "Fix the first seeded bug.", "minutes": 30},
                {"description": "Fix the second seeded bug.", "minutes": 20},
            ],
        },
    )
    assert response.status_code == 422
    assert "recorded task times exceed the visit length" in response.json()["detail"]


def test_manual_task_time_counts_a_task_repeated_across_conditions(client_no_protocol):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "sessionMinutes": 45,
            "taskEdits": [
                {"description": "Fix the same seeded bug.", "minutes": 25},
            ],
        },
    )
    assert response.status_code == 422
    assert "recorded task times exceed the visit length" in response.json()["detail"]


def test_manual_task_edit_keeps_custom_title_and_material_metadata():
    from middleware.schemas import QuickProtocolIn

    from middleware import compiler, protocol_form

    task = {
        "id": "custom-task",
        "title": "Parser exercise",
        "description": "Fix the original bug.",
        "materials": "repository/example",
        "version": "v1",
    }
    current = {"protocolVersion": 6, "tasks": [task]}
    body = QuickProtocolIn(**{**BODY, "taskDescription": "Fix the updated bug."})
    moves = protocol_form._moves(
        "study",
        body,
        questions=body.researchQuestions,
        conditions=body.conditions,
        measures=body.measures,
        current=current,
    )
    task_move = next(move for move in moves if move["kind"] == "declare-task")
    draft = {"protocolVersion": 6, "tasks": [task]}
    compiler._apply_task_moves(draft, [{**task_move, "status": "accepted"}])
    assert draft["tasks"] == [{**task, "description": "Fix the updated bug."}]


def test_manual_task_list_can_update_and_clear_materials_and_revision():
    from middleware.schemas import QuickProtocolIn

    from middleware import compiler, protocol_form

    task = {
        "id": "custom-task",
        "title": "Parser exercise",
        "description": "Fix the original bug.",
        "materials": "repository/example",
        "version": "v1",
    }

    def compile_task_edit(materials: str, version: str) -> dict:
        body = QuickProtocolIn(
            **{
                **BODY,
                "taskDescription": "Fix the updated bug.",
                "taskEdits": [
                    {
                        "id": "custom-task",
                        "title": "Parser exercise",
                        "description": "Fix the updated bug.",
                        "minutes": None,
                        "materials": materials,
                        "version": version,
                    }
                ],
            }
        )
        moves = protocol_form._moves(
            "study",
            body,
            questions=body.researchQuestions,
            conditions=body.conditions,
            measures=body.measures,
            current={"protocolVersion": 6, "tasks": [task]},
        )
        draft = {"protocolVersion": 6, "tasks": [task]}
        compiler._apply_task_moves(
            draft, [{**move, "status": "accepted"} for move in moves]
        )
        return draft["tasks"][0]

    updated = compile_task_edit("repository/revised", "v2")
    assert updated["materials"] == "repository/revised"
    assert updated["version"] == "v2"
    assert updated["title"] == "Parser exercise"
    cleared = compile_task_edit("", "")
    assert "materials" not in cleared
    assert "version" not in cleared


def test_checklist_takes_a_study_about_anything(client_no_protocol: TestClient):
    body = {
        **BODY,
        "researchQuestions": ["Does exam pressure change student performance?"],
        "participantDescription": "students in an introductory course",
        "taskDescription": "Complete a timed course exam.",
    }

    response = client_no_protocol.post("/studies/pilot/quick-protocol", json=body)

    assert response.status_code == 200, response.text


def test_checklist_rejects_duplicate_conditions(client_no_protocol: TestClient):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={**BODY, "conditions": ["AI-assisted", "ai-assisted"]},
    )

    assert response.status_code == 422
    assert "conditions must be different" in response.json()["detail"]


FOUR = ["Control", "Chat only", "Inline only", "Chat and inline"]


@pytest.mark.parametrize("design", ["within-subjects", "between-subjects"])
def test_manual_entry_keeps_four_conditions_in_order(client_no_protocol, design):
    url = "/studies/pilot/quick-protocol"
    body = {
        **BODY,
        "design": design,
        "counterbalanced": design == "within-subjects",
        "conditions": FOUR,
    }
    created = client_no_protocol.post(url, json=body)
    assert created.status_code == 200, created.text
    result = created.json()
    assert result["valid"] is True, result
    assert result["protocol"]["conditions"] == FOUR
    assert not any("conditions" in w for w in result["warnings"])
    task = result["protocol"]["tasks"][0]
    assert task["conditions"] == FOUR
    turn = client_no_protocol.get("/studies/pilot/conversation").json()["turns"][-1]
    assert (
        "comparison of Control, Chat only, Inline only and Chat and inline with"
        in turn["moves"][0]["proposal"]
    )
    assert "two-group" not in turn["moves"][0]["proposal"]

    # Renaming one keeps the tasks it could run.
    renamed = [*FOUR[:2], "Completions", FOUR[3]]
    edited = client_no_protocol.post(
        url,
        json={
            **body,
            "conditions": renamed,
            "taskEdits": [{"id": task["id"], "description": task["description"]}],
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["valid"] is True, edited.json()
    assert edited.json()["protocol"]["conditions"] == renamed
    assert edited.json()["protocol"]["tasks"][0]["conditions"] == renamed


@pytest.mark.parametrize(
    "conditions,problem",
    [
        ([*FOUR[:3], "control"], "conditions must be different"),
        ([*FOUR[:3], " "], "Each condition needs a short name"),
    ],
)
def test_manual_entry_checks_every_condition_name(
    client_no_protocol, conditions, problem
):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**BODY, "conditions": conditions}
    )
    assert response.status_code == 422
    assert problem in response.json()["detail"]


@pytest.mark.parametrize("minutes,status", [(11, 200), (12, 422)])
def test_manual_task_times_cover_every_condition(client_no_protocol, minutes, status):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={
            **BODY,
            "conditions": FOUR,
            "sessionMinutes": 45,
            "taskEdits": [
                {"description": f"Fix seeded bug number {n}.", "minutes": minutes}
                for n in range(4)
            ],
        },
    )
    assert response.status_code == status, response.text
    if status == 422:
        assert "recorded task times exceed" in response.json()["detail"]


def test_checklist_supports_the_between_subjects_template(
    client_no_protocol: TestClient,
):
    body = {
        **BODY,
        "title": "Between-group debugging study",
        "design": "between-subjects",
        "plannedParticipants": 8,
        "counterbalanced": False,
    }

    response = client_no_protocol.post("/studies/pilot/quick-protocol", json=body)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["valid"] is True, result
    assert result["protocol"]["participants"]["design"] == "between-subjects"
    assert result["protocol"]["participants"]["design"] == "between-subjects"
    assert result["protocol"]["participants"]["counterbalanced"] is False


def test_manual_entry_edits_an_existing_design_through_approval(
    client_designed: TestClient,
):
    # The study was designed in chat, so its measures are catalog-typed.
    typed = {**BODY, "measures": ["overall workload"], "measureIds": ["S8"]}
    client_designed.post("/studies/pilot/quick-protocol", json=typed)
    edited = {**typed, "title": "Edited debugging study"}
    response = client_designed.post("/studies/pilot/quick-protocol", json=edited)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["valid"] is True, result
    assert result["protocol"]["study"]["title"] == edited["title"]
    assert [m["id"] for m in result["protocol"]["measures"]] == ["S8"]

    compiled = client_designed.post(
        "/studies/pilot/conversation/compile", json={}
    ).json()
    assert compiled["protocol"] == result["protocol"]
    approved = client_designed.post(
        "/studies/pilot/conversation/approve",
        json={"compilationId": compiled["compilationId"], "approvedBy": "Owner"},
    )
    assert approved.status_code == 200, approved.text
    applied = client_designed.get("/studies/pilot/protocol").json()
    assert applied["title"] == edited["title"]


def test_editing_keeps_every_research_question_and_its_analysis(
    client_no_protocol: TestClient, monkeypatch
):
    questions = [
        BODY["researchQuestions"][0],
        "Does AI assistance change how often developers run the tests?",
        "Does AI assistance change how many fixes pass review first time?",
    ]
    body = {
        **BODY,
        "design": "between-subjects",
        "counterbalanced": False,
        "researchQuestions": questions,
    }
    entered = client_no_protocol.post("/studies/pilot/quick-protocol", json=body)
    assert entered.status_code == 200, entered.text
    assert [rq["text"] for rq in entered.json()["protocol"]["researchQuestions"]] == (
        questions
    )

    # An analysis chosen outside the checklist, as the evidence comparison does.
    from middleware.db import ConversationTurn, DesignMoveRow, make_session_factory

    factory = make_session_factory(f"sqlite:///{client_no_protocol.db_path}")
    with factory() as s:
        s.add(
            ConversationTurn(
                id="analysis-turn",
                study_id="pilot",
                seq=99,
                role="platform",
                created_at="",
            )
        )
        s.add(
            DesignMoveRow(
                id="analysis-turn:m1",
                study_id="pilot",
                turn_id="analysis-turn",
                seq=1,
                kind="prescribe-statistics",
                target="analysisPlan",
                proposal="Analyse with two-proportion.",
                patch={"recipeId": "two-proportion", "rq": "RQ-3"},
                grounding=[],
                status="accepted",
            )
        )
        s.commit()

    edited = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**body, "title": "Renamed study"}
    ).json()
    protocol = edited["protocol"]
    assert edited["valid"] is True, edited
    assert protocol["study"]["title"] == "Renamed study"
    assert [rq["text"] for rq in protocol["researchQuestions"]] == questions
    plan = {entry["rq"]: entry["recipes"] for entry in protocol["analysisPlan"]}
    assert plan["RQ-3"] == ["two-proportion"]


def test_research_questions_must_be_different(client_no_protocol: TestClient):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={**BODY, "researchQuestions": BODY["researchQuestions"] * 2},
    )

    assert response.status_code == 422
    assert "research questions must be different" in response.json()["detail"]


def test_task_proposal_has_no_template_prefix_or_doubled_full_stop(
    client_no_protocol: TestClient,
):
    response = client_no_protocol.post("/studies/pilot/quick-protocol", json=BODY)
    assert response.status_code == 200, response.text
    turn = client_no_protocol.get("/studies/pilot/conversation").json()["turns"][-1]
    task = next(m for m in turn["moves"] if m["kind"] == "declare-task")
    assert not task["proposal"].startswith("Declare the task")
    assert ".." not in task["proposal"]
    assert task["proposal"] == BODY["taskDescription"]


@pytest.mark.parametrize(
    "minutes,status",
    [(15, 200), (180, 200), (480, 200), (1440, 200), (14, 422), (1441, 422)],
)
def test_session_length_covers_short_to_full_day_sessions(
    client_no_protocol, minutes, status
):
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**BODY, "sessionMinutes": minutes}
    )
    assert response.status_code == status, response.text
    if status == 200:
        protocol = response.json()["protocol"]
        assert protocol["session"]["durationMinutes"] == minutes
        assert (
            protocol["instruments"]["studycode"]["session"]["durationMinutes"]
            == minutes
        )


def test_task_minutes_cover_a_full_day_task(client_no_protocol):
    body = {
        **BODY,
        "design": "between-subjects",
        "counterbalanced": False,
        "plannedParticipants": 6,
        "sessionMinutes": 1440,
        "taskEdits": [
            {"description": "Maintain the service through a full day.", "minutes": 1440}
        ],
    }
    response = client_no_protocol.post("/studies/pilot/quick-protocol", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["protocol"]["tasks"][0]["minutes"] == 1440
    over = {
        **body,
        "taskEdits": [
            {"description": "Maintain the service through a full day.", "minutes": 1441}
        ],
    }
    assert (
        client_no_protocol.post("/studies/pilot/quick-protocol", json=over).status_code
        == 422
    )


def test_manual_protocol_caps_conditions_and_checks_between_subjects_n(
    client_no_protocol,
):
    too_many = {
        **BODY,
        "conditions": [f"Cond {i}" for i in range(1, 14)],
    }
    res_many = client_no_protocol.post("/studies/pilot/quick-protocol", json=too_many)
    assert res_many.status_code == 422

    too_few_participants = {
        **BODY,
        "design": "between-subjects",
        "conditions": [f"Cond {i}" for i in range(1, 9)],
        "plannedParticipants": 6,
        "counterbalanced": False,
    }
    response = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json=too_few_participants
    )
    assert response.status_code == 422
    assert "at least 8 participants" in response.text


# ---- What a save must not lose ----

TWO_QUESTIONS = [
    "Does AI assistance change how long debugging takes?",
    "How does reported workload differ between the conditions?",
]
TYPED = {
    **BODY,
    "sessionMinutes": 60,
    "measures": ["time to first green"],
    "measureIds": ["E1"],
}


def _save(client, study="pilot", status=200, **changes) -> dict:
    """Save the form as the browser does: over the current draft, whole."""
    body = {**TYPED, **changes}
    if "taskEdits" not in body:
        draft = client.post(f"/studies/{study}/conversation/compile", json={}).json()
        tasks = draft["protocol"].get("tasks") or []
        body["taskEdits"] = [
            {key: task.get(key) for key in ("id", "title", "description", "minutes")}
            for task in tasks
        ] or None
    response = client.post(f"/studies/{study}/quick-protocol", json=body)
    assert response.status_code == status, response.text
    return response.json() if status == 200 else response.json()["detail"]


def _keep(protocol: dict, **changes) -> dict:
    """The fields that say every saved measure and question is still wanted."""
    measures = protocol["measures"]
    questions = protocol["researchQuestions"]
    return {
        "design": protocol["participants"]["design"],
        "conditions": protocol["conditions"],
        "conditionsFrom": protocol["conditions"],
        "researchQuestions": [rq["text"] for rq in questions],
        "questionsFrom": [rq["id"] for rq in questions],
        "measures": [m["construct"] for m in measures],
        "measureIds": [],
        "existingMeasureIds": [m["id"] for m in measures],
        **changes,
    }


def _plan(protocol: dict) -> dict:
    return {entry["rq"]: entry["recipes"] for entry in protocol["analysisPlan"]}


#: A design with StudyCode, and what its time to the first passing test is tested with.
AI = ("with-and-without-ai", "paired-nonparametric")


def _two_questions(design_id: str, recipe: str) -> dict:
    """A design whose second question has a measure of its own."""
    protocol = design(design_id)
    protocol["researchQuestions"].append(
        {"id": "RQ-2", "text": "Does reported workload differ?"}
    )
    protocol["analysisPlan"] = [
        {"rq": "RQ-1", "recipes": [recipe]},
        {"rq": "RQ-2", "recipes": ["typed-measures"]},
    ]
    protocol["literature"] = [{"paperRef": "arxiv:2507.09089", "justifies": ["RQ-1"]}]
    return protocol


def _from_template(client, protocol: dict) -> tuple[str, dict]:
    study = client.post(
        "/studies",
        json={"name": "From a template", "protocol": protocol},
    ).json()["id"]
    return study, client.post(f"/studies/{study}/conversation/compile", json={}).json()[
        "protocol"
    ]


@pytest.mark.parametrize("minutes", [90, 30])
def test_a_new_session_length_reaches_the_participants_countdown(
    client_no_protocol, minutes
):
    from protocol.derive import derive_overlay_settings

    saved = _save(client_no_protocol)["protocol"]
    edited = _save(client_no_protocol, **_keep(saved), sessionMinutes=minutes)
    protocol = edited["protocol"]
    assert edited["valid"] is True, edited
    assert protocol["session"]["durationMinutes"] == minutes
    assert protocol["instruments"]["studycode"]["session"]["durationMinutes"] == minutes
    assert (
        derive_overlay_settings(protocol, "P01", "Unassisted")[
            "studycode.session.durationMinutes"
        ]
        == minutes
    )


@pytest.mark.parametrize("one_save", [True, False])
def test_a_removed_measure_takes_its_paired_test_with_it(client_no_protocol, one_save):
    saved = _save(client_no_protocol)["protocol"]
    assert _plan(saved)["RQ-1"] == ["paired-nonparametric"]
    fatigue = {
        "measures": ["self-reported fatigue"],
        "measureIds": ["E3"],
        "existingMeasureIds": [],
    }
    if not one_save:
        saved = _save(client_no_protocol, **_keep(saved, **fatigue))["protocol"]
        assert _plan(saved) == {"RQ-1": ["fatigue-by-condition"]}
        fatigue = {}
    edited = _save(
        client_no_protocol, **_keep(saved, design="between-subjects", **fatigue)
    )
    assert edited["valid"] is True, edited
    assert edited["protocol"]["participants"]["design"] == "between-subjects"
    assert _plan(edited["protocol"]) == {"RQ-1": ["fatigue-by-condition"]}


def test_a_removed_measure_takes_its_survey_with_it(client_no_protocol):
    tlx = {"measures": ["overall workload"], "measureIds": ["S8"]}

    def surveys(protocol: dict) -> list[str]:
        return [row["id"] for row in protocol["instruments"].get("surveys", [])]

    saved = _save(client_no_protocol, **tlx)["protocol"]
    assert surveys(saved) == ["raw-nasa-tlx"]
    kept = _save(client_no_protocol, **_keep(saved))["protocol"]
    assert surveys(kept) == ["raw-nasa-tlx"]
    timed = {"measures": ["time to first green"], "measureIds": ["E1"]}
    swapped = _save(client_no_protocol, **_keep(kept, **timed, existingMeasureIds=[]))
    assert swapped["valid"] is True, swapped
    assert surveys(swapped["protocol"]) == []


def test_a_survey_no_measure_uses_stays():
    from middleware import protocol_form

    draft = {"instruments": {"surveys": [{"id": "tlx"}, {"id": "background"}]}}
    saved = {"M1": {"instrument": "tlx"}}
    left = protocol_form._without_unused_surveys(draft, saved, {}, ["E1"])
    assert left["instruments"]["surveys"] == [{"id": "background"}]
    # A pre-task score the analysis adjusts for is still needed.
    draft["covariate"] = {"instrument": "tlx"}
    assert protocol_form._without_unused_surveys(draft, saved, {}, ["E1"]) is draft


def test_a_saved_measure_follows_a_new_design(client_no_protocol):
    saved = _save(client_no_protocol)["protocol"]
    between = _save(client_no_protocol, **_keep(saved, design="between-subjects"))
    assert between["valid"] is True, between
    protocol = between["protocol"]
    assert protocol["measures"][0]["analysisRecipe"] == "two-group-nonparametric"
    assert _plan(protocol) == {"RQ-1": ["two-group-nonparametric"]}
    back = _save(client_no_protocol, **_keep(protocol, design="within-subjects"))
    assert _plan(back["protocol"]) == {"RQ-1": ["paired-nonparametric"]}


def test_pass_rates_follow_a_change_of_design(client_no_protocol):
    saved = _save(
        client_no_protocol,
        design="between-subjects",
        measures=["test success"],
        measureIds=["E2"],
    )["protocol"]
    changed = _save(client_no_protocol, **_keep(saved, design="within-subjects"))
    (measure,) = changed["protocol"]["measures"]
    assert measure["analysisRecipe"] == "two-proportion"


def test_a_draft_with_a_test_for_the_other_design_cannot_be_applied():
    from protocol.loader import validate_protocol

    from middleware import compiler

    accepted = {"status": "accepted"}
    saved = {
        "kind": "choose-template",
        "patch": {"templateId": "two-group-rct-v1", "parameters": {}},
        **accepted,
    }
    paired = {
        "kind": "prescribe-statistics",
        "patch": {"recipeId": "paired-nonparametric", "rq": "RQ-1"},
        **accepted,
    }
    assert not any(
        "analysis plan" in error for error in compiler.compile_moves([saved]).errors
    )
    result = compiler.compile_moves([saved, paired])
    assert result.valid is False
    assert any("this study is between-subjects" in error for error in result.errors)
    # A protocol stored before the check still loads.
    assert not any("analysis plan" in e for e in validate_protocol(result.draft))


@pytest.mark.parametrize("tracked", [True, False])
def test_rewording_a_question_keeps_its_analysis(client_no_protocol, tracked):
    study, start = _from_template(client_no_protocol, _two_questions(*AI))
    before = _plan(start)
    assert before == {"RQ-1": [AI[1]], "RQ-2": ["typed-measures"]}
    fields = _keep(start)
    fields["researchQuestions"][1] = "How much does reported workload differ?"
    if not tracked:
        # An API client that doesn't say where each question came from.
        fields["questionsFrom"] = None
    edited = _save(client_no_protocol, study, **fields)
    assert edited["valid"] is True, edited
    assert _plan(edited["protocol"]) == before
    assert edited["protocol"]["researchQuestions"][1] == {
        "id": "RQ-2",
        "text": "How much does reported workload differ?",
    }


def test_questions_keep_their_ids_when_one_is_removed_or_added(client_no_protocol):
    study, start = _from_template(client_no_protocol, _two_questions(*AI))
    texts = [rq["text"] for rq in start["researchQuestions"]]
    added = "Do developers trust the assistant more over time?"
    edited = _save(
        client_no_protocol,
        study,
        **_keep(
            start,
            researchQuestions=[texts[1], added],
            questionsFrom=["RQ-2", None],
        ),
    )
    protocol = edited["protocol"]
    assert edited["valid"] is True, edited
    assert [(rq["id"], rq["text"]) for rq in protocol["researchQuestions"]] == [
        ("RQ-2", texts[1]),
        ("RQ-3", added),
    ]
    # The measure of the removed question is still analysed, under the first one.
    assert _plan(protocol) == {"RQ-2": ["typed-measures", AI[1]]}
    problem = _save(
        client_no_protocol,
        study,
        status=422,
        **_keep(protocol, questionsFrom=["RQ-1", None]),
    )
    assert "Load the newer draft" in problem


def test_a_new_question_never_takes_an_id_a_paper_still_cites(client_no_protocol):
    study, start = _from_template(client_no_protocol, _two_questions(*AI))
    assert start["literature"][0]["justifies"] == ["RQ-1"]
    kept = start["researchQuestions"][1]["text"]
    one = _save(
        client_no_protocol,
        study,
        **_keep(start, researchQuestions=[kept], questionsFrom=["RQ-2"]),
    )["protocol"]
    added = "Do developers trust the assistant more over time?"
    two = _save(
        client_no_protocol,
        study,
        **_keep(one, researchQuestions=[kept, added], questionsFrom=["RQ-2", None]),
    )["protocol"]
    assert [rq["id"] for rq in two["researchQuestions"]] == ["RQ-2", "RQ-3"]


def test_a_before_after_study_keeps_its_fixed_order(client_no_protocol):
    from protocol.assignment import assign

    study, start = _from_template(client_no_protocol, design("before-after"))
    assert start["participants"]["counterbalanced"] is False
    fixed = {**_keep(start), "counterbalanced": False}
    for _ in range(2):  # built from the template, then edited in place
        edited = _save(client_no_protocol, study, **fixed)
        assert edited["valid"] is True, edited
        assert edited["protocol"]["participants"]["counterbalanced"] is False
    for index in range(4):
        order = [block.condition for block in assign(edited["protocol"], index)]
        assert order == start["conditions"]
    balanced = _save(client_no_protocol, study, **{**fixed, "counterbalanced": True})
    assert balanced["protocol"]["participants"]["counterbalanced"] is True


def test_clearing_a_task_name_uses_the_first_sentence(client_no_protocol):
    task = {"title": "Parser", "description": "Fix the parser.", "minutes": 20}
    saved = _save(client_no_protocol, taskEdits=[task])["protocol"]
    assert saved["tasks"][0]["title"] == "Parser"
    row = {
        "id": saved["tasks"][0]["id"],
        "description": "Repair the broken parser. Then run tests.",
        "minutes": 20,
    }
    unsent = _save(client_no_protocol, **_keep(saved), taskEdits=[row])["protocol"]
    assert unsent["tasks"][0]["title"] == "Parser"
    cleared = _save(
        client_no_protocol, **_keep(saved), taskEdits=[{**row, "title": ""}]
    )["protocol"]
    assert cleared["tasks"][0]["title"] == "Repair the broken parser"


AI_RULES = {
    "conditions": {
        "AI-assisted": {
            "allowedTools": ["Copilot", " "],
            "enforcement": ["instruction"],
            "verification": ["ide-telemetry"],
        },
        "Unassisted": {
            "allowedTools": ["Copilot"],
            "enforcement": ["locked-environment"],
            "verification": ["screen-recording"],
        },
    },
    "deviationStrategy": "itt",
}


def test_the_ethics_approval_is_saved_kept_and_cleared(client_no_protocol):
    stated = _save(client_no_protocol, ethicsRef=" EK-2026-14 ")["protocol"]
    assert stated["study"]["ethicsRef"] == "EK-2026-14"
    kept = _save(client_no_protocol, **_keep(stated))["protocol"]
    assert kept["study"]["ethicsRef"] == "EK-2026-14"
    cleared = _save(client_no_protocol, **_keep(kept), ethicsRef="")
    assert cleared["valid"] is True, cleared
    assert "ethicsRef" not in cleared["protocol"]["study"]


def test_the_places_are_saved_kept_and_cleared(client_no_protocol):
    typed = [" Hamburg ", "Christ  church", "hamburg", " "]
    stated = _save(client_no_protocol, places=typed)["protocol"]
    assert stated["participants"]["places"] == ["Hamburg", "Christ church"]
    kept = _save(client_no_protocol, **_keep(stated))["protocol"]
    assert kept["participants"]["places"] == stated["participants"]["places"]
    cleared = _save(client_no_protocol, **_keep(kept), places=[])
    assert cleared["valid"] is True, cleared
    assert "places" not in cleared["protocol"]["participants"]


def test_how_the_conditions_differ_is_saved_kept_and_cleared(client_no_protocol):
    words = "The training is one hour online, in the week between the tests."
    stated = _save(client_no_protocol, conditionsDiffer=f" {words} ")["protocol"]
    assert stated["conditionsDiffer"] == words
    kept = _save(client_no_protocol, **_keep(stated))["protocol"]
    assert kept["conditionsDiffer"] == words
    cleared = _save(client_no_protocol, **_keep(kept), conditionsDiffer="")
    assert cleared["valid"] is True, cleared
    assert "conditionsDiffer" not in cleared["protocol"]


def test_ai_rules_are_saved_kept_renamed_and_cleared(client_no_protocol):
    from protocol.ai_access import ai_access_warnings

    control = {"controlConditions": ["Unassisted"]}
    plain = _save(client_no_protocol, **control, aiAccess=None)["protocol"]
    assert "aiAccess" not in plain
    assert [w["code"] for w in ai_access_warnings(plain)] == ["ai-access-undeclared"]

    ruled = _save(client_no_protocol, **_keep(plain), **control, aiAccess=AI_RULES)
    assert ruled["valid"] is True, ruled
    protocol = ruled["protocol"]
    assert protocol["aiAccess"] == {
        "conditions": {
            "AI-assisted": {
                "aiAllowed": True,
                "allowedTools": ["Copilot"],
                "enforcement": ["instruction"],
                "verification": ["ide-telemetry"],
            },
            # No tool list where participants work without AI.
            "Unassisted": {
                "aiAllowed": False,
                "enforcement": ["locked-environment"],
                "verification": ["screen-recording"],
            },
        },
        "deviationStrategy": "itt",
    }
    assert ai_access_warnings(protocol) == []

    renamed = _save(
        client_no_protocol,
        **{**_keep(protocol), "conditions": ["Copilot", "No AI"]},
        controlConditions=["No AI"],
    )["protocol"]
    assert renamed["aiAccess"]["conditions"]["No AI"]["aiAllowed"] is False
    assert list(renamed["aiAccess"]["conditions"]) == ["Copilot", "No AI"]

    problem = _save(client_no_protocol, status=422, **_keep(renamed), aiAccess=AI_RULES)
    assert "AI rules name a condition" in problem
    cleared = _save(client_no_protocol, **_keep(renamed), aiAccess=None)["protocol"]
    assert "aiAccess" not in cleared


def test_a_one_condition_study_can_be_saved_applied_and_run(client_no_protocol):
    study, start = _from_template(client_no_protocol, design("watching-developers"))
    condition = start["conditions"]
    assert len(condition) == 1
    edited = _save(
        client_no_protocol,
        study,
        **_keep(start, counterbalanced=False, plannedParticipants=6),
    )
    assert edited["valid"] is True, edited
    assert edited["protocol"]["conditions"] == condition
    applied = client_no_protocol.post(
        f"/studies/{study}/conversation/approve",
        json={"compilationId": edited["compilationId"], "approvedBy": "Owner"},
    )
    assert applied.status_code == 200, applied.text
    links = client_no_protocol.post(
        f"/studies/{study}/enrollment/tokens", json={"count": 3}
    )
    assert links.status_code == 200, links.text
    assert [link["conditionOrder"] for link in links.json()] == [condition] * 3


def test_a_new_condition_joins_the_tasks_that_ran_in_every_condition(
    client_no_protocol,
):
    saved = _save(client_no_protocol)["protocol"]
    assert saved["tasks"][0]["conditions"] == ["AI-assisted", "Unassisted"]
    three = ["AI-assisted", "Unassisted", "Agent"]
    grown = _save(
        client_no_protocol,
        **_keep(saved, conditions=three, conditionsFrom=[*saved["conditions"], None]),
    )
    assert grown["valid"] is True, grown
    assert grown["protocol"]["tasks"][0]["conditions"] == three
    between = _save(
        client_no_protocol, **_keep(grown["protocol"], design="between-subjects")
    )
    assert between["valid"] is True, between
    within = _save(
        client_no_protocol, **_keep(between["protocol"], design="within-subjects")
    )
    assert within["valid"] is True, within
    two = ["AI-assisted", "Agent"]
    fewer = _save(
        client_no_protocol,
        **_keep(within["protocol"], conditions=two, conditionsFrom=two),
    )
    assert fewer["protocol"]["tasks"][0]["conditions"] == two


def test_a_task_limited_to_some_conditions_keeps_its_limit():
    from middleware import protocol_form

    protocol = {
        "conditions": ["A", "B"],
        "tasks": [
            {"id": "both", "conditions": ["B", "A"]},
            {"id": "only-a", "conditions": ["A"]},
        ],
        "instruments": {"surveys": [{"id": "after", "conditions": ["A", "B"]}]},
    }
    out = protocol_form.rename_conditions(protocol, ["A", "B", "C"], ["A", "B", None])
    assert [t["conditions"] for t in out["tasks"]] == [["A", "B", "C"], ["A"]]
    assert out["instruments"]["surveys"][0]["conditions"] == ["A", "B", "C"]


def test_a_condition_with_no_task_is_explained_in_plain_words(client_no_protocol):
    seed = design("with-and-without-ai")
    first, second = seed["conditions"]
    seed["tasks"][0]["conditions"] = [first]
    seed["tasks"][1]["conditions"] = [second]
    study = client_no_protocol.post(
        "/studies", json={"name": "Limited", "protocol": seed}
    ).json()["id"]
    draft = client_no_protocol.post(
        f"/studies/{study}/conversation/compile", json={}
    ).json()["protocol"]
    problem = _save(
        client_no_protocol,
        study,
        status=422,
        **_keep(
            draft,
            conditions=[first, second, "Agent"],
            conditionsFrom=[first, second, None],
        ),
    )
    assert problem == "“Agent” has no task. Add a task that runs in every condition."


def _form_of(protocol: dict) -> dict:
    """The form as it opens on ``protocol``, sent back unchanged."""
    session = protocol["session"]
    tasks = protocol.get("tasks") or [{"description": session["taskDescription"]}]
    measures = [m for m in protocol.get("measures") or [] if isinstance(m, dict)]
    questions = protocol["researchQuestions"]
    return {
        "title": protocol["study"]["title"],
        "researchQuestions": [rq["text"] for rq in questions],
        "questionsFrom": [rq["id"] for rq in questions],
        "design": protocol["participants"]["design"],
        "counterbalanced": protocol["participants"].get("counterbalanced", False),
        "conditions": protocol["conditions"],
        "conditionsFrom": protocol["conditions"],
        "participantDescription": protocol["participants"].get("description")
        or "Python developers",
        "plannedParticipants": protocol["participants"]["planned"],
        "sessionMinutes": session.get("durationMinutes", 45),
        "taskDescription": tasks[0]["description"].strip(),
        "taskEdits": [
            {
                "id": task.get("id"),
                "title": task.get("title", ""),
                "description": task["description"].strip(),
                "minutes": task.get("minutes"),
            }
            for task in tasks
        ],
        # An old-format draft has no typed measure, and the form needs one.
        "measures": [m["construct"] for m in measures] or ["time to first green"],
        "measureIds": [] if measures else ["E1"],
        "existingMeasureIds": [m["id"] for m in measures],
        "typedMeasures": True,
    }


@pytest.mark.parametrize("template", [row["id"] for row in designs.catalogue()])
def test_saving_a_template_draft_unchanged_keeps_what_it_holds(
    client_no_protocol, template
):
    seed = design(template)
    study = client_no_protocol.post(
        "/studies", json={"name": "Unchanged", "protocol": seed}
    ).json()["id"]
    before = client_no_protocol.post(
        f"/studies/{study}/conversation/compile", json={}
    ).json()["protocol"]
    saved = _save(client_no_protocol, study, **_form_of(before))
    assert saved["valid"] is True, saved
    after = saved["protocol"]
    for key in ("literature", "phases", "conditions", "aiAccess", "controlConditions"):
        assert after.get(key) == before.get(key), key
    for name, settings in before["instruments"].items():
        now = after["instruments"][name]
        # A measure the form needed may switch an instrument on.
        assert (now | settings if isinstance(now, dict) else settings) == now, name
    assert {k: v for k, v in after["participants"].items() if k != "description"} == {
        k: v for k, v in before["participants"].items() if k != "description"
    }
    recipes = {e["rq"]: set(e["recipes"]) for e in after["analysisPlan"]}
    for entry in before.get("analysisPlan") or []:
        assert set(entry["recipes"]) <= recipes[entry["rq"]], entry
    assert after["tasks"] == before["tasks"]
    assert after["measures"] == before["measures"]
    assert not any(w.startswith("From the") for w in saved["warnings"])


def test_template_notes_are_not_repeated_on_every_save(client_no_protocol):
    first = _save(client_no_protocol)
    note = (
        "Added with StudyCode: the code-complexity metrics, computed from the "
        "participant's code after each session."
    )
    assert note in first["warnings"]
    assert not any(w.startswith("From the") for w in first["warnings"])
    again = _save(client_no_protocol, **_keep(first["protocol"], title="Renamed"))
    assert note not in again["warnings"]


def test_marking_a_condition_without_ai_updates_the_kept_ai_rules(
    client_no_protocol,
):
    ruled = _save(client_no_protocol, aiAccess=AI_RULES)["protocol"]
    assert ruled["aiAccess"]["conditions"]["Unassisted"]["aiAllowed"] is True
    marked = _save(
        client_no_protocol, **_keep(ruled), controlConditions=["Unassisted"]
    )["protocol"]
    rule = marked["aiAccess"]["conditions"]["Unassisted"]
    assert rule["aiAllowed"] is False and "allowedTools" not in rule
    assert marked["aiAccess"]["conditions"]["AI-assisted"]["aiAllowed"] is True
    # Not sent at all: the marks and the rules stay as they are.
    kept = _save(client_no_protocol, **_keep(marked))["protocol"]
    assert kept["aiAccess"] == marked["aiAccess"]
    unmarked = _save(client_no_protocol, **_keep(kept), controlConditions=[])
    assert unmarked["protocol"]["aiAccess"]["conditions"]["Unassisted"]["aiAllowed"]


def test_the_sensitivity_analysis_mark_is_kept_until_the_data_stay_put(
    client_no_protocol,
):
    rules = {**AI_RULES, "deviationStrategy": "per-protocol"}
    marked = _save(client_no_protocol, aiAccess={**rules, "sensitivityAnalysis": True})[
        "protocol"
    ]
    assert marked["aiAccess"]["sensitivityAnalysis"] is True
    resent = _save(client_no_protocol, **_keep(marked), aiAccess=rules)["protocol"]
    assert resent["aiAccess"]["sensitivityAnalysis"] is True
    unsent = _save(client_no_protocol, **_keep(resent), title="Renamed")["protocol"]
    assert unsent["aiAccess"]["sensitivityAnalysis"] is True
    off = _save(
        client_no_protocol,
        **_keep(unsent),
        aiAccess={**rules, "sensitivityAnalysis": False},
    )["protocol"]
    assert off["aiAccess"]["sensitivityAnalysis"] is False
    itt = _save(
        client_no_protocol,
        **_keep(off),
        aiAccess={**AI_RULES, "sensitivityAnalysis": True},
    )["protocol"]
    assert "sensitivityAnalysis" not in itt["aiAccess"]


def test_recorders_are_saved_kept_and_cleared(client_no_protocol):
    typed = {
        **BODY,
        "typedMeasures": True,
        "measures": ["Time to first passing test"],
        "measureIds": ["E1"],
    }

    def save(**fields):
        response = client_no_protocol.post(
            "/studies/pilot/quick-protocol", json={**typed, **fields}
        )
        assert response.status_code == 200, response.text
        assert response.json()["valid"], response.json()["errors"]
        return response.json()["protocol"]

    draft = save(recorders=["gaze", "browser", "gaze"])
    assert draft["protocolVersion"] == 7
    assert draft["instruments"]["recorders"] == ["gaze", "browser"]
    # A client that doesn't know the field leaves it as it was.
    assert save()["instruments"]["recorders"] == ["gaze", "browser"]
    assert "recorders" not in save(recorders=[])["instruments"]
    refused = client_no_protocol.post(
        "/studies/pilot/quick-protocol", json={**typed, "recorders": ["../x"]}
    )
    assert refused.status_code == 422


GAZE_ONLY = {
    "typedMeasures": True,
    "measures": ["fixation duration"],
    "measureIds": ["E11"],
    "recorders": ["gaze"],
    "studyCode": False,
}


def test_a_study_can_leave_studycode_out_and_take_it_back(client_no_protocol):
    saved = _save(client_no_protocol, **GAZE_ONLY)
    assert saved["valid"], saved["errors"]
    draft = saved["protocol"]
    assert draft["instruments"] == {"recorders": ["gaze"]}
    assert "capture" not in draft
    text = "\n".join(measures_markdown(design_card(draft)))
    assert "| Eye tracking |" in text
    # Nothing the study no longer has is announced as added by the template.
    assert not any("metrics" in w for w in saved["warnings"])
    # A client that doesn't know the field leaves it as it was.
    kept = _save(client_no_protocol, **_keep(draft, title="Renamed"))["protocol"]
    assert kept["instruments"] == {"recorders": ["gaze"]}
    back = _save(client_no_protocol, **_keep(kept), studyCode=True)["protocol"]
    assert {"studycode", "metrics"} <= set(back["instruments"])
    assert back["instruments"]["recorders"] == ["gaze"]
    off = _save(client_no_protocol, **_keep(back), studyCode=False)["protocol"]
    assert off["instruments"] == {"recorders": ["gaze"]}


def test_studygaze_asks_the_questionnaires_of_a_study_without_studycode(
    client_no_protocol,
):
    asked = {
        "measures": ["mental demand", "pre-task skill"],
        "measureIds": ["S1", "S10"],
    }
    draft = _save(client_no_protocol, **{**GAZE_ONLY, **asked})["protocol"]
    assert set(draft["instruments"]) == {"recorders", "surveys"}
    assert draft["covariate"]["instrument"] == "pre-task-skill"
    assert not uses_studycode(draft)
    # Kept when the form saves the study again, and by a client without the field.
    again = _save(client_no_protocol, **_keep(draft, title="Renamed"))
    assert again["valid"], again["errors"]
    assert again["protocol"]["instruments"] == draft["instruments"]
    # Nothing recorded by StudyGaze: nobody would ask.
    refused = client_no_protocol.post(
        "/studies/pilot/quick-protocol",
        json={**BODY, **GAZE_ONLY, **asked, "recorders": []},
    )
    assert refused.status_code == 422, refused.text
    assert "“mental demand”" in refused.json()["detail"]


def test_a_study_asks_its_own_statements_as_one_measure(client_no_protocol):
    asked = ["I felt in control", " I trusted the result ", "", "I felt in control"]
    saved = _save(client_no_protocol, **GAZE_ONLY, statements=asked)
    assert saved["valid"], saved["errors"]
    draft = saved["protocol"]
    survey = draft["instruments"]["surveys"][0]
    assert [item["text"] for item in survey["items"]] == [asked[0], asked[1].strip()]
    assert [m["id"] for m in draft["measures"]] == ["E11", "statements"]
    assert set(_plan(draft)["RQ-1"]) == {"gaze-by-condition", "typed-measures"}
    # A client that doesn't know the field keeps them; one that does replaces them.
    kept = _save(client_no_protocol, **_keep(draft, title="Renamed"))["protocol"]
    assert kept["instruments"] == draft["instruments"]
    others = _keep(draft, measures=["fixation duration"], existingMeasureIds=["E11"])
    changed = _save(client_no_protocol, **others, statements=["It was easy"])
    fields = [m["fields"] for m in changed["protocol"]["measures"]]
    assert fields[1] == ["survey_response.responses.it_was_easy"]
    cleared = _save(client_no_protocol, **others, statements=[])["protocol"]
    assert cleared["instruments"] == {"recorders": ["gaze"]}
    assert _plan(cleared) == {"RQ-1": ["gaze-by-condition"]}
    # Rated after each picture StudyGaze shows; StudyCode shows none.
    pictures = {**others, "statements": asked, "perPicture": True}
    rated = _save(client_no_protocol, **pictures)
    assert rated["valid"], rated["errors"]
    assert rated["protocol"]["instruments"]["surveys"][0]["timing"] == "each-picture"
    refused = _save(client_no_protocol, **pictures, studyCode=True)
    assert any("only without StudyCode" in error for error in refused["errors"])
    # On another scale, whose words the researcher may choose.
    bought = {**others, "statements": ["Would you buy it?"]}
    for answers, scale in (
        ({"points": 2}, [0, 1, "No", "Yes"]),
        ({"points": 9, "low": " Ugly "}, [1, 9, "Ugly", "Strongly agree"]),
    ):
        saved = _save(client_no_protocol, **bought, statementAnswers=answers)
        assert saved["valid"], saved["errors"]
        survey = saved["protocol"]["instruments"]["surveys"][0]
        asks = survey["items"][0]["scale"]
        assert [asks[k] for k in ("min", "max", "lowLabel", "highLabel")] == scale
        assert "instructions" not in survey
    # They are enough on their own, wherever something asks them.
    alone = {"measures": [], "measureIds": [], "typedMeasures": True}
    for studycode, recorders in ((True, []), (False, ["screen"])):
        only = _save(
            client_no_protocol,
            **alone,
            statements=asked,
            studyCode=studycode,
            recorders=recorders,
        )
        assert only["valid"], only["errors"]
        assert [m["id"] for m in only["protocol"]["measures"]] == ["statements"]
    # Also as the first thing a new study says.
    client_no_protocol.post("/studies", json={"name": "Fresh"})
    first = _save(client_no_protocol, "fresh", **alone, statements=asked)
    assert first["valid"], first["errors"]
    assert first["protocol"]["protocolVersion"] == 7
    refused = _save(client_no_protocol, status=422, **alone, statements=[" "])
    assert refused == "Choose at least one measure."
    refused = _save(
        client_no_protocol,
        status=422,
        **alone,
        statements=asked,
        studyCode=False,
        recorders=[],
    )
    assert "“agreement with statements” needs StudyCode" in refused


def test_a_study_asks_its_own_questionnaires(client_no_protocol):
    agree = {"min": 1, "max": 7, "step": 1, "lowLabel": "No", "highLabel": "Yes"}
    quiz = {
        "id": "quiz",
        "version": "1.0",
        "title": "Quiz",
        "timing": "post-task",
        "language": "en",
        "items": [
            {
                "id": "capital",
                "text": "Which is the capital?",
                "options": [{"id": "1", "text": "Bern"}, {"id": "2", "text": "Rome"}],
                "correct": "1",
            },
            {"id": "sure", "text": "How sure are you?", "scale": agree},
            {"id": "why", "text": "Why?", "write": "lines"},
        ],
        "scales": [
            {"id": "right", "label": "Right answers", "items": ["capital"]}
            | {"rule": "right"}
        ],
        "scoring": "scales",
        "translations": {"de": {"/title": "Fragen"}},
    }
    chosen = {
        **GAZE_ONLY,
        "measures": ["Quiz: Right answers", "Quiz: How sure are you?"],
        "measureIds": [],
        "existingMeasureIds": ["quiz-right", "quiz_sure"],
        "mainMeasure": "quiz-right",
    }
    saved = _save(client_no_protocol, **chosen, questionnaires=[quiz])
    assert saved["valid"], saved["errors"]
    draft = saved["protocol"]
    assert draft["instruments"]["surveys"] == [quiz]
    assert [m["fields"] for m in draft["measures"]] == [
        ["survey_response.scoreGroups.right"],
        ["survey_response.responses.sure"],
    ]
    assert draft["mainMeasure"] == "quiz-right"
    # A client that doesn't know the field keeps them; the chat does too.
    kept = _save(client_no_protocol, **_keep(draft, title="Renamed"))["protocol"]
    assert kept["instruments"] == draft["instruments"]
    # Asked without being compared, and beside a questionnaire of the library.
    beside = {**GAZE_ONLY, "measures": ["usability"], "measureIds": ["S9"]}
    both = _save(client_no_protocol, **beside, questionnaires=[quiz])
    assert both["valid"], both["errors"]
    asked = [survey["id"] for survey in both["protocol"]["instruments"]["surveys"]]
    assert asked == ["quiz", "sus"]
    assert [m["id"] for m in both["protocol"]["measures"]] == ["S9"]
    # What can't be asked is said, with its name.
    broken = {**quiz, "items": quiz["items"][:1], "scales": [], "scoring": "none"}
    broken["items"] = [{**broken["items"][0], "options": [{"id": "1", "text": "A"}]}]
    for wrong, why in (
        ([broken], "“Quiz” can’t be asked yet"),
        ([quiz, quiz], "Two questionnaires are called “quiz”"),
        ([{**quiz, "id": "results"}], "Two questionnaires are called “results”"),
    ):
        refused = _save(client_no_protocol, status=422, **beside, questionnaires=wrong)
        assert why in refused
    # StudyCode can't show these questions.
    coding = {**beside, "studyCode": True}
    refused = _save(client_no_protocol, **coding, questionnaires=[quiz])
    assert any("Everything else needs StudyGaze" in e for e in refused["errors"])


def test_a_questionnaire_can_be_asked_with_some_of_the_tasks(client_no_protocol):
    halfway = {
        "id": "halfway",
        "version": "1.0",
        "title": "Halfway",
        "timing": "post-task",
        "items": [{"id": "why", "text": "Why?", "write": "lines"}],
        "scoring": "none",
    }

    def task(title, asked, ident=None):
        described = {"title": title, "description": f"{title} it.", "minutes": 20}
        return {"id": ident, **described, "questionnaires": asked}

    def saved(*tasks):
        body = {"taskEdits": list(tasks), "questionnaires": [halfway]}
        draft = _save(client_no_protocol, **GAZE_ONLY, **body)
        assert draft["valid"], draft["errors"]
        (survey,) = draft["protocol"]["instruments"]["surveys"]
        return [t["id"] for t in draft["protocol"]["tasks"]], survey.get("tasks")

    (read, code), asked = saved(task("Read", ["halfway"]), task("Code", []))
    assert asked == [read]
    # The same with a third task, and once its own task is taken out.
    again = task("Read", ["halfway"], read), task("Code", [], code)
    (_, _, third), asked = saved(*again, task("Test", ["halfway"]))
    assert asked == [read, third]
    _, asked = saved(task("Code", [], code))
    assert asked is None


def test_a_new_study_with_studycode_and_a_questionnaire_records_code(
    client_no_protocol,
):
    client_no_protocol.post("/studies", json={"name": "Fresh"})
    (sus,) = [s for s in shipped_instruments() if s["id"] == "sus"]
    chosen = {"measures": ["usability"], "measureIds": ["S9"], "typedMeasures": True}
    saved = _save(
        client_no_protocol, "fresh", **chosen, studyCode=True, questionnaires=[sus]
    )
    assert saved["valid"], saved["errors"]
    assert "studycode" in saved["protocol"]["instruments"]


def test_translated_statements_stay_while_their_words_do(client_no_protocol):
    asked = ["I felt in control", "I trusted the result"]
    saved = _save(client_no_protocol, **GAZE_ONLY, statements=asked)["protocol"]
    (survey,) = saved["instruments"]["surveys"]
    german = {**survey, "translations": {"de": {"/title": "Aussagen"}}}
    keep = _keep(saved)
    edited = _save(client_no_protocol, **keep, questionnaires=[german])["protocol"]
    assert edited["instruments"]["surveys"] == [german]
    others = _keep(edited, measures=["fixation duration"], existingMeasureIds=["E11"])
    same = _save(client_no_protocol, **others, statements=asked)["protocol"]
    assert same["instruments"]["surveys"] == [german]
    changed = _save(client_no_protocol, **others, statements=asked[:1])["protocol"]
    assert "translations" not in changed["instruments"]["surveys"][0]


@pytest.mark.parametrize("sent", [{"studyCode": False}, {}])
def test_without_studycode_its_measures_and_checks_are_refused(
    client_no_protocol, sent
):
    if not sent:  # the saved draft already leaves it out
        _save(client_no_protocol, **GAZE_ONLY)
    body = {**BODY, **GAZE_ONLY, **sent}
    if not sent:
        del body["studyCode"]

    def refusal(**fields):
        response = client_no_protocol.post(
            "/studies/pilot/quick-protocol", json={**body, **fields}
        )
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    assert "“time to first green” needs StudyCode" in refusal(
        measures=["fixation duration", "time to first green"],
        measureIds=["E11", "E1"],
    )
    rules = json.loads(json.dumps(AI_RULES))
    for rule in rules["conditions"].values():
        rule["verification"] = ["ide-telemetry"]
    assert "checked with StudyCode" in refusal(aiAccess=rules)


def test_an_observation_study_has_one_condition_and_every_task(client_no_protocol):
    saved = _save(
        client_no_protocol,
        design="between-subjects",
        conditions=["Everyone"],
        plannedParticipants=4,
        taskEdits=[
            {"title": name, "description": f"Work on the {name} issue.", "minutes": 10}
            for name in ("first", "second")
        ],
    )
    assert saved["valid"], saved["errors"]
    draft = saved["protocol"]
    assert draft["conditions"] == ["Everyone"]
    assert len(assign(draft, 0)) == 2
    assert not any("condition" in w for w in saved["warnings"])


def _groups(client: TestClient, **changes) -> dict:
    body = {
        "design": "between-subjects",
        "conditions": ["Novices", "Experts"],
        "groups": True,
        "typedMeasures": True,
    }
    return _save(client, **{**body, **changes})["protocol"]


def test_existing_groups_stay_until_the_design_changes(client_no_protocol: TestClient):
    protocol = _groups(client_no_protocol)
    assert protocol["participants"]["groups"] is True
    assert protocol["protocolVersion"] == 7
    # A client that doesn't know the field keeps it.
    kept = _groups(client_no_protocol, groups=None)
    assert kept["participants"]["groups"] is True
    crossed = _groups(client_no_protocol, design="within-subjects")
    assert "groups" not in crossed["participants"]
    drawn = _groups(client_no_protocol, groups=False)
    assert "groups" not in drawn["participants"]


def test_two_factors_hold_as_long_as_the_conditions_are_theirs(client_no_protocol):
    factors = [["List", "Grid"], ["Small", "Large"]]
    crossed = ["List + Small", "List + Large", "Grid + Small", "Grid + Large"]
    body = {"design": "within-subjects", "conditions": crossed, "typedMeasures": True}
    made = _save(client_no_protocol, **body, factors=factors)
    assert made["valid"], made["errors"]
    assert made["protocol"]["factors"] == factors
    # A client that doesn't know the field keeps it.
    assert _save(client_no_protocol, **body)["protocol"]["factors"] == factors
    assert "factors" not in _save(client_no_protocol, **body, factors=[])["protocol"]
    _save(client_no_protocol, **body, factors=factors)
    fewer = _save(client_no_protocol, **{**body, "conditions": crossed[:3]})
    assert "factors" not in fewer["protocol"]
    apart = {**body, "design": "between-subjects", "factors": factors}
    assert "four combinations" in _save(client_no_protocol, status=422, **apart)


def test_the_second_factor_can_be_groups_of_people(client_no_protocol):
    factors = [["List", "Grid"], ["Novices", "Experts"]]
    crossed = ["List + Novices", "List + Experts", "Grid + Novices", "Grid + Experts"]
    body = {"design": "within-subjects", "conditions": crossed, "typedMeasures": True}
    groups = {"factors": factors, "secondFactor": "between-subjects", "groups": True}

    def people(**changes) -> dict:
        saved = _save(client_no_protocol, **body, **changes)
        assert saved["valid"], saved["errors"]
        return saved["protocol"]["participants"]

    made = people(**groups)
    assert made["secondFactor"] == "between-subjects" and made["groups"] is True
    # A client that doesn't know the fields keeps them.
    assert people() == made
    drawn = people(**{**groups, "groups": False})
    assert drawn["secondFactor"] == "between-subjects" and "groups" not in drawn
    # Everyone does all four, so there is no group to belong to.
    assert not {"secondFactor", "groups"} & set(people(factors=factors))
    people(**groups)
    assert not {"secondFactor", "groups"} & set(people(factors=[]))


def test_the_main_question_of_two_factors(client_no_protocol):
    factors = [["List", "Grid"], ["Novices", "Experts"]]
    crossed = ["List + Novices", "List + Experts", "Grid + Novices", "Grid + Experts"]
    body = {"design": "within-subjects", "conditions": crossed, "typedMeasures": True}

    def main(**changes) -> str | None:
        saved = _save(client_no_protocol, **body, **changes)
        assert saved["valid"], saved["errors"]
        return saved["protocol"].get("mainAnswer")

    # Everyone does all four: which of the three answers matters isn't known.
    assert main(factors=factors) is None
    assert main(factors=factors, mainAnswer="first") == main() == "first"
    assert main(factors=[]) is None
    # Groups that all do both are compared in how they change, unless said otherwise.
    groups = {"factors": factors, "secondFactor": "between-subjects"}
    assert main(**groups) == "interaction"
    assert main(**groups, mainAnswer="all") == main(**groups) == "all"


def test_the_results_a_researcher_enters_share_one_question(client_no_protocol):
    asked = {
        "researchQuestions": ["Which site is easier?", "Where do people err less?"],
        "measures": ["usability"],
        "measureIds": ["S9"],
        "results": [{"name": "Errors"}, {"name": "Finished?", "highest": 1}],
        "typedMeasures": True,
        "studyCode": False,
        "recorders": ["screen"],
    }
    first = _save(client_no_protocol, **asked, measureQuestions={"results": 1})
    assert first["valid"] is True, first
    rows = {m["id"]: m.get("rq") for m in first["protocol"]["measures"]}
    assert rows["results-errors"] == rows["results-finished"] == "RQ-2"
    assert rows["S9"] != "RQ-2"
    refused = _save(client_no_protocol, status=422, **{**asked, "studyCode": True})
    assert "a study with StudyCode can’t have them" in refused


def test_areas_bring_the_eye_tracker_and_leave_with_it(client_no_protocol):
    asked = {
        "measures": [],
        "measureIds": [],
        "areas": ["Price tag", "Warning sign?", "Price tag"],
        "typedMeasures": True,
        "studyCode": False,
        "recorders": ["screen"],
    }
    made = _save(client_no_protocol, **asked, mainMeasure="Warning sign looked at?")
    assert made["valid"], made["errors"]
    protocol = made["protocol"]
    assert protocol["mainMeasure"] == "areas-warning_sign"
    assert {m["construct"] for m in protocol["measures"]} == {
        "Share of gaze on Price tag",
        "Warning sign looked at?",
    }
    assert "gaze" in protocol["instruments"]["recorders"]
    refused = _save(client_no_protocol, status=422, **{**asked, "studyCode": True})
    assert "Areas are drawn in StudyGaze" in refused
    # Saved without them, the study has neither the areas nor their measures.
    time = {"measures": ["time on task"], "measureIds": ["E14"], "areas": []}
    without = _save(client_no_protocol, **{**asked, **time})["protocol"]
    assert [m["id"] for m in without["measures"]] == ["E14"]
    assert "surveys" not in without["instruments"]


def test_the_main_measure_leads_and_goes_with_its_measure(client_no_protocol):
    asked = {
        "measures": ["time on task", "usability"],
        "measureIds": ["E14", "S9"],
        "results": [{"name": "Errors", "highest": 9}],
        "typedMeasures": True,
        "studyCode": False,
        "recorders": ["screen"],
    }

    def saved(**changes) -> tuple:
        made = _save(client_no_protocol, **{**asked, **changes})
        assert made["valid"], made["errors"]
        ids = [row["id"] for row in made["protocol"]["measures"]]
        return made["protocol"].get("mainMeasure"), ids

    assert saved(mainMeasure="S9") == ("S9", ["S9", "E14", "results-errors"])
    # Its name works too: a result gets its id only when it is saved.
    main, ids = saved(mainMeasure="Errors")
    assert main == ids[0] == "results-errors"
    # A client that doesn't know the field keeps it, as long as it is measured.
    assert saved()[0] == "results-errors"
    assert saved(results=[])[0] is None
    assert saved(mainMeasure="")[0] is None


def test_measures_of_one_condition_can_be_related(client_no_protocol):
    asked = {
        "conditions": ["Everyone"],
        "controlConditions": [],
        "design": "between-subjects",
        "counterbalanced": False,
        "measures": ["time on task", "usability"],
        "measureIds": ["E14", "S9"],
        "results": [{"name": "Facts found", "highest": 9}],
        "typedMeasures": True,
        "studyCode": False,
        "recorders": ["screen"],
    }

    def saved(**changes) -> tuple:
        made = _save(client_no_protocol, **{**asked, **changes})
        assert made["valid"], made["errors"]
        plan = [r for e in made["protocol"]["analysisPlan"] for r in e["recipes"]]
        return made["protocol"].get("mainMeasure"), "correlation" in plan, len(plan)

    # Without the design a study of one condition has no main measure.
    assert saved(mainMeasure="S9")[:2] == (None, False)
    assert saved(relate=True, mainMeasure="Facts found")[:2] == (
        "results-facts_found",
        True,
    )
    # A client that doesn't know the design keeps it, and it is planned once.
    kept = saved()
    assert kept[:2] == ("results-facts_found", True) and kept == saved()
    # The measures are still described, by their own analysis.
    assert kept[2] > 1
    # Without a choice, the first measure is the main one.
    assert saved(results=[])[:2] == ("E14", True)
    # One measure has nothing to be related to, and two conditions are compared.
    alone = {"measureIds": ["E14"], "measures": ["time on task"], "results": []}
    assert saved(**alone)[:2] == (None, False)
    saved(relate=True)
    assert saved(relate=False)[:2] == (None, False)
    saved(relate=True)
    assert not saved(conditions=["Old", "New"])[1]


def test_a_relation_answers_the_question_of_its_measure(client_no_protocol):
    made = _save(
        client_no_protocol,
        researchQuestions=["Does usability go with time?", "Do facts go with time?"],
        conditions=["Everyone"],
        controlConditions=[],
        design="between-subjects",
        counterbalanced=False,
        measures=["time on task", "usability"],
        measureIds=["E14", "S9"],
        results=[{"name": "Facts found", "highest": 9}],
        measureQuestions={"E14": 0, "S9": 0, "results-facts_found": 1},
        relate=True,
        mainMeasure="E14",
        typedMeasures=True,
        studyCode=False,
        recorders=["screen"],
    )
    assert made["valid"], made["errors"]
    plan = {e["rq"]: e["recipes"] for e in made["protocol"]["analysisPlan"]}
    assert [recipes[0] for recipes in plan.values()] == ["correlation"] * 2


def test_each_measure_goes_with_the_question_it_answers(client_no_protocol):
    questions = [
        "Do people find the opening hours faster on the new website?",
        "Which website do people rate as more usable?",
        "Do fixations last longer on the old website?",
    ]
    recorded = {"typedMeasures": True, "studyCode": False, "recorders": ["screen"]}
    result = _save(
        client_no_protocol,
        researchQuestions=questions,
        measures=["time on task", "usability", "fixation duration"],
        measureIds=["E14", "S9", "E11"],
        measureQuestions={"E14": 2, "S9": 1, "E11": 0},
        **recorded,
    )
    first = result["protocol"]
    assert result["valid"] is True, result

    def answered(protocol: dict) -> dict:
        return {m["id"]: m.get("rq") for m in protocol["measures"]}

    assert answered(first) == {"E14": "RQ-3", "S9": "RQ-2", "E11": "RQ-1"}
    assert _plan(first) == {
        "RQ-1": ["gaze-by-condition"],
        "RQ-2": ["typed-measures"],
        "RQ-3": ["gaze-by-condition"],
    }
    assert list(_plan(first)) == ["RQ-1", "RQ-2", "RQ-3"]

    # Not sent, as from the chat: every measure keeps its question.
    kept = _save(client_no_protocol, **_keep(first), **recorded)["protocol"]
    assert answered(kept) == answered(first)
    assert _plan(kept) == _plan(first)
    # So does one the chat chooses again by its catalogue id.
    ids = {"measureIds": list(answered(first)), "existingMeasureIds": []}
    again = _save(client_no_protocol, **{**_keep(kept), **ids}, **recorded)["protocol"]
    assert answered(again) == answered(first)
    assert _plan(again) == _plan(first)

    # A measure moved to another question takes its analysis along.
    moved = _save(
        client_no_protocol,
        **_keep(again),
        **recorded,
        measureQuestions={"E14": 1},
    )["protocol"]
    assert answered(moved) == {**answered(first), "E14": "RQ-2"}
    assert _plan(moved) == {
        "RQ-1": ["gaze-by-condition"],
        "RQ-2": ["gaze-by-condition", "typed-measures"],
    }

    # With its question gone, the first one takes it over; with one question left,
    # nothing needs saying.
    one = _save(
        client_no_protocol,
        **_keep(moved, researchQuestions=questions[1:2], questionsFrom=["RQ-2"]),
        **recorded,
    )["protocol"]
    assert set(answered(one).values()) == {None}
    assert _plan(one) == {"RQ-2": ["gaze-by-condition", "typed-measures"]}
