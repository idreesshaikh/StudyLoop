"""The plan a design conversation keeps.

The conversation's memory is this record, not the chat: what the researcher said,
what the assistant suggested and why, and which topics are closed. Every turn that
changes it stores the whole record as one ``set-plan`` move, so the latest one that
stands is the plan, and undoing a change is rejecting its move.

The compiler turns the plan into a protocol draft the way the form does
(:mod:`middleware.protocol_form`). The model never writes the protocol, and nothing
reaches it until the researcher applies the reviewed draft.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from protocol.assignment import combined
from protocol.capture import STUDYCODE_INSTRUMENTS
from protocol.measure_catalog import catalog_entry, recorders_for
from protocol.measures import (
    ANSWERED_BY,
    AREAS,
    EACH_PICTURE,
    RESULTS,
    STATEMENTS,
    area_measure,
    own_statements_in,
    relates,
)
from pydantic import ValidationError

from middleware import compiler
from middleware.protocol_form import PlanError, form_moves, join
from middleware.schemas import ManualProtocolIn

log = logging.getLogger(__name__)

PLAN_KIND = "set-plan"

#: What a protocol needs, in the order a plan is read, by the words for each part.
NEEDED = {
    "title": "the study’s name",
    "researchQuestions": "the research question",
    "conditions": "what is compared",
    "design": "who does what",
    "participantDescription": "who takes part",
    "plannedParticipants": "how many people",
    "tasks": "what people do",
    "outcomes": "what is measured",
    "sessionMinutes": "how long a visit takes",
}
#: The other things a plan can say. A protocol stands without them.
OPTIONAL = (
    "factors",
    "secondFactor",
    "mainAnswer",
    "mainMeasure",
    "relate",
    "groups",
    "counterbalanced",
    "tasksPerCondition",
    "measureIds",
    "statements",
    "statementAnswers",
    "perPicture",
    "results",
    "areas",
    "recorders",
    "studyCode",
    "controlConditions",
)
FIELDS = (*(name for name in NEEDED if name != "outcomes"), *OPTIONAL)

_TASK_KEYS = ("id", "title", "description", "minutes")


def unset(value: object) -> bool:
    """Nothing was decided. "No" is a decision."""
    return value is not False and value in (None, "", 0, [])


@dataclass
class Plan:
    """The record: the plan's values, and what the conversation knows beside them."""

    values: dict = field(default_factory=dict)
    #: The values the assistant chose, each with its reason. All others are the
    #: researcher's or come from their protocol.
    suggested: dict[str, str] = field(default_factory=dict)
    #: ``asked``: topics already asked about. ``handedOver``: the researcher left the
    #: rest to the assistant. The others are in :mod:`middleware.design_dialogue`.
    notes: dict = field(default_factory=dict)
    #: The draft the plan lies over: a template, or the applied protocol.
    base: dict = field(default_factory=dict)

    def has(self, name: str) -> bool:
        if name == "outcomes":
            own = ("measureIds", "statements", "results", "areas")
            return any(self.has(name) for name in own)
        return not unset(self.values.get(name))

    def said(self, name: str) -> bool:
        """Whether the value is the researcher's own."""
        return self.has(name) and name not in self.suggested

    def missing(self) -> list[str]:
        return [name for name in NEEDED if not self.has(name)]

    def suggest(self, name: str, value: object, why: str) -> None:
        """Choose a value for the researcher, never over one of theirs."""
        if not unset(value) and not self.said(name):
            self.values[name] = value
            self.suggested[name] = why

    def state(self, name: str, value: object) -> None:
        """Record what the researcher said, whatever stood there before."""
        if not unset(value):
            self.values[name] = value
            self.suggested.pop(name, None)

    def patch(self, study_id: str) -> dict:
        return {
            "studyId": study_id,
            "part": "plan",
            "plan": {name: self.values[name] for name in FIELDS if self.has(name)},
            "suggested": [
                {"field": name, "why": why} for name, why in self.suggested.items()
            ],
            "notes": self.notes,
        }


def outcomes(values: dict) -> list[str]:
    """What a plan measures: catalogue ids, the own questions, and the names of what the
    researcher enters and of the areas people look at."""
    return [
        *(values.get("measureIds") or []),
        *([STATEMENTS] if values.get("statements") else []),
        *(row["name"] for row in values.get("results") or []),
        *map(area_measure, values.get("areas") or []),
    ]


def plan_of(draft: dict | None) -> dict:
    """What a protocol draft states of a plan. A starting protocol can be partial, so
    a section of the wrong type reads as unset."""
    draft = draft if isinstance(draft, dict) else {}

    def section(key: str) -> dict:
        value = draft.get(key)
        return value if isinstance(value, dict) else {}

    def rows(key: str) -> list:
        value = draft.get(key)
        return value if isinstance(value, list) else []

    people, session = section("participants"), section("session")
    instruments = section("instruments")
    tasks = [
        {key: task[key] for key in _TASK_KEYS if task.get(key)}
        for task in rows("tasks")
        if isinstance(task, dict) and task.get("description")
    ]
    if not tasks and session.get("taskDescription"):
        tasks = [{"description": str(session["taskDescription"])}]
    surveys = {
        survey.get("id"): survey
        for survey in instruments.get("surveys") or []
        if isinstance(survey, dict)
    }
    asked = own_statements_in(draft) or {}
    items = asked.get("items") or []
    scale = items[0]["scale"] if items else {}
    values = {
        "title": section("study").get("title"),
        "researchQuestions": [
            row["text"]
            for row in rows("researchQuestions")
            if isinstance(row, dict) and row.get("text")
        ],
        "conditions": [str(name) for name in rows("conditions")],
        "factors": rows("factors"),
        "secondFactor": people.get("secondFactor"),
        "mainAnswer": draft.get("mainAnswer"),
        "design": people.get("design"),
        "groups": people.get("groups"),
        "counterbalanced": people.get("counterbalanced"),
        "participantDescription": people.get("description"),
        "plannedParticipants": people.get("planned"),
        "tasks": tasks,
        "tasksPerCondition": people.get("tasksPerCondition"),
        "sessionMinutes": session.get("durationMinutes"),
        "measureIds": [
            row["id"]
            for row in rows("measures")
            if isinstance(row, dict)
            and row.get("id")
            and row.get("instrument") not in (*ANSWERED_BY, asked.get("id"))
        ],
        "mainMeasure": next(
            (
                row.get("construct")
                if row.get("instrument") in ANSWERED_BY
                else row["id"]
                for row in rows("measures")
                if isinstance(row, dict) and row.get("id") == draft.get("mainMeasure")
            ),
            None,
        ),
        "relate": relates(draft) or None,
        "statements": [item["text"] for item in items],
        "statementAnswers": {
            "points": int(scale["max"] - scale["min"] + 1),
            "low": scale.get("lowLabel") or "",
            "high": scale.get("highLabel") or "",
        }
        if scale
        else None,
        "perPicture": asked.get("timing") == EACH_PICTURE or None,
        "results": [
            {"name": item["text"], "highest": int(item["scale"]["max"])}
            for item in (surveys.get(RESULTS) or {}).get("items") or []
        ],
        "areas": [
            item["text"] for item in (surveys.get(AREAS) or {}).get("items") or []
        ],
        "recorders": list(instruments.get("recorders") or []),
        "controlConditions": [str(name) for name in rows("controlConditions")],
    }
    return {name: value for name, value in values.items() if not unset(value)}


_PROBLEMS = {
    "title": "the study needs a name of 3 to 160 characters",
    "researchQuestions": "the study needs one to six research questions",
    "conditions": "a study has 1 to 12 conditions",
    "participantDescription": "the plan has to say who takes part",
    "plannedParticipants": "the number of participants is between 4 and 1,000",
    "taskEdits": "each task needs a description, and a study has at most 12",
    "taskDescription": "the plan has to say what participants do",
    "sessionMinutes": "a visit lasts between 15 and 1,440 minutes",
    "measures": "a study has at most 30 measures",
    "statements": "a study has at most 20 questions of its own",
    "results": "a study has at most 20 results you enter",
    "areas": "a study has at most 20 areas",
}


def form_of(plan: dict, base: dict | None) -> ManualProtocolIn:
    """The plan as the form would send it. Raises :class:`PlanError` when it can't."""
    base = base or {}
    names = {
        row["id"]: str(row.get("construct") or row["id"])
        for row in base.get("measures") or []
        if isinstance(row, dict) and row.get("id")
    }
    chosen = [
        ident
        for ident in dict.fromkeys(plan.get("measureIds") or [])
        if not ident.startswith(tuple(f"{own}-" for own in ANSWERED_BY))
        and not (plan.get("statements") and ident == STATEMENTS)
    ]
    # A study keeps a measure of its own that isn't in the catalogue.
    kept = [i for i in chosen if catalog_entry(i) is None and i in names]
    fresh = [i for i in chosen if catalog_entry(i) is not None][: 6 - len(kept)]
    asks = list(plan.get("statements") or [])
    results = list(plan.get("results") or [])
    areas = list(plan.get("areas") or [])
    if not (kept or fresh or asks or results or areas):
        raise PlanError("the plan needs something to measure")
    recorded: dict = {}
    if any(catalog_entry(i)["instrument"] in STUDYCODE_INSTRUMENTS for i in fresh):
        recorded = {"studyCode": True}
    elif not base.get("instruments") or plan.get("studyCode") is False:
        # Nothing chosen needs an editor, so StudyGaze runs the sessions.
        recorded = {"studyCode": False}
    wanted = list(plan.get("recorders") or [])
    wanted += recorders_for(fresh, wanted)
    wanted += ["gaze"] if areas else []
    if recorded.get("studyCode") is False or wanted:
        recorded["recorders"] = list(dict.fromkeys(wanted)) or ["screen"]
    existing = {
        row.get("id") for row in base.get("tasks") or [] if isinstance(row, dict)
    }
    tasks = [
        {
            **{key: task[key] for key in ("title", "minutes") if task.get(key)},
            **({"id": task["id"]} if task.get("id") in existing else {}),
            "description": task["description"],
        }
        for task in plan.get("tasks") or []
    ]
    if not tasks:
        raise PlanError(_PROBLEMS["taskDescription"])
    # With one condition everyone does every task, as in each of several groups.
    within = (
        plan.get("design") != "between-subjects"
        and len(plan.get("conditions") or []) != 1
    )
    # The conversation asks about the order of conditions. The order of tasks is chosen
    # in the form, and stays.
    people = base.get("participants") or {}
    rotates = (
        plan.get("counterbalanced") is not False
        if within
        else people.get("design") == "between-subjects"
        and people.get("counterbalanced") is True
    )
    factors = plan.get("factors") or []
    if not within or combined(factors) != plan.get("conditions"):
        factors = []  # one of the combinations was renamed or left out
    split = plan.get("secondFactor") if factors else None
    if plan.get("controlConditions"):
        recorded["controlConditions"] = [
            name
            for name in plan["controlConditions"]
            if name in (plan.get("conditions") or [])
        ]
    if asks and plan.get("statementAnswers"):
        recorded["statementAnswers"] = plan["statementAnswers"]
    try:
        return ManualProtocolIn(
            title=plan.get("title"),
            researchQuestions=plan.get("researchQuestions"),
            design="within-subjects" if within else "between-subjects",
            groups=bool(plan.get("groups") and (split or not within)),
            counterbalanced=rotates,
            conditions=plan.get("conditions"),
            factors=factors,
            secondFactor=split,
            mainAnswer=plan.get("mainAnswer") if factors else None,
            participantDescription=plan.get("participantDescription"),
            plannedParticipants=plan.get("plannedParticipants"),
            taskDescription=tasks[0]["description"],
            taskEdits=tasks,
            tasksPerCondition=plan.get("tasksPerCondition"),
            sessionMinutes=plan.get("sessionMinutes"),
            measures=[
                *(names[i] for i in kept),
                *(catalog_entry(i)["construct"] for i in fresh),
            ],
            measureIds=fresh,
            existingMeasureIds=kept,
            typedMeasures=True,
            mainMeasure=plan.get("mainMeasure") or "",
            relate=bool(plan.get("relate")),
            statements=asks,
            results=results,
            areas=areas,
            perPicture=bool(plan.get("perPicture")),
            **recorded,
        )
    except (ValidationError, TypeError) as exc:
        log.info("the plan is unusable: %s", exc)
        places = (
            dict.fromkeys(str(e["loc"][0]) for e in exc.errors() if e["loc"])
            if isinstance(exc, ValidationError)
            else {}
        )
        reasons = [_PROBLEMS[name] for name in places if name in _PROBLEMS]
        raise PlanError(join(reasons[:3]) or "the plan is incomplete") from exc


def is_plan_card(move: dict) -> bool:
    return move.get("kind") == PLAN_KIND


def _card_values(move: dict) -> dict:
    values = (move.get("patch") or {}).get("plan")
    values = dict(values) if isinstance(values, dict) else {}
    # Studies planned before 2027 hold one task as a text.
    if text := values.pop("taskDescription", None):
        values.setdefault("tasks", [{"description": text}])
    return {name: value for name, value in values.items() if name in FIELDS}


def _anchor(moves: list[dict]) -> int:
    """The last saved form. It states the whole plan, so cards before it are done."""
    for i in range(len(moves) - 1, -1, -1):
        move = moves[i]
        if (
            move.get("status") == "accepted"
            and not is_plan_card(move)
            and (move.get("patch") or {}).get("manual")
        ):
            return i
    return -1


def _standing(moves: list[dict], base_yaml: str | None) -> tuple[Plan, int]:
    """The plan as it stands, and the index of the move that holds it (-1: none)."""
    anchor = _anchor(moves)
    cards = [
        i
        for i, move in enumerate(moves)
        if i > anchor and is_plan_card(move) and move.get("status") == "accepted"
    ]
    last = cards[-1] if cards else -1
    prefix = [m for m in (moves[:last] if cards else moves) if not is_plan_card(m)]
    base = compiler.compile_moves(prefix, base_yaml=base_yaml).draft
    plan = Plan(values=plan_of(base), base=base)
    for i in cards:
        patch = moves[i].get("patch") or {}
        values = _card_values(moves[i])
        if patch.get("part") == "plan":
            plan.values = values
            plan.suggested = {}
            plan.notes = dict(patch.get("notes") or {})
        else:
            plan.values.update(values)
        plan.suggested.update(
            {
                row["field"]: str(row.get("why") or "")
                for row in patch.get("suggested") or []
                if isinstance(row, dict) and row.get("field") in values
            }
        )
    return plan, last


def plan_state(moves: list[dict], base_yaml: str | None = None) -> Plan:
    return _standing(moves, base_yaml)[0]


@dataclass
class Expansion:
    moves: list[dict]
    #: What the assistant chose, each with its reason.
    suggested: dict[str, str] = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    partial: dict | None = None


def expand_plan_cards(moves: list[dict], base_yaml: str | None = None) -> Expansion:
    """Replace the plan's moves with the template moves that build it, placed where
    the last of them stands. An unfinished plan builds nothing: the draft shows its
    values (``partial``) and names what is missing (``gaps``)."""
    if not any(is_plan_card(move) for move in moves):
        return Expansion(moves)
    plan, last = _standing(moves, base_yaml)
    rest = [m for m in moves if not is_plan_card(m)]
    if last < 0 or plan.notes.get("outside"):
        # Nothing to show for a study that can't run here.
        return Expansion(rest)
    if missing := plan.missing():
        return Expansion(
            rest,
            plan.suggested,
            gaps=[NEEDED[name] for name in missing],
            partial=plan.values,
        )
    card = moves[last]
    study_id = str(
        (card.get("patch") or {}).get("studyId")
        or (plan.base.get("study") or {}).get("id")
        or "study"
    )
    try:
        specs = build(plan, study_id)
    except PlanError as err:
        reason = str(err).rstrip(".")
        return Expansion(
            rest,
            plan.suggested,
            errors=[f"The plan can’t become a protocol: {reason}."],
            partial=plan.values,
        )
    built = [
        {
            **spec,
            "moveId": f"{card.get('moveId')}:plan-{k}",
            "status": "accepted",
            "grounding": [],
        }
        for k, spec in enumerate(specs, start=1)
    ]
    return Expansion(
        [m for m in moves[:last] if not is_plan_card(m)]
        + built
        + [m for m in moves[last + 1 :] if not is_plan_card(m)],
        plan.suggested,
    )


def build(plan: Plan, study_id: str) -> list[dict]:
    """The moves that build the plan's protocol. Raises :class:`PlanError`."""
    return form_moves(study_id, form_of(plan.values, plan.base), plan.base)


def project_partial(draft: dict, plan: dict) -> None:
    """Write an unfinished plan's values into a draft, for display."""
    if plan.get("title"):
        draft.setdefault("study", {})["title"] = plan["title"]
    if plan.get("researchQuestions"):
        draft["researchQuestions"] = [
            {"id": f"RQ-{i}", "text": text}
            for i, text in enumerate(plan["researchQuestions"], start=1)
        ]
    people = draft.setdefault("participants", {})
    for key, name in (
        ("design", "design"),
        ("groups", "groups"),
        ("secondFactor", "secondFactor"),
        ("counterbalanced", "counterbalanced"),
        ("planned", "plannedParticipants"),
        ("description", "participantDescription"),
    ):
        if plan.get(name) not in (None, ""):
            people[key] = plan[name]
    for name in ("conditions", "factors"):
        if plan.get(name):
            draft[name] = list(plan[name])
    if plan.get("mainAnswer"):
        draft["mainAnswer"] = plan["mainAnswer"]
    if plan.get("tasks"):
        draft["tasks"] = [
            {"id": f"task-{i}", **task} for i, task in enumerate(plan["tasks"], start=1)
        ]
    if plan.get("sessionMinutes"):
        draft.setdefault("session", {})["durationMinutes"] = plan["sessionMinutes"]
    names = {
        row["id"]: row
        for row in draft.get("measures") or []
        if isinstance(row, dict) and row.get("id")
    }
    measures = [
        names.get(ident)
        or {"id": ident, "construct": (catalog_entry(ident) or {}).get("construct")}
        for ident in plan.get("measureIds") or []
    ]
    if plan.get("statements"):
        measures.append({"id": STATEMENTS, "construct": "answers to own questions"})
    measures += [
        {"id": f"{RESULTS}-{i}", "construct": row["name"]}
        for i, row in enumerate(plan.get("results") or [])
    ]
    measures += [
        {"id": f"{AREAS}-{i}", "construct": area_measure(name)}
        for i, name in enumerate(plan.get("areas") or [])
    ]
    if measures:
        draft["measures"] = measures
