"""Streamed design turn (D3): SSE token frames + an identical stored turn."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.db import ConversationTurn
from middleware.settings import Settings
from model_double import HEARD, Model
from sqlalchemy import event
from sqlalchemy.orm import Session

from middleware import assistant

STUDY = "stream-study"
MESSAGE = "Does Copilot change how long developers take to fix bugs?"

REPLY = "Everyone tries both.\n\nThat way each person is compared with themselves."


def _model() -> Model:
    return Model([HEARD, {}], REPLY)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: _model())
    settings = Settings(
        db_path=tmp_path / "stream.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    client = TestClient(create_app(settings))
    client.post("/studies", json={"name": STUDY})
    return client


def _events(raw: str) -> list[tuple[str, dict]]:
    out = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        kind = payload = None
        for line in block.splitlines():
            if line.startswith("event: "):
                kind = line[len("event: ") :]
            elif line.startswith("data: "):
                payload = json.loads(line[len("data: ") :])
        if kind:
            out.append((kind, payload))
    return out


def test_stream_emits_tokens_then_the_full_turn(client):
    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json={"text": MESSAGE}
    ) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        events = _events("".join(res.iter_text()))

    kinds = [k for k, _ in events]
    assert "token" in kinds and kinds[-1] == "done"
    stages = [d["text"] for k, d in events if k == "stage"]
    assert stages == ["reading", "planning", "writing"]
    streamed = "".join(d["text"] for k, d in events if k == "token")
    assert streamed == REPLY

    done = events[-1][1]
    assert done["text"] == REPLY
    assert done["source"] == "llm"
    assert [m["kind"] for m in done["moves"]] == ["set-plan"]
    stored = client.get(f"/studies/{STUDY}/conversation").json()["turns"]
    assert [turn["role"] for turn in stored] == ["researcher", "platform"]
    assert stored[1]["turnId"] == done["turnId"]
    assert stored[1]["text"] == done["text"]
    assert len(stored[1]["moves"]) == len(done["moves"])


def test_retried_stream_replays_without_duplicate_turns(client):
    """A stream that committed before disconnecting is safe to retry."""
    body = {"text": MESSAGE, "requestId": "request-once"}
    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json=body
    ) as res:
        first = _events("".join(res.iter_text()))[-1][1]

    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json=body
    ) as res:
        replay_events = _events("".join(res.iter_text()))

    assert [kind for kind, _ in replay_events] == ["done"]
    replay = replay_events[0][1]
    assert replay["researcherTurnId"] == first["researcherTurnId"]
    assert replay["turnId"] == first["turnId"]
    turns = client.get(f"/studies/{STUDY}/conversation").json()["turns"]
    assert [turn["role"] for turn in turns] == ["researcher", "platform"]


@pytest.mark.parametrize("same_message", [True, False])
def test_overlapping_stream_and_blocking_turn(client, same_message):
    path = f"/studies/{STUDY}/conversation"
    initial = {"text": MESSAGE, "requestId": "original"}
    retry = initial if same_message else {"text": "different", "requestId": "other"}
    barrier = Barrier(2, timeout=5)

    def wait_before_insert(session, *_):
        if any(
            isinstance(row, ConversationTurn) and row.role == "researcher"
            for row in session.new
        ):
            barrier.wait()

    # Force both requests to calculate the same sequence before either inserts.
    event.listen(Session, "before_flush", wait_before_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            streaming = pool.submit(client.post, f"{path}/turns/stream", json=initial)
            blocking = pool.submit(client.post, f"{path}/turns", json=retry)
            stream_response, block_response = streaming.result(), blocking.result()
    finally:
        event.remove(Session, "before_flush", wait_before_insert)

    stream_event, stream_reply = _events(stream_response.text)[-1]
    if same_message:
        assert stream_event == "done"
        assert block_response.status_code == 200
        assert stream_reply["turnId"] == block_response.json()["turnId"]
    elif stream_event == "done":
        assert block_response.status_code == 409
    else:
        assert stream_reply["status"] == 409
        assert block_response.status_code == 200
    assert len(client.get(path).json()["turns"]) == 2


@pytest.mark.parametrize("suffix", ["", "/stream"])
@pytest.mark.parametrize("remove_study", [False, True])
def test_waiting_for_model_does_not_block_database_writes(
    client, monkeypatch, suffix, remove_study
):
    started = Event()
    release = Event()
    # Generous bounds for a loaded machine. The write's bound stays below the model
    # hold, so a write that has to wait for the turn still fails the test.
    guard, write_bound = 60, 30

    class SlowClient(Model):
        def _answer(self, body):
            started.set()
            assert release.wait(guard), "the unrelated write did not finish"
            return super()._answer(body)

    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: SlowClient())
    created = client.post("/studies", json={"name": "Wait fixture"})
    assert created.is_success
    study_path = f"/studies/{created.json()['id']}"
    path = f"{study_path}/conversation"
    with ThreadPoolExecutor(max_workers=2) as pool:
        turn = pool.submit(client.post, f"{path}/turns{suffix}", json={"text": MESSAGE})
        try:
            assert started.wait(guard)
            if remove_study:
                write = pool.submit(client.delete, study_path)
            else:
                write = pool.submit(
                    client.post,
                    "/studies",
                    json={"name": "Independent"},
                )
            assert write.result(timeout=write_bound).is_success
            # Nothing of the turn is kept while the model is still thinking.
            saved = client.get(path)
            assert saved.status_code == 404 or saved.json()["turns"] == []
        finally:
            release.set()
        response = turn.result(timeout=guard)
    if remove_study:
        if suffix:
            kind, error = _events(response.text)[-1]
            assert kind == "error"
            assert error["status"] == 404
        else:
            assert response.status_code == 404
        assert client.get(path).status_code == 404
    else:
        assert response.is_success
        turns = client.get(path).json()["turns"]
        assert [turn["role"] for turn in turns] == ["researcher", "platform"]


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_request_id_cannot_replay_a_different_message(client, suffix):
    path = f"/studies/{STUDY}/conversation"
    assert (
        client.post(
            f"{path}/turns", json={"text": MESSAGE, "requestId": "original"}
        ).status_code
        == 200
    )
    response = client.post(
        f"{path}/turns{suffix}", json={"text": "edited", "requestId": "original"}
    )
    assert response.status_code == 409
    assert len(client.get(path).json()["turns"]) == 2


def test_unexpected_stream_failure_is_generic_and_rolls_back(client, monkeypatch):
    from middleware import design_assistant

    def broken(*args, **kwargs):
        yield "token", "Before failure"
        raise RuntimeError("database error includes private internal details")

    monkeypatch.setattr(design_assistant, "respond_streaming", broken)
    response = client.post(
        f"/studies/{STUDY}/conversation/turns/stream", json={"text": MESSAGE}
    )
    events = _events(response.text)
    assert [kind for kind, _ in events] == ["token", "error"]
    assert "try again" in events[-1][1]["detail"]
    assert "private internal" not in response.text
    assert client.get(f"/studies/{STUDY}/conversation").json()["turns"] == []


def test_a_broken_stream_falls_back_to_the_blocking_call(client, monkeypatch):
    """
    A stream that dies mid-reply must still produce the turn  -  the fallback is the
    whole degradation contract.
    """

    class _Broken(Model):
        def _stream(self, url, body, headers):
            yield "Every"
            raise ConnectionError("provider hung up")

    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: _Broken(HEARD, REPLY))
    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json={"text": MESSAGE}
    ) as res:
        events = _events("".join(res.iter_text()))

    assert events[-1][0] == "done"
    assert events[-1][1]["text"] == REPLY


def test_a_rate_limited_stream_is_not_retried_as_a_blocking_call(client, monkeypatch):
    """The stream transport already waited and retried the rate limit; a
    blocking call would spend the same limit again before saying so."""
    import urllib.error

    class _Limited(Model):
        def _stream(self, url, body, headers):
            yield from ()
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)

    model = _Limited()
    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: model)
    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json={"text": MESSAGE}
    ) as res:
        events = _events("".join(res.iter_text()))

    kind, failure = events[-1]
    assert kind == "error" and failure["status"] == 503
    assert "too many requests" in failure["detail"]
    assert model.asked("say") == []


def test_without_a_model_the_stream_says_why_and_keeps_nothing(client, monkeypatch):
    monkeypatch.setattr(assistant, "make_client", lambda *a, **k: None)
    with client.stream(
        "POST",
        f"/studies/{STUDY}/conversation/turns/stream",
        json={"text": "over-trust in AI code"},
    ) as res:
        events = _events("".join(res.iter_text()))

    assert events == [
        ("error", {"detail": "No language model is connected.", "status": 503})
    ]
    assert client.get(f"/studies/{STUDY}/conversation").json()["turns"] == []


def test_streaming_and_blocking_produce_the_same_turn(client, tmp_path):
    """The stream is a view of the reply, not a different reply."""
    client.post("/studies", json={"name": "Second"})
    blocking = client.post(
        "/studies/second/conversation/turns", json={"text": MESSAGE}
    ).json()
    with client.stream(
        "POST", f"/studies/{STUDY}/conversation/turns/stream", json={"text": MESSAGE}
    ) as res:
        streamed = _events("".join(res.iter_text()))[-1][1]

    assert streamed["text"] == blocking["text"]
    assert [m["kind"] for m in streamed["moves"]] == [
        m["kind"] for m in blocking["moves"]
    ]
    assert streamed["source"] == blocking["source"]
