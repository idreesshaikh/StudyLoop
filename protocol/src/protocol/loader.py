"""Load and validate study protocol YAML files against the JSON Schema."""

import json
import math
from functools import cache
from importlib import resources
from pathlib import Path

import jsonschema
import yaml

from protocol.assignment import combined
from protocol.capture import STUDYGAZE_SURVEYS, study_recorders, survey_source
from protocol.errors import ProtocolError
from protocol.measures import (
    ANSWERED_BY,
    AREAS,
    BEFORE,
    EACH_PICTURE,
    ONCE,
    not_compared,
    relates,
)
from protocol.names import current
from protocol.questionnaires import (
    has_keys,
    is_number,
    question_ids,
    questions_of,
    survey_errors,
)

_SCHEMA_RESOURCE = "schema/study-protocol.schema.json"


@cache
def load_schema() -> dict:
    """Return the bundled study-protocol JSON Schema (draft 2020-12)."""
    schema_text = (
        resources.files("protocol").joinpath(_SCHEMA_RESOURCE).read_text("utf-8")
    )
    return json.loads(schema_text)


def _field_path(error: jsonschema.ValidationError) -> str:
    """Dotted path to the offending field, e.g. ``participants.design``."""
    parts = [str(p) for p in error.absolute_path]
    return ".".join(parts) if parts else "(document root)"


def questionnaire_errors(survey: dict) -> list[str]:
    """What is wrong with one questionnaire, whatever study it is in."""
    entry = load_schema()["properties"]["instruments"]["properties"]["surveys"]
    validator = jsonschema.Draft202012Validator(entry["items"])
    found = [
        f"{_field_path(err)}: {err.message}"
        for err in sorted(
            validator.iter_errors(survey), key=lambda e: list(e.absolute_path)
        )
    ]
    return found or survey_errors(survey)


def validate_protocol(data: dict) -> list[str]:
    """All validation errors for an in-memory protocol dict, [] when valid."""
    if not isinstance(data, dict):
        return [f"protocol must be a mapping, got {type(data).__name__}"]
    validator = jsonschema.Draft202012Validator(load_schema())
    schema_errors = [
        f"{_field_path(err)}: {err.message}"
        for err in sorted(
            validator.iter_errors(data), key=lambda e: list(e.absolute_path)
        )
    ]
    return schema_errors or _referential_errors(data)


def load_protocol(path: str | Path) -> dict:
    """Parse a protocol YAML file and validate it against the schema."""
    path = Path(path)
    try:
        text = path.read_text("utf-8")
    except OSError as exc:
        raise ProtocolError(f"cannot read protocol file {path}: {exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProtocolError(f"invalid YAML in {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ProtocolError(
            f"protocol file {path} must contain a YAML mapping at the top "
            f"level, got {type(data).__name__}"
        )

    data = current(data)
    errors = validate_protocol(data)
    if errors:
        lines = [f"protocol file {path} is invalid:"]
        lines += [f"  - {err}" for err in errors]
        raise ProtocolError("\n".join(lines))

    return data


def _referential_errors(data: dict) -> list[str]:
    """Cross-field integrity a JSON Schema cannot express."""
    errors = []
    rq_ids = {rq["id"] for rq in data["researchQuestions"]}
    for i, entry in enumerate(data["analysisPlan"]):
        if entry["rq"] not in rq_ids:
            errors.append(
                f"analysisPlan.{i}.rq: {entry['rq']!r} is not a declared "
                f"research question (declared: {', '.join(sorted(rq_ids))})"
            )
    names = [p["name"] for p in data["phases"]]
    for name in sorted({n for n in names if names.count(n) > 1}):
        errors.append(f"phases: phase {name!r} is declared more than once")
    capture = data.get("capture") or {}
    from protocol.capture import producer_capabilities, required_producers

    producers = producer_capabilities(data)
    required = required_producers(data, producers)
    for producer in required:
        entry = producers.get(producer)
        if entry is None:
            errors.append(f"capture.requiredProducers: unknown producer {producer!r}")
        elif entry["state"] in {"unavailable", "unsupported", "disabled"}:
            errors.append(
                f"capture.requiredProducers: {producer!r} is {entry['state']}"
            )
    policy = (capture.get("privacy") or {}).get("agentContentPolicy")
    if policy == "full" and not (data.get("instruments", {}).get("agentCapture")):
        errors.append(
            "capture.privacy.agentContentPolicy: full requires instruments.agentCapture"
        )
    participants = data["participants"]
    split = participants.get("secondFactor") == "between-subjects"
    if split and not data.get("factors"):
        errors.append("participants.secondFactor: the study has no second factor")
    if (
        participants.get("groups")
        and participants["design"] != "between-subjects"
        and not split
    ):
        errors.append("participants.groups: only a between-subjects study has them")
    if factors := data.get("factors"):
        if data["conditions"] != combined(factors):
            errors.append(
                "factors: the conditions are not the combinations of their levels"
            )
        if participants["design"] != "within-subjects":
            errors.append("factors: only a within-subjects study can have two")
    errors.extend(_v6_errors(data))
    errors.extend(_ai_access_errors(data))
    return errors


def _ai_access_errors(data: dict) -> list[str]:
    """``aiAccess`` may only describe conditions the protocol declares."""
    declared = set(data.get("conditions", []))
    conditions = (data.get("aiAccess") or {}).get("conditions", {})
    return [
        f"aiAccess.conditions.{name}: not a declared condition"
        for name in conditions
        if name not in declared
    ]


def _beyond_ratings(survey: dict) -> bool:
    """Whether a questionnaire has more than StudyCode can ask."""
    return (
        survey["timing"] not in ("pre-task", "post-task", EACH_PICTURE)
        or bool(survey.get("translations") or survey.get("tasks"))
        or any(
            set(item) - {"id", "text", "scale", "reverse"} or "labels" in item["scale"]
            for item in survey["items"]
        )
    )


def _v6_errors(data: dict) -> list[str]:
    from protocol.versioning import version_record

    errors = []
    surveys = data.get("instruments", {}).get("surveys", [])
    for collection, entries in (
        ("surveys", surveys),
        ("tasks", data.get("tasks", [])),
        ("measures", [m for m in data.get("measures", []) if isinstance(m, dict)]),
    ):
        ids = [e["id"] for e in entries]
        if len(set(ids)) != len(ids):
            errors.append(f"{collection}: duplicate IDs")
        for entry in entries:
            if (
                entry.get("contentHash")
                and entry["contentHash"] != version_record(entry)["sha256"]
            ):
                errors.append(
                    f"{collection}.{entry['id']}.contentHash: does not match content"
                )
    declared = data.get("instruments", {})
    instruments = (
        set(declared) | set(study_recorders(data)) | {i["id"] for i in surveys}
    )
    recipes = {r for a in data.get("analysisPlan", []) for r in a.get("recipes", [])}
    conditions = set(data.get("conditions", []))
    for condition in data.get("toolVersions", {}):
        if condition not in conditions:
            errors.append(f"toolVersions.{condition}: undeclared condition")
    if set(data.get("controlConditions", [])) - conditions:
        errors.append("controlConditions: undeclared condition")
    for survey in surveys:
        ids = question_ids(survey)
        errors.extend(f"surveys.{survey['id']}: {e}" for e in survey_errors(survey))
        if survey_source(data) != STUDYGAZE_SURVEYS and _beyond_ratings(survey):
            errors.append(
                f"surveys.{survey['id']}: StudyCode asks questions rated on a scale, "
                "in one language, before or after a session. Everything else needs "
                "StudyGaze"
            )
        if any(
            set(part.get("conditions", [])) - conditions
            for part in (survey, *survey["items"])
        ):
            errors.append(f"surveys.{survey['id']}: undeclared condition")
        if set(survey.get("tasks", [])) - {
            task["id"] for task in data.get("tasks", [])
        }:
            errors.append(f"surveys.{survey['id']}: undeclared task")
        if "tasks" in survey and survey["timing"] in ONCE:
            errors.append(
                f"surveys.{survey['id']}: asked once, so not with some of the tasks"
            )
        if "minutes" in survey and survey["timing"] != "during-task":
            errors.append(
                f"surveys.{survey['id']}: minutes are for what is asked during a "
                "session"
            )
        if survey["timing"] == EACH_PICTURE and (
            survey_source(data) != STUDYGAZE_SURVEYS
            or any("scale" not in item or "showIf" in item for item in survey["items"])
            or not all(has_keys(item["scale"]) for item in survey["items"])
        ):
            errors.append(
                f"surveys.{survey['id']}: after each picture StudyGaze asks questions "
                "rated with one key, 0 to 9, and only without StudyCode"
            )
        if survey.get("answeredBy") and (
            ANSWERED_BY.get(survey["id"]) != survey["answeredBy"]
            or (survey.get("timing"), survey.get("scoring")) != ("post-task", "none")
            or survey_source(data) != STUDYGAZE_SURVEYS
        ):
            errors.append(
                f"surveys.{survey['id']}: only “results” is entered by the researcher "
                "and only “areas” comes from the gaze, in StudyGaze after the session, "
                "without a score and without StudyCode"
            )
        if survey["id"] == AREAS and "gaze" not in study_recorders(data):
            errors.append("surveys.areas: areas of interest need eye tracking")
        # A number the researcher enters, such as a time in ms, has no such limit.
        steps = math.inf if survey.get("answeredBy") else 100
        for item in survey["items"]:
            if "scale" not in item:
                continue
            scale = item["scale"]
            span = scale["max"] - scale["min"]
            step = scale.get("step", 1)
            if (
                not all(math.isfinite(v) for v in (scale["min"], scale["max"], step))
                or span <= 0
                or span / step > steps
                or abs(span / step - round(span / step)) > 1e-8
            ):
                errors.append(
                    f"surveys.{survey['id']}.{item['id']}: "
                    "scale must have 2–101 equally spaced values"
                )
        scale_ids = set()
        for group in survey.get("scales", []):
            group_items = group.get("items", [])
            if (
                group["id"] in scale_ids
                or not group_items
                or len(set(group_items)) != len(group_items)
                or set(group_items) - ids
            ):
                errors.append(
                    f"surveys.{survey['id']}.{group['id']}: "
                    "scale groups need unique IDs and valid item references"
                )
            scale_ids.add(group["id"])
        if survey["scoring"] == "scales" and not scale_ids:
            errors.append(
                f"surveys.{survey['id']}: scales scoring requires score groups"
            )
        if survey["scoring"] == "sus" and (
            len(survey["items"]) != 10
            or any("scale" not in i or i.get("rows") for i in survey["items"])
            or any(
                i["scale"]["min"] != 1
                or i["scale"]["max"] != 5
                or i["scale"].get("step", 1) != 1
                or i.get("reverse", False) != bool(n % 2)
                for n, i in enumerate(survey["items"])
            )
        ):
            errors.append(
                f"surveys.{survey['id']}: SUS requires ten 1–5 items, "
                "reverse even items"
            )
    declared = [m["id"] for m in data.get("measures", []) if isinstance(m, dict)]
    if data.get("mainMeasure") not in [None, *declared]:
        errors.append("mainMeasure: not one of the measures")
    if data.get("mainAnswer") and not data.get("factors"):
        errors.append("mainAnswer: the study has no two factors")
    if relates(data) and (
        len(conditions) != 1 or len(declared) < 2 or not data.get("mainMeasure")
    ):
        errors.append(
            "analysisPlan: relating measures takes one condition, a main measure and "
            "at least one other"
        )
    for measure in data.get("measures", []):
        if not isinstance(measure, dict):
            continue
        if measure["instrument"] not in instruments:
            errors.append(
                f"measures.{measure['id']}.instrument: instrument is not declared"
            )
        if measure["analysisRecipe"] not in recipes:
            errors.append(
                f"measures.{measure['id']}.analysisRecipe: "
                "recipe is not in analysisPlan"
            )
        elif "rq" in measure and not any(
            entry["rq"] == measure["rq"]
            and measure["analysisRecipe"] in entry["recipes"]
            for entry in data["analysisPlan"]
        ):
            errors.append(
                f"measures.{measure['id']}.rq: the analysisPlan for "
                f"{measure['rq']} doesn't have this measure's recipe"
            )
        survey = next((i for i in surveys if i["id"] == measure["instrument"]), None)
        if survey:
            if why := not_compared(survey, data):
                errors.append(f"measures.{measure['id']}: {why}")
            event = (
                "pre_task_covariate"
                if survey["timing"] in BEFORE
                else "survey_response"
            )
            allowed = {
                f"{event}.responses.{question['id']}"
                for question in questions_of(survey["items"])
                if is_number(question)
            }
            if survey["scoring"] not in {"none", "scales"}:
                allowed.add(f"{event}.score")
            allowed.update(
                f"{event}.scoreGroups.{group['id']}"
                for group in survey.get("scales", [])
            )
            if set(measure["fields"]) - allowed:
                errors.append(
                    f"measures.{measure['id']}.fields: "
                    "field is not captured by this survey"
                )
    cov = data.get("covariate")
    if cov:
        survey = next((i for i in surveys if i["id"] == cov["instrument"]), None)
        score_fields = {"pre_task_covariate.score"}
        if survey and survey["scoring"] == "scales":
            score_fields = {
                f"pre_task_covariate.scoreGroups.{group['id']}"
                for group in survey.get("scales", [])
            }
        if (
            not survey
            or survey["timing"] not in BEFORE
            or cov["field"] not in score_fields
            or survey["scoring"] == "none"
        ):
            errors.append(
                "covariate: requires a scored survey asked before the work and "
                "a declared score field"
            )
    return errors


def uncovered_rqs(protocol: dict) -> list[str]:
    """Research-question ids no analysis-plan entry answers."""
    covered = {entry["rq"] for entry in protocol["analysisPlan"]}
    return [rq["id"] for rq in protocol["researchQuestions"] if rq["id"] not in covered]
