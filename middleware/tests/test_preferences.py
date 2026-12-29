"""The Settings page's values: tried before they are saved, and kept to one computer."""

from __future__ import annotations

import json
import stat
import urllib.error

import pytest
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings
from model_double import Model

from middleware import assistant, preferences, semantic_scholar

MISTRAL = "https://api.mistral.ai/v1"
READS = {"people": 20, "minutes": 30, "conditions": ["new menu", "old menu"]}
NAMES = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_DESIGN_MODEL", "MIDDLEWARE_S2_API_KEY")


@pytest.fixture
def file(tmp_path, monkeypatch):
    # Set and removed, so that what a test saves is gone from the environment after it.
    for name in NAMES:
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)
    return tmp_path / "config" / "settings.json"


@pytest.fixture
def model(monkeypatch):
    """What the provider answers; ``sent`` holds every address and header it saw."""
    double = Model([READS] * 20)
    double.sent = []

    def post(url, body, headers, **_limits):
        double.sent.append((url, headers.get("Authorization", "")))
        return double.post(url, body, headers)

    monkeypatch.setattr(assistant, "_post_json", post)
    return double


def _open(tmp_path, file, *, host="127.0.0.1", asks_from="127.0.0.1", **more):
    settings = Settings(
        db_path=tmp_path / "t.sqlite3",
        data_dir=tmp_path / "data",
        spa_dist=tmp_path / "none",
        preferences=file,
        **more,
    )
    return TestClient(
        create_app(settings), base_url=f"http://{host}:8000", client=(asks_from, 1)
    )


def _connect(client, **changes):
    body = {"baseUrl": MISTRAL, "key": "a-key", "model": "mistral-5-nano"} | changes
    return client.put("/preferences/assistant", json=body)


def test_a_model_that_can_plan_is_saved_and_used(tmp_path, file, model):
    client = _open(tmp_path, file)
    before = client.get("/preferences").json()
    assert before["editable"] and not before["assistant"]["connected"]
    answer = _connect(client)
    assert answer.status_code == 200, answer.text
    assert answer.json()["assistant"] == {
        "connected": True,
        "model": "mistral-5-nano",
        "baseUrl": MISTRAL,
        "hasKey": True,
    }
    assert "a-key" not in answer.text and "a-key" not in client.get("/preferences").text
    assert assistant.make_design_client().model == "mistral-5-nano"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    # The next start reads it back, over whatever the environment says.
    preferences.load(file)
    assert assistant.make_client().api_key == "a-key"

    gone = client.delete("/preferences/assistant").json()
    assert not gone["assistant"]["connected"] and not gone["assistant"]["hasKey"]


@pytest.mark.parametrize(
    ("answers", "says"),
    [
        (urllib.error.HTTPError("u", 401, "", {}, None), "doesn’t accept this key"),
        (urllib.error.HTTPError("u", 404, "", {}, None), "Choose another model"),
        (urllib.error.HTTPError("u", 402, "", {}, None), "used up its budget"),
        (urllib.error.HTTPError("u", 429, "", {}, None), "again in a minute"),
        (urllib.error.URLError("refused"), "Nothing answers at api.mistral.ai"),
        ("no JSON at all", "not in a form"),
        ({"people": 2}, "misread a simple test message"),
    ],
)
def test_a_model_that_cannot_is_not_saved(tmp_path, file, monkeypatch, answers, says):
    double = Model([] if isinstance(answers, Exception) else [answers] * 9)

    def post(*request, **_limits):
        if isinstance(answers, Exception):
            raise answers
        return double.post(*request)

    monkeypatch.setattr(assistant, "_post_json", post)
    answer = _connect(_open(tmp_path, file))
    assert answer.status_code == 422 and says in answer.json()["detail"]
    assert not file.exists() and assistant.make_client() is None


def test_a_saved_key_goes_only_to_the_provider_it_was_saved_for(tmp_path, file, model):
    client = _open(tmp_path, file)
    assert _connect(client).status_code == 200
    # Another model of the same provider needs no key typed again.
    same = client.put(
        "/preferences/assistant",
        json={"baseUrl": MISTRAL + "/", "model": "mistral-medium-3-5"},
    )
    assert same.status_code == 200 and model.sent[-1][1] == "Bearer a-key"
    count = len(model.sent)
    other = {"baseUrl": "https://elsewhere.example/v1", "model": "m"}
    refused = client.put("/preferences/assistant", json=other)
    assert refused.status_code == 422 and "Paste the key" in refused.json()["detail"]
    assert client.post("/preferences/models", json=other).status_code == 422
    assert len(model.sent) == count
    plain = _connect(client, baseUrl="http://elsewhere.example/v1")
    assert "https" in plain.json()["detail"]
    # A program on this computer needs none, and gets none.
    local = {"baseUrl": "http://127.0.0.1:11434/v1", "model": "qwen3"}
    assert client.put("/preferences/assistant", json=local).status_code == 200
    assert model.sent[-1] == ("http://127.0.0.1:11434/v1/chat/completions", "")


@pytest.mark.parametrize(
    "from_where",
    [
        {"asks_from": "192.168.1.7"},  # somebody else on the network
        {"host": "evil.example"},  # a web page that points its name at this computer
        {"token": "secret"},  # a server for several people
    ],
)
def test_only_the_researcher_at_this_computer_can_change_them(
    tmp_path, file, model, from_where
):
    client = _open(tmp_path, file, **from_where)
    if "token" in from_where:
        client.headers["Authorization"] = "Bearer secret"
    assert client.get("/preferences").json()["editable"] is False
    assert _connect(client).status_code == 403
    assert client.delete("/preferences/assistant").status_code == 403
    assert client.put("/preferences/papers", json={"key": "k"}).status_code == 403
    assert client.post(
        "/preferences/models", json={"baseUrl": MISTRAL}
    ).status_code == (403)
    assert not file.exists() and model.sent == []


def test_behind_a_proxy_they_belong_to_the_server(tmp_path, file, model):
    client = _open(tmp_path, file)
    client.headers["X-Forwarded-For"] = "203.0.113.9"
    assert client.get("/preferences").json()["editable"] is False


def test_the_papers_key_is_tried_too(tmp_path, file, monkeypatch):
    client = _open(tmp_path, file)
    monkeypatch.setattr(semantic_scholar, "accepts", lambda key: key == "good")
    assert client.put("/preferences/papers", json={"key": "bad"}).status_code == 422
    saved = client.put("/preferences/papers", json={"key": " good "}).json()["papers"]
    assert saved["hasKey"] and saved.keys() >= {"papers", "updated"}
    assert semantic_scholar.api_key() == "good"
    removed = client.put("/preferences/papers", json={"key": ""}).json()
    assert not removed["papers"]["hasKey"]


def test_a_damaged_file_is_as_good_as_none(tmp_path, file):
    file.parent.mkdir()
    file.write_text("{")
    preferences.load(file)
    file.write_text(json.dumps({"LLM_API_KEY": 5, "PATH": "/nowhere"}))
    preferences.load(file)
    assert assistant.make_client() is None
