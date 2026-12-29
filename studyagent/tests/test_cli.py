"""`studyagent record --follow` as a researcher runs it, next to a session that starts, records and stops."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from studyagent.folder import EVENTS, RECORDER
from studyagent.otlp import now_ms

SRC = Path(__file__).resolve().parents[1] / "src"


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _write(path: Path, data: dict) -> None:  # as StudyTrace does: never a half-written file
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def _until(check, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
            return response.status == 200
    except OSError:
        return False


def _prompt(port: int, ms: int) -> None:
    body = {
        "resourceLogs": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": str(ms * 1_000_000),
                                "body": {"stringValue": "claude_code.user_prompt"},
                                "attributes": [
                                    {"key": "session.id", "value": {"stringValue": "s1"}},
                                    {"key": "prompt_length", "value": {"intValue": "12"}},
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/logs",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "x-studyagent-token": "t0k"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200


def test_follow_records_only_while_the_session_runs(tmp_path):
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    port = _port()
    command = [sys.executable, "-m", "studyagent", "record", "--follow", str(session), "--port", str(port)]
    command += ["--copilot-file", str(tmp_path / "copilot.jsonl")]  # never the researcher's own file
    process = subprocess.Popen(
        [*command, "--token", "t0k"],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(1)
        assert process.poll() is None  # no session yet: it waits
        start = now_ms()
        _write(session / "metadata.json", {"created_unix_ms": start})
        state = {"participant": "P01", "session": "S01", "start_unix_ms": start, "startup_in_progress": True}
        _write(session / "session.json", state)
        time.sleep(1)
        assert not (session / RECORDER).exists() and not _healthy(port)  # still starting
        _write(session / "session.json", {**state, "startup_in_progress": False})
        _until(lambda: _healthy(port))
        _prompt(port, now_ms())
        _until(lambda: (session / RECORDER / EVENTS).exists())
        _write(session / "session.json", {**state, "startup_in_progress": False, "end_flash_attempted": True})
        ended = now_ms()
        _write(session / "metadata.json", {"created_unix_ms": start, "ended_unix_ms": ended})
        _prompt(port, ended + 50)  # after the host's end: not kept, however late the recorder notices
        _, err = process.communicate(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
    assert process.returncode == 0, err
    assert "The session stopped." in err and "1 outside the session time" in err
    rows = [json.loads(x) for x in (session / RECORDER / EVENTS).read_text().splitlines()]
    assert [(r["seq"], r["type"], r["sessionId"]) for r in rows] == [
        (0, "agent_session_meta", "P01-S01"),
        (1, "agent_turn", "P01-S01"),
    ]


def test_record_refuses_a_session_that_has_stopped(tmp_path):
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    _write(session / "metadata.json", {"created_unix_ms": 1, "ended_unix_ms": 2})
    _write(session / "session.json", {"participant": "P01", "session": "S01", "end_flash_attempted": True})
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "studyagent",
            "record",
            "--follow",
            str(session),
            "--port",
            str(_port()),
            "--copilot-file",
            str(tmp_path / "copilot.jsonl"),
        ],  # fmt: skip
        env={**os.environ, "PYTHONPATH": str(SRC)},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 2 and "already stopped" in result.stderr
    assert not (session / RECORDER).exists()
