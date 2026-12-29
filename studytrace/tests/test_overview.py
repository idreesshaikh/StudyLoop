"""The session overview: apps in front, gaze seen and activity over time, read without changing the session."""

import json

import h5py
import numpy as np
import pytest

from studytrace import overview
from studytrace.ide_plugins import _iso

T0 = 1_800_000_000_000  # Unix ms


@pytest.fixture
def session(tmp_path):
    s = tmp_path / "P07" / "S01"
    for folder in ("gaze", "browser", "derived"):
        (s / folder).mkdir(parents=True)
    (s / "metadata.json").write_text(json.dumps({"created_unix_ms": T0, "ended_unix_ms": T0 + 100_000}))
    t = np.arange(0, 100, 0.1)  # ten samples a second; the eyes are lost while the terminal is in front
    seen = (t < 40) | (t >= 60)
    with h5py.File(s / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = (t * 1e6).astype(np.int64)
        for side in ("left", "right"):
            f[f"{side}_gaze_point_on_display_area_x"] = np.full(len(t), 0.5)
            f[f"{side}_gaze_point_on_display_area_y"] = np.full(len(t), 0.5)
            f[f"{side}_gaze_point_valid"] = seen
    (s / "gaze" / "recording_meta.json").write_text(
        json.dumps({"clock_start": {"wall_ns": T0 * 1_000_000, "device_us": 0, "uncertainty_ns": 0}})
    )
    apps = [(0, "Editor"), (25, "Editor"), (40, "Terminal"), (60, "Editor")]  # nothing proves the last 10 s
    (s / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": T0 + 1000 * at, "app_name": app, "bundle_id": app}) + "\n" for at, app in apps)
    )
    chats = [(5, "user", {}), (6, "assistant", {}), (7, "user", {"initial": True}), (8, "user", {"revision": 1})]
    (s / "browser" / "events.jsonl").write_text(
        "".join(
            json.dumps({"k": "chat", "t": T0 + 1000 * at, "role": role, "text": "a private question", **more}) + "\n"
            for at, role, more in chats
        )
    )
    rows = [
        (30, "ide", "typing", ""),
        (31, "vscode", "edit_burst", ""),
        (32, "ide", "caret", ""),
        (500, "ide", "typing", ""),
    ]
    with (s / "derived" / "timeline.csv").open("w", newline="") as f:
        writer = overview.csv.writer(f)
        writer.writerow(["unix_ms", "source", "kind", "detail", "time_basis"])
        writer.writerows((T0 + 1000 * at, source, kind, detail, "wall_clock") for at, source, kind, detail in rows)
    (s / "agent").mkdir()
    turns = [
        (70, "agent_turn", {"kind": "prompt", "role": "participant"}),
        (71, "agent_turn", {"kind": "response", "role": "assistant"}),
        (72, "tool_call", {"kind": "tool_call", "role": "assistant"}),
    ]
    ids = {"v": 6, "source": "studytrace-agent-transcript", "participantId": "P07", "sessionId": "P07-S01"}
    (s / "agent" / "transcripts.jsonl").write_text(
        "".join(
            json.dumps(
                {**ids, "seq": i, "ts": _iso(T0 + 1000 * at), "type": kind, "payload": {**turn, "text": "private too"}}
            )
            + "\n"
            for i, (at, kind, turn) in enumerate(turns)
        )
    )
    return s


def test_overview_places_apps_gaze_and_activity_on_one_clock(session):
    result = overview.overview(session)
    assert (result["durationMs"], result["stepMs"], len(result["gaze"])) == (100_000, 1000, 100)
    assert [(app["name"], app["ms"], app["lossPct"]) for app in result["apps"]] == [
        ("Editor", 70_000, 0.0),
        ("Terminal", 20_000, 100.0),
    ]
    assert result["apps"][0]["spans"] == [[0, 40_000], [60_000, 90_000]]  # a reading older than 30 s proves nothing
    assert set(result["gaze"][:40]) == {1.0} and set(result["gaze"][41:59]) == {0.0}
    assert [i for i, n in enumerate(result["typing"]) if n] == [30, 31]
    assert (result["prompts"], result["tools"]) == ([5000, 70_000], [72_000])
    assert [(tool["tool"], tool["prompts"]) for tool in result["ai"]["used"]] == [
        ("AI chat page", 1),
        ("Coding agent", 1),
    ]
    assert result["ai"]["watched"] == ["browser", "agents"]


def test_time_on_an_empty_desktop_belongs_to_no_app():
    rows = [{"unix_ms": at, "app_name": app} for at, app in ((0, "Editor"), (1000, ""), (3000, "Editor"))]
    assert overview._apps(rows, 0, 4000, 30_000) == {"Editor": [[0, 1000], [3000, 4000]]}


def test_the_minutes_with_an_ai_are_those_with_its_page_in_front(session):
    apps = [(0, "com.apple.dt.Xcode"), (20, "com.google.Chrome"), (50, "com.apple.Terminal"), (70, "com.google.Chrome")]
    (session / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": T0 + 1000 * at, "app_name": app, "bundle_id": app}) + "\n" for at, app in apps)
    )
    page = {"k": "layout", "frameId": 0, "win": [0, 0, 900, 800], "view": [900, 700], "boxes": []}

    def shown(tab, since, until, **more):  # a page reports its place every 10 s while it is shown
        rows = [{**page, "t": T0 + 1000 * at, "tabId": tab, **more} for at in range(since, until, 10)]
        return [*rows, {"k": "hidden", "t": T0 + 1000 * until, "tabId": tab, "frameId": 0}]

    chats = [*shown(1, 10, 40), *shown(2, 30, 60)]  # two chats side by side, from 10 to 60 s
    guide = shown(3, 70, 100, doc="a.1")
    events = session / "browser" / "events.jsonl"
    events.write_text("".join(json.dumps(row) + "\n" for row in [*chats, *guide]))
    meta = json.loads((session / "metadata.json").read_text())
    assert overview.ai_minutes(session, meta, T0, T0 + 100_000) == 0.5  # Chrome was in front from 20 to 50 s
    events.write_text("".join(json.dumps(row) + "\n" for row in guide))
    assert overview.ai_minutes(session, meta, T0, T0 + 100_000) == 0
    events.unlink()
    assert overview.ai_minutes(session, meta, T0, T0 + 100_000) is None  # nobody was looking


def test_overview_has_the_trials(session):
    assert overview.overview(session)["trials"] == []
    rows = [(5, "cat"), (6, "dog"), (8, "cat"), (9, "")]
    (session / "trials.csv").write_text("".join(f"{T0 + 1000 * at},{name}\n" for at, name in rows))
    assert overview.overview(session)["trials"] == [
        {"name": "cat", "spans": [[5000, 6000], [8000, 9000]]},
        {"name": "dog", "spans": [[6000, 8000]]},
    ]
    (session / "trials.csv").write_text(f"{T0},cat\nlater,dog\n")
    assert overview.overview(session)["trials"] == []


def test_overview_holds_no_text_and_changes_nothing(session):
    before = {path: path.read_bytes() for path in session.rglob("*") if path.is_file()}
    assert "private" not in json.dumps(overview.overview(session))
    assert {path: path.read_bytes() for path in session.rglob("*") if path.is_file()} == before


def test_overview_uses_the_replays_measured_video_start(session):
    assert overview.overview(session)["video"] == {"startMs": 0, "measured": False}
    marker = {"video_s": 1.5, "unix_ms": T0 + 2500}
    (session / "derived" / "replay_report.json").write_text(json.dumps({"markers": {"start": marker}}))
    assert overview.overview(session)["video"] == {"startMs": 1000, "measured": True}


def test_a_long_session_keeps_whole_second_steps(session):
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": T0, "ended_unix_ms": T0 + 3_600_500}))
    result = overview.overview(session)
    assert (result["stepMs"], len(result["gaze"])) == (7000, 515)
    assert result["gaze"][-1] is None  # no samples there, which is not the same as no eyes


def test_a_screen_only_or_open_session(session):
    (session / "gaze" / "gaze.h5").unlink()
    result = overview.overview(session)
    assert result["gaze"] == [] and result["apps"][0]["lossPct"] is None
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": T0}))
    assert overview.overview(session) is None


def test_command_prints_json(session, capsys, monkeypatch):
    monkeypatch.setattr("sys.argv", ["studytrace", "P07", "S01", "--root", str(session.parents[1])])
    assert overview.main() == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["durationMs"] == 100_000
    assert "The screen video is missing" in printed["problems"]  # what the audit finds comes with it
