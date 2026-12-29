"""FastAPI ingestion service."""

import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import wraps
from hashlib import sha256
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    RedirectResponse,
    Response,
)
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from protocol.capture import (
    privacy_policy,
)
from sqlalchemy import func, or_, select, true, union
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware

from middleware import (
    auth,
    literature,
    preferences,
)
from middleware.db import (
    ConversationTurn,
    DesignMoveRow,
    EnrollmentToken,
    Event,
    MetricRow,
    ProtocolDraftRow,
    SessionAnnotation,
    SessionBlock,
    SessionOpen,
    Study,
    make_session_factory,
)
from middleware.evidence_routes import register_routes as register_evidence_routes
from middleware.example_study import is_example_study
from middleware.route_helpers import (
    Clock,
    _capture_payload,
    _ensure_study_row,
    _ProtocolCheck,
    is_expired,
)
from middleware.route_helpers import (
    _slug_from_text as _slug_from_text,
)
from middleware.route_helpers import (
    canonical_source as canonical_source,
)
from middleware.routes import (
    conversation,
    ingest,
    library,
    meta,
    participants,
    studies,
    study_data,
)
from middleware.routes import (
    preferences as preference_routes,
)
from middleware.routes.deps import ApiDeps
from middleware.settings import Settings

log = logging.getLogger(__name__)

GUIDE_ON_GITHUB = "https://github.com/idreesshaikh/StudyLoop/blob/main/docs"


class _SavingRoute(APIRoute):
    """Saves what a request changed before its thread is given back.

    FastAPI checks the answer in another thread before it closes the session.
    SQLite has one writer at a time: once every thread waited for that writer,
    none was left to finish it, and all of them failed after 30 seconds."""

    def __init__(self, path: str, endpoint, **options) -> None:
        @wraps(endpoint)
        def saving(**values):
            answer = endpoint(**values)
            if isinstance(session := values.get("s"), Session):
                session.commit()
            return answer

        super().__init__(path, saving, **options)


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or Settings()
    clock = clock or (lambda: datetime.now(UTC))
    preferences.load(settings.preferences)
    web_index = settings.spa_dist / "index.html"
    if not web_index.is_file() and settings.spa_required:
        raise FileNotFoundError(
            f"Platform build missing: {web_index}. "
            "Run npm --prefix platform run build, or set "
            "MIDDLEWARE_API_ONLY=1 for API-only operation."
        )
    web_hash = sha256()
    if web_index.is_file():
        for asset in sorted(settings.spa_dist.rglob("*")):
            if asset.is_file():
                web_hash.update(str(asset.relative_to(settings.spa_dist)).encode())
                web_hash.update(asset.read_bytes())
        log.info(
            "Serving platform from %s (build sha256 %s)",
            settings.spa_dist,
            web_hash.hexdigest(),
        )
    else:
        log.warning("API-only mode: platform build missing at %s", web_index)
    session_factory = make_session_factory(settings.db_url)

    protocol_doc = None
    if settings.protocol_path is not None:
        from protocol.loader import load_protocol

        protocol_doc = load_protocol(settings.protocol_path)
    check = _ProtocolCheck(protocol_doc)

    def _resolve_study_protocol(s: Session, study_id: str) -> dict | None:
        """
        Resolve a study's protocol: the compiled draft, then the boot protocol (the
        single-facilitator fallback for a study never taken through the design
        conversation).
        """
        import yaml

        draft = s.get(ProtocolDraftRow, study_id)
        if draft is not None and draft.yaml:
            return yaml.safe_load(draft.yaml)
        if protocol_doc is not None and protocol_doc["study"]["id"] == study_id:
            return protocol_doc
        return None

    if check.study_id is not None:
        with session_factory() as s:
            _ensure_study_row(s, check.study_id, protocol_doc)
            s.commit()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop = None
        if settings.library:
            stop = literature.keep_current(session_factory)
        try:
            yield
        finally:
            if stop is not None:
                stop.set()

    app = FastAPI(
        title="Study ingestion middleware", version="0.1.0", lifespan=lifespan
    )
    app.router.route_class = _SavingRoute
    # Tells this server from one that had the same address before.
    app.state.instance = uuid4().hex

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, exc: RequestValidationError):
        # Echoing raw input can itself fail JSON serialization (unpaired
        # surrogates, NaN/Infinity). Keep the useful field and error explanation.
        detail = [
            {key: error[key] for key in ("type", "loc", "msg") if key in error}
            for error in exc.errors()
        ]
        return Response(
            json.dumps({"detail": detail}),
            status_code=422,
            media_type="application/json",
        )

    def open_session() -> Session:
        session = session_factory()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    db = Depends(open_session, scope="function")

    def now() -> str:
        return clock().isoformat(timespec="milliseconds")

    verify = auth.verifier_from_settings(settings)

    def researcher(authorization: str = Header(default="")) -> None:
        verify(authorization)

    def study_access(study_id: str, authorization: str = Header(default="")) -> None:
        verify(authorization)
        s = session_factory()
        try:
            if s.scalar(select(Study.id).where(Study.id == study_id)) is None:
                raise HTTPException(404, studies.STUDY_GONE)
        finally:
            s.close()

    def _session_scope(study_id: str):
        """
        A predicate for "this session_id belongs to this study".

        Sessions are attributed through ``SessionOpen``/``SessionBlock``; events
        and metric rows carry only a ``session_id``, so any query that reads
        them per-study MUST go through this. `/studies/{id}/status` did not, and
        returned every session in the database for whichever study was asked  -
        one project's Data tab listing another's participants. Shared by both
        readers so they cannot drift apart again.

        Simulated sessions are the example study's alone: no other study's
        reads, estimates or exports ever contain one.
        """
        scoped = union(
            select(SessionOpen.session_id).where(SessionOpen.study_id == study_id),
            select(SessionBlock.session_id).where(SessionBlock.study_id == study_id),
        )
        # Only the study a protocol-loaded server was started for adopts them.
        adopt_unattributed = check.study_id == study_id
        mapped = union(select(SessionOpen.session_id), select(SessionBlock.session_id))
        synthetic = union(
            select(Event.session_id).where(Event.payload["synthetic"].as_boolean()),
            select(MetricRow.session_id).where(MetricRow.row["synthetic"].as_boolean()),
            # Older seed sessions remain synthetic even after seed paths are removed.
            select(SessionBlock.session_id).where(
                SessionBlock.session_id.in_([f"S-sample-{i:03d}" for i in range(1, 12)])
            ),
        )

        def in_this_study(column):
            here = column.in_(scoped)
            predicate = or_(here, column.notin_(mapped)) if adopt_unattributed else here
            if is_example_study(study_id):
                return predicate
            return predicate & column.notin_(synthetic)

        return in_this_study

    def _joined_rows(
        s: Session,
        study_id: str,
        types: list[str] | None = None,
    ) -> list[dict]:
        """Join events and metrics belonging to this study, for every export.

        ``types`` leaves out the events of any other type; metrics always come.
        """
        in_this_study = _session_scope(study_id)
        raw_code = privacy_policy(_resolve_study_protocol(s, study_id) or {})["rawCode"]
        rows = [
            {
                "source": e.source,
                "ts": e.ts,
                "sessionId": e.session_id,
                "participantId": e.participant_id,
                "condition": e.condition,
                "taskId": e.task_id,
                "schemaVersion": e.v,
                "type": e.type,
                "seq": e.seq,
                "flags": e.flags,
                "payload": _capture_payload(e.payload, raw_code),
            }
            # Columns, not objects: a large study has hundreds of thousands of events.
            for e in s.execute(
                select(*Event.__table__.columns).where(
                    in_this_study(Event.session_id),
                    Event.type.in_(types) if types else true(),
                )
            )
        ] + [
            {
                "source": "metrics",
                "ts": m.timestamp,
                "sessionId": m.session_id,
                "participantId": m.participant_id,
                "condition": m.condition,
                "taskId": m.task_id,
                "schemaVersion": m.schema_version,
                "type": m.table,
                "seq": None,
                "flags": m.flags,
                "payload": m.row,
            }
            for m in s.scalars(
                select(MetricRow).where(in_this_study(MetricRow.session_id))
            )
        ]
        annotations = {
            a.session_id: a
            for a in s.scalars(
                select(SessionAnnotation).where(SessionAnnotation.study_id == study_id)
            )
        }
        for row in rows:
            annotation = annotations.get(row["sessionId"])
            if annotation:
                row["pilot"] = bool(annotation.pilot)
                row["inclusionDecision"] = annotation.decision
                if annotation.pilot:
                    row["flags"] = [*row["flags"], "pilot"]
        rows.sort(key=lambda r: (r["ts"], r["source"], r["seq"] or 0))
        return rows

    def resolve_credential(s: Session, authorization: str):
        """
        Return the ``EnrollmentToken`` for a valid Bearer session credential, else
        ``None``.
        """

        if not authorization.startswith("Bearer "):
            return None
        cred = authorization.removeprefix("Bearer ").strip()
        if not cred:
            return None
        try:
            row = s.scalar(
                select(EnrollmentToken).where(EnrollmentToken.credential == cred)
            )
            if row is None or row.revoked_at:
                return None
            # A session credential is minted at pairing and stays valid for that
            # participant's sessions, even a long one that crosses the link's
            # 30-day recruitment expiry. Expiry only retires unredeemed links.
            if row.redeemed_at is None and is_expired(row.expires_at, clock()):
                return None
            return row
        except Exception:  # noqa: BLE001 - never 500 an ingest batch
            # A DB/infra error here (SQLite lock, I/O error, any SQLAlchemy error) must
            # never surface as a 500 that drops the whole ingest batch - degrade to the
            # already-correct "bearer present but unresolved" path.
            return None

    def _conversation_seq(s: Session, study_id: str) -> int:
        last = s.scalar(
            select(func.max(ConversationTurn.seq)).where(
                ConversationTurn.study_id == study_id
            )
        )
        return (last or 0) + 1

    def _conversation_moves(s: Session, study_id: str) -> list[dict]:
        """Return the ordered move ledger used for compilation and verification."""
        return [
            {
                "moveId": mv.id,
                "kind": mv.kind,
                "target": mv.target,
                "proposal": mv.proposal,
                "patch": mv.patch,
                "grounding": mv.grounding,
                "status": mv.status,
                "decidedBy": mv.decided_by,
                "decidedAt": mv.decided_at,
            }
            for mv in s.scalars(
                select(DesignMoveRow)
                .join(ConversationTurn, DesignMoveRow.turn_id == ConversationTurn.id)
                .where(DesignMoveRow.study_id == study_id)
                .order_by(ConversationTurn.seq, DesignMoveRow.seq)
            )
        ]

    deps = ApiDeps(
        settings=settings,
        session_factory=session_factory,
        check=check,
        protocol_loaded=lambda: protocol_doc is not None,
        web_index=web_index,
        web_hash=web_hash,
        db=db,
        streaming_db=Depends(open_session),
        now=now,
        resolve_credential=resolve_credential,
        session_scope=_session_scope,
        researcher=Depends(researcher),
        study=Depends(study_access),
        resolve_study_protocol=_resolve_study_protocol,
        joined_rows=_joined_rows,
        conversation_moves=_conversation_moves,
        clock=clock,
        export_elicitation=lambda *args, **kwargs: export_elicitation(*args, **kwargs),
        conversation_seq=_conversation_seq,
    )

    ingest.register(app, deps)

    study_data.register(app, deps)

    library.register(app, deps)

    meta.register(app, deps)

    preference_routes.register(app, deps)

    export_elicitation = conversation.register(app, deps)

    studies.register(app, deps)

    participants.register(app, deps)

    register_evidence_routes(
        app, db, deps.study, now, _conversation_seq, _conversation_moves
    )
    from middleware.planner_routes import register_routes as register_planner_routes

    register_planner_routes(
        app,
        db,
        deps.study,
        _resolve_study_protocol,
        _joined_rows,
        now,
    )

    if (settings.guide_dist / "index.html").is_file():
        guide = StaticFiles(directory=settings.guide_dist, html=True)
        app.mount("/guide", guide, name="guide")
    else:

        @app.get("/guide/{page:path}", include_in_schema=False)
        def guide_on_github(page: str) -> Response:
            """The same page of the guide, where it can be read without building it."""
            name = page.strip("/")
            name = {"": "index", "platform": "platform/index"}.get(name, name)
            return RedirectResponse(f"{GUIDE_ON_GITHUB}/{name}.md")

    dist = settings.spa_dist
    index_html = dist / "index.html"
    if index_html.is_file():
        _no_store = {"Cache-Control": "no-cache"}

        def _shell() -> FileResponse:
            return FileResponse(index_html, headers=_no_store)

        # Every route App.tsx renders. A path missing here would 404 on the
        # server for a refresh or bookmark even though the client router handles
        # it from a soft navigation.
        for client_route in (
            "/",
            "/home",
            "/repertoire",
            "/settings",
            "/signin",
            "/studies/{study_id}",
        ):
            app.get(client_route, include_in_schema=False)(_shell)

        class _AppFiles(StaticFiles):
            """Static files, plus the app shell for an unknown *browser* path.

            A page request for a URL the server does not know gets the app, which
            renders its own "not found" page (status 404), never raw JSON. API
            clients (no ``text/html`` in Accept) and missing assets (a path with
            a file extension) still get a plain 404.
            """

            async def get_response(self, path: str, scope):  # type: ignore[override]
                try:
                    response = await super().get_response(path, scope)
                except StarletteHTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    response = None
                if response is not None and response.status_code != 404:
                    return response
                accept = dict(scope["headers"]).get(b"accept", b"").decode()
                if "text/html" in accept and "." not in path.rsplit("/", 1)[-1]:
                    return FileResponse(index_html, status_code=404, headers=_no_store)
                if response is None:
                    raise StarletteHTTPException(404)
                return response

        app.mount(
            "/",
            GZipMiddleware(
                _AppFiles(directory=dist), minimum_size=1000, compresslevel=6
            ),
            name="platform",
        )

    return app
