"""The design conversation: one message in, one reply and the updated plan out.

A turn has three steps. The model notes what the message says
(:func:`design_dialogue.understand`). The rules decide what follows from it and what
comes next (:mod:`middleware.study_advice`): a question, a finished plan, or only an
answer. The model puts that into words (:func:`design_dialogue.say`). The plan lives in
:mod:`middleware.study_plan`, so the conversation can be long without losing anything.

Without a model, or when the provider cannot be reached, :class:`NoReply` says why and
nothing is kept; the form and the templates still work.
"""

from __future__ import annotations

import copy
import re

import yaml
from protocol.measure_catalog import catalog_entry
from sqlalchemy import select
from sqlalchemy.orm import Session

from middleware import (
    design_dialogue,
    designs,
    literature,
    study_advice,
    study_plan,
)
from middleware.db import ConversationTurn, DesignMoveRow, Study
from middleware.route_helpers import compile_study, draft_base_yaml, enough_people
from middleware.study_advice import TOPIC, Concern, Topic
from middleware.study_plan import Plan

_PAPERS = 5


NO_MODEL = "No language model is connected."
MODEL_SILENT = "The language model didn’t respond."
MODEL_UNUSABLE = "The language model’s answer couldn’t be read."
MODEL_REJECTED = "The language model’s provider doesn’t accept the key any more."
MODEL_BILLING = "The account at the language model’s provider has used up its budget."
MODEL_UNKNOWN = "The provider no longer offers this language model."
MODEL_LIMITED = (
    "The language model’s provider is getting too many requests. Wait a few seconds."
)
MODEL_SPENT = (
    "The language model’s provider answers no more requests from this key today. Go on "
    "tomorrow, or connect another model."
)
NO_WORDS = "There are no words in this message."


class NoReply(RuntimeError):
    """Why a message got no reply. Nothing of it is kept, so sending it again starts
    afresh."""

    def __init__(self, reason: str, status: int = 503):
        super().__init__(reason)
        self.status = status


def _turns(s: Session, study_id: str | None) -> list[dict]:
    """The stored conversation, oldest first, as :func:`study_plan.converse`
    reads it."""
    if study_id is None:
        return []
    return [
        {
            "role": row.role,
            "text": row.text,
            "source": row.source,
            "questions": row.questions or [],
        }
        for row in s.scalars(
            select(ConversationTurn)
            .where(
                ConversationTurn.study_id == study_id, ConversationTurn.redacted == 0
            )
            .order_by(ConversationTurn.seq)
        )
        # Older conversations also hold why there was no reply.
        if row.source != "unavailable"
    ]


def _moves(s: Session, study_id: str) -> list[dict]:
    return [
        {
            "moveId": row.id,
            "kind": row.kind,
            "target": row.target,
            "proposal": row.proposal,
            "patch": row.patch,
            "status": row.status,
        }
        for row in s.scalars(
            select(DesignMoveRow)
            .join(ConversationTurn, DesignMoveRow.turn_id == ConversationTurn.id)
            .where(DesignMoveRow.study_id == study_id)
            .order_by(ConversationTurn.seq, DesignMoveRow.seq)
        )
    ]


_LETTERS = re.compile(r"[^\W\d_]")


def _papers(s: Session, plan: Plan, study_id: str | None) -> list[dict]:
    """Published studies like this one, by the keywords the model noted for it."""
    query = str(plan.notes.get("search") or "")
    return literature.find(s, query, study_id=study_id, limit=_PAPERS)


def _forget_examples(s: Session, study_id: str, plan: Plan) -> None:
    """A template's example conditions or tasks are nobody's decision yet."""
    study = s.get(Study, study_id)
    seed = yaml.safe_load(study.seed_protocol or "null") if study is not None else None
    for name in designs.examples(plan.values, seed):
        plan.values.pop(name)


def _needs(plan: Plan) -> dict[str, str]:
    """What each part the assistant can fill in has to be."""
    tasks = study_advice.tasks_needed(plan)
    one = len(plan.values.get("conditions") or []) == 1
    return {
        "conditions": "what is compared",
        "title": "a short name",
        "researchQuestions": "their goal as a question that names what is compared and "
        "what is measured",
        "participantDescription": "who could take part",
        "measures": "what people differ in, and the main thing it may go with"
        if plan.values.get("relate")
        else "what shows the answer",
        "tasks": "1 task"
        if tasks == 1
        else f"{tasks} different things people typically do with it"
        if one
        else f"{tasks} tasks, one for each condition, because everyone does every "
        "condition and nobody should do the same task twice",
    }


def _open_parts(plan: Plan, before: Plan) -> dict[str, str]:
    """What the assistant has to fill in for a complete plan, and what each needs."""
    needs = _needs(plan)
    first = not plan.notes.get("drafted")
    names = {
        name
        for name in ("conditions", "title", "researchQuestions")
        if not plan.has(name)
    }
    if not plan.has("participantDescription"):
        names.add("participantDescription")
    if first and not plan.said("researchQuestions"):
        names.add("researchQuestions")
    if not plan.has("outcomes"):
        names.add("measures")
    elif not plan.has("measureIds") and plan.notes.get("notMeasured") and first:
        names.add("measures")
        needs["measures"] = "the closest thing that can be recorded"
    elif first and _only_results(plan):
        names.add("measures")
        needs["measures"] = (
            "a score that can be compared with other products (S9), if what people use "
            "is an app, a website or a tool; else no ids"
        )
    measured = study_plan.outcomes(plan.values)
    if first and len(measured) > 1 and not plan.said("mainMeasure"):
        names.add("mainMeasure")
        needs["mainMeasure"] = "one of " + "; ".join(
            name + (f" = {what}" if (what := _meaning(name, plan)) else "")
            for name in measured
        )
    if not first and any(
        plan.values.get(name) != before.values.get(name)
        for name in ("conditions", "measureIds", "statements")
    ):
        # Words of its own that name what has just changed.
        names |= {"title", "researchQuestions"} - {
            name for name in ("title", "researchQuestions") if plan.said(name)
        }
    tasks = plan.values.get("tasks") or []
    if len(tasks) < study_advice.tasks_needed(plan) and not study_advice.named(plan):
        names.add("tasks")
    return {name: need for name, need in needs.items() if name in names}


def _meaning(name: str, plan: Plan) -> str:
    """What a measure is, where its name in the plan doesn't say so."""
    if name == study_plan.STATEMENTS:
        return f"their answers to “{plan.values['statements'][0]}”"
    entry = catalog_entry(name)
    return entry["construct"] if entry else ""


def _only_results(plan: Plan) -> bool:
    """A study without a comparison that counts things and asks people nothing."""
    return len(plan.values.get("conditions") or []) == 1 and not (
        plan.has("measureIds") or plan.has("statements")
    )


def _wishes(plan: Plan, heard: dict) -> dict[str, str]:
    """Parts they want to be different without saying how: the assistant writes them
    anew, also where the old text was theirs."""
    change = heard.get("change")
    needs = _needs(plan)
    parts = {}
    for name, wish in (change if isinstance(change, dict) else {}).items():
        field = "measureIds" if name == "measures" else name
        if name not in needs or not plan.has(field) or not isinstance(wish, str):
            continue
        parts[name] = f"{needs[name]}. What they want: {wish[:400]}"
        plan.suggested.setdefault(field, "")
    return parts


def _given_up(plan: Plan, before: Plan, topic: Topic | None) -> dict[str, str]:
    """What to suggest when the researcher has no answer to the last question."""
    if topic is None:
        return {}
    if topic.name == "spoils":
        plan.notes.setdefault("spoils", "no")
        study_advice.settle(plan, finish=False)
    parts = _open_parts(plan, before)
    return {name: parts[name] for name in topic.fills if name in parts}


def _last_topic(turns: list[dict]) -> Topic | None:
    last = next((t for t in reversed(turns) if t["role"] == "platform"), None)
    asked = (last or {}).get("questions") or []
    return TOPIC.get(asked[-1].get("topic")) if asked else None


OUTSIDE = Topic(
    "outside",
    "whether a study with one person at a time at a computer would help them as a "
    "first step",
    "Would a study with one person at a time at a computer help as a first step?",
    ("Yes, plan that", "No, that wouldn’t help"),
)


def _turn(
    s: Session,
    text: str,
    *,
    seq: int,
    study_id: str | None,
    client,
    stream: bool,
):
    if client is None:
        raise NoReply(NO_MODEL)
    if not _LETTERS.search(text) and not re.search(r"\d", text):
        raise NoReply(NO_WORDS, 422)
    try:
        return (
            yield from _reply(
                s, text, seq=seq, study_id=study_id, client=client, stream=stream
            )
        )
    except design_dialogue.Unreachable as down:
        raise NoReply(
            {
                "rejected": MODEL_REJECTED,
                "billing": MODEL_BILLING,
                "limited": MODEL_LIMITED,
                "spent": MODEL_SPENT,
                "unknown": MODEL_UNKNOWN,
            }.get(down.reason, MODEL_SILENT)
        ) from down
    except design_dialogue.Unreadable as odd:
        raise NoReply(MODEL_UNUSABLE) from odd


def _reply(
    s: Session, text: str, *, seq: int, study_id: str | None, client, stream: bool
):
    moves = _moves(s, study_id) if study_id else []
    base_yaml = draft_base_yaml(s, study_id) if study_id else None
    turns = _turns(s, study_id)
    plan = study_plan.plan_state(moves, base_yaml)
    if study_id:
        _forget_examples(s, study_id, plan)
        study = s.get(Study, study_id)
        if study is not None and len(study.name or "") > 2:
            plan.values.setdefault("title", study.name)
    before = copy.deepcopy(plan)
    words = [turn["text"] for turn in turns if turn["role"] == "researcher"] + [text]

    # Listen.
    yield "stage", "reading"
    heard = design_dialogue.understand(client, text, plan, turns)
    design_dialogue.note(plan, heard)
    known = before.values.get("measureIds") or []
    design_dialogue.keep_to_subject(plan, known, words)
    notes = plan.notes
    papers = _papers(s, plan, study_id)
    if notes.get("search") != before.notes.get("search"):
        # What the library lacks is there for the next turn.
        literature.look_up(s, notes["search"])
    drafted = bool(notes.get("drafted")) or not plan.missing()
    asks = str(heard.get("asks") or "").strip()
    unsure = heard.get("unsure") is True

    # Decide what follows and what comes next.
    study_advice.settle(plan, finish=drafted)
    topic = None
    parts: dict[str, str] = {}
    outside = notes.get("outside")
    if outside:
        topic = OUTSIDE if "outside" not in notes.get("asked", []) else None
    else:
        parts = _wishes(plan, heard)
        if unsure and not drafted:
            parts |= _given_up(plan, before, _last_topic(turns))
        topic = None if drafted else study_advice.next_topic(plan)
    finishing = topic is None and not outside
    if finishing:
        parts = _open_parts(plan, before) | parts
    if parts:
        yield "stage", "planning"
        design_dialogue.suggest(client, plan, parts, papers, words)
        study_advice.settle(plan, finish=False)
        topic = None if finishing or outside else study_advice.next_topic(plan)
        finishing = topic is None and not outside
    if finishing:
        notes["drafted"] = True
        # Again, because what is compared decides how many tasks there have to be.
        if parts := _open_parts(plan, plan):
            design_dialogue.suggest(client, plan, parts, papers, words)
        study_advice.settle(plan, finish=True)
    if topic is not None:
        notes["asked"] = [*notes.get("asked", []), topic.name]

    # Check it.
    news = design_dialogue.changes(before.values, plan.values)
    move = {
        "moveId": f"t{seq}-m1",
        "kind": study_plan.PLAN_KIND,
        "target": "plan",
        # Empty when only the conversation's own notes changed.
        "proposal": ". ".join(f"{name}: {value}" for name, value in news.items()),
        "patch": plan.patch(study_id or "study"),
        "grounding": [],
        "status": "accepted",
    }
    problem, concern, fix = "", "", ""
    if finishing and study_id:
        built = compile_study(s, study_id, [*moves, move], base_yaml)
        problem = "; ".join(built.errors)
        # Only when it follows from something: nobody wants a new warning each time
        # they ask a question.
        if not problem and (news or unsure or not drafted):
            enough = enough_people(s, study_id)
            fair = notes.get("spoils") != "yes"
            found = study_advice.concerns(built.draft, enough, fair=fair)
            concern, fix = _advise(plan, found)
            move["patch"] = plan.patch(study_id)

    # Say it.
    yield "stage", "writing"
    unrecorded = _unrecorded(before, plan)
    do, limit = _instructions(
        finishing=finishing,
        first=finishing and not drafted,
        asks=asks,
        news=news,
        outside=str(outside or ""),
        topic=topic,
        problem=problem,
        concern=concern,
        unsure=unsure,
        done=heard.get("done") is True,
        chose=_chose(before, plan),
        unrecorded=unrecorded,
        belong=bool(notes.get("belong")) and not before.notes.get("belong"),
    )
    reply, question = yield from design_dialogue.say(
        client,
        text,
        plan,
        turns,
        papers,
        news=news,
        do=do,
        topic=topic,
        fix=fix,
        words=limit,
        stream=stream,
    )
    changed = plan.patch("") != before.patch("")
    papers = design_dialogue.cited(reply, papers)
    return {
        "text": reply,
        "moves": [move] if changed else [],
        "questions": [question] if question else [],
        "recommendations": papers,
        "retrievedRefs": sorted(paper["ref"] for paper in papers),
        "source": "llm",
    }


def _advise(plan: Plan, concerns: list[Concern]) -> tuple[str, str]:
    """The most serious thing not said yet, and the change that settles it."""
    told = plan.notes.get("told") or []
    for concern in concerns:
        same = concern.same or concern.text
        if same not in told:
            plan.notes["told"] = [*told, same][-12:]
            return concern.text, concern.fix
    return "", ""


def _chose(before: Plan, plan: Plan) -> bool:
    """Whether the assistant decided something in this turn. Their own goal, written as
    a question, is no decision."""
    return any(
        plan.values.get(name) != before.values.get(name)
        for name in plan.suggested
        if name != "researchQuestions"
    )


def _unrecorded(before: Plan, plan: Plan) -> str:
    missing = plan.notes.get("notMeasured") or []
    if missing == (before.notes.get("notMeasured") or []):
        return ""
    return ", ".join(missing)


def _instructions(
    *,
    finishing: bool,
    first: bool,
    asks: str,
    news: dict[str, str],
    outside: str,
    topic: Topic | None,
    problem: str,
    concern: str,
    unsure: bool,
    done: bool,
    chose: bool,
    unrecorded: str,
    belong: bool,
) -> tuple[str, int]:
    """What the reply has to do, and how long it may be."""
    do = []
    words = 60
    if finishing and not (first or news or problem or concern) and (unsure or done):
        return (
            "Nothing is left for them to decide. Say so in a sentence, and what comes "
            "next: Review protocol, then one try with a colleague before the first "
            "participant. Suggest nothing else."
        ), 50
    if asks:
        do.append(f"Answer their question first: {asks[:400]}")
        words = 110
    if belong:
        do.append(
            "Tell them that nobody can do both here, because each person already "
            "belongs to one of the groups, so the plan keeps them apart. That everyone "
            "sees or does the same things is right and changes nothing about it."
        )
        words = 110
    if outside and topic is None:
        do.append(
            "They know that StudyLoop can’t run this study, so don’t say it again. If "
            "they asked for nothing, wish them well in a sentence. Nothing is planned "
            "or ready in StudyLoop, so never say that it is."
        )
        return "\n".join(do), 80
    if outside:
        do.append(
            "Say plainly that StudyLoop can’t run the study as they describe it. "
            f"{design_dialogue.OUTSIDE[outside]}. Be useful about what they do want: "
            "give one piece of advice a methodologist would."
        )
        return "\n".join(do), 90
    if unrecorded:
        do.append(
            f"StudyLoop can’t record or take in this: {unrecorded}. Say so, and say "
            "how they can note it themselves, outside StudyLoop, during the session."
        )
        words += 20
    if first:
        do.append(
            "The plan is complete now and they see it beside the chat. Explain how the "
            "study works as you would to a colleague, in two or three sentences: who "
            "does what, and which result answers the question. Then name the one or "
            "two things you chose for them that they should check, and why you did."
        )
        words = 130
    elif finishing and news:
        do.append(
            "Say what changed in the plan, and what else changed because of it. Don’t "
            "describe the rest, and never say that something changed which isn’t in "
            "changed_now."
        )
    elif finishing and not asks:
        do.append(
            "Nothing in the plan changed. If they say in other words what the plan "
            "already means, tell them that this is exactly how it works and they can "
            "describe it that way. If they wanted something else, say what stands in "
            "its way, and that Edit details lets them change every part themselves. "
            "Else reply in a sentence: the plan stands, Review protocol is next."
        )
    elif news and not finishing:
        if chose:
            do.append(
                "Say what you chose in changed_now and why, in a sentence, as you "
                "would across a table. Leave out what they said themselves."
            )
        elif topic is not None and not asks:
            do.append(
                "Don’t comment on their answer. In one short sentence, say why you ask "
                f"what comes next, for this study: {topic.why}."
            )
        if unsure:
            do.append(
                "They had no answer, so say what you suggest instead and why. They can "
                "change it."
            )
            words = 90
    if problem:
        do.append(
            f"The plan can’t be used yet: {problem} Say what has to change, and "
            "suggest how."
        )
    elif concern:
        do.append(f"Tell them this in your own words, once: {concern}")
        words += 30
    if first and not problem:
        do.append(
            "End by saying that they can change anything here, or choose Review "
            "protocol to check it all."
        )
    if not do:
        do.append("Reply in a few words, or write nothing here.")
    return "\n".join(do), words


def respond_streaming(
    s: Session,
    text: str,
    *,
    seq: int,
    study_id: str | None = None,
    client=None,
):
    """Yield ``("stage", name)`` as the turn moves on and ``("token", text)`` as the
    model writes the reply; return the whole turn."""
    return _turn(
        s,
        text,
        seq=seq,
        study_id=study_id,
        client=client,
        stream=True,
    )


def respond(
    s: Session,
    text: str,
    *,
    seq: int,
    study_id: str | None = None,
    client=None,
) -> dict:
    """The same turn, in one piece."""
    turn = _turn(
        s,
        text,
        seq=seq,
        study_id=study_id,
        client=client,
        stream=False,
    )
    while True:
        try:
            next(turn)
        except StopIteration as done:
            return done.value
