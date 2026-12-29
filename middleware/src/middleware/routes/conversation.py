"""Conversation API routes."""

import logging
import secrets
from collections import defaultdict
from hashlib import sha256

import yaml
from fastapi import (
    FastAPI,
    HTTPException,
    Response,
)
from fastapi.responses import (
    StreamingResponse,
)
from protocol.measure_catalog import suggest_measures
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from middleware import (
    assistant,
    design_assistant,
    designs,
    study_plan,
)
from middleware.compiler import CompileResult
from middleware.db import (
    ApprovalEvent,
    Compilation,
    ConversationTurn,
    DesignMoveRow,
    Paper,
    ProtocolDraftRow,
    Study,
)
from middleware.evidence_mapping import evidence_export
from middleware.protocol_form import PlanError, form_moves
from middleware.route_helpers import (
    _sse,
    compile_study,
    draft_base_yaml,
    file_headers,
    store_compilation,
)
from middleware.routes.deps import ApiDeps
from middleware.schemas import (
    ApproveIn,
    ConversationTurnIn,
    ManualProtocolIn,
    MeasureSuggestionIn,
    MoveDecisionIn,
)

log = logging.getLogger("middleware.app")


DRAFT_REPLACED = (
    "This draft was changed in another window or by a co-researcher while "
    "the form was open, so your changes weren’t saved."
)


DRAFT_MOVED_ON = (
    "This draft changed in another window, so it wasn’t applied. Check the "
    "updated draft, then apply it."
)


def _draft_replaced(
    s: Session,
    study_id: str,
    base_id: str | None,
    current_yaml: str,
    moves: list[dict],
) -> bool:
    """Whether the draft a form was opened on is no longer the current one.

    Compared by content, so a recompile of the same plan (the page compiles after
    every decision) does not count as a change. A form opened before there was
    a draft is stale once any decision has been accepted."""
    if base_id is None:
        return any(move.get("status") == "accepted" for move in moves)
    base = s.get(Compilation, base_id)
    if base is None or base.study_id != study_id:
        return True
    if base.draft_yaml == current_yaml:
        return False
    return yaml.safe_load(base.draft_yaml or "null") != yaml.safe_load(
        current_yaml or "null"
    )


def _draft_json(comp: Compilation, result: CompileResult) -> dict:
    """The study's draft as the Protocol page and its review read it."""
    return {
        "compilationId": comp.id,
        "valid": result.valid,
        "errors": result.errors,
        "unresolved": result.unresolved,
        "warnings": result.warnings,
        "threats": result.threats,
        "suggested": result.suggested,
        "yaml": result.yaml,
        "protocol": result.draft,
        "unwritten": designs.unwritten(result.draft),
    }


def register(app: FastAPI, deps: ApiDeps):
    @app.post(
        "/studies/{study_id}/measure-suggestions",
        dependencies=[deps.study],
    )
    def measure_suggestions(study_id: str, body: MeasureSuggestionIn) -> dict:
        if not body.text.strip():
            raise HTTPException(422, "Describe the outcome you want to measure.")
        return {
            **suggest_measures(body.text, body.design, top_k=body.topK, typed=True),
            "requestId": body.requestId,
        }

    @app.get("/templates")
    def templates() -> list[dict]:
        """The study designs to start from, each with the protocol it makes."""
        return list(designs.catalogue())

    def _turn_json(
        turn: ConversationTurn, moves: list[DesignMoveRow], in_study: set[str]
    ) -> dict:
        """A turn as the page and the export read it."""
        return {
            "turnId": turn.id,
            "seq": turn.seq,
            "role": turn.role,
            "author": turn.author,
            "text": "" if turn.redacted else turn.text,
            "redacted": bool(turn.redacted),
            "moves": [
                {
                    "moveId": move.id,
                    "kind": move.kind,
                    "target": move.target,
                    "proposal": move.proposal,
                    "patch": move.patch,
                    "grounding": move.grounding,
                    "status": move.status,
                    "decidedBy": move.decided_by,
                    "decidedAt": move.decided_at,
                }
                for move in moves
            ],
            "questions": turn.questions or [],
            "recommendations": [
                {**paper, "inStudy": paper.get("ref") in in_study}
                for paper in turn.recommendations or []
            ],
            "source": turn.source,
        }

    def _papers_of(s: Session, study_id: str) -> set[str]:
        return set(s.scalars(select(Paper.paper_ref).where(Paper.study_id == study_id)))

    def _reply_json(
        s: Session, researcher: ConversationTurn, platform: ConversationTurn
    ) -> dict:
        moves = s.scalars(
            select(DesignMoveRow)
            .where(DesignMoveRow.turn_id == platform.id)
            .order_by(DesignMoveRow.seq)
        ).all()
        in_study = _papers_of(s, platform.study_id)
        return {
            "researcherTurnId": researcher.id,
            **_turn_json(platform, moves, in_study),
        }

    def _replay_turn(
        s: Session, study_id: str, body: ConversationTurnIn
    ) -> dict | None:
        if not body.requestId:
            return None
        researcher = s.scalar(
            select(ConversationTurn).where(
                ConversationTurn.study_id == study_id,
                ConversationTurn.request_id == body.requestId,
            )
        )
        if researcher is None:
            return None
        if researcher.text != body.text or researcher.author != body.author:
            raise HTTPException(
                409, "This request ID already belongs to another message."
            )
        platform = s.scalar(
            select(ConversationTurn).where(
                ConversationTurn.study_id == study_id,
                ConversationTurn.role == "platform",
                ConversationTurn.seq == researcher.seq + 1,
            )
        )
        if platform is None:
            raise HTTPException(
                409, "This message is still being processed. Try again."
            )
        return _reply_json(s, researcher, platform)

    @app.post(
        "/studies/{study_id}/conversation/turns",
        dependencies=[deps.study],
    )
    def append_turn(
        study_id: str,
        body: ConversationTurnIn,
        s: Session = deps.db,
    ) -> dict:
        """
        Append a researcher turn and generate the platform's grounded reply.
        """
        replay = _replay_turn(s, study_id, body)
        if replay is not None:
            return replay
        known_study = s.get(Study, study_id) is not None
        researcher = _prepare_turn(s, study_id, body)
        try:
            reply = design_assistant.respond(
                s,
                body.text,
                seq=researcher.seq + 1,
                study_id=study_id,
                client=assistant.make_design_client(),
            )
        except design_assistant.NoReply as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        return _save_turn(s, researcher, body, reply, known_study=known_study)

    def _prepare_turn(
        s: Session, study_id: str, body: ConversationTurnIn
    ) -> ConversationTurn:
        """Assign the expected sequence without starting a write transaction."""
        return ConversationTurn(
            id=secrets.token_hex(8),
            study_id=study_id,
            seq=deps.conversation_seq(s, study_id),
            role="researcher",
            author=body.author,
            text=body.text,
            retrieved_refs=[],
            created_at=deps.now(),
            request_id=body.requestId or None,
        )

    def _save_turn(
        s: Session,
        researcher: ConversationTurn,
        body: ConversationTurnIn,
        reply: dict,
        *,
        known_study: bool,
    ) -> dict:
        """Write the complete turn pair in one transaction after generation."""
        study_id, seq = researcher.study_id, researcher.seq
        # Start the write on a fresh snapshot, particularly on SQLite in WAL mode.
        s.rollback()
        replay = _replay_turn(s, study_id, body)
        if replay is not None:
            return replay
        s.add(researcher)
        try:
            s.flush()
            if known_study and s.get(Study, study_id, with_for_update=True) is None:
                raise HTTPException(
                    404, "The study was removed before the reply was saved."
                )
            return _persist_platform_turn(s, study_id, researcher, reply)
        except IntegrityError:
            s.rollback()
            replay = _replay_turn(s, study_id, body)
            if replay is not None:
                return replay
            if deps.conversation_seq(s, study_id) > seq:
                raise HTTPException(
                    409, "Another message was saved first. Send your message again."
                ) from None
            raise
        except HTTPException:
            s.rollback()
            raise

    def _persist_platform_turn(
        s: Session, study_id: str, researcher: ConversationTurn, reply: dict
    ) -> dict:
        """Persist the platform reply + its moves and return the wire shape."""
        platform = ConversationTurn(
            id=secrets.token_hex(8),
            study_id=study_id,
            seq=researcher.seq + 1,
            role="platform",
            author="Platform",
            text=reply["text"],
            retrieved_refs=reply["retrievedRefs"],
            recommendations=reply["recommendations"],
            questions=reply.get("questions") or [],
            created_at=deps.now(),
            source=reply["source"],
        )
        s.add(platform)
        for i, m in enumerate(reply["moves"]):
            s.add(
                DesignMoveRow(
                    id=f"{platform.id}:{m['moveId']}",
                    study_id=study_id,
                    turn_id=platform.id,
                    seq=i + 1,
                    kind=m["kind"],
                    target=m["target"],
                    proposal=m["proposal"],
                    patch=m["patch"],
                    grounding=m["grounding"],
                    status=m["status"],
                    decided_by="Assistant" if m["status"] == "accepted" else "",
                    decided_at=deps.now() if m["status"] == "accepted" else "",
                )
            )
        s.commit()
        return _reply_json(s, researcher, platform)

    @app.post(
        "/studies/{study_id}/conversation/turns/stream",
        dependencies=[deps.study],
    )
    def append_turn_streaming(
        study_id: str,
        body: ConversationTurnIn,
        s: Session = deps.streaming_db,
    ) -> StreamingResponse:
        """The same turn as ``POST .../turns``, streamed."""
        # While the HTTP status can still report a conflict.
        replay = _replay_turn(s, study_id, body)
        known_study = False
        if replay is None:
            known_study = s.get(Study, study_id) is not None

        def frames():
            try:
                if replay is not None:
                    yield _sse("done", replay)
                    return
                researcher = _prepare_turn(s, study_id, body)
                stream = design_assistant.respond_streaming(
                    s,
                    body.text,
                    seq=researcher.seq + 1,
                    study_id=study_id,
                    client=assistant.make_design_client(),
                )
                while True:
                    try:
                        event, said = next(stream)
                    except StopIteration as done:
                        reply = done.value
                        break
                    yield _sse(event, {"text": said})
                yield _sse(
                    "done",
                    _save_turn(s, researcher, body, reply, known_study=known_study),
                )
            except design_assistant.NoReply as exc:
                s.rollback()
                yield _sse("error", {"detail": str(exc), "status": exc.status})
            except HTTPException as exc:
                s.rollback()
                yield _sse("error", {"detail": exc.detail, "status": exc.status_code})
            except Exception:
                log.exception("streaming conversation turn failed")
                s.rollback()
                yield _sse(
                    "error",
                    {"detail": "The reply could not be saved. Please try again."},
                )

        return StreamingResponse(
            frames(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get(
        "/studies/{study_id}/conversation",
        dependencies=[deps.study],
    )
    def get_conversation(study_id: str, s: Session = deps.db) -> dict:
        turns = s.scalars(
            select(ConversationTurn)
            .where(ConversationTurn.study_id == study_id)
            .order_by(ConversationTurn.seq)
        ).all()
        moves_by_turn: dict[str, list] = defaultdict(list)
        for move in s.scalars(
            select(DesignMoveRow)
            .where(DesignMoveRow.study_id == study_id)
            .order_by(DesignMoveRow.seq)
        ):
            moves_by_turn[move.turn_id].append(move)
        in_study = _papers_of(s, study_id)
        return {
            "studyId": study_id,
            # Older conversations also hold why there was no reply.
            "turns": [
                _turn_json(t, moves_by_turn[t.id], in_study)
                for t in turns
                if t.source != "unavailable"
            ],
            # False when no language model is configured, so the start screen
            # can lead with the form instead of a chat that cannot answer.
            "assistantAvailable": assistant.make_client() is not None,
        }

    @app.post(
        "/studies/{study_id}/conversation/moves/{move_id}/decision",
        dependencies=[deps.study],
    )
    def decide_move(
        study_id: str, move_id: str, body: MoveDecisionIn, s: Session = deps.db
    ) -> dict:
        """Undo a change to the plan, or make it again."""
        move = s.get(DesignMoveRow, move_id)
        if move is None or move.study_id != study_id:
            raise HTTPException(
                404,
                "This change no longer exists. Reload the page to see the current "
                "conversation.",
            )
        move.status = body.status
        move.decided_by = body.decidedBy
        move.decided_at = deps.now()
        s.commit()
        return {"moveId": move_id, "status": body.status}

    @app.post(
        "/studies/{study_id}/quick-protocol",
        dependencies=[deps.study],
    )
    def create_quick_protocol(
        study_id: str, body: ManualProtocolIn, s: Session = deps.db
    ) -> dict:
        """Validate a bounded study checklist and compile it in one pass."""
        study = s.get(Study, study_id)
        # Current clients say which draft the form was opened on. For them a
        # missing study was deleted; older clients and direct API use may still
        # address a study that has no row (see authz).
        if study is None and "baseCompilationId" in body.model_fields_set:
            raise HTTPException(
                404,
                "This study was deleted, so the protocol wasn’t saved. "
                "Copy anything you want to keep, then go back to your studies.",
            )
        base_yaml = draft_base_yaml(s, study_id)
        previous_moves = deps.conversation_moves(s, study_id)
        revising_manual_entry = any(
            move.get("status") == "accepted"
            and (move.get("patch") or {}).get("manual") is True
            for move in previous_moves
        )
        compiled_now = compile_study(s, study_id, previous_moves, base_yaml)
        current = compiled_now.draft
        if "baseCompilationId" in body.model_fields_set and _draft_replaced(
            s, study_id, body.baseCompilationId, compiled_now.yaml, previous_moves
        ):
            raise HTTPException(409, DRAFT_REPLACED)
        try:
            move_specs = form_moves(study_id, body, current)
        except PlanError as err:
            raise HTTPException(422, str(err)) from err
        questions = [question.strip() for question in body.researchQuestions]
        measures = [measure.strip() for measure in body.measures]

        researcher = ConversationTurn(
            id=secrets.token_hex(8),
            study_id=study_id,
            seq=deps.conversation_seq(s, study_id),
            role="researcher",
            author="Researcher",
            text=(
                f"Updated the manual protocol: {questions[0]}"
                if revising_manual_entry
                else f"Protocol details entered manually: {questions[0]}"
            ),
            retrieved_refs=[],
            created_at=deps.now(),
        )
        s.add(researcher)
        s.flush()
        platform = ConversationTurn(
            id=secrets.token_hex(8),
            study_id=study_id,
            seq=researcher.seq + 1,
            role="platform",
            author="Platform",
            text="",  # Filled from the compilation result below.
            retrieved_refs=[],
            recommendations=[],
            created_at=deps.now(),
            source="scripted",
        )
        s.add(platform)
        s.flush()
        moves = []
        for index, spec in enumerate(move_specs, start=1):
            move_id = f"{platform.id}:quick-{index}"
            move = {
                "moveId": move_id,
                **spec,
                "grounding": [],
                "status": "accepted",
            }
            moves.append(move)
            s.add(
                DesignMoveRow(
                    id=move_id,
                    study_id=study_id,
                    turn_id=platform.id,
                    seq=index,
                    kind=spec["kind"],
                    target=spec["target"],
                    proposal=spec["proposal"],
                    patch=spec["patch"],
                    grounding=[],
                    status="accepted",
                    decided_by="Researcher",
                    decided_at=deps.now(),
                )
            )

        s.flush()
        all_moves = deps.conversation_moves(s, study_id)
        comp, result = store_compilation(s, study_id, all_moves, base_yaml, deps.now())
        platform.text = (
            "Saved as a draft."
            if result.valid and not result.unresolved
            else "Saved as a draft with open issues."
        )
        # One name: the form's study name is the study's name.
        title = body.title.strip()
        if study is not None and title and study.name != title:
            study.name = title
            study.updated_at = deps.now()
        s.commit()
        return {
            **_draft_json(comp, result),
            "selectedMeasures": measures,
            "participantDescription": body.participantDescription.strip(),
        }

    @app.post(
        "/studies/{study_id}/conversation/compile",
        dependencies=[deps.study],
    )
    def compile_conversation(study_id: str, s: Session = deps.db) -> dict:
        """Compile the study's accepted moves into a protocol draft diff."""
        moves = deps.conversation_moves(s, study_id)
        base_yaml = draft_base_yaml(s, study_id)
        comp, result = store_compilation(s, study_id, moves, base_yaml, deps.now())
        s.commit()
        return _draft_json(comp, result)

    @app.post(
        "/studies/{study_id}/conversation/approve",
        dependencies=[deps.study],
    )
    def approve_compilation(
        study_id: str,
        body: ApproveIn,
        s: Session = deps.db,
    ) -> dict:
        """Apply a compiled diff  -  the audited step."""
        comp = s.get(Compilation, body.compilationId)
        if comp is None or comp.study_id != study_id:
            raise HTTPException(
                404,
                "This draft no longer exists, so it wasn’t applied. Reload the "
                "page to see the current draft.",
            )
        if not comp.valid:
            raise HTTPException(
                409,
                "This draft still has problems, so it wasn’t applied. Fix the "
                "issues listed in Review protocol, then apply it.",
            )

        base_yaml = draft_base_yaml(s, study_id)
        if sha256(base_yaml.encode()).hexdigest() != comp.base_sha256:
            raise HTTPException(409, DRAFT_MOVED_ON)
        moves = deps.conversation_moves(s, study_id)
        verified = compile_study(s, study_id, moves, base_yaml)
        accepted_move_ids = [m["moveId"] for m in moves if m["status"] == "accepted"]
        if (
            not verified.valid
            or verified.yaml != comp.draft_yaml
            or accepted_move_ids != comp.move_ids
        ):
            raise HTTPException(409, DRAFT_MOVED_ON)

        s.add(
            ApprovalEvent(
                study_id=study_id,
                compilation_id=comp.id,
                approved_by=body.approvedBy,
                at=deps.now(),
            )
        )
        comp.applied_at = deps.now()
        plan = study_plan.plan_state(moves, base_yaml)
        study = s.get(Study, study_id)
        if study is not None and plan.said("title"):
            # One name, wherever it was given.
            study.name = plan.values["title"]
        draft = s.get(ProtocolDraftRow, study_id)
        if draft is None:
            draft = ProtocolDraftRow(study_id=study_id)
            s.add(draft)
        draft.yaml = comp.draft_yaml
        draft.compilation_id = comp.id
        draft.updated_at = deps.now()
        s.commit()
        return {"applied": True, "compilationId": comp.id}

    @app.get(
        "/studies/{study_id}/conversation/export",
        dependencies=[deps.study],
    )
    def download_design_history(
        study_id: str, response: Response, s: Session = deps.db
    ) -> dict:
        response.headers.update(file_headers(s, study_id, "design-history.json"))
        return export_elicitation(study_id, s)

    def export_elicitation(study_id: str, s: Session) -> dict:
        """
        The elicitation record: the full chain from idea to specification  -
        turns, moves + grounding, compilations, approvals, and the current draft  -
        captured by construction, not reconstructed.
        """
        conv = get_conversation(study_id, s)
        # Abstracts remain available in the live conversation, but are not
        # redistributed with its downloadable provenance record or kit.
        for turn in conv["turns"]:
            for recommendation in turn["recommendations"]:
                recommendation.pop("abstract", None)
        compilations = [
            {
                "compilationId": c.id,
                "valid": bool(c.valid),
                "moveIds": c.move_ids,
                "errors": c.errors,
                "appliedAt": c.applied_at or None,
            }
            for c in s.scalars(
                select(Compilation)
                .where(Compilation.study_id == study_id)
                .order_by(Compilation.created_at)
            )
        ]
        approvals = [
            {
                "compilationId": a.compilation_id,
                "approvedBy": a.approved_by,
                "at": a.at,
            }
            for a in s.scalars(
                select(ApprovalEvent).where(ApprovalEvent.study_id == study_id)
            )
        ]
        draft = s.get(ProtocolDraftRow, study_id)
        return {
            "studyId": study_id,
            "turns": conv["turns"],
            "compilations": compilations,
            "approvals": approvals,
            "currentDraft": draft.yaml if draft else "",
            "evidenceMaps": evidence_export(s, study_id),
        }

    return export_elicitation
