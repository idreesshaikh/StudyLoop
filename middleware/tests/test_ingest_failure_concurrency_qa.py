"""Fault/replay QA for durable ingestion and researcher exports."""

import asyncio
import csv
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from inspect import iscoroutinefunction
from io import BytesIO
from pathlib import Path

import httpx
from anyio.to_thread import current_default_thread_limiter
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
PILOT = REPO_ROOT / "protocol" / "examples" / "pilot-study.yaml"
FROZEN_NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)


def make_event(seq: int) -> dict:
    return {
        "v": 2,
        "ts": f"2026-11-11T11:00:{seq:02d}.000Z",
        "mono": float(seq * 1000),
        "sessionId": "qa-replay-session",
        "participantId": "P01",
        "condition": "ai-assisted",
        "taskId": "",
        "seq": seq,
        "type": "fatigue_response",
        "payload": {"answer": seq + 1},
    }


def test_concurrent_event_replays_converge_and_exports_have_one_copy(tmp_path):
    app = create_app(
        Settings(
            db_path=tmp_path / "replays.sqlite3",
            data_dir=tmp_path / "data",
            protocol_path=PILOT,
            port=8000,
            spa_dist=tmp_path / "no-dist",
        ),
        clock=lambda: FROZEN_NOW,
    )
    batch = [make_event(i) for i in range(3)]

    with TestClient(app) as client:

        def replay(_index: int) -> dict:
            response = client.post("/ingest/events", json=batch)
            assert response.status_code == 200, response.text
            return response.json()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(replay, range(8)))

        assert sum(result["inserted"] for result in results) == 3
        assert sum(result["duplicates"] for result in results) == 21
        assert len(client.get("/sessions/qa-replay-session/events").json()) == 3

        metric = {
            "file": "task.py",
            "indentation_variance": 2.5,
            "metricId": "qa-stable-metric",
            "participantId": "P01",
            "condition": "ai-assisted",
            "sessionId": "qa-replay-session",
            "timestamp": "2026-11-11T11:00:03+00:00",
            "schemaVersion": 1,
        }

        def replay_metric(_index: int) -> dict:
            response = client.post("/ingest/metrics", json=[metric])
            assert response.status_code == 200, response.text
            return response.json()

        with ThreadPoolExecutor(max_workers=8) as pool:
            metric_results = list(pool.map(replay_metric, range(8)))

        assert sum(result["inserted"] for result in metric_results) == 1
        assert sum(result["duplicates"] for result in metric_results) == 7

        csv_response = client.get("/studies/pilot-2026/dataset?format=csv")
        assert csv_response.status_code == 200
        csv_rows = list(csv.DictReader(csv_response.text.splitlines()))
        assert len(csv_rows) == 4
        assert [row["source"] for row in csv_rows].count("metrics") == 1
        assert [row["seq"] for row in csv_rows if row["source"] == "studycode"] == [
            "0",
            "1",
            "2",
        ]

        bundle = client.get("/studies/pilot-2026/data-bundle")
        assert bundle.status_code == 200
        with zipfile.ZipFile(BytesIO(bundle.content)) as archive:
            rows = json.loads(archive.read("events/all.json"))["rows"]
        assert len(rows) == 4
        assert [row["source"] for row in rows].count("metrics") == 1
        assert [row["seq"] for row in rows if row["source"] == "studycode"] == [0, 1, 2]


def test_concurrent_first_batches_for_a_new_session_all_succeed(tmp_path):
    """StudyCode, agent capture and metrics can start sending at the same moment.
    Opening the session must be idempotent: one 500 used to lose a whole batch."""
    app = create_app(
        Settings(
            db_path=tmp_path / "first-batches.sqlite3",
            data_dir=tmp_path / "data",
            protocol_path=PILOT,
            port=8000,
            spa_dist=tmp_path / "no-dist",
        ),
        clock=lambda: FROZEN_NOW,
    )

    def event(seq: int) -> dict:
        return {
            "v": 6,
            "ts": "2026-11-11T11:00:00.000Z",
            "mono": float(seq * 1000),
            "sessionId": "race-s1",
            "participantId": "P01",
            "condition": "",
            "taskId": "",
            "seq": seq,
            "type": "edit_burst",
            "payload": {"file": "src/app.py", "charsAdded": 3},
        }

    def metric(index: int) -> dict:
        return {
            "file": "app.py",
            "metricId": f"race-metric-{index}",
            "sessionId": "race-s1",
            "timestamp": "2026-11-11T11:00:00+00:00",
            "schemaVersion": 1,
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        tok = client.post(
            "/studies/pilot-2026/enrollment/tokens", json={"count": 1}
        ).json()[0]
        raw = tok["connectionString"].rsplit("#", 1)[1]
        paired = client.post("/pair/redeem", json={"token": raw})
        assert paired.status_code == 200, paired.text
        cred = paired.json()["sessionCredential"]
        auth = {"authorization": f"Bearer {cred}"}

        def send() -> list:
            calls = [
                lambda: client.post(
                    "/ingest/events",
                    json={
                        "source": "studycode",
                        "events": [event(i) for i in range(50)],
                    },
                    headers=auth,
                ),
                lambda: client.post(
                    "/ingest/events",
                    json={
                        "source": "agent-capture",
                        "events": [event(i) for i in range(40)],
                    },
                    headers=auth,
                ),
                lambda: client.post(
                    "/ingest/metrics",
                    json=[metric(k) for k in range(5)],
                    headers=auth,
                ),
            ]
            with ThreadPoolExecutor(max_workers=3) as pool:
                return list(pool.map(lambda call: call(), calls))

        failures = []
        for _ in range(15):
            responses = send()
            failures.extend(
                (r.status_code, r.text[:120]) for r in responses if r.status_code != 200
            )
        assert failures == []
        from middleware.db import SessionOpen, make_session_factory

        with make_session_factory(tmp_path / "first-batches.sqlite3")() as s:
            opened = s.get(SessionOpen, "race-s1")
            assert opened is not None and opened.study_id == "pilot-2026"
        # 50 StudyCode + 40 agent-capture, unique by (session_id, source, seq).
        assert len(client.get("/sessions/race-s1/events").json()) == 90


def test_reordered_delivery_is_complete_and_malformed_event_batch_is_atomic(tmp_path):
    app = create_app(
        Settings(
            db_path=tmp_path / "reordered.sqlite3",
            data_dir=tmp_path / "data",
            protocol_path=PILOT,
            port=8000,
            spa_dist=tmp_path / "no-dist",
        ),
        clock=lambda: FROZEN_NOW,
    )
    with TestClient(app) as client:
        reordered = client.post(
            "/ingest/events", json=[make_event(i) for i in (2, 0, 1)]
        )
        assert reordered.status_code == 200, reordered.text
        assert reordered.json()["inserted"] == 3
        gap_report = client.get("/sessions/qa-replay-session/gaps").json()
        assert gap_report["complete"] is True
        assert gap_report["gaps"] == []

        malformed = make_event(3)
        malformed["seq"] = "not-a-sequence-number"
        rejected = client.post("/ingest/events", json=[make_event(4), malformed])
        assert rejected.status_code == 422
        events = client.get("/sessions/qa-replay-session/events").json()
        assert [row["seq"] for row in events] == [0, 1, 2]


def test_no_request_runs_on_the_event_loop(tmp_path):
    """
    Requests read and write the database, which can wait for a lock. An ``async``
    route waits on the event loop, so one of them would stop every other request.
    """
    app = create_app(
        Settings(
            db_path=tmp_path / "routes.sqlite3",
            data_dir=tmp_path / "data",
            port=8000,
            spa_dist=tmp_path / "no-dist",
        )
    )
    waiting = [
        r.path for r in app.routes if iscoroutinefunction(getattr(r, "endpoint", None))
    ]
    ours = [
        path
        for path in waiting
        if path not in {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
    ]
    assert ours == []


def test_more_writers_than_threads_all_finish(tmp_path):
    """A request must not hold the only write lock while it waits for a thread:
    the threads are all waiting for that lock."""
    app = create_app(
        Settings(db_path=tmp_path / "db.sqlite3", data_dir=tmp_path, protocol_path=None)
    )
    names = [f"Study {n}" for n in range(24)]

    async def create_all() -> list[int]:
        current_default_thread_limiter().total_tokens = 4
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as web:
            answers = await asyncio.gather(
                *(web.post("/studies", json={"name": name}) for name in names)
            )
        return [answer.status_code for answer in answers]

    assert asyncio.run(create_all()) == [200] * len(names)
