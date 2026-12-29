"""Planning a study in the conversation, end to end over the API."""

from __future__ import annotations

import io
import urllib.error

import pytest
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings
from model_double import HEARD, Model, outage, plausible
from study_helpers import design

from middleware import assistant, design_assistant, study_plan

CHECKLIST = {
    "title": "Checklist study",
    "researchQuestions": ["Does an AI assistant change time to a passing test?"],
    "design": "within-subjects",
    "conditions": ["no assistant", "assistant"],
    "participantDescription": "Professional developers",
    "plannedParticipants": 20,
    "taskDescription": "Fix a failing test in a small Python service.",
    "sessionMinutes": 45,
    "measures": ["time to first green"],
    "measureIds": ["E1"],
    "typedMeasures": True,
    "counterbalanced": True,
}


@pytest.fixture()
def api(tmp_path, monkeypatch):
    def make(model: Model) -> TestClient:
        monkeypatch.setattr(assistant, "make_client", lambda *a, **k: model)
        settings = Settings(
            db_path=tmp_path / "t.sqlite3",
            data_dir=tmp_path / "data",
            port=8000,
            spa_dist=tmp_path / "no-dist",
        )
        client = TestClient(create_app(settings))
        client.post("/studies", json={"name": "s1"})
        return client

    return make


def _say(client: TestClient, text: str, study="s1", **extra) -> dict:
    r = client.post(
        f"/studies/{study}/conversation/turns", json={"text": text, **extra}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _unanswered(client: TestClient, text: str) -> dict:
    r = client.post("/studies/s1/conversation/turns", json={"text": text})
    assert r.status_code == 503, r.text
    return r.json()


def _compile(client: TestClient, study="s1") -> dict:
    r = client.post(f"/studies/{study}/conversation/compile", json={})
    assert r.status_code == 200, r.text
    return r.json()


def _undo(client: TestClient, turn: dict) -> None:
    (move,) = turn["moves"]
    r = client.post(
        f"/studies/s1/conversation/moves/{move['moveId']}/decision",
        json={"status": "rejected", "decidedBy": "Researcher"},
    )
    assert r.status_code == 200, r.text


def test_a_conversation_asks_then_plans_then_changes_one_thing(api):
    client = api(
        Model(
            [
                {"goal": HEARD["goal"], "conditions": HEARD["conditions"]},
                {"spoils": "no", "who": "Professional developers", "people": 34},
                {"measures": ["E1"], "tasks": HEARD["tasks"]},
                {"people": 40},
            ]
        )
    )
    first = _say(client, "Are developers faster with an AI assistant?")
    assert [q["topic"] for q in first["questions"]] == ["spoils"]
    assert not _compile(client)["valid"]

    second = _say(client, "Yes, 34 developers can do both.")
    assert [q["topic"] for q in second["questions"]] == ["outcome"]

    third = _say(client, "How fast they are, fixing bugs in two modules.")
    assert third["questions"] == []
    done = _compile(client)
    assert done["valid"], (done["errors"], done["unresolved"])
    protocol = done["protocol"]
    assert protocol["participants"]["design"] == "within-subjects"
    assert protocol["participants"]["planned"] == 34
    assert [t["title"] for t in protocol["tasks"]] == [
        "Billing module",
        "Booking module",
    ]

    _say(client, "Make it 40.")
    changed = _compile(client)["protocol"]
    assert changed["participants"]["planned"] == 40
    assert changed["tasks"] == protocol["tasks"]


def test_a_change_takes_effect_at_once_and_can_be_undone(api):
    client = api(Model([HEARD, {"people": 30}]))
    _say(client, "Here is my study.")
    turn = _say(client, "30 people.")
    assert [m["status"] for m in turn["moves"]] == ["accepted"]
    assert _compile(client)["protocol"]["participants"]["planned"] == 30
    _undo(client, turn)
    assert _compile(client)["protocol"]["participants"]["planned"] == 12


def test_a_question_changes_nothing(api):
    client = api(Model([HEARD, {"asks": "Why that design?"}], ["Plan.", "Because."]))
    _say(client, "Here is my study.")
    before = _compile(client)["yaml"]
    turn = _say(client, "Why that design?")
    assert turn["text"] == "Because."
    assert turn["moves"] == []
    assert _compile(client)["yaml"] == before


def test_whoever_knows_nothing_more_still_gets_a_complete_plan(api):
    model = Model([{"goal": "Is the new menu easier to use than the old one?"}])
    model.hears.append({"unsure": True})
    client = api(model)
    turn = _say(client, "Is our new menu better?")
    turns = 1
    while turn["questions"] and turn["questions"][0]["topic"] != "next":
        turn = _say(client, "I don't know, what would you do?")
        turns += 1
        assert turns <= 8, "the conversation doesn't come to an end"
    done = _compile(client)
    assert done["valid"], (done["errors"], done["unresolved"])


def test_a_finished_plan_ends_the_conversation(api):
    model = Model([{**HEARD, "people": 34}, {"unsure": True}, {"done": True}])
    client = api(model)
    _say(client, "Here is my study.")
    for text in ("I don't know, what would you do?", "Looks good, let's go on."):
        turn = _say(client, text)
        assert turn["questions"] == [] and turn["moves"] == []
        assert "Nothing is left for them to decide" in model.asked("say")[-1]


def test_whoever_cannot_say_whether_one_spoils_the_next_hears_what_was_chosen(api):
    model = Model(
        [
            {"goal": HEARD["goal"], "conditions": HEARD["conditions"]},
            {"unsure": True},
        ]
    )
    client = api(model)
    assert _say(client, "Is AI faster?")["questions"][0]["topic"] == "spoils"
    _say(client, "I don't know, what would you do?")
    assert "Who does what: the same people do all" in model.asked("say")[-1]


def test_a_researcher_who_wants_a_draft_gets_it_at_once(api):
    client = api(Model([{"goal": HEARD["goal"], "handOver": True}]))
    turn = _say(client, "Are developers faster with AI? Just draft something.")
    assert [q["topic"] for q in turn["questions"]] in ([], ["next"])
    assert _compile(client)["valid"]


def test_a_few_more_people_are_no_reason_to_warn_again(api):
    model = Model([{**HEARD, "people": 25}, {"people": 26}, {"people": 12}])
    client = api(model)
    for text in ("About 25 can come.", "Then 26.", "No, only 12."):
        _say(client, text)
    warned = [
        "Tell them this" in prompt and "fairly" in prompt.split("What to do")[1]
        for prompt in model.asked("say")
    ]
    assert warned[:2] == [True, False]
    assert "only large differences" in model.asked("say")[2].split("What to do")[1]


def test_a_warning_is_given_once(api):
    model = Model([HEARD, {"title": "Another name"}, {"title": "A third"}])
    client = api(model)
    _say(client, "Here is my study.")
    _say(client, "Call it another name.")
    first, second = model.asked("say")
    # The talk so far stands in the second one, too, but not as something to say.
    second = second.split("What to do in this reply")[1]
    assert "large differences" in first and "large differences" not in second
    # It stays in the plan's review for as long as it holds.
    assert "large differences" in " ".join(_compile(client)["threats"])


def test_a_wish_is_worked_out_by_the_assistant(api):
    model = Model([HEARD, {"change": {"tasks": "about electronics"}}])
    client = api(model)
    _say(client, "Here is my study.")
    model.suggests = {
        "tasks": [{"title": t, "description": f"Find the {t}."} for t in ("TV", "PC")]
    }
    _say(client, "I'd rather have tasks about electronics.")
    assert "about electronics" in model.asked("suggest")[-1]
    tasks = _compile(client)["protocol"]["tasks"]
    assert [task["title"] for task in tasks] == ["TV", "PC"]


def test_a_study_that_cannot_run_here_is_said_and_not_planned(api):
    model = Model([{"outside": "interviews", "who": "nurses"}, {"people": 15}])
    client = api(model)
    turn = _say(client, "I'm planning interviews with nurses.")
    assert [q["topic"] for q in turn["questions"]] == ["outside"]
    assert "can’t run" in model.asked("say")[0]
    again = _say(client, "No, just 15 interviews.")
    assert again["questions"] == []
    assert "don’t say it again" in model.asked("say")[1]
    compiled = _compile(client)
    assert not compiled["valid"]
    assert not compiled["protocol"].get("participants", {}).get("planned")


def test_a_study_wrongly_taken_for_another_kind_is_planned_after_all(api):
    """A desk in the researcher's own room was read as everyday life, and nothing they
    said afterwards got the plan going again."""
    model = Model([{**HEARD, "outside": "everyday life"}, {"fits": True}])
    client = api(model)
    _say(client, "I can use the computer in my room.")
    assert not _compile(client)["valid"]
    assert "misunderstanding" not in model.asked("understand")[0]
    _say(client, "They come one by one and I sit beside them.")
    assert "misunderstanding" in model.asked("understand")[1]
    assert "can’t run" not in model.asked("say")[1]
    assert _say(client, "Draft it.")["moves"] is not None


@pytest.mark.parametrize(("answer", "main"), [("Errors", "Errors"), ("Speed", "S8")])
def test_the_model_says_which_measure_answers_the_question(api, answer, main):
    """By its words, "more accurate" names neither the errors nor the workload."""
    heard = {**HEARD, "goal": "Which chart are people more accurate with?"}
    heard |= {"measures": ["S8"], "results": [{"name": "Errors", "highest": 24}]}
    model = Model([heard], suggests={"mainMeasure": answer})
    [move] = _say(api(model), "Here is everything.")["moves"]
    assert "one of S8 = overall workload; Errors" in model.asked("suggest")[0]
    assert move["patch"]["plan"]["mainMeasure"] == main


def test_their_own_questions_can_carry_the_conclusion(api):
    asks = {"measures": ["E11"], "questions": ["How beautiful is this picture?"]}
    offered = "statements = their answers to “How beautiful is this picture?”"
    model = Model([{**HEARD, **asks}], suggests={"mainMeasure": offered})
    [move] = _say(api(model), "They rate each picture.")["moves"]
    assert offered in model.asked("suggest")[0]
    assert move["patch"]["plan"]["mainMeasure"] == "statements"


def test_a_wish_that_cannot_be_is_answered_with_the_reason(api):
    names = ["Radiologists, experts", "Medical students"]
    heard = {**HEARD, "conditions": names, "comparison": "existing groups"}
    model = Model([heard, {"comparison": "same people", "asks": "Not within?"}, {}])
    client = api(model)
    for text in ("Experts and students.", "Shouldn't it be within?", "I see."):
        _say(client, text)
    told = ["nobody can do both" in prompt for prompt in model.asked("say")]
    assert told == [False, True, False]


def test_a_question_about_the_people_gets_the_computed_answer(api):
    heard = {**HEARD, "people": 20, "spoils": "no", "asks": "Is that enough?"}
    model = Model([heard])
    _say(api(model), "About 20. Is that enough?")
    assert "A medium one needs 34" in model.asked("say")[0]


def test_a_message_the_model_failed_on_can_be_sent_again(api):
    client = api(Model(["", "", HEARD]))
    lost = _unanswered(client, "16 developers from a partner company.")
    assert "couldn’t be read" in lost["detail"]
    assert client.get("/studies/s1/conversation").json()["turns"] == []
    assert _say(client, "16 developers from a partner company.")["moves"]


def test_letterless_input_spends_no_model_call(api):
    model = plausible()
    refused = api(model).post("/studies/s1/conversation/turns", json={"text": "?!…"})
    assert refused.status_code == 422
    assert refused.json()["detail"] == design_assistant.NO_WORDS
    assert model.bodies == []


@pytest.mark.parametrize(
    "said",
    [
        "Do patients find the opening hours faster on the clinic's new website?",
        "Erinnern sich Schüler besser an Videos als an Texte?",
        "30",
    ],
)
def test_no_topic_is_refused_before_the_assistant_reads_it(api, said):
    model = Model()
    assert _say(api(model), said)["source"] == "llm"
    assert said in model.asked("understand")[0]


def test_an_outage_says_so_and_keeps_nothing(api):
    client = api(outage())
    assert "didn’t respond" in _unanswered(client, "A brief about my study.")["detail"]
    assert client.get("/studies/s1/conversation").json()["turns"] == []


@pytest.mark.parametrize(
    ("code", "body", "named"),
    [
        (402, b"", "used up its budget"),
        # OpenAI and Google say these with the number for too many requests.
        (429, b'{"error": {"type": "insufficient_quota"}}', "used up its budget"),
        (429, b"requests per day limit exceeded on Free Tier", "tomorrow"),
        (429, b"GenerateRequestsPerMinutePerProject", "Wait a few seconds"),
    ],
)
def test_a_used_up_account_is_named_as_that(api, code, body, named):
    refused = urllib.error.HTTPError(
        "https://x.invalid", code, "Refused", {}, io.BytesIO(body)
    )
    lost = _unanswered(api(Model([refused])), "Here is my study.")
    assert named in lost["detail"]


# ----------------------------------------- the same study in form and chat


def test_chat_continues_a_study_started_in_the_form(api):
    model = Model({"people": 36})
    client = api(model)
    assert client.post("/studies/s1/quick-protocol", json=CHECKLIST).status_code == 200
    _say(client, "Plan for 36 participants instead.")
    assert "Name: Checklist study (theirs)" in model.asked("understand")[0]
    compiled = _compile(client)
    assert compiled["valid"], (compiled["errors"], compiled["unresolved"])
    protocol = compiled["protocol"]
    assert protocol["participants"]["planned"] == 36
    assert protocol["study"]["title"] == "Checklist study"
    assert protocol["conditions"] == ["no assistant", "assistant"]


def test_the_form_continues_a_study_started_in_chat(api):
    client = api(plausible())
    _say(client, "Here is my study.")
    protocol = _compile(client)["protocol"]
    plan = study_plan.plan_of(protocol)
    form = {
        **{k: v for k, v in plan.items() if k not in ("measureIds", "tasks")},
        "taskDescription": plan["tasks"][0]["description"],
        "taskEdits": plan["tasks"],
        "sessionMinutes": 90,
        "measures": ["time to first green", "overall workload"],
        "measureIds": plan["measureIds"],
        "typedMeasures": True,
    }
    r = client.post("/studies/s1/quick-protocol", json=form)
    assert r.status_code == 200, r.text
    assert r.json()["valid"], (r.json()["errors"], r.json()["unresolved"])
    assert study_plan.plan_of(r.json()["protocol"]) == {**plan, "sessionMinutes": 90}


def test_a_study_started_from_a_template_is_finished_in_chat(api):
    """A template brings its own measures. Its example tasks are nobody's decision."""
    client = api(Model({"who": "Professional Python developers", "handOver": True}))
    template = design("with-and-without-ai")
    study = client.post(
        "/studies", json={"name": "From a template", "protocol": template}
    ).json()["id"]
    _say(client, "Professional Python developers will take part.", study)
    compiled = _compile(client, study)
    assert compiled["valid"], (compiled["errors"], compiled["unresolved"])
    protocol = compiled["protocol"]
    assert protocol["participants"]["description"] == "Professional Python developers"
    assert [m["id"] for m in protocol["measures"]] == [
        m["id"] for m in template["measures"]
    ]


def test_an_applied_protocol_is_the_plan(api):
    model = plausible()
    client = api(model)
    _say(client, "Here is my study.")
    compiled = _compile(client)
    r = client.post(
        "/studies/s1/conversation/approve",
        json={"compilationId": compiled["compilationId"], "approvedBy": "Researcher"},
    )
    assert r.status_code == 200, r.text
    assert _say(client, "Does the plan still look right?")["moves"] == []
    assert "rotating order" in model.asked("understand")[-1]


def test_the_chat_keeps_and_changes_a_study_with_three_conditions(api):
    three = ["no assistant", "chat", "agent"]
    renamed = [*three[:2], "Claude Code"]
    client = api(
        Model(
            [
                {"comparison": "separate groups", "people": 36},
                {"conditions": renamed},
                {"conditions": three[:2]},
            ]
        )
    )
    saved = client.post(
        "/studies/s1/quick-protocol",
        json={
            **CHECKLIST,
            "conditions": three,
            "aiAccess": {
                "conditions": {
                    name: {"enforcement": ["instruction"], "verification": ["none"]}
                    for name in three
                },
                "deviationStrategy": "per-protocol",
                "sensitivityAnalysis": True,
            },
        },
    )
    assert saved.status_code == 200, saved.text
    for conditions in (three, renamed, three[:2]):
        _say(client, "Change the plan.")
        draft = _compile(client)
        assert draft["valid"], (draft["errors"], draft["unresolved"])
        protocol = draft["protocol"]
        assert protocol["conditions"] == conditions
        assert protocol["participants"]["design"] == "between-subjects"
        assert set(protocol["aiAccess"]["conditions"]) == set(conditions)
        assert protocol["aiAccess"]["sensitivityAnalysis"] is True
