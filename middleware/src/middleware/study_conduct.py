"""Gather a study's links, sessions and protocol versions for its exports."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from hashlib import sha256

from protocol.assignment import is_pilot
from protocol.capture import gives_links
from protocol.conduct import study_conduct
from protocol.versioning import content_hash
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from middleware.db import (
    EnrollmentToken,
    Event,
    MetricRow,
    ProtocolDraftRow,
    SessionAnnotation,
    SessionBlock,
)
from middleware.example_study import is_example_study
from middleware.export_bundle import protocol_yaml
from middleware.route_helpers import began, is_expired
from middleware.routes.participants import condition_order


def _expired(expires_at: str | None, now: datetime) -> bool:
    return is_expired(expires_at, now)


# Where each recorder writes the model's name: the agent's transcript, StudyGaze's
# copy of the agent's turns, and the name confirmed when a session starts in VS Code.
MODEL_FIELDS = {
    "agent_session_meta": ("modelId", "model"),
    "agent_turn": ("model",),
    "environment_snapshot": ("modelName", "agentModelId"),
}


def _models(s: Session, in_scope) -> defaultdict[str, set[str]]:
    """The AI models each session's recordings name."""
    found: defaultdict[str, set[str]] = defaultdict(set)
    for kind, fields in MODEL_FIELDS.items():
        for field in fields:
            name = Event.payload[field].as_string()
            for session_id, model in s.execute(
                select(Event.session_id, name)
                .where(in_scope(Event.session_id), Event.type == kind)
                .distinct()
            ):
                model = (model or "").strip()
                # Claude Code writes "<synthetic>" where no model answered.
                if model and model != "unknown" and not model.startswith("<"):
                    found[session_id].add(model)
    return found


def _ai_use(s: Session, in_scope) -> set[str]:
    """Sessions with what only an AI does, as the timeline's AI use lane has it."""
    accepted = Event.payload["action"].as_string() == "accepted"
    return set(
        s.scalars(
            select(Event.session_id)
            .where(
                in_scope(Event.session_id),
                or_(
                    Event.type.in_(("agent_turn", "tool_call")),
                    and_(Event.type == "ai_suggestion", accepted),
                ),
            )
            .distinct()
        )
    )


def gather_conduct(
    s: Session,
    study_id: str,
    protocol: dict | None,
    session_scope,
    now: datetime | None = None,
) -> dict:
    """What ``protocol.conduct.study_conduct`` counts, read from storage."""
    now = now or datetime.now(UTC)
    in_scope = session_scope(study_id)
    tokens = s.scalars(
        select(EnrollmentToken)
        .where(EnrollmentToken.study_id == study_id)
        .order_by(EnrollmentToken.participant_index)
    ).all()
    protocols: dict[str, dict] = {}
    issued: dict[str, str] = {}  # the version a connected participant's link carries
    for token in tokens:
        if token.redeemed_at and token.protocol_snapshot:
            digest = content_hash(token.protocol_snapshot)
            protocols[digest] = token.protocol_snapshot
            issued[token.participant_id] = digest

    sessions: dict[str, dict] = {}

    def add(session_id, participant, condition, task, started, recorded) -> None:
        row = sessions.setdefault(
            session_id,
            {
                "sessionId": session_id,
                "participantId": participant,
                "condition": condition,
                "taskId": task,
                "startedAt": started,
                "recorded": False,
            },
        )
        row["recorded"] = row["recorded"] or recorded
        row["startedAt"] = row["startedAt"] or started

    # Blocks come first: the server's own clock beats the participant's.

    for block in s.scalars(
        select(SessionBlock).where(
            SessionBlock.study_id == study_id, in_scope(SessionBlock.session_id)
        )
    ):
        add(
            block.session_id,
            block.participant_id,
            block.condition,
            block.task_id,
            block.assigned_at or None,
            False,
        )
    for model, clock in ((Event, Event.ts), (MetricRow, MetricRow.timestamp)):
        for *row, received, happened in s.execute(
            select(
                model.session_id,
                func.min(model.participant_id),
                func.min(model.condition),
                func.min(model.task_id),
                func.min(model.received_at),
                func.min(func.nullif(clock, "")),
            )
            .where(in_scope(model.session_id))
            .group_by(model.session_id)
        ):
            # An imported recording arrives long after its session ran.
            add(*row, min(filter(None, (received, happened)), default=None), True)

    ended = set(
        s.scalars(
            select(Event.session_id)
            .where(
                in_scope(Event.session_id),
                or_(
                    Event.type == "session_end",
                    and_(
                        Event.type == "task_outcome",
                        Event.payload["trigger"].as_string() == "session-end",
                    ),
                ),
            )
            .distinct()
        )
    )
    # StudyGaze exports finished sessions only.
    gaze = {
        row.session_id: row
        for row in s.scalars(
            select(MetricRow).where(
                in_scope(MetricRow.session_id), MetricRow.table == "session"
            )
        )
    }
    versions = {
        sha256(protocol_yaml(version)).hexdigest(): version
        for version in (
            protocol,
            *(t.protocol_snapshot for t in tokens if gaze),
        )
        if version
    }
    ran: dict[str, str] = {}  # the protocol StudyGaze was given for each session
    for session_id, row in gaze.items():
        if version := versions.get(row.row.get("protocolSha256")):
            ran[session_id] = content_hash(version)
            protocols[ran[session_id]] = version
    used_links = {row.participant_id for row in gaze.values()}
    ended |= gaze.keys()
    place = ("participantId", "condition", "taskId")
    placed = {
        tuple(row[k] for k in place): session_id
        for session_id, row in sessions.items()
        if session_id not in gaze
    }
    beside = {
        session_id: placed.get(tuple(sessions[session_id][k] for k in place))
        for session_id in gaze.keys() & sessions.keys()
    }
    annotations = {
        a.session_id: a
        for a in s.scalars(
            select(SessionAnnotation).where(SessionAnnotation.study_id == study_id)
        )
    }
    for session_id, row in sessions.items():
        annotation = annotations.get(session_id)
        # Its first event can be a questionnaire that was asked after the recording.
        if session_id in gaze:
            row["startedAt"] = (
                began(gaze[session_id].timestamp, gaze[session_id].row)
                or row["startedAt"]
            )
        row.update(
            finished=session_id in ended,
            pilot=bool(annotation and annotation.pilot),
            inclusionDecision=annotation.decision if annotation else "undecided",
            decisionReason=annotation.reason if annotation else "",
            alongside=beside.get(session_id),
            protocolHash=ran.get(session_id) or issued.get(row["participantId"]),
        )
    models = _models(s, in_scope)
    # A chat's messages stay with the recording. StudyGaze counts the prompts, and has
    # no number where the study records neither a browser nor an agent.
    prompts = {session_id: row.row.get("aiPrompts") for session_id, row in gaze.items()}
    ai_use = _ai_use(s, in_scope) | {i for i, number in prompts.items() if number}
    unwatched = {i for i, number in prompts.items() if number is None} - ai_use
    for session_id, twin in beside.items():
        if twin:
            models[twin] |= models[session_id]
            if session_id in ai_use:
                ai_use.add(twin)
    for session_id, row in sessions.items():
        row["aiUse"] = None if session_id in unwatched else session_id in ai_use
        row["models"] = sorted(models[session_id])
    ordered = sorted(
        sessions.values(), key=lambda r: (r["startedAt"] or "", r["sessionId"])
    )
    turns: Counter[str] = Counter()
    for row in ordered:
        # One left out had its turn too. A pilot and a link nobody opened had none.
        counts = row["recorded"] and not row["pilot"] and not row["alongside"]
        turns[row["participantId"]] += counts
        row["order"] = turns[row["participantId"]] if counts else None
    for row in ordered:
        if row["alongside"]:
            row["order"] = sessions[row["alongside"]]["order"]
    draft = s.get(ProtocolDraftRow, study_id)
    return study_conduct(
        list((protocol or {}).get("conditions") or []),
        [
            {
                "conditions": condition_order(t.protocol_snapshot or protocol, t),
                "connected": bool(t.redeemed_at or t.erased_at)
                or t.participant_id in used_links,
                "erased": bool(t.erased_at),
                "revoked": bool(t.revoked_at),
                "expired": not t.redeemed_at and _expired(t.expires_at, now),
            }
            for t in tokens
            if not is_pilot(t.participant_id)
        ],
        ordered,
        protocols,
        protocol_hash=content_hash(protocol) if protocol else None,
        applied_at=draft.updated_at if draft is not None and draft.yaml else None,
        synthetic_example=is_example_study(study_id),
        gives_links=gives_links(protocol or {}),
    )
