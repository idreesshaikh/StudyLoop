"""Shared capture manifest and producer capability contract.

The manifest is deliberately small. It carries join keys, public endpoints,
producer state, timing, and privacy policy. It never carries source code,
conversation content, bearer credentials, or provider transcripts.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from functools import cache
from hashlib import sha256
from importlib import resources
from typing import Any

from protocol.assignment import sessions_given, tasks_of
from protocol.errors import ProtocolError

MANIFEST_VERSION = "1"
KNOWN_EVENT_SCHEMA_VERSIONS = {2, 3, 4, 5, 6}
CONTENT_POLICIES = ("metadata-only", "redacted", "full")
POLICY_DESCRIPTIONS = {
    "metadata-only": (
        "Only the shape of your conversation with the AI assistant is "
        "recorded: how many messages, how long they were, when they were "
        "sent, and which tools the assistant used. The words of the "
        "conversation - your prompts and the assistant's replies - are "
        "never stored."
    ),
    "redacted": (
        "The text of your conversation with the AI assistant is recorded "
        "with identifiers, string literals, and long words masked, so the "
        "structure of the exchange is kept but code content and any secrets "
        "you typed are removed before storage."
    ),
    "full": (
        "The full text of your conversation with the AI assistant - your "
        "prompts and the assistant's replies - is recorded and stored for "
        "analysis."
    ),
}
PRODUCER_STATES = (
    "enabled",
    "disabled",
    "external-required",
    "unsupported",
    "unavailable",
)

_PRODUCER_SOURCES = {
    "tern": "tern",
    "metrics": "metrics",
    "agent-capture": "agent-capture",
    "workspace-snapshot": "workspace-snapshot",
    "participant-git": "participant-git",
    "task-harness": "task-harness",
    "agent-derived": "agent-derived",
}


# Recorders exchange data through two files, both described by JSON Schemas that
# StudyTrace and StudyGaze copy: Study Event lines, and the recorder.json that
# describes a recorder's folder in a session.
CONTRACT_SCHEMAS = {
    "study-event": "schema/study-event.schema.json",
    "recorder": "schema/recorder.schema.json",
}


@cache
def contract_schema(name: str) -> dict:
    """The Study Event ('study-event') or recorder manifest ('recorder') schema."""
    resource = resources.files("protocol").joinpath(CONTRACT_SCHEMAS[name])
    return json.loads(resource.read_text("utf-8"))


def new_session_id() -> str:
    """Create a non-secret, facilitator-friendly session identifier."""
    return f"s-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"


def capture_config_version(protocol: dict) -> str:
    """Hash all capture-relevant protocol configuration, not participant data."""
    capture = {
        "instruments": protocol.get("instruments", {}),
        "capture": protocol.get("capture", {}),
        "protocolVersion": protocol.get("protocolVersion"),
        "toolVersions": protocol.get("toolVersions", {}),
        "tasks": protocol.get("tasks", []),
        "measures": protocol.get("measures", []),
    }
    blob = json.dumps(capture, sort_keys=True, separators=(",", ":"))
    return sha256(blob.encode()).hexdigest()[:12]


def _status(state: str, reason: str, *, configured: bool = True) -> dict:
    if state not in PRODUCER_STATES:
        raise ValueError(f"unknown producer state {state!r}")
    return {
        "state": state,
        "configured": configured,
        "reason": reason,
    }


def _capability(state: str, reason: str) -> dict:
    return {
        "state": state,
        "available": state in {"enabled", "external-required"},
        "reason": reason,
    }


def _configured_state(config: Any, executor: str) -> str:
    if not isinstance(config, dict):
        return "unavailable"
    if config.get("enabled") is False:
        return "disabled"
    return "enabled" if executor == "tern" else "external-required"


def privacy_policy(protocol: dict) -> dict:
    """Return the effective privacy policy with safe defaults."""
    capture = protocol.get("capture") or {}
    configured = capture.get("privacy") if isinstance(capture, dict) else {}
    configured = configured if isinstance(configured, dict) else {}
    agent = (protocol.get("instruments") or {}).get("agentCapture") or {}
    policy = configured.get("agentContentPolicy") or agent.get(
        "contentPolicy", "metadata-only"
    )
    if policy not in CONTENT_POLICIES:
        policy = "metadata-only"
    return {
        "agentContentPolicy": policy,
        "rawCode": bool(configured.get("rawCode", False)),
        "clipboardText": False,
        "keystrokes": False,
        "conversationContent": policy != "metadata-only",
        "note": (
            "Metadata-only by default. Raw code or conversation content is only "
            "captured when the protocol and consent explicitly enable it."
        ),
    }


#: The recorders StudyGaze has of its own: the name researchers see, and what a
#: participant is told it records.
RECORDERS = {
    "gaze": (
        "Eye tracking",
        "An eye tracker records where on the screen you look and the size of your "
        "pupils.",
    ),
    "screen": (
        "Screen",
        "A video of the screen is recorded, with everything that appears on it.",
    ),
    "browser": (
        "Browser",
        "On the websites agreed for the study, the browser recorder keeps your clicks, "
        "scrolling, typing, the page text and your AI chats. Password fields and known "
        "secrets are masked.",
    ),
    "intellij": (
        "JetBrains IDE",
        "In the JetBrains IDE, your typing, navigation and commands are recorded, with "
        "the code you work on.",
    ),
    "agents": (
        "Coding agents",
        "For coding agents such as Claude Code, the times and lengths of your messages "
        "and of the answers are recorded, with the model and the tools used. The words "
        "themselves are not kept unless the researcher asks you first.",
    ),
}


def study_recorders(protocol: dict) -> list[str]:
    """The recorders the study needs besides StudyLoop's own instruments. StudyGaze
    films the screen whenever it records, so its recorders bring the screen video."""
    named = list((protocol.get("instruments") or {}).get("recorders") or [])
    if "screen" not in named and any(name in RECORDERS for name in named):
        named.append("screen")
    return named


#: What StudyCode records, and the runners that work on its sessions. Questionnaires
#: are not among them: StudyGaze asks them in a study without StudyCode.
STUDYCODE_INSTRUMENTS = (
    "tern",
    "kite",
    "metrics",
    "agentCapture",
    "taskHarness",
)


def uses_studycode(protocol: dict) -> bool:
    """Whether participants work with StudyCode, not only beside StudyGaze."""
    instruments = protocol.get("instruments") or {}
    return any(name in instruments for name in STUDYCODE_INSTRUMENTS) or (
        bool(instruments.get("surveys")) and not instruments.get("recorders")
    )


def gives_links(protocol: dict) -> bool:
    """Whether participants join with a link, unless StudyGaze records everything."""
    return uses_studycode(protocol) or not study_recorders(protocol)


#: The source of the answers to questionnaires StudyGaze asked.
STUDYGAZE_SURVEYS = "studytrace-questionnaires"


def survey_source(protocol: dict) -> str:
    """Who asks the questionnaires: StudyCode if the study uses it, else StudyGaze."""
    return "tern" if uses_studycode(protocol) else STUDYGAZE_SURVEYS


def recorder_name(name: str) -> str:
    return RECORDERS[name][0] if name in RECORDERS else name


def producer_capabilities(protocol: dict) -> dict[str, dict]:
    """Describe every producer and capability without claiming unverified work."""
    instruments = protocol.get("instruments") or {}
    capture = protocol.get("capture") or {}
    metrics = instruments.get("metrics", capture.get("metrics"))
    agent = instruments.get("agentCapture")
    harness = instruments.get("taskHarness", capture.get("taskHarness"))
    tern = instruments.get("tern")
    if tern is None and protocol.get("protocolVersion", 1) <= 3:
        tern = instruments.get("kite")

    producers: dict[str, dict] = {}
    tern_state = _configured_state(tern, "tern")
    producers["tern"] = {
        "source": "tern",
        **_status(
            tern_state,
            "StudyCode applies this configuration in the editor",
            configured=tern is not None,
        ),
        "executor": "StudyCode extension",
        "capabilities": {
            "cognitive": _capability(
                tern_state, "experience sampling and stuck probes"
            ),
            "editor_lifecycle": _capability(
                tern_state, "editor telemetry and inline AI lifecycle"
            ),
        },
    }

    metrics_state = _configured_state(metrics, "external")
    producers["metrics"] = {
        "source": "metrics",
        **_status(
            metrics_state,
            "run by an external metrics command against the assigned workspace",
            configured=metrics is not None,
        ),
        "executor": "metrics runner",
        "cadence": (metrics or {}).get("cadence", "end-of-session")
        if isinstance(metrics, dict)
        else "end-of-session",
        "metricSet": (metrics or {}).get("metricSet", "cognitive-load-9")
        if isinstance(metrics, dict)
        else "cognitive-load-9",
        "capabilities": {
            "post_session_import": _capability(
                metrics_state, "end-of-session metric upload"
            ),
            "live_hooks": _capability(
                "unsupported", "metrics are not executed by StudyCode"
            ),
        },
    }

    if isinstance(agent, dict):
        adapter = agent.get("adapter", "claude-code")
        if adapter == "claude-code":
            agent_state = (
                "external-required" if agent.get("enabled", True) else "disabled"
            )
            transcript = _capability(
                agent_state, "Claude Code hooks plus transcript import backstop"
            )
            tool_calls = _capability(
                agent_state, "Claude Code tool event normalization"
            )
            reason = "Claude Code adapter has supported live hooks"
        elif adapter == "generic-json":
            agent_state = (
                "external-required" if agent.get("enabled", True) else "disabled"
            )
            transcript = _capability(
                agent_state, "researcher-supplied JSON transcript import"
            )
            tool_calls = _capability(
                agent_state, "tool calls present in the supplied transcript"
            )
            reason = "generic import requires a valid researcher-supplied transcript"
        else:
            agent_state = "unsupported"
            transcript = _capability(
                "unsupported", "no supported public transcript or tool interface"
            )
            tool_calls = _capability(
                "unsupported", "no supported public transcript or tool interface"
            )
            reason = (
                f"{adapter} has editor-level fallback only; "
                "agent-transcript-unavailable"
            )
        producers["agent-capture"] = {
            "source": "agent-capture",
            **_status(agent_state, reason),
            "executor": f"agent-capture adapter: {adapter}",
            "adapter": adapter,
            "capabilities": {
                "transcript": transcript,
                "tool_calls": tool_calls,
                "model_metadata": _capability(
                    agent_state, "provider metadata when present"
                ),
                "live_hooks": _capability(
                    agent_state, "provider hook or import interface"
                ),
                "post_session_import": _capability(agent_state, "transcript backstop"),
                "editor_lifecycle": _capability(
                    "unsupported", "editor lifecycle belongs to StudyCode"
                ),
            },
        }
    else:
        producers["agent-capture"] = {
            "source": "agent-capture",
            **_status(
                "unavailable", "no agent provider was selected", configured=False
            ),
            "executor": "external adapter",
            "capabilities": {
                key: _capability("unavailable", "no provider selected")
                for key in (
                    "transcript",
                    "tool_calls",
                    "model_metadata",
                    "live_hooks",
                    "post_session_import",
                    "editor_lifecycle",
                )
            },
        }

    harness_state = _configured_state(harness, "external")
    producers["task-harness"] = {
        "source": "task-harness",
        **_status(
            harness_state,
            "run by an external harness command against task tests",
            configured=harness is not None,
        ),
        "executor": "task harness",
        "capabilities": {
            "post_session_import": _capability(harness_state, "task outcome event")
        },
    }

    snapshot = (
        capture.get("snapshots") if isinstance(capture, dict) else None
    ) or instruments.get("snapshots")
    snapshot_state = _configured_state(snapshot, "external")
    producers["workspace-snapshot"] = {
        "source": "workspace-snapshot",
        **_status(
            snapshot_state,
            "optional snapshot runner; stores code only when explicitly enabled",
            configured=snapshot is not None,
        ),
        "executor": "agent-capture snapshot",
        "capabilities": {
            "post_session_import": _capability(
                snapshot_state, "workspace snapshot events"
            )
        },
    }

    vcs = (
        capture.get("vcs") if isinstance(capture, dict) else None
    ) or instruments.get("vcs")
    vcs_state = _configured_state(vcs, "external")
    producers["participant-git"] = {
        "source": "participant-git",
        **_status(
            vcs_state, "optional commit-summary observer", configured=vcs is not None
        ),
        "executor": "agent-capture snapshot",
        "capabilities": {
            "post_session_import": _capability(
                vcs_state, "commit summaries without messages"
            )
        },
    }
    agent_state = (producers["agent-capture"] or {}).get("state")
    derived_state = (
        "external-required"
        if agent_state in {"enabled", "external-required"}
        else agent_state or "unavailable"
    )
    producers["agent-derived"] = {
        "source": "agent-derived",
        **_status(
            derived_state,
            "cross-leg correlation runs after supported agent streams arrive"
            if derived_state == "external-required"
            else "no supported agent stream is available for correlation",
            configured=isinstance(agent, dict),
        ),
        "executor": "agent-capture correlate",
        "capabilities": {
            "post_session_import": _capability(
                derived_state,
                "derived reliance loops and edit annotations",
            )
        },
    }
    return producers


def required_producers(
    protocol: dict, producers: dict[str, dict] | None = None
) -> list[str]:
    """Resolve required streams from explicit protocol configuration."""
    capture = protocol.get("capture") or {}
    explicit = capture.get("requiredProducers") if isinstance(capture, dict) else None
    if isinstance(explicit, list):
        return [str(p) for p in explicit if str(p) in _PRODUCER_SOURCES]
    producers = producers or producer_capabilities(protocol)
    # StudyCode is the live participant boundary when it is configured. All other
    # producers remain optional until the researcher marks them required.
    required = ["tern"] if producers["tern"]["configured"] else []
    instruments = protocol.get("instruments") or {}
    for producer, config_key in (
        ("metrics", "metrics"),
        ("agent-capture", "agentCapture"),
        ("task-harness", "taskHarness"),
    ):
        config = instruments.get(config_key)
        if isinstance(config, dict) and config.get("required") is True:
            required.append(producer)
    return required


def session_manifest(
    protocol: dict,
    *,
    study_id: str | None = None,
    participant_id: str,
    condition: str,
    session_id: str | None = None,
    task: dict | None = None,
    task_id: str | None = None,
    endpoints: dict[str, str] | None = None,
    prepared_at: str | None = None,
) -> dict:
    """Derive one versioned, privacy-safe manifest for a participant session."""
    if condition not in protocol.get("conditions", []):
        raise ProtocolError(f"condition {condition!r} is not declared in the protocol")
    participant_index = 0
    raw_number = "".join(c for c in participant_id if c.isdigit())
    if raw_number:
        participant_index = max(0, int(raw_number) - 1)
    blocks = sessions_given(protocol, participant_index, condition)
    chosen = None
    if task_id:
        chosen = next(
            (b for b in blocks if b.task_id == task_id and b.condition == condition),
            None,
        )
        if chosen is None:
            raise ProtocolError(
                f"task {task_id!r} is not assigned to participant {participant_id!r} "
                f"under condition {condition!r}"
            )
    if chosen is None:
        chosen = next(
            (b for b in blocks if b.condition == condition),
            blocks[0] if blocks else None,
        )
    if task is None and chosen is not None:
        task = next(
            (t for t in tasks_of(protocol) if t.get("id") == chosen.task_id), None
        )
    task = task or {}
    task_id = task.get("id") or (chosen.task_id if chosen else "")
    producers = producer_capabilities(protocol)
    required = required_producers(protocol, producers)
    optional = [
        name
        for name in producers
        if name not in required and producers[name]["configured"]
    ]
    endpoints = endpoints or {}
    manifest = {
        "manifestVersion": MANIFEST_VERSION,
        "studyId": study_id or protocol.get("study", {}).get("id", ""),
        "protocolVersion": protocol.get("protocolVersion"),
        "toolVersions": protocol.get("toolVersions", {}),
        "tasks": protocol.get("tasks", []),
        "measures": protocol.get("measures", []),
        "participantId": participant_id,
        "condition": condition,
        "taskId": task_id,
        "sessionId": session_id or new_session_id(),
        "captureConfigVersion": capture_config_version(protocol),
        "endpoints": {
            "events": endpoints.get("events", ""),
            "metrics": endpoints.get("metrics", ""),
        },
        "producers": producers,
        "privacyPolicy": privacy_policy(protocol),
        "requiredProducers": required,
        "optionalProducers": optional,
        "timing": {
            "durationMinutes": protocol.get("session", {}).get("durationMinutes", 0),
            "taskMinutes": task.get("minutes"),
            "preparedAt": prepared_at
            or datetime.now(UTC).isoformat(timespec="milliseconds"),
        },
    }
    if chosen is not None:
        manifest["assignment"] = {
            "index": chosen.index,
            "of": len(blocks),
            "taskId": chosen.task_id,
            "condition": chosen.condition,
        }
    return manifest
