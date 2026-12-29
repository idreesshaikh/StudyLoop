"""Participants API routes."""

import logging
import re
import secrets
from collections import Counter
from datetime import UTC, timedelta
from hashlib import sha256
from itertools import groupby, zip_longest
from pathlib import Path

import yaml
from fastapi import (
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import (
    Response,
)
from protocol.assignment import (
    FIRST_PILOT,
    LAST_PILOT,
    Block,
    arms,
    cycle_length,
    existing_groups,
    is_pilot,
    sessions_given,
    sessions_per_participant,
    without_group,
)
from protocol.capture import gives_links
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from middleware import (
    compiler,
    enrollment,
    workspace,
)
from middleware.db import (
    Compilation,
    ConversationTurn,
    DesignMoveRow,
    EnrollmentToken,
    Event,
    MetricRow,
    ProtocolDraftRow,
    SessionAnnotation,
    SessionBlock,
    SessionOpen,
    StudyAuditRecord,
    StudyWorkspace,
)
from middleware.example_study import is_example_study
from middleware.route_helpers import draft_base_yaml, is_expired, store_compilation
from middleware.routes.deps import ApiDeps
from middleware.routes.ingest import import_times
from middleware.schemas import (
    MintTokensIn,
    RedeemIn,
    ToggleIn,
)

log = logging.getLogger("middleware.app")

_ILLUSTRATIVE_LINKS = (
    "Synthetic example links are illustrative. "
    "Create a separate study for live capture."
)


def _require_live_links(study_id: str, request: Request) -> None:
    # The seed calls real routes on its private in-process app. There is no
    # request header, parameter or environment switch for this internal mode.
    if is_example_study(study_id) and not getattr(
        request.app.state, "seeding_example", False
    ):
        raise HTTPException(409, _ILLUSTRATIVE_LINKS)


# Between-subjects groups never differ by more than this many links (while no
# unused link is revoked). Within it the draw stays random, so the next condition can
# be predicted only when the groups are this far apart.
MAX_GROUP_GAP = 2


def balanced_draw(conditions: list[str], counts: dict[str, int]) -> str:
    """One condition at random, favouring the smaller groups.

    A condition already ``MAX_GROUP_GAP`` links ahead of the smallest group
    cannot be drawn; a condition behind the largest counts twice. This keeps
    small studies close to equal without making the sequence predictable, as
    fixed blocks would. Every draw goes through ``secrets.choice``.
    """
    sizes = [counts.get(c, 0) for c in conditions]
    low, high = min(sizes), max(sizes)
    pool = []
    for condition, size in zip(conditions, sizes, strict=True):
        if size - low >= MAX_GROUP_GAP:
            continue
        pool.extend([condition] * (2 if size < high else 1))
    return secrets.choice(pool or conditions)


def sessions_of(protocol: dict | None, index: int, condition: str = "") -> list[dict]:
    """A participant's sessions in order, each one task in one condition. Where people
    differ in their conditions, who wasn't given ``condition`` gets it when StudyGaze
    records them: until then, a session says only what is the same for everybody."""
    from protocol.errors import ProtocolError

    groups = [own for own in arms(protocol or {}).values() if own]
    given = [condition] if condition else [own[0] for own in groups] or [""]
    try:
        each = [sessions_given(protocol or {}, index, one or None) for one in given]
    except ProtocolError:
        return [{"condition": condition, "taskId": "", "task": ""}]
    names = {} if condition else without_group(protocol)
    titles = {t["id"]: t.get("title", "") for t in protocol.get("tasks") or []}

    def same(values: list[str]) -> str:
        return values[0] if len(set(values)) == 1 else ""

    out = []
    for blocks in zip_longest(*each, fillvalue=Block(0, "", "")):
        task = same([b.task_id for b in blocks])
        ours = same([names.get(b.condition, b.condition) for b in blocks])
        out.append({"condition": ours, "taskId": task, "task": titles.get(task, "")})
    return out


def _design(protocol: dict | None) -> str | None:
    return ((protocol or {}).get("participants") or {}).get("design")


def condition_order(protocol: dict | None, row) -> list[str]:
    """Every condition in the order this participant meets them."""
    sessions = sessions_of(protocol, row.participant_index or 0, row.condition)
    return [condition for condition, _ in groupby(s["condition"] for s in sessions)]


NO_PROTOCOL_FOR_CAPTURE = (
    "This study has no protocol applied yet, so there are no capture settings. "
    "Apply a protocol first."
)
NO_PROTOCOL_FOR_LINKS = (
    "This study has no protocol applied yet, so links can’t be created. "
    "Apply a protocol first."
)


def register(app: FastAPI, deps: ApiDeps):
    @app.post(
        "/studies/{study_id}/enrollment/tokens",
        dependencies=[deps.study],
    )
    def mint_enrollment_tokens(
        study_id: str,
        body: MintTokensIn,
        request: Request,
        s: Session = deps.db,
    ) -> list[dict]:
        from protocol.errors import ProtocolError

        _require_live_links(study_id, request)
        protocol = deps.resolve_study_protocol(s, study_id)
        if protocol is None:
            raise HTTPException(404, NO_PROTOCOL_FOR_LINKS)
        if not gives_links(protocol):
            raise HTTPException(
                409,
                "StudyGaze records this study, so nobody needs a link. Import its "
                "export to add its participants.",
            )
        if body.grain not in {"participant", "session"}:
            raise HTTPException(
                400, "Choose whether each link is for a participant or a session."
            )
        if body.count < 1 or body.count > 100:
            raise HTTPException(400, "Create between 1 and 100 links at a time.")
        # Every link is a new participant, so a second single-session link would
        # split one person's sessions between two.
        sessions = sessions_per_participant(protocol)
        if body.grain == "session" and sessions > 1:
            raise HTTPException(
                409,
                f"Each participant has {sessions} sessions in this study, and a "
                "new link is a new participant. Create one link per participant.",
            )
        conditions = protocol["conditions"]
        groups = arms(protocol)
        existing = s.scalars(
            select(EnrollmentToken).where(EnrollmentToken.study_id == study_id)
        ).all()
        dropped = None
        pilot = body.pilot
        if body.replaces is not None:
            dropped = next((x for x in existing if x.id == body.replaces), None)
            if dropped is None:
                raise HTTPException(404, "This participant isn’t in the study.")
            if body.count != 1:
                raise HTTPException(400, "Replace one participant at a time.")
            if dropped.revoked_at:
                raise HTTPException(
                    409, f"{dropped.participant_id}’s link is already revoked."
                )
            if _design(protocol) == "between-subjects":
                raise HTTPException(
                    409,
                    "Each participant has one condition in this study, so there is no "
                    "order to pass on. Create a new link instead.",
                )
            pilot = is_pilot(dropped.participant_id)
        if existing_groups(protocol) and dropped is None:
            if body.condition not in groups:
                raise HTTPException(422, "Choose the group these participants are in.")
        elif body.condition is not None:
            raise HTTPException(
                400, "This study gives each participant their condition itself."
            )
        # Pilots are numbered on their own, so the study itself starts at P01 with
        # the first place in the order, however many people tried it out first.
        same_kind = [x for x in existing if is_pilot(x.participant_id) == pilot]
        taken = {x.participant_index for x in same_kind}
        # A place in the order follows from the number, in StudyGaze too. So a
        # replacement takes the next free number with the dropped one's place, and
        # later links fill any numbers it passed over.
        step = cycle_length(protocol) if dropped else 1
        free = [
            n
            for n in (
                range(FIRST_PILOT - 1, LAST_PILOT) if pilot else range(FIRST_PILOT - 1)
            )
            if n not in taken
            and (dropped is None or (n - dropped.participant_index) % step == 0)
        ]
        if len(free) < body.count:
            raise HTTPException(
                409,
                f"This study has room for {len(free)} more "
                f"{'pilot ' if pilot else ''}{'link' if len(free) == 1 else 'links'}.",
            )
        start = free[0]
        # Group sizes for the balanced draw: links that can still enroll
        # someone, and links whose participant already recorded something. A
        # revoked or expired link nobody recorded with frees its place. Without
        # StudyCode a link is never opened, so it expires although it was used.
        now = deps.clock()
        lapsed = {
            link.id
            for link in same_kind
            if link.revoked_at
            or (not link.redeemed_at and is_expired(link.expires_at, now))
        }
        used = [link.participant_id for link in same_kind if link.id in lapsed]
        recorded = (
            set(
                s.scalars(
                    select(Event.participant_id)
                    .where(
                        deps.session_scope(study_id)(Event.session_id),
                        Event.participant_id.in_(used),
                    )
                    .distinct()
                )
            )
            if used
            else set()
        )
        group_of = {
            condition: name for name, own in groups.items() for condition in own
        }
        group_sizes = Counter(
            group_of.get(link.condition)
            for link in same_kind
            if link.id not in lapsed or link.participant_id in recorded
        )
        try:
            for own in groups.values():
                sessions_given(protocol, start, own[0])
        except ProtocolError as exc:
            raise HTTPException(
                409,
                "Links can’t be created because some condition has no task it "
                "can run. In the protocol, make sure every condition has at least one "
                f"task, then apply the protocol again. ({exc})",
            ) from exc
        base = str(request.base_url).rstrip("/")
        out = []
        if dropped is not None:
            dropped.revoked_at = deps.now()
        for index in free[: body.count]:
            # Where people differ in their conditions, the group is drawn when the link
            # is created and stays readable from EnrollmentToken.condition. Redemption
            # and later sessions reuse it, so opening links in another order cannot
            # reshuffle the groups. The draw is random but keeps them close in size. An
            # existing group is the researcher's to state, never drawn, and a
            # replacement gets the group of whom they replace.
            group = (
                group_of.get(dropped.condition)
                if dropped
                else body.condition or balanced_draw(list(groups), group_sizes)
            )
            group_sizes[group] += 1
            given = groups.get(group, conditions)[0]
            blocks = sessions_given(protocol, index, given)
            condition = blocks[0].condition if blocks else given
            row = enrollment.new_participant(
                study_id,
                protocol,
                index,
                condition,
                deps.now(),
                grain=body.grain,
                capture_overrides=dropped.capture_overrides if dropped else None,
            )
            s.add(row)
            out.append(
                {
                    "id": row.id,
                    "participantId": row.participant_id,
                    "condition": condition,
                    "conditionOrder": condition_order(protocol, row),
                    "pilot": pilot,
                    "grain": body.grain,
                    "connectionString": enrollment.connection_string(base, row.token),
                    "status": "unredeemed",
                }
            )
        s.commit()
        return out

    @app.get(
        "/studies/{study_id}/enrollment/tokens",
        dependencies=[deps.study],
    )
    def list_enrollment_tokens(
        study_id: str,
        request: Request,
        windowSeconds: int = 300,
        s: Session = deps.db,
    ) -> list[dict]:
        """List a study's enrollment tokens.

        Revoked links stay listed with status ``revoked`` and no connection
        string, so the roster keeps a record of every link that was issued."""
        from protocol.errors import ProtocolError

        rows = s.scalars(
            select(EnrollmentToken)
            .where(EnrollmentToken.study_id == study_id)
            # P100 comes after P99: the index is the number, the id is text.
            .order_by(EnrollmentToken.participant_index, EnrollmentToken.participant_id)
        ).all()

        cutoff = (deps.clock() - timedelta(seconds=windowSeconds)).astimezone(UTC)
        cutoff_s = cutoff.isoformat(timespec="milliseconds")
        # Events carry only a session id: scope the live indicator to this study's
        # own sessions, or P01 streaming in another study marks this study's P01
        # as streaming. A session that has ended is no longer sending either.
        in_this_study = deps.session_scope(study_id)
        ended = select(Event.session_id).where(
            Event.type == "session_end", in_this_study(Event.session_id)
        )
        streaming_participants = set(
            s.scalars(
                select(Event.participant_id)
                .where(
                    Event.received_at >= cutoff_s,
                    Event.received_at.not_in(import_times(study_id)),
                    in_this_study(Event.session_id),
                    Event.session_id.not_in(ended),
                )
                .distinct()
            ).all()
        )

        protocol = deps.resolve_study_protocol(s, study_id)
        base = str(request.base_url).rstrip("/")
        illustrative = is_example_study(study_id)
        now = deps.clock()
        out = []
        for r in rows:
            link_expired = False
            if r.revoked_at:
                status = "revoked"
            elif r.redeemed_at and r.participant_id in streaming_participants:
                status = "streaming"
            elif r.redeemed_at:
                status = "paired"
            elif illustrative:
                # The example's links were made when it was seeded and can never
                # be paired, so their age means nothing: show them as new, the
                # way a researcher meets a fresh study.
                status = "unredeemed"
            else:
                link_expired = is_expired(r.expires_at, now)
                status = "expired" if link_expired else "unredeemed"
            capture_config = None
            issued = r.protocol_snapshot or protocol
            if issued is not None:
                try:
                    cfg = enrollment.build_capture_config(
                        issued,
                        r.participant_id,
                        r.condition,
                        study_id=study_id,
                        overrides=r.capture_overrides,
                    )
                    capture_config = {
                        "captureConfigVersion": cfg["captureConfigVersion"],
                        # Every switch as this link has it, so the list can say
                        # what the link records and how it differs from new ones.
                        "settings": [
                            {
                                "instrument": e["instrument"],
                                "path": e["path"],
                                "value": e["currentValue"],
                            }
                            for e in enrollment.toggle_catalog(
                                enrollment.apply_capture_overrides(
                                    issued, r.capture_overrides
                                )
                            )
                        ],
                        "enabledInstruments": enrollment.enabled_instruments(
                            cfg["settings"]
                        ),
                        "producerStates": {
                            key: value.get("state")
                            for key, value in (cfg.get("sessionManifest") or {})
                            .get("producers", {})
                            .items()
                            if isinstance(value, dict)
                        },
                        "privacyPolicy": (cfg.get("sessionManifest") or {}).get(
                            "privacyPolicy", {}
                        ),
                    }
                except ProtocolError:
                    pass
            out.append(
                {
                    "id": r.id,
                    "participantId": r.participant_id,
                    "condition": r.condition,
                    "conditionOrder": condition_order(issued, r),
                    "schedule": sessions_of(
                        issued, r.participant_index or 0, r.condition
                    ),
                    "pilot": is_pilot(r.participant_id),
                    "grain": r.grain,
                    "status": status,
                    "dataDeletedAt": r.erased_at,
                    "connectionString": (
                        None
                        if illustrative or r.revoked_at or link_expired
                        else enrollment.connection_string(base, r.token)
                    ),
                    "captureConfig": capture_config,
                    "captureOverrides": r.capture_overrides,
                }
            )
        return out

    @app.delete(
        "/studies/{study_id}/enrollment/tokens/{token_id}",
        dependencies=[deps.study],
    )
    def revoke_enrollment_token(
        study_id: str, token_id: str, s: Session = deps.db
    ) -> dict:
        """Revoke a pairing token (researcher+, study-scoped)."""

        row = s.get(EnrollmentToken, token_id)
        if row is None or row.study_id != study_id:
            raise HTTPException(404, "enrollment token not found")
        row.revoked_at = deps.now()
        s.commit()
        return {"revoked": token_id}

    @app.delete(
        "/studies/{study_id}/participants/{participant_id}/data",
        dependencies=[deps.study],
    )
    def erase_participant(
        study_id: str, participant_id: str, s: Session = deps.db
    ) -> dict:
        """Delete everything recorded about someone who withdrew."""
        if is_example_study(study_id):
            raise HTTPException(409, "Nobody took part in the example study.")
        links = s.scalars(
            select(EnrollmentToken).where(
                EnrollmentToken.study_id == study_id,
                EnrollmentToken.participant_id == participant_id,
            )
        ).all()
        in_this_study = deps.session_scope(study_id)
        sessions = {
            session_id
            for model in (Event, MetricRow, SessionBlock)
            for session_id in s.scalars(
                select(model.session_id)
                .where(
                    model.participant_id == participant_id,
                    in_this_study(model.session_id),
                )
                .distinct()
            )
        }
        if not sessions:
            raise HTTPException(404, f"Nothing is recorded about {participant_id}.")
        if s.get_bind().dialect.name == "sqlite":
            # Otherwise the deleted text stays readable in the file for a while.
            s.execute(text("PRAGMA secure_delete = ON"))
        for model in (Event, MetricRow, SessionBlock, SessionAnnotation, SessionOpen):
            s.execute(delete(model).where(model.session_id.in_(sessions)))
        s.execute(
            delete(StudyAuditRecord).where(
                StudyAuditRecord.study_id == study_id,
                StudyAuditRecord.record["sessionId"].as_string().in_(sessions),
            )
        )
        now = deps.now()
        for link in links:
            link.revoked_at = link.revoked_at or now
            link.erased_at = link.erased_at or now
        s.commit()
        if s.get_bind().dialect.name == "sqlite":
            s.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        return {"participantId": participant_id, "sessions": len(sessions)}

    @app.get(
        "/studies/{study_id}/enrollment/toggles/catalog",
        dependencies=[deps.study],
    )
    def toggles_catalog(study_id: str, s: Session = deps.db) -> list[dict]:
        """List togglable capture metrics for a study's protocol shape."""
        protocol = deps.resolve_study_protocol(s, study_id)
        if protocol is None:
            raise HTTPException(404, NO_PROTOCOL_FOR_CAPTURE)
        return enrollment.toggle_catalog(protocol)

    @app.post(
        "/studies/{study_id}/enrollment/toggles",
        dependencies=[deps.study],
    )
    def apply_toggle(study_id: str, body: ToggleIn, s: Session = deps.db) -> dict:
        """Apply one metric toggle to the protocol's instruments block."""
        before = deps.resolve_study_protocol(s, study_id)
        if not before:
            raise HTTPException(404, NO_PROTOCOL_FOR_CAPTURE)
        if not before.get("instruments"):
            raise HTTPException(
                400,
                "This protocol records nothing in the editor, so there are no "
                "capture settings to change.",
            )
        entry = next(
            (
                e
                for e in enrollment.toggle_catalog(before)
                if e["instrument"] == body.instrument and e["path"] == list(body.path)
            ),
            None,
        )

        toggle_move = {
            "moveId": f"toggle-{secrets.token_hex(4)}",
            "kind": "reconfigure-instrument",
            "target": f"instruments.{body.instrument}",
            "patch": {
                "section": "instruments",
                "name": body.instrument,
                "op": "reconfigure",
                "path": list(body.path),
                "value": body.value,
            },
            "status": "accepted",
        }

        draft = yaml.safe_load(yaml.safe_dump(before))
        compiler._apply_instrument_moves(draft, [toggle_move])

        from protocol.loader import validate_protocol

        errors = validate_protocol(draft)
        if errors:
            raise HTTPException(
                422,
                "That value isn’t allowed for this setting, so nothing changed. "
                "Choose another value and try again.",
            )

        # Key order is kept so the applied protocol does not read as a wholesale
        # rewrite against the draft.
        new_yaml = yaml.safe_dump(draft, default_flow_style=False, sort_keys=False)
        row = s.get(ProtocolDraftRow, study_id)
        if row is None:
            row = ProtocolDraftRow(study_id=study_id)
            s.add(row)
        row.yaml = new_yaml
        row.updated_at = deps.now()
        # The change is a protocol amendment, so it joins the design ledger as an
        # accepted move with its reason. Otherwise the next "Apply protocol" in
        # the page recompiled the ledger and silently reverted it, and nothing
        # recorded who changed capture or why.
        setting = ".".join([body.instrument, *map(str, body.path)])
        label = entry["label"] if entry else setting
        if isinstance(body.value, bool):
            change = f"{label} turned {'on' if body.value else 'off'}"
        else:
            change = f"{label} set to {body.value}"
        reason = " ".join(str(body.rationale or "").split())[:500]
        turn = ConversationTurn(
            id=secrets.token_hex(8),
            study_id=study_id,
            seq=deps.conversation_seq(s, study_id),
            role="platform",
            author="Platform",
            text=(
                f"{change} from the Run tab. This applies to participant links "
                "created from now on. Links already created keep their capture "
                "settings: to change one, revoke it and create a new link."
                + (f" Reason: {reason}" if reason else "")
            ),
            retrieved_refs=[],
            recommendations=[],
            created_at=deps.now(),
            source="scripted",
        )
        s.add(turn)
        s.flush()
        s.add(
            DesignMoveRow(
                id=f"{turn.id}:{toggle_move['moveId']}",
                study_id=study_id,
                turn_id=turn.id,
                seq=1,
                kind=toggle_move["kind"],
                target=toggle_move["target"],
                proposal=f"{change}." + (f" {reason}" if reason else ""),
                patch=toggle_move["patch"],
                grounding=[],
                status="accepted",
                decided_by="Researcher",
                decided_at=deps.now(),
            )
        )
        s.flush()
        # The newest compilation is what the applied protocol is compared
        # with. Without this one, a change made here would read as a draft
        # change that still has to be applied.
        if s.scalar(select(Compilation.id).where(Compilation.study_id == study_id)):
            store_compilation(
                s,
                study_id,
                deps.conversation_moves(s, study_id),
                draft_base_yaml(s, study_id),
                deps.now(),
            )
        s.commit()
        # Links already created keep their own capture settings.
        return {"applied": True, "appliesTo": "new-links", "value": body.value}

    @app.post("/pair/redeem")
    def pair_redeem(body: RedeemIn, request: Request, s: Session = deps.db) -> dict:
        """
        Redeem a connection-string token into a live-capture session.
        """
        from protocol.errors import ProtocolError

        row = s.scalar(
            select(EnrollmentToken).where(EnrollmentToken.token == body.token)
        )
        if row is None:
            raise HTTPException(
                410, "this connection link is invalid or has been revoked"
            )
        _require_live_links(row.study_id, request)
        if row.revoked_at:
            raise HTTPException(
                410, "this connection link is invalid or has been revoked"
            )
        if is_expired(row.expires_at, deps.clock()):
            raise HTTPException(
                410, "this connection link has expired. Ask for a new one"
            )
        if row.grain == "session" and row.redeemed_at:
            raise HTTPException(
                410, "this single-use connection link has already been used"
            )
        protocol = row.protocol_snapshot or deps.resolve_study_protocol(s, row.study_id)
        if protocol is None:
            raise HTTPException(404, "no protocol for this study")
        base = str(request.base_url).rstrip("/")
        try:
            # Resolve the next task block at pairing time as display/config state,
            # without consuming a session. This lets the participant editor open
            # the assigned local workspace immediately after the link is redeemed.
            task, block = _block_for_session(s, protocol, row, None)
            # The block is the session this pairing prepares, and the session's own
            # config pull assigns that block, so the response states its condition
            # everywhere. In a within-subjects study row.condition is the condition
            # of the last session that started.
            condition = (block or {}).get("condition") or row.condition
            capture_config = enrollment.build_capture_config(
                protocol,
                row.participant_id,
                condition,
                study_id=row.study_id,
                task=task,
                block=block,
                overrides=row.capture_overrides,
                endpoints={
                    "events": f"{base}/ingest/events",
                    "metrics": f"{base}/ingest/metrics",
                },
            )
        except ProtocolError as exc:
            # A link issued before links kept their protocol follows the current
            # one, which may no longer assign it. Refuse it and leave it unused.
            raise HTTPException(
                409, f"This link cannot be paired under its protocol: {exc}"
            ) from exc
        # Two redemptions of one link can run at once, from a double click or the
        # link handler and the command together. A conditional update claims the
        # link, as deciding a design move does: the loser reads the winner's
        # credential instead of replacing it, and a single-use link pairs once.
        claim = update(EnrollmentToken).where(EnrollmentToken.id == row.id)
        if row.grain == "session":
            claim = claim.where(EnrollmentToken.redeemed_at.is_(None))
        claimed = s.execute(
            claim.values(
                credential=func.coalesce(
                    EnrollmentToken.credential, secrets.token_urlsafe(32)
                ),
                redeemed_at=func.coalesce(EnrollmentToken.redeemed_at, deps.now()),
            ).returning(EnrollmentToken.credential)
        ).one_or_none()
        if claimed is None:
            raise HTTPException(
                410, "this single-use connection link has already been used"
            )
        s.commit()
        effective = enrollment.apply_capture_overrides(protocol, row.capture_overrides)
        return {
            "studyId": row.study_id,
            "participantId": row.participant_id,
            "condition": condition,
            "sessionCredential": claimed.credential,
            "ingestEndpoint": f"{base}/ingest/events",
            "captureConfig": capture_config,
            "consentStatement": enrollment.consent_statement(effective),
            "contentPolicy": enrollment.content_policy(effective),
        }

    def _task_by_id(protocol: dict, task_id: str) -> dict | None:
        from protocol.assignment import tasks_of

        return next((t for t in tasks_of(protocol) if t.get("id") == task_id), None)

    def _block_for_session(
        s: Session, protocol: dict, row, session_id: str | None
    ) -> tuple[dict | None, dict | None]:
        """Which task and condition this session runs, as ``(task, block)``."""
        blocks = sessions_given(protocol, row.participant_index or 0, row.condition)
        if not blocks:
            return None, None

        recorded = s.get(SessionBlock, session_id) if session_id else None
        if recorded is not None and (
            recorded.study_id != row.study_id
            or recorded.participant_id != row.participant_id
        ):
            raise HTTPException(403, "session belongs to another participant")
        if recorded is None:
            done = (
                s.scalar(
                    select(func.count())
                    .select_from(SessionBlock)
                    .where(
                        SessionBlock.study_id == row.study_id,
                        SessionBlock.participant_id == row.participant_id,
                    )
                )
                or 0
            )
            block = blocks[min(done, len(blocks) - 1)]
            if session_id:
                from middleware.ingest_core import ensure_session_block

                recorded = ensure_session_block(
                    s,
                    session_id=session_id,
                    study_id=row.study_id,
                    participant_id=row.participant_id,
                    block_index=block.index,
                    task_id=block.task_id,
                    condition=block.condition,
                    assigned_at=deps.now(),
                )
                block = next(
                    (b for b in blocks if b.index == recorded.block_index), block
                )
                row.condition = recorded.condition
                s.commit()
        else:
            block = next(
                (b for b in blocks if b.index == recorded.block_index),
                blocks[0],
            )

        task = _task_by_id(protocol, block.task_id)
        return task, {
            "index": block.index,
            "of": len(blocks),
            "taskId": block.task_id,
            "condition": block.condition,
            "title": (task or {}).get("title", ""),
            "description": (task or {}).get("description", ""),
            "materials": (task or {}).get("materials", ""),
            "workspace": _workspace_for(s, row.study_id, task),
        }

    def _safe_name(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._") or "study"

    def _workspace_for(s: Session, study_id: str, task: dict | None) -> dict | None:
        """The folder a minted link opens: the researcher's setting, else the task's."""
        row = s.get(StudyWorkspace, study_id)
        if row is not None and row.kind == "path":
            return {"kind": "path", "path": row.path}
        if row is not None and row.kind == "archive":
            return {
                "kind": "archive",
                "url": f"/studies/{study_id}/workspace/archive",
                "sha256": row.sha256,
                "size": row.size,
                "filename": row.filename,
            }
        materials = ((task or {}).get("materials") or "").strip()
        return {"kind": "path", "path": materials} if materials else None

    def _workspace_doc(row: StudyWorkspace | None) -> dict:
        if row is None:
            return {"kind": None}
        return {
            "kind": row.kind,
            "path": row.path,
            "filename": row.filename,
            "sha256": row.sha256,
            "size": row.size,
            "updatedAt": row.updated_at,
        }

    @app.get(
        "/studies/{study_id}/workspace",
        dependencies=[deps.study],
    )
    def get_workspace(study_id: str, s: Session = deps.db) -> dict:
        """The folder participants' minted links open, if the researcher set one."""
        return _workspace_doc(s.get(StudyWorkspace, study_id))

    @app.put(
        "/studies/{study_id}/workspace",
        dependencies=[deps.study],
    )
    def set_workspace(
        study_id: str,
        path: str | None = Form(default=None),
        file: UploadFile | None = File(default=None),
        s: Session = deps.db,
    ) -> dict:
        """Name the study folder: a path on participants' machines, or a zip of it."""
        if (path is None) == (file is None):
            raise HTTPException(400, "send either a folder path or a zip, not both")
        row = s.get(StudyWorkspace, study_id) or StudyWorkspace(study_id=study_id)
        try:
            if file is not None:
                content = file.file.read(workspace.MAX_ARCHIVE_BYTES + 1)
                workspace.validate_archive(content)
                digest = sha256(content).hexdigest()
                folder = deps.settings.data_dir / "workspaces"
                folder.mkdir(parents=True, exist_ok=True)
                stored = folder / f"{_safe_name(study_id)}-{digest[:16]}.zip"
                stored.write_bytes(content)
                row.kind = "archive"
                row.path = None
                row.filename = file.filename or "workspace.zip"
                row.stored_path = str(stored)
                row.sha256 = digest
                row.size = len(content)
            else:
                row.kind = "path"
                row.path = workspace.validate_path(path or "")
                row.filename = row.stored_path = row.sha256 = None
                row.size = None
        except workspace.WorkspaceError as exc:
            raise HTTPException(422, str(exc)) from exc
        row.updated_at = deps.now()
        s.add(row)
        s.flush()
        return _workspace_doc(row)

    @app.delete(
        "/studies/{study_id}/workspace",
        dependencies=[deps.study],
    )
    def clear_workspace(study_id: str, s: Session = deps.db) -> dict:
        row = s.get(StudyWorkspace, study_id)
        if row is not None:
            s.delete(row)
        return {"kind": None}

    @app.get("/studies/{study_id}/workspace/archive")
    def download_workspace_archive(
        study_id: str,
        authorization: str = Header(default=""),
        s: Session = deps.db,
    ):
        """The uploaded study folder, for a paired participant's extension."""
        cred = deps.resolve_credential(s, authorization)
        if cred is None or cred.study_id != study_id:
            raise HTTPException(401, "a valid session credential is required")
        row = s.get(StudyWorkspace, study_id)
        path = Path(row.stored_path) if row and row.stored_path else None
        if row is None or row.kind != "archive" or path is None or not path.is_file():
            raise HTTPException(404, "this study has no uploaded folder")
        return Response(
            content=path.read_bytes(),
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{_safe_name(study_id)}-workspace.zip"'
                ),
                "X-Content-SHA256": row.sha256 or "",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/studies/{study_id}/capture-config")
    def get_capture_config(
        study_id: str,
        request: Request,
        sessionId: str | None = None,
        authorization: str = Header(default=""),
        s: Session = deps.db,
    ) -> dict:
        """
        Session-boundary re-pull of the capture config: the extension
        re-fetches this at the start of each session. It is built from the
        protocol the link was issued under, so what a participant consented to
        stays what their sessions record; a protocol change applies to links
        issued after it.
        """
        from protocol.errors import ProtocolError

        row = deps.resolve_credential(s, authorization)
        if row is None or row.study_id != study_id:
            raise HTTPException(401, "a valid session credential is required")
        protocol = row.protocol_snapshot or deps.resolve_study_protocol(s, study_id)
        if protocol is None:
            raise HTTPException(404, "no protocol for this study")
        base = str(request.base_url).rstrip("/")
        try:
            task, block = _block_for_session(s, protocol, row, sessionId)
            return enrollment.build_capture_config(
                protocol,
                row.participant_id,
                (block or {}).get("condition") or row.condition,
                study_id=study_id,
                task=task,
                block=block,
                overrides=row.capture_overrides,
                session_id=sessionId,
                endpoints={
                    "events": f"{base}/ingest/events",
                    "metrics": f"{base}/ingest/metrics",
                },
            )
        except ProtocolError as exc:
            # As at pairing: a link issued before links kept their protocol
            # follows the current one, which may no longer assign it (an arm
            # renamed or removed). No session block is recorded for it.
            raise HTTPException(
                409,
                f"This link cannot start a session under its protocol: {exc}. "
                "Revoke it and create a new link.",
            ) from exc
