"""The study designs on the Templates page, from ``templates/designs.yaml``.

A design is a short plan. Everything a plan leaves open follows from the same rules as
in a design conversation, so a study started from one is planned like any other.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from functools import cache

import yaml
from protocol.assignment import combined
from protocol.measures import questionnaire_measures

from middleware import compiler, study_advice, study_plan
from middleware.protocol_form import form_moves
from middleware.settings import ROOT

FILE = ROOT / "templates" / "designs.yaml"


class DesignError(ValueError):
    """A design that makes no valid protocol."""


def protocol(design: dict) -> dict:
    """The protocol a study starts with when it uses this design."""
    values = {"title": design["title"], **copy.deepcopy(design["plan"])}
    values["researchQuestions"] = [values.pop("question")]
    if factors := values.get("factors"):
        values["conditions"] = combined(factors)
    main = values.get("mainMeasure")  # settling the plan drops a name it doesn't know
    surveys = values.pop("questionnaires", [])
    scores = [row for survey in surveys for row in questionnaire_measures(survey)]
    plan = study_plan.Plan(values=values, base={"measures": scores})
    study_advice.settle(plan, finish=True)
    try:
        form = study_plan.form_of(plan.values, plan.base)
        if surveys:
            form = form.model_copy(update={"questionnaires": surveys})
        moves = form_moves(design["id"], form, {})
    except study_plan.PlanError as err:
        raise DesignError(f"{design['id']}: {err}") from err
    made = compiler.compile_moves(
        [
            {**move, "moveId": f"m{i}", "status": "accepted", "grounding": []}
            for i, move in enumerate(moves)
        ]
    )
    if not made.valid:
        raise DesignError(f"{design['id']}: {'; '.join(made.errors)}")
    if main and all(
        main not in (m["id"], m["construct"]) for m in made.draft["measures"]
    ):
        raise DesignError(f"{design['id']}: nothing measures {main!r}")
    return made.draft


@cache
def catalogue() -> tuple[dict, ...]:
    """Every design in the page's order, with its section and its protocol."""
    return tuple(
        {
            **{key: design[key] for key in ("id", "title", "line", "use", "watch")},
            "papers": design["papers"],
            "section": group["section"],
            "protocol": protocol(design),
        }
        for group in yaml.safe_load(FILE.read_text("utf-8"))
        for design in group["designs"]
    )


def _texts(protocol: dict) -> Iterator[str]:
    """What people read: their tasks and the questionnaires."""
    for task in protocol.get("tasks") or []:
        yield task.get("description")
    for survey in (protocol.get("instruments") or {}).get("surveys") or []:
        for item in survey.get("items") or []:
            yield item.get("text")


@cache
def _to_write() -> frozenset[str]:
    """The catalogue's texts that say what to write: "Write what people do …"."""
    texts = (text for design in catalogue() for text in _texts(design["protocol"]))
    return frozenset(text for text in texts if text.startswith("Write "))


def unwritten(protocol: dict) -> list[str]:
    """The texts that nobody has written yet. They match word for word: a researcher's
    own task can start with "Write" too."""
    found = dict.fromkeys(_texts(protocol))
    return [text for text in found if text in _to_write()]


def examples(plan: dict, seed: dict | None) -> set[str]:
    """The parts of a plan that are still a design's examples, so that the assistant
    asks about them. A name such as "Version A" can be somebody's own: it counts only
    in a study that started with it."""
    started = (seed or {}).get("conditions") or []
    names = [
        level.lower()
        for name in plan.get("conditions") or []
        if name in started
        for level in name.split(" + ")
        if re.search(r" [A-D]$", level)
    ]
    asked = " ".join(plan.get("researchQuestions") or []).lower()
    return {
        part
        for part, found in (
            ("conditions", names),
            ("researchQuestions", any(name in asked for name in names)),
            ("tasks", unwritten({"tasks": plan.get("tasks")})),
        )
        if found
    }
