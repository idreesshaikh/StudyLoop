from middleware import enrollment

PROTOCOL = {
    "study": {"id": "pilot", "title": "Pilot"},
    "conditions": ["ai-assisted", "unassisted"],
    "participants": {"planned": 8},
    "session": {"durationMinutes": 60},
    "instruments": {
        "studycode": {
            "stuck": {"enabled": True, "thresholdSeconds": 90},
            "output": {"httpEndpoint": "http://x/ingest/events"},
        }
    },
}


def test_build_capture_config_carries_derived_overlay_settings():
    cfg = enrollment.build_capture_config(PROTOCOL, "P03", "ai-assisted")
    assert cfg["producer"] == "overlay"
    assert cfg["captureConfigVersion"] == enrollment.capture_config_version(PROTOCOL)
    assert cfg["settings"]["studycode.participantId"] == "P03"
    assert cfg["settings"]["studycode.stuck.enabled"] is True


def test_capture_config_states_its_blocks_condition_everywhere():
    """A config prepared for a block states that block's condition in StudyCode's
    settings and in the manifest, whatever condition the link was enrolled under."""
    crossover = {**PROTOCOL, "participants": {"design": "within-subjects"}}
    second = {"index": 1, "of": 2, "taskId": "task", "condition": "unassisted"}
    cfg = enrollment.build_capture_config(crossover, "P01", "ai-assisted", block=second)
    assert cfg["settings"]["studycode.condition"] == "unassisted"
    assert cfg["sessionManifest"]["condition"] == "unassisted"


def test_content_policy_defaults_to_metadata_only():
    assert enrollment.content_policy(PROTOCOL) == "metadata-only"
    p = {
        **PROTOCOL,
        "instruments": {
            **PROTOCOL["instruments"],
            "agentCapture": {"contentPolicy": "redacted"},
        },
    }
    assert enrollment.content_policy(p) == "redacted"


def test_consent_statement_is_derived_and_names_the_policy():
    text = enrollment.consent_statement(PROTOCOL)
    assert "Pilot" in text
    assert not any(c in text for c in PROTOCOL["conditions"])
    assert "Agent-conversation" not in text  # no agent capture in this protocol
    assert "Workspace content capture is not enabled" in text
    with_agent = {
        **PROTOCOL,
        "instruments": {**PROTOCOL["instruments"], "agentCapture": {}},
    }
    assert 'capture is set to "metadata-only"' in enrollment.consent_statement(
        with_agent
    )
    full = {
        **PROTOCOL,
        "instruments": {
            **PROTOCOL["instruments"],
            "agentCapture": {"contentPolicy": "full"},
        },
        "capture": {"privacy": {"rawCode": True, "agentContentPolicy": "full"}},
    }
    full_text = enrollment.consent_statement(full)
    assert "never records raw code" not in full_text
    assert "Workspace content capture is enabled" in full_text
    assert 'set to "full"' in full_text


def test_consent_statement_names_only_what_the_study_records():
    text = enrollment.consent_statement({**PROTOCOL, "instruments": {}})
    assert text.startswith('You are joining "Pilot". Session records use')
    for absent in ("Editor activity", "Workspace content", "Agent-conversation"):
        assert absent not in text
    off = {
        **PROTOCOL,
        "instruments": {
            "studycode": {"enabled": False},
            "agentCapture": {"enabled": False},
        },
    }
    assert "Editor activity" not in enrollment.consent_statement(off)
    assert "Agent-conversation" not in enrollment.consent_statement(off)


def test_consent_statement_covers_what_studygaze_records():
    def text(*recorders):
        return enrollment.consent_statement(
            {**PROTOCOL, "instruments": {"recorders": list(recorders)}}
        )

    # StudyGaze films the screen whenever it records.
    assert "where on the screen you look" in text("gaze")
    assert "A video of the screen" in text("gaze")
    assert "AI chats" not in text("gaze")
    assert "AI chats" in text("browser")
    assert 'The recorder "studyhelp" also runs' in text("studyhelp")
    assert "A video of the screen" not in text("studyhelp")


def test_consent_statement_states_paths_not_hashes():
    text = enrollment.consent_statement(PROTOCOL)
    assert "salted" not in text
    assert "file paths relative to the workspace" in text
    assert "workspace folder name" in text
    assert "does not record keystrokes or clipboard text" in text


ALL_FOUR = {
    **PROTOCOL,
    "instruments": {
        "studycode": {
            "stuck": {"enabled": True, "thresholdSeconds": 90},
            "behavior": {"enabled": True, "captureAiLifecycle": True},
            "ideHealth": {"enabled": True},
        },
        "metrics": {"enabled": True, "snapshot": {"enabled": True}},
        "agentCapture": {"enabled": True, "contentPolicy": "redacted"},
    },
}


def test_build_capture_config_leg_summary_reflects_mint_overrides():
    overrides = {
        "toggles": [
            {
                "instrument": "studycode",
                "path": ["behavior", "enabled"],
                "value": False,
            },
            {
                "instrument": "studycode",
                "path": ["ideHealth", "enabled"],
                "value": False,
            },
            {"instrument": "metrics", "path": ["enabled"], "value": False},
            {"instrument": "metrics", "path": ["snapshot", "enabled"], "value": False},
            {
                "instrument": "agentCapture",
                "path": ["contentPolicy"],
                "value": "metadata-only",
            },
        ]
    }
    cfg = enrollment.build_capture_config(
        ALL_FOUR, "P03", "ai-assisted", overrides=overrides
    )
    by_leg = {entry["leg"]: entry for entry in cfg["legs"]}
    assert by_leg[enrollment.LEG_BEHAVIORAL]["state"] == "disabled"
    assert by_leg[enrollment.LEG_METRICS]["state"] == "disabled"
    assert by_leg[enrollment.LEG_COGNITIVE]["state"] == "enabled"
    assert cfg["settings"]["studycode.participantId"] == "P03"
    baseline = enrollment.build_capture_config(ALL_FOUR, "P03", "ai-assisted")
    assert cfg["captureConfigVersion"] != baseline["captureConfigVersion"]
    assert cfg["sessionManifest"]["captureConfigVersion"] == cfg["captureConfigVersion"]
    assert cfg["producers"]["metrics"]["state"] == "disabled"
    assert (
        cfg["sessionManifest"]["privacyPolicy"]["agentContentPolicy"] == "metadata-only"
    )
    assert (
        baseline["sessionManifest"]["privacyPolicy"]["agentContentPolicy"] == "redacted"
    )
    effective = enrollment.apply_capture_overrides(ALL_FOUR, overrides)
    assert 'set to "metadata-only"' in enrollment.consent_statement(effective)
    assert cfg["sessionManifest"]["producers"] == cfg["producers"]
    assert baseline["settings"]["studycode.behavior.enabled"] is True
    assert (
        next(
            t
            for t in by_leg[enrollment.LEG_BEHAVIORAL]["toggles"]
            if t["path"] == ["behavior", "enabled"]
        )["currentValue"]
        is False
    )


def test_a_leg_the_protocol_omits_is_unavailable_not_disabled():
    by_leg = {s["leg"]: s for s in enrollment.leg_summary(PROTOCOL)}
    assert by_leg[enrollment.LEG_METRICS]["state"] == "unavailable"
    assert by_leg[enrollment.LEG_AGENT]["state"] == "unavailable"
    assert by_leg[enrollment.LEG_COGNITIVE]["state"] == "enabled"


def test_a_leg_switched_off_reads_disabled():
    off = {
        **ALL_FOUR,
        "instruments": {
            **ALL_FOUR["instruments"],
            "metrics": {"enabled": False, "snapshot": {"enabled": False}},
        },
    }
    by_leg = {s["leg"]: s for s in enrollment.leg_summary(off)}
    assert by_leg[enrollment.LEG_METRICS]["state"] == "disabled"
