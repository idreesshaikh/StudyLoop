"""Study data API routes."""

import csv
import io
import json
import logging
import tempfile
from collections import defaultdict
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path

import yaml
from analysis.outcome_checks import without_value
from analysis.outcomes import SURVEY_EVENTS
from fastapi import (
    FastAPI,
    HTTPException,
)
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    Response,
)
from protocol.assignment import (
    FIRST_PILOT,
    arms,
    existing_groups,
    planned_numbers,
    sessions_given,
    sessions_per_participant,
    tasks_of,
)
from protocol.capture import (
    gives_links,
    producer_capabilities,
    required_producers,
)
from protocol.errors import ProtocolError
from protocol.export import build_kit, run_analysis
from protocol.measures import AREAS, normalized_measures
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from middleware.db import (
    EnrollmentToken,
    Event,
    MetricRow,
    RecipeRun,
    SessionBlock,
)
from middleware.evidence_mapping import evidence_export
from middleware.example_study import is_example_study
from middleware.route_helpers import (
    began,
    file_headers,
    missing_events_by_session,
    study_literature,
)
from middleware.routes.deps import ApiDeps
from middleware.routes.ingest import import_times
from middleware.routes.participants import sessions_of
from middleware.schemas import (
    RecipeRunIn,
)
from middleware.study_file import study_file

log = logging.getLogger("middleware.app")


# Contains "no protocol", which the app also reads as "apply one first".
NO_PROTOCOL_YET = "This study has no protocol applied yet. Apply one first."
#: What Run says about a session StudyGaze recorded, from its summary.
RECORDED = (
    "place",
    "durationMinutes",
    "gazeLossPct",
    "maxDataLossPct",
    "calibrationAccuracyDeg",
    "validationAccuracyDeg",
    "maxAccuracyDeg",
    "fixations",
    "fixationMedianMs",
    "aiPrompts",
)
EXPORT_NEEDS_PROTOCOL = (
    "This study has no protocol applied yet. Apply one, then export."
)


def _drawn_conditions(s: Session, study_id: str, protocol: dict) -> dict[str, str]:
    """Who got which condition with their link, where each has one of several."""
    if len(arms(protocol)) < 2 or not gives_links(protocol):
        return {}
    links = s.scalars(
        select(EnrollmentToken)
        .where(
            EnrollmentToken.study_id == study_id,
            EnrollmentToken.revoked_at.is_(None),
            EnrollmentToken.condition.in_(protocol["conditions"]),
        )
        .order_by(EnrollmentToken.participant_index)
    )
    return {link.participant_id: link.condition for link in links}


#: How many planned sessions the list names. A longer schedule goes on the same way.
MAX_LISTED = 2000


def checks_missed(s: Session, scope) -> dict[str, int]:
    """How many attention checks each session missed, where it was asked any."""
    given: dict[str, dict[str, int]] = defaultdict(dict)
    asked = select(Event.session_id, Event.payload).where(
        scope, Event.type.in_(SURVEY_EVENTS)
    )
    for sid, payload in s.execute(asked.order_by(Event.ts, Event.seq)):
        if isinstance(missed := payload.get("checksMissed"), int):
            given[sid][payload.get("instrumentId")] = missed
    return {sid: sum(missed.values()) for sid, missed in given.items()}


def areas_without_value(s: Session, scope, planned: list[dict]) -> dict[str, list]:
    """The planned areas each StudyGaze session has no value for: not drawn there, or
    without gaze. A session exported before areas were planned has none at all."""
    names = {
        measure["fields"][0].rsplit(".", 1)[-1]: measure["construct"]
        for measure in planned
        if measure["instrument"] == AREAS
    }
    without = defaultdict(lambda: list(names.values()))
    if names:
        found = select(Event.session_id, Event.payload).where(
            scope, Event.type == "survey_response"
        )
        for sid, payload in s.execute(found.order_by(Event.ts, Event.seq)):
            if payload.get("instrumentId") == AREAS:
                given = payload.get("responses") or {}
                without[sid] = [n for ident, n in names.items() if ident not in given]
    return without


def _still_to_come(s: Session, study_id: str, protocol: dict) -> list[dict]:
    """The planned participants StudyGaze hasn't recorded yet, with their sessions.
    It gives out their numbers in order, so their sessions are known already."""
    if gives_links(protocol):
        return []
    here = set(
        s.scalars(
            select(EnrollmentToken.participant_index).where(
                EnrollmentToken.study_id == study_id
            )
        )
    )
    planned = int((protocol.get("participants") or {}).get("planned") or 0)
    most = min(planned, MAX_LISTED // sessions_per_participant(protocol))
    numbers = dict.fromkeys([*planned_numbers(protocol), *range(1, FIRST_PILOT)])
    free = (number for number in numbers if number - 1 not in here)
    return [
        {"participantId": f"P{n:02d}", "schedule": sessions_of(protocol, n - 1)}
        for n in islice(free, most)
    ]


def register(app: FastAPI, deps: ApiDeps):
    @app.get(
        "/studies/{study_id}/outcome-checks",
        dependencies=[deps.study],
    )
    def outcome_checks(
        study_id: str,
        s: Session = deps.db,
    ):
        from analysis.outcome_checks import check_outcome_capture

        protocol = deps.resolve_study_protocol(s, study_id)
        if protocol is None:
            raise HTTPException(
                409,
                "This study has no protocol applied yet. Apply one, "
                "then check the recorded measures.",
            )
        return check_outcome_capture(
            protocol,
            deps.joined_rows(s, study_id),
        )

    @app.get(
        "/studies/{study_id}/dataset",
        dependencies=[deps.study],
    )
    def dataset(
        study_id: str,
        format: str = "json",
        types: str = "",
        s: Session = deps.db,
    ):
        """
        The joined one-timeline export all legs share. JSON adds
        ``conduct``: each session's protocol version, and the participant flow.
        ``types`` names the event types to read, with commas; without it, all.
        """
        only = types.split(",") if types else None
        if format == "json":
            # Already plain JSON: FastAPI's own pass over every value is slow here.
            return JSONResponse(_dataset(s, study_id, only))
        if format == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            header = [
                "source",
                "ts",
                "sessionId",
                "participantId",
                "condition",
                "taskId",
                "schemaVersion",
                "type",
                "seq",
                "flags",
                "pilot",
                "inclusionDecision",
                "payload",
            ]
            writer.writerow(header)
            for r in deps.joined_rows(s, study_id, only):
                writer.writerow(
                    [
                        r.get(k) if k not in ("flags", "payload") else json.dumps(r[k])
                        for k in header
                    ]
                )
            return PlainTextResponse(
                buf.getvalue(),
                media_type="text/csv",
                headers=file_headers(s, study_id, "dataset.csv"),
            )
        raise HTTPException(400, "Choose JSON or CSV as the export format.")

    def _dataset(
        s: Session,
        study_id: str,
        types: list[str] | None = None,
    ) -> dict:
        return {
            "studyId": study_id,
            "rows": deps.joined_rows(s, study_id, types),
            "conduct": _conduct(s, study_id),
        }

    def _conduct(s: Session, study_id: str) -> dict:
        # Imported here: it needs routes.participants, which imports this module.
        from middleware.study_conduct import gather_conduct

        proto = deps.resolve_study_protocol(s, study_id)
        return gather_conduct(
            s,
            study_id,
            proto,
            deps.session_scope,
            now=deps.clock(),
        )

    def _design_card(s, study_id, rows=None):
        from analysis.planned import planned_analyses
        from analysis.recipes.control_arm_audit import audit_sessions
        from protocol.design_card import design_card
        from protocol.measures import relates

        from middleware.planner_routes import (
            audit_records,
            decision_records,
            relation_plan,
            saved_plans,
        )

        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            return None
        decisions = decision_records(s, study_id)
        data = rows if rows is not None else deps.joined_rows(s, study_id)
        return design_card(
            proto,
            analysis=planned_analyses(proto),
            literature=study_literature(s, study_id, proto),
            plans=saved_plans(s, study_id, proto),
            conduct=_conduct(s, study_id),
            relations=relation_plan(proto) if relates(proto) else None,
            decisions=decisions,
            rows=data,
            # The signals are StudyCode's; StudyGaze's prompts are under AI use.
            audit={
                **audit_sessions(
                    data,
                    proto.get("controlConditions", []) if gives_links(proto) else [],
                    decisions,
                ),
                "records": audit_records(s, study_id),
            },
        )

    @app.get(
        "/studies/{study_id}/design-card",
        dependencies=[deps.study],
    )
    def download_design_card(study_id: str, format: str = "json", s: Session = deps.db):
        from protocol.design_card import design_card_markdown

        card = _design_card(s, study_id)
        if card is None:
            raise HTTPException(409, EXPORT_NEEDS_PROTOCOL)
        if format == "markdown":
            return PlainTextResponse(
                design_card_markdown(card),
                headers=file_headers(s, study_id, "design-card.md"),
            )
        if format != "json":
            raise HTTPException(422, "format must be json or markdown")
        return card

    @app.get(
        "/studies/{study_id}/preregistration",
        dependencies=[deps.study],
    )
    def download_preregistration(study_id: str, s: Session = deps.db):
        """The OSF Preregistration questions, answered from the protocol."""
        from protocol.preregistration import preregistration_markdown

        card = _design_card(s, study_id)
        if card is None:
            raise HTTPException(409, EXPORT_NEEDS_PROTOCOL)
        return PlainTextResponse(
            preregistration_markdown(card),
            headers=file_headers(s, study_id, "preregistration-draft.md"),
        )

    @app.get(
        "/studies/{study_id}/data-bundle",
        dependencies=[deps.study],
    )
    def download_data_bundle(
        study_id: str,
        s: Session = deps.db,
    ):
        """
        The collected data as a zip of tidy CSVs, the joined timeline, a data
        dictionary and uploaded files, for the researcher's own postprocessing.
        """
        from analysis.dataset import Dataset
        from analysis.notebook import build_notebook, data_dictionary_markdown

        from middleware.export_bundle import EVENTS, build_bundle

        rows = deps.joined_rows(s, study_id)
        ds = Dataset(rows=rows, study_id=study_id)
        protocol = deps.resolve_study_protocol(s, study_id)
        dictionary_md = f"# {study_id}: data dictionary\n\n" + data_dictionary_markdown(
            ds
        )
        files = []
        evidence = evidence_export(s, study_id)
        if evidence:
            files.append(
                ("evidence-maps.json", json.dumps(evidence, indent=2).encode())
            )
            files.append(
                (
                    "design-decisions.json",
                    json.dumps(deps.conversation_moves(s, study_id), indent=2).encode(),
                )
            )
        return Response(
            content=build_bundle(
                study_id,
                rows,
                dictionary_md,
                files,
                protocol=protocol,
                design_card_record=_design_card(s, study_id, rows),
                conduct=_conduct(s, study_id),
                notebook=build_notebook(protocol, ds, study_id, EVENTS)
                if protocol
                else None,
            ),
            media_type="application/zip",
            headers=file_headers(s, study_id, "data.zip"),
        )

    @app.get(
        "/studies/{study_id}/study-file",
        dependencies=[deps.study],
    )
    def download_study_file(study_id: str, s: Session = deps.db) -> Response:
        """The applied protocol as a file, for StudyGaze or for another study."""
        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            raise HTTPException(404, NO_PROTOCOL_YET)
        return Response(
            study_file(proto, _drawn_conditions(s, study_id, proto)),
            media_type="application/yaml",
            headers=file_headers(s, study_id, "study.yaml"),
        )

    @app.get(
        "/studies/{study_id}/protocol",
        dependencies=[deps.study],
    )
    def study_protocol(study_id: str, s: Session = deps.db) -> dict:
        """
        Protocol summary for the overview card and the traceability chips:
        RQ -> planned recipes comes verbatim from the protocol's analysis
        plan.
        """

        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            raise HTTPException(404, NO_PROTOCOL_YET)
        recipes_by_rq = {
            p["rq"]: list(p.get("recipes", [])) for p in proto.get("analysisPlan", [])
        }
        return {
            "studyId": proto["study"]["id"],
            "protocolVersion": proto.get("protocolVersion"),
            "title": proto["study"].get("title", ""),
            "researchers": proto["study"].get("researchers", []),
            "ethicsRef": proto["study"].get("ethicsRef", ""),
            "conditions": list(proto.get("conditions", [])),
            "participants": proto.get("participants", {}),
            "session": proto.get("session", {}),
            "researchQuestions": [
                {
                    "id": rq["id"],
                    "text": rq["text"],
                    "recipes": recipes_by_rq.get(rq["id"], []),
                }
                for rq in proto.get("researchQuestions", [])
            ],
            "phases": [
                {"name": p["name"], "gates": list(p.get("gates", []))}
                for p in proto["phases"]
            ],
            # Readers need the recorded protocol without invoking compilation,
            # which requires contribution permission.
            "document": proto,
        }

    @app.get(
        "/studies/{study_id}/status",
        dependencies=[deps.study],
    )
    def study_status(study_id: str, s: Session = deps.db) -> dict:
        """One factual status document."""

        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            raise HTTPException(404, NO_PROTOCOL_YET)

        # Every read below is scoped to this study's sessions; without it the
        # status document described the whole database (see `_session_scope`).
        in_this_study = deps.session_scope(study_id)
        arrived = missing_events_by_session(s, in_this_study(Event.session_id))
        flag_kinds: dict[str, set[str]] = defaultdict(set)
        flagged_events: dict[str, int] = defaultdict(int)
        for sid, flags in s.execute(
            select(Event.session_id, Event.flags).where(
                func.json_array_length(Event.flags) > 0,
                in_this_study(Event.session_id),
            )
        ):
            flagged_events[sid] += 1
            flag_kinds[sid].update(flags)

        sessions = {}
        recorded_at = func.nullif(Event.ts, "")
        for sid, pid, cond, task_id, n, received, first, start, ends in s.execute(
            select(
                Event.session_id,
                Event.participant_id,
                Event.condition,
                Event.task_id,
                func.count(),
                func.max(
                    case(
                        (
                            Event.received_at.not_in(import_times(study_id)),
                            Event.received_at,
                        )
                    )
                ),
                func.min(recorded_at),
                func.min(case((Event.type == "session_start", recorded_at))),
                func.sum(case((Event.type == "session_end", 1), else_=0)),
            )
            .where(in_this_study(Event.session_id))
            .group_by(
                Event.session_id,
                Event.participant_id,
                Event.condition,
                Event.task_id,
            )
        ):
            facts = arrived[sid]
            # Events that name another task form a second group of one session.
            earlier = sessions.get(sid)
            started = start or first
            if earlier:
                n += earlier["events"]
                received = max(received or "", earlier["lastReceivedAt"] or "") or None
                started = start or earlier["startedAt"] or first
            sessions[sid] = {
                "sessionId": sid,
                "participantId": pid,
                "condition": cond,
                "taskId": task_id,
                "events": n,
                # When it began, on the participant's computer. Session ids sort
                # in no useful order, so this is what numbers a session.
                "startedAt": started,
                "ended": bool(ends) or bool(earlier and earlier["ended"]),
                "metricRows": 0,
                "sourceCounts": facts["sourceCounts"],
                "flaggedEvents": flagged_events.get(sid, 0),
                "flagKinds": sorted(flag_kinds.get(sid, ())),
                "missingEvents": facts["missingEvents"],
                "lastReceivedAt": received,
            }
        for sid, pid, cond, task_id, n in s.execute(
            select(
                MetricRow.session_id,
                MetricRow.participant_id,
                MetricRow.condition,
                MetricRow.task_id,
                func.count(),
            )
            .where(in_this_study(MetricRow.session_id))
            .group_by(
                MetricRow.session_id,
                MetricRow.participant_id,
                MetricRow.condition,
                MetricRow.task_id,
            )
        ):
            entry = sessions.setdefault(
                sid,
                {
                    "sessionId": sid,
                    "participantId": pid,
                    "condition": cond,
                    "events": 0,
                    "startedAt": None,
                    "ended": False,
                    "metricRows": 0,
                    "sourceCounts": {},
                    "flaggedEvents": 0,
                    "flagKinds": [],
                    "missingEvents": 0,
                    "lastReceivedAt": None,
                },
            )
            entry["metricRows"] = n
            entry["taskId"] = entry.get("taskId") or task_id
            entry["sourceCounts"]["metrics"] = n
        planned = normalized_measures(proto)
        undrawn = areas_without_value(s, in_this_study(Event.session_id), planned)
        # StudyGaze's own sessions, exported once they had finished. Their one
        # row sums the session up and carries the time it ended.
        for summary in s.scalars(
            select(MetricRow).where(
                in_this_study(MetricRow.session_id), MetricRow.table == "session"
            )
        ):
            entry = sessions[summary.session_id]
            entry["sourceCounts"].pop("metrics")
            entry["metricRows"] = 0
            entry["recorder"] = "studygaze"
            entry["ended"] = True
            entry["flagKinds"] = sorted({*entry["flagKinds"], *summary.flags})
            entry["startedAt"] = (
                began(summary.timestamp, summary.row) or entry["startedAt"]
            )
            entry["recorded"] = {name: summary.row.get(name) for name in RECORDED}
            entry["withoutValue"] = [
                *without_value(summary.row, planned),
                *undrawn[summary.session_id],
            ]
        for sid, missed in checks_missed(s, in_this_study(Event.session_id)).items():
            if sid in sessions:
                sessions[sid]["checksMissed"] = missed
        titles = {t.get("id"): t.get("title", "") for t in tasks_of(proto)}
        # Where the time is what the study measures, a short session is a result.
        timed = any(
            "session.durationMinutes" in (m.get("fields") or [])
            for m in normalized_measures(proto)
        )
        minutes = {t.get("id"): t.get("minutes") for t in tasks_of(proto) if not timed}
        for entry in sessions.values():
            entry["taskTitle"] = titles.get(entry["taskId"], "")
            entry["taskMinutes"] = minutes.get(entry["taskId"])

        participants = proto.get("participants", {})
        conditions = list(proto.get("conditions", []))
        recipes_by_rq = {
            p["rq"]: list(p.get("recipes", [])) for p in proto.get("analysisPlan", [])
        }
        ran = set(
            s.scalars(
                select(RecipeRun.recipe_id).where(
                    RecipeRun.study_id == proto["study"]["id"], RecipeRun.status == "ok"
                )
            )
        )
        return {
            "studyId": proto["study"]["id"],
            "generatedAt": deps.now(),
            "conditions": conditions,
            "existingGroups": existing_groups(proto),
            "givesLinks": gives_links(proto),
            "plannedParticipants": int(participants.get("planned", 0)),
            "plannedSessionsPerParticipant": sessions_per_participant(proto),
            "stillToCome": _still_to_come(s, study_id, proto),
            "sessions": sorted(sessions.values(), key=lambda e: e["sessionId"]),
            "researchQuestions": [
                {
                    "id": rq["id"],
                    "recipes": recipes_by_rq.get(rq["id"], []),
                    "recipeRuns": [
                        r for r in recipes_by_rq.get(rq["id"], []) if r in ran
                    ],
                }
                for rq in proto.get("researchQuestions", [])
            ],
            "producers": producer_capabilities(proto),
            "requiredProducers": required_producers(proto),
            # The seeded example's sessions are all simulated, and labelled so.
            "syntheticExample": is_example_study(study_id),
        }

    @app.get(
        "/studies/{study_id}/live",
        dependencies=[deps.study],
    )
    def live_sessions(
        study_id: str,
        windowSeconds: int = 300,
        bucketSeconds: int = 10,
        s: Session = deps.db,
    ) -> dict:
        """
        Sessions with ingests inside the window, with per- bucket receive
        counts for the event-rate sparkline.
        """

        now_dt = deps.clock()
        cutoff = (now_dt - timedelta(seconds=windowSeconds)).astimezone(UTC)
        cutoff_s = cutoff.isoformat(timespec="milliseconds")
        buckets = max(1, windowSeconds // bucketSeconds)

        recent = s.scalars(
            select(Event)
            .where(
                Event.received_at >= cutoff_s,
                Event.received_at.not_in(import_times(study_id)),
                deps.session_scope(study_id)(Event.session_id),
            )
            .order_by(Event.received_at, Event.seq)
        ).all()
        by_session: dict[str, list[Event]] = defaultdict(list)
        for e in recent:
            by_session[e.session_id].append(e)

        protocol = deps.resolve_study_protocol(s, study_id)
        task_titles = {
            t.get("id"): t.get("title", "")
            for t in (tasks_of(protocol) if protocol else [])
        }
        arrived = missing_events_by_session(s, Event.session_id.in_(by_session))
        session_blocks = {
            b.session_id: b
            for b in s.scalars(
                select(SessionBlock).where(SessionBlock.session_id.in_(by_session))
            )
        }
        ended = set(
            s.scalars(
                select(Event.session_id).where(
                    Event.type == "session_end",
                    Event.session_id.in_(by_session),
                )
            )
        )
        blocks_total: dict[str, int] = {}
        if protocol:
            for row in s.scalars(
                select(EnrollmentToken).where(EnrollmentToken.study_id == study_id)
            ):
                # As the session itself is placed: on the link's own protocol, and
                # in the condition that was drawn for it.
                own = row.protocol_snapshot or protocol
                with suppress(ProtocolError):
                    blocks_total[row.participant_id] = len(
                        sessions_given(own, row.participant_index or 0, row.condition)
                    )

        out = []
        for sid, events in sorted(by_session.items()):
            block = session_blocks.get(sid)
            rate = [0] * buckets
            for e in events:
                age = (now_dt - datetime.fromisoformat(e.received_at)).total_seconds()
                # Clock skew must not produce an out-of-range bucket index.
                offset = min(max(int(age // bucketSeconds), 0), buckets - 1)
                idx = buckets - 1 - offset
                rate[idx] += 1
            last = events[-1]
            out.append(
                {
                    "sessionId": sid,
                    "participantId": last.participant_id,
                    "condition": last.condition,
                    "taskId": last.task_id,
                    "taskTitle": (task_titles.get(last.task_id) or ""),
                    "blockIndex": (block.block_index if block else None),
                    "blocksTotal": blocks_total.get(last.participant_id),
                    "ended": sid in ended,
                    "eventsInWindow": len(events),
                    "lastEventType": last.type,
                    "lastReceivedAt": last.received_at,
                    "lastSeq": last.seq,
                    "rate": rate,
                    "missingEvents": arrived[sid]["missingEvents"],
                }
            )
        return {
            "now": deps.now(),
            "windowSeconds": windowSeconds,
            "bucketSeconds": bucketSeconds,
            "sessions": out,
        }

    @app.post(
        "/studies/{study_id}/recipe-runs",
        dependencies=[deps.study],
    )
    def add_recipe_run(study_id: str, run: RecipeRunIn, s: Session = deps.db) -> dict:
        """Record one analysis-recipe run."""

        row = RecipeRun(
            study_id=study_id,
            recipe_id=run.recipeId,
            answers=run.answers,
            status=run.status,
            note=run.note,
            at=deps.now(),
        )
        s.add(row)
        s.flush()
        return {"id": row.id}

    @app.get(
        "/studies/{study_id}/recipe-runs",
        dependencies=[deps.study],
    )
    def list_recipe_runs(study_id: str, s: Session = deps.db) -> list[dict]:

        return [
            {
                "id": r.id,
                "recipeId": r.recipe_id,
                "answers": r.answers,
                "status": r.status,
                "note": r.note,
                "at": r.at,
            }
            for r in s.scalars(
                select(RecipeRun)
                .where(RecipeRun.study_id == study_id)
                .order_by(RecipeRun.id)
            )
        ]

    @app.get("/studies/{study_id}/analysis-plan", dependencies=[deps.study])
    def analysis_plan(study_id: str, s: Session = deps.db) -> list[dict]:
        """The test behind each question, as the report and the notebook run it."""
        from analysis.planned import planned_analyses

        protocol = deps.resolve_study_protocol(s, study_id) or {}
        asked = {q["id"]: q["text"] for q in protocol.get("researchQuestions") or []}
        return [
            {**row, "question": asked.get(row["rq"], row["rq"])}
            for row in planned_analyses(protocol)
        ]

    @app.get("/studies/{study_id}/results", dependencies=[deps.study])
    def results(study_id: str, s: Session = deps.db) -> list[dict]:
        """The report's ``results.csv``: what each planned test found so far."""
        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            raise HTTPException(409, EXPORT_NEEDS_PROTOCOL)
        with tempfile.TemporaryDirectory() as td:
            protocol_path, dataset_path = Path(td, "protocol.yaml"), Path(td, "d.json")
            protocol_path.write_text(yaml.safe_dump(proto, sort_keys=False))
            dataset_path.write_text(json.dumps(_dataset(s, study_id), default=str))
            try:
                run_analysis(protocol_path, dataset_path, Path(td, "report"))
            except ProtocolError as exc:
                raise HTTPException(422, str(exc)) from exc
            (table,) = Path(td, "report").glob("*/results.csv")
            with table.open(newline="") as file:
                return list(csv.DictReader(file))

    @app.get(
        "/studies/{study_id}/replication-kit",
        dependencies=[deps.study],
    )
    def export_replication_kit(study_id: str, s: Session = deps.db):
        """The study's replication kit as a download."""
        proto = deps.resolve_study_protocol(s, study_id)
        if proto is None:
            raise HTTPException(
                409,
                EXPORT_NEEDS_PROTOCOL,
            )
        payload = _dataset(s, study_id)
        with tempfile.TemporaryDirectory() as td:
            staging = Path(td)
            protocol_path = staging / "protocol.yaml"
            protocol_path.write_text(
                yaml.safe_dump(proto, sort_keys=False, default_flow_style=False)
            )
            out = staging / f"{study_id}-replication-kit.tar.gz"
            try:
                build_kit(
                    protocol_path,
                    payload,
                    out,
                    design_card_record=_design_card(s, study_id, payload["rows"]),
                    evidence_record=deps.export_elicitation(study_id, s)
                    if evidence_export(s, study_id)
                    else None,
                )
            except ProtocolError as exc:
                raise HTTPException(422, str(exc)) from exc
            archive = out.read_bytes()
        return Response(
            content=archive,
            media_type="application/gzip",
            headers=file_headers(s, study_id, "replication-kit.tar.gz"),
        )
