"""Adding the sessions StudyGaze exports to the study they were recorded for."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import BinaryIO

from protocol.assignment import LAST_PILOT, sessions_given, tasks_of
from protocol.capture import gives_links
from protocol.errors import ProtocolError
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from middleware.db import EnrollmentToken, MetricRow, SessionAnnotation
from middleware.enrollment import new_participant
from middleware.ingest_core import ensure_session_opens, mark_pilot, store_events
from middleware.route_helpers import began
from middleware.schemas import StudyEventIn

ROWS_PER_INSERT = 1000  # SQLite limits the values in one statement
_SESSION = re.compile(r"P[0-9]{2,}-S[0-9]{2,}")


def read_export(file: BinaryIO) -> dict | None:
    """The dataset StudyGaze exports, or None when the file is something else.

    A StudyCode recording is one event a line, so it never reads as one document
    with rows."""
    file.seek(0)
    try:
        document = json.load(file)
    except (ValueError, RecursionError):
        return None
    if isinstance(document, dict) and isinstance(document.get("rows"), list):
        return document
    return None


def add_export(
    s: Session, study_id: str, protocol: dict, rows: list, received: str
) -> dict:
    """Store every session that belongs to the study; say why any other doesn't.

    A session keeps the place StudyGaze recorded for it and gets no session block:
    blocks move a participant on to their next condition in StudyCode, which may
    have recorded the same work. Its ID gets the study's in front, because every
    study has a P01-S01."""
    sessions = defaultdict(list)
    for row in rows:
        if isinstance(row, dict):
            sessions[str(row.get("sessionId") or "")].append(row)
    result = {"added": [], "updated": [], "alreadyHere": [], "leftOut": []}
    for name, own in sorted(sessions.items()):
        summary, events, problem = _checked(s, study_id, protocol, name, own, received)
        if problem:
            result["leftOut"].append({"session": name or "?", "reason": problem})
            continue
        session_id = f"{study_id}-{name}"
        ensure_session_opens(s, {session_id}, study_id, received)
        place = {
            "session_id": session_id,
            "participant_id": summary["participantId"],
            "condition": summary["condition"],
            "task_id": summary["taskId"],
            "flags": summary["flags"],
            "received_at": received,
        }
        new = 0
        for start in range(0, len(events), ROWS_PER_INSERT):
            part = [
                {
                    **place,
                    "source": e.source,
                    "seq": e.seq,
                    "v": e.v,
                    "ts": e.ts,
                    "mono": -1,
                    "type": e.type,
                    "payload": e.payload,
                }
                for e in events[start : start + ROWS_PER_INSERT]
            ]
            new += store_events(s, part, received)
        state = _store_summary(s, place, summary, received)
        if state == "alreadyHere" and new:
            state = "updated"
        if state != "alreadyHere":
            _take_decision(s, study_id, session_id, summary["payload"], received)
        s.flush()
        mark_pilot(s, study_id, session_id, summary["participantId"], received)
        result[state].append(name)
    return result


def _take_decision(
    s: Session, study_id: str, session_id: str, payload: dict, received: str
) -> None:
    """Take over whether the session counts from StudyGaze, and from a newer export
    again. What the researcher saved in Run stays."""
    pilot, excluded = bool(payload.get("pilot")), payload.get("excluded")
    annotation = s.get(SessionAnnotation, session_id)
    if annotation is not None and annotation.decided_by != "StudyGaze":
        return
    if not pilot and not excluded:
        if annotation is not None:
            s.delete(annotation)
        return
    if annotation is None:
        annotation = SessionAnnotation(
            session_id=session_id, study_id=study_id, decided_by="StudyGaze"
        )
    annotation.pilot = int(pilot)
    annotation.decision = "exclude" if excluded else "undecided"
    annotation.reason = (
        f"Excluded in StudyGaze: {excluded}."
        if excluded
        else "Exported from StudyGaze as a pilot session."
    )
    annotation.updated_at = received
    s.add(annotation)


def _store_summary(s: Session, place: dict, summary: dict, received: str) -> str:
    """Keep the newest summary: a session is exported again once its fixations are
    detected, and two summaries would count as two results."""
    row = {
        **summary["payload"],
        "sessionId": place["session_id"],
        "participantId": place["participant_id"],
        "condition": place["condition"],
        "taskId": place["task_id"],
        "timestamp": summary["ts"],
        "schemaVersion": summary["schemaVersion"],
    }
    mine = (
        MetricRow.session_id == place["session_id"],
        MetricRow.table == "session",
    )
    earlier = s.scalar(select(MetricRow).where(*mine))
    if earlier is not None:
        if earlier.row == row:
            return "alreadyHere"
        s.execute(delete(MetricRow).where(*mine))
    s.add(
        MetricRow(
            **place,
            table="session",
            timestamp=summary["ts"],
            schema_version=summary["schemaVersion"],
            row=row,
            row_hash=MetricRow.hash_row("session", row),
        )
    )
    s.flush()
    return "added" if earlier is None else "updated"


def _another_session(s: Session, session_id: str, summary: dict) -> str | None:
    """Why this session can't take the place of the one here with its ID: they began at
    different times, so two people were given the same number."""
    here = s.scalar(
        select(MetricRow).where(
            MetricRow.session_id == session_id, MetricRow.table == "session"
        )
    )
    if here is None:
        return None
    then = began(here.timestamp, here.row)
    now = began(summary["ts"], summary["payload"])
    if not then or not now or abs(_when(then) - _when(now)) < timedelta(minutes=1):
        return None
    where = f" from {place}" if (place := here.row.get("place")) else ""
    return (
        f"The number was given to two people: someone else’s session{where} is here "
        "already."
    )


def _when(stamp: str) -> datetime:
    """A time as StudyGaze or this server writes it. One that can't be read is old."""
    try:
        return datetime.fromisoformat(stamp).astimezone(UTC)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def _checked(
    s: Session,
    study_id: str,
    protocol: dict,
    name: str,
    rows: list[dict],
    received: str,
) -> tuple[dict, list[StudyEventIn], str | None]:
    """The session's summary and events, or the reason it can't be added. Where nobody
    gets a link, someone new joins the study with their first session."""
    damaged = "The file’s rows for this session are damaged. Export it again."
    summaries = [
        r for r in rows if r.get("source") == "metrics" and r.get("type") == "session"
    ]
    if not _SESSION.fullmatch(name) or len(summaries) != 1:
        return {}, [], damaged
    (summary,) = summaries
    keys = ("participantId", "condition", "taskId")
    if (
        not isinstance(summary.get("payload"), dict)
        or type(summary.get("schemaVersion")) is not int
        or not isinstance(summary.get("ts"), str)
        or not all(isinstance(summary.get(k), str) for k in keys)
        or any(r.get(k) != summary[k] for r in rows for k in keys)
        or not name.startswith(f"{summary['participantId']}-")
    ):
        return {}, [], damaged
    if any((r.get("payload") or {}).get("synthetic") for r in rows):
        return {}, [], "It was simulated, so it isn’t study data."
    participant, condition = summary["participantId"], summary["condition"]
    if other := _another_session(s, f"{study_id}-{name}", summary):
        return {}, [], other
    link = s.scalar(
        select(EnrollmentToken)
        .where(
            EnrollmentToken.study_id == study_id,
            EnrollmentToken.participant_id == participant,
        )
        .order_by(EnrollmentToken.created_at.desc())
        .limit(1)
    )
    gone = link if link is not None and link.erased_at else None
    if gone and _when(summary["ts"]) <= _when(gone.erased_at):
        return {}, [], f"{participant}’s data was deleted, so it stays out."
    new = link is None or gone is not None
    if gone:
        # StudyGaze gives the ID and its place in the order to someone new.
        place = gone.participant_index or 0
        link = new_participant(study_id, protocol, place, gone.condition, received)
    elif new:
        number = int(participant[1:])
        if gives_links(protocol) or not 0 < number <= LAST_PILOT:
            return {}, [], f"{participant} isn’t one of this study’s participants."
        # Who doesn't work in every condition was given theirs in StudyGaze.
        known = protocol["conditions"]
        given = condition if condition in known else known[0]
        link = new_participant(study_id, protocol, number - 1, given, received)
        if link.participant_id != participant:
            return {}, [], damaged
    own = link.protocol_snapshot or protocol
    try:
        blocks = sessions_given(own, link.participant_index or 0, link.condition)
    except ProtocolError:
        blocks = []
    if new and blocks:
        link.condition = blocks[0].condition
    if condition not in ({b.condition for b in blocks} or {link.condition}):
        return (
            {},
            [],
            f"{participant} has no session in the condition “{condition}”."
            if condition
            else "It was recorded without a condition.",
        )
    task = next((t for t in tasks_of(own) if t["id"] == summary["taskId"]), None)
    fits = task and condition in (task.get("conditions") or [condition])
    events = []
    try:
        for row in rows:
            if row is not summary:
                event = StudyEventIn.model_validate(
                    {**row, "v": row.get("schemaVersion")}
                )
                if not event.source or not event.type or event.source == "metrics":
                    return {}, [], damaged
                events.append(event)
        json.dumps(summary["payload"], allow_nan=False)
    except (ValidationError, ValueError):
        return {}, [], damaged
    if new:
        s.add(link)
    return {**summary, "flags": [] if fits else ["task-mismatch"]}, events, None
