"""A replacement takes a dropped participant's place in the balanced order."""

from fastapi.testclient import TestClient
from protocol.assignment import assign, cycle_length

TOKENS = "/studies/pilot/enrollment/tokens"


def _mint(client: TestClient, count: int = 1, **extra):
    return client.post(TOKENS, json={"count": count, "grain": "participant", **extra})


def _blocks(protocol: dict, participant: str):
    index = int(participant[1:]) - 1
    return [(b.task_id, b.condition) for b in assign(protocol, index)]


def _protocol(client: TestClient) -> dict:
    from middleware.db import EnrollmentToken, make_session_factory

    with make_session_factory(client.db_path)() as s:
        return s.query(EnrollmentToken).first().protocol_snapshot


def test_a_replacement_gets_the_same_conditions_and_tasks(client_designed: TestClient):
    links = _mint(client_designed, 5).json()
    protocol = _protocol(client_designed)
    dropped = links[1]
    (new,) = _mint(client_designed, replaces=dropped["id"]).json()
    assert (int(new["participantId"][1:]) - 2) % cycle_length(protocol) == 0
    assert int(new["participantId"][1:]) > 5
    assert new["conditionOrder"] == dropped["conditionOrder"]
    assert _blocks(protocol, new["participantId"]) == _blocks(protocol, "P02")
    listed = {x["participantId"]: x for x in client_designed.get(TOKENS).json()}
    assert listed["P02"]["status"] == "revoked"
    assert listed[new["participantId"]]["status"] == "unredeemed"


def test_later_links_fill_the_numbers_a_replacement_passed_over(
    client_designed: TestClient,
):
    links = _mint(client_designed, 3).json()
    for link in links:
        assert _mint(client_designed, replaces=link["id"]).status_code == 200
    _mint(client_designed, 10)
    ids = [x["participantId"] for x in client_designed.get(TOKENS).json()]
    assert len(set(ids)) == 16
    assert ids[:13] == [f"P{n:02d}" for n in range(1, 14)]


def test_a_pilot_is_replaced_by_a_pilot(client_designed: TestClient):
    (pilot,) = _mint(client_designed, pilot=True).json()
    (new,) = _mint(client_designed, replaces=pilot["id"]).json()
    assert new["pilot"] and new["participantId"].startswith("P9")


def test_what_cannot_be_replaced(client_designed: TestClient):
    (link,) = _mint(client_designed).json()
    assert _mint(client_designed, replaces="nobody").status_code == 404
    assert _mint(client_designed, 2, replaces=link["id"]).status_code == 400
    assert _mint(client_designed, replaces=link["id"]).status_code == 200
    again = _mint(client_designed, replaces=link["id"])
    assert again.status_code == 409 and "already revoked" in again.json()["detail"]
