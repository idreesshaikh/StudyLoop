"""The published schema endpoints."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from middleware.app import create_app
from middleware.schemas import StudyEventIn
from middleware.settings import Settings

FROZEN_NOW = dt.datetime(2026, 7, 18, 12, 0, tzinfo=dt.UTC)


def _client(tmp_path, **kw) -> TestClient:
    settings = Settings(
        db_path=tmp_path / "m.sqlite3",
        data_dir=tmp_path / "data",
        protocol_path=None,
        spa_dist=tmp_path / "nd",
        **kw,
    )
    return TestClient(create_app(settings, clock=lambda: FROZEN_NOW))


def test_event_schema_includes_the_archive_version(tmp_path):
    c = _client(tmp_path)
    schema = c.get("/schemas/event").json()
    version = schema["properties"]["v"]
    assert version["minimum"] == 2
    assert version["maximum"] >= 5
    assert "archive vocabulary" in version["description"]


@pytest.mark.parametrize(
    "version,condition", [(5, "unassisted"), (6, "unassisted"), (6, "manual-control")]
)
def test_event_schema_accepts_current_capture_and_protocol_condition_names(
    tmp_path, version, condition
):
    schema = _client(tmp_path).get("/schemas/event").json()
    event = {
        "v": version,
        "ts": "2026-10-08T12:00:00Z",
        "mono": 0,
        "sessionId": "S1",
        "participantId": "P01",
        "condition": condition,
        "seq": 0,
        "type": "survey_response",
        "payload": {"responses": {"mental_demand": 25}},
    }
    assert list(Draft202012Validator(schema).iter_errors(event)) == []


def test_event_schema_accepts_a_task_and_an_event_without_a_monotonic_clock(tmp_path):
    schema = _client(tmp_path).get("/schemas/event").json()
    event = {
        "v": 6,
        "ts": "2026-12-23T14:05:09.120Z",
        "sessionId": "P001-S01",
        "participantId": "P001",
        "condition": "assisted",
        "taskId": "t1",
        "seq": 0,
        "type": "agent_turn",
        "payload": {"kind": "prompt"},
        "source": "studyagent",
    }
    assert list(Draft202012Validator(schema).iter_errors(event)) == []


def test_ingest_without_monotonic_clock_omits_it_from_event_view(tmp_path):
    client = _client(tmp_path)
    response = client.post(
        "/ingest/events",
        json={
            "source": "agent-capture",
            "events": [
                {
                    "sessionId": "S1",
                    "seq": 0,
                    "v": 6,
                    "ts": "2026-12-23T14:05:09.120Z",
                    "type": "agent_turn",
                    "payload": {},
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    rows = client.get("/sessions/S1/events").json()
    assert len(rows) == 1
    assert "mono" not in rows[0]


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), float("-inf")])
def test_event_input_rejects_invalid_monotonic_clock(value):
    with pytest.raises(ValueError):
        StudyEventIn(sessionId="S1", seq=0, mono=value)


def test_event_input_accepts_zero_and_missing_monotonic_clock():
    assert StudyEventIn(sessionId="S1", seq=0, mono=0).mono == 0
    assert StudyEventIn(sessionId="S1", seq=0).mono is None


def test_recorder_schema_is_served(tmp_path):
    schema = _client(tmp_path).get("/schemas/recorder").json()
    manifest = {
        "contract": 1,
        "recorder": "studybrowser",
        "title": "StudyBrowser",
        "version": "0.4.0",
        "captures": ["Pages opened on the allowed study sites."],
        "content": "redacted",
    }
    assert list(Draft202012Validator(schema).iter_errors(manifest)) == []
    assert not Draft202012Validator(schema).is_valid({**manifest, "content": "none"})
