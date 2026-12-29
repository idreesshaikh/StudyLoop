"""Deletion respects study/session ownership and leaves no scoped evidence behind."""

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from middleware import db


def test_delete_cleans_owned_capture_and_evidence_only(client_no_protocol):
    client = client_no_protocol
    target = client.post("/studies", json={"name": "Target"}).json()["id"]
    other = client.post("/studies", json={"name": "Preserved"}).json()["id"]
    with Session(db._engine) as session:
        for sid, owner in [("owned", target), ("shared", target), ("other", other)]:
            session.add(
                db.SessionBlock(
                    session_id=sid, study_id=owner, participant_id="fixture"
                )
            )
        # An inconsistent shared mapping must not destroy another study's capture.
        session.add(
            db.SessionOpen(
                session_id="shared",
                study_id=other,
                protocol_version=1,
                opened_at="fixture",
            )
        )
        session.add(
            db.SessionOpen(
                session_id="open-only",
                study_id=target,
                protocol_version=1,
                opened_at="fixture",
            )
        )
        for sid in ["owned", "open-only", "shared", "other", "unmapped"]:
            session.add(
                db.Event(
                    session_id=sid,
                    source="studycode",
                    seq=1,
                    participant_id="fixture",
                    condition="fixture",
                    v=4,
                    ts="fixture",
                    mono=0,
                    type="session_start",
                    payload={},
                    received_at="fixture",
                )
            )
            session.add(
                db.MetricRow(
                    table="file",
                    session_id=sid,
                    participant_id="fixture",
                    condition="fixture",
                    timestamp="fixture",
                    schema_version=1,
                    row={},
                    row_hash=sid,
                    received_at="fixture",
                )
            )
        for owner in [target, other, db.CORPUS_STUDY_ID]:
            session.add(
                db.EvidenceMapRow(
                    study_id=owner,
                    map_id="fixture",
                    map_version="1",
                    digest="fixture",
                    document={},
                )
            )
        session.commit()

    response = client.delete(f"/studies/{target}")
    assert response.status_code == 200, response.text
    with Session(db._engine) as session:
        assert session.get(db.Study, target) is None
        assert session.get(db.Study, other) is not None
        for model in [db.Event, db.MetricRow, db.SessionBlock, db.SessionOpen]:
            assert set(session.scalars(select(model.session_id))) == (
                {"shared", "other", "unmapped"}
                if model in [db.Event, db.MetricRow]
                else {"other"}
                if model is db.SessionBlock
                else {"shared"}
            )
        assert set(session.scalars(select(db.EvidenceMapRow.study_id))) == {
            other,
            db.CORPUS_STUDY_ID,
        }


def test_what_is_answered_is_already_saved(client_no_protocol):
    """A list read right after a delete used to show the deleted study: the
    answer was sent first and the change saved after it."""
    study = client_no_protocol.post("/studies", json={"name": "Short-lived"}).json()[
        "id"
    ]
    order = []

    async def app(scope, receive, send):
        async def note(message):
            if message["type"] == "http.response.start":
                order.append("answered")
            await send(message)

        await client_no_protocol.app(scope, receive, note)

    def saved(_session):
        order.append("saved")

    event.listen(Session, "after_commit", saved)
    try:
        answer = TestClient(app).delete(f"/studies/{study}")
    finally:
        event.remove(Session, "after_commit", saved)
    assert answer.status_code == 200, answer.text
    assert "saved" in order
    assert order[-1] == "answered"
