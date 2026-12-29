"""Who may ask, and which study's records they get."""

import datetime as dt
import re

import pytest
import yaml
from fastapi.testclient import TestClient
from middleware.app import _slug_from_text, create_app
from middleware.db import ProtocolDraftRow, SessionBlock, make_session_factory
from middleware.ingest_core import ensure_session_opens
from middleware.settings import Settings

FROZEN_NOW = dt.datetime(2026, 7, 18, 12, 0, tzinfo=dt.UTC)
TOKEN = "a-long-enough-researcher-token"
SIGNED_IN = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client(tmp_path) -> TestClient:
    settings = Settings(
        db_path=tmp_path / "authz.sqlite3",
        data_dir=tmp_path / "data",
        protocol_path=None,
        spa_dist=tmp_path / "no-dist",
        token=TOKEN,
    )
    tc = TestClient(create_app(settings, clock=lambda: FROZEN_NOW), headers=SIGNED_IN)
    tc.db_path = settings.db_path
    return tc


def test_slug_from_text_backs_off_to_a_word_boundary():
    """
    A study name is often a whole typed sentence (the "describe your study"
    opening question), not a short title  -  a hard character cut lands
    mid-word as often as not, and that becomes the study's permanent id.
    """
    long = "Does AI pair programming change debugging time, comparing telemetry?"
    assert _slug_from_text(long, 40) == "does-ai-pair-programming-change"
    # No boundary within the limit at all: the hard cut is the only option.
    assert _slug_from_text("supercalifragilisticexpialidocious", 10) == ("supercalif")
    # Short text well under the limit is untouched.
    assert _slug_from_text("Hello World", 40) == "hello-world"


def test_study_name_from_a_long_sentence_keeps_whole_words(client):
    long = "Does AI pair programming change debugging time, comparing telemetry?"
    made = client.post("/studies", json={"name": long})
    assert made.status_code == 200, made.text
    words = {w.strip(",?").lower() for w in long.split()}
    last_word = made.json()["id"].split("-")[-1]
    assert last_word in words


def _event(seq: int, session: str, participant: str) -> dict:
    """One v2 StudyEvent in the extension's wire shape."""
    return {
        "v": 2,
        "ts": f"2026-07-18T10:00:{seq:02d}.000Z",
        "mono": seq * 1000.0,
        "sessionId": session,
        "participantId": participant,
        "condition": "ai-assisted",
        "seq": seq,
        "type": "fatigue_response",
        "payload": {"answer": 3},
    }


def _open_session(client, study_id: str, session_id: str) -> None:
    with make_session_factory(f"sqlite:///{client.db_path}")() as s:
        ensure_session_opens(s, [session_id], study_id, FROZEN_NOW.isoformat())
        s.commit()


def _study_with_session(client, name, session_id, participant) -> str:
    """A study with one open session carrying one event."""
    study = client.post("/studies", json={"name": name})
    assert study.status_code == 200, study.text
    study_id = study.json()["id"]
    _open_session(client, study_id, session_id)
    posted = client.post("/ingest/events", json=[_event(0, session_id, participant)])
    assert posted.status_code == 200, posted.text
    return study_id


def test_session_list_is_scoped_to_its_own_study(client):
    """A study's session list holds only that study's sessions."""
    _study_with_session(client, "alice study", "alice-s1", "A01")
    bob_study = _study_with_session(client, "bob study", "bob-s1", "B01")

    res = client.get(f"/studies/{bob_study}/dataset")
    assert res.status_code == 200, res.text
    listed = res.json()["rows"]

    assert {row["sessionId"] for row in listed} == {"bob-s1"}
    assert "A01" not in {row["participantId"] for row in listed}


@pytest.mark.parametrize("format_", ["json", "csv"])
def test_dataset_exports_only_the_requested_studys_events_and_metrics(client, format_):
    import csv
    import io

    _study_with_session(client, "alice study", "alice-s1", "A01")
    study = _study_with_session(client, "bob study", "bob-s1", "B01")
    client.post("/ingest/events", json=[_event(0, "unattributed", "X01")])
    for session, participant in [("alice-s1", "A01"), ("bob-s1", "B01")]:
        response = client.post(
            "/ingest/metrics",
            json=[
                {
                    "sessionId": session,
                    "participantId": participant,
                    "condition": "ai-assisted",
                    "taskId": "task-a",
                    "schemaVersion": 1,
                    "timestamp": "2026-07-18T10:00:00+00:00",
                    "file": "task.py",
                    "parameter_count": 2,
                }
            ],
        )
        assert response.status_code == 200, response.text

    response = client.get(f"/studies/{study}/dataset?format={format_}")
    assert response.status_code == 200, response.text
    rows = (
        response.json()["rows"]
        if format_ == "json"
        else list(csv.DictReader(io.StringIO(response.text)))
    )
    assert len(rows) == 2
    assert {row["source"] for row in rows} == {"studycode", "metrics"}
    assert {row["sessionId"] for row in rows} == {"bob-s1"}
    assert {row["participantId"] for row in rows} == {"B01"}
    assert all("taskId" in row and "schemaVersion" in row for row in rows)


def test_session_list_includes_sessions_mapped_by_their_block(client):
    """A paired StudyCode session counts as its study's."""
    study = client.post("/studies", json={"name": "paired"}).json()["id"]

    factory = make_session_factory(f"sqlite:///{client.db_path}")
    with factory() as s:
        s.add(
            SessionBlock(
                session_id="paired-s1",
                study_id=study,
                participant_id="P01",
                block_index=0,
                task_id="t1",
                condition="ai-assisted",
                assigned_at="2026-07-18T10:00:00+00:00",
            )
        )
        s.commit()

    client.post("/ingest/events", json=[_event(0, "paired-s1", "P01")])

    listed = client.get(f"/studies/{study}/dataset").json()["rows"]
    assert [row["sessionId"] for row in listed] == ["paired-s1"]


def test_an_unattributed_session_joins_no_study(client):
    """An unpaired session belongs to nobody, not to whichever study asks first."""
    study = client.post("/studies", json={"name": "clean"}).json()["id"]

    client.post("/ingest/events", json=[_event(0, "drive-by", "X99")])

    assert client.get(f"/studies/{study}/dataset").json()["rows"] == []


def _study_with_protocol(client, name: str) -> str:
    """A study with a minimal applied protocol, so `/status` will
    answer. The protocol is recorded as applied directly: this test is about
    which sessions a study sees, not about designing one."""
    res = client.post("/studies", json={"name": name})
    assert res.status_code == 200, res.text
    study_id = res.json()["id"]
    protocol = {
        "protocolVersion": 4,
        "study": {"id": study_id, "title": name},
        "researchQuestions": [{"id": "RQ-1", "text": "A question?"}],
        "conditions": ["ai-assisted"],
        "participants": {"planned": 2, "design": "within-subjects"},
        "phases": [{"name": "design", "gates": []}],
    }
    with make_session_factory(f"sqlite:///{client.db_path}")() as s:
        s.add(
            ProtocolDraftRow(
                study_id=study_id,
                yaml=yaml.safe_dump(protocol, sort_keys=False),
                compilation_id="",
                updated_at="",
            )
        )
        s.commit()
    return study_id


def test_status_only_reports_this_study_s_sessions(client):
    """
    `/status` once grouped every event row in the database by session, so one
    study's Data tab listed another study's sessions and participants. It now
    shares `_session_scope` with `/sessions`; this pins that.
    """
    alice_study = _study_with_protocol(client, "Alpha")
    bob_study = _study_with_protocol(client, "Beta")
    for study, session, participant in (
        (alice_study, "S-alpha-001", "P01"),
        (bob_study, "S-beta-001", "P09"),
    ):
        _open_session(client, study, session)
        client.post("/ingest/events", json=[_event(0, session, participant)])

    def sessions_of(study: str) -> list[str]:
        res = client.get(f"/studies/{study}/status")
        assert res.status_code == 200, res.text
        return [s["sessionId"] for s in res.json()["sessions"]]

    assert sessions_of(alice_study) == ["S-alpha-001"]
    assert sessions_of(bob_study) == ["S-beta-001"]


def test_study_and_session_routes_need_the_credential(client):
    """
    Every address under one study or one session refuses a caller without the
    researcher's token. Two of them take the session's own credential instead,
    and refuse just the same.
    """
    study = _study_with_session(client, "one study", "s1", "P01")
    values = {"study_id": study, "session_id": "s1", "participant_id": "P01"}
    refused = 0
    for route in client.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith(("/studies/{study_id}", "/sessions/{session_id}")):
            continue
        url = re.sub(r"{(\w+)(?::\w+)?}", lambda m: values.get(m[1], "x"), path)
        for method in route.methods - {"HEAD", "OPTIONS"}:
            answer = client.request(method, url, headers={"Authorization": ""})
            assert answer.status_code == 401, (method, path, answer.status_code)
            refused += 1
    assert refused > 30
    assert client.get("/studies", headers={"Authorization": ""}).status_code == 401


def test_a_study_that_does_not_exist_answers_404(client):
    answer = client.get("/studies/never-made/dataset")
    assert answer.status_code == 404


def test_a_session_of_no_study_can_still_be_read(client):
    client.post("/ingest/events", json=[_event(0, "drive-by", "X99")])
    assert len(client.get("/sessions/drive-by/events").json()) == 1


def test_deleting_a_study_removes_it(client):
    study = _study_with_session(client, "short-lived", "s1", "P01")
    assert client.delete(f"/studies/{study}").status_code == 200
    assert client.get("/studies").json() == []
    assert client.get(f"/studies/{study}/dataset").status_code == 404
