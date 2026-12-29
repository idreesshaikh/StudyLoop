"""Shared fixtures for enrollment-route tests."""

import model_double
import pytest
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings
from study_helpers import bearer

STUDY = "pilot"


@pytest.fixture(autouse=True)
def _model(monkeypatch):
    """Give every middleware test a language model."""
    monkeypatch.setenv("MIDDLEWARE_API_ONLY", "1")
    # Never the settings of whoever runs the tests.
    monkeypatch.setenv("MIDDLEWARE_SETTINGS", "")
    from middleware import assistant

    double = model_double.plausible()
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(assistant, "_post_json", double.post)
    monkeypatch.setattr(assistant, "_post_stream", double.stream)


@pytest.fixture(autouse=True, scope="session")
def _offline_literature():
    """No test reaches Semantic Scholar unless it brings its own answers."""
    import os

    before = os.environ.get("MIDDLEWARE_LITERATURE")
    os.environ["MIDDLEWARE_LITERATURE"] = "0"
    yield
    if before is None:
        os.environ.pop("MIDDLEWARE_LITERATURE", None)
    else:
        os.environ["MIDDLEWARE_LITERATURE"] = before


_STUDY_SKETCH = (
    "I want to see whether developers finish maintenance tasks faster with "
    "an AI assistant than without one, in 45-minute lab sessions, "
    "measuring task completion time and correctness."
)


def _build_client(tmp_path, headers=None) -> TestClient:
    settings = Settings(
        db_path=tmp_path / "test.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    tc = TestClient(create_app(settings))
    tc.db_path = settings.db_path
    created = tc.post("/studies", json={"name": STUDY}, headers=headers)
    assert created.json()["id"] == STUDY
    return tc


def _ask(client, text, study=STUDY):
    r = client.post(f"/studies/{study}/conversation/turns", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def _accept(client, move_id, study=STUDY, status="accepted"):
    r = client.post(
        f"/studies/{study}/conversation/moves/{move_id}/decision",
        json={"status": status, "decidedBy": "Owner"},
    )
    assert r.status_code == 200, r.text


def _compile(client, study=STUDY):
    r = client.post(f"/studies/{study}/conversation/compile", json={})
    assert r.status_code == 200, r.text
    return r.json()


def _approve(client, comp_id, study=STUDY, rationale=""):
    return client.post(
        f"/studies/{study}/conversation/approve",
        json={"compilationId": comp_id, "approvedBy": "Owner", "rationale": rationale},
    )


def _reach_approved_protocol(client, study=STUDY):
    """
    Drive an empty study to an approved, validating protocol draft - the state a
    researcher reaches by designing, and the only pre-condition enrollment now has.
    """
    reply = _ask(client, _STUDY_SKETCH, study)
    assert reply["moves"], "no plan after describing the study"
    result = _compile(client, study)
    assert result["valid"], (result["errors"], result["unresolved"])
    r = _approve(client, result["compilationId"], study)
    assert r.status_code == 200, r.text
    return result


@pytest.fixture()
def client_no_protocol(tmp_path) -> TestClient:
    return _build_client(tmp_path)


@pytest.fixture()
def token_client(tmp_path, monkeypatch) -> TestClient:
    """A server that asks for the researcher's token and takes any."""
    from middleware import auth

    def verifier(authorization: str) -> None:
        if not authorization.startswith("Bearer "):
            raise auth.HTTPException(401, "missing bearer token")

    monkeypatch.setattr(auth, "verifier_from_settings", lambda _s: verifier)
    return _build_client(tmp_path, bearer("owner"))


@pytest.fixture()
def client_designed(tmp_path) -> TestClient:
    """Designed and compiled, nothing more - the state setup starts from."""
    tc = _build_client(tmp_path)
    _reach_approved_protocol(tc)
    return tc


@pytest.fixture(autouse=True)
def _api_only_planner_tests(monkeypatch):
    """API test fixtures deliberately have no compiled frontend."""
    monkeypatch.setenv("MIDDLEWARE_API_ONLY", "1")
