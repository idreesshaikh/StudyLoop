"""Importing a participant's local recording to fill gaps in delivery."""

from __future__ import annotations

import json

import pytest
from middleware.db import (
    EnrollmentToken,
    Event,
    SessionBlock,
    SessionOpen,
    Study,
    make_session_factory,
)
from middleware.example_study import EXAMPLE_STUDY_ID
from protocol.versioning import provenance
from sqlalchemy import select
from study_helpers import bearer, make_study


def _line(seq: int, session="S1", participant="P01", **more) -> str:
    return json.dumps(
        {
            "sessionId": session,
            "seq": seq,
            "v": 6,
            "ts": f"2026-01-01T00:00:{seq:02d}Z",
            "mono": seq * 1000,
            "participantId": participant,
            "condition": "ai-assisted",
            "taskId": "task-a",
            "type": "tests.run",
            "payload": {"seq": seq},
            **more,
        }
    )


def _snapshot(seq: int, protocol: dict, **more) -> str:
    """The event in which StudyCode names the protocol a session ran under."""
    return _line(
        seq,
        type="environment_snapshot",
        payload={"provenance": provenance(protocol)},
        **more,
    )


def _import(client, lines, study="pilot", headers=None):
    body = lines if isinstance(lines, bytes) else "\n".join(lines).encode()
    return client.post(
        f"/studies/{study}/recordings",
        files={"file": ("recording.jsonl", body, "application/x-ndjson")},
        headers=headers or {},
    )


def _pair(client) -> dict:
    """One link, used: the participant and the credential StudyCode would send."""
    minted = client.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = minted["connectionString"].rsplit("#", 1)[1]
    paired = client.post("/pair/redeem", json={"token": raw})
    assert paired.status_code == 200, paired.text
    return {
        "participant": minted["participantId"],
        "condition": minted["condition"],
        "headers": bearer(paired.json()["sessionCredential"]),
    }


def _stored(client, session="S1") -> list[Event]:
    with make_session_factory(client.db_path)() as s:
        return list(
            s.scalars(
                select(Event).where(Event.session_id == session).order_by(Event.seq)
            )
        )


@pytest.fixture
def delivered(client_designed):
    """A session whose events 1 and 2 never reached the server."""
    who = _pair(client_designed)
    sent = client_designed.post(
        "/ingest/events",
        json={
            "source": "studycode",
            "events": [
                json.loads(_line(i, condition=who["condition"])) for i in (0, 3)
            ],
        },
        headers=who["headers"],
    )
    assert sent.json()["inserted"] == 2, sent.text
    return client_designed, who


def test_an_import_fills_only_the_gap(delivered):
    client, who = delivered
    lines = [_line(i, condition=who["condition"]) for i in range(4)]
    first = _import(client, lines)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "kind": "studycode",
        "sessionId": "S1",
        "participantId": who["participant"],
        "added": 2,
        "alreadyHere": 2,
        "unreadableLines": 0,
    }
    # The same file again changes nothing.
    assert _import(client, lines).json()["added"] == 0
    stored = _stored(client)
    assert [e.seq for e in stored] == [0, 1, 2, 3]
    assert {e.source for e in stored} == {"studycode"}
    assert {tuple(e.flags) for e in stored} == {()}


def test_an_import_is_written_to_the_studys_record(delivered):
    client, who = delivered
    _import(client, [_line(1, condition=who["condition"])])
    records = client.get("/studies/pilot/control-arm-audit").json()["records"]
    (entry,) = [r for r in records if r["kind"] == "recording-import"]
    assert entry["record"]["sessionId"] == "S1"
    assert entry["record"]["added"] == 1
    assert len(entry["record"]["sha256"]) == 64


def test_what_arrives_after_someone_was_deleted_is_thrown_away(delivered):
    client, who = delivered
    path = f"/studies/pilot/participants/{who['participant']}/data"
    assert client.delete(path).json()["sessions"] == 1
    late = json.loads(_line(1, condition=who["condition"]))
    sent = {"source": "studycode", "events": [late]}
    answer = client.post("/ingest/events", json=sent, headers=who["headers"])
    assert (answer.json()["received"], answer.json()["inserted"]) == (1, 0)
    refused = _import(client, [_line(1, condition=who["condition"])])
    assert refused.status_code == 422 and "was deleted" in refused.text
    assert not _stored(client)


def test_a_torn_line_does_not_cost_the_rest(delivered):
    client, who = delivered
    good = _line(1, condition=who["condition"])
    r = _import(client, [good, '{"sessionId":"S1","seq":2,"ty', ""])
    assert r.status_code == 200, r.text
    assert (r.json()["added"], r.json()["unreadableLines"]) == (1, 1)


def test_a_line_with_an_impossible_clock_is_left_out(delivered):
    client, who = delivered
    r = _import(
        client,
        [_line(1, condition=who["condition"]), _line(2, mono=-5), _line(2, mono=None)],
    )
    assert r.status_code == 200, r.text
    assert (r.json()["added"], r.json()["unreadableLines"]) == (2, 1)


def test_a_long_recording_is_stored_whole(delivered):
    client, who = delivered
    r = _import(client, [_line(i, condition=who["condition"]) for i in range(2500)])
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 2498
    assert len(_stored(client)) == 2500


def test_a_session_that_never_arrived_is_added_to_its_participants_study(
    client_designed,
):
    who = _pair(client_designed)
    r = _import(client_designed, [_line(0, "S9", condition=who["condition"])])
    assert r.status_code == 200, r.text
    listed = client_designed.get("/studies/pilot/dataset").json()["rows"]
    assert "S9" in {row["sessionId"] for row in listed}


def test_text_with_unusual_line_ends_stays_one_event(delivered):
    client, who = delivered
    typed = "one\u2028two\u0085three"
    line = json.dumps(
        {
            **json.loads(_line(1, condition=who["condition"])),
            "payload": {"note": typed},
        },
        ensure_ascii=False,
    )
    r = _import(client, ["\ufeff" + line])
    assert (r.json()["added"], r.json()["unreadableLines"]) == (1, 0), r.text
    assert next(e for e in _stored(client) if e.seq == 1).payload == {"note": typed}


def test_a_number_the_database_cannot_hold_is_left_out(delivered):
    client, who = delivered
    good = _line(1, condition=who["condition"])
    bad = [{**json.loads(good), "seq": n} for n in (-1, 2**31, 2**70)]
    r = _import(client, [good, *map(json.dumps, bad)])
    assert r.status_code == 200, r.text
    assert (r.json()["added"], r.json()["unreadableLines"]) == (1, 3)


def test_a_file_over_the_limit_is_refused(delivered, monkeypatch):
    from middleware.routes import ingest

    monkeypatch.setattr(ingest, "MAX_RECORDING_BYTES", 100)
    client, who = delivered
    r = _import(client, [_line(1, condition=who["condition"])])
    assert r.status_code == 413, r.text


def _link(client, participant="P01") -> EnrollmentToken:
    with make_session_factory(client.db_path)() as s:
        return s.scalar(
            select(EnrollmentToken).where(EnrollmentToken.participant_id == participant)
        )


def test_another_studys_p01_is_not_taken_for_this_studys(client_designed):
    who = _pair(client_designed)
    mine = _link(client_designed).protocol_snapshot
    elsewhere = {**mine, "study": {**mine["study"], "id": "another-study"}}
    for protocol, status in ((elsewhere, 422), (mine, 200)):
        r = _import(
            client_designed, [_snapshot(0, protocol, condition=who["condition"])]
        )
        assert r.status_code == status, r.text


def test_a_link_nobody_used_has_no_recording(client_designed):
    minted = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    r = _import(client_designed, [_line(0, condition=minted["condition"])])
    assert r.status_code == 422, r.text


def test_a_condition_the_participant_never_had_is_refused(client_designed):
    _pair(client_designed)
    r = _import(client_designed, [_line(0, condition="something-else")])
    assert r.status_code == 422, r.text


@pytest.fixture
def crossover(client_designed):
    """A participant who does two tasks, one under each condition."""
    who = _pair(client_designed)
    with make_session_factory(client_designed.db_path)() as s:
        link = s.scalar(select(EnrollmentToken))
        protocol = {
            **link.protocol_snapshot,
            "conditions": ["first", "second"],
            "tasks": [{"id": "task-a"}, {"id": "task-b"}],
            "participants": {"planned": 4, "design": "within-subjects"},
        }
        link.protocol_snapshot, link.condition = protocol, "first"
        s.commit()
    return client_designed, who["headers"]


def _start(client, headers, session) -> dict:
    r = client.get(
        "/studies/pilot/capture-config", params={"sessionId": session}, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()["block"]


def test_an_offline_crossover_session_keeps_its_own_condition(crossover):
    client, headers = crossover
    assert _start(client, headers, "S1")["condition"] == "first"
    r = _import(client, [_line(0, "S2", condition="second", taskId="task-b")])
    assert r.status_code == 200, r.text
    (event,) = _stored(client, "S2")
    assert (event.condition, event.task_id, event.flags) == ("second", "task-b", [])
    with make_session_factory(client.db_path)() as s:
        block = s.get(SessionBlock, "S2")
    # It ran when the recording says, not when the file was added.
    assert block.block_index == 1
    assert block.assigned_at == "2026-01-01T00:00:00Z"


def test_an_imported_session_takes_its_place_in_the_order(crossover):
    client, headers = crossover
    r = _import(client, [_line(0, condition="first", taskId="task-a")])
    assert r.status_code == 200, r.text
    assert _start(client, headers, "S2")["condition"] == "second"


def test_a_gap_keeps_the_condition_its_session_already_has(crossover):
    """The session's start never asked the server, so it has no task on record,
    and the link has moved on to the next condition since."""
    client, headers = crossover
    sent = client.post(
        "/ingest/events",
        json=[json.loads(_line(0, condition="first"))],
        headers=headers,
    )
    assert sent.json()["inserted"] == 1, sent.text
    with make_session_factory(client.db_path)() as s:
        s.scalar(select(EnrollmentToken)).condition = "second"
        s.commit()
    r = _import(client, [_line(i, condition="first") for i in range(2)])
    assert r.json()["added"] == 1, r.text
    assert {(e.condition, *e.flags) for e in _stored(client)} == {("first",)}


def test_an_import_does_not_look_like_a_running_session(client_designed):
    who = _pair(client_designed)
    r = _import(client_designed, [_line(0, condition=who["condition"])])
    assert r.status_code == 200, r.text
    assert client_designed.get("/studies/pilot/live").json()["sessions"] == []
    (link,) = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert link["status"] == "paired"
    (session,) = client_designed.get("/studies/pilot/status").json()["sessions"]
    assert session["startedAt"] == "2026-01-01T00:00:00Z"
    assert session["lastReceivedAt"] is None


def test_an_imported_session_reads_like_a_delivered_one(client_designed):
    who = _pair(client_designed)

    def recording(session):
        return [_line(i, session, condition=who["condition"]) for i in range(3)] + [
            _line(3, session, condition=who["condition"], type="session_end")
        ]

    _start(client_designed, who["headers"], "S1")
    sent = client_designed.post(
        "/ingest/events",
        json=[json.loads(line) for line in recording("S1")],
        headers=who["headers"],
    )
    assert sent.json()["inserted"] == 4, sent.text
    assert _import(client_designed, recording("S2")).status_code == 200
    status = client_designed.get("/studies/pilot/status").json()["sessions"]
    delivered, imported = (
        {k: v for k, v in s.items() if k not in ("sessionId", "lastReceivedAt")}
        for s in sorted(status, key=lambda s: s["sessionId"])
    )
    assert imported == delivered
    assert delivered["ended"] and delivered["missingEvents"] == 0


def test_a_session_whose_first_events_are_missing_says_how_many(client_designed):
    who = _pair(client_designed)
    r = _import(client_designed, [_line(i, condition=who["condition"]) for i in (3, 4)])
    assert r.status_code == 200, r.text
    (session,) = client_designed.get("/studies/pilot/status").json()["sessions"]
    assert session["missingEvents"] == 3


def test_the_studys_condition_wins_over_the_files(delivered):
    client, who = delivered
    _import(client, [_line(1, condition="something-else")])
    added = next(e for e in _stored(client) if e.seq == 1)
    assert added.condition == who["condition"]
    assert "credential-mismatch" in added.flags


@pytest.mark.parametrize(
    "lines,says",
    [
        ([_line(1, participant="P02")], "isn’t in this study"),
        ([_line(0, "S9", participant="P77")], "isn’t in this study"),
        ([_line(1), _line(1, "S2")], "more than one session"),
        (["not a recording"], "isn’t a session recording"),
        ([], "isn’t a session recording"),
        (b"\x00\xff\xfe\x01", "isn’t a session recording"),
    ],
)
def test_files_that_do_not_belong_are_refused_in_plain_words(delivered, lines, says):
    client, _ = delivered
    r = _import(client, lines)
    assert r.status_code == 422, r.text
    assert says in r.json()["detail"]
    assert [e.seq for e in _stored(client)] == [0, 3]


def test_the_synthetic_example_takes_no_recordings(client_designed):
    with make_session_factory(client_designed.db_path)() as s:
        s.add(Study(id=EXAMPLE_STUDY_ID, name="Example"))
        s.commit()
    r = _import(client_designed, [_line(0)], EXAMPLE_STUDY_ID)
    assert r.status_code == 409, r.text
    assert "synthetic" in r.json()["detail"]


def test_another_studys_or_an_unclaimed_session_cannot_be_taken(token_client):
    client = token_client
    mine, theirs = make_study(client, "alice"), make_study(client, "bob")
    with make_session_factory(client.db_path)() as s:
        s.add(
            SessionBlock(
                session_id="theirs",
                study_id=theirs,
                participant_id="P01",
                block_index=0,
                task_id="task-a",
                condition="ai-assisted",
                assigned_at="2026-01-01T00:00:00Z",
            )
        )
        s.commit()
    client.post("/ingest/events", json=[json.loads(_line(0, "unclaimed"))])
    for session in ("theirs", "unclaimed"):
        r = _import(client, [_line(1, session)], mine, bearer("alice"))
        assert r.status_code == 422, r.text
        with make_session_factory(client.db_path)() as s:
            opened = s.get(SessionOpen, session)
        assert opened is None


def test_an_import_needs_the_credential(token_client):
    study = make_study(token_client, "alice")
    assert _import(token_client, [_line(0)], study).status_code == 401
