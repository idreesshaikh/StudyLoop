"""Which AI a session used: one count per prompt however many recorders saw it, and an honest account of who looked."""

import json

import pytest

from studytrace.ai_use import ai_use
from studytrace.ide_plugins import _iso
from studytrace.recorders import agent_manifest, write_manifest

T0 = 1_800_000_000_000  # Unix ms
END = T0 + 600_000


@pytest.fixture
def session(tmp_path):
    folder = tmp_path / "P07" / "S01"
    folder.mkdir(parents=True)
    return folder


def _write(folder, file, source, events):
    folder.mkdir(exist_ok=True)
    rows = [
        {"v": 6, "ts": _iso(T0 + 1000 * at), "source": source, "sessionId": "P07-S01", "participantId": "P07"}
        | {"condition": "", "taskId": "", "seq": seq, "type": kind, "payload": payload}
        for seq, (at, kind, payload) in enumerate(events)
    ]
    (folder / file).write_text("".join(json.dumps(row) + "\n" for row in rows))


def _log(session, prompts=(10, 20), version="2.1.358", model="claude-opus-5-6"):
    agent = {"agent": "claude-code", "helper": False}
    events = [(prompts[0], "agent_session_meta", {**agent, "kind": "session", "role": "agent", "version": version})]
    for at in prompts:
        events.append(
            (at, "agent_turn", {**agent, "kind": "prompt", "role": "participant", "chars": 9, "text": "secret"})
        )
        reply = {**agent, "kind": "response", "role": "assistant", "chars": 9, "model": model}
        events.append((at + 1, "agent_turn", reply))
    events.append((prompts[-1] + 2, "tool_call", {**agent, "kind": "tool_call", "role": "assistant", "tool": "Edit"}))
    events.append((prompts[-1] + 3, "agent_turn", {**agent, "kind": "interrupt", "role": "participant"}))
    _write(session / "agent", "transcripts.jsonl", "studytrace-agent-transcript", events)
    write_manifest(session / "agent", agent_manifest(session / "agent", "metadata-only"))


def _telemetry(session, prompts, agent="claude-code", version="2.1.358", model="claude-opus-5-6"):
    folder = session / "studyagent-live"
    folder.mkdir()
    manifest = {"contract": 1, "recorder": "studyagent-live", "title": "StudyAgent", "version": "0.1.0"}
    write_manifest(
        folder, {**manifest, "captures": ["Prompts."], "content": "metadata-only", "events": ["events.jsonl"]}
    )
    events = [(prompts[0], "agent_session_meta", {"agent": agent, "kind": "session", "version": version})]
    for at in prompts:
        events.append((at, "agent_turn", {"agent": agent, "kind": "prompt", "role": "participant"}))
        events.append((at + 1, "agent_turn", {"agent": agent, "kind": "response", "role": "assistant", "model": model}))
    _write(folder, "events.jsonl", "studyagent-live", events)


def test_a_prompt_two_recorders_saw_counts_once(session):
    _log(session)
    _telemetry(session, (10, 20))
    result = ai_use(session, T0, END)
    assert result["used"] == [
        {"tool": "Claude Code", "models": ["claude-opus-5-6"], "versions": ["2.1.358"], "prompts": 2, "tools": 1}
    ]
    assert result["prompts"] == [T0 + 10_000, T0 + 20_000]  # the log's own send times
    assert "secret" not in json.dumps(result)


def test_live_telemetry_alone_is_seen(session):
    _telemetry(session, (10,), agent="gemini-cli", version="0.9.1", model="gemini-3-pro")
    used = ai_use(session, T0, END)["used"]
    assert [(tool["tool"], tool["versions"], tool["models"], tool["prompts"]) for tool in used] == [
        ("Gemini CLI", ["0.9.1"], ["gemini-3-pro"], 1)
    ]


def test_the_two_agents_of_one_session_stay_apart(session):
    _log(session, prompts=(10,))
    _telemetry(session, (50, 60), agent="codex", version="0.180.0", model="gpt-5-codex")
    used = ai_use(session, T0, END)["used"]
    assert [(tool["tool"], tool["prompts"]) for tool in used] == [("Codex", 2), ("Claude Code", 1)]


def test_a_model_name_the_client_made_up_is_not_a_model(session):
    _log(session, model="<synthetic>")
    assert ai_use(session, T0, END)["used"][0]["models"] == []


def test_chat_pages_and_accepted_suggestions(session):
    (session / "browser").mkdir()
    chats = [(5, "user", {}), (6, "assistant", {}), (7, "user", {"initial": True}), (8, "user", {"revision": 1})]
    (session / "browser" / "events.jsonl").write_text(
        "".join(
            json.dumps({"k": "chat", "site": "claude", "t": T0 + 1000 * at, "role": role, **more}) + "\n"
            for at, role, more in chats
        )
    )
    actions = [(30, "accepted"), (31, "dismissed"), (900, "accepted")]
    _write(session / "vscode", "events.jsonl", "studycode", [(at, "ai_suggestion", {"action": a}) for at, a in actions])
    result = ai_use(session, T0, END)
    assert result["used"] == [{"tool": "claude.ai", "models": [], "versions": [], "prompts": 1, "tools": 0}]
    assert result["accepted"] == [T0 + 30_000]
    assert result["watched"] == ["browser", "suggestions"]
