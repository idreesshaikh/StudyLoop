"""A study halfway through collection: every view counts the same sessions."""

import json
from datetime import UTC, datetime, timedelta

from middleware.db import EnrollmentToken, make_session_factory
from study_helpers import bearer

BASE = "/studies/pilot"
START = datetime.now(UTC)


def _recording(participant, session, condition, *, minute, finish=True):
    kinds = ["session_start", "edit_burst"] + (["session_end"] if finish else [])
    return [
        {
            "sessionId": session,
            "participantId": participant,
            "condition": condition,
            "taskId": "primary-task",
            "v": 6,
            "seq": i,
            "ts": (START + timedelta(minutes=minute, seconds=i)).isoformat(),
            "mono": i * 1000,
            "type": kind,
            "payload": {},
        }
        for i, kind in enumerate(kinds)
    ]


def test_status_flow_card_and_registration_agree(client_designed):
    c = client_designed
    links = c.post(
        f"{BASE}/enrollment/tokens", json={"count": 12, "grain": "participant"}
    ).json()
    c.delete(f"{BASE}/enrollment/tokens/{links[10]['id']}")
    with make_session_factory(c.db_path)() as s:
        s.get(EnrollmentToken, links[11]["id"]).expires_at = "2026-01-01T00:00:00+00:00"
        s.commit()
    minute = 0
    offline = None
    for link in links[:10]:
        p = link["participantId"]
        raw = link["connectionString"].rsplit("#", 1)[1]
        headers = bearer(
            c.post("/pair/redeem", json={"token": raw}).json()["sessionCredential"]
        )
        runs = {"P05": "ab", "P06": "abc", "P07": "a"}.get(p, "ab")
        for x in runs:
            minute += 1
            sid = f"{p}-{x}"
            block = c.get(
                f"{BASE}/capture-config", params={"sessionId": sid}, headers=headers
            ).json()["block"]
            events = _recording(
                p, sid, block["condition"], minute=minute, finish=sid != "P05-b"
            )
            sent = c.post("/ingest/events", json=events, headers=headers)
            assert sent.json()["inserted"] == len(events), sent.text
        if p == "P07":
            # The second session ran with the computer offline.
            other = next(
                k for k in ("ai-assisted", "unassisted") if k != block["condition"]
            )
            offline = _recording(p, "P07-b", other, minute=minute + 1)
    r = c.post(
        f"{BASE}/recordings",
        files={"file": ("r.jsonl", "\n".join(map(json.dumps, offline)).encode())},
    )
    assert r.json()["added"] == 3, r.text
    for sid, body in (
        ("P08-a", {"pilot": True, "reason": "Trying the setup"}),
        ("P09-b", {"decision": "exclude", "reason": "Left the room"}),
    ):
        assert c.post(f"{BASE}/sessions/{sid}/annotation", json=body).status_code == 200

    status = c.get(f"{BASE}/status").json()["sessions"]
    conduct = c.get(f"{BASE}/dataset", params={"format": "json"}).json()["conduct"]
    card = c.get(f"{BASE}/design-card").json()["conduct"]
    registration = c.get(f"{BASE}/preregistration").text
    links_listed = [t["status"] for t in c.get(f"{BASE}/enrollment/tokens").json()]

    assert (card["flow"], card["counts"]) == (conduct["flow"], conduct["counts"])
    assert len(status) == len(conduct["sessions"]) == 21
    flow = {row["condition"]: row for row in conduct["flow"]}
    assert sum(r["sessionsStarted"] for r in flow.values()) == 21
    assert (
        sum(r["sessionsFinished"] for r in flow.values())
        == sum(s["ended"] for s in status)
        == 20
    )
    assert sum(r["sessionsAnalysed"] for r in flow.values()) == 19
    for row in flow.values():
        assert (row["linksCreated"], row["linksConnected"]) == (12, 10)
        assert row["linksNotConnected"] == {"revoked": 1, "expired": 1, "not used": 0}
    assert (links_listed.count("revoked"), links_listed.count("expired")) == (1, 1)
    assert conduct["counts"] == {"study": 20, "pilot": 1}
    assert "20 sessions and 1 pilot session" in registration
    imported = next(s for s in status if s["sessionId"] == "P07-b")
    assert imported["missingEvents"] == 0 and imported["lastReceivedAt"] is None
