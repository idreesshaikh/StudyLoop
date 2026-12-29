"""ActivityWatch import: its REST API's buckets and events become a recorder folder the rest of StudyTrace reads."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from studytrace import activitywatch, recorders
from studytrace.cli import main
from studytrace.plugins import plugin_rows, plugin_warnings
from studytrace.session import _import_activitywatch
from studytrace.studyloop_export import export

START, END = 1_000_000, 2_800_000  # 00:16:40 to 00:46:40 UTC on 1 January 1970
HOME = str(Path.home())


def _bucket(kind, client, hostname="lab-mac"):
    return {"id": f"{client}_host", "created": "2026-12-01T09:00:00", "name": None, "type": kind, "client": client,
            "hostname": hostname}  # fmt: skip


BUCKETS = {
    "aw-watcher-window_host": _bucket("currentwindow", "aw-watcher-window"),
    "aw-watcher-afk_host": _bucket("afkstatus", "aw-watcher-afk"),
    "aw-watcher-web-chrome_host": _bucket("web.tab.current", "aw-watcher-web-chrome", "unknown"),
    "aw-watcher-vim_host": _bucket("app.editor.activity", "aw-watcher-vim"),
    "aw-android-test": _bucket("currentwindow", "aw-android", "phone"),  # synced from another device: left out
}
EVENTS = {  # newest first, as the API returns them
    "aw-watcher-window_host": [
        {"id": 3, "timestamp": "1970-01-01T00:40:00.000000+00:00", "duration": 3600.0,
         "data": {"app": "Google Chrome", "title": "Pull request 12 · alice/secret-project"}},
        {"id": 2, "timestamp": "1970-01-01T00:20:00Z", "duration": 60.5,
         "data": {"app": "Terminal", "title": "alice@lab: ~/task"}},
        {"id": 1, "timestamp": "1970-01-01T00:15:00+00:00", "duration": 120.0, "data": {"app": "Finder", "title": ""}},
        {"id": 0, "timestamp": "1970-01-01T00:10:00+00:00", "duration": 30.0, "data": {"app": "Mail", "title": "x"}},
    ],
    "aw-watcher-afk_host": [{"id": 9, "timestamp": "1970-01-01T00:30:00.123456789+00:00", "duration": 0,
                             "data": {"status": "afk"}}],
    "aw-watcher-web-chrome_host": [
        {"id": 5, "timestamp": "1970-01-01T00:41:00+00:00", "duration": 12.0,
         "data": {"url": "https://github.com/alice/secret-project/pull/12?token=abc", "title": "PR 12",
                  "audible": False, "incognito": False}},
        {"id": 4, "timestamp": "not a time", "duration": 1.0, "data": {}},
    ],
    "aw-watcher-vim_host": [
        {"id": 7, "timestamp": "1970-01-01T00:25:00+00:00", "duration": 5.0,
         "data": {"file": f"{HOME}/task/src/Main.java", "project": f"{HOME}/task", "language": "java"}},
    ],
    "aw-android-test": [{"id": 8, "timestamp": "1970-01-01T00:26:00+00:00", "duration": 5.0, "data": {"app": "Phone"}}],
}  # fmt: skip


class _Server(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - the http.server name
        path = urlsplit(self.path)
        if path.path == "/api/0/buckets/":
            body = BUCKETS
        elif path.path == "/api/0/info":
            body = {"hostname": "lab-mac", "version": "v0.13.2"}
        elif "broken" in path.path:
            self.send_error(500)
            return
        else:
            name = unquote(path.path.removeprefix("/api/0/buckets/").removesuffix("/events"))
            query = parse_qs(path.query)
            assert query["start"] == ["1970-01-01T00:16:40.000Z"] and query["limit"] == ["-1"]
            body = EVENTS[name]
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _session(tmp_path):
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    meta = {"participant": "P01", "session": "S01", "created_unix_ms": START, "ended_unix_ms": END}
    (session / "metadata.json").write_text(json.dumps(meta))
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "assisted", "taskId": "t1"}))
    return session


def _saved(session):
    lines = (session / "activitywatch" / "events.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_every_watcher_becomes_one_checked_recorder_folder(tmp_path, server):
    session = _session(tmp_path)
    count, watchers, problems = activitywatch.import_session(session, server)
    assert count == 6  # Mail ended before the session, and the phone's bucket is another device's
    assert problems == ["1 event could not be read and was left out"]
    assert watchers == ["aw-watcher-afk", "aw-watcher-vim", "aw-watcher-web-chrome", "aw-watcher-window"]
    manifest = recorders.read_manifest(session / "activitywatch")
    assert manifest["content"] == "metadata-only" and len(manifest["captures"]) == 5
    events = _saved(session)
    assert [(e["ts"], e["type"]) for e in events] == [
        ("1970-01-01T00:16:40.000Z", "currentwindow"),  # Finder began before the session: cut to its start
        ("1970-01-01T00:20:00.000Z", "currentwindow"),
        ("1970-01-01T00:25:00.000Z", "app_editor_activity"),
        ("1970-01-01T00:30:00.123Z", "afkstatus"),  # a time with nine fraction digits
        ("1970-01-01T00:40:00.000Z", "currentwindow"),
        ("1970-01-01T00:41:00.000Z", "web_tab_current"),
    ]
    assert [e["seq"] for e in events] == list(range(6))
    assert events[0]["payload"] == {"app": "Finder", "watcher": "aw-watcher-window", "seconds": 20.0}
    assert events[-2]["payload"]["seconds"] == 400.0  # cut at the session's end
    assert {e["participantId"] for e in events} == {"P01"} and {e["taskId"] for e in events} == {"t1"}
    problems = [p for _, p in recorders.events(session, session / "activitywatch", manifest, START, END) if p]
    assert problems == []


def test_metadata_only_keeps_no_titles_addresses_or_paths(tmp_path, server):
    session = _session(tmp_path)
    activitywatch.import_session(session, server)
    text = (session / "activitywatch" / "events.jsonl").read_text()
    for private in ("secret-project", "alice", "Main.java", "token", HOME):
        assert private not in text
    web = next(e for e in _saved(session) if e["type"] == "web_tab_current")
    assert web["payload"] == {"site": "github.com", "audible": False, "incognito": False, "watcher": "aw-watcher-web-chrome",
                              "seconds": 12.0}  # fmt: skip


def test_redacted_and_full_keep_text_without_the_home_folder(tmp_path, server):
    session = _session(tmp_path)
    activitywatch.import_session(session, server, "full")
    editor = next(e for e in _saved(session) if e["type"] == "app_editor_activity")["payload"]
    assert editor["file"] == "src/Main.java" and editor["project"] == "~/task" and editor["language"] == "java"
    assert HOME not in (session / "activitywatch" / "events.jsonl").read_text()
    activitywatch.import_session(session, server, "redacted")  # a rerun replaces the import
    window = [e for e in _saved(session) if e["type"] == "currentwindow"][-1]["payload"]
    assert window["title"] != "Pull request 12 · alice/secret-project" and "secret" not in window["title"]
    assert recorders.read_manifest(session / "activitywatch")["content"] == "redacted"


def test_the_events_reach_the_timeline_and_the_export(tmp_path, server):
    session = _session(tmp_path)
    activitywatch.import_session(session, server)
    rows = [row for row in plugin_rows(session, START, END) if row[1] == "activitywatch"]
    assert len(rows) == 6 and plugin_warnings(session) == []
    exported = [r for r in export(tmp_path)[0]["rows"] if r["source"] == "activitywatch"]
    assert len(exported) == 6 and exported[0]["payload"]["app"] == "Finder"


def test_nothing_is_written_when_activitywatch_has_nothing_or_does_not_answer(tmp_path, server, monkeypatch):
    session = _session(tmp_path)
    with pytest.raises(ValueError, match="Is it running"):
        activitywatch.import_session(session, "http://127.0.0.1:9")
    monkeypatch.setattr(activitywatch, "fetch", lambda *args: ([(BUCKETS["aw-watcher-afk_host"], [])], []))
    with pytest.raises(ValueError, match="no events"):
        activitywatch.import_session(session, server)
    assert not (session / "activitywatch").exists()


def test_a_folder_it_did_not_write_is_left_alone(tmp_path, server):
    session = _session(tmp_path)
    (session / "activitywatch").mkdir()
    (session / "activitywatch" / "notes.txt").write_text("mine")
    with pytest.raises(ValueError, match="move it first"):
        activitywatch.import_session(session, server)
    assert (session / "activitywatch" / "notes.txt").read_text() == "mine"


def test_stop_imports_when_switched_on_and_says_what_failed(tmp_path, monkeypatch):
    session = _session(tmp_path)
    (session / "session.json").write_text("{}")  # stop removes it last
    warnings = []
    _import_activitywatch(session, {"capture": {"activitywatch": ""}}, warnings)
    assert warnings == []
    monkeypatch.setattr(activitywatch, "fetch", lambda *args: (_ for _ in ()).throw(ValueError("refused")))
    _import_activitywatch(session, {"capture": {"activitywatch": "metadata-only"}}, warnings)
    assert warnings == [
        "ActivityWatch could not be imported (refused); run `studytrace activitywatch P01 S01` once it answers"
    ]
    monkeypatch.setattr(
        activitywatch, "fetch", lambda *args: ([(BUCKETS["aw-watcher-afk_host"], EVENTS["aw-watcher-afk_host"])], [])
    )
    _import_activitywatch(session, {"capture": {"activitywatch": "metadata-only"}}, warnings)
    assert len(warnings) == 1 and len(_saved(session)) == 1


def test_the_command_imports_and_rebuilds_the_timeline(tmp_path, server, capsys):
    session = _session(tmp_path)
    code = main(["activitywatch", "P01", "S01", "--root", str(tmp_path), "--url", server])
    out = capsys.readouterr().out
    assert "6 ActivityWatch events from aw-watcher-afk, aw-watcher-vim" in out
    assert "WARNING: ActivityWatch: 1 event could not be read" in out and code == 2
    assert (session / "derived" / "timeline.csv").is_file()


def test_a_failing_bucket_or_an_odd_event_costs_only_itself(tmp_path, server, monkeypatch):
    session = _session(tmp_path)
    monkeypatch.setitem(BUCKETS, "broken", _bucket("currentwindow", "aw-watcher-broken"))
    odd = [
        {"timestamp": "1970-01-01T00:21:00Z", "duration": 1.0, "data": {"url": "http://[broken"}},
        {
            "timestamp": "1970-01-01T00:22:00Z",
            "duration": 1.0,
            "data": {"app": "A\udc80", "title": f"x - {HOME}/thesis"},
        },
        {
            "timestamp": "1970-01-01T00:23:00Z",
            "duration": 1.0,
            "data": {"app": f"{HOME}/bin/tool", "url": f"file://{HOME}/a.html"},
        },
    ]
    monkeypatch.setitem(EVENTS, "aw-watcher-window_host", EVENTS["aw-watcher-window_host"] + odd)
    count, _, problems = activitywatch.import_session(session, server, "full")
    assert count == 8 and problems[0].startswith("bucket broken could not be read (ActivityWatch answered")
    assert problems[1] == "2 events could not be read and were left out"
    assert HOME not in (session / "activitywatch" / "events.jsonl").read_text()
    apps = [e["payload"].get("app") for e in _saved(session)]
    assert "A?" in apps and "~/bin/tool" in apps


def test_an_import_cut_short_does_not_block_the_next(tmp_path, server):
    session = _session(tmp_path)
    (session / "activitywatch").mkdir()
    (session / "activitywatch" / ".events.jsonl.tmp").write_text("half")
    assert activitywatch.import_session(session, server)[0] == 6


def test_names_mask_secrets_in_metadata_only_mode():
    payload = activitywatch._payload({"app": "sk-ant-api03-1234567890abcdefghij"}, "metadata-only")
    assert "[redacted secret]" in payload["app"]


def test_manifest_notes_truncated_watcher_types():
    used = [(f"type_{i}", f"watcher_{i}") for i in range(15)]
    manifest = activitywatch.manifest(used, "metadata-only")
    assert len(manifest["captures"]) == 12
    assert "5 more watcher types" in manifest["captures"][-2]


def test_host_info_failure_fails_closed_before_writing(tmp_path, monkeypatch):
    def no_host_info(url, deadline):
        if url.endswith("/info"):
            raise ValueError("info unavailable")
        return BUCKETS

    monkeypatch.setattr(activitywatch, "_get", no_host_info)
    session = _session(tmp_path)
    with pytest.raises(ValueError, match="hostname"):
        activitywatch.import_session(session, "http://activitywatch.invalid")
    assert not (session / "activitywatch").exists()
