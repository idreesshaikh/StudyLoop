"""SQLAlchemy models and engine setup."""

import json
import logging
import re
import time
from hashlib import sha256
from pathlib import Path

from protocol.versioning import content_hash
from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    cast,
    create_engine,
    event,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)

from protocol import names

log = logging.getLogger("middleware.db")


IMPLICIT_PROJECT_ID = "implicit"
CORPUS_STUDY_ID = "platform-corpus"


class Base(DeclarativeBase):
    pass


class Event(Base):
    """One StudyEvent row (extension schema v2)."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("session_id", "source", "seq", name="uq_session_source_seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, index=True)
    source: Mapped[str] = mapped_column(String, index=True, default="studycode")
    seq: Mapped[int] = mapped_column(Integer)
    participant_id: Mapped[str] = mapped_column(String, index=True)
    condition: Mapped[str] = mapped_column(String)
    task_id: Mapped[str] = mapped_column(String, default="", index=True)
    v: Mapped[int] = mapped_column(Integer)
    ts: Mapped[str] = mapped_column(String, index=True)
    mono: Mapped[float] = mapped_column()
    type: Mapped[str] = mapped_column(String, index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    flags: Mapped[list] = mapped_column(JSON, default=list)
    received_at: Mapped[str] = mapped_column(String)


class MetricRow(Base):
    """One static-metrics row (function- or file-level), as ingested JSONL."""

    __tablename__ = "metric_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table: Mapped[str] = mapped_column(String)
    session_id: Mapped[str] = mapped_column(String, index=True)
    participant_id: Mapped[str] = mapped_column(String, index=True)
    condition: Mapped[str] = mapped_column(String)
    task_id: Mapped[str] = mapped_column(String, default="", index=True)
    timestamp: Mapped[str] = mapped_column(String, index=True)
    schema_version: Mapped[int] = mapped_column(Integer)
    row: Mapped[dict] = mapped_column(JSON)
    row_hash: Mapped[str] = mapped_column(String, unique=True)
    flags: Mapped[list] = mapped_column(JSON, default=list)
    received_at: Mapped[str] = mapped_column(String)

    @staticmethod
    def hash_row(table: str, row: dict) -> str:
        metric_id = row.get("metricId")
        canonical = (
            f"metricId:{metric_id}"
            if metric_id
            else json.dumps(row, sort_keys=True, separators=(",", ":"))
        )
        return sha256(f"{table}\n{canonical}".encode()).hexdigest()


class Paper(Base):
    """One paper in a study's paper set."""

    __tablename__ = "papers"
    __table_args__ = (
        UniqueConstraint("study_id", "paper_ref", name="uq_study_paper_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    paper_ref: Mapped[str] = mapped_column(String, index=True)
    title: Mapped[str] = mapped_column(String, default="")
    authors: Mapped[list] = mapped_column(JSON, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str] = mapped_column(String, default="")
    abstract: Mapped[str] = mapped_column(Text, default="")
    doi: Mapped[str] = mapped_column(String, default="")
    arxiv_id: Mapped[str] = mapped_column(String, default="")
    url: Mapped[str] = mapped_column(String, default="")
    item_type: Mapped[str] = mapped_column(String, default="")
    source: Mapped[str] = mapped_column(String, default="id")
    s2_id: Mapped[str] = mapped_column(String, default="")
    citation_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    full_text: Mapped[str] = mapped_column(Text, default="")
    tier: Mapped[str] = mapped_column(String, default="study", index=True)
    added_at: Mapped[str] = mapped_column(String)


class PaperEdge(Base):
    """One citation-graph edge."""

    __tablename__ = "paper_edges"
    __table_args__ = (
        UniqueConstraint(
            "study_id", "src_ref", "dst_ref", "kind", name="uq_paper_edge"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    src_ref: Mapped[str] = mapped_column(String, index=True)
    dst_ref: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)
    dst_title: Mapped[str] = mapped_column(String, default="")
    dst_authors: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    dst_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dst_abstract: Mapped[str] = mapped_column(Text, default="")
    dst_citation_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PaperLink(Base):
    """A paper ↔ protocol-element link."""

    __tablename__ = "paper_links"
    __table_args__ = (
        UniqueConstraint("study_id", "paper_ref", "target", name="uq_paper_link"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    paper_ref: Mapped[str] = mapped_column(String, index=True)
    target: Mapped[str] = mapped_column(String)


class S2Cache(Base):
    """Cached Semantic Scholar responses."""

    __tablename__ = "s2_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String, unique=True)
    body: Mapped[dict] = mapped_column(JSON)
    fetched_at: Mapped[str] = mapped_column(String)


class LiteratureSource(Base):
    """A venue the literature library reads, and the day it was last read
    (:mod:`middleware.literature`)."""

    __tablename__ = "literature_sources"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    until: Mapped[str] = mapped_column(String)


class RecipeRun(Base):
    """One recorded analysis-recipe run."""

    __tablename__ = "recipe_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    recipe_id: Mapped[str] = mapped_column(String, index=True)
    answers: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String, default="ok")
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[str] = mapped_column(String)


class Project(Base):
    """The one container every study belongs to (``studies.project_id``)."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    slug: Mapped[str] = mapped_column(String, unique=True, index=True)
    created_by: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[str] = mapped_column(String, default="")


class StudyWorkspace(Base):
    """The folder participants' minted links open: a path, or an uploaded archive.

    Kept out of ``StoredFile`` so a study folder never leaks into the data export.
    """

    __tablename__ = "study_workspaces"

    study_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # "path" | "archive"
    path: Mapped[str | None] = mapped_column(String, nullable=True)
    filename: Mapped[str | None] = mapped_column(String, nullable=True)
    stored_path: Mapped[str | None] = mapped_column(String, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[str] = mapped_column(String)


class EnrollmentToken(Base):
    """A pairing token binding a study + participant + condition."""

    __tablename__ = "enrollment_tokens"
    __table_args__ = (
        CheckConstraint(
            "grain IN ('participant', 'session')", name="ck_enrollment_grain"
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, ForeignKey("studies.id"), index=True)
    participant_id: Mapped[str] = mapped_column(String)
    participant_index: Mapped[int] = mapped_column(Integer, default=0)
    condition: Mapped[str] = mapped_column(String)
    grain: Mapped[str] = mapped_column(String)
    # Per-mint capture-config overrides, layered on the protocol-derived defaults at
    # redeem time. ``{"toggles": [{"instrument", "path", "value"}, ...]}``.
    capture_overrides: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The protocol the link was issued under. Capture, tasks and consent come
    # from it for the life of the link, so a later protocol change never alters
    # what an already-consented participant's sessions record. Links issued
    # before this column existed have none and follow the current protocol.
    protocol_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    token: Mapped[str] = mapped_column(String, unique=True, index=True)
    credential: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    expires_at: Mapped[str] = mapped_column(String)
    revoked_at: Mapped[str | None] = mapped_column(String, nullable=True)
    # When everything recorded about the participant was deleted. The link stays, so
    # that nobody gets their ID and an import doesn't bring the data back.
    erased_at: Mapped[str | None] = mapped_column(String, nullable=True)
    redeemed_at: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[str] = mapped_column(String)


class SessionBlock(Base):
    """Which task and condition one session ran under."""

    __tablename__ = "session_blocks"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    participant_id: Mapped[str] = mapped_column(String, index=True)
    block_index: Mapped[int] = mapped_column(Integer, default=0)
    task_id: Mapped[str] = mapped_column(String, default="")
    condition: Mapped[str] = mapped_column(String, default="")
    assigned_at: Mapped[str] = mapped_column(String, default="")


class Study(Base):
    """A reified study row."""

    __tablename__ = "studies"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id"), index=True, default=IMPLICIT_PROJECT_ID
    )
    protocol_version: Mapped[str] = mapped_column(String, default="")
    phase: Mapped[str] = mapped_column(String, default="")
    data_path: Mapped[str] = mapped_column(String, default="")
    # A starting protocol the study was created from (a template), as YAML. It is
    # what the draft compiles over until a protocol is applied; it is never the
    # study's protocol itself, so a template study is reviewed and applied like
    # any other before it can recruit.
    seed_protocol: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The name the researcher gave the study; the id is only its slug.
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the study was created or renamed (UTC ISO). Activity inside the study
    # (turns, drafts, links, sessions) has its own timestamps; the study list
    # takes the latest of all of them.
    updated_at: Mapped[str | None] = mapped_column(String, nullable=True)


class EvidenceMapRow(Base):
    """Immutable study-scoped evidence revisions, with curator review intact."""

    __tablename__ = "evidence_maps"
    __table_args__ = (UniqueConstraint("study_id", "map_id", "map_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    map_id: Mapped[str] = mapped_column(String)
    map_version: Mapped[str] = mapped_column(String)
    digest: Mapped[str] = mapped_column(String)
    document: Mapped[dict] = mapped_column(JSON)


class ConversationTurn(Base):
    """One turn of a study's design conversation."""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        UniqueConstraint("study_id", "seq", name="uq_conversation_turn_seq"),
        UniqueConstraint("study_id", "request_id", name="uq_conversation_turn_request"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String)
    author: Mapped[str] = mapped_column(String, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    retrieved_refs: Mapped[list] = mapped_column(JSON, default=list)
    recommendations: Mapped[list] = mapped_column(JSON, default=list)
    redacted: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String, default="")
    # Client-generated idempotency key. A streamed request can be persisted by
    # the server just before a proxy/browser notices the connection failed; the
    # blocking retry must then resolve to this row instead of appending again.
    request_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    # The questions a platform turn asked, each ``{"ask", "options"}``, so the
    # chat can offer the options as replies after a reload.
    questions: Mapped[list | None] = mapped_column(JSON, nullable=True)


class DesignMoveRow(Base):
    """One platform-proposed protocol change."""

    __tablename__ = "design_moves"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    turn_id: Mapped[str] = mapped_column(
        String, ForeignKey("conversation_turns.id"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String)
    target: Mapped[str] = mapped_column(String, default="")
    proposal: Mapped[str] = mapped_column(Text, default="")
    patch: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    grounding: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String, default="proposed")
    decided_by: Mapped[str] = mapped_column(String, default="")
    decided_at: Mapped[str] = mapped_column(String, default="")


class Compilation(Base):
    """One deterministic compile of accepted moves."""

    __tablename__ = "compilations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    base_sha256: Mapped[str] = mapped_column(String, default="")
    draft_yaml: Mapped[str] = mapped_column(Text, default="")
    diff: Mapped[str] = mapped_column(Text, default="")
    hunk_trace: Mapped[list] = mapped_column(JSON, default=list)
    move_ids: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    unresolved: Mapped[list] = mapped_column(JSON, default=list)
    valid: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[str] = mapped_column(String)
    applied_at: Mapped[str] = mapped_column(String, default="")


class ApprovalEvent(Base):
    """Audit row for every applied diff."""

    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    compilation_id: Mapped[str] = mapped_column(
        String, ForeignKey("compilations.id"), index=True
    )
    approved_by: Mapped[str] = mapped_column(String)
    role: Mapped[str] = mapped_column(String, default="owner")
    at: Mapped[str] = mapped_column(String)


class ProtocolDraftRow(Base):
    """The study's current compiled draft  -  one row per study."""

    __tablename__ = "protocol_drafts"

    study_id: Mapped[str] = mapped_column(String, primary_key=True)
    yaml: Mapped[str] = mapped_column(Text, default="")
    compilation_id: Mapped[str] = mapped_column(String, default="")
    updated_at: Mapped[str] = mapped_column(String, default="")


class SessionOpen(Base):
    """The protocol version a data-collection session opened under."""

    __tablename__ = "session_opens"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    protocol_version: Mapped[int] = mapped_column(Integer)
    opened_at: Mapped[str] = mapped_column(String)


class StudyPlan(Base):
    """Immutable planner runs pinned to a protocol hash/version."""

    __tablename__ = "study_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    protocol_version: Mapped[int] = mapped_column(Integer)
    protocol_hash: Mapped[str] = mapped_column(String)
    protocol: Mapped[dict] = mapped_column(JSON)
    inputs: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String)


class SessionAnnotation(Base):
    """Researcher pilot tags and audit inclusion decisions; never inferred."""

    __tablename__ = "session_annotations"
    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    pilot: Mapped[int] = mapped_column(Integer, default=0)
    decision: Mapped[str] = mapped_column(String, default="undecided")
    reason: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String, default="")
    updated_at: Mapped[str] = mapped_column(String)


class StudyAuditRecord(Base):
    """Append-only researcher decision/calibration provenance."""

    __tablename__ = "study_audit_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    study_id: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)
    record: Mapped[dict] = mapped_column(JSON)
    recorded_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String)


def _is_postgres(engine) -> bool:
    return engine.dialect.name == "postgresql"


PG_FTS_AVAILABLE: bool = False

_engine = None


def insert(s: Session, table):
    """An INSERT that knows "on conflict", which each database spells its own way."""
    dialect = postgresql if _is_postgres(s.get_bind()) else sqlite
    return dialect.insert(table)


# One study can have every participant's recorder posting at once while the
# researcher's browser polls live/status and one or more exports run. SQLAlchemy's
# defaults (SQLite: 5 + 10 overflow, PostgreSQL: 5 + 2) exhausted under a
# 24-session cohort; waiting ingest batches then hit StudyCode's 4 s request timeout
# and failed. Size for a full cohort plus browser calls with headroom.
DB_POOL_SIZE = 16
DB_MAX_OVERFLOW = 48


def make_session_factory(db_url: str | Path) -> sessionmaker:
    """Create the schema if needed and return a session factory."""
    global _engine, PG_FTS_AVAILABLE

    if isinstance(db_url, Path) or (
        isinstance(db_url, str) and not db_url.startswith(("sqlite://", "postgresql"))
    ):
        db_url = f"sqlite:///{db_url}"

    db_url_str = str(db_url)
    is_pg = db_url_str.startswith("postgresql")

    if not is_pg:
        path_part = db_url_str.replace("sqlite:///", "")
        Path(path_part).parent.mkdir(parents=True, exist_ok=True)
        # WAL keeps readers independent of writers. A busy timeout gives
        # concurrent capture batches time to finish their short write transactions.
        engine = create_engine(
            db_url_str,
            connect_args={"timeout": 30},
            pool_size=DB_POOL_SIZE,
            max_overflow=DB_MAX_OVERFLOW,
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    else:
        engine = create_engine(
            db_url_str,
            pool_size=DB_POOL_SIZE,
            max_overflow=DB_MAX_OVERFLOW,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 30},
        )

    _engine = engine
    _create_schema(engine, db_url_str)
    _add_missing_columns(engine)
    _remove_leftovers(engine)
    _ensure_implicit_project(engine)

    if is_pg:
        _setup_pg_fts(engine)
        PG_FTS_AVAILABLE = True
    else:
        _check_schema(engine, db_url_str)
        _create_fts(engine)
    _rename_studycode(engine)

    return sessionmaker(bind=engine, expire_on_commit=False)


# A persistent misconfiguration (wrong host, wrong project/network) still surfaces the
# same fatal error once attempts are exhausted - this never silently swallows a real
# problem, it only gives a transient one time to heal within a single container lifetime
# instead of crash-looping on the very first hiccup.
_SCHEMA_CONNECT_ATTEMPTS = 5
_SCHEMA_CONNECT_BASE_DELAY_SECONDS = 2.0


def _create_schema(engine, db_url_str: str) -> None:
    """``Base.metadata.create_all`` with the retry/race handling above."""
    for attempt in range(1, _SCHEMA_CONNECT_ATTEMPTS + 1):
        try:
            Base.metadata.create_all(engine)
            log.info("Schema initialised on %s", engine.dialect.name)
            return
        except OperationalError as exc:
            if attempt == _SCHEMA_CONNECT_ATTEMPTS:
                host = _safe_host(db_url_str)
                log.critical(
                    "Schema creation failed for %s after %d attempts: %s",
                    host,
                    _SCHEMA_CONNECT_ATTEMPTS,
                    exc,
                )
                raise SystemExit(1) from exc
            delay = _SCHEMA_CONNECT_BASE_DELAY_SECONDS * (2 ** (attempt - 1))
            log.warning(
                "Schema creation attempt %d/%d could not connect to %s (%s) "
                "- retrying in %.0fs",
                attempt,
                _SCHEMA_CONNECT_ATTEMPTS,
                _safe_host(db_url_str),
                exc,
                delay,
            )
            time.sleep(delay)
        except (IntegrityError, ProgrammingError) as exc:
            # Not retried - a second attempt can't change whether the tables now exist.
            if _is_concurrent_create_race(exc) and _all_tables_present(engine):
                log.warning(
                    "Schema creation raced with a concurrent process on %s "
                    "(%s) - all tables already present, continuing",
                    _safe_host(db_url_str),
                    type(exc.orig).__name__ if exc.orig else type(exc).__name__,
                )
                return
            host = _safe_host(db_url_str)
            log.critical("Schema creation failed for %s: %s", host, exc)
            raise SystemExit(1) from exc
        except Exception as exc:
            host = _safe_host(db_url_str)
            log.critical("Schema creation failed for %s: %s", host, exc)
            raise SystemExit(1) from exc


# Columns added after the first release: a database from before one of them gets it
# at start-up. A column added to a model above needs a line here.
_ADDED_COLUMNS = (
    ("conversation_turns", "questions", "JSON"),
    ("conversation_turns", "recommendations", "JSON"),
    ("conversation_turns", "request_id", "VARCHAR"),
    ("design_moves", "seq", "INTEGER DEFAULT 0"),
    ("enrollment_tokens", "capture_overrides", "JSON"),
    ("enrollment_tokens", "erased_at", "VARCHAR"),
    ("enrollment_tokens", "participant_index", "INTEGER DEFAULT 0"),
    ("enrollment_tokens", "protocol_snapshot", "JSON"),
    ("events", "task_id", "VARCHAR DEFAULT ''"),
    ("metric_rows", "task_id", "VARCHAR DEFAULT ''"),
    ("paper_edges", "dst_abstract", "TEXT"),
    ("paper_edges", "dst_authors", "JSON"),
    ("studies", "name", "TEXT"),
    ("studies", "seed_protocol", "TEXT"),
    ("studies", "updated_at", "VARCHAR"),
)

# Two of them have a value that older rows already carry in another column.
_BACKFILL = {
    # "…-m3" was the fourth card of its turn.
    ("design_moves", "seq"): ("id", lambda v: _last_number(v, r"-m(\d+)$")),
    # "P07" holds the seventh place in the counterbalancing order.
    ("enrollment_tokens", "participant_index"): (
        "participant_id",
        lambda v: max(_last_number(v, r"(\d+)\D*$") - 1, 0),
    ),
}

# What the literature library's earlier forms left behind.
_REMOVED_COLUMNS = (
    "added_via",
    "checked_at",
    "curation",
    "curation_by",
    "curation_reason",
    "curator_note",
    "influential_citation_count",
    "match_reason",
    "relevance",
    "score",
    "zotero_key",
)
_REMOVED_TABLES = (
    "corpus_candidates",
    "corpus_curation_runs",
    "corpus_refresh_runs",
    "paper_chunks",
    "paper_embeddings",
    "paper_fts",
)


def _last_number(value: str | None, pattern: str) -> int:
    found = re.search(pattern, value or "")
    return int(found.group(1)) if found else 0


def _add_missing_columns(engine) -> None:
    tables = inspect(engine)
    have: dict[str, set[str]] = {}
    for table, column, ddl in _ADDED_COLUMNS:
        if table not in have:
            have[table] = {c["name"] for c in tables.get_columns(table)}
        if column not in have[table] and _add_column(engine, table, column, ddl):
            log.info("Added %s.%s", table, column)
    with engine.begin() as conn:
        # Older turns have no request id, and NULLs never collide.
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_conversation_turn_request "
                "ON conversation_turns (study_id, request_id)"
            )
        )


def _remove_leftovers(engine) -> None:
    have = {column["name"] for column in inspect(engine).get_columns("papers")}
    with engine.begin() as conn:
        for name in _REMOVED_TABLES:
            conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
        for name in have.intersection(_REMOVED_COLUMNS):
            conn.execute(text(f"ALTER TABLE papers DROP COLUMN {name}"))


def _rename_studycode(engine) -> None:
    """StudyCode under its name today, in every study made before it had it."""

    def in_yaml(held: str) -> str:
        return re.sub(
            r"^( +)(?:tern|kite):", rf"\1{names.STUDYCODE}:", held, flags=re.M
        )

    def in_json(held):
        renamed = re.sub(
            r'"(instruments\.)?tern"', rf'"\1{names.STUDYCODE}"', json.dumps(held)
        )
        return json.loads(renamed)

    held_in = {
        Study.seed_protocol: in_yaml,
        ProtocolDraftRow.yaml: in_yaml,
        Compilation.draft_yaml: in_yaml,
        EnrollmentToken.protocol_snapshot: names.current,
        EnrollmentToken.capture_overrides: in_json,
        StudyPlan.protocol: names.current,
        DesignMoveRow.patch: in_json,
        EvidenceMapRow.document: in_json,
    }
    with Session(engine) as s:
        s.execute(
            update(Event)
            .where(Event.source.in_(names.EARLIER))
            .values(source=names.STUDYCODE)
        )
        for column, renamed in held_in.items():
            said = cast(column, Text)
            for row in s.scalars(
                select(column.class_).where(
                    or_(said.contains("tern"), said.contains("kite"))
                )
            ):
                before = getattr(row, column.key)
                after = renamed(before)
                if after == before:
                    continue
                setattr(row, column.key, after)
                if column.class_ is StudyPlan:
                    row.protocol_hash = content_hash(after)
        s.commit()


def _add_column(engine, table: str, column: str, ddl: str) -> bool:
    """Add ``table.column`` if missing, safe when several processes start on
    the same database at once. Returns whether this call added it."""
    with engine.begin() as conn:
        # Whoever holds the lock decides; SQLite's has to be asked for.
        if _is_postgres(engine):
            conn.execute(text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE"))
        else:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        if any(c["name"] == column for c in inspect(conn).get_columns(table)):
            return False
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        if (table, column) in _BACKFILL:
            source, value = _BACKFILL[table, column]
            rows = conn.execute(text(f"SELECT id, {source} FROM {table}")).all()  # noqa: S608
            for row_id, held in rows:
                conn.execute(
                    text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),  # noqa: S608
                    {"v": value(held), "id": row_id},
                )
        return True


def _is_concurrent_create_race(exc: IntegrityError | ProgrammingError) -> bool:
    """
    True for the specific concurrent-CREATE-TABLE race on Postgres's own catalog
    (pg_type/pg_class unique indexes), never for an unrelated integrity/programming
    error - narrow on purpose (F1.3: named gaps, not silent ones swallowing real schema
    defects).
    """
    msg = str(exc.orig if exc.orig else exc).lower()
    return "pg_type_typname_nsp_index" in msg or (
        "already exists" in msg and "duplicate key" in msg
    )


def _all_tables_present(engine) -> bool:
    """
    Every table this process's models declare already exists (the state a winning
    concurrent CREATE TABLE would have left behind).
    """
    existing = set(inspect(engine).get_table_names())
    expected = set(Base.metadata.tables.keys())
    return expected.issubset(existing)


def _safe_host(db_url: str) -> str:
    """Return the host part of a DB URL without credentials."""
    try:
        from urllib.parse import urlparse

        parsed = urlparse(db_url)
        return parsed.hostname or db_url[:40]
    except Exception:  # noqa: BLE001 - host is diagnostics only; fall back to a prefix
        return db_url[:40]


def _setup_pg_fts(engine) -> None:
    """
    Add a ``search_vector`` tsvector column to ``papers`` if absent, and create a GIN
    index on it.
    """
    with engine.begin() as conn:
        cols = {c["name"] for c in inspect(engine).get_columns("papers")}
        if "search_vector" not in cols:
            conn.execute(
                text(
                    "ALTER TABLE papers ADD COLUMN search_vector tsvector "
                    "GENERATED ALWAYS AS ("
                    "  to_tsvector('english', "
                    "coalesce(title,'') || ' ' || coalesce(abstract,''))"
                    ") STORED"
                )
            )
            log.info("Added search_vector column to papers (PostgreSQL FTS)")
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_papers_fts "
                "ON papers USING gin(search_vector)"
            )
        )


def _create_fts(engine) -> None:
    """Index the title and abstract of every paper for SQLite. The index holds no text
    of its own, and triggers keep it in step with the table."""
    drop = (
        "INSERT INTO papers_fts(papers_fts, rowid, title, abstract) "
        "VALUES ('delete', old.id, old.title, old.abstract);"
    )
    add = (
        "INSERT INTO papers_fts(rowid, title, abstract) "
        "VALUES (new.id, new.title, new.abstract);"
    )
    triggers = {
        "papers_fts_add": f"AFTER INSERT ON papers BEGIN {add} END",
        "papers_fts_drop": f"AFTER DELETE ON papers BEGIN {drop} END",
        "papers_fts_change": "AFTER UPDATE OF title, abstract ON papers "
        f"BEGIN {drop} {add} END",
    }
    with engine.begin() as conn:
        if inspect(conn).has_table("papers_fts"):
            return
        conn.exec_driver_sql(
            "CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(title, abstract, "
            "content='papers', content_rowid='id', tokenize='porter unicode61')"
        )
        for name, body in triggers.items():
            conn.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS {name} {body}")
        conn.exec_driver_sql("INSERT INTO papers_fts(papers_fts) VALUES ('rebuild')")


def _check_schema(engine, db_url: str) -> None:
    """Fail loudly at startup when an existing SQLite DB predates the schema."""
    if _is_postgres(engine):
        return

    inspector = inspect(engine)
    problems = []
    for table in Base.metadata.tables.values():
        if not inspector.has_table(table.name):
            continue
        have = {c["name"] for c in inspector.get_columns(table.name)}
        missing = {c.name for c in table.columns} - have
        if missing:
            problems.append(f"table {table.name!r} lacks column(s) {sorted(missing)}")
    if problems:
        raise RuntimeError(
            f"database {db_url!r} predates the current schema: "
            + "; ".join(problems)
            + ". Either point MIDDLEWARE_DB at a fresh file, or migrate a "
            "backed-up database to the current schema."
        )


def _ensure_implicit_project(engine) -> None:
    """``studies.project_id`` has to point at a row."""
    with Session(engine) as s:
        if s.get(Project, IMPLICIT_PROJECT_ID) is None:
            s.add(Project(id=IMPLICIT_PROJECT_ID, name="My project", slug="implicit"))
            try:
                s.commit()
            except IntegrityError:
                s.rollback()  # another process starting on this database made it
