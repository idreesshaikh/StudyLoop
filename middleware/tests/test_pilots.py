"""Pilot participants never use up a place in the study."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from protocol.assignment import is_pilot

TOKENS = "/studies/pilot/enrollment/tokens"


def _mint(client: TestClient, count: int, pilot: bool = False):
    return client.post(
        TOKENS, json={"count": count, "grain": "participant", "pilot": pilot}
    )


def _start(client: TestClient, link: dict, session: str) -> dict:
    paired = client.post(
        "/pair/redeem", json={"token": link["connectionString"].rsplit("#", 1)[1]}
    ).json()
    config = client.get(
        "/studies/pilot/capture-config",
        params={"sessionId": session},
        headers={"Authorization": f"Bearer {paired['sessionCredential']}"},
    )
    assert config.status_code == 200, config.text
    return config.json()


def test_only_the_reserved_ids_are_pilots():
    assert [
        p
        for p in ("P01", "P900", "P901", "P999", "P1000", "X901", "P", "P9a1")
        if is_pilot(p)
    ] == ["P901", "P999"]


def test_the_study_starts_at_its_first_place_after_any_number_of_pilots(
    client_designed: TestClient,
):
    pilots = _mint(client_designed, 3, pilot=True).json()
    real = _mint(client_designed, 2).json()
    more = _mint(client_designed, 1, pilot=True).json()
    assert [x["participantId"] for x in pilots + more] == [
        "P901", "P902", "P903", "P904",
    ]  # fmt: skip
    assert [x["participantId"] for x in real] == ["P01", "P02"]
    assert pilots[0]["conditionOrder"] == real[0]["conditionOrder"]
    assert pilots[1]["conditionOrder"] == real[1]["conditionOrder"]
    listed = client_designed.get(TOKENS).json()
    assert {x["participantId"]: x["pilot"] for x in listed} == {
        "P01": False, "P02": False, "P901": True, "P902": True, "P903": True,
        "P904": True,
    }  # fmt: skip


def test_a_pilot_session_is_marked_and_the_mark_can_be_removed(
    client_designed: TestClient,
):
    from middleware.db import SessionAnnotation, make_session_factory

    (pilot,) = _mint(client_designed, 1, pilot=True).json()
    (real,) = _mint(client_designed, 1).json()
    _start(client_designed, pilot, "pilot-session")
    _start(client_designed, real, "real-session")
    factory = make_session_factory(client_designed.db_path)
    with factory() as s:
        mark = s.get(SessionAnnotation, "pilot-session")
        assert mark.pilot == 1 and mark.reason == "Recorded with a pilot link."
        assert s.get(SessionAnnotation, "real-session") is None
        mark.pilot = 0
        mark.updated_at = datetime.now(UTC).isoformat()
        s.commit()
    _start(client_designed, pilot, "pilot-session")
    with factory() as s:
        assert s.get(SessionAnnotation, "pilot-session").pilot == 0


def test_pilots_are_not_counted_as_invited(client_designed: TestClient):
    _mint(client_designed, 3, pilot=True)
    _mint(client_designed, 2)
    card = client_designed.get("/studies/pilot/design-card").json()
    flow = card["conduct"]["flow"]
    assert [row["linksCreated"] for row in flow] == [2] * len(flow)


def test_there_are_ninety_nine_pilot_places(client_designed: TestClient):
    assert _mint(client_designed, 99, pilot=True).status_code == 200
    full = _mint(client_designed, 1, pilot=True)
    assert full.status_code == 409
    assert full.json()["detail"] == "This study has room for 0 more pilot links."
    assert _mint(client_designed, 1).json()[0]["participantId"] == "P01"
