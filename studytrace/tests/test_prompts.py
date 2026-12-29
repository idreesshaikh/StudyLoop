"""Each prompt beside its answer in one table, as many as the other tables count."""

import csv
import json

import pytest

from studytrace import prompts
from studytrace.agent_transcripts import SOURCE
from studytrace.ai_use import ai_use, prompts_sent
from studytrace.ide_plugins import _iso
from studytrace.recorders import agent_manifest, write_manifest

T0 = 1_800_000_000_000  # Unix ms
END = T0 + 600_000


@pytest.fixture
def session(tmp_path):
    folder = tmp_path / "recordings" / "P07" / "S01"
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(json.dumps({"created_unix_ms": T0, "ended_unix_ms": END}))
    plan = {"tasks": [{"id": "one", "title": "Write a letter"}]}
    study = {"participant": "P07", "session": "S01", "condition": "With AI", "taskId": "one", "plan": plan}
    (folder / "studygaze-study.json").write_text(json.dumps(study))
    return folder


def _browser(session, messages):
    (session / "browser").mkdir()
    rows = [
        {"k": "chat", "t": T0 + 1000 * at, "tabId": tab, "frameId": 0, "site": "chatgpt", "role": role, "text": text}
        | {"conversation": "/c/one", "chars": len(text)}
        | more
        for at, tab, role, text, more in messages
    ]
    (session / "browser" / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def _agent(session, turns, content="full"):
    (session / "agent").mkdir()
    rows = [
        {"v": 6, "ts": _iso(T0 + 1000 * at), "source": SOURCE, "sessionId": "P07-S01", "participantId": "P07"}
        | {"condition": "", "taskId": "", "seq": seq, "type": "agent_turn"}
        | {"payload": {"agent": "claude-code", "helper": False, "chars": 5, **payload}}
        for seq, (at, payload) in enumerate(turns)
    ]
    (session / "agent" / "transcripts.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    write_manifest(session / "agent", agent_manifest(session / "agent", content))


ASK, REPLY = {"kind": "prompt", "role": "participant"}, {"kind": "response", "role": "assistant"}


def test_each_prompt_stands_beside_what_was_answered_before_the_next(session):
    _browser(
        session,
        [
            (5, 1, "user", "An old question", {"messageId": "old", "initial": True}),
            (6, 1, "assistant", "An old answer", {"messageId": "old-a", "initial": True}),
            (10, 1, "user", "- shorter, please", {"messageId": "q1", "conversation": "/"}),
            (12, 1, "assistant", "Dear", {"messageId": "a1"}),
            (14, 2, "user", "In another tab", {"messageId": "q2", "conversation": "/c/two"}),
            (15, 1, "assistant", "Dear Ada, …", {"messageId": "a1", "revision": 1}),
            (20, 1, "user", "Thanks", {"messageId": "q3"}),
            (21, 1, "user", "Thanks!", {"messageId": "q3", "revision": 1}),
            (700, 1, "user", "After the recording", {"messageId": "late"}),
        ],
    )
    found = prompts.read(session, T0, END)
    assert [(row["prompt_number"], row["sent_s"], row["chat"], row["prompt"], row["answer"]) for row in found] == [
        (1, 10.0, "/c/one", "- shorter, please", "Dear Ada, …"),
        (2, 14.0, "/c/two", "In another tab", ""),
        (3, 20.0, "/c/one", "Thanks!", ""),
    ]
    assert len(found) == prompts_sent(ai_use(session, T0, END))
    assert found[0]["answer_looked_ms"] is None  # nothing was matched with the gaze

    (session / "derived").mkdir()
    (session / "derived" / "chat_answers.csv").write_text("answer,dwell_ms\na1,5400\n")
    assert [row["answer_looked_ms"] for row in prompts.read(session, T0, END)] == [5400, 0, 0]


def test_a_coding_agents_prompts_come_with_its_replies_and_model(session):
    _agent(
        session,
        [
            (10, {**ASK, "text": "Fix the test"}),
            (11, {**REPLY, "text": "I look at it.", "model": "claude-opus-5-6"}),
            (12, {"kind": "interrupt", "role": "participant"}),
            (13, {**REPLY, "text": "Done.", "model": "claude-opus-5-6"}),
            (20, {**ASK, "text": "x" * 40_000}),
        ],
    )
    first, second = prompts.read(session, T0, END)
    assert (first["ai"], first["model"], first["prompt"]) == ("Claude Code", "claude-opus-5-6", "Fix the test")
    assert first["answer"] == "I look at it.\n\nDone."
    assert len(second["prompt"]) < 32_767 and second["prompt"].endswith(" […]")


def test_a_log_kept_without_words_still_says_when(session):
    _agent(session, [(10, ASK), (11, REPLY)], "metadata-only")
    (row,) = prompts.read(session, T0, END)
    assert (row["sent_s"], row["prompt"], row["answer"]) == (10.0, "", "")


def test_the_table_names_who_and_leaves_out_columns_nothing_fills(session, tmp_path):
    root, out = tmp_path / "recordings", tmp_path / "prompts.csv"
    with pytest.raises(ValueError, match="no participant sent a prompt"):
        prompts.export(root, out)
    assert not out.exists()
    _browser(session, [(10, 1, "user", "=1+1 is what?", {}), (12, 1, "assistant", "Two.\n\nReally.", {"index": 1})])
    assert prompts.export(root, out) == (1, 1, [])
    (row,) = csv.DictReader(out.open(newline=""))
    assert (row["participant"], row["order"], row["condition"], row["task"]) == (
        "P07",
        "1",
        "With AI",
        "Write a letter",
    )
    assert row["prompt"] == " =1+1 is what?"  # a spreadsheet would take it for a formula
    assert row["answer"] == "Two.\n\nReally."
    assert "model" not in row and "answer_looked_ms" not in row
