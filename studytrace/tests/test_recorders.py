"""The recorder contract: any folder with a valid recorder.json is read, listed, checked and exported."""

import json
from pathlib import Path

import pytest

from studytrace import recorders
from studytrace.methods_report import ITEMS, markdown, recorder_summary
from studytrace.plugins import plugin_rows, plugin_warnings
from studytrace.studyloop_export import export

CASES = json.loads((Path(__file__).parent / "fixtures" / "recorder-contract-cases.json").read_text())
CANONICAL = Path(__file__).resolve().parents[2] / "protocol"
START, END = 1_000_000, 2_800_000

MANIFEST = {
    "contract": 1,
    "recorder": "studyhelp",
    "title": "StudyHelp",
    "version": "1.0.0",
    "captures": ["When the participant opened the help panel."],
    "content": "metadata-only",
    "events": ["events.jsonl"],
}


@pytest.mark.parametrize("case", CASES, ids=[f"{c['schema']}: {c['why']}" for c in CASES])
def test_each_contract_case_gets_the_verdict_studyloop_gives(case):
    assert (recorders.errors(case["value"], recorders.SCHEMAS[case["schema"]]) == []) is case["valid"]


@pytest.mark.parametrize(
    "copy, original",
    [
        ("src/studytrace/contract/study-event.schema.json", "src/protocol/schema/study-event.schema.json"),
        ("src/studytrace/contract/recorder.schema.json", "src/protocol/schema/recorder.schema.json"),
        ("tests/fixtures/recorder-contract-cases.json", "tests/fixtures/recorder-contract-cases.json"),
    ],
)
def test_the_copies_match_studyloop(copy, original):
    if not CANONICAL.is_dir():
        pytest.skip("StudyLoop is not in this repository")
    here = Path(__file__).resolve().parents[1]
    assert (here / copy).read_text() == (CANONICAL / original).read_text()


def test_a_trailing_newline_does_not_pass_a_pattern():
    assert recorders.errors({**MANIFEST, "recorder": "studyhelp\n"}, recorders.SCHEMAS["recorder"])


def _event(seq, **extra):
    return {
        "v": 6,
        "ts": f"1970-01-01T00:17:{seq:02d}.000Z",
        "mono": seq * 1000,
        "sessionId": "P001-S01",
        "participantId": "P001",
        "condition": "assisted",
        "seq": seq,
        "type": "help_opened",
        "payload": {"panel": "hints", "seconds": 4, "query": "how do I sort", "visible": True},
        "source": "studyhelp",
        **extra,
    }


def _session(tmp_path, manifest=MANIFEST, rows=None, folder="studyhelp"):
    session = tmp_path / "P001" / "S01"
    session.mkdir(parents=True)
    (session / "metadata.json").write_text(json.dumps({"created_unix_ms": START, "ended_unix_ms": END}))
    (session / "studygaze-study.json").write_text(json.dumps({"studyId": "s1", "condition": "assisted"}))
    target = session / folder
    target.mkdir()
    (target / "recorder.json").write_text(json.dumps(manifest))
    rows = [_event(0), _event(1)] if rows is None else rows
    (target / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return session


def test_a_new_recorder_reaches_the_timeline_without_code(tmp_path):
    session = _session(tmp_path)
    rows = list(plugin_rows(session, START, END))
    assert [row[:3] for row in rows] == [
        (1_020_000, "studyhelp", "help_opened"),
        (1_021_000, "studyhelp", "help_opened"),
    ]
    assert json.loads(rows[0][3]) == {"panel": "hints", "seconds": 4, "visible": True}
    assert plugin_warnings(session) == []


def test_metadata_only_words_match_the_recorder_contract():
    payload = {"state": "focused", "url": "https://example.com/page", "punctuation": "hello!world", "empty": ""}
    assert recorders.plain(payload, "metadata-only") == {"state": "focused"}


def test_text_stays_off_the_timeline_when_the_recorder_keeps_text(tmp_path):
    session = _session(tmp_path, {**MANIFEST, "content": "full"})
    detail = json.loads(next(plugin_rows(session, START, END))[3])
    assert detail == {"seconds": 4, "visible": True}


def test_problems_are_named_and_bad_rows_left_out(tmp_path):
    rows = [_event(0), _event(2), _event(3, participantId="P002"), _event(4, source="studycode"), {"v": 6}]
    session = _session(tmp_path, rows=rows)
    assert len(list(plugin_rows(session, START, END))) == 2
    warnings = plugin_warnings(session)
    assert "studyhelp/events.jsonl row 2: sequence gap" in warnings
    assert "studyhelp/events.jsonl row 3 belongs to another session" in warnings
    assert any("row 4: source must be studyhelp" in w for w in warnings)
    assert any("row 5: event needs" in w for w in warnings)


@pytest.mark.parametrize(
    "manifest, folder, problem",
    [
        ({**MANIFEST, "content": "none"}, "studyhelp", "content must be one of"),
        (MANIFEST, "help", "the folder must be named studyhelp"),
        ({**MANIFEST, "recorder": "gaze"}, "gaze", "gaze is a name StudyTrace uses"),
        ({**MANIFEST, "recorder": "studytrace-agent"}, "studytrace-agent", "is a name StudyTrace uses"),
        ({**MANIFEST, "recorder": "logs"}, "logs", "is a name StudyTrace uses"),
        ({**MANIFEST, "recorder": "x", "version": "9" * 400}, "x", "recorder.json"),
        ({**MANIFEST, "contract": int("1" * 400)}, "studyhelp", "contract must be"),
    ],
)
def test_an_invalid_manifest_is_reported_and_its_folder_not_read(tmp_path, manifest, folder, problem):
    session = _session(tmp_path, manifest, folder=folder)
    assert list(plugin_rows(session, START, END)) == []
    assert any(problem in warning for warning in plugin_warnings(session))


def test_odd_but_valid_times_are_read_and_hostile_rows_cost_only_themselves(tmp_path):
    rows = [
        _event(0, ts="1970-01-01T00:17:00.1Z"),  # one to nine fraction digits are valid; Python 3.10 reads 3 or 6
        _event(1, ts="1970-01-01T00:17:01.123456789Z"),
        _event(2, payload={"seconds": int("9" * 400)}),  # a number too long to compare with infinity
        "[" * 100_000,
        _event(2),  # a seq that comes again
        _event(3),
    ]
    session = _session(tmp_path, {**MANIFEST, "events": ["events.jsonl", "EVENTS.jsonl"]}, rows=[])
    (session / "studyhelp" / "events.jsonl").write_text(
        "".join((row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows)
    )
    times = [row[0] for row in plugin_rows(session, START, END)]
    assert times == [1_020_100, 1_021_123, 1_022_000, 1_023_000]  # each file read once, a repeated seq left out
    assert (
        json.loads(next(r for r in plugin_rows(session, START, END) if r[0] == 1_022_000)[3]) == {}
    )  # the number is dropped
    warnings = plugin_warnings(session)
    assert "studyhelp/EVENTS.jsonl is listed twice" in warnings
    assert "studyhelp/events.jsonl row 4 is nested too deeply" in warnings
    assert "studyhelp/events.jsonl row 5: seq 2 repeats an earlier row" in warnings
    assert len([r for r in export(tmp_path)[0]["rows"] if r["source"] == "studyhelp"]) == 4


def test_an_unreadable_folder_is_reported_not_fatal(tmp_path):
    session = _session(tmp_path)
    (session / "locked").mkdir(mode=0o000)
    try:
        assert "locked: the folder cannot be read" in plugin_warnings(session)
        assert len(list(plugin_rows(session, START, END))) == 2
    finally:
        (session / "locked").chmod(0o700)


def test_a_folder_of_events_without_a_manifest_is_reported(tmp_path):
    session = _session(tmp_path)
    (session / "studyhelp" / "recorder.json").unlink()
    assert plugin_warnings(session) == ["studyhelp has events but no recorder.json, so it was not read"]


def test_recorder_events_are_exported_to_studyloop_without_text(tmp_path):
    _session(tmp_path, rows=[_event(0), _event(1, condition="other")])
    document, notes = export(tmp_path)
    exported = [row for row in document["rows"] if row["source"] == "studyhelp"]
    assert len(exported) == 1
    assert exported[0]["payload"] == {"panel": "hints", "seconds": 4, "visible": True}
    assert exported[0]["seq"] == 0
    assert exported[0]["ts"] == "1970-01-01T00:17:00.000Z"
    assert "P001-S01 skipped 1 invalid or unassigned rows from studyhelp" in notes
    assert document["rows"][-1]["payload"]["agentRows"] == 0


def test_the_methods_draft_lists_what_each_recorder_captured():
    twice = {**MANIFEST, "captures": MANIFEST["captures"] * 2}
    summary = recorder_summary([{"recorders": [twice]}, {"recorders": [MANIFEST]}, {}])
    items = {item: ("filled", "") for item, _ in ITEMS}
    text = markdown({"sessions": 3, "participants": 3, "items": items, "recorders": summary}, [])
    assert "- **StudyHelp 1.0.0** (2 sessions): When the participant opened the help panel." in text


def test_studytrace_describes_the_agent_folder_it_writes(tmp_path):
    folder = tmp_path / "agent"
    folder.mkdir()
    (folder / "transcript.md").write_text("")
    manifest = recorders.agent_manifest(folder, "redacted")
    recorders.write_manifest(folder, manifest)
    assert recorders.read_manifest(folder) == manifest
    assert manifest["events"] == ["transcripts.jsonl"]
    assert manifest["files"] == {"transcript.md": "Readable transcript"}
    assert "known secrets masked" in manifest["captures"][1]


def test_plain_drops_known_secrets_in_metadata_only_mode():
    cleaned = recorders.plain(
        {"app": "sk-ant-api03-secretsecret123456", "token": "ghp_1234567890abcdefghij", "ok": 1},
        "metadata-only",
    )
    assert cleaned == {"ok": 1}


def test_events_reject_duplicate_source_across_files_and_directory_entry(tmp_path):
    session = tmp_path / "P01" / "S01"
    session.mkdir(parents=True)
    (session / "metadata.json").write_text(
        json.dumps({"created_unix_ms": 1_700_000_000_000, "ended_unix_ms": 1_700_003_600_000})
    )
    folder = session / "custom"
    folder.mkdir()
    event = {
        "v": 6,
        "ts": "2023-11-14T22:13:21.000Z",
        "sessionId": "P01-S01",
        "participantId": "P01",
        "condition": "",
        "seq": 0,
        "type": "ev",
        "source": "custom",
        "payload": {},
    }
    (folder / "a.jsonl").write_text(json.dumps(event) + "\n")
    (folder / "b.jsonl").write_text(json.dumps(event) + "\n")
    (folder / "c.jsonl").mkdir()
    recorders.write_manifest(
        folder,
        {
            "contract": 1,
            "recorder": "custom",
            "title": "Custom",
            "version": "1.0",
            "captures": ["Test"],
            "content": "metadata-only",
            "events": ["a.jsonl", "b.jsonl", "c.jsonl"],
        },
    )
    warnings = recorders.recorder_warnings(session)
    assert any("already used by another file" in w for w in warnings)
    assert any("is not a regular file" in w for w in warnings)


def test_export_preserves_each_source_sequence_and_reports_gaps(tmp_path):
    manifest = {**MANIFEST, "events": ["a.jsonl", "b.jsonl"]}
    session = _session(tmp_path, manifest=manifest, rows=[])
    folder = session / "studyhelp"
    (folder / "a.jsonl").write_text(json.dumps(_event(0)) + "\n")
    (folder / "b.jsonl").write_text(
        json.dumps(_event(0, source="studyhelp-stream", v=5))
        + "\n"
        + json.dumps(_event(2, source="studyhelp-stream"))  # keep the second row at wire version 6
        + "\n"
    )

    document, notes = export(tmp_path)
    exported = [row for row in document["rows"] if row["source"].startswith("studyhelp")]
    assert {(row["source"], row["seq"]) for row in exported} == {
        ("studyhelp", 0),
        ("studyhelp-stream", 0),
        ("studyhelp-stream", 2),
    }
    assert all("v" not in row for row in document["rows"])
    versions = {(row["source"], row["seq"]): row["schemaVersion"] for row in exported}
    assert versions[("studyhelp-stream", 0)] == 5
    assert versions[("studyhelp-stream", 2)] == 6
    assert any("sequence gap" in note for note in notes)
    # Export is read-only: the source files keep Study Event's wire-level v field.
    assert [json.loads(line)["v"] for line in (folder / "b.jsonl").read_text().splitlines()] == [5, 6]


def test_a_source_belongs_to_the_folder_named_after_it(tmp_path):
    # studyhelp also writes a studyhelp-panel stream, beside a studyhelp-panel recorder. StudyLoop keeps one row per
    # session, source and seq, so exporting both streams would silently lose one of them.
    session = _session(tmp_path, manifest={**MANIFEST, "events": ["events.jsonl", "panel.jsonl"]})
    (session / "studyhelp" / "panel.jsonl").write_text(json.dumps(_event(0, source="studyhelp-panel")) + "\n")
    panel = session / "studyhelp-panel"
    panel.mkdir()
    (panel / "recorder.json").write_text(json.dumps({**MANIFEST, "recorder": "studyhelp-panel"}))
    (panel / "events.jsonl").write_text(json.dumps(_event(0, source="studyhelp-panel")) + "\n")
    problem = "studyhelp/panel.jsonl row 1: source studyhelp-panel belongs to the studyhelp-panel folder"
    assert problem in plugin_warnings(session)  # what stop and the audit show
    document, notes = export(tmp_path)
    pairs = sorted((r["source"], r["seq"]) for r in document["rows"] if r["source"] != "metrics")
    assert pairs == [("studyhelp", 0), ("studyhelp", 1), ("studyhelp-panel", 0)]
    assert f"P001-S01 skipped 1 invalid or unassigned rows from studyhelp, first: {problem}" in notes


@pytest.mark.parametrize(
    ("raw", "hidden"),
    [
        ("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA", "b3BlbnNz"),  # cut before its END line
        ("token github_pat_11ABCDEFG0123456789_abcdefghijklmnop", "github_pat_"),
        ("key sk_live_" + "a" * 24, "sk_live_"),
        ("curl -H 'Authorization: Basic dXNlcjpwYXNz'", "dXNlcjpwYXNz"),
        ("git clone https://bob:hunter2@github.com/x", "hunter2"),
    ],
)
def test_secret_shapes_are_masked(raw, hidden):
    assert hidden not in recorders.mask_secrets(raw)


def test_masking_leaves_english_alone_and_takes_linear_time():
    import time

    assert recorders.mask_secrets("Basic configuration is fine") == "Basic configuration is fine"
    for long in ("https://" + "a" * 50_000, "a.b-" * 20_000):  # shapes that made the URL pattern backtrack
        began = time.perf_counter()
        recorders.mask_secrets(long)
        assert time.perf_counter() - began < 0.5
