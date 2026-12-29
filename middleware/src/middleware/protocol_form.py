"""From a filled-in plan to the moves that build a protocol.

The protocol form and the design conversation both end here, so they build a study
in one way: :func:`form_moves` checks a plan against the current draft and returns
the template moves the compiler reads. What a plan doesn't state stays as the draft
has it.
"""

from __future__ import annotations

import itertools
import json

from protocol.assignment import assign, combined, cycle_length
from protocol.capture import RECORDERS, uses_studycode
from protocol.loader import questionnaire_errors
from protocol.measure_catalog import catalog_entry, recorders_for
from protocol.measures import (
    ANSWERED_BY,
    AREAS,
    RESULTS,
    STATEMENTS,
    own_areas,
    own_results,
    own_statements,
    own_statements_in,
    questionnaire_measures,
    shipped_instruments,
)
from protocol.versioning import version_record

from middleware import compiler
from middleware.schemas import ManualProtocolIn, QuickProtocolIn


class PlanError(ValueError):
    """The plan cannot become a protocol; the message says why, for the researcher."""


#: Instruments in the study's own words, which StudyGaze has the answers to.
OWN = (STATEMENTS, *ANSWERED_BY)


def join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def task_text(value: object) -> str:
    """Keep the researcher's task wording and paragraph breaks intact."""
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", errors="replace").decode("utf-8").strip()


CONDITIONS_CHANGED = (
    "The conditions changed in another window while this form was open. Load the "
    "newer draft to see them."
)


def condition_mapping(
    previous: list[str], names: list[str], sources: list[str | None] | None = None
) -> dict[str, str]:
    """Which earlier condition each new name continues.

    With ``sources`` (the name each field held when the form opened, ``None``
    for a new field) the mapping follows the fields, so a swap or a chain of
    renames keeps each condition's tasks and settings. Without it, unchanged
    names are matched first, so merely reordering keeps everything in place.
    """
    if sources is None:
        return dict(
            zip(
                (name for name in previous if name not in names),
                (name for name in names if name not in previous),
                strict=False,
            )
        )
    if len(sources) != len(names):
        raise PlanError(CONDITIONS_CHANGED)
    known = [source for source in sources if source is not None]
    if len(set(known)) != len(known) or any(s not in previous for s in known):
        raise PlanError(CONDITIONS_CHANGED)
    return {
        source: name
        for source, name in zip(sources, names, strict=True)
        if source is not None and source != name
    }


def _question_ids(
    current: dict, questions: list[str], sources: list[str | None] | None
) -> list[str]:
    """Which saved research question each new one continues, by id.

    ``sources`` names it for every field of the form (``None`` for a new field).
    Without them, unchanged texts are matched first and the rest in order, so a
    reworded question is still the same question. A new question never takes the
    id of a removed one, nor an id that a paper in the protocol still cites.
    """
    previous = current.get("researchQuestions") or []
    saved = {rq["id"]: rq.get("text") for rq in previous if rq.get("id")}
    if sources is None:
        by_text = {text: ident for ident, text in saved.items()}
        found = [by_text.get(question) for question in questions]
        rest = iter([ident for ident in saved if ident not in found])
        found = [ident or next(rest, None) for ident in found]
    else:
        found = list(sources)
        known = [ident for ident in found if ident is not None]
        if (
            len(found) != len(questions)
            or len(set(known)) != len(known)
            or any(ident not in saved for ident in known)
        ):
            raise PlanError(
                "The research questions changed in another window while this form "
                "was open. Load the newer draft to see them."
            )
    cited = [paper.get("justifies") or [] for paper in current.get("literature") or []]
    taken = {*saved, *itertools.chain(*cited)}
    fresh = (f"RQ-{n}" for n in itertools.count(1) if f"RQ-{n}" not in taken)
    return [ident or next(fresh) for ident in found]


def _fit_measure(measure: dict, design: str) -> dict:
    """A saved measure with an analysis that fits ``design``."""
    fitted = compiler.refit_measure(measure, design)
    if fitted is not None:
        return fitted
    raise PlanError(
        f"“{measure['construct']}” can’t be analysed in a {design} study. Choose "
        "another measure or change the design."
    )


def _answering(answers: dict[str, str], ident: str) -> dict:
    """The part of a measure that says which research question it answers."""
    return {"rq": answers[ident]} if ident in answers else {}


def _without_unused_surveys(
    current: dict, saved: dict[str, dict], kept: dict[str, dict], added: list[str]
) -> dict:
    """``current`` without the surveys that only removed measures used.

    Participants would still have to fill them in. A survey no measure ever used
    was added on purpose and stays.
    """
    used = [*kept.values(), *(catalog_entry(ident) for ident in added)]
    unused = {row.get("instrument") for row in saved.values()}
    unused -= {row["instrument"] for row in used}
    unused.discard((current.get("covariate") or {}).get("instrument"))
    instruments = current.get("instruments") or {}
    surveys = instruments.get("surveys") or []
    left = [survey for survey in surveys if survey.get("id") not in unused]
    if left == surveys:
        return current
    instruments = {**instruments, "surveys": left}
    if not left:
        del instruments["surveys"]
    return {**current, "instruments": instruments}


def _kept_analyses(
    current: dict,
    saved: dict[str, dict],
    kept: dict[str, str],
    question_ids: list[str],
    design: str,
    answers: dict[str, str],
) -> list[tuple[str, str]]:
    """The (question, recipe) pairs the saved analysis plan still calls for.

    ``kept`` maps each measure that stays to its recipe for this design, which
    stays on the measure's question: the one ``answers`` gives, or else the one
    it was planned for. An analysis that belonged only to removed
    measures goes with them. One that no measure asked for stays while it fits
    the design.
    """
    owned: dict[str, list[str]] = {}
    for ident, measure in saved.items():
        recipes = owned.setdefault(measure["analysisRecipe"], [])
        if ident in kept and ident not in answers:
            recipes.append(kept[ident])
    plan = {
        entry.get("rq"): entry.get("recipes") or []
        for entry in current.get("analysisPlan") or []
    }
    pairs = [
        (rq, new)
        for rq in question_ids
        for recipe in plan.get(rq, [])
        for new in owned.get(recipe, [recipe])
        if compiler.recipe_fits(new, design)
    ]
    placed = {recipe for _, recipe in pairs}
    # The question a measure belonged to may be gone; the first one takes it over.
    pairs += [
        (answers.get(ident, question_ids[0]), recipe)
        for ident, recipe in kept.items()
        if ident in answers or recipe not in placed
    ]
    return sorted(dict.fromkeys(pairs), key=lambda pair: question_ids.index(pair[0]))


def rename_conditions(
    protocol: dict, names: list[str], sources: list[str | None] | None = None
) -> dict:
    """``protocol`` with every reference to a condition following its new name.

    Tasks, control conditions, tool versions, AI access and survey schedules all
    name conditions. A condition that is neither kept nor renamed is dropped
    from them; a task left with no condition runs in every condition. A task or
    survey that named every condition names every new one, including any added.
    The ``conditions`` list itself is left to the caller.
    """
    previous = [str(c) for c in protocol.get("conditions") or []]
    mapping = condition_mapping(previous, names, sources)
    # With sources, a name in use again may belong to another condition: removing
    # B and renaming C to B must not hand B's tasks to C.
    kept = names if sources is None else sources
    removed = {c for c in previous if c not in mapping and c not in kept}
    if not mapping and set(names) == set(previous):
        return protocol

    def follow(values: list) -> list:
        out = []
        for value in values:
            if value in removed:
                continue
            value = mapping.get(value, value)
            if value not in out:
                out.append(value)
        return out

    def scheduled(values: list) -> list:
        everywhere = previous and set(previous) <= set(values)
        return list(names) if everywhere else follow(values)

    out = json.loads(json.dumps(protocol))
    tasks = []
    for task in out.get("tasks") or []:
        if isinstance(task, dict) and isinstance(task.get("conditions"), list):
            task = {**task, "conditions": scheduled(task["conditions"])}
            if not task["conditions"]:
                del task["conditions"]
        tasks.append(task)
    if "tasks" in out:
        out["tasks"] = tasks
    if isinstance(out.get("controlConditions"), list):
        out["controlConditions"] = follow(out["controlConditions"])
        if not out["controlConditions"]:
            del out["controlConditions"]
    for owner, key in ((out, "toolVersions"), (out.get("aiAccess"), "conditions")):
        if isinstance(owner, dict) and isinstance(owner.get(key), dict):
            owner[key] = {
                mapping.get(name, name): value
                for name, value in owner[key].items()
                if name not in removed
            }
    if isinstance(out.get("aiAccess"), dict) and not out["aiAccess"].get("conditions"):
        del out["aiAccess"]
    for survey in (out.get("instruments") or {}).get("surveys") or []:
        if isinstance(survey, dict) and isinstance(survey.get("conditions"), list):
            survey["conditions"] = scheduled(survey["conditions"])
            if not survey["conditions"]:
                del survey["conditions"]
        items = []
        for item in (survey.get("items") or []) if isinstance(survey, dict) else []:
            if "conditions" in item:
                item = {**item, "conditions": follow(item["conditions"])}
                if not item["conditions"]:
                    continue  # nobody would read this text any more
            items.append(item)
        if items:
            survey["items"] = items
    return out


def _task_title(task: str, limit: int = 80) -> str:
    """The task's first sentence, cut at a word boundary rather than mid-word."""
    first = " ".join(task.split(". ")[0].split()).rstrip(".")
    if len(first) <= limit:
        return first
    return first[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _moves(
    study_id: str,
    body: QuickProtocolIn,
    *,
    questions: list[str],
    conditions: list[str],
    measures: list[str],
    question_ids: list[str] | None = None,
    typed_mode: bool = True,
    kept: dict[str, dict] | None = None,
    answers: dict[str, str] | None = None,
    current: dict | None = None,
) -> list[dict]:
    """The template moves that realise an already validated study plan."""
    kept = kept or {}
    answers = answers or {}
    current = current or {}
    task = body.taskDescription.strip()
    existing_tasks = current.get("tasks") or []
    first = dict(existing_tasks[0]) if existing_tasks else {}
    # The session's summary can say more than the first task, as a template's
    # does. The form sends the task and the chat the summary: whichever of the
    # two is sent back unchanged leaves both as they were.
    summary = str((current.get("session") or {}).get("taskDescription") or "")
    unchanged = task in (first.get("description", "").strip(), task_text(summary))
    keep_summary = bool(existing_tasks and summary and unchanged)
    first_task = {
        **first,
        "id": first.get("id", "primary-task"),
        "title": (
            _task_title(task)
            if not first.get("title")
            or first.get("title") == _task_title(first.get("description") or "")
            else first["title"]
        ),
        "description": task,
    }
    if keep_summary:
        first_task = first
    if not existing_tasks:
        # The session also includes setup and debrief. Per-task time is optional.
        first_task.update(minutes=None, conditions=conditions)
    additional = body.additionalTaskDescription.strip()
    task_ids = {row.get("id") for row in existing_tasks} | {first_task["id"]}
    number = 2
    while f"task-{number}" in task_ids:
        number += 1
    edited_tasks: list[dict] | None = None
    if body.taskEdits is not None:
        by_id = {row.get("id"): row for row in existing_tasks if row.get("id")}
        edited_tasks = []
        seen: set[str] = set()
        for edit in body.taskEdits:
            ident = edit.id
            if not ident and not existing_tasks and not seen:
                ident = first_task["id"]
            if not ident:
                while f"task-{number}" in task_ids or f"task-{number}" in seen:
                    number += 1
                ident = f"task-{number}"
                number += 1
            old = by_id.get(ident, {})
            title = edit.title.strip()
            if not title and "title" in edit.model_fields_set:
                # Cleared on purpose: the name follows the description again.
                title = _task_title(edit.description)
            elif not title:
                old_title = str(old.get("title") or "")
                title = (
                    _task_title(edit.description)
                    if not old_title
                    or old_title == _task_title(old.get("description") or "")
                    else old_title
                )
            elif old.get("title") == _task_title(
                old.get("description") or ""
            ) and title == old.get("title"):
                title = _task_title(edit.description)
            row = {
                **old,
                "id": ident,
                "title": title,
                "description": edit.description.strip(),
                # Null is meaningful here: it clears an earlier estimate.
                "minutes": edit.minutes,
            }
            for key in ("materials", "version"):
                if key in edit.model_fields_set:
                    row[key] = getattr(edit, key).strip()
            edited_tasks.append(row)
            seen.add(ident)
    population = body.participantDescription.strip()
    within = body.design == "within-subjects"
    task_moves = (
        [
            {
                "kind": "declare-task",
                "target": "tasks[]",
                "proposal": row.get("title", "Task"),
                "patch": row,
            }
            for row in edited_tasks
        ]
        if edited_tasks is not None
        else [
            {
                "kind": "declare-task",
                "target": "tasks[]",
                "proposal": task.rstrip(".") + ".",
                "patch": first_task,
            },
            *(
                {
                    "kind": "declare-task",
                    "target": "tasks[]",
                    "proposal": row.get("title", "Task"),
                    "patch": row,
                }
                for row in existing_tasks[1:]
            ),
        ]
    )
    return [
        {
            "kind": "choose-template",
            "target": "design",
            # Accepting this card commits every value below, so the card says so.
            "proposal": (
                (
                    "Study one condition"
                    if len(conditions) == 1
                    else "Compare the existing groups"
                    if body.groups and not within
                    else "Use a between-subjects comparison"
                    if not within
                    else "Use a counterbalanced within-subjects comparison"
                    if body.counterbalanced
                    else "Use a within-subjects comparison in a fixed order"
                )
                + (
                    ": "
                    if len(conditions) == 1
                    else " "
                    if body.groups and not within
                    else " of "
                )
                + join(conditions)
                + f" with {body.plannedParticipants} participants"
                + f" in {body.sessionMinutes}-minute sessions."
                + f" Study title: {body.title.strip()}."
            ),
            "patch": {
                "templateId": (
                    # One condition isn't two groups; the design stated below stays.
                    "within-subjects-crossover-v1"
                    if within or len(conditions) == 1
                    else "two-group-rct-v1"
                ),
                "parameters": {
                    "studyId": study_id,
                    "title": body.title.strip(),
                    "researchQuestion": questions[0],
                    "conditions": conditions,
                    "participantPlan": body.plannedParticipants,
                    "sessionMinutes": body.sessionMinutes,
                    "taskDescription": summary if keep_summary else task,
                },
                "manual": True,
                "replaceTasks": edited_tasks is not None,
                "taskIds": [task["id"] for task in edited_tasks or []],
                "researchQuestions": questions,
                "questionIds": question_ids,
                "typedMeasures": typed_mode,
                # The draft being changed, so whatever this plan doesn't state
                # stays. The moves below restate the measures and analyses.
                "baseProtocol": {
                    key: value
                    for key, value in current.items()
                    if key not in ("measures", "analysisPlan")
                },
                "design": body.design,
                "counterbalanced": body.counterbalanced,
                **({"groups": body.groups} if body.groups is not None else {}),
                # Only the form has these. They decide who does which tasks.
                **(
                    {"factors": body.factors, "secondFactor": body.secondFactor}
                    if getattr(body, "factors", None) is not None
                    else {}
                ),
                **(
                    {"tasksPerCondition": body.tasksPerCondition}
                    if "tasksPerCondition" in body.model_fields_set
                    else {}
                ),
                **(
                    {
                        "recorders": list(
                            dict.fromkeys(
                                [
                                    *body.recorders,
                                    *recorders_for(
                                        [*body.measureIds, *body.existingMeasureIds]
                                    ),
                                ]
                            )
                        )
                    }
                    if body.recorders is not None
                    else {}
                ),
                **({"studyCode": body.studyCode} if body.studyCode is not None else {}),
            },
        },
        *(
            {
                "kind": "add-rq",
                "target": "researchQuestions[]",
                "proposal": question,
                "patch": {
                    "section": "researchQuestions",
                    "op": "append",
                    "value": question,
                },
            }
            for question in questions
        ),
        {
            "kind": "set-field",
            "target": "participants.description",
            "proposal": f"Recruit {population}.",
            "patch": {
                "op": "set-field",
                "path": ["participants", "description"],
                "value": population,
            },
        },
        {
            "kind": "add-measure",
            "target": "measures[]",
            "proposal": "Measure " + ", ".join(measures) + ".",
            "patch": {
                "section": "measures",
                "op": "set" if typed_mode else "append",
                # What the study asks in its own words comes last, as in the form.
                "value": sorted(
                    [
                        *kept.values(),
                        *(
                            {"catalogId": ident, **_answering(answers, ident)}
                            for ident in body.measureIds
                        ),
                    ],
                    key=lambda measure: measure.get("instrument") in OWN,
                )
                if typed_mode
                else measures,
            },
        },
        *task_moves,
        *(
            [
                {
                    "kind": "declare-task",
                    "target": "tasks[]",
                    "proposal": additional.rstrip(".") + ".",
                    "patch": {
                        "id": f"task-{number}",
                        "title": _task_title(additional),
                        "description": additional,
                        **(
                            {"minutes": body.additionalTaskMinutes}
                            if body.additionalTaskMinutes is not None
                            else {}
                        ),
                    },
                }
            ]
            if additional
            else []
        ),
    ]


def without_studycode(body: QuickProtocolIn, current: dict) -> bool:
    """Whether the study being saved leaves StudyCode out."""
    if body.studyCode is None:
        return bool(current.get("instruments")) and not uses_studycode(current)
    return not body.studyCode


def plan_moves(
    study_id: str,
    body: QuickProtocolIn,
    current: dict | None,
    *,
    conditions_renamed: bool = False,
) -> list[dict]:
    """Validate a complete study plan against the current draft and return the
    template moves that build it.

    The single path from a plan to a protocol, for the checklist and for the
    chat's accepted cards. Raises :class:`PlanError` with a researcher-readable
    reason. ``conditions_renamed`` says the caller already moved every reference
    to a renamed condition (see :func:`rename_conditions`).
    """
    current = current or {}
    if not conditions_renamed:
        names = [condition.strip() for condition in body.conditions]
        current = {
            **rename_conditions(current, names, getattr(body, "conditionsFrom", None)),
            "conditions": names,
        }
    if any(
        not value.strip()
        for value in (body.title, body.participantDescription, body.taskDescription)
    ):
        raise PlanError("Fill in the study name, who takes part and the task.")
    if body.additionalTaskMinutes is not None and (
        not body.additionalTaskDescription.strip()
        or body.additionalTaskMinutes > body.sessionMinutes
    ):
        raise PlanError(
            "The other task needs a description, and its time must fit in the "
            "visit. Shorten it or lengthen the visit."
        )
    if body.taskEdits is not None:
        current_tasks = (current or {}).get("tasks") or []
        existing_ids = {row.get("id") for row in current_tasks if row.get("id")}
        task_ids = [task.id for task in body.taskEdits if task.id]
        if len(task_ids) != len(set(task_ids)):
            raise PlanError("Two tasks are the same task. Remove one of them.")
        if any(task_id not in existing_ids for task_id in task_ids):
            raise PlanError(
                "A task was removed in another window while this form was open. "
                "Load the newer draft to see the current tasks."
            )
    questions = [question.strip() for question in body.researchQuestions]
    if any(not 10 <= len(question) <= 500 for question in questions):
        raise PlanError("Write each research question in 10 to 500 characters.")
    if len({question.casefold() for question in questions}) != len(questions):
        raise PlanError(
            "Two research questions are the same. The research questions must be "
            "different: change or remove one."
        )
    question_ids = _question_ids(
        current,
        questions,
        getattr(body, "questionsFrom", None),
    )
    conditions = [condition.strip() for condition in body.conditions]
    if any(not condition or len(condition) > 80 for condition in conditions):
        raise PlanError(
            "Each condition needs a short name of up to 80 characters. Fill in "
            "or shorten the name."
        )
    if len({condition.casefold() for condition in conditions}) != len(conditions):
        raise PlanError(
            "Two conditions have the same name. The conditions must be "
            "different: rename one."
        )
    needed = max(6, len(conditions))
    if (
        body.design == "between-subjects"
        and len(conditions) > 1
        and body.plannedParticipants < needed
    ):
        raise PlanError(
            f"Plan at least {needed} participants for a between-subjects study."
        )
    measures = [measure.strip() for measure in body.measures]
    if any(not measure or len(measure) > 100 for measure in measures):
        raise PlanError("Describe each measure in up to 100 characters.")
    if len({measure.casefold() for measure in measures}) != len(measures):
        raise PlanError("The same measure is chosen twice. Remove one.")

    typed_mode = (
        body.typedMeasures
        or bool(body.measureIds)
        or bool(body.existingMeasureIds)
        or current.get("protocolVersion") == 6
        or body.studyCode is False
    )
    saved = {
        row["id"]: row for row in current.get("measures", []) if isinstance(row, dict)
    }
    kept: dict[str, dict] = {}
    if typed_mode:
        if len(body.measureIds) + len(body.existingMeasureIds) != len(measures) or len(
            set(body.measureIds)
        ) != len(body.measureIds):
            raise PlanError("Choose how each measure is recorded before saving.")
        if len(set(body.existingMeasureIds)) != len(body.existingMeasureIds) or any(
            ident not in saved for ident in body.existingMeasureIds
        ):
            raise PlanError(
                "A measure was removed in another window while this form was open. "
                "Untick it, or choose another measure."
            )
        for ident in body.measureIds:
            entry = catalog_entry(ident)
            if entry is None or (
                entry["id"] != "S10" and not entry["recipeByDesign"].get(body.design)
            ):
                raise PlanError(
                    "A chosen measure can’t be analysed with this design. Choose "
                    "another measure or change the design."
                )
        kept = {
            ident: _fit_measure(saved[ident], body.design)
            for ident in body.existingMeasureIds
        }
        if without_studycode(body, current):
            instruments = current.get("instruments") or {}
            recorders = {*RECORDERS, *(body.recorders or [])}
            recorders.update(instruments.get("recorders") or [])
            chosen = [*kept.values(), *(catalog_entry(i) for i in body.measureIds)]
            # StudyGaze asks the questionnaires of the sessions it records.
            if (
                instruments.get("recorders")
                if body.recorders is None
                else body.recorders
            ) or any(measure["instrument"] in RECORDERS for measure in chosen):
                surveys = [*shipped_instruments(), *(instruments.get("surveys") or [])]
                recorders.update(survey["id"] for survey in surveys)
                recorders.update(OWN)
            lost = [
                f"“{measure['construct']}”"
                for measure in chosen
                if measure["instrument"] not in recorders
            ]
            if lost:
                raise PlanError(
                    f"{join(lost)} {'needs' if len(lost) == 1 else 'need'} StudyCode, "
                    "which this study doesn’t use. Turn on StudyCode or choose "
                    "another measure."
                )
    answers = {}
    for ident in [*kept, *body.measureIds] if len(question_ids) > 1 else ():
        place = body.measureQuestions.get(ident)
        rq = (
            saved.get(ident, {}).get("rq")
            if place is None
            else dict(enumerate(question_ids)).get(place)
        )
        if rq in question_ids:
            answers[ident] = rq
    kept = {
        ident: {
            **{key: value for key, value in measure.items() if key != "rq"},
            **_answering(answers, ident),
        }
        for ident, measure in kept.items()
    }
    moves = _moves(
        study_id,
        body,
        questions=questions,
        question_ids=question_ids,
        conditions=conditions,
        measures=measures,
        typed_mode=typed_mode,
        kept=kept,
        answers=answers,
        current=_without_unused_surveys(current, saved, kept, body.measureIds),
    )
    preview = compiler.compile_moves([{**m, "status": "accepted"} for m in moves]).draft
    tasks = preview.get("tasks") or []
    minutes = {task["id"]: task.get("minutes") or 0 for task in tasks}
    # Assignments repeat once every condition has been through all of its tasks.
    runs = {
        name: sum(name in (task.get("conditions") or conditions) for task in tasks)
        for name in conditions
    }
    idle = [f"“{name}”" for name, count in runs.items() if not count]
    if idle:
        raise PlanError(
            f"{join(idle)} {'has' if len(idle) == 1 else 'have'} no task. Add a "
            "task that runs in every condition."
        )
    maximum = max(
        sum(minutes.get(block.task_id, 0) for block in assign(preview, index))
        for index in range(min(cycle_length(preview), 1000))
    )
    if body.taskEdits is not None and maximum > body.sessionMinutes:
        raise PlanError(
            "The recorded task times exceed the visit length for some "
            "participants. Shorten a task or lengthen the visit."
        )
    recipes = {ident: row["analysisRecipe"] for ident, row in kept.items()}
    for ident in body.measureIds:
        # Chosen again by its catalogue id, as the chat does with every measure.
        if ident in saved:
            recipes[ident] = catalog_entry(ident)["recipeByDesign"][body.design]
    analyses = _kept_analyses(
        current, saved, recipes, question_ids, body.design, answers
    )
    return moves + [
        {
            "kind": "prescribe-statistics",
            "target": "analysisPlan",
            "proposal": f"Keep the {recipe} analysis.",
            "patch": {"recipeId": recipe, "rq": rq},
        }
        for rq, recipe in analyses
    ]


def _with_their_tasks(body: ManualProtocolIn, task_ids: list[str]) -> list[dict]:
    """The questionnaires, each with the tasks that name it. One that all or none name
    is asked with every task."""
    named = {
        ident: edit.questionnaires
        for ident, edit in zip(task_ids, body.taskEdits or [], strict=False)
    }
    surveys = []
    for survey in body.questionnaires or []:
        tasks = [ident for ident, asked in named.items() if survey["id"] in asked]
        rest = {key: value for key, value in survey.items() if key != "tasks"}
        some = 0 < len(tasks) < len(named)
        surveys.append({**rest, "tasks": tasks} if some else rest)
    return surveys


def _with_questionnaires(current: dict, questionnaires: list[dict]) -> dict:
    """``current`` asking these questionnaires, with every measure that the study's own
    ones give, for the form to choose from."""
    seen: dict[str, set[str]] = {"id": set(ANSWERED_BY), "title": set()}
    for survey in questionnaires:
        name = survey.get("title") or "A questionnaire"
        if errors := questionnaire_errors(survey):
            raise PlanError(f"“{name}” can’t be asked yet: {errors[0]}.")
        for key, taken in seen.items():
            if survey[key] in taken:
                raise PlanError(f"Two questionnaires are called “{survey[key]}”.")
            taken.add(survey[key])
    library = {survey["id"] for survey in shipped_instruments()}
    own = [survey for survey in questionnaires if survey["id"] not in library]
    given = {row["id"]: row for s in own for row in questionnaire_measures(s)}
    before = [row for row in current.get("measures") or [] if isinstance(row, dict)]
    asked = {survey["id"] for survey in own}
    return {
        **current,
        "instruments": {
            **(current.get("instruments") or {}),
            "surveys": questionnaires,
        },
        "measures": [
            *(row for row in before if row.get("instrument") not in asked),
            *(
                {**next((r for r in before if r["id"] == ident), {}), **row}
                for ident, row in given.items()
            ),
        ],
    }


def form_moves(study_id: str, body: ManualProtocolIn, current: dict) -> list[dict]:
    """``plan_moves`` plus the choices only the form offers.

    Every reference to a renamed condition moves with it first, following the
    form's fields when the client says where each name came from.
    """
    names = [name.strip() for name in body.conditions]
    current = {
        **rename_conditions(current, names, body.conditionsFrom),
        "conditions": names,
    }
    if body.factors and (
        body.design != "within-subjects" or names != combined(body.factors)
    ):
        raise PlanError(
            "With two factors, the conditions are the four combinations of their "
            "levels. Name two levels of each."
        )
    control = None
    if body.controlConditions is not None:
        chosen = {name.strip() for name in body.controlConditions}
        if chosen - set(names):
            raise PlanError(
                "A condition marked as working without AI is not one of the "
                "study’s conditions. Mark it again under the condition it "
                "belongs to."
            )
        control = [name for name in names if name in chosen]
        current = {**current, "controlConditions": control}
        if not control:
            current.pop("controlConditions")
    elif isinstance(current.get("controlConditions"), list):
        # Not sent: keep the draft's choice, which a template-built draft would
        # otherwise lose when it is rebuilt from its template.
        control = [name for name in names if name in current["controlConditions"]]
    if body.questionnaires is not None:
        current = _with_questionnaires(current, body.questionnaires)
    asked: dict[str, dict] = {}
    own: list[dict] = []
    if statements := list(filter(None, map(str.strip, body.statements or []))):
        asked[STATEMENTS], measure = own_statements(
            list(dict.fromkeys(statements)),
            body.perPicture,
            **body.statementAnswers.model_dump(),
        )
        before = own_statements_in(current)
        if before and version_record(before) == version_record(asked[STATEMENTS]):
            asked[STATEMENTS] = before  # with its translations
        own.append(measure)
    results = {row.name.strip(): row.highest for row in body.results}
    areas = list(dict.fromkeys(map(str.strip, body.areas)))
    if (results or areas) and not without_studycode(body, current):
        what = "You enter results" if results else "Areas are drawn"
        raise PlanError(
            f"{what} in StudyGaze, so a study with StudyCode can’t have them. Take "
            "them out or turn off StudyCode."
        )
    if areas and "gaze" not in (body.recorders or []):
        body = body.model_copy(update={"recorders": [*(body.recorders or []), "gaze"]})
    for ident, made in (
        (RESULTS, own_results(list(results.items())) if results else None),
        (AREAS, own_areas(areas) if areas else None),
    ):
        if made is None:
            continue
        asked[ident], measures = made
        own += measures
        if ident in body.measureQuestions:  # one question for all of them
            place = body.measureQuestions[ident]
            body = body.model_copy(
                update={
                    "measureQuestions": {
                        **body.measureQuestions,
                        **{measure["id"]: place for measure in measures},
                    }
                }
            )
    if own:
        # More measures of the draft; saving without them takes them away again.
        saved = [
            row
            for row in current.get("measures") or []
            if not isinstance(row, dict) or row.get("instrument") not in asked
        ]
        kept = [i for i in body.existingMeasureIds if i not in {m["id"] for m in own}]
        current = {**current, "measures": [*saved, *own]}
        body = body.model_copy(
            update={
                "measures": [*body.measures, *(m["construct"] for m in own)],
                "existingMeasureIds": [*kept, *(m["id"] for m in own)],
            }
        )
    if not body.measures:
        raise PlanError("Choose at least one measure.")
    moves = plan_moves(study_id, body, current, conditions_renamed=True)
    patch = moves[0]["patch"]
    if body.questionnaires is not None:
        patch["questionnaires"] = _with_their_tasks(body, patch["taskIds"])
        # Questionnaires alone would read as a study that StudyCode records.
        base = patch["baseProtocol"]
        rest = {k: v for k, v in base["instruments"].items() if k != "surveys"}
        patch["baseProtocol"] = {**base, "instruments": rest}
    patch.update(asked)
    if control is not None:
        patch["controlConditions"] = control
    if body.mainMeasure is not None:
        patch["mainMeasure"] = body.mainMeasure.strip()
    if body.mainAnswer:
        patch["mainAnswer"] = body.mainAnswer
    if body.relate is not None:
        patch["relate"] = body.relate
    patch["aiAccess"] = _ai_access(body, current)
    if body.ethicsRef is not None:
        patch["ethicsRef"] = body.ethicsRef.strip()
    if body.places is not None:
        names = {}
        for name in filter(None, (" ".join(typed.split()) for typed in body.places)):
            names.setdefault(name.casefold(), name)
        patch["places"] = list(names.values())
    if body.conditionsDiffer is not None:
        patch["conditionsDiffer"] = body.conditionsDiffer.strip()
    if patch["aiAccess"] and without_studycode(body, current):
        checks = {
            check
            for rule in patch["aiAccess"]["conditions"].values()
            for check in rule.get("verification") or []
        }
        if checks & {"ide-telemetry", "agent-hooks"}:
            raise PlanError(
                "The AI rules are checked with StudyCode, which this study doesn’t "
                "use. Turn on StudyCode or choose another check."
            )
    return moves


def _ai_access(body: ManualProtocolIn, current: dict) -> dict | None:
    """The protocol's ``aiAccess`` after a save; None when no rules are set."""
    saved = current.get("aiAccess")
    control = set(current.get("controlConditions") or [])
    if "aiAccess" not in body.model_fields_set:
        if not saved or body.controlConditions is None:
            return saved
        # The marks may have changed under the kept rules.
        policies = {}
        for name, rule in saved["conditions"].items():
            policies[name] = {**rule, "aiAllowed": name not in control}
            if name in control:
                policies[name].pop("allowedTools", None)
        return {**saved, "conditions": policies}
    if body.aiAccess is None:
        return None
    if body.controlConditions is None:
        # A saved rule can say so without the condition being marked.
        control |= {
            name
            for name, rule in ((saved or {}).get("conditions") or {}).items()
            if rule.get("aiAllowed") is False
        }
    policies = {}
    for name, rule in body.aiAccess.conditions.items():
        if name not in current["conditions"]:
            raise PlanError(
                "The AI rules name a condition the study doesn’t have. Set the "
                "rules again under the condition they belong to."
            )
        tools = [tool.strip() for tool in rule.allowedTools if tool.strip()]
        policies[name] = {
            # Said once in the form, beside the condition's name.
            "aiAllowed": name not in control,
            **({"allowedTools": tools} if tools and name not in control else {}),
            "enforcement": rule.enforcement,
            "verification": rule.verification,
        }
    rules = {
        **(saved or {}),
        "conditions": policies,
        "deviationStrategy": body.aiAccess.deviationStrategy,
    }
    if body.aiAccess.sensitivityAnalysis is not None:
        rules["sensitivityAnalysis"] = body.aiAccess.sensitivityAnalysis
    if rules["deviationStrategy"] == "itt":
        # The plan it describes is about the data another choice leaves out.
        rules.pop("sensitivityAnalysis", None)
    return rules
