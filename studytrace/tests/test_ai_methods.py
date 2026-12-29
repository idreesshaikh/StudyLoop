"""The AI part of the methods draft: tools with exact versions, a model that changed, and rules that were broken."""

import json
import re

import pytest

from studytrace import methods_report
from studytrace.ai_methods import record, section
from studytrace.ide_plugins import _iso
from studytrace.recorders import agent_manifest, write_manifest

DAY = 86_400_000
T0 = 1_796_731_200_000  # 8 December 2026, 12:00 UTC: the same day in every time zone tests run in
PLAN = {
    "agents": {"with AI": {"model": "claude-opus-5-6"}},
    "aiAccess": {
        "deviationStrategy": "per-protocol",
        "conditions": {"with AI": {"aiAllowed": True}, "without AI": {"aiAllowed": False}},
    },
}


@pytest.fixture
def add(tmp_path):
    def session(participant, condition, prompts=0, model="claude-opus-5-6", day=0, watched=True, plan=PLAN):
        folder = tmp_path / participant / "S01"
        folder.mkdir(parents=True)
        start = T0 + day * DAY
        meta = {"created_unix_ms": start, "ended_unix_ms": start + 600_000, "capture": {"gaze": "none"}}
        (folder / "metadata.json").write_text(json.dumps(meta))
        study = {"participant": participant, "session": "S01", "studyId": "s", "condition": condition, "plan": plan}
        (folder / "studygaze-study.json").write_text(json.dumps(study))
        if watched:
            agent = {"agent": "claude-code", "helper": False}
            turns = (
                [("agent_session_meta", {"kind": "session", "role": "agent", "version": "2.1.358"})] if prompts else []
            )
            for _ in range(prompts):
                turns.append(("agent_turn", {"kind": "prompt", "role": "participant"}))
                turns.append(("agent_turn", {"kind": "response", "role": "assistant", "model": model}))
            ids = {"v": 6, "source": "studytrace-agent-transcript", "participantId": participant}
            ids["sessionId"] = f"{participant}-S01"
            (folder / "agent").mkdir()
            (folder / "agent" / "transcripts.jsonl").write_text(
                "".join(
                    json.dumps({**ids, "seq": i, "ts": _iso(start + i), "type": kind, "payload": {**agent, **payload}})
                    + "\n"
                    for i, (kind, payload) in enumerate(turns)
                )
            )
            write_manifest(folder / "agent", agent_manifest(folder / "agent", "metadata-only"))
        return folder

    return session


def _text(tmp_path):
    return "\n".join(section(methods_report.collect_all(tmp_path)))


def test_names_the_tool_its_version_model_and_dates(add, tmp_path):
    add("P01", "with AI", prompts=2)
    add("P02", "with AI", prompts=3, day=4)
    text = _text(tmp_path)
    assert "- **Claude Code 2.1.358**: 2 sessions, 5 prompts. Model: claude-opus-5-6." in text
    assert "from 8 December 2026 to 12 December 2026" in text


def test_a_model_that_changed_during_the_study_is_pointed_out(add, tmp_path):
    add("P01", "with AI", prompts=2)
    add("P02", "with AI", prompts=3, model="claude-sonnet-5-6", day=4)
    text = _text(tmp_path)
    assert (
        "2 models answered: claude-opus-5-6 (1 session, on 8 December 2026) and claude-sonnet-5-6 (1 session, on"
        in text
    )


def test_broken_rules_are_counted_in_both_directions(add, tmp_path):
    add("P01", "with AI", prompts=1)
    add("P02", "with AI")
    add("P03", "without AI", prompts=1)
    add("P04", "without AI")
    add("P05", "without AI", watched=False)
    text = _text(tmp_path)
    assert "In the 3 sessions where AI was not allowed, AI use was recorded in 1 (P03/S01)." in text
    assert "In 1 of them, no recorder that can see AI use was running." in text
    assert "In the 2 sessions where AI was allowed, no AI use was recorded in 1 (P02/S01)." in text
    assert "The protocol's plan for such sessions: per protocol." in text


def test_a_condition_named_as_one_without_ai_is_a_rule_too(add, tmp_path):
    plan = {"controlConditions": ["without AI"]}
    add("P01", "with AI", prompts=1, plan=plan)
    add("P02", "without AI", prompts=2, plan=plan)
    text = _text(tmp_path)
    assert "In the 1 session where AI was not allowed, AI use was recorded in 1 (P02/S01)." in text
    assert "In the 1 session where AI was allowed, no AI use was recorded in none." in text


def test_a_study_without_ai_has_no_ai_section(add, tmp_path):
    add("P01", "dark theme", plan={}, watched=False)
    assert methods_report.collect_all(tmp_path)[0]["allowed"] is None
    assert _text(tmp_path) == ""


def test_the_plan_is_read_only_where_it_is_well_formed(add):
    folder = add("P01", "with AI", plan={"aiAccess": ["no"], "agents": "no"})
    study = json.loads((folder / "studygaze-study.json").read_text())
    result = record(folder, json.loads((folder / "metadata.json").read_text()), study)
    assert (result["allowed"], result["model"], result["strategy"]) == (None, None, None)


def test_a_study_without_gaze_still_gets_a_draft(add, tmp_path, monkeypatch, capsys):
    add("P01", "with AI", prompts=1)
    out = tmp_path / "methods.md"
    monkeypatch.setattr("sys.argv", ["methods-report", "--root", str(tmp_path), "--out", str(out)])
    methods_report.main()
    text = out.read_text()
    assert re.findall(r"^## (.+)$", text, re.M) == ["Recorded data", "AI tools"]
    assert "Left out" not in text and "for 1 session" in capsys.readouterr().out
