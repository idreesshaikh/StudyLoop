"""The researcher's studies: list, create, rename and delete."""

import copy
from functools import lru_cache

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select, union, union_all
from sqlalchemy.orm import Session

from middleware.db import (
    ApprovalEvent,
    Compilation,
    ConversationTurn,
    DesignMoveRow,
    EnrollmentToken,
    Event,
    EvidenceMapRow,
    MetricRow,
    Paper,
    PaperEdge,
    PaperLink,
    ProtocolDraftRow,
    RecipeRun,
    SessionAnnotation,
    SessionBlock,
    SessionOpen,
    Study,
    StudyAuditRecord,
    StudyPlan,
    StudyWorkspace,
    insert,
)
from middleware.route_helpers import _slug_from_text
from middleware.routes.deps import ApiDeps
from middleware.schemas import UnicodeText
from middleware.study_file import read_study_file

_NAME_TEXT = TypeAdapter(UnicodeText)
STUDY_GONE = "This study no longer exists. It may have been deleted."

# One limit for every way a study gets its name: created, renamed, or saved as
# the protocol's title.
STUDY_NAME_MAX = 160


def study_name_problem(name: str) -> str | None:
    """The sentence a researcher sees for an unusable study name, or None."""
    if not name:
        return "Enter a name for the study."
    if len(name) > STUDY_NAME_MAX:
        return (
            f"Study names can be up to {STUDY_NAME_MAX} characters. "
            "Shorten the name and try again."
        )
    return None


@lru_cache(maxsize=512)
def _parsed(text: str) -> object:
    """A stored protocol as data, cached by its text so a list stays cheap."""
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _draft_state(
    applied: ProtocolDraftRow | None,
    applied_moves: list[str] | None,
    latest: list[tuple[str, str, list[str]]],
    has_seed: bool,
    has_boot_protocol: bool,
) -> str:
    """Where the current draft stands against the applied protocol.

    The current draft is the study's newest compilation: the page compiles after
    every decision, so it follows the accepted moves. The same decisions as the
    applied compilation mean nothing changed, even when a newer server words or
    fills in the document differently. Otherwise the YAML text is compared, and
    only when that differs the parsed documents.
    A compilation of no decisions (the page compiles on opening) is not a draft.
    """
    if applied is not None and applied.yaml:
        if not latest or any(cid == applied.compilation_id for cid, _, _ in latest):
            return "applied"
        for _, draft, moves in latest:
            if draft == applied.yaml or (moves and moves == applied_moves):
                return "applied"
            mine = _parsed(draft)
            if mine is not None and mine == _parsed(applied.yaml):
                return "applied"
        return "changed"
    decided = any(moves for _, _, moves in latest)
    if has_boot_protocol:
        return "changed" if decided else "applied"
    return "draft" if decided or has_seed else "none"


def _latest_activity(s: Session, study_ids: list[str]) -> dict[str, str]:
    """The newest timestamp anything in each study carries, in one query.

    Compilations are left out: the page makes one each time it opens, which edits
    nothing. Event rows are left out: a session that starts records a session open, and
    scanning raw events for a list of studies would cost far more."""
    sources = [
        (Study.id, Study.updated_at),
        (ConversationTurn.study_id, ConversationTurn.created_at),
        (DesignMoveRow.study_id, DesignMoveRow.decided_at),
        (ProtocolDraftRow.study_id, ProtocolDraftRow.updated_at),
        (EnrollmentToken.study_id, EnrollmentToken.created_at),
        (EnrollmentToken.study_id, EnrollmentToken.revoked_at),
        (SessionOpen.study_id, SessionOpen.opened_at),
        (StudyPlan.study_id, StudyPlan.created_at),
        (SessionAnnotation.study_id, SessionAnnotation.updated_at),
    ]
    stamps = union_all(
        *(
            select(key.label("study_id"), func.max(at).label("at"))
            .where(key.in_(study_ids), at.is_not(None), at != "")
            .group_by(key)
            for key, at in sources
        )
    ).subquery()
    rows = s.execute(
        select(stamps.c.study_id, func.max(stamps.c.at)).group_by(stamps.c.study_id)
    ).all()
    return {study_id: at for study_id, at in rows if at}


def summaries(s: Session, studies: list[Study], deps: ApiDeps) -> list[dict]:
    """Summaries for many studies with a fixed number of queries."""
    ids = [study.id for study in studies]
    if not ids:
        return []
    applied = {
        row.study_id: row
        for row in s.scalars(
            select(ProtocolDraftRow).where(ProtocolDraftRow.study_id.in_(ids))
        )
    }
    newest = (
        select(Compilation.study_id, func.max(Compilation.created_at).label("at"))
        .where(Compilation.study_id.in_(ids))
        .group_by(Compilation.study_id)
        .subquery()
    )
    latest: dict[str, list[tuple[str, str, list[str]]]] = {}
    for study_id, comp_id, draft, move_ids in s.execute(
        select(
            Compilation.study_id,
            Compilation.id,
            Compilation.draft_yaml,
            Compilation.move_ids,
        ).join(
            newest,
            (Compilation.study_id == newest.c.study_id)
            & (Compilation.created_at == newest.c.at),
        )
    ):
        latest.setdefault(study_id, []).append((comp_id, draft or "", move_ids or []))
    applied_moves = dict(
        s.execute(
            select(Compilation.id, Compilation.move_ids).where(
                Compilation.id.in_([row.compilation_id for row in applied.values()])
            )
        ).all()
    )
    activity = _latest_activity(s, ids)
    out = []
    for study in studies:
        row = applied.get(study.id)
        has_applied = row is not None and bool(row.yaml)
        # Only a study with no applied row can fall back to the boot protocol,
        # and that lookup reads no YAML.
        boot = not has_applied and deps.resolve_study_protocol(s, study.id) is not None
        name = study.name or ""
        if not name and has_applied:
            title = ((_parsed(row.yaml) or {}).get("study") or {}).get("title")
            name = title if isinstance(title, str) else ""
        elif not name and boot:
            protocol = deps.resolve_study_protocol(s, study.id) or {}
            title = (protocol.get("study") or {}).get("title")
            name = title if isinstance(title, str) else ""
        out.append(
            {
                "id": study.id,
                # The name typed at creation; older studies fall back to the
                # applied protocol's title, and the client to the id as words.
                "name": name,
                "hasProtocol": has_applied or boot,
                "draftState": _draft_state(
                    row,
                    applied_moves.get(row.compilation_id) if row else None,
                    latest.get(study.id, []),
                    bool(study.seed_protocol),
                    boot,
                ),
                "updatedAt": activity.get(study.id),
            }
        )
    return out


def _name_from_body(body: dict) -> str:
    try:
        return _NAME_TEXT.validate_python(body.get("name", "")).strip()
    except ValidationError as exc:
        raise HTTPException(
            422, "Study names must be text. Check the name and try again."
        ) from exc


# The corpus study is never a target (it isn't a project study).
_STUDY_SCOPED = (
    Paper,
    PaperEdge,
    PaperLink,
    RecipeRun,
    EnrollmentToken,
    DesignMoveRow,
    ConversationTurn,
    ApprovalEvent,
    Compilation,
    ProtocolDraftRow,
    EvidenceMapRow,
    SessionBlock,
    SessionOpen,
    SessionAnnotation,
    StudyPlan,
    StudyAuditRecord,
    StudyWorkspace,
)


def _delete_study_scoped_rows(s: Session, study_id: str) -> None:
    # Capture is keyed by session, not study. Resolve ownership before deleting
    # its mappings; never infer it from a participant or a name prefix.
    owned = union(
        select(SessionOpen.session_id).where(SessionOpen.study_id == study_id),
        select(SessionBlock.session_id).where(SessionBlock.study_id == study_id),
    )
    shared = union(
        select(SessionOpen.session_id).where(SessionOpen.study_id != study_id),
        select(SessionBlock.session_id).where(SessionBlock.study_id != study_id),
    )
    for model in (Event, MetricRow):
        s.execute(
            model.__table__.delete().where(
                model.session_id.in_(owned), model.session_id.not_in(shared)
            )
        )
    for model in _STUDY_SCOPED:
        s.execute(model.__table__.delete().where(model.study_id == study_id))


def _open_the_list(accept: str = Header("")) -> None:
    """A study's address cut back to ``/studies`` in a browser opens the list."""
    if "text/html" in accept:
        raise HTTPException(303, headers={"Location": "/home"})


def register(app: FastAPI, deps: ApiDeps) -> None:
    @app.get("/studies", dependencies=[Depends(_open_the_list), deps.researcher])
    def list_studies(s: Session = deps.db) -> list[dict]:
        """Every study, for the study list."""
        return summaries(s, list(s.scalars(select(Study))), deps)

    @app.get("/studies/{study_id}/summary", dependencies=[deps.study])
    def study_summary(study_id: str, s: Session = deps.db) -> dict:
        """Return the small amount of study metadata needed by its workspace."""
        return summaries(s, [s.get(Study, study_id)], deps)[0]

    @app.post("/studies", dependencies=[deps.researcher])
    def create_study(body: dict, s: Session = deps.db) -> dict:
        """Start a study: empty, from a protocol, or from another study's file."""
        name = _name_from_body(body)
        seed = body.get("protocol")
        if "studyFile" in body:
            seed = read_study_file(body["studyFile"])
            name = name or seed["study"]["title"].strip()[:STUDY_NAME_MAX]
        base = _slug_from_text(name, 40) if name else ""
        if len(name) > STUDY_NAME_MAX:
            raise HTTPException(400, study_name_problem(name))
        base = base or "study"
        if seed is not None and (
            not isinstance(seed, dict)
            or not isinstance(seed.get("study"), dict)
            or not isinstance(seed.get("researchQuestions"), list)
            or not all(isinstance(rq, dict) for rq in seed["researchQuestions"])
        ):
            raise HTTPException(
                422,
                "protocol must be a compiled protocol: an object with "
                "study and researchQuestions",
            )
        if seed is not None:
            seed = copy.deepcopy(seed)
            seed["study"]["title"] = name

        study_id = base
        suffix = 1
        while True:
            seed_yaml = None
            if seed is not None:
                # The starting draft must carry the ID that was actually reserved.
                seed["study"]["id"] = study_id
                seed_yaml = yaml.safe_dump(seed, sort_keys=False)
            # Reserve the ID with the insert. A separate availability lookup
            # lets concurrent requests choose the same ID before either writes.
            created = s.scalar(
                insert(s, Study)
                .values(
                    id=study_id,
                    name=name or None,
                    seed_protocol=seed_yaml,
                    updated_at=deps.now(),
                )
                .on_conflict_do_nothing(index_elements=[Study.id])
                .returning(Study.id)
            )
            if created is not None:
                return {"id": created}
            suffix += 1
            study_id = f"{base}-{suffix}"

    @app.patch("/studies/{study_id}", dependencies=[deps.study])
    def rename_study(study_id: str, body: dict, s: Session = deps.db) -> dict:
        """Give a study another name. The protocol's title follows the next time
        the protocol is saved, which starts from this name."""
        name = _name_from_body(body)
        problem = study_name_problem(name)
        if problem:
            raise HTTPException(422, problem)
        study = s.get(Study, study_id, with_for_update=True)
        if study is None:
            raise HTTPException(404, STUDY_GONE)
        if study.name != name:
            study.name = name
            study.updated_at = deps.now()
            s.flush()
        return summaries(s, [study], deps)[0]

    @app.delete("/studies/{study_id}", dependencies=[deps.study])
    def delete_study(study_id: str, s: Session = deps.db) -> dict:
        """Delete a study and everything in it."""
        study = s.get(Study, study_id, with_for_update=True)
        if study is None:
            raise HTTPException(404, STUDY_GONE)
        _delete_study_scoped_rows(s, study_id)
        s.delete(study)
        s.flush()
        return {"deleted": study_id}
