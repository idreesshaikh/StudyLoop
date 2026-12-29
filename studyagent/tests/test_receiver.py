"""The endpoint the agents send to, over real HTTP on this computer."""

from __future__ import annotations

import gzip
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from studyagent.connect import claude_env, codex_options, lines
from studyagent.folder import Target, Writer
from studyagent.otlp import now_ms
from studyagent.receiver import MAX_BODY, Recording, serve

FIXTURES = Path(__file__).with_name("fixtures")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def running(tmp_path):
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    writer = Writer(Target(session, "P01", "S01", "", "", 0), "metadata-only")
    told = []
    recording = Recording(writer, "metadata-only", "tok", log=told.append)
    port = _free_port()
    server = serve(recording, port)
    yield f"http://127.0.0.1:{port}", recording, told
    server.shutdown()


def _post(url: str, data: bytes, headers: dict) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


JSON = {"Content-Type": "application/json", "x-studyagent-token": "tok"}


def test_real_claude_code_batches_become_events(running):
    base, recording, told = running
    for body in json.loads((FIXTURES / "claude-code-2.1.357.json").read_text()):
        assert _post(base + "/v1/logs", json.dumps(body).encode(), JSON) == (200, {"partialSuccess": {}})
    assert recording.writer.seq > 0 and not told
    rows = recording.writer.path.read_text()
    assert "example.org" not in rows and "lab-computer" not in rows
    with urllib.request.urlopen(base + "/health", timeout=5) as response:
        assert json.loads(response.read())["events"] == recording.writer.seq


def test_without_the_token_nothing_is_written(running):
    base, recording, told = running
    body = json.dumps(json.loads((FIXTURES / "claude-code-2.1.357.json").read_text())[0]).encode()
    assert _post(base + "/v1/logs", body, {"Content-Type": "application/json"})[0] == 401
    assert _post(base + "/v1/logs", body, {**JSON, "x-studyagent-token": "other"})[0] == 401
    assert recording.writer.seq == 0
    assert len(told) == 1 and "token" in told[0]  # said once, however often it happens


def test_protobuf_is_refused_with_the_reason_and_gzip_is_read(running):
    base, recording, told = running
    assert _post(base + "/v1/logs", b"\x0a\x00", {**JSON, "Content-Type": "application/x-protobuf"})[0] == 415
    assert "http/json" in told[-1]
    body = json.loads((FIXTURES / "codex-0.180.0.json").read_text())[0]
    packed = gzip.compress(json.dumps(body).encode())
    assert _post(base + "/v1/logs", packed, {**JSON, "Content-Encoding": "gzip"})[0] == 200
    assert _post(base + "/v1/logs", b"{not json", JSON)[0] == 400


def test_metrics_and_traces_are_accepted_and_dropped(running):
    base, recording, _ = running
    for path in ("/v1/metrics", "/v1/traces"):
        assert _post(base + path, b"anything", {**JSON, "Content-Type": "application/x-protobuf"})[0] == 200
    assert _post(base + "/v1/other", b"{}", JSON)[0] == 404
    assert recording.writer.seq == 0


def test_oversized_bodies_are_refused(running):
    base, recording, _ = running
    bomb = gzip.compress(b"[" + b" " * (MAX_BODY + 10) + b"]")
    assert _post(base + "/v1/logs", bomb, {**JSON, "Content-Encoding": "gzip"})[0] == 413
    assert recording.writer.seq == 0


def _claude_prompt(unix_ms: int, session: str = "s1") -> bytes:
    log = {
        "timeUnixNano": str(unix_ms * 1_000_000),
        "body": {"stringValue": "claude_code.user_prompt"},
        "attributes": [
            {"key": "session.id", "value": {"stringValue": session}},
            {"key": "prompt_length", "value": {"intValue": "5"}},
        ],
    }
    return json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": [log]}]}]}).encode()


def test_a_chunked_body_is_read(running):
    base, recording, _ = running
    body = _claude_prompt(now_ms())
    port = int(base.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        head = "POST /v1/logs HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nx-studyagent-token: tok\r\n"
        conn.sendall(head.encode() + b"Transfer-Encoding: chunked\r\n\r\n")
        for part in (body[:40], body[40:]):
            conn.sendall(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        conn.sendall(b"0\r\n\r\n")
        assert conn.recv(4096).startswith(b"HTTP/1.1 200")
    assert recording.writer.counts == {"agent_session_meta": 1, "agent_turn": 1}


def test_an_event_dated_in_the_future_is_not_written(running):
    base, recording, _ = running
    assert _post(base + "/v1/logs", _claude_prompt(4_102_444_800_000), JSON)[0] == 200  # 2100
    assert recording.writer.seq == 0 and recording.writer.outside == 2


def test_a_batch_that_could_not_be_saved_is_saved_whole_on_the_retry(running, monkeypatch):
    base, recording, told = running
    body = _claude_prompt(now_ms())

    def full(data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(recording.writer, "_append", full)
    assert _post(base + "/v1/logs", body, JSON)[0] == 503
    monkeypatch.undo()
    assert _post(base + "/v1/logs", body, JSON)[0] == 200  # the agent's retry, with its session's start again
    assert recording.writer.counts == {"agent_session_meta": 1, "agent_turn": 1} and "could not be saved" in told[0]


def test_it_listens_on_this_computer_only(tmp_path):
    writer = Writer(Target(tmp_path, "P01", "S01", "", "", 0), "metadata-only")
    with pytest.raises(ValueError, match="this computer only"):
        serve(Recording(writer, "metadata-only", None), _free_port(), host="0.0.0.0")  # noqa: S104 - the point


def test_agent_settings_follow_the_policy():
    quiet, loud = claude_env(4319, "t", "metadata-only"), claude_env(4319, "t", "full")
    assert quiet["OTEL_LOG_USER_PROMPTS"] == quiet["OTEL_LOG_TOOL_DETAILS"] == "0"
    assert loud["OTEL_LOG_USER_PROMPTS"] == loud["OTEL_LOG_ASSISTANT_RESPONSES"] == "1"
    assert quiet["OTEL_EXPORTER_OTLP_LOGS_PROTOCOL"] == "http/json"
    assert quiet["OTEL_EXPORTER_OTLP_LOGS_HEADERS"] == "x-studyagent-token=t"
    assert json.loads(lines("claude", 4319, "t", "metadata-only", "json"))["env"] == quiet
    options = codex_options(4319, "t", "metadata-only")
    assert options[options.index("otel.log_user_prompt=false") - 1] == "-c"
    tomllib = pytest.importorskip("tomllib")
    for value in options[1::2]:
        tomllib.loads(value.replace("otel.", "", 1))  # each override is valid TOML, as Codex reads it
    # The same settings as a config.toml table, for a lab computer set up once: equal to the overrides.
    table = tomllib.loads(lines("codex", 4319, "t", "metadata-only", "toml"))["otel"]
    overrides = {}
    for value in options[1::2]:
        overrides.update(tomllib.loads(value.replace("otel.", "", 1)))
    assert table == overrides
    assert table["exporter"]["otlp-http"]["headers"] == {"x-studyagent-token": "t"}
