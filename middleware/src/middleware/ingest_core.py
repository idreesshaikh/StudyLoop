"""Shared storage helpers for event and metric ingestion."""

from __future__ import annotations

from protocol.assignment import is_pilot

from middleware.db import (
    Event,
    MetricRow,
    SessionAnnotation,
    SessionBlock,
    SessionOpen,
    insert,
)


def ensure_session_opens(
    s,
    session_ids,
    study_id: str,
    opened_at: str,
    protocol_version: int = 1,
) -> int:
    """Open sessions idempotently.

    Concurrent first batches for one session must not collide."""
    ids = sorted({str(sid) for sid in session_ids if sid})
    if not ids:
        return 0
    rows = [
        {
            "session_id": sid,
            "study_id": study_id,
            "protocol_version": protocol_version,
            "opened_at": opened_at,
        }
        for sid in ids
    ]
    stmt = (
        insert(s, SessionOpen)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["session_id"])
    )
    return len(s.execute(stmt.returning(SessionOpen.session_id)).fetchall())


def ensure_session_block(
    s,
    *,
    session_id: str,
    study_id: str,
    participant_id: str,
    block_index: int,
    task_id: str,
    condition: str,
    assigned_at: str,
) -> SessionBlock:
    """Record one session's block idempotently.

    Two capture-config requests for the same fresh session used to race on the
    SessionBlock primary key and 500; the loser now reads the winner's row.
    """
    s.execute(
        insert(s, SessionBlock)
        .values(
            session_id=session_id,
            study_id=study_id,
            participant_id=participant_id,
            block_index=block_index,
            task_id=task_id,
            condition=condition,
            assigned_at=assigned_at,
        )
        .on_conflict_do_nothing(index_elements=["session_id"])
    )
    recorded = s.get(SessionBlock, session_id)
    if recorded is None:  # pragma: no cover - defensive, the row exists either way
        raise RuntimeError(f"session block for {session_id!r} was not recorded")
    mark_pilot(s, study_id, session_id, recorded.participant_id, assigned_at)
    return recorded


def mark_pilot(
    s, study_id: str, session_id: str, participant_id: str, now: str
) -> None:
    """Leave a pilot participant's session out of the analysis from the start.

    A mark the researcher has already made or removed in Run stays as it is."""
    if not is_pilot(participant_id):
        return
    s.execute(
        insert(s, SessionAnnotation)
        .values(
            session_id=session_id,
            study_id=study_id,
            pilot=1,
            decision="undecided",
            reason="Recorded with a pilot link.",
            decided_by="StudyLoop",
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["session_id"])
    )


def store_events(s, rows: list[dict], received: str) -> int:
    """Insert event rows idempotently; returns the count actually inserted."""
    if not rows:
        return 0
    stmt = (
        insert(s, Event)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["session_id", "source", "seq"])
    )
    return len(s.execute(stmt.returning(Event.id)).fetchall())


def store_metric_rows(
    s, rows: list[dict], received: str, flags: list[list[str]] | None = None
) -> int:
    """Insert metric rows idempotently (by ``row_hash``); returns inserted."""
    inserted = 0
    for i, row in enumerate(rows):
        table = "function_metrics" if "function" in row else "file_metrics"
        _row_vals = {
            "table": table,
            "session_id": str(row.get("sessionId", "")),
            "participant_id": str(row.get("participantId", "")),
            "condition": str(row.get("condition", "")),
            "task_id": str(row.get("taskId", "")),
            "timestamp": str(row.get("timestamp", "")),
            "schema_version": int(row.get("schemaVersion", -1)),
            "row": row,
            "row_hash": MetricRow.hash_row(table, row),
            "flags": flags[i] if flags else [],
            "received_at": received,
        }
        stmt = (
            insert(s, MetricRow)
            .values([_row_vals])
            .on_conflict_do_nothing(index_elements=["row_hash"])
        )
        inserted += len(s.execute(stmt.returning(MetricRow.id)).fetchall())
    return inserted
