"""
``seed-example``: one labelled synthetic study, written through the real routes.

The contract under test is the honesty one: every seeded row carries the
service's synthetic marker, what the example exports says so, and no other
study can hold such a row.
"""

import io
import json
import zipfile
from collections import Counter
from datetime import timedelta

import pytest
from analysis.dataset import Dataset
from analysis.outcomes import participant_outcomes
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.db import (
    EnrollmentToken,
    Event,
    MetricRow,
    ProtocolDraftRow,
    SessionBlock,
    SessionOpen,
    Study,
    StudyPlan,
    make_session_factory,
)
from middleware.example_study import (
    COMPLETED_PARTICIPANTS,
    CONDITIONS,
    CONTROL,
    EXAMPLE_STUDY_ID,
    EXAMPLE_TITLE,
    FIRST_DAY,
    PLANNED_PARTICIPANTS,
    seed_example,
)
from middleware.settings import Settings
from model_double import Model
from protocol.conduct import EXAMPLE_NOTE
from protocol.loader import validate_protocol
from protocol.measures import answered
from sqlalchemy import func, select
from study_helpers import apply_draft

from middleware import assistant

BASE = f"/studies/{EXAMPLE_STUDY_ID}"
SESSIONS = COMPLETED_PARTICIPANTS * 2 + 1
TABLES = (
    Study,
    ProtocolDraftRow,
    StudyPlan,
    EnrollmentToken,
    SessionBlock,
    SessionOpen,
    Event,
    MetricRow,
)


def _settings(tmp_path, name="example") -> Settings:
    return Settings(
        db_path=tmp_path / f"{name}.sqlite3",
        data_dir=tmp_path / "data",
        spa_dist=tmp_path / "no-dist",
        auth="none",
    )


def _counts(settings) -> dict:
    with make_session_factory(settings.db_url)() as s:
        return {
            t.__tablename__: s.scalar(select(func.count()).select_from(t))
            for t in TABLES
        }


def _events(settings) -> list[tuple]:
    with make_session_factory(settings.db_url)() as s:
        return [
            (
                e.session_id,
                e.source,
                e.seq,
                e.participant_id,
                e.condition,
                e.task_id,
                e.ts,
                e.type,
                json.dumps(e.payload, sort_keys=True),
                tuple(e.flags),
                e.received_at,
            )
            for e in s.scalars(
                select(Event).order_by(Event.session_id, Event.source, Event.seq)
            )
        ]


@pytest.fixture()
def seeded(tmp_path):
    settings = _settings(tmp_path)
    result = seed_example(settings)
    assert result["created"] is True
    assert result["sessions"] == SESSIONS
    return settings


@pytest.fixture()
def client(seeded):
    later = FIRST_DAY + timedelta(days=60)
    with TestClient(create_app(seeded, clock=lambda: later)) as tc:
        yield tc


def test_outcome_checks_inspect_synthetic_example_without_changing_data(client, seeded):
    before = _events(seeded)
    response = client.get(f"{BASE}/outcome-checks")
    assert response.status_code == 200
    timing = next(o for o in response.json()["outcomes"] if "first" in o["outcome"])
    assert timing["status"] == "incomplete" and timing["checkedUnits"] == SESSIONS
    assert 0 < timing["observedUnits"] < SESSIONS
    assert timing["pairedParticipants"] > 0
    assert timing["issues"]
    assert _events(seeded) == before
    blank = client.post("/studies", json={"name": "No capture protocol"}).json()["id"]
    assert client.get(f"/studies/{blank}/outcome-checks").status_code == 409


def test_seeding_twice_changes_nothing(seeded):
    before = _counts(seeded)
    assert before["studies"] == 1
    assert before["study_plans"] == 1
    assert before["enrollment_tokens"] == PLANNED_PARTICIPANTS
    assert before["session_blocks"] == before["session_opens"] == SESSIONS
    assert before["metric_rows"] == 0
    events = _events(seeded)

    again = seed_example(seeded)

    assert again == {"studyId": EXAMPLE_STUDY_ID, "created": False}
    assert _counts(seeded) == before
    assert _events(seeded) == events


def test_two_fresh_seeds_store_identical_events(tmp_path):
    first, second = _settings(tmp_path, "a"), _settings(tmp_path, "b")
    seed_example(first)
    seed_example(second)
    assert _events(first) == _events(second)


def test_every_seeded_row_carries_the_synthetic_marker(seeded):
    with make_session_factory(seeded.db_url)() as s:
        payloads = list(s.scalars(select(Event.payload)))
        sessions = set(s.scalars(select(Event.session_id)))
        mapped = set(
            s.scalars(
                select(SessionBlock.session_id).where(
                    SessionBlock.study_id == EXAMPLE_STUDY_ID
                )
            )
        )
    assert payloads
    assert all(p.get("synthetic") is True for p in payloads)
    assert sessions == mapped and len(sessions) == SESSIONS


def test_example_exposes_a_sound_protocol_plan_links_and_conversation(client):
    protocol = client.get(f"{BASE}/protocol").json()["document"]
    assert validate_protocol(protocol) == []
    assert protocol["protocolVersion"] == 7
    assert protocol["study"]["title"] == EXAMPLE_TITLE
    assert "synthetic" in EXAMPLE_TITLE and EXAMPLE_TITLE.startswith("Example")
    assert protocol["conditions"] == CONDITIONS
    assert protocol["participants"]["planned"] == PLANNED_PARTICIPANTS

    planned = client.get(f"{BASE}/plan").json()
    assert planned["aiAccessWarnings"] == [], "the example shows how to state AI rules"
    [plan] = planned["plans"]
    assert plan["measureId"] == "E1"
    assert plan["stale"] is False
    assert plan["required"]["totalN"] == PLANNED_PARTICIPANTS
    draft = client.post(f"{BASE}/conversation/compile", json={}).json()
    assert draft["threats"] == [], "Protocol and Plan agree that this is enough"

    links = client.get(f"{BASE}/enrollment/tokens").json()
    assert len(links) == PLANNED_PARTICIPANTS
    assert Counter(link["status"] for link in links) == {
        "paired": COMPLETED_PARTICIPANTS + 1,
        "unredeemed": PLANNED_PARTICIPANTS - COMPLETED_PARTICIPANTS - 1,
    }

    conversation = client.get(f"{BASE}/conversation")
    assert conversation.status_code == 200, conversation.text
    turns = conversation.json()["turns"]
    assert [turn["role"] for turn in turns] == ["researcher", "platform"] * 2
    assert turns[1]["questions"][0]["ask"]

    listed = client.get("/studies").json()
    assert (EXAMPLE_STUDY_ID, True) in [(s["id"], s["hasProtocol"]) for s in listed]


def test_the_example_rests_on_papers_and_shows_the_work_around_them(client):
    protocol = client.get(f"{BASE}/protocol").json()["document"]
    justifies = {p["paperRef"]: p["justifies"] for p in protocol["literature"]}
    papers = client.get(f"{BASE}/papers").json()
    assert {p["paperRef"]: p["links"] for p in papers} == {
        ref: sorted(targets) for ref, targets in justifies.items()
    }
    elements = {q["id"] for q in protocol["researchQuestions"]}
    elements |= {m["id"] for m in protocol["measures"]}
    assert {target for targets in justifies.values() for target in targets} <= elements

    graph = client.get(f"{BASE}/papers/graph").json()
    around = [node for node in graph["nodes"] if not node["ingested"]]
    assert around and all(n["title"] and n["authors"] and n["year"] for n in around)
    assert {edge["src"] for edge in graph["edges"]} <= justifies.keys()


def test_every_export_holds_the_sessions_and_says_they_are_simulated(client):
    def opened(path: str) -> zipfile.ZipFile:
        res = client.get(f"{BASE}/{path}")
        assert res.status_code == 200, res.text
        return zipfile.ZipFile(io.BytesIO(res.content))

    bundle = opened("data-bundle")
    manifest = json.loads(bundle.read("manifest.json"))
    assert manifest["includesSynthetic"] is True and manifest["rows"] > 0
    assert "events/task_outcome.csv" in bundle.namelist()
    card = json.loads(bundle.read("design-card.json"))
    assert {s["condition"] for s in card["audit"]["sessions"]} == {CONTROL}

    cells = json.loads(bundle.read("notebook.ipynb"))["cells"]
    first = "".join(cells[0]["source"])
    assert EXAMPLE_NOTE in first
    assert f"Sessions analysed: {SESSIONS} of {SESSIONS}" in first
    assert Dataset(json.loads(bundle.read("events/all.json"))["rows"]).simulated


def test_a_session_can_be_left_out_as_in_any_study(client):
    protocol = client.get(f"{BASE}/protocol").json()["document"]

    def measured() -> dict:
        rows = Dataset(client.get(f"{BASE}/dataset").json()["rows"]).analysis_rows
        return participant_outcomes(rows, protocol, "task_outcome.firstGreenMs")

    assert ("P01", CONTROL) in measured()
    session = next(
        s["sessionId"]
        for s in client.get(f"{BASE}/status").json()["sessions"]
        if (s["participantId"], s["condition"]) == ("P01", CONTROL)
    )
    left_out = client.post(
        f"{BASE}/sessions/{session}/annotation",
        json={"decision": "exclude", "reason": "Trying it out"},
    )
    assert left_out.status_code == 200, left_out.text
    assert ("P01", CONTROL) not in measured()


def test_data_tab_reads_return_the_labelled_example_sessions(client):
    status = client.get(f"{BASE}/status").json()
    assert status["syntheticExample"] is True
    sessions = status["sessions"]
    assert len(sessions) == SESSIONS
    by_condition = Counter(s["condition"] for s in sessions)
    assert set(by_condition) == set(CONDITIONS)
    assert min(by_condition.values()) >= COMPLETED_PARTICIPANTS

    # The imperfect sessions the integrity UI exists for.
    incomplete = [s for s in sessions if s["missingEvents"]]
    assert {s["sessionId"] for s in incomplete} == {
        "example-synthetic-P07-2",
        f"example-synthetic-P{COMPLETED_PARTICIPANTS + 1:02d}-1",
    }
    assert {s["missingEvents"] for s in incomplete} == {1, 2}
    flagged = [s for s in sessions if s["flaggedEvents"]]
    assert [s["flagKinds"] for s in flagged] == [["task-mismatch"]]

    rows = client.get(f"{BASE}/dataset").json()["rows"]
    assert all(r["payload"]["synthetic"] is True for r in rows)
    green: dict[tuple, int] = {}
    for r in rows:
        if r["type"] == "task_outcome" and r["payload"].get("firstGreenMs"):
            assert r["source"] == "task-harness"
            green[(r["participantId"], r["condition"])] = r["payload"]["firstGreenMs"]
    assert len(green) == COMPLETED_PARTICIPANTS * 2
    assert all(7 * 60_000 <= ms <= 41 * 60_000 for ms in green.values())
    without, with_tool = (
        [ms for (_, c), ms in green.items() if c == condition]
        for condition in CONDITIONS
    )
    assert len(without) == len(with_tool) == COMPLETED_PARTICIPANTS
    assert sum(with_tool) < sum(without)

    protocol = client.get(f"{BASE}/protocol").json()["document"]
    surveys = {s["id"]: s for s in protocol["instruments"]["surveys"]}
    answers = [r for r in rows if r["type"] == "survey_response"]
    assert len(answers) == COMPLETED_PARTICIPANTS * 2 * len(surveys)
    assert all(
        answered(surveys[r["payload"]["instrumentId"]], r["payload"]) for r in answers
    )
    assert {r["type"] for r in rows} >= {
        "session_start",
        "environment_snapshot",
        "edit_burst",
        "ai_suggestion",
        "fatigue_response",
        "session_end",
    }

    audit = client.get(f"{BASE}/control-arm-audit").json()
    assert {s["condition"] for s in audit["sessions"]} == {CONDITIONS[0]}
    statuses = Counter(s["status"] for s in audit["sessions"])
    assert statuses["evidence-of-ai-use"] == 1
    assert statuses["cannot-assess"] == 1
    assert statuses["no-evidence"] == len(audit["sessions"]) - 2 >= 10

    events = client.get(f"/sessions/{sessions[0]['sessionId']}/events").json()
    assert events and events[0]["type"] == "session_start"


def test_no_other_study_is_marked_as_the_synthetic_example(client):
    document = client.get(f"{BASE}/protocol").json()["document"]
    other = client.post(
        "/studies",
        json={"name": "A real study", "protocol": document},
    ).json()["id"]
    apply_draft(client, other)
    assert other != EXAMPLE_STUDY_ID
    status = client.get(f"/studies/{other}/status").json()
    assert status["syntheticExample"] is False
    assert status["sessions"] == []


def test_example_links_are_illustrative_and_do_not_expose_connection_strings(client):
    links = client.get(f"{BASE}/enrollment/tokens").json()
    assert len(links) == PLANNED_PARTICIPANTS
    assert all(link["connectionString"] is None for link in links)
    assert all(link["captureConfig"] for link in links)


def test_example_cannot_mint_live_capture_links(client, seeded):
    before = _counts(seeded)
    response = client.post(f"{BASE}/enrollment/tokens", json={"count": 1})
    assert response.status_code == 409
    assert "illustrative" in response.json()["detail"]
    assert "separate study" in response.json()["detail"]
    assert _counts(seeded) == before


@pytest.mark.parametrize("redeemed", [True, False])
@pytest.mark.parametrize("expired", [True, False])
def test_example_tokens_refuse_live_pairing_before_expiry_checks(
    client, seeded, redeemed, expired
):
    with make_session_factory(seeded.db_url)() as s:
        row = s.scalar(
            select(EnrollmentToken).where(
                EnrollmentToken.redeemed_at.is_not(None)
                if redeemed
                else EnrollmentToken.redeemed_at.is_(None)
            )
        )
        token = row.token
        row.expires_at = (
            "2000-01-01T00:00:00+00:00" if expired else "2099-01-01T00:00:00+00:00"
        )
        s.commit()
    before = _counts(seeded)
    response = client.post(
        "/pair/redeem?seeding_example=true",
        json={"token": token, "seeding_example": True},
        headers={"X-Seeding-Example": "true"},
    )
    assert response.status_code == 409
    assert "illustrative" in response.json()["detail"]
    assert "separate study" in response.json()["detail"]
    assert _counts(seeded) == before


def test_a_separate_study_still_mints_and_redeems_live_links(client):
    document = client.get(f"{BASE}/protocol").json()["document"]
    study = client.post(
        "/studies",
        json={"name": "A live capture rehearsal", "protocol": document},
    ).json()["id"]
    apply_draft(client, study)
    response = client.post(f"/studies/{study}/enrollment/tokens", json={"count": 1})
    assert response.status_code == 200, response.text
    link = response.json()[0]
    assert isinstance(link["connectionString"], str)
    listed = client.get(f"/studies/{study}/enrollment/tokens").json()[0]
    assert listed["connectionString"] == link["connectionString"]
    response = client.post(
        "/pair/redeem",
        json={"token": link["connectionString"].rsplit("#", 1)[-1]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["studyId"] == study


def test_the_recorded_analysis_plan_matches_the_protocols_test(client):
    rows = client.get(f"{BASE}/analysis-plan").json()
    assert [row["test"].split(" (")[0] for row in rows] == [
        "Wilcoxon signed-rank test"
    ] * 2
    assert all(row["question"].endswith("?") for row in rows)


def test_the_example_can_be_planned_further_in_its_conversation(client, monkeypatch):
    turns = client.get(f"{BASE}/conversation").json()["turns"]
    [(offer,)] = [q["options"] for q in turns[-1]["questions"]]
    model = Model({"people": 34})
    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: model)
    r = client.post(f"{BASE}/conversation/turns", json={"text": offer})
    assert r.status_code == 200, r.text
    compiled = client.post(f"{BASE}/conversation/compile", json={}).json()
    assert compiled["valid"], (compiled["errors"], compiled["unresolved"])
    assert compiled["protocol"]["participants"]["planned"] == 34
    assert compiled["protocol"]["conditions"] == CONDITIONS


def test_the_example_is_listed_under_its_title(client):
    assert client.get(f"{BASE}/summary").json()["name"] == EXAMPLE_TITLE
