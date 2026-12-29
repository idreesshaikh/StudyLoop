from protocol.capture import (
    capture_config_version,
    producer_capabilities,
    session_manifest,
)


def protocol_doc(**overrides):
    doc = {
        "protocolVersion": 4,
        "study": {"id": "pilot"},
        "conditions": ["ai-assisted", "unassisted"],
        "participants": {"planned": 2, "design": "within-subjects"},
        "session": {"durationMinutes": 45},
        "instruments": {
            "studycode": {"session": {"durationMinutes": 45}},
            "metrics": {"metricSet": "cognitive-load-9"},
        },
    }
    doc.update(overrides)
    return doc


def test_manifest_has_shared_join_keys_and_no_content():
    protocol = protocol_doc()
    manifest = session_manifest(
        protocol,
        participant_id="P01",
        condition="ai-assisted",
        session_id="s-test",
        endpoints={"events": "http://localhost/events"},
    )

    assert manifest["sessionId"] == "s-test"
    assert manifest["taskId"]
    assert manifest["producers"]["studycode"]["state"] == "enabled"
    assert manifest["producers"]["metrics"]["state"] == "external-required"
    assert "sourceCode" not in str(manifest)


def test_unsupported_agent_is_explicit():
    protocol = protocol_doc(
        instruments={
            "studycode": {},
            "agentCapture": {"adapter": "copilot", "required": True},
        }
    )
    capabilities = producer_capabilities(protocol)
    assert capabilities["agent-capture"]["state"] == "unsupported"
    assert "agent-transcript-unavailable" in capabilities["agent-capture"]["reason"]


def test_manifest_version_changes_when_capture_configuration_changes():
    first = capture_config_version(protocol_doc())
    second = capture_config_version(
        protocol_doc(capture={"privacy": {"agentContentPolicy": "redacted"}})
    )
    assert first != second
