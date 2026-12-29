"""Study-scoped planner, real-pilot update, audit decisions and lineage routes."""

import math
from dataclasses import asdict, replace

import numpy as np
from analysis.adherence_sim import (
    MIXES,
    Scenario,
    mixed_sensitivity,
    required_n,
    simulate,
)
from analysis.outcomes import outcome_unit, participant_outcomes
from analysis.planner import (
    ON_SHARES,
    PlanInput,
    estimate_variance,
    plan_study,
    power_at,
)
from analysis.power import MEDIUM_RELATION, people_to_relate, weakest_relation
from analysis.recipes.control_arm_audit import audit_sessions, calibration_report
from analysis.stats import spearman_interval
from fastapi import HTTPException
from protocol.ai_access import ai_access_warnings
from protocol.assignment import (
    answers_sharing,
    arms,
    cycle_length,
    main_answer,
    one_level_each,
)
from protocol.measures import (
    counted_answer,
    normalized_measures,
    relates,
    relation_count,
)
from protocol.versioning import compare_designs, content_hash, provenance
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from analysis import calibration_rates
from middleware.auth import RESEARCHER
from middleware.db import SessionAnnotation, StudyAuditRecord, StudyPlan


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    design: str = "between-subjects"
    test: str = "mann-whitney"
    distribution: str = "normal"
    effect: float = Field(0.5, gt=0)
    sd: float = Field(1, gt=0)
    alpha: float = Field(0.05, gt=0, lt=1)
    target_power: float = Field(0.8, gt=0, lt=1)
    dropout: float = Field(0, ge=0, lt=1)
    covariate_correlation: float = Field(0, ge=-0.95, le=0.95)
    period_effect: float = 0
    order_effect: float = 0
    counterbalanced: bool = True
    planned_n: int = Field(40, ge=4, le=1000)
    max_n: int = Field(1000, ge=4, le=1000)
    simulations: int = Field(1000, ge=200, le=10000)
    seed: int = Field(20261007, ge=0, le=2**32 - 1)
    ordinal_levels: int = Field(7, ge=2, le=11)
    share_a: float = Field(0.5, ge=0, le=1)
    share_b: float = Field(0.5, ge=0, le=1)
    interaction: bool = False
    measure_id: str | None = None

    def assumptions(self) -> PlanInput:
        return PlanInput(**self.model_dump(exclude={"measure_id"}))


class SessionTagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pilot: bool | None = None
    decision: str | None = Field(None, pattern="^(include|exclude|undecided)$")
    reason: str = Field(min_length=1, max_length=4000)


class CalibrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: dict[str, bool]
    scenarios: dict[str, str] | None = None
    source: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def scenarios_belong_to_labelled_sessions(self):
        if self.scenarios and set(self.scenarios) - set(self.labels):
            raise ValueError("Every scenario must belong to a labelled session")
        return self


# Replicate counts for the non-compliance simulation. Memory and time scale with
# n_per_arm x reps, so n_per_arm is capped; tests set the counts small.
NONCOMPLIANCE_REPS = 2000
NONCOMPLIANCE_REQUIRED_N_REPS = 1000
NONCOMPLIANCE_MAX_N_PER_ARM = 1000
NONCOMPLIANCE_MAX_ABS_EFFECT = 10  # SD units; beyond this is not a plausible effect
NONCOMPLIANCE_REQUIRED_N_LIMIT = 2000
NONCOMPLIANCE_REQUIRED_N_ESTIMATORS = ("itt", "exclude-detected")
NO_CALIBRATION = (
    "Calibration rates are not available yet; "
    "enter sensitivity and specificity instead."
)


class NonComplianceRequest(BaseModel):
    """Range checks live in `Scenario`, so every refusal is a readable sentence."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    effect_d: float
    n_per_arm: int
    control_violation: float
    treatment_nonuse: float
    mechanism: str
    mix: str | None = None
    sensitivity: float | None = None
    specificity: float | None = None


def noncompliance_detection(body: NonComplianceRequest) -> dict:
    """Resolve the telemetry's sensitivity and specificity, or raise ValueError."""
    if body.mix is not None and body.sensitivity is not None:
        raise ValueError("Pass either a mix or a sensitivity, not both")
    if body.mix is None:
        if body.sensitivity is None:
            raise ValueError("Pass a mix or a sensitivity with a specificity")
        if body.specificity is None:
            raise ValueError("Enter a specificity together with the sensitivity")
        return {
            "sensitivity": body.sensitivity,
            "specificity": body.specificity,
            "source": "entered",
        }
    per_route, specificity = calibration_rates.PER_ROUTE, calibration_rates.SPECIFICITY
    if per_route is None or specificity is None:
        raise ValueError(NO_CALIBRATION)
    if body.specificity is not None:
        raise ValueError(
            "A route mix uses the calibrated specificity; do not enter one"
        )
    if body.mix not in MIXES:
        raise ValueError(f"Unknown mix {body.mix!r}; choose one of {sorted(MIXES)}")
    sensitivity = mixed_sensitivity(per_route, MIXES[body.mix])
    if not -1e-9 <= sensitivity <= 1 + 1e-9:
        raise ValueError(f"Calibrated sensitivity must be in [0, 1], got {sensitivity}")
    return {
        "sensitivity": min(1.0, max(0.0, sensitivity)),  # absorb float rounding
        "specificity": specificity,
        "source": "calibration",
    }


TEST_RECIPES = {
    "mann-whitney": {
        "two-group-nonparametric",
        "typed-measures",
        "gaze-by-condition",
    },
    "wilcoxon": {"paired-nonparametric", "typed-measures", "gaze-by-condition"},
    "two-sample-t": {"mean-comparison"},
    "paired-t": {"mean-comparison"},
    "mcnemar": {"typed-measures", "two-proportion"},
    "fisher": {"typed-measures", "two-proportion"},
}


def check_plan(body: PlanRequest, proto: dict) -> dict | None:
    replace(body.assumptions(), factors=bool(proto.get("factors"))).validate()
    if len(proto.get("conditions", [])) < 2:
        raise ValueError(
            "This study has one condition, so there is no comparison to plan."
        )
    participants = proto.get("participants", {})
    if body.design != participants.get(
        "design"
    ) or body.counterbalanced != participants.get("counterbalanced"):
        raise ValueError(
            "The design or the order of conditions differs from the applied "
            "protocol. Reload the page and try again."
        )
    recipes = {r for e in proto.get("analysisPlan", []) for r in e.get("recipes", [])}
    measure = next(
        (m for m in normalized_measures(proto) if m["id"] == body.measure_id), None
    )
    if body.measure_id and not measure:
        raise ValueError(
            "This measure isn’t in the applied protocol. Reload the page and try again."
        )
    if body.test not in TEST_RECIPES or not recipes & TEST_RECIPES[body.test]:
        raise ValueError("The applied protocol’s analysis plan doesn’t run this test.")
    if measure and (
        measure.get("legacy")
        or measure["analysisRecipe"] not in TEST_RECIPES[body.test]
        or (body.test in ON_SHARES) != bool(counted_answer(proto, measure))
    ):
        raise ValueError("This measure isn’t analysed with this test.")
    if proto.get("protocolVersion", 1) >= 6 and not measure:
        raise ValueError("Choose a measure to plan for.")
    if body.covariate_correlation and not proto.get("covariate"):
        raise ValueError(
            "Adjusting for a pre-task measure needs one declared in the protocol."
        )
    if (
        body.test.endswith("-t")
        and body.distribution == "log-normal"
        and (not measure or measure.get("analysisScale") != "log")
    ):
        raise ValueError(
            "Planning on a log scale needs the measure set to the log scale "
            "in the protocol."
        )
    if measure:
        if len({outcome_unit(field) for field in measure["fields"]}) != 1:
            raise ValueError("Planning needs a measure with one recorded value.")
        if measure["analysisRecipe"] in {
            "paired-nonparametric",
            "two-group-nonparametric",
        } and measure["fields"] != ["task_outcome.firstGreenMs"]:
            raise ValueError(
                "This analysis plans only the time to the first passing test."
            )
        if (
            measure.get("analysisScale", "raw") == "log"
            and body.distribution != "log-normal"
        ):
            raise ValueError(
                "A log-scale outcome requires log-normal planning assumptions"
            )
    return measure


def saved_plan(s, study_id: str, proto: dict, inputs: dict, result: dict, now) -> dict:
    record = StudyPlan(
        study_id=study_id,
        protocol_version=proto["protocolVersion"],
        protocol_hash=content_hash(proto),
        protocol=proto,
        inputs=inputs,
        result=result,
        created_at=now(),
    )
    s.add(record)
    s.flush()
    return {
        **result,
        "planId": record.id,
        "createdAt": record.created_at,
        "protocol": provenance(proto),
        "measureId": inputs.get("measure_id"),
    }


def saved_plans(s, study_id: str, proto: dict) -> list[dict]:
    """The newest plan of each measure the protocol still has, newest first."""
    typed = {m["id"] for m in normalized_measures(proto) if not m.get("legacy")}
    measures = typed or {None}
    plans = {}
    for record in s.scalars(
        select(StudyPlan)
        .where(StudyPlan.study_id == study_id)
        .order_by(StudyPlan.id.desc())
    ):
        measure = record.inputs.get("measure_id")
        if measure in measures and measure not in plans:
            plans[measure] = {
                **record.result,
                "planId": record.id,
                "createdAt": record.created_at,
                "protocol": provenance(record.protocol),
                "measureId": measure,
                "stale": record.protocol_hash != content_hash(proto),
            }
    return list(plans.values())


def relation_plan(proto: dict) -> dict:
    """What a study that relates its measures can show with the people it plans."""
    planned, tested = proto["participants"]["planned"], relation_count(proto)
    return {
        "tested": tested,
        "weakest": weakest_relation(planned, tested),
        "medium": MEDIUM_RELATION,
        "needed": people_to_relate(tested),
        "interval": spearman_interval(MEDIUM_RELATION, planned),
    }


def decision_records(s, study_id: str) -> dict:
    return {
        a.session_id: {
            "pilot": bool(a.pilot),
            "decision": a.decision,
            "reason": a.reason,
            "decidedBy": a.decided_by,
            "updatedAt": a.updated_at,
        }
        for a in s.scalars(
            select(SessionAnnotation).where(SessionAnnotation.study_id == study_id)
        )
    }


def audit_records(s, study_id: str) -> list[dict]:
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "record": r.record,
            "recordedBy": r.recorded_by,
            "createdAt": r.created_at,
        }
        for r in s.scalars(
            select(StudyAuditRecord)
            .where(StudyAuditRecord.study_id == study_id)
            .order_by(StudyAuditRecord.id)
        )
    ]


NO_PILOTS = (
    "No sessions are tagged as pilot sessions yet. In Run, open a session, "
    "choose Pilot under In the analysis, then try again."
)
MS_PER_MINUTE = 60_000


def too_few_pilots(found: int, per_condition: bool) -> str:
    """The sentence for a pilot too small to estimate a spread from."""
    where = " in each condition" if per_condition else ""
    have = "none" if found == 0 else str(found)
    return (
        "This needs at least two pilot participants with a recorded result"
        f"{where}. So far there {'is' if found == 1 else 'are'} {have}. Tag more "
        "pilot sessions in Run, then try again."
    )


def expected_to_complete(recruits: int, dropout: float) -> int:
    return math.floor(recruits * (1 - dropout) + 1e-9)


def planned_power(result: dict, inputs: PlanInput, recruits: int) -> dict | None:
    """Power with the participants the protocol plans to recruit.

    ``recruits`` includes the people expected to drop out, like the plan's own
    "recruit" figure. Read from the computed curve when it holds the size of
    those who complete, so a simulation plan costs nothing extra; otherwise
    computed once."""
    completing = expected_to_complete(recruits, inputs.dropout)
    if completing > 1000:
        return None  # beyond the sizes the planner works with
    arms = inputs.arms
    n = completing // arms
    if n < 2:
        point = {"power": 0.0}  # no test can find a difference with one person
    else:
        point = next((p for p in result["curve"] if p["nPerArm"] == n), None)
        point = point or power_at(inputs, n)
    return {
        "recruited": recruits,
        "totalN": n * arms,
        "nPerArm": n,
        "power": float(point["power"]),
        "ci": point.get("ci"),
    }


def capture_gaps(rows: list[dict]) -> list[dict]:
    """Why one session's recording can't be reviewed in full, as separate facts.

    The audit gives one reason for all of them. A setting that was switched off,
    a session that has not ended and events that never arrived need different
    answers from the researcher."""
    events = [r for r in rows if r.get("source", "studycode") == "studycode"]
    if not events:
        return [{"code": "no-editor-data"}]
    gaps = []
    kinds = {r.get("type") for r in events}
    seqs = {r["seq"] for r in events if isinstance(r.get("seq"), int)}
    missing = max(seqs) + 1 - len(seqs) if seqs else 0
    if missing or "session_start" not in kinds:
        gaps.append({"code": "events-missing", "events": missing})
    if "session_end" not in kinds:
        gaps.append({"code": "not-ended"})
    reported = [
        (r.get("payload") or {}).get("auditCapture") or {}
        for r in events
        if r.get("type") == "environment_snapshot"
    ]
    settings = ("aiLifecycle", "editBursts", "clipboard")
    off = [k for k in settings if any(c.get(k) is False for c in reported)]
    if off and not any(all(c.get(k) is True for k in settings) for c in reported):
        gaps.append({"code": "capture-off", "settings": off})
    return gaps or [{"code": "capture-not-reported"}]


def register_routes(app, db, study_access, resolve_protocol, joined_rows, now):
    def protocol(s, study_id):
        proto = resolve_protocol(s, study_id)
        if proto is None:
            raise HTTPException(
                409,
                "This study has no protocol applied yet. Apply a protocol first.",
            )
        return proto

    def planned_inputs(body: "PlanRequest", proto: dict) -> tuple[PlanInput, int]:
        """The request's assumptions at the protocol's planned size, and that size.

        The protocol says how many people to recruit. The planner works with
        those who complete, so the expected dropout comes off first."""
        planned = (proto.get("participants") or {}).get("planned")
        if not isinstance(planned, int):
            planned = body.planned_n
        completing = expected_to_complete(planned, body.dropout)
        main = main_answer(proto)
        asked = "interaction" if body.interaction else "first"
        if main == "second" and not body.interaction:
            asked = main  # everyone meets both factors, so they need as many
        # The planner works with 4 to 1000 participants.
        inputs = {
            **asdict(body.assumptions()),
            "planned_n": min(1000, max(4, completing)),
            "conditions": len(proto["conditions"]),
            "factors": bool(proto.get("factors")),
            "split": one_level_each(proto),
            "answers": answers_sharing(proto, asked),
        }
        PlanInput(**inputs).validate()
        return PlanInput(**inputs), planned

    @app.get("/studies/{study_id}/plan", dependencies=[study_access])
    def get_plan(study_id: str, s=db):
        proto = protocol(s, study_id)
        return {
            "plans": saved_plans(s, study_id, proto),
            "countedAnswers": {
                m["id"]: answer
                for m in normalized_measures(proto)
                if not m.get("legacy") and (answer := counted_answer(proto, m))
            },
            "protocol": proto,
            "decisions": decision_records(s, study_id),
            "aiAccessWarnings": ai_access_warnings(proto),
            "cycle": cycle_length(proto),
            "relations": relation_plan(proto) if relates(proto) else None,
        }

    @app.post("/studies/{study_id}/plan", dependencies=[study_access])
    def create_plan(study_id: str, body: PlanRequest, s=db):
        proto = protocol(s, study_id)
        try:
            measure = check_plan(body, proto)
            inputs, recruits = planned_inputs(body, proto)
            result = plan_study(inputs)
            result["plannedPower"] = planned_power(result, inputs, recruits)
            result["outcomeUnit"] = (
                "percentage points"
                if body.distribution == "binary"
                else outcome_unit(
                    measure["fields"][0] if measure else None,
                    "log" if body.distribution == "log-normal" else "raw",
                )
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        saved = {**result["inputs"], "measure_id": body.measure_id}
        return saved_plan(s, study_id, proto, saved, result, now)

    @app.post(
        "/studies/{study_id}/pilot-variance",
        dependencies=[study_access],
    )
    def pilot_update(study_id: str, body: PlanRequest, s=db):
        proto = protocol(s, study_id)
        try:
            measure = check_plan(body, proto)
            if body.distribution == "ordinal":
                raise ValueError(
                    "Ratings can’t give the spread on the hidden scale this plan "
                    "uses, so the pilot can’t update it."
                )
            if body.distribution == "binary" or (
                measure and len(measure["fields"]) > 1
            ):
                raise ValueError(
                    "The pilot can’t give a spread for this measure. Enter what you "
                    "expect instead."
                )
            field = measure["fields"][0] if measure else "task_outcome.firstGreenMs"
            pid_rows = joined_rows(s, study_id)
            tagged = {r["sessionId"] for r in pid_rows if r.get("pilot")}
            if not tagged:
                raise ValueError(NO_PILOTS)
            rows = [
                r
                for r in pid_rows
                if r["sessionId"] in tagged and r.get("inclusionDecision") != "exclude"
            ]
            scale = "log" if body.distribution == "log-normal" else "raw"
            values = participant_outcomes(
                rows,
                proto,
                field,
                measure.get("instrument") if measure else None,
                scale,
            )
            unit = outcome_unit(field, scale)
            if unit == "minutes" and field.endswith("Ms"):
                values = {key: value / MS_PER_MINUTE for key, value in values.items()}
            conditions = proto["conditions"]
            ids = {p for p, c in values}
            if body.design == "within-subjects":
                own = {
                    p: found
                    for found in arms(proto).values()
                    for p in ids
                    if all((p, c) in values for c in found)
                }
                ids = set(own)
                if len(ids) < 2:
                    raise ValueError(too_few_pilots(len(ids), per_condition=False))
                table = np.array([[values[(p, c)] for c in own[p]] for p in ids])
                df = (len(ids) - 1) * (table.shape[1] - 1)
                if proto.get("factors") and not one_level_each(proto):
                    # The spread of each factor's difference, averaged over the other.
                    table = table @ np.array([[1, 1], [1, -1], [-1, 1], [-1, -1]]) / 2
                    squares = float(np.sum((table - table.mean(axis=0)) ** 2))
                    df = (len(ids) - 1) * 2
                else:
                    # That of a difference between two conditions, pooled over pairs.
                    own = table.mean(axis=1, keepdims=True) + table.mean(axis=0)
                    squares = 2 * float(np.sum((table - own + table.mean()) ** 2))
            else:
                if any(sum((p, c) in values for c in conditions) != 1 for p in ids):
                    raise ValueError(
                        "Some pilot participants have sessions in more than one group, "
                        "so the groups aren’t separate. Exclude or untag those "
                        "sessions, then try again."
                    )
                groups = [
                    np.array([v for (p, c), v in values.items() if c == cond])
                    for cond in conditions
                ]
                if min(map(len, groups)) < 2:
                    raise ValueError(
                        too_few_pilots(min(map(len, groups)), per_condition=True)
                    )
                squares = float(sum(np.sum((g - g.mean()) ** 2) for g in groups))
                df = len(ids) - len(groups)
            variance = estimate_variance(squares, df, len(ids))
            variance["sessionIds"] = sorted(tagged)
            variance["field"] = field
            variance["unit"] = unit
            if body.period_effect or body.order_effect:
                raise ValueError(
                    "The pilot can’t update a plan that includes order effects, "
                    "so no new sample size is given."
                )
            if body.covariate_correlation:
                raise ValueError(
                    "The pilot can’t update a plan adjusted for a pre-task "
                    "measure, so no new sample size is given."
                )
            assumed, recruits = planned_inputs(body, proto)
            # Without an SD of the researcher's own there was no plan to compare with.
            before = plan_study(assumed) if "sd" in body.model_fields_set else None
            inputs = {**asdict(assumed), "sd": variance["sd"]}
            after = plan_study(PlanInput(**inputs), pilot=variance)
            if before:
                after["before"] = before
            after["plannedPower"] = planned_power(after, PlanInput(**inputs), recruits)
            after["outcomeUnit"] = unit
            after["pilotSensitivity"] = [
                {
                    "sd": sd,
                    "required": plan_study(
                        PlanInput(**{**inputs, "sd": sd}), pilot=variance
                    )["required"],
                }
                for sd in variance["sdCI"]
            ]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return saved_plan(
            s, study_id, proto, {**inputs, "measure_id": body.measure_id}, after, now
        )

    @app.post(
        "/studies/{study_id}/plan/noncompliance",
        dependencies=[study_access],
    )
    def noncompliance(study_id: str, body: NonComplianceRequest):
        # A what-if on entered or calibrated rates: it reads and writes no study data.
        try:
            if body.n_per_arm > NONCOMPLIANCE_MAX_N_PER_ARM:
                raise ValueError(
                    f"n_per_arm must be at most {NONCOMPLIANCE_MAX_N_PER_ARM}"
                )
            limit = NONCOMPLIANCE_MAX_ABS_EFFECT
            if abs(body.effect_d) > limit:
                raise ValueError(f"effect_d must be between -{limit} and {limit}")
            detection = noncompliance_detection(body)
            scenario = Scenario(
                effect_d=body.effect_d,
                n_per_arm=body.n_per_arm,
                control_violation=body.control_violation,
                treatment_nonuse=body.treatment_nonuse,
                mechanism=body.mechanism,
                sensitivity=detection["sensitivity"],
                specificity=detection["specificity"],
            )
            return {
                "estimators": simulate(scenario, reps=NONCOMPLIANCE_REPS),
                "requiredN": {
                    name: required_n(
                        scenario,
                        name,
                        reps=NONCOMPLIANCE_REQUIRED_N_REPS,
                        max_n=NONCOMPLIANCE_REQUIRED_N_LIMIT,
                    )
                    for name in NONCOMPLIANCE_REQUIRED_N_ESTIMATORS
                },
                "detection": detection,
            }
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get(
        "/studies/{study_id}/control-arm-audit",
        dependencies=[study_access],
    )
    def control_audit(study_id: str, s=db):
        proto = protocol(s, study_id)
        rows = joined_rows(s, study_id)
        audit = audit_sessions(
            rows,
            proto.get("controlConditions", []),
            decision_records(s, study_id),
        )
        incomplete = {
            entry["sessionId"]: []
            for entry in audit["sessions"]
            if not entry["captureComplete"]
        }
        for row in rows:
            if row["sessionId"] in incomplete:
                incomplete[row["sessionId"]].append(row)
        for entry in audit["sessions"]:
            found = incomplete.get(entry["sessionId"])
            entry["captureGaps"] = capture_gaps(found) if found else []
        return {**audit, "records": audit_records(s, study_id)}

    @app.post(
        "/studies/{study_id}/sessions/{session_id}/annotation",
        dependencies=[study_access],
    )
    def annotate(
        study_id: str,
        session_id: str,
        body: SessionTagRequest,
        s=db,
    ):
        rows = joined_rows(s, study_id)
        if not any(r["sessionId"] == session_id for r in rows):
            raise HTTPException(
                404,
                "This session isn’t among the study’s recorded sessions. Reload "
                "the page to see the current sessions.",
            )
        record = s.get(SessionAnnotation, session_id)
        if record is not None and record.study_id != study_id:
            raise HTTPException(404, "Session not found")
        if record is None:
            record = SessionAnnotation(
                session_id=session_id,
                study_id=study_id,
                pilot=0,
                decision="undecided",
                reason="",
                decided_by="",
                updated_at=now(),
            )
            s.add(record)
        if body.pilot is not None:
            record.pilot = int(body.pilot)
        if body.decision is not None:
            record.decision = body.decision
        record.reason, record.decided_by, record.updated_at = (
            body.reason,
            RESEARCHER,
            now(),
        )
        s.flush()
        decision = decision_records(s, study_id)[session_id]
        s.add(
            StudyAuditRecord(
                study_id=study_id,
                kind="session-decision",
                record={"sessionId": session_id, **decision},
                recorded_by=RESEARCHER,
                created_at=now(),
            )
        )
        return decision

    @app.post(
        "/studies/{study_id}/audit-calibration",
        dependencies=[study_access],
    )
    def calibration(study_id: str, body: CalibrationRequest, s=db):
        proto = protocol(s, study_id)
        # Calibration sessions may run in any declared condition, not only the
        # control arm, so scripted scenarios can cover every route.
        audit = audit_sessions(joined_rows(s, study_id), proto.get("conditions", []))
        known = {row["sessionId"] for row in audit["sessions"]}
        if not body.labels or set(body.labels) - known:
            raise HTTPException(
                422,
                "Choose at least one of this study’s recorded sessions, then try "
                "again.",
            )
        result = {
            **calibration_report(audit, body.labels, body.scenarios),
            "source": body.source,
            "labels": body.labels,
            "scenarios": body.scenarios,
            "protocolHash": content_hash(proto),
            "labelPolicy": "Researcher-supplied independent truth; no inferred labels",
        }
        s.add(
            StudyAuditRecord(
                study_id=study_id,
                kind="calibration",
                record=result,
                recorded_by=RESEARCHER,
                created_at=now(),
            )
        )
        return result

    @app.get("/studies/{study_id}/lineage", dependencies=[study_access])
    def lineage(
        study_id: str,
        originalStudyId: str | None = None,
        s=db,
    ):
        proto = protocol(s, study_id)
        target = originalStudyId or proto.get("rerunOf")
        if not target:
            return {
                "rerun": provenance(proto),
                "original": None,
                "fields": [],
                "pooled": False,
            }
        if len(target) == 64:
            match = s.scalar(
                select(StudyPlan)
                .where(StudyPlan.protocol_hash == target)
                .order_by(StudyPlan.id)
                .limit(1)
            )
            if match is None:
                raise HTTPException(404, "Original protocol hash was not recorded")
            target = match.study_id
            original = match.protocol
        else:
            original = protocol(s, target)
        return compare_designs(original, proto)
