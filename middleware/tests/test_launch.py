"""``studyloop``: one command, this computer only, and always the right folder."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import urllib.request

import pytest

from middleware import launch


@pytest.fixture
def web(tmp_path, monkeypatch):
    built = tmp_path / "web"
    built.mkdir()
    (built / "index.html").write_text("<title>StudyLoop</title>")
    monkeypatch.setenv("MIDDLEWARE_WEB", str(built))
    monkeypatch.setenv("MIDDLEWARE_LITERATURE", "0")
    monkeypatch.delenv("MIDDLEWARE_API_ONLY", raising=False)


@pytest.fixture
def start(web, tmp_path):
    """Run the command as a researcher does; stopped with Ctrl+C at the end."""
    running = []

    def go(*arguments):
        process = subprocess.Popen(
            [sys.executable, "-m", "middleware.launch", "--no-browser", *arguments],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        running.append(process)
        return process

    yield go
    for process in running:
        process.kill()
        process.communicate()


def _address(process) -> str:
    line = process.stdout.readline()
    if "is opening" in line:  # said after 3 s, on a computer with much to do
        line = process.stdout.readline()
    if "open at http://127.0.0.1:" not in line:
        process.kill()
        pytest.fail(line + process.communicate()[1])
    return line.split()[-1]


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as answer:
        return json.load(answer)


def test_settings_for_another_server_never_reach_this_one(tmp_path, monkeypatch):
    for name, value in {
        "DATABASE_URL": "postgresql://example.invalid/participant-data",
        "MIDDLEWARE_DB": "/elsewhere/participants.sqlite3",
        "MIDDLEWARE_DATA_DIR": "/elsewhere",
        "MIDDLEWARE_PROTOCOL": "/elsewhere/protocol.yaml",
        "MIDDLEWARE_AUTH": "token",
        "MIDDLEWARE_TOKEN": "synthetic-secret",
        "MIDDLEWARE_HOST": "0.0.0.0",  # noqa: S104
    }.items():
        monkeypatch.setenv(name, value)
    with launch._door(8000) as door:
        settings = launch._settings(tmp_path, door, library=False)
        assert settings.db_url == f"sqlite:///{tmp_path}/studies.sqlite3"
        assert settings.data_dir == tmp_path
        assert settings.protocol_path is None
        assert (settings.auth, settings.token) == ("none", None)
        assert (settings.host, settings.port) == ("127.0.0.1", door.getsockname()[1])


def test_a_port_in_use_is_passed_over():
    with launch._door(8000) as first, launch._door(first.getsockname()[1]) as second:
        assert second.getsockname()[1] > first.getsockname()[1]


def test_a_second_start_finds_the_first(start, tmp_path):
    folder = tmp_path / "My studies"
    url = _address(start("--folder", str(folder)))
    assert _get(f"{url}/studies") == []
    again = start("--folder", str(folder))
    assert "already open" in again.communicate(timeout=30)[0]
    assert again.returncode == 0
    # Another folder is another StudyLoop, on a port of its own.
    assert _address(start("--folder", str(tmp_path / "Other"))) != url


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such signal")
def test_studies_stay_and_a_closed_terminal_misleads_nobody(start, tmp_path):
    folder = tmp_path / "studies"
    first = start("--folder", str(folder))
    url = _address(first)
    request = urllib.request.Request(
        f"{url}/studies",
        data=b'{"name": "Kept"}',
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=10).close()
    first.send_signal(signal.SIGKILL)
    first.wait(10)
    # Something else has the port now.
    port = int(url.rsplit(":", 1)[1])
    example = _address(start("example", "--port", str(port)))
    assert example == url
    back = _address(start("--folder", str(folder), "--port", str(port)))
    assert back != url
    assert [study["name"] for study in _get(f"{back}/studies")] == ["Kept"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such signal")
def test_the_example_is_gone_when_it_stops(start, tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    process = start("example")
    url = _address(process)
    (study,) = _get(f"{url}/studies")
    assert "synthetic" in study["name"]
    assert "simulated" in process.stdout.readline()
    assert list(tmp_path.glob("studyloop-example-*"))
    process.send_signal(signal.SIGINT)
    assert process.wait(20) == 0
    assert process.stderr.read() == ""
    assert not list(tmp_path.glob("studyloop-example-*"))


def test_a_folder_that_cannot_be_used_is_said(web, tmp_path, capsys):
    (tmp_path / "a-file").write_text("")
    assert launch.main(["--folder", str(tmp_path / "a-file" / "in-it")]) == 1
    assert "can’t be used" in capsys.readouterr().err
