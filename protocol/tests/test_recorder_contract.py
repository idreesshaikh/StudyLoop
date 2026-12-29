"""The recorder contract: Study Event lines and recorder.json.

StudyTrace and StudyGaze copy both schemas and this file's cases, and check them
with their own small validators. These tests pin what the copies must agree on.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from protocol.capture import (
    CONTENT_POLICIES,
    KNOWN_EVENT_SCHEMA_VERSIONS,
    contract_schema,
)

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "recorder-contract-cases.json").read_text()
)

# The keywords StudyTrace's and StudyGaze's validators implement. A schema change
# that needs another keyword needs it there first.
SUPPORTED = {
    "$schema", "$id", "title", "description", "default", "format",
    "type", "required", "properties", "additionalProperties", "propertyNames",
    "maxProperties", "items", "minItems", "maxItems", "const", "enum",
    "pattern", "minLength", "maxLength", "minimum", "maximum",
}  # fmt: skip


@pytest.mark.parametrize("schema", ["study-event", "recorder"])
def test_the_schemas_are_valid_json_schema(schema):
    Draft202012Validator.check_schema(contract_schema(schema))


@pytest.mark.parametrize(
    "case", CASES, ids=[f"{c['schema']}: {c['why']}" for c in CASES]
)
def test_each_case_gets_its_verdict(case):
    validator = Draft202012Validator(contract_schema(case["schema"]))
    assert validator.is_valid(case["value"]) is case["valid"]


def test_the_version_range_is_the_known_versions():
    version = contract_schema("study-event")["properties"]["v"]
    span = range(version["minimum"], version["maximum"] + 1)
    assert set(span) == KNOWN_EVENT_SCHEMA_VERSIONS


def test_content_uses_the_protocol_policies():
    content = contract_schema("recorder")["properties"]["content"]["enum"]
    assert tuple(content) == CONTENT_POLICIES


def _keywords(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            if key == "properties":
                for child in value.values():
                    yield from _keywords(child)
            elif isinstance(value, dict):
                yield from _keywords(value)


@pytest.mark.parametrize("schema", ["study-event", "recorder"])
def test_the_schemas_use_only_keywords_the_copies_check(schema):
    assert set(_keywords(contract_schema(schema))) <= SUPPORTED


def test_the_example_in_the_guide_writes_a_recorder(tmp_path):
    """docs/reference/recorders.md brings SearchLog in; its code runs as printed."""
    page = Path(__file__).parents[2] / "docs/reference/recorders.md"
    code = page.read_text("utf-8").split("```python\n")[1].split("```")[0]
    (tmp_path / "convert.py").write_text(code, "utf-8")
    log, session = tmp_path / "log", tmp_path / "P01"
    log.mkdir()
    session.mkdir()
    about = {
        "participant": "P01",
        "session": "S01",
        "created_unix_ms": 1000,
        "ended_unix_ms": 9000,
    }
    (session / "metadata.json").write_text(json.dumps(about))
    rows = [
        {"timestamp": 500, "event": "tab", "action": "tab_update"},
        {"timestamp": 2000, "event": "tab", "action": "tab_update", "tab": {"id": 1}},
        {"timestamp": 3000, "event": "scroll"},
    ]
    (log / "session.json").write_text(json.dumps(rows))
    subprocess.run([sys.executable, tmp_path / "convert.py", log, session], check=True)
    folder = session / "searchlog"
    recorder = json.loads((folder / "recorder.json").read_text())
    Draft202012Validator(contract_schema("recorder")).validate(recorder)
    events = [json.loads(s) for s in (folder / "events.jsonl").read_text().splitlines()]
    for event in events:
        Draft202012Validator(contract_schema("study-event")).validate(event)
    assert [event["type"] for event in events] == ["tab_update", "scroll"]
