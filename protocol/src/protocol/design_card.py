"""A factual design record; no validity score and no pooling judgement."""

import math

from protocol.assignment import (
    arms,
    assign,
    cycle_length,
    existing_groups,
    one_level_each,
    some_tasks,
    tasks_of,
    without_group,
)
from protocol.capture import (
    RECORDERS,
    gives_links,
    recorder_name,
    study_recorders,
)
from protocol.conduct import (
    EXAMPLE_NOTE,
    ai_use_markdown,
    concerns_ai,
    count,
    flow_markdown,
    table,
    versions_markdown,
    when,
)
from protocol.errors import ProtocolError
from protocol.measures import HIGHEST, normalized_measures, relates
from protocol.questionnaires import (
    language_name,
    option_text,
    point_text,
    question_text,
    questions_of,
)
from protocol.versioning import provenance

INSTRUMENTS = {
    "taskHarness": "Task tests",
    "studycode": "StudyCode, the editor extension",
    "metrics": "Code metrics",
    "agentCapture": "Agent hooks and transcripts",
}
#: How what no participant answers gets into the data.
ENTERED = {
    "researcher": "entered by the researcher for each session",
    "gaze": "drawn in StudyGaze: the percentage of the looking time spent on each, or "
    "whether it was looked at",
}
AI_CHECK_LIMIT = (
    "Recorded signals and self-reports do not establish whether AI was used."
)
# The link draw's limit (middleware MAX_GROUP_GAP; a test keeps the two equal).
GROUP_GAP = 2


def design_card(
    protocol: dict,
    *,
    analysis: list[dict] | None = None,
    literature: list[dict] | None = None,
    plans: list[dict] | None = None,
    audit: dict | None = None,
    decisions: dict | None = None,
    rows: list[dict] | None = None,
    lineage: dict | None = None,
    conduct: dict | None = None,
    relations: dict | None = None,
) -> dict:
    """
    ``analysis`` is ``analysis.planned.planned_analyses(protocol)``, ``conduct`` is
    ``protocol.conduct.study_conduct(...)``, ``relations`` is what a study that relates
    its measures can show with its people, and ``literature`` is the protocol's own list
    with the papers' titles; all are passed in because this package depends on neither
    the analysis package nor storage.
    """
    snapshots = [
        {
            "sessionId": r.get("sessionId"),
            "date": r.get("ts"),
            "versions": r.get("payload", {}),
        }
        for r in rows or []
        if r.get("type") == "environment_snapshot"
    ]
    return {
        "formatVersion": 3,
        "study": protocol.get("study"),
        "provenance": provenance(protocol),
        "researchQuestions": protocol.get("researchQuestions", []),
        "participants": protocol.get("participants"),
        "conditions": protocol.get("conditions"),
        "conditionsDiffer": protocol.get("conditionsDiffer"),
        "factors": protocol.get("factors"),
        "controlConditions": protocol.get("controlConditions", []),
        "aiAccess": protocol.get("aiAccess"),
        "allocation": allocation_text(protocol),
        "curated": protocol.get("curated"),
        "session": protocol.get("session"),
        "tasks": tasks_of(protocol),
        "samplePlans": plans or [],
        "relations": relations,
        "analysisPlan": protocol.get("analysisPlan", []),
        "plannedAnalysis": analysis,
        "covariate": protocol.get("covariate"),
        "measures": normalized_measures(protocol),
        "mainMeasure": protocol.get("mainMeasure"),
        "mainAnswer": protocol.get("mainAnswer"),
        "instruments": protocol.get("instruments", {}).get("surveys", []),
        "recorders": [recorder_name(name) for name in study_recorders(protocol)],
        "givesLinks": gives_links(protocol),
        "literature": protocol.get("literature", [])
        if literature is None
        else literature,
        "sessionVersions": snapshots,
        "audit": audit
        or {"sessions": [], "accuracy": "Not measured", "status": "not-run"},
        "inclusionDecisions": decisions or {},
        # The protocol texts ship as files beside the card.
        "conduct": conduct
        and {
            **conduct,
            "versions": [
                {k: v for k, v in version.items() if k != "protocol"}
                for version in conduct["versions"]
            ],
        },
        "lineage": lineage
        or (
            {"rerunOf": protocol["rerunOf"], "pooled": False}
            if protocol.get("rerunOf")
            else None
        ),
        "pooling": "No automatic pooling",
        "interpretation": "Reports recorded information; does not rate validity.",
    }


TIME_FIELD = "task_outcome.firstGreenMs"
NO_ETHICS_YET = "pending: not yet obtained"


def measure_name(measure: dict) -> str:
    """The researcher's name for a measure; the built-in time has one name."""
    if measure["fields"] == [TIME_FIELD]:
        return "Time to first passing test"
    name = measure["construct"]
    return name[:1].upper() + name[1:]


def outcome_name(measure: dict, field: str, protocol: dict) -> str:
    """
    What one of a measure's outcomes is called: the measure's name when it has only one,
    otherwise a questionnaire's item in its words or the name of a scale.
    """
    if len(measure["fields"]) == 1:
        return measure_name(measure)
    surveys = (protocol.get("instruments") or {}).get("surveys") or []
    asked = next((s for s in surveys if s["id"] == measure["instrument"]), {})
    names = {
        **{scale["id"]: scale["label"] for scale in asked.get("scales") or []},
        **{
            question["id"]: f"“{question['text']}”"
            for question in questions_of(asked.get("items") or [])
        },
    }
    part = field.rsplit(".", 1)[-1]
    return names.get(part, part)


def sentence(text: str) -> str:
    text = str(text).strip()
    return text if not text or text[-1] in ".!?" else f"{text}."


def _unrestricted(protocol: dict) -> bool:
    return not any(task.get("conditions") for task in tasks_of(protocol))


def _who_gets_which(protocol: dict, what: str) -> str:
    """How people come to their condition, or their group, where they have only one."""
    if existing_groups(protocol):
        return (
            f"Participants belong to their {what} already, and the researcher states "
            "which it is. Nobody is assigned, so the groups can also differ in other "
            "ways."
        )
    if not gives_links(protocol):
        return (
            f"StudyGaze assigns the {what}s at random in blocks of "
            f"{len(arms(protocol))} participants, by participant number. Each block "
            f"has every {what} once. The researcher can see a participant's {what} "
            "before the session."
        )
    return (
        f"Each participant's {what} is drawn at random by the server when their link "
        "is created, with a cryptographic random generator. Smaller groups are more "
        f"likely to be drawn, and a {what} that already has {GROUP_GAP} more links in "
        "use than the smallest group cannot be drawn. A link revoked before anything "
        "was recorded, or expired before it was opened, is not counted as in use. The "
        f"researcher sees each participant's {what}."
    )


def allocation_text(protocol: dict) -> str:
    """How participants are given a condition and a task, as the code does it."""
    conditions = protocol.get("conditions") or []
    participants = protocol.get("participants") or {}
    if protocol.get("curated"):
        return (
            "Nothing is assigned. The sessions come from an existing dataset, and each "
            "keeps the condition it was found under."
        )
    several_tasks = len(tasks_of(protocol)) > 1
    if participants.get("design") != "within-subjects":
        text = (
            "There is one condition, so nothing is assigned."
            if len(conditions) < 2
            else _who_gets_which(protocol, "condition")
        )
        most = participants.get("tasksPerCondition")
        if any(some_tasks(protocol, condition) for condition in conditions):
            text += (
                f" Each participant does {most} of the tasks. Which ones, and in what "
                "order, rotates by participant number."
            )
        elif several_tasks:
            text += (
                " Task order rotates by participant number."
                if participants.get("counterbalanced")
                else " Everyone gets the tasks in the same order."
            )
        return text
    if len(conditions) < 2:
        return "There is one condition, so nothing is assigned."
    rotates = participants.get("counterbalanced")
    if one_level_each(protocol):
        first = " and ".join(protocol["factors"][0])
        text = (
            f"Every participant works with both {first}, and is in one group only: "
            f"{' or '.join(protocol['factors'][1])}. "
            f"{_who_gets_which(protocol, 'group')} The order of {first} is not "
            "randomised: "
        )
    else:
        text = (
            "Every participant works under every condition. The order is not "
            "randomised: "
        )
    text += "it rotates by participant number." if rotates else "it is always the same."
    each = participants.get("tasksPerCondition") or 1
    if several_tasks:
        if each > 1:
            text += f" Each participant does {each} tasks under each condition."
        text += (
            " The task order is balanced separately, so over a full cycle every task "
            "takes every position equally often, under every condition it can run in."
            if protocol.get("protocolVersion", 1) >= 7 and _unrestricted(protocol)
            else " Tasks rotate by participant number too."
        )
    titles = {t["id"]: t.get("title") or t["id"] for t in tasks_of(protocol)}
    names = without_group(protocol)
    cycle = cycle_length(protocol)
    try:
        orders = [
            ", then ".join(
                names[b.condition]
                + (f" ({titles[b.task_id]})" if several_tasks else "")
                for b in assign(protocol, index)
            )
            for index in range(min(cycle, 4))
        ]
    except ProtocolError:  # a condition no task can run in: links are refused too
        return text
    if len(set(orders)) == 1:
        return f"{text} The order is {orders[0]}."
    shown = " ".join(f"P{i + 1:02d}: {order}." for i, order in enumerate(orders))
    return f"{text} {shown} The pattern repeats every {cycle} participants."


def questions_markdown(card: dict) -> list[str]:
    return [
        *(f"- {q['id']}: {q.get('text', '')}" for q in card["researchQuestions"]),
        "",
    ]


def conditions_markdown(card: dict) -> list[str]:
    """Conditions with what each may use, or a plain statement that it is missing."""
    access = (card["aiAccess"] or {}).get("conditions") or {}
    controls = card["controlConditions"] or []
    if not access:
        return [
            *(
                f"- {c}" + (" (marked as working without AI)" if c in controls else "")
                for c in card["conditions"] or []
            ),
            "",
        ]

    def cells(name: str) -> list[str]:
        rule = access.get(name)
        if rule is None:
            return [name, *["Not recorded"] * 4]
        listed = [
            ", ".join(rule.get(k) or []).replace("-", " ")
            for k in ("enforcement", "verification")
        ]
        tools = ", ".join(rule.get("allowedTools") or [])
        return [
            name,
            "Yes" if rule["aiAllowed"] else "No",
            tools or ("Any" if rule["aiAllowed"] else "None"),
            *listed,
        ]

    lines = table(
        ["Condition", "AI allowed", "AI tools", "Enforced by", "Checked by"],
        [cells(c) for c in card["conditions"]],
    )
    return [*lines, AI_CHECK_LIMIT, ""]


def differ_markdown(card: dict) -> list[str]:
    """What isn't the same in the conditions, where the researcher wrote it down."""
    differ = card["conditionsDiffer"]
    return ["How they differ:", "", differ, ""] if differ else []


STRATEGIES = {
    "itt": "analyse everyone in the condition they were assigned",
    "exclusion": "leave out people who did not follow their condition",
    "per-protocol": "analyse only people who followed their condition",
    "as-treated": "analyse people by what they did, not what they were assigned",
}


def deviation_text(card: dict) -> str:
    """What happens to people who don't follow their condition."""
    text = (
        "The built-in analyses compare sessions by the condition they were planned in."
        if len(card["conditions"] or []) > 1
        else ""
    )
    strategy = (card["aiAccess"] or {}).get("deviationStrategy")
    if strategy in STRATEGIES:
        text = (
            f"If people do not follow their condition, the protocol says to "
            f"{STRATEGIES[strategy]}. {text}"
        ).strip()
        if strategy != "itt":
            text += " Run the protocol's choice yourself."
    return text


def design_name(card: dict) -> str:
    """The design in words, from a design card or its protocol."""
    participants = card["participants"] or {}
    if len(card["conditions"] or []) < 2:
        return "Correlational, one condition" if relates(card) else "One condition"
    if card.get("factors"):
        first, second = (" or ".join(levels) for levels in card["factors"])
        if participants.get("secondFactor"):
            already = " already" if participants.get("groups") else ""
            return (
                f"Mixed, with two factors: {first} within subjects, and {second} "
                "between subjects. Each person works under both levels of the first "
                f"and belongs to one of the second{already}"
            )
        return (
            f"Two factors within subjects: {first}, and {second}. Each person works "
            "under all four combinations"
        )
    return {
        "within-subjects": "Within-subjects: each person works under every condition",
        "between-subjects": "Between-subjects: "
        + (
            "the conditions are groups people belong to already"
            if participants.get("groups")
            else "each person works under one condition"
        ),
    }.get(participants.get("design"), participants.get("design") or "Not recorded")


def participants_markdown(card: dict) -> list[str]:
    participants = card["participants"] or {}
    return [
        f"- Design: {design_name(card)}",
        f"- Planned participants: {participants.get('planned', 'Not recorded')}",
        f"- Who: {participants.get('description') or 'Not recorded'}",
        *(
            [f"- Where: {' and '.join(places)}"]
            if (places := participants.get("places"))
            else []
        ),
        "",
    ]


def tasks_markdown(card: dict) -> list[str]:
    session = card["session"] or {}
    minutes = session.get("durationMinutes")
    described = session.get("taskDescription")
    # The form saves the first task's description as the session's.
    repeated = len(card["tasks"]) > 1 and described == card["tasks"][0].get(
        "description"
    )
    lines = [
        *(
            []
            if repeated
            else [sentence(described or "No session description recorded"), ""]
        ),
        (
            f"A participant's visit lasts {minutes} minutes."
            if minutes
            else "The length of a participant's visit is not recorded."
        )
        + " A session is one task in one condition.",
        "",
    ]
    if (
        len(card["tasks"]) == 1
        and not card["tasks"][0].get("materials")
        and card["tasks"][0].get("description") in {described, ""}
    ):
        return lines  # the one task only repeats the session's description
    columns = {
        "Task": lambda t: t.get("title") or t["id"],
        "What participants do": lambda t: t.get("description") or "Not recorded",
        "Minutes": lambda t: str(t.get("minutes") or ""),
        "Materials": lambda t: t.get("materials") or "",
        "Conditions": lambda t: ", ".join(t.get("conditions") or ["All"]),
    }
    # A column nobody filled in says nothing.
    used = {k: v for k, v in columns.items() if any(map(v, card["tasks"]))}
    rows = [
        [value(t) or "Not recorded" for value in used.values()] for t in card["tasks"]
    ]
    return [*lines, *table(list(used), rows)]


def _recorded_by(card: dict, measure: dict) -> str:
    surveys = {
        s["id"]: {"researcher": "The researcher", "gaze": RECORDERS["gaze"][0]}.get(
            s.get("answeredBy")
        )
        or s.get("title")
        or s["id"]
        for s in card["instruments"]
    }
    name = measure["instrument"]
    return (
        surveys.get(name)
        or INSTRUMENTS.get(name)
        or RECORDERS.get(name, [None])[0]
        or name
        or "Not recorded"
    )


def measures_markdown(card: dict) -> list[str]:
    if not card["measures"]:
        return ["No measures are recorded.", ""]
    return table(
        ["Measure", "Recorded by", "Field in the data"],
        [
            [
                measure_name(m)
                + (" (main measure)" if m.get("id") == card["mainMeasure"] else ""),
                _recorded_by(card, m),
                # The export calls a questionnaire's scores by this name.
                ", ".join(f"`{f}`" for f in m["fields"]).replace(
                    ".scoreGroups.", ".scores."
                )
                or "Not recorded",
            ]
            for m in card["measures"]
        ],
    )


SCORING = {
    "mean": "The score is the mean of the items.",
    "sum": "The score is the sum of the items.",
    "sus": "The score follows the SUS rule: 0 to 100.",
    "none": "Items are not combined; each is analysed on its own.",
}
RULES = {
    "mean": "the mean of",
    "sum": "the sum of",
    "right": "the number of right answers to",
}


#: When a questionnaire is asked.
TIMING = {
    "before-study": "once, before the first session",
    "pre-task": "before each session",
    "during-task": "during each session, when the researcher opens it",
    "post-task": "after each session",
    "after-study": "once, after the last session",
    "each-picture": "after each picture; a session counts with the mean over them",
}


def _items_text(numbers: list[int]) -> str:
    """Items by their numbers, such as "items 1, 2 and 5 to 8"."""
    runs: list[list[int]] = []
    for number in sorted(numbers):
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    words = [
        word
        for run in runs
        for word in ([f"{run[0]} to {run[-1]}"] if len(run) > 2 else map(str, run))
    ]
    *most, last = words
    return f"item{'s' if len(numbers) > 1 else ''} " + (
        f"{', '.join(most)} and {last}" if most else last
    )


def _scores_text(survey: dict) -> str:
    """The questionnaire's own scores and the questions each rests on, by the numbers
    they have in its table."""
    ids = [question["id"] for question in questions_of(survey["items"])]
    scores = [
        f"{group['label']} is {RULES[group.get('rule', 'mean')]} "
        + _items_text([ids.index(ident) + 1 for ident in group["items"]])
        for group in survey.get("scales") or []
    ]
    return f"{'; '.join(scores)}." if scores else ""


def scoring_text(survey: dict) -> str:
    text = SCORING.get(survey.get("scoring")) or _scores_text(survey)
    if any(question.get("reverse") for question in questions_of(survey["items"])):
        text += " Reversed items are flipped before scoring."
    return text or "The scoring rule is not recorded."


def answer_text(question: dict, entered: bool) -> str:
    """What a question is answered with, or entered as."""
    if options := question.get("options"):
        words = [option["text"] for option in options]
        if question.get("other"):
            words.append("other, in their own words")
        return ("Any of: " if question.get("several") else "One of: ") + "; ".join(
            words
        )
    if "number" in question:
        limits = question["number"]
        low, high = limits.get("min"), limits.get("max")
        span = (
            f" from {low} to {high}"
            if None not in (low, high)
            else f" from {low}"
            if low is not None
            else f" up to {high}"
            if high is not None
            else ""
        )
        return f"A number{span}{' ' + limits['unit'] if limits.get('unit') else ''}"
    if "write" in question:
        return "Their own words"
    scale = question["scale"]
    low, high = scale["min"], scale["max"]
    if entered:
        if high == 1:
            return "Yes or no"
        return "A number" if high >= HIGHEST else f"{low} to {high}"
    between = "".join(
        f"; {point} ({words})"
        for point, words in sorted(
            (scale.get("labels") or {}).items(), key=lambda row: float(row[0])
        )
    )
    return (
        f"{low} ({scale.get('lowLabel', 'low')}) to "
        f"{high} ({scale.get('highLabel', 'high')}){between}"
    )


def _when_asked(item: dict, items: list[dict]) -> str:
    """The conditions an item stands in, and the answer it depends on, in its words."""
    if "conditions" in item:
        rest = {key: value for key, value in item.items() if key != "conditions"}
        some = f"only under {' and '.join(item['conditions'])}"
        return "; ".join(filter(None, [some, _when_asked(rest, items)]))
    if "showIf" not in item:
        return ""
    before = next(row for row in items if row["id"] == item["showIf"]["item"])
    said = [
        option_text(before, value)
        if "options" in before
        else point_text(before["scale"], value)
        for value in item["showIf"]["is"]
    ]
    answers = " or ".join(f"“{words}”" for words in said)
    return f"only after {answers} to “{before['text']}”"


#: What a page says about the answers before it.
CLOSED = {
    "closed": "the answers before can't be changed any more",
    "shown": "the answers before stay in view and can't be changed any more",
}


#: What a page that changes places with others says.
PLACED = "this page and the others marked so come in a random order"


def _question_rows(survey: dict) -> list[list[str]]:
    """A row for each question, in order: its number, words, answers and what else
    counts for it. A text to read has one too, without a number."""
    entered = bool(survey.get("answeredBy"))
    rows, page, number, closed = [], "", 0, ""
    for item in survey["items"]:
        when = _when_asked(item, survey["items"])
        if item.get("page"):
            page = when
            closed = CLOSED.get(
                item.get("before"), PLACED if item.get("random") else ""
            )
            continue
        if item.get("passage"):
            notes = "; ".join(filter(None, [when or page, closed]))
            rows.append(["", item["text"], "A text to read", notes])
            closed = ""
            continue
        what = "statements" if item.get("rows") else "answers"
        for place, question in enumerate(questions_of([item])):
            right = question.get("correct")
            drawn = item.get("random") and not place
            notes = [
                when or page,
                closed,
                f"its {what} come in a random order" if drawn else "",
                "reversed" if question.get("reverse") else "",
                "attention check" if question.get("attention") else "",
                f"right: {right_text(question, right)}" if right is not None else "",
            ]
            number, closed = number + 1, ""
            rows.append(
                [
                    str(number),
                    question_text(question),
                    answer_text(question, entered),
                    "; ".join(filter(None, notes)),
                ]
            )
    return rows


def right_text(question: dict, right: object) -> str:
    """The right answer to a question, in its words."""
    chosen = right if isinstance(right, list) else [right]
    if "options" in question:
        chosen = [option_text(question, ident) for ident in chosen]
    return " and ".join(map(str, chosen))


def surveys_markdown(card: dict) -> list[str]:
    """Every survey as worded."""
    lines = []
    for survey in card["instruments"]:
        timing = TIMING.get(survey.get("timing"), "timing not recorded")
        if by := survey.get("answeredBy"):
            timing = ENTERED[by]
        if (minutes := survey.get("minutes")) is not None:
            after = f"{count(minutes, 'minute')} after its start"
            timing = f"during each session, {after if minutes else 'from its start'}"
        notes = sentence(survey.get("validation") or "")
        if survey.get("conditions"):
            timing += f", only under {', '.join(survey['conditions'])}"
        if survey.get("tasks"):
            titles = [
                f"“{t.get('title') or t['id']}”"
                for t in card.get("tasks") or []
                if t["id"] in survey["tasks"]
            ]
            timing += f", only with {' and '.join(titles)}"
        if survey.get("translations"):
            languages = [survey.get("language", "en"), *survey["translations"]]
            timing += f", in {' and '.join(map(language_name, languages))}"
        columns = ["No.", "Item", "Answers", "Notes"]
        rows = _question_rows(survey)
        if not any(row[-1] for row in rows):  # a column of nothing says nothing
            columns, rows = columns[:-1], [row[:-1] for row in rows]
        lines += [
            f"**{survey.get('title') or survey['id']}** (version {survey['version']}, "
            f"{timing}). {scoring_text(survey)} {notes}".strip(),
            "",
            *table(columns, rows),
        ]
    return lines


def recorders_markdown(card: dict) -> list[str]:
    """What is recorded besides the measures' own recorders."""
    named = {_recorded_by(card, m) for m in card["measures"]}
    others = [name for name in card["recorders"] if name not in named]
    return [f"Also recorded: {', '.join(others)}.", ""] if others else []


def analysis_markdown(card: dict) -> list[str]:
    planned = card["plannedAnalysis"]
    if not card["analysisPlan"]:
        return ["No analysis is planned in the protocol.", ""]
    if planned is None:
        return [
            *(
                f"- {entry['rq']}: {', '.join(entry.get('recipes', []))}"
                for entry in card["analysisPlan"]
            ),
            "",
        ]
    return table(
        ["Question", "Outcome", "Test", "Effect size", "Interval", "Correction"],
        [
            [
                row["rq"],
                "; ".join(row["outcomes"]),
                row["test"],
                row["effect"],
                row["interval"],
                row["correction"],
            ]
            for row in planned
        ],
    )


TESTS = {
    "two-sample-t": "a two-sample t-test",
    "paired-t": "a paired t-test",
    "mann-whitney": "a Mann-Whitney U test",
    "wilcoxon": "a Wilcoxon signed-rank test",
    "mcnemar": "McNemar's exact test",
    "fisher": "Fisher's exact test",
}


def relations_shared(card: dict) -> str:
    """That one alpha covers all the relations tested, where there are several."""
    tested = card["relations"]["tested"]
    return f", shared by {tested} relations" if tested > 1 else ""


def sample_size_text(card: dict) -> str | None:
    """What the number of participants rests on: what a study that relates its measures
    can show with them, or the saved recruitment plan of each measure. None without."""
    if seen := card["relations"]:
        planned = card["participants"]["planned"]
        found = (
            f"find a relation of {seen['weakest']:.2f} or stronger (Spearman's rho)"
            if seen["weakest"]
            else "are too few to find any relation (Spearman's rho)"
        )
        return (
            f"{planned} participants {found} with 80% power at a two-sided alpha of "
            f"0.05{relations_shared(card)}."
        )
    plans = [_plan_text(card, plan) for plan in card["samplePlans"]]
    return "\n\n".join(plans) or None


def _plan_text(card: dict, plan: dict) -> str:
    i = plan["inputs"]
    measure = next(
        (m for m in card["measures"] if m.get("id") == plan.get("measureId")), None
    )
    unit = plan.get("outcomeUnit") or (
        "on the log scale" if i["distribution"] == "log-normal" else ""
    )
    if i["effect"] == 1 and len(unit) > 2:
        unit = unit.removesuffix("s")
    spread = "standard deviation" + (
        " of the paired differences" if i["design"] == "within-subjects" else ""
    )
    named = f" in {measure_name(measure).lower()}" if measure else ""
    effect = f"of {i['effect']:g} {unit}".rstrip() + f"{named} ({spread} {i['sd']:g})"
    count = i.get("conditions", 2)
    if i["distribution"] == "binary":
        two = card["conditions"] if len(card["conditions"]) == 2 else []
        first, second = [f" ({name})" for name in two] or ("", "")
        effect = (
            f"between {i['share_a']:.0%}{first} and {i['share_b']:.0%}{second}{named}"
        )
    what = "a difference"
    if i.get("interaction"):
        first, second = card["factors"]
        what = "a change"
        effect += (
            f" in the difference between {' and '.join(first)}, "
            f"from {' to '.join(second)},"
        )
    elif i.get("factors"):
        split = (card["participants"] or {}).get("secondFactor")
        effect += (
            f" between {' and '.join(card['factors'][0])}, over everyone,"
            if split
            else ", which one factor makes on average over the other,"
        )
    # Whether groups of people change differently is a comparison of two groups.
    test = "mann-whitney" if i.get("interaction") and i.get("split") else i["test"]
    test = TESTS.get(test, test)
    # What the analysis corrects for: each pair or, with two factors, three answers.
    tests = i.get("answers", 3) if i.get("factors") else math.comb(count, 2)
    shared = f" shared by {tests} comparisons" if tests > 1 else ""
    details = (
        f"to detect {what} {effect} with {test}, "
        f"two-sided alpha {i['alpha']:g}{shared}, {i['dropout']:.0%} dropout"
    )
    need = plan.get("required")
    text = (
        f"Recruit {need['recruitTotal']}: at least {i['target_power']:.0%} power "
        f"{details}."
        if need
        else f"No sample size up to {i['max_n']} is given for {i['target_power']:.0%} "
        f"power {details}."
    )
    source = (
        "a spread estimated from pilot sessions"
        if plan.get("basis") == "pilot-data"
        else "assumptions, not data"
    )
    text += f" This rests on {source}."
    planned = plan.get("plannedPower")
    if planned and need and planned["recruited"] != need["recruitTotal"]:
        text += (
            f" The protocol planned {planned['recruited']}, which gives "
            f"{planned['power']:.0%} power."
        )
    if plan.get("stale"):
        text += " The plan was saved for an earlier version of this protocol."
    return text


def _decisions_markdown(card: dict) -> list[str]:
    decisions = card["inclusionDecisions"]
    lines = (
        table(
            ["Session", "Pilot", "In the analysis", "Reason", "Decided"],
            [
                [
                    f"`{sid}`",
                    "Yes" if d["pilot"] else "No",
                    "No"
                    if d["pilot"] or d["decision"] == "exclude"
                    else "Yes"
                    if d["decision"] == "include"
                    else "Yes, undecided",
                    d["reason"] or "Not recorded",
                    when(d["updatedAt"]),
                ]
                for sid, d in sorted(decisions.items())
            ],
        )
        if decisions
        else ["No pilot marks or decisions are recorded.", ""]
    )
    reviewed = card["audit"]["sessions"]
    if reviewed:
        signals = sum(s["status"] == "evidence-of-ai-use" for s in reviewed)
        unclear = sum(s["status"] == "cannot-assess" for s in reviewed)
        lines += [
            f"{count(len(reviewed), 'session')} without AI reviewed: {signals} with "
            f"recorded AI signals, {unclear} with too little recorded to assess. "
            f"Accuracy of these signals: {sentence(card['audit']['accuracy'])} "
            f"{AI_CHECK_LIMIT}",
            "",
        ]
    return lines


PAPER_SITES = {
    "arxiv": "https://arxiv.org/abs/",
    "doi": "https://doi.org/",
    "s2": "https://www.semanticscholar.org/paper/",
}


def paper_url(ref: str) -> str:
    """Where a paper can be read; an uploaded PDF has no address."""
    kind, _, name = ref.partition(":")
    return PAPER_SITES[kind] + name if kind in PAPER_SITES else ""


def papers_markdown(card: dict) -> list[str]:
    """Each paper as a reference, and what in the design it supports."""
    names = {}
    for m in card["measures"]:
        names[m["id"]] = names[m["construct"]] = measure_name(m)
    lines = []
    for paper in card["literature"]:
        ref, authors = paper["paperRef"], paper.get("authors") or []
        who = ", ".join(authors) if len(authors) <= 6 else f"{authors[0]} et al."
        parts = [
            f"{who} ({paper['year']})" if paper.get("year") else who,
            paper.get("title"),
            paper.get("venue"),
            paper_url(ref) or (not paper.get("title") and ref),
            f"Supports {', '.join(names.get(key, key) for key in paper['justifies'])}",
        ]
        lines.append(f"- {' '.join(sentence(part) for part in parts if part)}")
    return [*(lines or ["No paper is linked to the protocol."]), ""]


def ethics_text(study: dict) -> str:
    """What the researcher said about the approval, never a template's stand-in."""
    stated = study.get("ethicsRef")
    return stated if stated and stated != NO_ETHICS_YET else "Not recorded"


def _provenance_markdown(card: dict) -> list[str]:
    p = card["provenance"]
    study = card["study"] or {}
    lines = [
        f"- Protocol SHA-256: `{p['protocolHash']}`",
        f"- Protocol format: version {p['protocolVersion']}",
        f"- Researchers: {', '.join(study.get('researchers') or ['Not recorded'])}",
        f"- Ethics reference: {ethics_text(study)}",
    ]
    if card["sessionVersions"]:
        lines.append(
            f"- Tool versions were recorded in "
            f"{count(len(card['sessionVersions']), 'session snapshot')}; "
            "`design-card.json` in the Data download lists them."
        )
    if card["lineage"]:
        lines.append(
            f"- Repeats study `{card['lineage'].get('rerunOf')}`. The data are not "
            "pooled."
        )
    return [*lines, ""]


def is_example(card: dict) -> bool:
    return bool((card["conduct"] or {}).get("syntheticExample"))


def design_card_markdown(card: dict) -> str:
    """The card for a reader; ``design-card.json`` holds everything it was made from."""
    conduct = card["conduct"]
    size = sample_size_text(card) or "No recruitment plan is saved for this study."
    sections: list[tuple[str, list[str]]] = [
        ("Research questions", questions_markdown(card)),
        (
            "Conditions and AI access" if concerns_ai(card) else "Conditions",
            [*conditions_markdown(card), *differ_markdown(card)],
        ),
        ("Participants and design", participants_markdown(card)),
        ("Allocation", [card["allocation"], ""]),
        ("Tasks and session", tasks_markdown(card)),
        (
            "Measures",
            [
                *measures_markdown(card),
                *surveys_markdown(card),
                *recorders_markdown(card),
            ],
        ),
        ("Planned analysis", [*analysis_markdown(card), deviation_text(card), ""]),
        ("Sample size", [size, ""]),
        ("Papers behind the design", papers_markdown(card)),
        ("Decisions on sessions", _decisions_markdown(card)),
    ]
    if conduct:
        sections.append(("Participant flow", flow_markdown(conduct)))
        if concerns_ai(card, conduct):
            sections.append(("AI use", ai_use_markdown(conduct)))
        sections.append(("Protocol versions", versions_markdown(conduct)))
    sections.append(("Provenance", _provenance_markdown(card)))
    lines = [f"# Design card: {(card.get('study') or {}).get('title', '')}", ""]
    if is_example(card):
        lines += [f"> {EXAMPLE_NOTE}", ""]
    lines += [
        "Made from the applied protocol. It reports what is recorded and does not rate "
        "validity.",
        "",
    ]
    for title, body in sections:
        lines += [f"## {title}", "", *body]
    return "\n".join(lines)
