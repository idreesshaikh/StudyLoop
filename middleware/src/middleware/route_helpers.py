"""Shared protocol, event, and export helpers for the API routes."""

import itertools
import json
import math
import re
import secrets
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256

from protocol.capture import KNOWN_EVENT_SCHEMA_VERSIONS
from protocol.measures import normalized_measures
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from middleware import compiler
from middleware.db import (
    Compilation,
    Event,
    Paper,
    PaperLink,
    ProtocolDraftRow,
    Study,
    StudyPlan,
)

# Agent-capture producers set their own ``source`` so their ``seq`` stream never
# collides (see db.py).
DEFAULT_SOURCE = "tern"

# Renaming the stream would otherwise split one session across two ``source`` values:
# ``(session_id, source, seq)`` is the uniqueness key (db.py), so a mid-study upgrade
# would restart the seq stream and read as a gap.
LEGACY_SOURCES = {"cognitive-overlay"}


def canonical_source(source: str) -> str:
    """The producer stream under its current name."""
    return DEFAULT_SOURCE if source in LEGACY_SOURCES else source


Clock = Callable[[], datetime]


def began(ended_at: str, row: dict) -> str | None:
    """When a StudyGaze session began: its end, less its length."""
    minutes = row.get("durationMinutes")
    try:
        ended = datetime.fromisoformat(ended_at)
        return (ended - timedelta(minutes=minutes)).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def is_expired(expires_at: str | None, now: datetime) -> bool:
    """Treat missing, malformed, timezone-naive, or past expiry values as unusable."""
    try:
        expires = datetime.fromisoformat(expires_at)
        if expires.tzinfo is None or now.tzinfo is None:
            return True
        return expires < now
    except (TypeError, ValueError, OverflowError):
        return True


class _ProtocolCheck:
    """Validates join keys against the loaded study protocol."""

    def __init__(self, protocol: dict | None):
        self.study_id = protocol["study"]["id"] if protocol else None
        self.conditions = set(protocol["conditions"]) if protocol else None
        self.planned = protocol["participants"]["planned"] if protocol else None

    def flags_for(self, participant_id: str, condition: str, v: int | None) -> list:
        flags = []
        if not participant_id or not condition:
            flags.append("malformed")
        if self.conditions is not None and condition not in self.conditions:
            flags.append("unknown-condition")
        if self.planned is not None and participant_id:
            m = re.fullmatch(r"P(\d+)", participant_id)
            if not m or not (1 <= int(m.group(1)) <= self.planned):
                flags.append("unknown-participant")
        if v is not None and v not in KNOWN_EVENT_SCHEMA_VERSIONS:
            flags.append("unknown-schema-version")
        return flags


def _sse(event: str, data: dict) -> str:
    """One server-sent event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _slug_from_text(text: str, max_len: int) -> str:
    """A URL-safe id from free text  -  a project or study name, often a whole
    typed sentence (e.g. the "describe your study" opening question) rather
    than a short title. A hard character cut lands mid-word as often as not
    ("...debuggin"), which then sits as the study's permanent id; back off to
    the last word boundary within the limit instead, keeping the hard cut
    only when the text has no boundary to back off to at all."""
    plain = unicodedata.normalize("NFKD", text.casefold())  # ü is u and a mark
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    if len(slug) <= max_len:
        return slug
    truncated = slug[:max_len]
    boundary = truncated.rfind("-")
    return truncated[:boundary] if boundary > 0 else truncated


def file_headers(s: Session, study_id: str, ending: str) -> dict[str, str]:
    """For a download named after its study, whose name can be newer than its ID."""
    study = s.get(Study, study_id)
    name = _slug_from_text((study and study.name) or "", 60) or study_id
    return {
        "Content-Disposition": f'attachment; filename="{name}-{ending}"',
        "Cache-Control": "no-store",
    }


def _ensure_study_row(s: Session, study_id: str, protocol_doc: dict) -> None:
    """Create a study row for the loaded protocol."""
    if s.get(Study, study_id) is None:
        version = str(protocol_doc.get("protocolVersion", ""))
        s.add(Study(id=study_id, protocol_version=version))


def _gap_summary(seqs: list[int]) -> dict:
    """
    Seq-gap integrity summary for one session's sorted ``seq`` list: loss is
    never silent, it is a report.
    """
    missing = []
    for prev, nxt in itertools.pairwise(seqs):
        if nxt > prev + 1:
            missing.append(
                {"afterSeq": prev, "beforeSeq": nxt, "missing": nxt - prev - 1}
            )
    return {
        "firstSeq": seqs[0],
        "lastSeq": seqs[-1],
        "received": len(seqs),
        "expected": seqs[-1] - seqs[0] + 1,
        "gaps": missing,
        "complete": not missing and seqs[0] == 0,
    }


def missing_events_by_session(s: Session, condition) -> dict[str, dict]:
    """How many events each session's recorders numbered and how many arrived.

    Every recorder numbers its events from 0, and a number is stored once, so
    the last number says how many there should be.
    """
    facts: dict[str, dict] = {}
    for sid, source, received, last_seq in s.execute(
        select(Event.session_id, Event.source, func.count(), func.max(Event.seq))
        .where(condition)
        .group_by(Event.session_id, Event.source)
    ):
        entry = facts.setdefault(sid, {"missingEvents": 0, "sourceCounts": {}})
        entry["missingEvents"] += last_seq + 1 - received
        entry["sourceCounts"][source] = received
    return facts


def _capture_payload(payload: dict, raw_code: bool = False) -> dict:
    return {key: value for key, value in payload.items() if raw_code or key != "diff"}


def _event_json(e: Event, *, raw_code: bool = False) -> dict:
    event = {
        "v": e.v,
        "ts": e.ts,
        "sessionId": e.session_id,
        "source": e.source,
        "participantId": e.participant_id,
        "condition": e.condition,
        "taskId": e.task_id,
        "seq": e.seq,
        "type": e.type,
        "payload": _capture_payload(e.payload, raw_code),
        "flags": e.flags,
    }
    if e.mono is not None and math.isfinite(e.mono) and e.mono >= 0:
        event["mono"] = e.mono
    return event


def study_literature(s: Session, study_id: str, protocol: dict) -> list[dict]:
    """The papers behind the design: those the protocol cites, and those the researcher
    linked to it on the Literature page, whose links go first. A DOI is the same in
    either letter case."""
    supports = {
        entry["paperRef"]: list(entry["justifies"])
        for entry in protocol.get("literature", [])
    }
    written = {ref.lower(): ref for ref in supports}
    elements = {
        *(rq["id"] for rq in protocol.get("researchQuestions", [])),
        *protocol.get("conditions", []),
        *(m[k] for m in normalized_measures(protocol) for k in ("id", "construct")),
    }
    linked = defaultdict(list)
    for ref, target in s.execute(
        select(PaperLink.paper_ref, PaperLink.target)
        .where(PaperLink.study_id == study_id)
        .order_by(PaperLink.paper_ref, PaperLink.target)
    ):
        if target in elements:
            linked[written.setdefault(ref.lower(), ref)].append(target)
    supports |= linked
    papers = {
        written[p.paper_ref.lower()]: {
            "title": p.title,
            "authors": p.authors,
            "year": p.year,
            "venue": p.venue,
        }
        for p in s.scalars(
            select(Paper).where(
                Paper.study_id == study_id,
                func.lower(Paper.paper_ref).in_(written),
            )
        )
    }
    return [
        {"paperRef": ref, "justifies": targets, **papers.get(ref, {})}
        for ref, targets in supports.items()
    ]


def draft_base_yaml(s: Session, study_id: str) -> str:
    """The protocol a study's draft compiles over: the applied protocol, or
    before anything is applied, the template the study started from."""
    applied = s.get(ProtocolDraftRow, study_id)
    if applied is not None and applied.yaml:
        return applied.yaml
    study = s.get(Study, study_id)
    return (study.seed_protocol or "") if study is not None else ""


def enough_people(s: Session, study_id: str) -> dict[str, int]:
    """How many people each design needs, by the study's newest recruitment plans."""
    return {
        plan.inputs.get("design", ""): plan.result["required"]["recruitTotal"]
        for plan in s.scalars(
            select(StudyPlan)
            .where(StudyPlan.study_id == study_id)
            .order_by(StudyPlan.id)
        )
        if plan.result.get("required")
    }


def compile_study(
    s: Session, study_id: str, moves: list[dict], base_yaml: str | None = None
) -> compiler.CompileResult:
    """The study's draft: its accepted decisions over what it started from."""
    if base_yaml is None:
        base_yaml = draft_base_yaml(s, study_id)
    applied = s.get(ProtocolDraftRow, study_id)
    return compiler.compile_moves(
        moves,
        base_yaml=base_yaml,
        unapplied=applied is None or not applied.yaml,
        enough=enough_people(s, study_id),
    )


def store_compilation(
    s: Session, study_id: str, moves: list[dict], base_yaml: str, now: str
) -> tuple[Compilation, compiler.CompileResult]:
    """Compile a study's accepted decisions and keep the result as its newest
    draft. Opening the page compiles too, so a result that says what the newest one
    says is that one. The caller commits."""
    result = compile_study(s, study_id, moves, base_yaml)
    says = {
        "base_sha256": sha256(base_yaml.encode()).hexdigest(),
        "draft_yaml": result.yaml,
        "diff": result.diff,
        "move_ids": [m["moveId"] for m in moves if m["status"] == "accepted"],
        "errors": result.errors,
        "unresolved": result.unresolved,
        "valid": int(result.valid),
        "applied_at": "",
    }
    newest = s.scalar(
        select(Compilation)
        .where(Compilation.study_id == study_id)
        .order_by(Compilation.created_at.desc())
        .limit(1)
    )
    if newest and all(getattr(newest, key) == value for key, value in says.items()):
        return newest, result
    row = Compilation(
        id=secrets.token_hex(8), study_id=study_id, created_at=now, **says
    )
    s.add(row)
    return row, result
