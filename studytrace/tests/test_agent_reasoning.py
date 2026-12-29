"""What the check says about the coding agents: nothing found, or replies against the condition's reasoning setting."""

import json
from pathlib import Path

import pytest

from studytrace.agent_transcripts import NOTHING, SOURCE, agent_warnings


def _session(tmp_path: Path, reasoning: str, replies=()) -> Path:
    session = tmp_path / "P01" / "S01"
    (session / "agent").mkdir(parents=True)
    (session / "metadata.json").write_text('{"created_unix_ms": 0, "ended_unix_ms": 9000, "agents_enabled": true}')
    plan = {"agents": {"guided": {"channel": "terminal", "reasoning": reasoning}}}
    (session / "studygaze-study.json").write_text(json.dumps({"condition": "guided", "plan": plan}))
    ids = {"v": 6, "source": SOURCE, "participantId": "P01", "sessionId": "P01-S01", "type": "agent_turn"}
    rows = [
        {**ids, "seq": i, "ts": f"1970-01-01T00:00:0{i}.000Z"}
        | {"payload": {"agent": "claude-code", "kind": "response", "thinking": seen, "helper": helper}}
        for i, (seen, helper) in enumerate(replies)
    ]
    (session / "agent" / "transcripts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return session


@pytest.mark.parametrize(
    ("reasoning", "replies", "said"),
    [
        ("off", [("absent", False)], []),
        ("off", [("absent", False), ("present", True)], []),  # a helper's reply isn't the participant's
        ("off", [("absent", False), ("present", False)], ["without reasoning, but the agent reasoned before 1 of 2"]),
        ("on", [("present", False), ("absent", False)], []),
        ("on", [("absent", False)], ["with reasoning, but the agent's log shows none"]),
        ("default", [("present", False)], []),
    ],
)
def test_replies_against_the_condition_are_said(tmp_path, reasoning, replies, said):
    found = agent_warnings(_session(tmp_path, reasoning, replies))
    assert len(found) == len(said) and all(part in text for part, text in zip(said, found, strict=True))


def test_an_import_without_a_conversation_is_one_sentence(tmp_path):
    assert agent_warnings(_session(tmp_path, "off")) == [NOTHING]


@pytest.mark.parametrize("study", ["{", "[]", "{}", '{"condition": "guided", "plan": {"agents": "no"}}'])
def test_a_study_without_the_setting_is_not_checked(tmp_path, study):
    session = _session(tmp_path, "off", [("present", False)])
    (session / "studygaze-study.json").write_text(study)
    assert agent_warnings(session) == []


def test_a_session_without_agents_says_nothing(tmp_path):
    (tmp_path / "metadata.json").write_text('{"created_unix_ms": 0}')
    assert agent_warnings(tmp_path) == []
