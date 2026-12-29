"""The study-level contract the researcher app codes against.

Summary and list (name, draftState, updatedAt), renaming, the protocol form's
condition identity and stale-draft checks, the assistant flag, link order and
balance, and planned power. Every field here is optional for older clients.
"""

from collections import Counter
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings
from study_helpers import design

from middleware import assistant, compiler, designs, protocol_form
from middleware import auth as auth_mod

ROOT = Path(__file__).parents[2]
H = {"Authorization": "Bearer alice"}

FORM = {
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
    "measures": ["task completion time"],
    "counterbalanced": True,
}


def _verifier(authorization: str) -> None:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(auth_mod, "verifier_from_settings", lambda _s: _verifier)
    settings = Settings(
        db_path=tmp_path / "contract.sqlite3",
        data_dir=tmp_path / "data",
        protocol_path=None,
        spa_dist=tmp_path / "no-dist",
    )
    tc = TestClient(create_app(settings))
    tc.db_path = settings.db_path
    return tc


def _study(client, name="My study", protocol=None) -> str:
    body = {"name": name, **({"protocol": protocol} if protocol else {})}
    made = client.post("/studies", json=body, headers=H)
    assert made.status_code == 200, made.text
    return made.json()["id"]


def _summary(client, study_id) -> dict:
    got = client.get(f"/studies/{study_id}/summary", headers=H)
    assert got.status_code == 200, got.text
    return got.json()


def _compile(client, study_id) -> dict:
    got = client.post(f"/studies/{study_id}/conversation/compile", json={}, headers=H)
    assert got.status_code == 200, got.text
    return got.json()


def _apply(client, study_id) -> dict:
    compiled = _compile(client, study_id)
    applied = client.post(
        f"/studies/{study_id}/conversation/approve",
        json={"compilationId": compiled["compilationId"]},
        headers=H,
    )
    assert applied.status_code == 200, applied.text
    return compiled


def _form(client, study_id, **changes):
    return client.post(
        f"/studies/{study_id}/quick-protocol", json={**FORM, **changes}, headers=H
    )


def _template_study(client, ident) -> str:
    return _study(client, ident, design(ident))


# Summary, list and rename


def test_draft_state_follows_the_draft_against_the_applied_protocol(client):
    study = _study(client)
    first = _summary(client, study)
    assert first["draftState"] == "none" and first["updatedAt"]

    # The page compiles on opening; a compile of no decisions is not a draft.
    _compile(client, study)
    assert _summary(client, study)["draftState"] == "none"

    assert _form(client, study).status_code == 200
    assert _summary(client, study)["draftState"] == "draft"

    _apply(client, study)
    applied = _summary(client, study)
    assert applied["draftState"] == "applied" and applied["hasProtocol"]
    # Reopening the page recompiles the same plan under a new id: still applied.
    _compile(client, study)
    assert _summary(client, study)["draftState"] == "applied"

    assert _form(client, study, sessionMinutes=60).status_code == 200
    changed = _summary(client, study)
    assert changed["draftState"] == "changed"
    assert changed["updatedAt"] >= applied["updatedAt"]

    listed = {row["id"]: row for row in client.get("/studies", headers=H).json()}
    assert listed[study]["draftState"] == "changed"
    assert listed[study]["updatedAt"] == changed["updatedAt"]


def test_a_capture_change_does_not_make_the_draft_look_unapplied(client):
    study = _study(client)
    assert _form(client, study).status_code == 200
    _apply(client, study)
    _compile(client, study)  # the page recompiles when it opens
    catalog = client.get(
        f"/studies/{study}/enrollment/toggles/catalog", headers=H
    ).json()
    entry = next(e for e in catalog if isinstance(e["currentValue"], bool))
    switch = {"instrument": entry["instrument"], "path": entry["path"]}

    def turn(value):
        got = client.post(
            f"/studies/{study}/enrollment/toggles",
            json={**switch, "value": value},
            headers=H,
        )
        assert got.status_code == 200, got.text

    turn(not entry["currentValue"])
    assert _summary(client, study)["draftState"] == "applied"
    # A pending draft change stays pending.
    assert _form(client, study, sessionMinutes=60).status_code == 200
    turn(entry["currentValue"])
    assert _summary(client, study)["draftState"] == "changed"


def test_new_wording_on_the_server_is_not_an_unapplied_change(client, monkeypatch):
    study = _study(client)
    assert _form(client, study).status_code == 200
    _apply(client, study)
    monkeypatch.setattr(compiler, "RESEARCHER_PLACEHOLDER", "Another default")
    _compile(client, study)
    assert _summary(client, study)["draftState"] == "applied"


def test_a_template_study_starts_as_an_unapplied_draft(client):
    study = _template_study(client, "two-versions-groups")
    assert _summary(client, study)["draftState"] == "draft"


def test_renaming_a_study_returns_its_summary(client):
    study = _study(client, "Frist name")
    before = _summary(client, study)
    renamed = client.patch(
        f"/studies/{study}", json={"name": "  First name "}, headers=H
    )
    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert body["id"] == study and body["name"] == "First name"
    assert body["updatedAt"] >= before["updatedAt"]
    assert _summary(client, study)["name"] == "First name"
    listed = client.get("/studies", headers=H).json()
    assert [row["name"] for row in listed] == ["First name"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 161])
def test_an_unusable_study_name_is_refused_with_a_sentence(client, name):
    study = _study(client)
    refused = client.patch(f"/studies/{study}", json={"name": name}, headers=H)
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert detail.endswith(".") and detail[0].isupper()
    assert _summary(client, study)["name"] == "My study"


def test_renaming_needs_a_study_that_exists(client):
    gone = client.patch("/studies/nothing-here", json={"name": "x"}, headers=H)
    assert gone.status_code == 404
    assert "nothing-here" not in gone.json()["detail"]


def test_saving_the_form_gives_the_study_its_title(client):
    study = _study(client, "Old name")
    assert _form(client, study, title="The name in the form").status_code == 200
    assert _summary(client, study)["name"] == "The name in the form"


# The protocol form: stale drafts, deleted studies, condition identity


def test_a_form_opened_on_an_older_draft_is_refused(client):
    study = _study(client)
    first = _form(client, study, baseCompilationId=None)
    assert first.status_code == 200, first.text
    base = first.json()["compilationId"]

    # Another window saves first.
    other = _form(client, study, title="Saved in another tab", baseCompilationId=base)
    assert other.status_code == 200, other.text

    stale = _form(client, study, title="Saved in this tab", baseCompilationId=base)
    assert stale.status_code == 409
    assert "another window" in stale.json()["detail"]
    assert _summary(client, study)["name"] == "Saved in another tab"

    # A form opened before there was any draft is stale too.
    assert _form(client, study, baseCompilationId=None).status_code == 409


def test_a_recompile_of_the_same_draft_does_not_make_the_form_stale(client):
    study = _study(client)
    base = _form(client, study).json()["compilationId"]
    _compile(client, study)
    again = _form(client, study, title="Edited", baseCompilationId=base)
    assert again.status_code == 200, again.text


def test_saving_to_a_deleted_study_is_refused(client):
    study = _study(client)
    assert client.delete(f"/studies/{study}", headers=H).status_code == 200
    gone = _form(client, study, baseCompilationId=None)
    assert gone.status_code == 404
    assert "deleted" in gone.json()["detail"]


@pytest.mark.parametrize("ident", [row["id"] for row in designs.catalogue()])
def test_renaming_a_templates_condition_keeps_it_valid(client, ident):
    study = _template_study(client, ident)
    draft = _compile(client, study)["protocol"]
    first, *others = draft["conditions"]
    control = draft.get("controlConditions")
    assert control in (None, [first])
    names = ["Renamed", *others]
    saved = _form(
        client,
        study,
        conditions=names,
        conditionsFrom=draft["conditions"],
        design=draft["participants"]["design"],
        plannedParticipants=draft["participants"]["planned"],
        # The form sends the draft's typed measures back by id.
        measures=[m["construct"] for m in draft["measures"]],
        existingMeasureIds=[m["id"] for m in draft["measures"]],
    )
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["valid"] is True, (result["errors"], result["unresolved"])
    assert result["protocol"].get("controlConditions") == (control and ["Renamed"])
    assert result["protocol"]["conditions"] == names


def test_the_form_can_mark_and_clear_the_control_condition(client):
    study = _study(client)
    marked = _form(client, study, controlConditions=["Unassisted"])
    assert marked.status_code == 200, marked.text
    assert marked.json()["protocol"]["controlConditions"] == ["Unassisted"]
    kept = _form(client, study)
    assert kept.json()["protocol"]["controlConditions"] == ["Unassisted"]
    cleared = _form(client, study, controlConditions=[])
    assert "controlConditions" not in cleared.json()["protocol"]
    unknown = _form(client, study, controlConditions=["Somebody else"])
    assert unknown.status_code == 422


def _study_with_one_task_per_condition(client, conditions) -> str:
    """A study started from a protocol whose tasks each run in one condition."""
    scratch = _study(client, "Scratch")
    created = _form(client, scratch, conditions=conditions, design="between-subjects")
    assert created.status_code == 200, created.text
    protocol = created.json()["protocol"]
    protocol["tasks"] = [
        {
            **protocol["tasks"][0],
            "id": f"task-{c.lower()}",
            "conditions": [c],
            "title": c,
        }
        for c in conditions
    ]
    return _study(client, "Study", protocol)


@pytest.mark.parametrize(
    "before,after,origin",
    [
        (["A", "B"], ["B", "A"], ["A", "B"]),  # swap the two names
        (["A", "B", "C"], ["B", "C", "A"], ["A", "B", "C"]),  # three-way cycle
        (["A", "B", "C"], ["B", "D", "C"], ["A", "B", "C"]),  # chain A->B, B->D
    ],
)
def test_renames_follow_the_field_that_was_edited(client, before, after, origin):
    study = _study_with_one_task_per_condition(client, before)
    saved = _form(
        client,
        study,
        conditions=after,
        conditionsFrom=origin,
        design="between-subjects",
        taskEdits=[
            {
                "id": f"task-{c.lower()}",
                "title": c,
                "description": FORM["taskDescription"],
            }
            for c in before
        ],
    )
    assert saved.status_code == 200, saved.text
    tasks = {t["id"]: t["conditions"] for t in saved.json()["protocol"]["tasks"]}
    assert tasks == {
        f"task-{old.lower()}": [new] for old, new in zip(origin, after, strict=True)
    }


def test_without_origins_names_are_matched_as_before(client):
    study = _study_with_one_task_per_condition(client, ["A", "B"])
    saved = _form(
        client,
        study,
        conditions=["B", "A"],
        design="between-subjects",
        taskEdits=[
            {
                "id": f"task-{c.lower()}",
                "title": c,
                "description": FORM["taskDescription"],
            }
            for c in "AB"
        ],
    )
    tasks = {t["id"]: t["conditions"] for t in saved.json()["protocol"]["tasks"]}
    assert tasks == {"task-a": ["A"], "task-b": ["B"]}


def test_an_origin_that_is_no_longer_in_the_draft_is_refused(client):
    study = _study(client)
    assert _form(client, study).status_code == 200
    stale = _form(
        client,
        study,
        conditions=["AI-assisted", "No AI"],
        conditionsFrom=["AI-assisted", "Without AI"],
    )
    assert stale.status_code == 422
    assert "another window" in stale.json()["detail"]


def test_rename_conditions_moves_every_reference():
    protocol = {
        "conditions": ["unassisted", "ai", "gone"],
        "controlConditions": ["unassisted"],
        "toolVersions": {"ai": {"copilot": "1"}, "gone": {}},
        "aiAccess": {"conditions": {"unassisted": {"aiAllowed": False}}},
        "instruments": {
            "surveys": [{"id": "tlx", "conditions": ["unassisted", "gone"]}]
        },
        "tasks": [{"id": "t1", "conditions": ["gone"]}, {"id": "t2"}],
    }
    out = protocol_form.rename_conditions(
        protocol, ["No AI", "With AI"], ["unassisted", "ai"]
    )
    assert out["controlConditions"] == ["No AI"]
    assert out["toolVersions"] == {"With AI": {"copilot": "1"}}
    assert out["aiAccess"]["conditions"] == {"No AI": {"aiAllowed": False}}
    assert out["instruments"]["surveys"][0]["conditions"] == ["No AI"]
    # A task that ran only in a removed condition now runs in every condition.
    assert out["tasks"] == [{"id": "t1"}, {"id": "t2"}]
    assert protocol["controlConditions"] == ["unassisted"]  # input unchanged


def test_a_reused_name_does_not_inherit_the_removed_condition():
    protocol = {
        "conditions": ["Agent", "Chat", "No AI"],
        "toolVersions": {"Agent": {"agent": "2"}, "Chat": {"chat": "1"}},
        "tasks": [
            {"id": "t1", "conditions": ["Agent"]},
            {"id": "t2", "conditions": ["Chat", "No AI"]},
        ],
    }
    # Chat was removed, then Agent was renamed to Chat.
    out = protocol_form.rename_conditions(
        protocol, ["Chat", "No AI"], ["Agent", "No AI"]
    )
    assert out["toolVersions"] == {"Chat": {"agent": "2"}}
    assert out["tasks"] == [
        {"id": "t1", "conditions": ["Chat"]},
        {"id": "t2", "conditions": ["No AI"]},
    ]


# The assistant flag


def test_the_conversation_says_whether_the_assistant_can_answer(client, monkeypatch):
    study = _study(client)
    url = f"/studies/{study}/conversation"
    assert client.get(url, headers=H).json()["assistantAvailable"] is True
    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: None)
    assert client.get(url, headers=H).json()["assistantAvailable"] is False


# Links: order, balance, condition order


def _between_study(client) -> str:
    study = _study(client)
    assert (
        _form(client, study, design="between-subjects", plannedParticipants=24)
    ).status_code == 200
    _apply(client, study)
    return study


def _mint(client, study, count):
    got = client.post(
        f"/studies/{study}/enrollment/tokens",
        json={"count": count, "grain": "participant"},
        headers=H,
    )
    assert got.status_code == 200, got.text
    return got.json()


def test_between_subjects_groups_stay_within_two_links(client):
    study = _between_study(client)
    for _ in range(4):
        _mint(client, study, 6)
        roster = client.get(f"/studies/{study}/enrollment/tokens", headers=H).json()
        sizes = Counter(row["condition"] for row in roster)
        assert max(sizes.values()) - min(sizes.values(), default=0) <= 2
        assert len(sizes) == 2
    assert all(row["conditionOrder"] == [row["condition"]] for row in roster)


def test_balanced_draw_is_random_within_the_limit(monkeypatch):
    from middleware.routes import participants

    seen = []
    monkeypatch.setattr(
        participants.secrets, "choice", lambda pool: seen.append(pool) or pool[0]
    )
    assert participants.balanced_draw(["A", "B"], {}) == "A"
    assert seen[-1] == ["A", "B"]
    participants.balanced_draw(["A", "B"], {"A": 1})
    assert sorted(seen[-1]) == ["A", "B", "B"]  # the smaller group counts twice
    assert participants.balanced_draw(["A", "B"], {"A": 3, "B": 1}) == "B"
    assert seen[-1] == ["B", "B"]  # two ahead: A cannot be drawn


def test_a_revoked_link_frees_its_place(client, monkeypatch):
    from middleware.routes import participants

    study = _between_study(client)
    monkeypatch.setattr(participants.secrets, "choice", lambda pool: pool[0])
    links = _mint(client, study, 2)
    first = links[0]
    revoked = client.delete(
        f"/studies/{study}/enrollment/tokens/{first['id']}", headers=H
    )
    assert revoked.status_code == 200
    assert _mint(client, study, 1)[0]["condition"] == first["condition"]


def test_a_revoked_link_with_recorded_data_keeps_its_place(client, monkeypatch):
    """Revoking the links of people who finished must not refill their group."""
    from middleware.routes import participants

    study = _between_study(client)
    monkeypatch.setattr(participants.secrets, "choice", lambda pool: pool[0])
    first, second, third = _mint(client, study, 3)
    groups = Counter(link["condition"] for link in (first, second, third))
    for link in (first, third):
        raw = link["connectionString"].rsplit("#", 1)[1]
        paired = client.post("/pair/redeem", json={"token": raw}).json()
        bearer = {"Authorization": f"Bearer {paired['sessionCredential']}"}
        session = f"s-{link['participantId']}"
        block = client.get(
            f"/studies/{study}/capture-config?sessionId={session}", headers=bearer
        ).json()["block"]
        event = {
            "v": 2,
            "sessionId": session,
            "participantId": link["participantId"],
            "condition": block["condition"],
            "taskId": block["taskId"],
            "seq": 0,
            "ts": "2026-01-01T10:00:00.000Z",
            "mono": 0,
            "type": "session_start",
            "payload": {},
        }
        sent = client.post("/ingest/events", json={"events": [event]}, headers=bearer)
        assert sent.status_code == 200, sent.text
        client.delete(f"/studies/{study}/enrollment/tokens/{link['id']}", headers=H)
    seen: list[dict] = []
    monkeypatch.setattr(
        participants,
        "balanced_draw",
        lambda _conditions, counts: seen.append(dict(counts)) or "x",
    )
    _mint(client, study, 1)
    assert seen[0] == dict(groups)


def test_opening_setup_is_not_an_edit(client):
    study = _study(client)
    assert _form(client, study).status_code == 200
    before = _summary(client, study)["updatedAt"]
    _compile(client, study)
    assert _summary(client, study)["updatedAt"] == before


def test_the_roster_lists_participants_in_number_order(client):
    study = _between_study(client)
    _mint(client, study, 100)
    _mint(client, study, 1)
    roster = client.get(f"/studies/{study}/enrollment/tokens", headers=H).json()
    ids = [row["participantId"] for row in roster]
    assert ids[:2] == ["P01", "P02"] and ids[-2:] == ["P100", "P101"]


def test_a_crossover_link_names_every_condition_in_order(client):
    study = _study(client)
    assert _form(client, study).status_code == 200
    _apply(client, study)
    links = _mint(client, study, 2)
    orders = [link["conditionOrder"] for link in links]
    assert sorted(map(tuple, orders)) == [
        ("AI-assisted", "Unassisted"),
        ("Unassisted", "AI-assisted"),
    ]
    assert all(link["condition"] == link["conditionOrder"][0] for link in links)
    roster = client.get(f"/studies/{study}/enrollment/tokens", headers=H).json()
    assert [row["conditionOrder"] for row in roster] == orders


def test_links_without_an_applied_protocol_get_a_sentence(client):
    study = _study(client)
    refused = client.post(
        f"/studies/{study}/enrollment/tokens",
        json={"count": 1, "grain": "participant"},
        headers=H,
    )
    assert refused.status_code == 404
    assert "Apply a protocol first" in refused.json()["detail"]


def _stated_conditions(body: dict) -> set:
    config = body["captureConfig"]
    return {
        body["condition"],
        config["settings"]["studycode.condition"],
        config["block"]["condition"],
        config["sessionManifest"]["condition"],
    }


def test_redeeming_again_between_sessions_names_one_condition(client):
    study = _study(client)
    assert _form(client, study).status_code == 200
    _apply(client, study)
    link = _mint(client, study, 1)[0]
    token = link["connectionString"].split("#", 1)[1]
    first = client.post("/pair/redeem", json={"token": token}).json()
    assert len(_stated_conditions(first)) == 1
    credential = first["sessionCredential"]
    for session in ("s1", "s2"):
        started = client.get(
            f"/studies/{study}/capture-config?sessionId={session}",
            headers={"Authorization": f"Bearer {credential}"},
        )
        assert started.status_code == 200, started.text
        again = client.post("/pair/redeem", json={"token": token}).json()
        assert len(_stated_conditions(again)) == 1, (session, again["condition"])


# Planning


PLANNER_EXAMPLE = ROOT / "protocol/examples/planner-v6.yaml"


@pytest.fixture()
def planner(tmp_path) -> TestClient:
    settings = Settings(
        db_path=tmp_path / "planner.sqlite3",
        data_dir=tmp_path / "data",
        protocol_path=PLANNER_EXAMPLE,
        spa_dist=tmp_path / "missing",
    )
    return TestClient(create_app(settings))


PLAN = {
    "design": "within-subjects",
    "test": "wilcoxon",
    "counterbalanced": True,
    "effect": 0.5,
    "sd": 1,
    "max_n": 120,
    "simulations": 200,
    "measure_id": "completion-time",
}


def test_a_plan_reports_power_at_the_planned_size(planner):
    made = planner.post("/studies/planner-example/plan", json=PLAN)
    assert made.status_code == 200, made.text
    plan = made.json()
    planned = plan["plannedPower"]
    assert planned["totalN"] == 40 and planned["nPerArm"] == 40
    assert 0 <= planned["power"] <= 1
    # The measure is a time recorded in milliseconds and planned in minutes.
    assert plan["outcomeUnit"] == "minutes"
    [loaded] = planner.get("/studies/planner-example/plan").json()["plans"]
    assert loaded["plannedPower"] == planned


def test_expected_dropout_comes_off_the_planned_participants(planner):
    made = planner.post("/studies/planner-example/plan", json={**PLAN, "dropout": 0.2})
    planned = made.json()["plannedPower"]
    # The protocol recruits 40; 32 complete, and the power is theirs.
    assert planned["recruited"] == 40 and planned["totalN"] == 32
    assert made.json()["inputs"]["planned_n"] == 32
    full = planner.post("/studies/planner-example/plan", json=PLAN).json()
    assert full["plannedPower"]["recruited"] == full["plannedPower"]["totalN"] == 40
    assert planned["power"] < full["plannedPower"]["power"]


def test_the_protocol_alone_says_how_many_people_are_planned(planner):
    """A number sent with the plan used to be judged instead of the protocol's."""
    plan = planner.post(
        "/studies/planner-example/plan", json={**PLAN, "planned_n": 12}
    ).json()
    assert plan["inputs"]["planned_n"] == 40
    assert plan["plannedPower"]["recruited"] == 40


@pytest.mark.parametrize(("dropout", "left"), [(0.93, 2), (0.96, 1)])
def test_a_plan_says_how_few_people_complete(planner, dropout, left):
    """The planner's smallest size, 4, used to be shown as the number left."""
    plan = planner.post(
        "/studies/planner-example/plan", json={**PLAN, "dropout": dropout}
    ).json()
    assert plan["plannedPower"]["recruited"] == 40
    assert plan["plannedPower"]["totalN"] == left
    assert plan["plannedPower"]["power"] == 0


def test_a_pilot_update_without_tagged_pilots_says_what_to_do(planner):
    refused = planner.post("/studies/planner-example/pilot-variance", json=PLAN)
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert "choose Pilot" in detail and "finite" not in detail


def test_planning_without_a_protocol_says_to_apply_one(client):
    study = _study(client)
    refused = client.post(f"/studies/{study}/plan", json=PLAN, headers=H)
    assert refused.status_code == 409
    assert "Apply a protocol first" in refused.json()["detail"]
