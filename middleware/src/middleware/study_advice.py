"""What a methodologist would settle, ask and point out about a study plan.

Plain rules with their reasons, each resting on literature named in
``docs/platform/how-the-assistant-plans.md``. They decide which question comes next,
what a researcher who has no preference gets, and what threatens a plan's answer. The
model only puts them into words, so the advice is the same with every model.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import cache

from analysis.power import (
    MEDIUM_RELATION,
    paired_power,
    people_to_relate,
    two_sample_power,
    weakest_relation,
)
from protocol.assignment import arms, combined, one_level_each, validity_threats
from protocol.capture import STUDYCODE_INSTRUMENTS
from protocol.design_card import measure_name
from protocol.measure_catalog import catalog_entry
from protocol.measures import RESULTS, relates, relation_count

from middleware.study_plan import Plan, outcomes

# ------------------------------------------------------------- what to ask next


@dataclass(frozen=True)
class Topic:
    """One thing only the researcher can know, in the order a methodologist asks."""

    name: str
    #: What the question has to find out; the model words it for this study.
    asks: str
    #: The question as it stands when the model gives none.
    ask: str
    #: Why it is asked now, for the researcher.
    why: str
    options: tuple[str, ...] = ()
    #: What the assistant fills in when the researcher has no answer.
    fills: tuple[str, ...] = ()
    #: Whether an answer can be guessed, to be offered on a button.
    guess: bool = True


TOPICS = (
    Topic(
        "goal",
        "what they want to find out, or which decision the study is for",
        "What do you want to find out?",
        "everything else follows from it",
        fills=("researchQuestions",),
    ),
    Topic(
        "comparison",
        "what is compared: versions, groups of people, before and after, or nothing",
        "What would you like to compare?",
        "what is compared decides which kinds of study are possible",
        ("Two versions of something", "Two groups of people", "Nothing, just watch"),
        ("conditions",),
    ),
    Topic(
        "spoils",
        "whether the same person can do every condition, each with other material. Say "
        "that getting quicker the second time is fine, because the order rotates, and "
        "that it only fails if having done one gives the other away (they learned the "
        "answer, or can’t forget what they saw)",
        "Could the same person do both, with other material? Getting quicker the "
        "second time is fine, because half start with the other one. It only fails if "
        "the first gives the second away.",
        "if everyone does every condition, far fewer people are needed",
        ("The same person can do both", "No, the first gives the second away"),
    ),
    Topic(
        "people",
        "who can take part, how many they can really get, and how long each can stay",
        "Who can take part, how many can you get, and how long can each stay?",
        "people and time decide what the study can show",
        fills=("participantDescription",),
        guess=False,
    ),
    Topic(
        "outcome",
        "what would show them the answer: which result would convince them",
        "What would convince you: that people are faster, find it easier, or "
        "something else?",
        "one result has to give the answer, so it is chosen before the tasks",
        ("They are faster", "They find it easier", "They like it more"),
        ("measures",),
    ),
    Topic(
        "task",
        "what people do during the study, and with which material",
        "What will people do in the study?",
        "the tasks have to bring out what is measured",
        fills=("tasks",),
    ),
)
TOPIC = {topic.name: topic for topic in TOPICS}


def settled(topic: str, plan: Plan) -> bool:
    has, notes = plan.has, plan.notes
    if topic == "goal":
        return has("researchQuestions") or bool(notes.get("goal"))
    if topic == "comparison":
        return has("conditions")
    if topic == "spoils":
        return (
            len(plan.values.get("conditions") or []) < 2
            or plan.said("design")
            or bool(notes.get("spoils"))
        )
    if topic == "people":
        return has("plannedParticipants")
    if topic == "outcome":
        return has("outcomes")
    return has("tasks")


def next_topic(plan: Plan) -> Topic | None:
    """The next question, or None when the plan can be drafted. Each topic is asked
    about once: whoever has no answer gets a suggestion, never the question again. So
    a conversation reaches a plan after as many questions as there are topics."""
    if plan.notes.get("handedOver"):
        return None
    asked = plan.notes.get("asked") or []
    return next(
        (t for t in TOPICS if t.name not in asked and not settled(t.name, plan)), None
    )


# ------------------------------------------------- what follows from the answers

#: Differences a study should be able to notice: the usual convention for "medium",
#: near the median found in published comparisons of interfaces.
MEDIUM = 0.5
_POWER, _ALPHA = 0.8, 0.05
#: People and tasks for a study that compares nothing.
_WATCHED, _WATCHED_TASKS = 8, 3
_WELCOME_MINUTES, _ASKING_MINUTES, _CALIBRATION_MINUTES = 10, 3, 5


def orders(conditions: int) -> int:
    """How many orders a balanced design rotates through."""
    return conditions if conditions % 2 == 0 else 2 * conditions


def asked_of(study: dict) -> str:
    """Which answer about two factors a study needs its people for: the main one, "all"
    alike, or "groups" for whether one group changes more. Empty without factors."""
    if not study.get("factors"):
        return ""
    split = study.get("secondFactor") or one_level_each(study)
    main = study.get("mainAnswer") or ("interaction" if split else "all")
    return "groups" if split and main == "interaction" else main


def _power(
    people: int, conditions: int, within: bool, d: float, asked: str = ""
) -> float:
    # Every pair of conditions is a comparison of its own, as in the analysis. Two
    # factors make three, unless one of them is the main question.
    several = 3 if asked == "all" else 1 if asked else math.comb(conditions, 2)
    level = _ALPHA / several
    if asked == "groups":
        return two_sample_power(people // 2, d, level) if people > 3 else 0.0
    if asked == "interaction":
        d /= 2  # a difference of two differences varies twice as much
    if within:
        return paired_power(people, d, level) if people > 1 else 0.0
    each = people // conditions
    return two_sample_power(each, d, level) if each > 1 else 0.0


@cache
def people_for(
    conditions: int, within: bool, d: float = MEDIUM, asked: str = ""
) -> int:
    """People needed to notice a difference of ``d`` between two conditions four times
    in five, rounded up so that every order or group gets equally many."""
    step = orders(conditions) if within else conditions
    people = step
    while _power(people, conditions, within, d, asked) < _POWER:
        people += step
    return people


@cache
def noticeable(people: int, conditions: int, within: bool, asked: str = "") -> float:
    """The smallest difference that many people show four times in five."""
    low, high = 0.05, 5.0
    if _power(people, conditions, within, high, asked) < _POWER:
        return math.inf
    for _ in range(40):
        middle = (low + high) / 2
        if _power(people, conditions, within, middle, asked) < _POWER:
            low = middle
        else:
            high = middle
    return high


def conditions_each(values: dict) -> int:
    """In how many conditions one person works."""
    if values.get("design") == "between-subjects":
        return 1
    # Before it is known what is compared, two versions are the likeliest.
    count = len(values.get("conditions") or [0, 0])
    return count // 2 if values.get("secondFactor") else count


def tasks_needed(plan: Plan) -> int:
    """How many tasks the plan needs so that nobody does one twice."""
    values = plan.values
    if len(values.get("conditions") or [0, 0]) == 1:
        return 1 if values.get("relate") else _WATCHED_TASKS
    return conditions_each(values) * (values.get("tasksPerCondition") or 1)


#: Why there are more tasks than the researcher named.
_YOURS = "Yours, once for each condition."
_NUMBERED = (
    f"{_YOURS} If there is something to find or solve, give each number material of "
    "its own, equally hard, so that nobody knows the answer already."
)

#: "40 pictures" can mean all together, which only they know.
_COUNTED = (
    " The numbers in them count for each condition. If you meant all together, say so."
)

#: The longest that several tasks can be to be done in one go.
_SHORT_MINUTES = 10

#: From two on, in the languages the conversation is held in most.
_COUNTS = (
    "two|zwei three|drei four|vier five|fünf six|sechs seven|sieben eight|acht "
    "nine|neun ten|zehn eleven|elf twelve|zwölf"
)


def _times(text: str, rounds: int) -> int:
    """How often a task is done, which is once if its own words count the items: "read
    four texts" is not to be done four times."""
    if rounds == 1:
        return 1
    said = rf"\b({rounds}|{_COUNTS.split()[rounds - 2]})\b"
    return 1 if re.search(said, text, re.IGNORECASE) else rounds


def named(plan: Plan) -> bool:
    """Whether the tasks are the researcher's own, even if numbered here."""
    return plan.said("tasks") or plan.suggested.get("tasks", "").startswith(_YOURS)


def _number_tasks(plan: Plan) -> None:
    """Enough tasks for every condition out of those the researcher named: a number
    behind their own words, because only they know which other material there is.
    Several short ones become one set for each condition, done in one session."""
    values, notes = plan.values, plan.notes
    before = notes.pop("tasks", None)
    if plan.suggested.pop("tasks", None) and before:
        # Anew from what they said, because the conditions may have changed since.
        values["tasks"] = before["tasks"]
        if before["each"]:
            values.setdefault("tasksPerCondition", before["each"])
    tasks, count = values["tasks"], conditions_each(values)
    each = values.get("tasksPerCondition")
    rounds = each or 1
    few = len(tasks) < count * rounds
    if count == 1 or not (few or len(tasks) % count):
        return
    names = [task.get("title") or task["description"][:60] for task in tasks]
    if all((task.get("minutes") or 0) <= _SHORT_MINUTES for task in tasks):
        times = [_times(t["description"], max(1, rounds // len(tasks))) for t in tasks]
        told = [
            t["description"] + (f" ({n} in each condition)" if n > 1 else "")
            for t, n in zip(tasks, times, strict=True)
        ]
        text = " ".join(f"{i}. {line}" for i, line in enumerate(told, 1))
        row = {"description": told[0] if len(told) == 1 else text}
        minutes = [
            n * (t.get("minutes") or 0) for t, n in zip(tasks, times, strict=True)
        ]
        if all(minutes):
            row["minutes"] = sum(minutes)
        name = names[0] if len(tasks) == 1 else "Set"
        rows = [{"title": f"{name} {n + 1}", **row} for n in range(count)]
        values.pop("tasksPerCondition", None)
        plan.suggested.pop("tasksPerCondition", None)
    elif few:
        rows = [
            {**tasks[i], "title": f"{names[i]} {turn + 1}"}
            for turn, i in (divmod(n, len(tasks)) for n in range(count * rounds))
        ]
    else:
        return
    notes["tasks"] = {"tasks": tasks, "each": each}
    values["tasks"] = rows
    counted = any(re.search(r"\d", task["description"]) for task in tasks)
    plan.suggested["tasks"] = _NUMBERED + (_COUNTED if counted else "")


def settle(plan: Plan, *, finish: bool) -> None:
    """Fill in what follows from the researcher's answers. Values they gave stay.
    ``finish`` also settles what an unfinished conversation leaves open."""
    values, notes = plan.values, plan.notes
    if (plan.has("results") or plan.has("areas")) and _in_vs_code(values):
        # StudyCode asks the participant, so nobody could enter or draw them.
        theirs = plan.said("results")
        results, areas = values.pop("results", []), values.pop("areas", [])
        if missing := [*(row["name"] for row in results if theirs), *areas]:
            notes["notMeasured"] = missing
        plan.suggested.pop("results", None)
        plan.suggested.pop("areas", None)
    conditions = values.get("conditions") or []
    if not conditions:
        return
    count = len(conditions)
    if values.get("factors") and (
        combined(values["factors"]) != conditions
        or values.get("design") == "between-subjects"
    ):
        values.pop("factors")  # the conditions or who does them changed since
    asked = asked_of(values)
    if not asked:
        values.pop("secondFactor", None)
        values.pop("mainAnswer", None)
    if count == 1:
        values.update(design="within-subjects", counterbalanced=True)
        values.pop("groups", None)
        for name in ("design", "counterbalanced"):
            plan.suggested.pop(name, None)
    elif not plan.said("design"):
        if notes.get("spoils") == "yes":
            plan.suggest(
                "design",
                "between-subjects",
                "Whoever has done one already knows too much for the other.",
            )
        elif notes.get("spoils") == "no" or finish:
            plan.suggest(
                "design",
                "within-subjects",
                "Everyone is compared with themselves, so you need far fewer people.",
            )
    within = values.get("design") != "between-subjects"
    if count > 1 and plan.has("design") and within:
        plan.suggest(
            "counterbalanced", True, "Practice and tiredness then fall on all equally."
        )
    if plan.has("design") and named(plan):
        _number_tasks(plan)
    elif plan.has("design") and plan.has("tasks"):
        values["tasks"] = values["tasks"][: tasks_needed(plan)]
    measured = outcomes(values)
    if values.get("mainMeasure") not in measured:
        values.pop("mainMeasure", None)
        plan.suggested.pop("mainMeasure", None)
    if not finish:
        return
    related = count == 1 and values.get("relate")
    if (count > 1 or related) and len(measured) > 1 and not plan.has("mainMeasure"):
        plan.suggest(
            "mainMeasure",
            _closest(values, measured),
            "Each of the others is related to it."
            if related
            else "Your conclusion rests on it. The others add detail.",
        )
    if related:
        plan.suggest(
            "plannedParticipants",
            people_to_relate(max(1, len(measured) - 1)),
            f"Enough to notice a medium relation, rho {MEDIUM_RELATION}, four times "
            "in five.",
        )
    elif count == 1:
        plan.suggest(
            "plannedParticipants",
            _WATCHED,
            "A first round shows the most common problems. Fix them, then repeat.",
        )
    else:
        plan.suggest(
            "plannedParticipants",
            people_for(count, within, asked=asked),
            "Enough to notice a medium difference four times in five"
            + (
                " in how much the two groups change."
                if asked == "groups"
                else " in what one factor changes about the other."
                if asked == "interaction"
                else f" between {' and '.join(values['factors'][0])}."
                if values.get("secondFactor")
                else " in either of the two things you vary."
                if asked
                else " between any two of them."
                if count > 2
                else "."
            ),
        )
    _settle_time(plan)


def _closest(values: dict, measured: list[str]) -> str:
    """The measure closest to the question: a result it names, or else the first."""
    question = " ".join(values.get("researchQuestions") or []).casefold()
    named = (
        row["name"]
        for row in values.get("results") or []
        if any(
            word[:5] in question
            for word in re.findall(r"\w{4,}", row["name"].casefold())
        )
    )
    return next(named, measured[0])


def _work(tasks: list[dict], conditions: int, rounds: int | None) -> tuple[int, int]:
    """How many sessions one person has, and the longest that their tasks can take: a
    rotation can give someone the longest tasks."""
    within = conditions > 1
    sessions = conditions * (rounds or 1) if within else min(rounds or 12, len(tasks))
    longest = sorted((t.get("minutes") or 0 for t in tasks), reverse=True)[:sessions]
    work = sum(longest)
    if within and longest:
        work += longest[-1] * (sessions - len(longest))
    return sessions, work


def _settle_time(plan: Plan) -> None:
    """The visit's length from its parts, or suggested tasks that fit the visit."""
    values = plan.values
    tasks = values.get("tasks") or []
    sessions, work = _work(
        tasks, conditions_each(values), values.get("tasksPerCondition")
    )
    around = _WELCOME_MINUTES
    around += _ASKING_MINUTES * sessions if _asks(values) else 0
    if "gaze" in (values.get("recorders") or []):
        around += _CALIBRATION_MINUTES
    if plan.said("sessionMinutes"):
        room = max(1, values["sessionMinutes"] - around)
        for task in tasks if work > room and not named(plan) else ():
            if task.get("minutes"):
                task["minutes"] = max(1, task["minutes"] * room // work)
    elif work:
        total = max(15, math.ceil((work + around) / 5) * 5)
        plan.suggest(
            "sessionMinutes", total, "The tasks, the questions, and time to settle in."
        )
    else:
        plan.suggest("sessionMinutes", 45, "Usual for a study in one visit.")


def _in_vs_code(values: dict) -> bool:
    return any(
        entry["instrument"] in STUDYCODE_INSTRUMENTS
        for ident in values.get("measureIds") or []
        if (entry := catalog_entry(ident))
    )


def _asks(values: dict) -> bool:
    return bool(values.get("statements")) or any(
        any(f.startswith("survey_response.") for f in entry["fields"])
        for ident in values.get("measureIds") or []
        if (entry := catalog_entry(ident))
    )


# ----------------------------------------------------- what threatens the answer


@dataclass(frozen=True)
class Concern:
    text: str
    #: What the researcher would say to have it changed.
    fix: str = ""
    #: What makes it the same warning again, when its numbers may change.
    same: str = ""


#: "Reaction time (ms)", "Reaktionszeit", "temps de réaction".
_REACTION = re.compile(r"\bms\b|r[eé]a[ck][tc]", re.IGNORECASE)


def concerns(
    draft: dict, enough: dict[str, int] | None = None, *, fair: bool = False
) -> list[Concern]:
    """What stands between this plan and its answer, the most serious first. ``enough``
    is how many people each design needs by the researcher's own recruitment plan, which
    knows the difference they look for; without one it is a medium difference. ``fair``:
    nothing says that one condition gives the next one away."""
    people = draft.get("participants") or {}
    conditions = [str(name) for name in draft.get("conditions") or []]
    within = people.get("design") == "within-subjects"
    planned = people.get("planned") or 0
    minutes = (draft.get("session") or {}).get("durationMinutes") or 0
    recorders = (draft.get("instruments") or {}).get("recorders") or []
    count = len(conditions)
    measures = [row for row in draft.get("measures") or [] if isinstance(row, dict)]
    out: list[Concern] = []
    if any(
        row.get("instrument") == RESULTS and _REACTION.search(str(row.get("construct")))
        for row in measures
    ):
        out.append(
            Concern(
                "A recording isn’t exact enough for a reaction time. Measure it with "
                "an experiment program such as PsychoPy, running beside it, and enter "
                "its average after each session."
            )
        )
    each = count // (2 if people.get("secondFactor") else 1) if within else 1
    tasks = [task for task in draft.get("tasks") or [] if isinstance(task, dict)]
    work = _work(tasks, each, people.get("tasksPerCondition"))[1]
    if minutes and work > minutes:
        out.append(
            Concern(
                f"The tasks alone can take one person {work} minutes, and a visit has "
                f"{minutes}. Shorten them, or plan a longer visit."
            )
        )
    related = relates(draft)
    if related:
        out.append(
            Concern(
                "This study shows what goes together, not what causes it: something "
                "else that people differ in can explain both."
            )
        )
        out += _relations(planned, relation_count(draft))
    elif count == 1:
        out.append(
            Concern(
                "With nothing to compare, this study shows where people get stuck and "
                "how they rate it, not whether it is better than something else."
            )
        )
    if people.get("groups"):
        out.append(
            Concern(
                "The groups exist already, so whatever else they differ in could "
                "explain a difference. Note age and experience; don’t claim a cause."
            )
        )
    fixed = within and count > 1 and not people.get("counterbalanced")
    factors, asked = draft.get("factors"), asked_of(draft)
    if fixed and people.get("secondFactor"):
        (first, second), (x, y) = factors
        out.append(
            Concern(
                f"{second} always comes after {first}, so a better result there can be "
                f"practice. What {x} does compared with {y} shows only in how "
                "differently the two groups change"
                + (", so that is the main question." if asked == "groups" else ".")
            )
        )
    elif fixed:
        out.append(
            Concern(
                "Everyone meets the conditions in the same order, so a better second "
                "result can be practice, and a worse one tiredness. If the order has "
                "to stay, say so in the report. With more people, a group that skips "
                "what comes in between would tell them apart."
            )
        )
    for threat in validity_threats(draft):
        if threat.startswith("Every participant meets"):
            continue  # said above, for somebody who chose that order
        repeats = "repeat a task" in threat
        out.append(
            Concern(threat, "Give each condition a task of its own" if repeats else "")
        )
    if count > 1 and planned:
        needed = (enough or {}).get(str(people.get("design")))
        if needed is None or planned < needed:
            both = fair and not within and not people.get("groups")
            out += _sample(planned, count, within, asked, both)
        balanced = within and people.get("counterbalanced")
        if balanced and planned % orders(count):
            up = math.ceil(planned / orders(count)) * orders(count)
            out.append(
                Concern(
                    f"{planned} people can’t be shared equally among the "
                    + ("two groups and " if one_level_each(draft) else "")
                    + f"{orders(len(next(iter(arms(draft).values()))))} orders. "
                    f"Plan {up}, so each order gets as many.",
                    f"Plan {up} people",
                )
            )
    if asked not in ("", "groups", "interaction") and not (
        fixed and people.get("secondFactor")
    ):
        (a, b), (x, y) = factors
        out.append(
            Concern(
                f"Whether {a} and {b} differ more with {x} or with {y} is harder to "
                "show than that they differ at all: with the same people, it has to "
                "be about twice as large."
            )
        )
    main = next((m for m in measures if m.get("id") == draft.get("mainMeasure")), None)
    if len(measures) > 3 and not related:
        out.append(
            Concern(
                f"With {len(measures)} measures, one can differ by chance. "
                + (
                    f"Draw your conclusion from the main one, {measure_name(main)}."
                    if main
                    else "Decide now which one your conclusion rests on."
                )
                + " The others add detail."
            )
        )
    if without := draft.get("controlConditions"):
        chosen = {m.get("id") for m in measures}
        names = " and ".join(f"“{name}”" for name in without)
        if not chosen & {"E9", "E17", "S32"}:
            out.append(
                Concern(
                    f"People in {names} may use an AI anyway. Count the prompts in "
                    "every condition, so you see who did.",
                    "Also count the prompts to the AI",
                )
            )
        if "S46" in chosen:
            out.append(
                Concern(
                    f"In {names} there is no AI to trust. Ask about trust only in the "
                    "other conditions, and compare what people achieve."
                )
            )
    if minutes > 90 or ("gaze" in recorders and minutes > 60):
        out.append(
            Concern(
                f"{minutes} minutes is long"
                + (" for eye tracking" if "gaze" in recorders else "")
                + ". Plan a break"
                + (" and calibrate again after it." if "gaze" in recorders else ".")
            )
        )
    if "gaze" in recorders:
        # StudyGaze finds the parts of a web page itself; other areas are drawn.
        pages = any(m.get("id") in ("E15", "E16") for m in measures)
        out.append(
            Concern(
                "An eye tracker can be off by a degree or more. Keep the things you "
                "compare large and apart"
                + (
                    "."
                    if pages
                    else ", and draw the areas before the first participant."
                )
            )
        )
    return out


def what_people_show(plan: Plan) -> str:
    """What the planned number of people can show, once the comparison is known."""
    values = plan.values
    planned, count = (
        values.get("plannedParticipants"),
        len(values.get("conditions") or []),
    )
    if not (planned and count > 1 and values.get("design")):
        return ""
    within, asked = values["design"] != "between-subjects", asked_of(values)
    if few := _sample(planned, count, within, asked, False):
        return few[0].text
    needed = people_for(count, within, asked=asked)
    enough = "enough" if planned >= needed else "nearly enough"
    return f"A medium difference needs {needed} people, so {planned} are {enough}."


def _relations(planned: int, tested: int) -> list[Concern]:
    needed = people_to_relate(tested)
    if not planned or planned >= needed:
        return []
    seen = weakest_relation(planned, tested)
    shows = (
        f"reliably shows only relations of {seen:.2f} or stronger"
        if seen
        else "can’t show a relation reliably"
    )
    among = f", as one of {tested}," if tested > 1 else ","
    return [
        Concern(
            f"With {planned} people this study {shows}. A medium one, "
            f"{MEDIUM_RELATION:.2f}{among} needs {needed}."
        )
    ]


def _sample(
    planned: int, count: int, within: bool, asked: str, both: bool
) -> list[Concern]:
    smallest = noticeable(planned, count, within, asked)
    if smallest <= MEDIUM + 0.05:
        return []
    enough = people_for(count, within, asked=asked)
    shows = "can’t show a difference reliably"
    if smallest < math.inf:
        d = math.ceil(round(smallest * 10, 2)) / 10
        size = "very large" if d >= 1.2 else "large" if d >= 0.8 else "fairly large"
        shows = f"reliably shows only {size} differences (d = {d} or more)"
    other = (
        f", or {people_for(count, True)} if everyone does every condition"
        if both
        else ""
    )
    # Each more task makes a person's average in a condition steadier.
    more = "give everyone more tasks in each condition, " if within else ""
    return [
        Concern(
            f"With {planned} people this study {shows}. A medium one needs "
            f"{enough}{other}. If you can’t get more, {more}report it as a first look, "
            "or enter the difference you expect under Plan.",
            # No button for more people: they were asked how many they can get.
            "Let everyone do every condition" if both else "",
            shows.split(" (")[0],
        )
    ]
