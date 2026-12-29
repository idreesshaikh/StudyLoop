"""The design part of a methods draft: what was compared, who did what in which order, and what they were asked."""

from collections import Counter

from .ai_methods import _count, _dates, _list
from .questionnaires import language, questions

ASKED = {
    "raw-nasa-tlx": "the Raw NASA-TLX (Hart and Staveland, 1988; the unweighted mean of its six scales)",
    "sus": "the System Usability Scale (Brooke, 1996)",
}


def plan_of(study: dict) -> dict:
    """A plan that says how the orders were made: StudyGaze's own, or a StudyLoop protocol since version 7. Older ones
    took turns in another way."""
    plan = study.get("plan")
    if not isinstance(plan, dict):
        return {}
    known = plan.get("local") is True or (plan.get("participants") and plan.get("protocolVersion") == 7)
    return plan if known else {}


def _own_table(plan: dict) -> bool:
    """Whether the researcher made the schedule. A StudyLoop study's table only lists the conditions StudyLoop gave."""
    return bool(plan.get("local") and (plan.get("participants") or {}).get("table"))


def _order(plan: dict, within: bool) -> str:
    several = len(plan["tasks"]) > 1
    design = plan.get("participants") or {}
    if _own_table(plan):
        return (
            "Who did what, and in which order, was set in a table before the study. "
            "[Researcher: say how the table was made, for example drawn at random in blocks.]"
        )
    if not design.get("counterbalanced"):
        return "Everyone had the same order." if within or several else ""
    if within:
        tasks = " The tasks took turns across the conditions in the same way." if several else ""
        return f"The order of the conditions was balanced across participants with a Williams design.{tasks}"
    return "The order of the tasks was balanced across participants with a Williams design." if several else ""


def _who(plan: dict) -> str:
    """Who worked in which of the conditions, and how they came to theirs."""
    design = plan.get("participants") or {}
    within, table, arms = design.get("design") == "within-subjects", _own_table(plan), design.get("arms")
    if within and not arms:
        return f"{'Participants worked in several' if table else 'Every participant worked in all'} of them (within-subjects)."
    apart = "[Researcher: say how the groups were told apart, for example by years of experience.]"
    size = len(arms or plan["conditions"])
    drawn = (
        "drawn at random by StudyLoop" if plan.get("linked") else f"assigned at random in blocks of {size} participants"
    )
    if arms:
        theirs = "; ".join(_list(own) for own in arms)
        how = f"They belonged to their group already. {apart}" if design.get("groups") else f"The groups were {drawn}."
        return f"Every participant worked in all conditions of one of {size} groups ({theirs}). {how}"
    if design.get("groups"):
        return (
            f"Participants belonged to these groups already and were not assigned to them (between-subjects). {apart}"
        )
    return f"Each participant worked in one of them (between-subjects){'' if table else f', {drawn}'}."


def _single(plan: dict, within: bool) -> bool:
    """Whether everyone comes for one session."""
    design = plan.get("participants") or {}
    return not (within or design.get("table")) and (design.get("tasksPerCondition") or 1) == 1


def _named(survey: dict, tasks: list[dict]) -> str:
    """A questionnaire as the draft names it: a known one by its paper, any other by its title, length and answers."""
    limits = []
    if survey.get("conditions"):
        limits.append(f"only in {_list(survey['conditions'])}")
    if survey.get("tasks"):
        titles = [f"“{task['title']}”" for task in tasks if task["id"] in survey["tasks"]]
        limits.append(f"only with {_list(titles)}")
    if survey.get("timing") == "during-task":
        minutes = survey.get("minutes")
        limits.append(f"{_count(minutes, 'minute')} after the start" if minutes else "when the researcher opened it")
    if survey["id"] in ASKED:
        return ASKED[survey["id"]] + (f" ({'; '.join(limits)})" if limits else "")
    asked = list(questions(survey).values())
    said = [_count(len(asked), "question")]
    scales = [question.get("scale") for question in asked]
    if (scale := scales[0]) and all(one == scale for one in scales):
        low, high = scale["lowLabel"], scale["highLabel"]
        two = scale["max"] - scale["min"] == 1
        said.append(
            f"answered with “{low}” or “{high}”"
            if two
            else f"answered from {scale['min']} ({low}) to {scale['max']} ({high})"
        )
    return f"“{survey['title']}” ({'; '.join([*said, *limits, *filter(None, [survey.get('source')])])})"


def _people(sessions: list[dict], what: str) -> Counter:
    """How many participants each language or each place had."""
    said = {session["participant"]: session["study"].get(what) for session in sessions}
    return Counter(filter(None, said.values()))


def _shares(people: Counter, name=str) -> str:
    return _list([f"{name(value)} ({_count(many, 'participant')})" for value, many in people.most_common()])


def _surveys(surveys: list[dict], tasks: list[dict], sessions: list[dict], single: bool) -> list[str]:
    """Which questionnaires were asked when, and in which languages."""
    text = []
    first, last = ("the session",) * 2 if single else ("the first session", "the last session")
    for timings, when, how in (
        (("before-study",), f"Before {first}", ""),
        (("pre-task",), f"Before {'the' if single else 'each'} session", ""),
        (("each-picture",), "After each picture", " by pressing a key"),
        (("during-task",), f"During {'the' if single else 'each'} session", ""),
        (("post-task", None), f"After {'the' if single else 'each'} session", ""),
        (("after-study",), f"After {last}", ""),
    ):
        if named := [_named(survey, tasks) for survey in surveys if survey.get("timing") in timings]:
            text.append(f"{when}, participants answered {_list(named)}{how}.")
    spoken = _people(sessions, "language")
    if len(spoken) > 1:
        text.append(f"The questionnaires were asked in {_shares(spoken, language)}.")
    elif spoken and not (set(spoken) <= {"en"}):
        text.append(f"The questionnaires were asked in {language(*spoken)}.")
    if own := [f"“{survey['title']}”" for survey in surveys if survey["id"] not in ASKED and not survey.get("source")]:
        comes, was = ("comes", "it was") if len(own) == 1 else ("come", "they were")
        translated = f", and how {was} translated" if len(spoken) > 1 else ""
        text.append(f"[Researcher: say where {_list(own)} {comes} from{translated}.]")
    return text


def section(sessions: list[dict], notes=(), now: dict | None = None) -> list[str]:
    """Markdown lines, or none for sessions without a plan. The notes say which sessions the researcher excluded.
    ``now`` is the study's setup today: what was corrected in it after the last session holds for the draft too."""
    planned = sorted((s for s in sessions if plan_of(s["study"])), key=lambda s: s["start"])
    if not planned:
        return []
    plans = [plan_of(s["study"]) for s in planned]
    now = plan_of({"plan": now})
    if (
        now
        and now.get("studyId") == plans[-1].get("studyId")
        and {s["condition"] for s in planned} <= set(now["conditions"])
    ):
        plans.append(now)
    plan = plans[-1]
    names, tasks = plan["conditions"], [task["title"] for task in plan["tasks"]]
    participants = plan.get("participants") or {}
    within = participants.get("design") == "within-subjects"
    text = []
    if len(names) > 1:
        kind = "group" if participants.get("groups") and not within else "condition"
        text.append(f"The study compared {_count(len(names), kind)}: {_list(names)}. {_who(plan)}")
    if tasks:
        # A task without a name of its own is called by the start of its description, which says too little here.
        cut = any(task.endswith("…") for task in tasks)
        said = ". [Researcher: say what participants did.]" if cut else f": {_list(tasks)}."
        text.append(f"There {'was one task' if len(tasks) == 1 else f'were {len(tasks)} tasks'}{said}")
    text.append(_order(plan, within and len(names) > 1))
    people = len({s["participant"] for s in planned})
    each = ", ".join(f"{name} {sum(s['condition'] == name for s in planned)}" for name in names)
    done = f"{_count(people, 'participant')} completed {_count(len(planned), 'session')}"
    text.append(f"{done}{f' ({each})' if len(names) > 1 else ''} {_dates(planned)}.")
    if len(places := _people(planned, "place")) > 1:
        text.append(f"They took place in {_shares(places)}.")
    elif places:
        text.append(f"They took place in {next(iter(places))}.")
    excluded = [note.replace(": excluded, ", " (") + ")" for note in notes if ": excluded, " in note]
    if excluded:
        text.append(
            f"{_count(len(excluded), 'more session')} {'was' if len(excluded) == 1 else 'were'} excluded: {_list(excluded)}."
        )
    surveys = {survey["id"]: survey for survey in plan.get("surveys") or []}
    asked = [survey for survey in surveys.values() if not survey.get("answeredBy")]
    text += _surveys(asked, plan["tasks"], planned, _single(plan, within))
    if entered := surveys.get("results"):
        names = [f"“{item['text']}”" for item in entered["items"]]
        text.append(
            f"For each session, the researcher entered {_list(names)}. "
            "[Researcher: say how this was counted or judged, by whom, and whether "
            "they knew the condition.]"
        )
    if len({plan.get("sha256") for plan in plans}) > 1:
        text.append("[Researcher: the study's setup changed after the first session. Say what changed, and when.]")
    return ["## Design", "", " ".join(filter(None, text)), ""]
