"""Adding the dataset StudyGaze exports to the study it was recorded for."""

from __future__ import annotations

import io
import json
import zipfile
from hashlib import sha256

import pytest
from analysis.dataset import Dataset
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.db import Event, MetricRow, SessionBlock, make_session_factory
from middleware.settings import Settings
from protocol.measures import own_areas, own_results
from protocol.versioning import content_hash
from sqlalchemy import select
from study_helpers import apply_draft, design
from test_recording_import import _import, _pair

IMPORTED = "recording-import"  # which sessions a file held, by their IDs
PAYLOAD = {
    "durationMinutes": 45.0,
    "fixations": 812,
    "fixationMedianMs": 231.0,
    "gazeLossPct": 4.1,
}


def _rows(who, name="S01", task="task-a", payload=None, events=0, **more) -> list[dict]:
    keys = {
        "sessionId": f"{who['participant']}-{name}",
        "participantId": who["participant"],
        "condition": who["condition"],
        "taskId": task,
        "schemaVersion": 6,
        "flags": [],
        **more,
    }
    return [
        *(
            {
                **keys,
                "source": "studytrace-agent",
                "type": "agent_turn",
                "ts": f"2026-01-01T00:00:{seq:02d}Z",
                "seq": seq,
                "payload": {"role": "user", "chars": 12},
            }
            for seq in range(events)
        ),
        {
            **keys,
            "source": "metrics",
            "type": "session",
            "ts": "2026-01-01T00:45:00Z",
            "seq": None,
            "payload": payload or PAYLOAD,
        },
    ]


def _add(client, rows, study_id="pilot", **options):
    body = json.dumps({"studyId": study_id, "rows": rows}, **options).encode()
    return _import(client, body)


def _dataset(client) -> list[dict]:
    return client.get("/studies/pilot/dataset").json()["rows"]


@pytest.fixture
def paired(client_designed):
    return client_designed, _pair(client_designed)


@pytest.mark.parametrize("options", [{}, {"indent": 1}])
def test_a_session_joins_the_dataset_once(paired, options):
    client, who = paired
    name = f"{who['participant']}-S01"
    rows = _rows(who, events=3)
    first = _add(client, rows, **options)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "kind": "studygaze",
        "added": [name],
        "updated": [],
        "alreadyHere": [],
        "leftOut": [],
    }
    assert _add(client, rows).json()["alreadyHere"] == [name]
    stored = _dataset(client)
    assert [r["type"] for r in stored] == ["agent_turn"] * 3 + ["session"]
    assert {r["sessionId"] for r in stored} == {f"pilot-{name}"}
    assert {r["condition"] for r in stored} == {who["condition"]}
    assert {r["taskId"] for r in stored} == {"task-a"}
    assert stored[-1]["payload"]["fixationMedianMs"] == 231.0


def test_a_newer_export_replaces_the_summary(paired):
    client, who = paired
    assert _add(client, _rows(who, payload={"gazeLossPct": 4.1})).status_code == 200
    again = _add(client, _rows(who))
    assert again.json()["updated"] == [f"{who['participant']}-S01"]
    (row,) = _dataset(client)
    assert row["payload"]["fixations"] == 812


def test_an_import_leaves_the_participants_order_alone(paired):
    client, who = paired
    assert _add(client, _rows(who)).status_code == 200
    with make_session_factory(client.db_path)() as s:
        assert s.scalars(select(SessionBlock)).all() == []


def test_a_pilot_is_marked_and_a_simulated_session_is_left_out(paired):
    client, who = paired
    rows = [
        *_rows(who, payload={**PAYLOAD, "pilot": True}),
        *_rows(who, "S02", payload={**PAYLOAD, "synthetic": True}),
    ]
    done = _add(client, rows).json()
    assert done["added"] == [f"{who['participant']}-S01"]
    assert done["leftOut"] == [
        {
            "session": f"{who['participant']}-S02",
            "reason": "It was simulated, so it isn’t study data.",
        }
    ]
    (row,) = _dataset(client)
    assert row["pilot"] is True


def test_an_exclusion_in_studygaze_is_taken_over_until_run_says_otherwise(paired):
    client, who = paired
    session = f"pilot-{who['participant']}-S01"

    def decided(reason=None):
        payload = {**PAYLOAD, **({"excluded": reason} if reason else {})}
        assert _add(client, _rows(who, payload=payload)).status_code == 200
        plan = client.get("/studies/pilot/plan").json()
        return plan["decisions"].get(session)

    assert decided() is None
    said = decided("too much gaze lost")
    assert (said["decision"], said["decidedBy"]) == ("exclude", "StudyGaze")
    assert said["reason"] == "Excluded in StudyGaze: too much gaze lost."
    assert decided("not finished")["reason"] == "Excluded in StudyGaze: not finished."
    assert decided() is None  # counted again in StudyGaze, then exported again
    decided("not finished")
    saved = client.post(
        f"/studies/pilot/sessions/{session}/annotation",
        json={"pilot": False, "decision": "include", "reason": "Long enough."},
    )
    assert saved.status_code == 200
    assert decided("technical problem")["decision"] == "include"
    # The export's own word no longer counts either.
    rows = client.get("/studies/pilot/dataset").json()["rows"]
    assert Dataset(rows).exclusions == {}


def test_a_session_beside_studycodes_counts_once(paired):
    client, who = paired
    sent = client.post(
        "/ingest/events",
        json={
            "source": "studycode",
            "events": [
                {
                    "sessionId": "S1",
                    "seq": 0,
                    "v": 6,
                    "ts": "2026-01-01T00:00:00Z",
                    "condition": who["condition"],
                    "type": "session_start",
                }
            ],
        },
        headers=who["headers"],
    )
    assert sent.status_code == 200, sent.text
    task = _dataset(client)[0]["taskId"]
    rows = _rows(who, task=task, events=3)
    for turn, model in enumerate(("claude-opus-4-8", "<synthetic>", "unknown")):
        rows[turn]["payload"]["model"] = model
    assert _add(client, rows).status_code == 200
    conduct = client.get("/studies/pilot/dataset").json()["conduct"]
    assert conduct["counts"] == {"study": 1, "pilot": 0}
    assert len(conduct["sessions"]) == 2
    (row,) = [r for r in conduct["flow"] if r["condition"] == who["condition"]]
    # Both come from the recording beside it.
    assert row["models"] == {"claude-opus-4-8": 1}
    assert row["sessionsWithAiUse"] == 1


def test_only_an_accepted_suggestion_is_ai_use(paired):
    client, who = paired
    for session, action in (("S1", "shown"), ("S2", "accepted")):
        event = {
            "sessionId": session,
            "seq": 0,
            "v": 6,
            "ts": "2026-01-01T00:00:00Z",
            "condition": who["condition"],
            "type": "ai_suggestion",
            "payload": {"action": action},
        }
        sent = client.post(
            "/ingest/events",
            json={"source": "studycode", "events": [event]},
            headers=who["headers"],
        )
        assert sent.status_code == 200, sent.text
    sessions = client.get("/studies/pilot/dataset").json()["conduct"]["sessions"]
    assert {r["sessionId"]: r["aiUse"] for r in sessions} == {"S1": False, "S2": True}


def test_a_prompt_in_a_chat_is_ai_use(paired):
    client, who = paired
    asked = _rows(who, payload={**PAYLOAD, "aiPrompts": 3})
    without = _rows(who, "S02", payload={**PAYLOAD, "aiPrompts": 0})
    unwatched = _rows(who, "S03")
    assert _add(client, asked + without + unwatched).status_code == 200
    sessions = client.get("/studies/pilot/dataset").json()["conduct"]["sessions"]
    found = {r["sessionId"].split("-")[-1]: r["aiUse"] for r in sessions}
    assert found == {"S01": True, "S02": False, "S03": None}


def test_studygazes_protocol_and_link_are_recognised(client_designed):
    """No link is opened in VS Code when only StudyGaze records."""
    client = client_designed
    (link,) = client.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()
    who = {"participant": link["participantId"], "condition": link["condition"]}
    bundle = zipfile.ZipFile(
        io.BytesIO(client.get("/studies/pilot/data-bundle").content)
    )
    given = sha256(bundle.read("protocol.yaml")).hexdigest()
    rows = _rows(who, payload={**PAYLOAD, "protocolSha256": given})
    assert _add(client, rows).status_code == 200
    conduct = client.get("/studies/pilot/dataset").json()["conduct"]
    assert conduct["sessions"][0]["protocolHash"] == conduct["protocolHash"]
    assert conduct["versions"][0]["protocol"]["study"]["id"] == "pilot"
    (row,) = [r for r in conduct["flow"] if r["condition"] == who["condition"]]
    assert (row["linksCreated"], row["linksConnected"]) == (1, 1)


def test_a_session_on_its_own_counts_as_finished(paired):
    client, who = paired
    assert _add(client, _rows(who)).status_code == 200
    flow = client.get("/studies/pilot/dataset").json()["conduct"]["flow"]
    (row,) = [r for r in flow if r["condition"] == who["condition"]]
    assert (row["sessionsStarted"], row["sessionsFinished"]) == (1, 1)


@pytest.mark.parametrize(
    "change,reason",
    [
        (
            {"participantId": "P99", "sessionId": "P99-S01"},
            "P99 isn’t one of this study’s participants",
        ),
        ({"condition": "elsewhere"}, "has no session in the condition “elsewhere”"),
        ({"condition": ""}, "recorded without a condition"),
        ({"sessionId": "nonsense"}, "damaged"),
        ({"schemaVersion": "6"}, "damaged"),
    ],
)
def test_a_session_that_does_not_fit_is_refused(paired, change, reason):
    client, who = paired
    answer = _add(client, _rows(who, **change))
    assert answer.status_code == 422
    assert reason in answer.json()["detail"]
    with make_session_factory(client.db_path)() as s:
        assert s.scalars(select(Event)).all() == s.scalars(select(MetricRow)).all()


@pytest.mark.parametrize("study_id", ["another", "", None])
def test_another_studys_export_is_refused(paired, study_id):
    client, who = paired
    answer = _add(client, _rows(who), study_id=study_id)
    assert answer.status_code == 422
    assert "isn’t from this study" in answer.json()["detail"]


def test_the_status_says_which_recorder_a_session_is_from(paired):
    client, who = paired
    assert _add(client, _rows(who, events=2)).status_code == 200
    (session,) = client.get("/studies/pilot/status").json()["sessions"]
    assert session["recorder"] == "studygaze"
    assert session["ended"] is True
    assert session["startedAt"] == "2026-01-01T00:00:00+00:00"
    assert session["sourceCounts"] == {"studytrace-agent": 2}


def test_a_session_begins_with_the_recording_not_with_its_first_event(paired):
    """A questionnaire at the end can be all a session sent."""
    client, who = paired
    rows = _rows(who, events=1)
    rows[0]["ts"] = "2026-01-01T00:44:00Z"
    assert _add(client, rows).status_code == 200
    (session,) = client.get("/studies/pilot/status").json()["sessions"]
    dataset = client.get("/studies/pilot/dataset").json()
    (counted,) = dataset["conduct"]["sessions"]
    began = "2026-01-01T00:00:00+00:00"
    assert session["startedAt"] == counted["startedAt"] == began
    assert session["recorded"]["durationMinutes"] == 45.0
    assert session["recorded"]["maxDataLossPct"] is None
    assert session["recorded"]["aiPrompts"] is None


def test_the_results_are_the_reports_own_table(paired):
    client, who = paired
    assert _add(client, _rows(who)).status_code == 200
    planned = client.get("/studies/pilot/analysis-plan").json()
    results = client.get("/studies/pilot/results")
    assert results.status_code == 200, results.text
    keys = [(row["rq"], row["recipe"]) for row in results.json()]
    assert {*keys} == {(row["rq"], row["recipe"]) for row in planned}
    assert all(row["test"] == "" and row["note"] for row in results.json())


def test_an_unknown_task_is_flagged(paired):
    client, who = paired
    assert _add(client, _rows(who, task="nowhere")).status_code == 200
    assert _dataset(client)[0]["flags"] == ["task-mismatch"]


@pytest.fixture
def numbered(tmp_path):
    """A study only StudyGaze records, so nobody gets a link."""
    client = TestClient(
        create_app(
            Settings(
                db_path=tmp_path / "numbered.sqlite3",
                data_dir=tmp_path / "data",
                protocol_path=None,
                spa_dist=tmp_path / "no-dist",
            )
        )
    )

    def apply(results=(), made_of=None, template="reading", **participants):
        made = design(template)
        conditions = participants.pop("conditions", made["conditions"])
        protocol = {**made, "conditions": conditions}
        if results or made_of:
            survey, protocol["measures"] = made_of or own_results(results)
            protocol["instruments"] = {
                **protocol["instruments"],
                "surveys": [survey],
            }
            [asked, *_] = protocol["researchQuestions"]
            plan = [{"rq": asked["id"], "recipes": ["typed-measures"]}]
            protocol |= {"researchQuestions": [asked], "analysisPlan": plan}
        protocol["participants"] = {**protocol["participants"], **participants}
        body = {"name": "Pages", "protocol": protocol}
        study = client.post("/studies", json=body).json()["id"]
        path = f"/studies/{study}/conversation"
        compiled = client.post(f"{path}/compile", json={}).json()
        body = {"compilationId": compiled["compilationId"]}
        applied = client.post(f"{path}/approve", json=body)
        assert applied.status_code == 200, applied.text
        return study

    return client, apply


def _send(client, study, rows):
    body = json.dumps({"studyId": study, "rows": rows}).encode()
    return client.post(
        f"/studies/{study}/recordings", files={"file": ("export.json", body)}
    )


def test_prompts_and_no_signals_from_an_editor_say_who_used_an_ai(numbered):
    client, apply = numbered
    study = apply(template="ai-or-not")
    waiting = client.get(f"/studies/{study}/status").json()["stillToCome"]
    rows = [
        row
        for i, slot in enumerate(waiting[0]["schedule"], 1)
        for row in _rows(
            {"participant": "P01", "condition": slot["condition"]},
            f"S0{i}",
            slot["taskId"],
            {"durationMinutes": 1.0, "aiPrompts": 2 * (slot["condition"] == "With AI")},
        )
    ]
    assert _send(client, study, rows).status_code == 200
    card = client.get(f"/studies/{study}/design-card?format=markdown").text
    assert "| Without AI | 0 of 1 |" in card and "| With AI | 1 of 1 |" in card
    assert "without AI reviewed" not in card
    # How long people take is what it measures: a short session is a result.
    status = client.get(f"/studies/{study}/status").json()
    assert [entry["taskMinutes"] for entry in status["sessions"]] == [None, None]


def test_an_import_adds_whoever_was_recorded(numbered):
    client, apply = numbered
    study = apply(conditions=["Design A", "Design B"])
    assert not client.get(f"/studies/{study}/status").json()["givesLinks"]
    third = {"participant": "P03", "condition": "Design A"}  # A first, tasks turned
    pilot = {"participant": "P902", "condition": "Design B"}
    rows = [
        *_rows(third, task="task-b"),
        *_rows({**third, "condition": "Design B"}, name="S02"),
        *_rows(pilot),
    ]
    answer = _send(client, study, rows)
    assert answer.status_code == 200, answer.text
    assert answer.json()["added"] == ["P03-S01", "P03-S02", "P902-S01"]
    people = client.get(f"/studies/{study}/enrollment/tokens").json()
    assert [(p["participantId"], p["conditionOrder"][0]) for p in people] == [
        ("P03", "Design A"),
        ("P902", "Design B"),
    ]
    assert people[1]["pilot"] and not people[0]["pilot"]
    assert _send(client, study, rows).json()["alreadyHere"] == answer.json()["added"]
    path = f"/studies/{study}/enrollment/tokens"
    refused = client.post(path, json={"count": 1, "grain": "participant"})
    assert refused.status_code == 409 and "nobody needs a link" in refused.text


def test_a_session_names_the_planned_measures_it_has_nothing_for(numbered):
    client, apply = numbered
    study = apply(conditions=["Design A", "Design B"])
    who = {"participant": "P01", "condition": "Design A"}
    rows = [
        *_rows(who, task="task-a"),
        *_rows(
            {**who, "condition": "Design B"},
            name="S02",
            task="task-b",
            payload={"durationMinutes": 45.0},
        ),
    ]
    assert _send(client, study, rows).status_code == 200
    whole, bare = client.get(f"/studies/{study}/status").json()["sessions"]
    assert whole["withoutValue"] == []
    assert bare["withoutValue"] == ["fixation duration"]


def test_a_session_names_the_planned_areas_it_has_nothing_for(numbered):
    client, apply = numbered
    looked = {
        "conditions": ["Design A", "Design B"],
        "made_of": own_areas(["Tag", "Sign?"]),
    }
    study = apply(**looked)

    def session(number, **responses):
        who = {"participant": f"P{number:02d}", "condition": "Design A"}
        rows = _rows(who)
        about = {"instrumentId": "areas", "timing": "post-task"}
        answer = {
            **rows[0],
            "source": "studytrace-questionnaires",
            "type": "survey_response",
            "seq": 0,
            "payload": {**about, "responses": responses},
        }
        return [answer, *rows]

    # The last one was exported before the study had areas.
    rows = [*session(1, tag=4.5, sign=0), *session(3, tag=4.5), *session(5)[1:]]
    assert _send(client, study, rows).status_code == 200
    sessions = client.get(f"/studies/{study}/status").json()["sessions"]
    assert [s["withoutValue"] for s in sessions] == [
        [],
        ["Sign looked at?"],
        ["Share of gaze on Tag", "Sign looked at?"],
    ]


def test_someone_who_withdraws_can_be_deleted(numbered, tmp_path):
    client, apply = numbered
    study = apply(conditions=["Design A", "Design B"])
    said = "Something only P03 said"
    third = {"participant": "P03", "condition": "Design A"}
    rows = [
        *_rows(third, task="task-b", payload={**PAYLOAD, "note": said}),
        *_rows({**third, "condition": "Design B"}, name="S02"),
        *_rows({"participant": "P04", "condition": "Design B"}, task="task-b"),
    ]
    assert _send(client, study, rows).status_code == 200
    session = f"{study}-P03-S01"
    decision = {"decision": "exclude", "reason": said, "pilot": False}
    saved = client.post(
        f"/studies/{study}/sessions/{session}/annotation", json=decision
    )
    assert saved.status_code == 200, saved.text
    path = f"/studies/{study}/participants/P03/data"
    assert client.delete(path).json() == {"participantId": "P03", "sessions": 2}
    # Nothing is left of what was recorded or written about them, not even in the file.
    left = client.get(f"/studies/{study}/dataset").json()["rows"]
    assert {row["participantId"] for row in left} == {"P04"}
    records = client.get(f"/studies/{study}/control-arm-audit").json()["records"]
    assert "P03" not in json.dumps([r for r in records if r["kind"] != IMPORTED])
    kept = b"".join(f.read_bytes() for f in tmp_path.glob("numbered.sqlite3*"))
    assert said.encode() not in kept and b"P04-S01" in kept
    # Their ID stays theirs, the report counts them, and an import leaves them out.
    people = client.get(f"/studies/{study}/enrollment/tokens").json()
    assert [bool(p["dataDeletedAt"]) for p in people] == [True, False]
    card = client.get(f"/studies/{study}/design-card?format=markdown").text
    assert "1 participant: data deleted" in card
    again = _send(client, study, rows).json()
    assert again["alreadyHere"] == ["P04-S01"] and not again["added"]
    assert "was deleted" in again["leftOut"][0]["reason"]
    assert client.delete(path).status_code == 404
    # StudyGaze gives a free ID to the next person: what they record later is theirs.
    later = [
        {**row, "ts": "2999-01-01T10:00:00+00:00"} for row in rows[: len(rows) // 3]
    ]
    assert _send(client, study, later).json()["added"] == ["P03-S01"]
    people = client.get(f"/studies/{study}/enrollment/tokens").json()
    both = [bool(p["dataDeletedAt"]) for p in people if p["participantId"] == "P03"]
    assert sorted(both) == [False, True]
    card = client.get(f"/studies/{study}/design-card?format=markdown").text
    assert "1 participant: data deleted" in card
    assert client.delete(path).json() == {"participantId": "P03", "sessions": 1}
    card = client.get(f"/studies/{study}/design-card?format=markdown").text
    assert "2 participants: data deleted" in card


def test_the_planned_participants_are_known_before_anyone_is_recorded(numbered):
    client, apply = numbered
    study = apply(conditions=["Design A", "Design B"], planned=6)

    def still_to_come(study):
        rows = client.get(f"/studies/{study}/status").json()["stillToCome"]
        return {row["participantId"]: row["schedule"] for row in rows}

    before = still_to_come(study)
    assert list(before) == [f"P0{n}" for n in range(1, 7)]
    assert [s["condition"] for s in before["P01"]] == ["Design A", "Design B"]
    assert [s["condition"] for s in before["P02"]] == ["Design B", "Design A"]
    # Whoever was recorded keeps the schedule they had in the plan.
    first = before["P01"][0]
    who = {"participant": "P01", "condition": first["condition"]}
    rows = _rows(who, task=first["taskId"])
    assert _send(client, study, rows).status_code == 200
    [here] = client.get(f"/studies/{study}/enrollment/tokens").json()
    assert (here["participantId"], here["schedule"]) == ("P01", before.pop("P01"))
    assert still_to_come(study) == before | {"P07": still_to_come(study)["P07"]}
    # With one condition each, StudyGaze gives it out, or asks for the group.
    for groups in ({}, {"groups": True}):
        one = apply(
            conditions=["Design A", "Design B"], design="between-subjects", **groups
        )
        rows = [row[0] for row in still_to_come(one).values()]
        assert all(row["task"] and not row["condition"] for row in rows)


def test_nobody_joins_with_a_session_that_does_not_fit(numbered):
    client, apply = numbered
    study = apply(conditions=["Design A", "Design B"])
    for who in ("P1000", "P00", "P01"):
        rows = _rows({"participant": who, "condition": "Design C"})
        assert _send(client, study, rows).status_code == 422
    assert client.get(f"/studies/{study}/enrollment/tokens").json() == []


@pytest.mark.parametrize("groups", [{}, {"groups": True}])
def test_an_import_takes_the_one_condition_of_a_participant(numbered, groups):
    """StudyGaze gave it, or the group they belong to, so it is on their session."""
    client, apply = numbered
    study = apply(
        conditions=["Design A", "Design B"], design="between-subjects", **groups
    )
    both = [{"participant": f"P0{n}", "condition": "Design B"} for n in (1, 2)]
    answer = _send(client, study, [row for who in both for row in _rows(who)])
    assert answer.json()["added"] == ["P01-S01", "P02-S01"]
    people = client.get(f"/studies/{study}/enrollment/tokens").json()
    assert [p["conditionOrder"] for p in people] == [["Design B"], ["Design B"]]
    # They keep it, and the study file doesn't freeze who takes part.
    other = _rows({**both[0], "condition": "Design A"}, name="S02")
    assert "no session in the condition" in _send(client, study, other).text
    unknown = _rows({"participant": "P03", "condition": "Design C"})
    assert "no session in the condition" in _send(client, study, unknown).text
    assert "drawnConditions" not in client.get(f"/studies/{study}/study-file").text


@pytest.mark.parametrize("groups", [{}, {"groups": True}])
def test_an_import_takes_the_group_of_a_participant_who_does_both_versions(
    numbered, groups
):
    client, _ = numbered
    protocol = design("groups-and-versions")
    protocol["participants"] |= {"planned": 8}
    protocol["participants"].pop("groups")
    protocol["participants"] |= groups
    made = client.post("/studies", json={"name": "Tools", "protocol": protocol})
    study = made.json()["id"]
    apply_draft(client, study)
    # Who has which group is known once somebody is recorded; their order already is.
    waiting = client.get(f"/studies/{study}/status").json()["stillToCome"]
    orders = [[s["condition"] for s in row["schedule"]] for row in waiting]
    versions = ["Usual tool", "New tool"]
    assert orders[:4] == [versions, versions, versions[::-1], versions[::-1]]
    assert all(s["taskId"] for row in waiting for s in row["schedule"])
    who = {"participant": "P01", "condition": "New tool + Experts"}
    first = _rows(who, task="task-b")
    assert _send(client, study, first).status_code == 200
    [here] = client.get(f"/studies/{study}/enrollment/tokens").json()
    assert set(here["conditionOrder"]) == {"Usual tool + Experts", "New tool + Experts"}
    other = _rows({**who, "condition": "Usual tool + Novices"}, name="S02")
    assert "no session in the condition" in _send(client, study, other).text
    second = _rows({**who, "condition": "Usual tool + Experts"}, name="S02")
    assert _send(client, study, second).json()["added"] == ["P01-S02"]


def test_only_the_last_entry_of_a_result_counts(numbered):
    """StudyGaze keeps every entry, so a correction comes as one event more."""
    client, apply = numbered
    conditions = ["Design A", "Design B"]
    study = apply(results=[("Errors", 10), ("Finished?", 1)], conditions=conditions)
    path = f"/studies/{study}"
    protocol = client.get(f"{path}/protocol").json()["document"]
    [survey] = protocol["instruments"]["surveys"]

    def rows(who, name, *entries):
        *_, summary = _rows(who, name=name)
        shared = {k: v for k, v in summary.items() if k not in ("ts", "payload")}
        return [
            *(
                {
                    **shared,
                    "source": "studytrace-questionnaires",
                    "type": "survey_response",
                    "ts": f"2026-01-01T01:00:{seq:02d}Z",
                    "seq": seq,
                    "payload": {
                        "instrumentId": survey["id"],
                        "instrumentVersion": survey["version"],
                        "instrumentHash": content_hash(survey),
                        "timing": survey["timing"],
                        "responses": responses,
                    },
                }
                for seq, responses in enumerate(entries)
            ),
            summary,
        ]

    def found():
        table = client.get(f"{path}/results").json()
        assert all(row["test"] == "" for row in table)  # one person is too few
        return {row["measure"]: row["note"] for row in table}

    a, b = ({"participant": "P01", "condition": name} for name in conditions)
    first = {"errors": 4, "finished": 1}
    sent = [*rows(a, "S01", first), *rows(b, "S02", first)]
    assert _send(client, study, sent).status_code == 200
    before = found()
    assert "Design A 100% (n=1); Design B 100% (n=1)" in before["Finished?"]
    assert "Design B" not in before["Errors"] and "there is 1" in before["Errors"]
    # A correction, then errors taken out: earlier numbers no longer count.
    later = [{"errors": 3, "finished": 1}, {"finished": 0}]
    sent = [*rows(a, "S01", first), *rows(b, "S02", first, *later)]
    answer = _send(client, study, sent).json()
    assert (answer["updated"], answer["alreadyHere"]) == (["P01-S02"], ["P01-S01"])
    after = found()
    assert "Design A 100% (n=1); Design B 0% (n=1)" in after["Finished?"]
    assert after["Errors"].startswith("No test: there is no data for Design B")


def test_two_labs_have_numbers_of_their_own_and_never_replace_each_other(numbered):
    client, apply = numbered
    places = ["Hamburg", "Christchurch"]
    study = apply(conditions=["Design A", "Design B"], planned=7, places=places)
    waiting = client.get(f"/studies/{study}/status").json()["stillToCome"]
    names = [row["participantId"] for row in waiting]
    assert names == ["P01", "P02", "P03", "P04", "P51", "P52", "P53"]

    def session(place, day="01", **payload):
        first = waiting[0]["schedule"][0]
        who = {"participant": "P01", "condition": first["condition"]}
        rows = _rows(
            who,
            task=first["taskId"],
            payload={**PAYLOAD, "place": place, **payload},
        )
        return [
            {**row, "ts": row["ts"].replace("01-01T", f"01-{day}T")} for row in rows
        ]

    assert _send(client, study, session("Hamburg")).status_code == 200
    # The same session again, once its fixations were detected.
    again = _send(client, study, session("Hamburg", fixations=900)).json()
    assert again["updated"] == ["P01-S01"]
    other = _send(client, study, session("Christchurch", day="02"))
    assert other.status_code == 422
    assert other.json()["detail"] == (
        "P01-S01 can’t be added. The number was given to two people: someone else’s "
        "session from Hamburg is here already."
    )
    (row,) = client.get(f"/studies/{study}/dataset").json()["rows"]
    assert row["payload"]["fixations"] == 900
    (recorded,) = client.get(f"/studies/{study}/status").json()["sessions"]
    assert recorded["recorded"]["place"] == "Hamburg"
    bundle = client.get(f"/studies/{study}/data-bundle").content
    with zipfile.ZipFile(io.BytesIO(bundle)) as files:
        (table,) = [n for n in files.namelist() if n.endswith("sessions.csv")]
        head, line = files.read(table).decode().splitlines()
    assert dict(zip(head.split(","), line.split(","), strict=True))["place"] == (
        "Hamburg"
    )


def test_the_status_counts_the_attention_checks_somebody_missed(paired):
    client, who = paired

    def answers(seq, survey, missed):
        [row, _] = _rows(who, events=1)
        payload = {"instrumentId": survey, "responses": {}, "checksMissed": missed}
        return {
            **row,
            "source": "studygaze",
            "type": "survey_response",
            "seq": seq,
            "ts": f"2026-01-01T00:40:{seq:02d}Z",
            "payload": payload,
        }

    # The second time somebody fills in a questionnaire counts, not the first.
    given = [answers(0, "before", 2), answers(1, "before", 1), answers(2, "after", 0)]
    assert _add(client, [*given, *_rows(who)]).status_code == 200
    (session,) = client.get("/studies/pilot/status").json()["sessions"]
    assert session["checksMissed"] == 1
