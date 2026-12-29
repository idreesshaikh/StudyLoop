"""Pure helpers for the live capture link (FR-INST-20/21, FR-ING-7)."""

import copy
import secrets
from datetime import datetime, timedelta

from protocol.capture import (
    POLICY_DESCRIPTIONS as _POLICY_DESCRIPTIONS,
)
from protocol.capture import (
    RECORDERS,
    privacy_policy,
    producer_capabilities,
    session_manifest,
    study_recorders,
)
from protocol.capture import (
    capture_config_version as _manifest_capture_config_version,
)
from protocol.derive import derive_overlay_settings

from middleware.db import EnrollmentToken

_RESEARCHER_NOTES = ("source", "licence", "validation")


LINK_DAYS = 30


def new_participant(
    study_id: str,
    protocol: dict,
    index: int,
    condition: str,
    now: str,
    grain: str = "participant",
    capture_overrides: dict | None = None,
) -> EnrollmentToken:
    """One more participant, with the link that StudyCode opens."""
    expires = datetime.fromisoformat(now) + timedelta(days=LINK_DAYS)
    return EnrollmentToken(
        id=secrets.token_hex(8),
        study_id=study_id,
        participant_id=f"P{index + 1:02d}",
        participant_index=index,
        condition=condition,
        grain=grain,
        capture_overrides=capture_overrides,
        protocol_snapshot=protocol,
        token=secrets.token_urlsafe(32),
        expires_at=expires.isoformat(timespec="milliseconds"),
        created_at=now,
    )


def connection_string(base_url: str, token: str) -> str:
    """The copy-safe string a participant pastes: ``serverUrl#token``."""
    return f"{base_url.rstrip('/')}#{token}"


def capture_config_version(protocol: dict) -> str:
    """A 12-char hash shared by StudyCode and every external producer."""
    return _manifest_capture_config_version(protocol)


def build_capture_config(
    protocol: dict,
    participant_id: str,
    condition: str,
    producer: str = "overlay",
    task: dict | None = None,
    block: dict | None = None,
    overrides: dict | None = None,
    session_id: str | None = None,
    endpoints: dict[str, str] | None = None,
    study_id: str | None = None,
) -> dict:
    """The versioned, protocol-derived capture config for one producer."""
    if producer != "overlay":
        raise ValueError(f"unknown capture-config producer {producer!r}")
    # A block is the session this config prepares, so its condition is the one the
    # settings, tool versions and manifest all state.
    condition = (block or {}).get("condition") or condition
    effective = apply_capture_overrides(protocol, overrides)
    settings = derive_overlay_settings(effective, participant_id, condition, task)
    settings["studycode.protocolVersion"] = protocol.get("protocolVersion", 1)
    # StudyCode prints a survey's validation note under its title, so researcher-only
    # notes stay in the protocol; the recorded instrument hash still covers them.
    settings["studycode.surveys"] = [
        {k: v for k, v in survey.items() if k not in _RESEARCHER_NOTES}
        for survey in protocol.get("instruments", {}).get("surveys", [])
    ]
    settings["studycode.toolVersions"] = protocol.get("toolVersions", {}).get(
        condition, {}
    )
    from protocol.versioning import provenance

    settings["studycode.provenance"] = provenance(protocol)
    manifest = session_manifest(
        effective,
        study_id=study_id,
        participant_id=participant_id,
        condition=condition,
        session_id=session_id,
        task=task,
        task_id=(block or {}).get("taskId"),
        endpoints=endpoints,
    )
    config = {
        "captureConfigVersion": manifest["captureConfigVersion"],
        "producer": producer,
        "settings": settings,
        "legs": leg_summary(effective, settings),
        "producers": manifest["producers"],
        "sessionManifest": manifest,
    }
    if block is not None:
        config["block"] = block
    return config


def apply_capture_overrides(protocol: dict, overrides: dict | None) -> dict:
    """What a link records: its protocol, and any settings an older link has."""
    effective = copy.deepcopy(protocol)
    allowed = {
        (row["instrument"], tuple(row["path"])) for row in toggle_catalog(protocol)
    }
    for toggle in (overrides or {}).get("toggles", []):
        instrument, path, value = toggle["instrument"], toggle["path"], toggle["value"]
        if (instrument, tuple(path)) not in allowed:
            continue
        target = effective["instruments"][instrument]
        for segment in path[:-1]:
            target = target.setdefault(segment, {})
        target[path[-1]] = value
        if instrument == "studycode" and path == ["session", "durationMinutes"]:
            effective.setdefault("session", {})["durationMinutes"] = value
        if instrument == "agentCapture" and path == ["contentPolicy"]:
            effective.setdefault("capture", {}).setdefault("privacy", {})[
                "agentContentPolicy"
            ] = value
    return effective


def enabled_instruments(settings: dict) -> list[dict]:
    """
    The `{name, enabled}` summary of every sub-instrument this capture config declares
    an explicit on/off switch for (keys ending ``.enabled`` in the flat
    ``derive_overlay_settings`` output).
    """
    out = []
    for key, value in settings.items():
        if key.endswith(".enabled") and "." in key[: -len(".enabled")]:
            name = key.split(".", 1)[1][: -len(".enabled")]
            out.append({"name": name, "enabled": bool(value)})
    return sorted(out, key=lambda e: e["name"])


def content_policy(protocol: dict) -> str:
    """The study's agent content policy (default metadata-only, the safest)."""
    return privacy_policy(protocol)["agentContentPolicy"]


LEG_METRICS = "metrics"
LEG_BEHAVIORAL = "behavioral"
LEG_COGNITIVE = "cognitive"
LEG_AGENT = "agent"

# Only cites sources already in the corpus  -  never invents one.
_TOGGLE_CATALOG: list[dict] = [
    {
        "instrument": "studycode",
        "leg": LEG_COGNITIVE,
        "path": ["stuck", "enabled"],
        "label": "Questions when stuck",
        "description": (
            "A short question after a while without edits, or much scrolling "
            "back and forth."
        ),
        "grounding": {"ref": "FR-INST-2", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_COGNITIVE,
        "path": ["fatigue", "intervalMinutes"],
        "label": "Fatigue questions",
        "description": (
            "Minutes between short questions about fatigue. They come during pauses."
        ),
        "grounding": {"ref": "FR-INST-1", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_COGNITIVE,
        "path": ["stuck", "thresholdSeconds"],
        "label": "Time before a question",
        "description": "Seconds without an edit.",
        "grounding": {"ref": "FR-INST-2", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["ideHealth", "enabled"],
        "label": "Errors, builds and tests",
        "description": "How many there were. No code.",
        "grounding": {"ref": "FR-INST-18", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["ideHealth", "debounceSeconds"],
        "label": "Error counts grouped",
        "description": "Seconds of error and warning counts in one record.",
        "grounding": {"unsourced": True},
    },
    {
        "instrument": "agentCapture",
        "leg": LEG_AGENT,
        "path": ["contentPolicy"],
        "label": "Assistant conversations",
        "description": "How much of the text is kept.",
        "grounding": {"ref": "FR-AGENT-5", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_COGNITIVE,
        "path": ["session", "durationMinutes"],
        "label": "Visit length",
        "description": "The longest a visit lasts, in minutes.",
        "grounding": {"unsourced": True},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["behavior", "enabled"],
        "label": "Editing activity",
        "description": (
            "What is done, never what is typed: file switches, edit sizes, saves."
        ),
        "grounding": {"ref": "FR-INST-5", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["behavior", "captureAiLifecycle"],
        "label": "Inline suggestions",
        "description": (
            "Accepted or dismissed by keyboard. Whether one was shown can’t be "
            "recorded."
        ),
        "grounding": {"ref": "FR-INST-8", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["behavior", "captureVisibleRanges"],
        "label": "Lines on screen",
        "description": "Line numbers only, never their text.",
        "grounding": {"ref": "FR-INST-9", "source": "srs"},
    },
    {
        "instrument": "studycode",
        "leg": LEG_BEHAVIORAL,
        "path": ["behavior", "captureClipboard"],
        "label": "Pastes",
        "description": "Size and time of each, never the text.",
        "grounding": {"ref": "FR-INST-10", "source": "srs"},
    },
    {
        "instrument": "metrics",
        "leg": LEG_METRICS,
        "path": ["enabled"],
        "label": "Code metrics",
        "description": "Nine complexity and readability numbers, never the code.",
        "grounding": {"ref": "FR-INST-4", "source": "srs"},
    },
    {
        "instrument": "metrics",
        "leg": LEG_METRICS,
        "path": ["snapshot", "enabled"],
        "label": "Workspace snapshots",
        "description": (
            "Copies of the task folder over time. This stores the code, as the "
            "consent statement says."
        ),
        "grounding": {"ref": "FR-INST-15", "source": "srs"},
    },
    {
        "instrument": "metrics",
        "leg": LEG_METRICS,
        "path": ["snapshot", "intervalMinutes"],
        "label": "Snapshot interval",
        "description": "Minutes between snapshots. There is one at every save too.",
        "grounding": {"unsourced": True},
    },
    {
        "instrument": "metrics",
        "leg": LEG_METRICS,
        "path": ["sonar", "enabled"],
        "label": "Cognitive complexity (SonarQube)",
        "description": "Needs a SonarQube server. The other numbers don’t.",
        "grounding": {"ref": "FR-INST-4", "source": "srs"},
    },
    {
        "instrument": "metrics",
        "leg": LEG_METRICS,
        "path": ["captureVcsActivity"],
        "label": "Commits",
        "description": (
            "In the task folder, as counts and timings. Never the messages."
        ),
        "grounding": {"ref": "FR-INST-17", "source": "srs"},
    },
    {
        "instrument": "agentCapture",
        "leg": LEG_AGENT,
        "path": ["enabled"],
        "label": "AI assistant use",
        "description": "Prompts and answers as counts, sizes and timings.",
        "grounding": {"ref": "FR-AGENT-1", "source": "srs"},
    },
    {
        "instrument": "agentCapture",
        "leg": LEG_AGENT,
        "path": ["correlateWithEditor"],
        "label": "Pastes from the assistant",
        "description": (
            "Links code in an answer to a matching paste after it. That doesn’t "
            "prove where the code came from."
        ),
        "grounding": {"ref": "FR-AGENT-3", "source": "srs"},
    },
    {
        "instrument": "agentCapture",
        "leg": LEG_AGENT,
        "path": ["captureWorkspaceSnapshots"],
        "label": "Snapshots around assistant use",
        "description": (
            "Copies of the task folder. This stores the code, as the consent "
            "statement says."
        ),
        "grounding": {"ref": "FR-ETH-2", "source": "srs"},
    },
]


def toggle_catalog(protocol: dict, settings: dict | None = None) -> list[dict]:
    """The capture settings of a protocol's instruments.

    Researchers read the texts in Run, participants in StudyCode, so they name
    neither."""
    instruments = protocol.get("instruments") or {}
    out = []
    for entry in _TOGGLE_CATALOG:
        instr = entry["instrument"]
        if instr not in instruments:
            continue
        node = instruments[instr]
        if not isinstance(node, dict):
            continue
        current_value = node
        for key in entry["path"]:
            if isinstance(current_value, dict):
                current_value = current_value.get(key)
            else:
                current_value = None
                break
        if settings is not None:
            flat_key = f"{instr}.{'.'.join(entry['path'])}"
            if flat_key in settings:
                current_value = settings[flat_key]
        out.append(
            {
                "instrument": entry["instrument"],
                "leg": entry["leg"],
                "path": entry["path"],
                "label": entry["label"],
                "description": entry["description"],
                "grounding": entry["grounding"],
                "currentValue": current_value,
            }
        )
    return out


# Written once here so the extension never grows a second, divergent account of what a
# leg does.
_LEG_SUMMARIES = {
    LEG_METRICS: ("Code", "Numbers about the code you write."),
    LEG_BEHAVIORAL: ("Editor", "What you do in the editor, never what you type."),
    LEG_COGNITIVE: ("Questions", "Short questions about how the work is going."),
    LEG_AGENT: ("AI assistant", "When you use it, on the same timeline."),
}

LEG_ORDER = (LEG_METRICS, LEG_BEHAVIORAL, LEG_COGNITIVE, LEG_AGENT)


def leg_summary(protocol: dict, settings: dict | None = None) -> list[dict]:
    """All four legs with their state under this protocol (FR-INST-22)."""
    entries = toggle_catalog(protocol, settings)
    out = []
    for leg in LEG_ORDER:
        label, description = _LEG_SUMMARIES[leg]
        toggles = [e for e in entries if e["leg"] == leg]
        if not toggles:
            state = "unavailable"
        else:
            switches = [
                t["currentValue"] for t in toggles if t["path"][-1] == "enabled"
            ]
            state = "disabled" if switches and not any(switches) else "enabled"
        out.append(
            {
                "leg": leg,
                "label": label,
                "description": description,
                "state": state,
                "toggles": toggles,
            }
        )
    return out


def consent_statement(protocol: dict) -> str:
    """A deterministic, protocol-derived consent paragraph (wall #1, FR-AGENT-5).

    It never names the assigned condition. That does not blind participants: they
    have to be told, outside this text, whether they may use AI.
    It describes only what the protocol records: editor telemetry when StudyCode is on,
    the workspace when something can capture it, and agent conversations when
    agent capture is configured.
    """
    title = protocol.get("study", {}).get("title", "this study")
    policy = content_policy(protocol)
    policy_desc = _POLICY_DESCRIPTIONS.get(policy, policy).rstrip(".")
    producers = producer_capabilities(protocol)
    on = {"enabled", "external-required"}
    raw_code = privacy_policy(protocol)["rawCode"]
    parts = [f'You are joining "{title}".']
    if producers["studycode"]["state"] in on:
        parts.append(
            "Editor activity telemetry records sizes, shapes and timings of edits, "
            "file paths relative to the workspace, and the workspace folder name; "
            "it does not record keystrokes or clipboard text."
        )
    workspace = {producers["studycode"]["state"], producers["metrics"]["state"]} & on
    if raw_code or workspace:
        parts.append(
            "Workspace content capture is enabled: raw code may be stored."
            if raw_code
            else "Workspace content capture is not enabled in this protocol."
        )
    if producers.get("agent-capture", {}).get("state") in on:
        parts.append(f'Agent-conversation capture is set to "{policy}": {policy_desc}.')
    for name in study_recorders(protocol):
        parts.append(
            RECORDERS[name][1]
            if name in RECORDERS
            else f'The recorder "{name}" also runs. Ask the researcher what it records.'
        )
    if (protocol.get("instruments") or {}).get("surveys"):
        parts.append("Your answers to the study's questionnaires are recorded.")
    parts.append(
        "Session records use an assigned participant ID. "
        "You can stop the session at any time."
    )
    return " ".join(parts)
