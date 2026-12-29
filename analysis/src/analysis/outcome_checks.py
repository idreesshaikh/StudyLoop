"""Inspect declared outcome inputs without scoring effects or changing records."""

import math
from collections import Counter, defaultdict
from itertools import chain

from protocol.assignment import arms, tasks_of
from protocol.capture import (
    KNOWN_EVENT_SCHEMA_VERSIONS,
    producer_capabilities,
    study_recorders,
    survey_source,
)
from protocol.measures import BEFORE, answered, is_asked, normalized_measures
from protocol.questionnaires import (
    is_number,
    questions_of,
    score_survey,
    score_survey_scales,
)
from protocol.versioning import version_record

_TIME = "session.durationMinutes"
#: What StudyGaze measures without an eye tracker.
WITHOUT_GAZE = {_TIME, "session.aiPrompts", "session.aiMinutes"}
_NO_PAGE = "The browser recorder saw no web page of the study."
# Each StudyGaze measure, and why a session can still have no value for it.
_GAZE_FIELDS = {
    _TIME: "The recording’s length is missing.",
    "session.fixationMedianMs": "",
    "session.codeLineFixationPct": ("No fixation could be placed on a line of code."),
    "session.suggestionsLookedAtPct": (
        "No inline suggestion was shown, so there is no share to compare."
    ),
    "session.pagePartsLookedAtPct": _NO_PAGE,
    "session.pageMinutes": _NO_PAGE,
    "session.aiPrompts": "Neither the browser nor coding agents were recorded.",
    "session.aiMinutes": (
        "The browser wasn’t recorded, or it didn’t say when the AI’s page was shown."
    ),
}


def _from_gaze(measure):
    """Whether the measure is computed from the eye tracker's data."""
    return measure.get("analysisRecipe") == "gaze-by-condition" and not (
        set(measure["fields"]) <= WITHOUT_GAZE
    )


def _gaze_problem(payload, measure):
    if _from_gaze(measure) and not _number(payload.get("fixationMedianMs")):
        return (
            "gaze-fixations",
            "Exported before its fixations were detected.",
        )
    for field in measure["fields"]:
        if not _number(payload.get(field.removeprefix("session."))):
            return "gaze-value", _GAZE_FIELDS[field]
    return None


def without_value(payload, measures):
    """The planned measures a StudyGaze session has no value for but should have. Where
    no suggestion was shown there is no share of them, and nothing went wrong."""
    return [
        measure["construct"]
        for measure in measures
        if measure.get("analysisRecipe") == "gaze-by-condition"
        and "session.suggestionsLookedAtPct" not in measure["fields"]
        and _gaze_problem(payload, measure)
    ]


def _poor_gaze(payload):
    """Whether the session missed the gaze quality limits it was recorded with."""
    return any(
        _number(payload.get(value))
        and _number(payload.get(limit))
        and payload[value] > payload[limit]
        for value, limit in (
            ("gazeLossPct", "maxDataLossPct"),
            ("validationAccuracyDeg", "maxAccuracyDeg"),
        )
    )


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _contract(protocol, measure):
    fields = measure.get("fields") or []
    instrument = measure.get("instrument")
    recipe = measure.get("analysisRecipe")
    if not fields or not all(isinstance(f, str) for f in fields):
        return None, "No typed outcome fields are declared."
    if instrument == "taskHarness":
        known = {"task_outcome.firstGreenMs", "task_outcome.passed"}
        if not set(fields) <= known:
            return None, "A field is outside the built-in task harness contract."
        recipes = {"task-outcome-by-condition"}
        if fields == ["task_outcome.firstGreenMs"]:
            recipes.add(
                "paired-nonparametric"
                if protocol.get("participants", {}).get("design") == "within-subjects"
                else "two-group-nonparametric"
            )
            if len(protocol.get("conditions", [])) == 2 and not protocol.get(
                "covariate"
            ):
                # The two-arm t-tests consume the same timing field. ANCOVA
                # also needs a baseline input that this check does not cover.
                recipes.add("mean-comparison")
        if fields == ["task_outcome.passed"]:
            recipes.add("two-proportion")
        if recipe not in recipes:
            return None, "The declared analysis recipe is not covered by this check."
        return ("task-harness", "task_outcome", None), None
    if recipe == "gaze-by-condition":
        if not set(fields) <= _GAZE_FIELDS.keys():
            return None, "A field is outside StudyGaze's measures."
        return ("metrics", "session", None), None
    survey = next(
        (
            i
            for i in protocol.get("instruments", {}).get("surveys", [])
            if i["id"] == instrument
        ),
        None,
    )
    if not survey or recipe != "typed-measures":
        return None, "This instrument/recipe needs a custom outcome check."
    # A pre-task score is a treatment-independent adjustment input, not a
    # repeated outcome to review for condition coverage. Where nothing is compared, it
    # is a measure like any other.
    before = survey.get("timing") in BEFORE
    if before and len(protocol.get("conditions", [])) > 1:
        return None, "Baseline survey inputs are covariates, not outcome measures."
    event = "pre_task_covariate" if before else "survey_response"
    known = {
        f"{event}.responses.{question['id']}"
        for question in questions_of(survey["items"])
        if is_number(question)
    }
    if survey.get("scoring") not in {"none", "scales"}:
        known.add(f"{event}.score")
    known.update(
        f"{event}.scoreGroups.{group['id']}" for group in survey.get("scales", [])
    )
    if not set(fields) <= known:
        return None, "A field or score is not defined by the declared survey."
    return (survey_source(protocol), event, survey), None


def _input_problem(row, measure, survey):
    payload = row.get("payload") or {}
    if (
        type(row.get("schemaVersion")) is not int
        or row["schemaVersion"] not in KNOWN_EVENT_SCHEMA_VERSIONS
    ):
        return "schema", "Some events are in a format StudyLoop can’t read."
    if survey:
        if survey.get("answeredBy"):
            return None
        if (
            payload.get("instrumentVersion") != survey["version"]
            or payload.get("instrumentHash") != version_record(survey)["sha256"]
        ):
            return (
                "survey-version",
                "The survey answered isn’t the version this protocol uses.",
            )
        answers = answered(survey, payload)
        if answers is None or any(
            field.split(".responses.", 1)[1] not in answers
            for field in measure["fields"]
            if ".responses." in field
        ):
            return (
                "survey-response",
                "A question has no answer, or one that doesn’t fit it.",
            )
        if (
            any(f.endswith(".score") for f in measure["fields"])
            and score_survey(survey, payload["responses"]) is None
        ):
            return (
                "survey-score",
                "A question was left without an answer, so there is no score.",
            )
        if any(".scoreGroups." in f for f in measure["fields"]):
            scores = score_survey_scales(survey, payload["responses"])
            groups = {f.split(".scoreGroups.", 1)[1] for f in measure["fields"]}
            if groups - set(scores):
                return (
                    "survey-score",
                    "A question was left without an answer, so there is no score.",
                )
        return None
    if measure.get("analysisRecipe") == "gaze-by-condition":
        return _gaze_problem(payload, measure)
    passed, total, failed = (payload.get(k) for k in ("passed", "total", "failed"))
    if (
        type(passed) is not bool
        or type(total) is not int
        or total <= 0
        or type(failed) is not int
        or not 0 <= failed <= total
        or passed != (failed == 0)
    ):
        return "test-result", "No complete test run was recorded."
    if "task_outcome.firstGreenMs" in measure["fields"]:
        if not passed:
            return (
                "no-passing-run",
                (
                    "No recorded test run passed, so there is no time to first "
                    "passing test."
                ),
            )
        value = payload.get("firstGreenMs")
        if not _number(value) or value < 0:
            return (
                "first-green",
                (
                    "The tests passed, but no usable time to first passing test was "
                    "recorded."
                ),
            )
    return None


def _unit_problem(rows, protocol, source):
    identities = {
        (r.get("participantId"), r.get("condition"), r.get("taskId")) for r in rows
    }
    if len(identities) != 1:
        return (
            "identity",
            "Events name more than one participant, condition or task.",
        )
    participant, condition, task = next(iter(identities))
    tasks = {t["id"]: t for t in tasks_of(protocol)}
    if (
        not participant
        or condition not in protocol.get("conditions", [])
        or task not in tasks
        or condition not in (tasks[task].get("conditions") or [condition])
    ):
        return (
            "identity",
            "Not linked to a condition and task in the protocol.",
        )
    if any(set(r.get("flags") or []) - {"pilot"} for r in rows):
        return (
            "integrity",
            "Some events have a problem.",
        )
    if any(r.get("inclusionDecision") == "exclude" for r in rows):
        return "excluded", "Excluded."
    if source == "metrics":
        return None  # one row per session, not a numbered stream
    sequences = [r.get("seq") for r in rows if r.get("source") == source]
    if any(type(n) is not int or n < 0 for n in sequences) or len(
        set(sequences)
    ) != len(sequences):
        return "duplicate", "Some events are numbered twice or not numbered at all."
    if any(n != i for i, n in enumerate(sorted(sequences))):
        # Only StudyCode keeps a full recording on the participant's computer.
        kept = (
            " The participant’s computer keeps the full recording, to import in Run."
            if source == "studycode"
            else ""
        )
        return "sequence", f"Some events were recorded but never arrived.{kept}"
    return None


def check_outcome_capture(protocol: dict, rows: list[dict]) -> dict:
    """What each measure needs, and in which observed sessions it was recorded.

    Pilots count too. This doesn't say that a measure is valid or a model suitable.
    """
    groups = defaultdict(list)
    for row in rows:
        groups[row.get("sessionId") or ""].append(row)
    # StudyGaze's sessions are its own, beside the ones StudyCode recorded, so a
    # measure is only looked for in the sessions of the recorder it comes from.
    gaze_sessions = {
        r.get("sessionId") or ""
        for r in rows
        if r.get("source") == "metrics" and r.get("type") == "session"
    }
    from_studygaze = {k: v for k, v in groups.items() if k in gaze_sessions}
    from_studycode = {k: v for k, v in groups.items() if k not in gaze_sessions}
    conditions = protocol.get("conditions", [])
    producers = producer_capabilities(protocol)
    results = []
    for measure in normalized_measures(protocol):
        # Sessions StudyGaze records: for its own measures, and for questionnaires it
        # asks itself.
        in_studygaze = measure.get("analysisRecipe") == "gaze-by-condition" or (
            survey_source(protocol) != "studycode"
            and any(
                survey["id"] == measure.get("instrument")
                for survey in protocol.get("instruments", {}).get("surveys", [])
            )
        )
        groups = from_studygaze if in_studygaze else from_studycode
        result = {
            "outcome": measure.get("construct"),
            "checkedUnits": len(groups),
            "observedUnits": 0,
            "pairedParticipants": None,
            "issues": [],
        }
        contract, reason = _contract(protocol, measure)
        if contract is None:
            result.update(status="unverified", observedUnits=None)
            result["issues"] = [
                {
                    "code": "unverified-contract",
                    "message": reason,
                    "action": "Review this mapping or supply a custom check.",
                    "units": 0,
                    "sessionIds": [],
                }
            ]
            results.append(result)
            continue
        source, event_type, survey = contract
        state = (
            ("external-required" if study_recorders(protocol) else "unavailable")
            if in_studygaze
            else producers[source]["state"]
        )
        result["producer"] = "studygaze" if in_studygaze else source
        issues = {}

        def issue(code, message, sid=None, records=issues):
            entry = records.setdefault(
                code,
                {
                    "code": code,
                    "message": message,
                    "action": _ACTIONS[code],
                    "sessions": set(),
                },
            )
            if sid is not None:
                entry["sessions"].add(sid)

        configured = state in {"enabled", "external-required"}
        if not configured:
            issue(
                "producer-config",
                "The recorder this measure needs is turned off or not set up.",
            )
        coverage = {c: set() for c in conditions}
        for sid, unit in sorted(groups.items()):
            problem = _unit_problem(unit, protocol, source)
            if not sid:
                problem = ("identity", "Some events aren’t linked to a session.")
            if problem:
                issue(*problem, sid)
                continue
            candidates = [
                r
                for r in unit
                if r.get("type") == event_type
                and r.get("source") == source
                and (
                    not survey
                    or (r.get("payload") or {}).get("instrumentId") == survey["id"]
                )
            ]
            if survey and survey.get("answeredBy"):
                # Every correction holds all results again, so the last one counts.
                last = max(candidates, key=lambda r: r.get("seq") or 0, default={})
                entered = answered(survey, last.get("payload") or {}) or {}
                if not any(f.split(".")[-1] in entered for f in measure["fields"]):
                    if survey["answeredBy"] == "gaze":
                        issue("no-area", "There is no such area, or no gaze.", sid)
                    else:
                        issue("not-entered", "You haven’t entered it yet.", sid)
                    continue
                candidates = [last]
            here = unit[0].get("condition"), unit[0].get("taskId")
            if not candidates and survey and not is_asked(survey, *here):
                result["checkedUnits"] -= 1
                continue
            if not candidates:
                issue(
                    "missing-input",
                    "Nothing this measure needs was recorded.",
                    sid,
                )
                continue
            valid = []
            failures = []
            for row in candidates:
                problem = _input_problem(row, measure, survey)
                if problem:
                    failures.append(problem)
                else:
                    valid.append(row)
            # Failed intermediate test runs are expected before the tests first pass.
            for problem in failures:
                if problem[0] != "no-passing-run" or not valid:
                    issue(*problem, sid)
            if valid and configured:
                result["observedUnits"] += 1
                row = valid[0]
                summed = next((r for r in unit if r.get("source") == "metrics"), row)
                looked = survey and survey.get("answeredBy") == "gaze"
                if (looked or _from_gaze(measure)) and _poor_gaze(summed["payload"]):
                    issue(
                        "gaze-quality",
                        "Gaze data loss or accuracy was outside the limits the session "
                        "was recorded with.",
                        sid,
                    )
                coverage[row["condition"]].add(row["participantId"])
        # Each says only what the ones before it don't already explain.
        everywhere = all(coverage.values())
        if result["observedUnits"] and not everywhere:
            issue(
                "condition-coverage",
                "At least one condition has no recorded data for this measure yet.",
            )
        if len(conditions) >= 2:
            people = Counter(chain.from_iterable(coverage.values()))
            each = max(map(len, arms(protocol).values()))
            overlap = sum(met == each for met in people.values())
            if protocol.get("participants", {}).get("design") == "within-subjects":
                result["pairedParticipants"] = overlap
                if groups and everywhere and not overlap:
                    issue(
                        "pair-coverage",
                        (
                            "No participant has data for this measure in "
                            f"{'both' if each == 2 else 'all'} "
                            "conditions yet."
                        ),
                    )
            elif any(met > 1 for met in people.values()):
                issue(
                    "independence",
                    (
                        "A participant has data in more than one group, though each "
                        "should be in one."
                    ),
                )
        result["issues"] = [
            {k: v for k, v in entry.items() if k != "sessions"}
            | {
                "units": len(entry["sessions"]),
                "sessionIds": sorted(entry["sessions"])[:5],
            }
            for entry in issues.values()
        ]
        result["status"] = (
            "configuration"
            if not configured
            else "not-observed"
            if not groups
            else "missing"
            if not result["observedUnits"]
            else "incomplete"
            if result["observedUnits"] < result["checkedUnits"]
            else "review"
            if issues
            else "observed"
        )
        results.append(result)
    return {"outcomes": results}


_ACTIONS = {
    "producer-config": ("Turn it on in Run, for new links."),
    "identity": "Check which participant, condition and task each session belongs to.",
    "integrity": "Open the session to see it.",
    "excluded": "Include it in Run to count it.",
    "sequence": "Review the session before you count it.",
    "duplicate": "Review the session before you count it.",
    "missing-input": "Rehearse a session and check that it arrives.",
    "not-entered": (
        "Enter it beside the session’s video in StudyGaze, then import the study’s "
        "sessions again."
    ),
    "no-area": (
        "Draw the area under this name in StudyGaze, then import the study’s sessions "
        "again."
    ),
    "schema": "Update the recorder before the next session.",
    "survey-version": (
        "Use the survey version in the protocol. Keep the answers you have."
    ),
    "survey-response": (
        "Check that the survey was completed and its answers match its items."
    ),
    "survey-score": "Check the survey’s scoring rule and which answers it needs.",
    "test-result": ("Check that the tests run and report how many passed."),
    "no-passing-run": ("Keep the session. Its time stays missing, not zero."),
    "first-green": "Check that the test runner records it.",
    "gaze-fixations": (
        "Choose Detect Fixations for the session in StudyGaze, export it again and "
        "import the new file."
    ),
    "gaze-value": "Keep the session. Its value stays missing, not zero.",
    "gaze-quality": (
        "Look at the session in StudyGaze, then decide in Run whether to include it."
    ),
    "condition-coverage": "Rehearse every condition before you start.",
    "pair-coverage": "Check that each participant takes part in every condition.",
    "independence": "Check how participants came into their groups.",
}
