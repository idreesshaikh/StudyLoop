"""Ingest API routes."""

import itertools
import logging
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import file_digest
from typing import BinaryIO

from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Response,
    UploadFile,
)
from protocol.assignment import sessions_given
from protocol.errors import ProtocolError
from protocol.versioning import content_hash
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from middleware import auth
from middleware.db import (
    EnrollmentToken,
    Event,
    SessionBlock,
    SessionOpen,
    StudyAuditRecord,
)
from middleware.example_study import is_example_study
from middleware.ingest_core import (
    ensure_session_block,
    ensure_session_opens,
    store_events,
)
from middleware.route_helpers import (
    DEFAULT_SOURCE,
    _event_json,
    _gap_summary,
)
from middleware.routes.deps import ApiDeps
from middleware.schemas import (
    EventBatch,
    StudyEventIn,
)
from middleware.studygaze_import import ROWS_PER_INSERT, add_export, read_export
from protocol import names

log = logging.getLogger("middleware.app")


def _event_row(
    deps: ApiDeps,
    e: StudyEventIn,
    block: SessionBlock | None,
    participant: str,
    condition: str,
    batch_source: str,
    extra_flags: list[str],
    received: str,
) -> dict:
    """One event as stored, with the problems the server noticed."""
    flags = deps.check.flags_for(participant, condition, e.v) + extra_flags
    if block and e.taskId != block.task_id:
        flags.append("task-mismatch")
    return {
        "session_id": e.sessionId,
        "source": names.source(e.source or batch_source or DEFAULT_SOURCE),
        "seq": e.seq,
        "participant_id": participant,
        "condition": condition,
        # Server-stamped from the session's block, never taken from the
        # client: what the participant was asked to do is the study's fact,
        # not the editor's claim.
        "task_id": block.task_id if block else "",
        "v": e.v,
        "ts": e.ts,
        # Keep the legacy non-null database sentinel internal;
        # API serialization omits it when no clock was supplied.
        "mono": e.mono if e.mono is not None else -1,
        "type": e.type,
        "payload": e.payload,
        "flags": flags,
        "received_at": received,
    }


MAX_RECORDING_BYTES = 50 * 1024 * 1024
RECORDING_IMPORT = "recording-import"
NOT_A_RECORDING = (
    "This file isn’t a session recording. Choose what Export for StudyLoop… in "
    "StudyGaze saved, or the .jsonl file from the participant’s study data folder."
)
NOT_IN_THIS_STUDY = "This recording belongs to a session that isn’t in this study."
OTHER_STUDY_EXPORT = (
    "This StudyGaze export isn’t from this study. Record in a study that was set up in "
    "StudyGaze with the study file from this study’s Export menu."
)


def _recorded_events(file: BinaryIO) -> Iterator[StudyEventIn | None]:
    """A recording's events in order, with None for a line that can't be read.

    A crash can leave a torn line anywhere in the file, so one bad line never
    costs the rest. Lines end at a newline only: text a participant typed may
    hold the other characters Python counts as line ends."""
    file.seek(0)
    for number, raw in enumerate(file):
        line = raw.decode("utf-8-sig" if number == 0 else "utf-8", errors="replace")
        if not line.strip():
            continue
        try:
            event = StudyEventIn.model_validate_json(line)
        except ValidationError:
            yield None
            continue
        storable = 0 <= event.seq < 2**31 and -(2**31) <= event.v < 2**31
        yield event if event.sessionId and event.type and storable else None


@dataclass
class _Recording:
    """What a whole recording says about its session."""

    events: int = 0
    unreadable: int = 0
    sessions: set[str] = field(default_factory=set)
    participants: set[str] = field(default_factory=set)
    conditions: set[str] = field(default_factory=set)
    tasks: set[str] = field(default_factory=set)
    protocols: set[str] = field(default_factory=set)
    started_at: str = ""


def _read_recording(file: BinaryIO) -> _Recording:
    seen = _Recording()
    for e in _recorded_events(file):
        if e is None:
            seen.unreadable += 1
            continue
        seen.events += 1
        seen.sessions.add(e.sessionId)
        seen.participants |= {e.participantId} - {""}
        seen.conditions |= {e.condition} - {""}
        seen.tasks |= {e.taskId} - {""}
        if e.ts and (not seen.started_at or e.ts < seen.started_at):
            seen.started_at = e.ts
        if e.type == "environment_snapshot":
            provenance = e.payload.get("provenance")
            if isinstance(provenance, dict) and provenance.get("protocolHash"):
                seen.protocols.add(str(provenance["protocolHash"]))
    return seen


def import_times(study_id: str):
    """When this study's recordings were imported.

    Imported events were received at one of these times. They say when a
    researcher added a file, not that a participant is sending data."""
    return select(StudyAuditRecord.created_at).where(
        StudyAuditRecord.study_id == study_id,
        StudyAuditRecord.kind == RECORDING_IMPORT,
    )


def _of_someone_deleted(s: Session, authorization: str) -> bool:
    """Whether a recording comes from someone whose data was deleted. It is taken and
    thrown away, so that StudyCode stops sending it."""
    credential = authorization.removeprefix("Bearer ").strip()
    erased = select(EnrollmentToken.erased_at).where(
        EnrollmentToken.credential == credential
    )
    return bool(credential) and s.scalar(erased) is not None


def _thrown_away(received: int) -> dict:
    return {"received": received, "inserted": 0, "duplicates": 0, "flagged": 0}


def register(app: FastAPI, deps: ApiDeps):
    @app.post("/ingest/events")
    def ingest_events(
        batch: EventBatch | list[StudyEventIn],
        authorization: str = Header(default=""),
        s: Session = deps.db,
    ) -> dict:
        events = batch if isinstance(batch, list) else batch.events
        batch_source = "" if isinstance(batch, list) else batch.source
        received = deps.now()
        cred_row = deps.resolve_credential(s, authorization)
        if cred_row is None and _of_someone_deleted(s, authorization):
            return _thrown_away(len(events))
        bearer_present = authorization.startswith("Bearer ")
        flagged = 0
        rows = []
        blocks = {
            b.session_id: b
            for b in s.scalars(
                select(SessionBlock).where(
                    SessionBlock.session_id.in_({e.sessionId for e in events})
                )
            )
        }
        open_sessions = {
            opened.session_id: opened
            for opened in s.scalars(
                select(SessionOpen).where(
                    SessionOpen.session_id.in_({e.sessionId for e in events})
                )
            )
        }
        if cred_row is not None:
            # A participant credential is scoped to the study that minted it. Reject
            # the whole batch before writing if any named session is already mapped to
            # a different study; otherwise a caller who learns a session id could
            # inject rows into another study's exports.
            for event in events:
                block = blocks.get(event.sessionId)
                opened = open_sessions.get(event.sessionId)
                if (block and block.study_id != cred_row.study_id) or (
                    opened and opened.study_id != cred_row.study_id
                ):
                    raise HTTPException(403, "session belongs to another study")
                if block and block.participant_id != cred_row.participant_id:
                    raise HTTPException(403, "session belongs to another participant")
        new_sessions: set[str] = set()
        for e in events:
            pid, cond = e.participantId, e.condition
            block = blocks.get(e.sessionId)
            extra_flags: list[str] = []
            if cred_row is not None:
                if e.sessionId not in open_sessions:
                    new_sessions.add(e.sessionId)
                expected = block.condition if block else cred_row.condition
                if (e.participantId and e.participantId != cred_row.participant_id) or (
                    e.condition and e.condition != expected
                ):
                    extra_flags.append("credential-mismatch")
                pid, cond = cred_row.participant_id, expected
            elif bearer_present:
                extra_flags.append("unauthenticated")
            row = _event_row(
                deps, e, block, pid, cond, batch_source, extra_flags, received
            )
            flagged += bool(row["flags"])
            rows.append(row)
        if cred_row is not None and new_sessions:
            ensure_session_opens(s, new_sessions, cred_row.study_id, received)
        inserted = store_events(s, rows, received)
        if flagged:
            log.warning(
                "%d/%d events stored with integrity flags (sessions: %s)",
                flagged,
                len(rows),
                ", ".join(sorted({r["session_id"] for r in rows})),
            )
        return {
            "received": len(rows),
            "inserted": inserted,
            "duplicates": len(rows) - inserted,
            "flagged": flagged,
        }

    @app.post("/studies/{study_id}/recordings", dependencies=[deps.study])
    def import_recording(
        study_id: str,
        file: UploadFile,
        s: Session = deps.db,
    ) -> dict:
        """Add a participant's own recording, or the sessions StudyGaze exported.

        StudyCode writes every event to a local file before sending it, so its file
        fills in what never arrived. StudyGaze's sessions reach StudyLoop only this
        way. What the server already has is kept, so importing twice is safe."""
        if is_example_study(study_id):
            raise HTTPException(
                409, "The example study is synthetic, so recordings can’t be added."
            )
        if (file.size or 0) > MAX_RECORDING_BYTES:
            raise HTTPException(413, "This file is larger than 50 MB.")
        seen = _read_recording(file.file)
        if not seen.events:
            if export := read_export(file.file):
                return _import_export(s, study_id, export, file.file)
            raise HTTPException(422, NOT_A_RECORDING)
        if len(seen.sessions) > 1:
            raise HTTPException(
                422, "This file holds more than one session. Import one at a time."
            )
        (session_id,) = seen.sessions
        received = deps.now()
        block = s.get(SessionBlock, session_id)
        opened = s.get(SessionOpen, session_id)
        owner = (block or opened).study_id if block or opened else None
        stored = s.execute(
            select(Event.participant_id, Event.condition)
            .where(Event.session_id == session_id)
            .order_by(Event.id)
            .limit(1)
        ).first()
        if stored and owner is None:
            # Stored without a study: only the study this server was started
            # for lists such sessions, so only it may add to them.
            owner = deps.check.study_id or ""
        if owner not in (None, study_id):
            raise HTTPException(422, NOT_IN_THIS_STUDY)
        if block:
            participant, condition = block.participant_id, block.condition
        elif stored:
            # One session keeps one condition. The link's own moves on with
            # each later session of a within-subjects study.
            participant, condition = stored
        else:
            participant, condition, block = _claim_session(
                s, study_id, session_id, seen
            )
        if seen.participants - {participant}:
            raise HTTPException(422, NOT_IN_THIS_STUDY)
        if opened is None:
            ensure_session_opens(s, {session_id}, study_id, received)
        rows = (
            _event_row(
                deps,
                e,
                block,
                participant,
                condition or e.condition,
                "",
                ["credential-mismatch"]
                if condition and e.condition and e.condition != condition
                else [],
                received,
            )
            for e in _recorded_events(file.file)
            if e is not None
        )
        added = 0
        while part := list(itertools.islice(rows, ROWS_PER_INSERT)):
            added += store_events(s, part, received)
        file.file.seek(0)
        s.add(
            StudyAuditRecord(
                study_id=study_id,
                kind=RECORDING_IMPORT,
                record={
                    "sessionId": session_id,
                    "sha256": file_digest(file.file, "sha256").hexdigest(),
                    "events": seen.events,
                    "added": added,
                    "unreadableLines": seen.unreadable,
                },
                recorded_by=auth.RESEARCHER,
                created_at=received,
            )
        )
        s.commit()
        return {
            "kind": "studycode",
            "sessionId": session_id,
            "participantId": participant,
            "added": added,
            "alreadyHere": seen.events - added,
            "unreadableLines": seen.unreadable,
        }

    def _import_export(s: Session, study_id: str, export: dict, file: BinaryIO) -> dict:
        # Every study has a P01-S01, so only the study's own ID says whose it is.
        if export.get("studyId") != study_id:
            raise HTTPException(422, OTHER_STUDY_EXPORT)
        received = deps.now()
        protocol = deps.resolve_study_protocol(s, study_id) or {}
        done = add_export(s, study_id, protocol, export["rows"], received)
        if not any(done[state] for state in ("added", "updated", "alreadyHere")):
            first = next(iter(done["leftOut"]), None)
            raise HTTPException(
                422,
                f"{first['session']} can’t be added. {first['reason']}"
                if first
                else "This StudyGaze export holds no sessions.",
            )
        file.seek(0)
        s.add(
            StudyAuditRecord(
                study_id=study_id,
                kind=RECORDING_IMPORT,
                record={"sha256": file_digest(file, "sha256").hexdigest(), **done},
                recorded_by=auth.RESEARCHER,
                created_at=received,
            )
        )
        s.commit()
        return {"kind": "studygaze", **done}

    def _claim_session(
        s: Session, study_id: str, session_id: str, seen: _Recording
    ) -> tuple[str, str, SessionBlock | None]:
        """Whose session it was when the server has no record of it.

        Every study has a P01, so the name alone proves nothing: the link must
        have been used, under the protocol the recording names, for one of the
        participant's own conditions."""
        link = None
        if len(seen.participants) == 1:
            link = s.scalar(
                select(EnrollmentToken)
                .where(
                    EnrollmentToken.study_id == study_id,
                    EnrollmentToken.participant_id.in_(seen.participants),
                    EnrollmentToken.redeemed_at.is_not(None),
                )
                .order_by(EnrollmentToken.created_at.desc())
                .limit(1)
            )
        if link is None:
            raise HTTPException(422, NOT_IN_THIS_STUDY)
        if link.erased_at:
            raise HTTPException(
                422, f"{link.participant_id}’s data was deleted, so it stays out."
            )
        protocol = link.protocol_snapshot or deps.resolve_study_protocol(s, study_id)
        try:
            blocks = sessions_given(
                protocol or {}, link.participant_index or 0, link.condition
            )
        except ProtocolError:
            blocks = []
        if (
            link.protocol_snapshot
            and seen.protocols - {content_hash(link.protocol_snapshot)}
        ) or seen.conditions - ({b.condition for b in blocks} or {link.condition}):
            raise HTTPException(422, NOT_IN_THIS_STUDY)
        # A within-subjects participant works offline under the condition VS Code
        # last had, which only the recording knows.
        condition = next(iter(seen.conditions), link.condition)
        # A task the protocol doesn't give this condition is flagged on each
        # event, as live delivery does, rather than leaving the session unplaced.
        ours = [b for b in blocks if b.condition == condition]
        block = next(
            (b for b in ours if seen.tasks <= {b.task_id}), next(iter(ours), None)
        )
        if block is None:
            return link.participant_id, condition, None
        # The session took up this place in the participant's order, so their
        # next one gets the next.
        recorded = ensure_session_block(
            s,
            session_id=session_id,
            study_id=study_id,
            participant_id=link.participant_id,
            block_index=block.index,
            task_id=block.task_id,
            condition=block.condition,
            assigned_at=seen.started_at or deps.now(),
        )
        return recorded.participant_id, recorded.condition, recorded

    @app.post("/ingest/metrics")
    def ingest_metrics(
        rows: list[dict],
        authorization: str = Header(default=""),
        s: Session = deps.db,
    ) -> dict:
        from middleware.ingest_core import ensure_session_opens, store_metric_rows

        received = deps.now()
        cred_row = deps.resolve_credential(s, authorization)
        if cred_row is None and _of_someone_deleted(s, authorization):
            return _thrown_away(len(rows))
        session_ids = {str(row.get("sessionId", "")) for row in rows}
        session_ids.discard("")
        blocks = {
            block.session_id: block
            for block in s.scalars(
                select(SessionBlock).where(SessionBlock.session_id.in_(session_ids))
            )
        }
        open_sessions = {
            opened.session_id: opened
            for opened in s.scalars(
                select(SessionOpen).where(SessionOpen.session_id.in_(session_ids))
            )
        }
        if cred_row is not None:
            # Check the whole batch before inserting anything. A session credential
            # cannot write into another study or another participant's assigned block.
            for row in rows:
                session_id = str(row.get("sessionId", ""))
                block = blocks.get(session_id)
                opened = open_sessions.get(session_id)
                if (block and block.study_id != cred_row.study_id) or (
                    opened and opened.study_id != cred_row.study_id
                ):
                    raise HTTPException(403, "session belongs to another study")
                if block and block.participant_id != cred_row.participant_id:
                    raise HTTPException(403, "session belongs to another participant")

        flagged = 0
        flags_by_row: list[list[str]] = []
        stored_rows = []
        new_sessions: set[str] = set()
        for index, incoming in enumerate(rows):
            row = dict(incoming)
            version = row.get("schemaVersion", -1)
            if type(version) is not int or not -(2**31) <= version < 2**31:
                raise HTTPException(
                    422, f"Metric row {index + 1}: schemaVersion must be an integer."
                )
            participant_id = str(row.get("participantId", ""))
            condition = str(row.get("condition", ""))
            session_id = str(row.get("sessionId", ""))
            task_id = str(row.get("taskId", ""))
            block = blocks.get(session_id)
            extra_flags: list[str] = []
            if cred_row is not None:
                expected_condition = block.condition if block else cred_row.condition
                if participant_id and participant_id != cred_row.participant_id:
                    extra_flags.append("credential-mismatch")
                if condition and condition != expected_condition:
                    extra_flags.append("condition-mismatch")
                if block and task_id != block.task_id:
                    extra_flags.append("task-mismatch")
                participant_id = cred_row.participant_id
                condition = expected_condition
                task_id = block.task_id if block else ""
                row.update(
                    {
                        "participantId": participant_id,
                        "condition": condition,
                        "taskId": task_id,
                    }
                )
                if session_id and session_id not in open_sessions:
                    new_sessions.add(session_id)

            flags = deps.check.flags_for(participant_id, condition, None) + extra_flags
            if not session_id:
                flags.append("missing-session")
            if not row.get("metricId"):
                flags.append("missing-metric-identity")
            if not row.get("schemaVersion"):
                flags.append("missing-schema-version")
            if not row.get("timestamp"):
                flags.append("missing-timestamp")
            if row.get("source", "metrics") != "metrics":
                flags.append("source-mismatch")
            if block:
                if (
                    cred_row is None
                    and participant_id
                    and participant_id != block.participant_id
                ):
                    flags.append("credential-mismatch")
                if cred_row is None and condition and condition != block.condition:
                    flags.append("condition-mismatch")
                if cred_row is None and task_id != block.task_id:
                    flags.append("task-mismatch")
            elif session_id and cred_row is None:
                flags.append("unknown-session")
            flagged += bool(flags)
            flags_by_row.append(flags)
            stored_rows.append(row)
        if cred_row is not None and new_sessions:
            ensure_session_opens(s, new_sessions, cred_row.study_id, received)
        inserted = store_metric_rows(s, stored_rows, received, flags_by_row)
        if flagged:
            log.warning(
                "%d/%d metric rows stored with integrity flags", flagged, len(rows)
            )
        return {
            "received": len(rows),
            "inserted": inserted,
            "duplicates": len(rows) - inserted,
            "flagged": flagged,
        }

    @app.get(
        "/sessions/{session_id}/events",
        dependencies=[deps.researcher],
    )
    def session_events(
        session_id: str,
        response: Response,
        type: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 10_000,
        offset: int = 0,
        s: Session = deps.db,
    ) -> list[dict]:
        """One page of a session's events, with the total and truncation visible.

        An all-day session holds far more than one page (more than 10 000
        events is ordinary); the response headers let a reader page through
        the rest instead of mistaking a page for the whole session.
        """
        if limit < 1 or limit > 100_000:
            raise HTTPException(422, "limit must be between 1 and 100000")
        if offset < 0:
            raise HTTPException(422, "offset must be zero or positive")
        filters = [Event.session_id == session_id]
        if type:
            filters.append(Event.type == type)
        if since:
            filters.append(Event.ts >= since)
        if until:
            filters.append(Event.ts <= until)
        total = int(
            s.execute(
                select(func.count()).select_from(Event).where(*filters)
            ).scalar_one()
            or 0
        )
        q = (
            select(Event)
            .where(*filters)
            .order_by(Event.seq, Event.id)
            .offset(offset)
            .limit(limit)
        )
        rows = [_event_json(e) for e in s.scalars(q)]
        response.headers["X-Total-Count"] = str(total)
        response.headers["X-Offset"] = str(offset)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Truncated"] = (
            "true" if offset + len(rows) < total else "false"
        )
        return rows

    @app.get(
        "/sessions/{session_id}/gaps",
        dependencies=[deps.researcher],
    )
    def session_gaps(session_id: str, s: Session = deps.db) -> dict:
        by_source: dict[str, list[int]] = defaultdict(list)
        for src, seq in s.execute(
            select(Event.source, Event.seq).where(Event.session_id == session_id)
        ):
            by_source[src].append(seq)
        if not by_source:
            raise HTTPException(404, f"no events for session {session_id!r}")
        summaries = {src: _gap_summary(sorted(seqs)) for src, seqs in by_source.items()}
        primary = DEFAULT_SOURCE if DEFAULT_SOURCE in summaries else min(summaries)
        return {
            "sessionId": session_id,
            **summaries[primary],
            "sources": [{"source": src, **summaries[src]} for src in sorted(summaries)],
        }
