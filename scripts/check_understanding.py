#!/usr/bin/env python3
"""How well a model notes what a researcher says: 43 messages, each with what a careful
person would write down, and what they would leave out because nobody said it.

    uv run --no-sync --env-file .env.local python scripts/check_understanding.py MODEL …

Makes 43 requests a model. The messages are made up. A score says how reliably a
model fills in the plan, not how good its studies are.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from middleware.design_dialogue import Plan

from middleware import assistant, design_dialogue

_PEOPLE = "Who could take part, how many, and how long could each stay?"
_TWO = {"goal": "Is the new site faster to use?", "conditions": ["New", "Old"]}


def _has(*words):
    """A list or text in which each word stands somewhere."""
    return lambda value: all(
        re.search(word, str(value), re.IGNORECASE) for word in words
    )


def _names(count, *words):
    return lambda value: (
        isinstance(value, list) and len(value) == count and _has(*words)(value)
    )


def _includes(*ids):
    return lambda value: isinstance(value, list) and all(i in value for i in ids)


def _is(expected):
    return lambda value: value == expected


#: (message, the plan so far, the last question, what to note, what nobody said)
CASES = [
    (
        "Do people find a book faster on our new library website than on the old one?",
        {},
        "",
        {"goal": _has("faster"), "conditions": _names(2, "new", "old")},
        ["people", "minutes", "who", "unsure", "outside"],
    ),
    (
        "I want to find out whether dark mode makes long texts harder to read than "
        "light mode. My participants are students, I can get about 30.",
        {},
        "",
        {
            "goal": bool,
            "conditions": _names(2, "dark", "light"),
            "who": _has("student"),
            "people": _is(30),
            "spoils": _is("no"),
        },
        ["minutes", "outside"],
    ),
    (
        "Wir haben zwei Versionen einer Lern-App und möchten wissen, mit welcher "
        "Kinder besser lernen.",
        {},
        "",
        {
            "goal": _has("app"),
            "conditions": lambda v: isinstance(v, list) and len(v) == 2,
            "who": _has("kinder"),
        },
        ["people", "minutes"],
    ),
    (
        "does copilot make people write better unit tests?",
        {},
        "",
        {
            "goal": _has("copilot"),
            "conditions": _names(2, "copilot"),
            "spoils": _is("no"),
        },
        ["people", "minutes", "outside"],
    ),
    (
        "Compare tabs and spaces for code readability with students.",
        {},
        "",
        {
            "conditions": _names(2, "tab", "space"),
            "who": _has("student"),
            "spoils": _is("no"),
        },
        ["comparison", "people", "minutes"],
    ),
    (
        "hi, can you help me with a study?",
        {},
        "",
        {},
        ["goal", "conditions", "people", "measures", "outside"],
    ),
    (
        "Do paintings with a label get looked at longer? we have a tobii",
        {},
        "",
        {
            "goal": _has("label"),
            "conditions": lambda v: isinstance(v, list) and len(v) == 2,
            "record": _has("gaze"),
        },
        ["people", "minutes"],
    ),
    (
        "I want to know how expert and novice programmers read code differently",
        {},
        "",
        {
            "goal": _has("expert"),
            "conditions": _names(2, "expert", "novice"),
            "comparison": _is("existing groups"),
        },
        ["people", "minutes"],
    ),
    (
        "We'd like to compare three menu designs: a list, a grid and a search box.",
        {},
        "",
        {"conditions": _names(3, "list", "grid", "search")},
        ["people", "minutes"],
    ),
    (
        "Just want to see where people get stuck in our checkout, nothing to compare.",
        {},
        "",
        {"goal": _has("checkout"), "comparison": _is("nothing")},
        ["people", "minutes", "outside"],
    ),
    (
        "I plan to interview nurses about how they feel about AI.",
        {},
        "",
        {"outside": _is("interviews")},
        ["people", "minutes"],
    ),
    (
        "Time to find a product. We can get about 24 customers, 45 minutes each.",
        _TWO,
        _PEOPLE,
        {
            "measures": _includes("E14"),
            "tasks": _has("product"),
            "people": _is(24),
            "minutes": _is(45),
            "who": _has("customer"),
        },
        ["outside", "conditions"],
    ),
    (
        "around 16 of my classmates, maybe half an hour",
        _TWO,
        _PEOPLE,
        {"people": _is(16), "minutes": _is(30), "who": _has("classmate")},
        ["conditions", "measures", "unsure"],
    ),
    (
        "I have no idea, what would you do?",
        _TWO,
        "What result would convince you that one is better?",
        {"unsure": _is(True)},
        ["measures", "conditions", "people"],
    ),
    (
        "actually make that 40 people, not 24",
        {**_TWO, "people": 24},
        "Which task would they do?",
        {"people": _is(40)},
        ["conditions", "minutes", "goal"],
    ),
    (
        "We dropped the old one. It's the new one against the competitor's site now.",
        _TWO,
        "",
        {"conditions": _names(2, "new", "competitor")},
        ["people", "startOver"],
    ),
    (
        "how fast they are and how much work it felt like",
        _TWO,
        "What would you measure?",
        {"measures": _includes("E14")},
        ["people", "conditions", "tasks"],
    ),
    (
        "I also want to ask them how much they trust it",
        {**_TWO, "measures": ["E14"]},
        "",
        {"questions": _has("trust")},
        ["people", "conditions"],
    ),
    (
        "I'll count how many of the five questions they get right",
        _TWO,
        "What would you measure?",
        {"results": _has("5")},
        ["people", "conditions"],
    ),
    (
        "is it a problem that they all know the old one already?",
        {**_TWO, "comparison": "same people"},
        "",
        {"asks": bool},
        ["people", "startOver"],
    ),
    (
        "everyone should use both of them",
        _TWO,
        "Should each person use both, or only one?",
        {"comparison": _is("same people")},
        ["people", "measures"],
    ),
    (
        "Do developers check code differently when they know that an AI wrote it?",
        {},
        "",
        {
            "conditions": lambda v: isinstance(v, list) and len(v) == 2,
            "spoils": _is("yes"),
        },
        ["people", "minutes"],
    ),
    (
        "Do people rate paintings lower when the label says an AI made them?",
        {},
        "",
        {"spoils": _is("no")},
        ["people", "minutes"],
    ),
    (
        "Do people find paintings more beautiful when a human made them than when an "
        "AI did? Eye tracking would be a nice bonus.",
        {},
        "",
        {"questions": _has("beautiful"), "record": _has("gaze")},
        ["people", "minutes"],
    ),
    (
        "Two of us rate afterwards how secure each solution is, from 0 to 10.",
        {"goal": "Is code less secure with an AI?", "conditions": ["AI", "No AI"]},
        "What would you measure?",
        {"results": _has("secur")},
        ["notMeasured", "questions"],
    ),
    (
        "There are two pieces of code, 20 minutes each, and we can write a few "
        "questions that test whether people understood them.",
        {"goal": "Is code understood better with an AI?", "conditions": ["AI", "Web"]},
        "What will people do?",
        {"tasks": bool, "results": bool},
        ["notMeasured", "questions"],
    ),
    (
        "We only have two pieces of code, not four, 20 minutes each.",
        {"goal": "Is code read faster with an AI?", "conditions": ["AI", "Web"]}
        | {"comparison": "same people", "tasksEach": 2},
        "What will people do?",
        {"tasks": bool, "tasksEach": _is(1)},
        ["people", "minutes"],
    ),
    (
        "Maybe we should use different tasks for each condition, so that they don't "
        "learn the answers?",
        _TWO,
        "Could one person use both without the first spoiling the second?",
        {},
        ["comparison", "people", "minutes"],
    ),
    (
        "They read an explanation of recursion, with or without an animation, and then "
        "take a test. Nobody can read it twice as if it was new.",
        {},
        "",
        {
            "conditions": lambda v: isinstance(v, list) and len(v) == 2,
            "comparison": _is("separate groups"),
            "results": bool,
        },
        ["people", "minutes"],
    ),
    (
        "I can get 60 first-year students. The explanation takes 15 minutes, then "
        "there is a test of 10 minutes, and its score is what counts.",
        {
            "goal": "Do students understand recursion better with an animation?",
            "conditions": ["Animation", "Text"],
        },
        _PEOPLE,
        {"people": _is(60), "results": _has("score|test")},
        ["measures", "outside"],
    ),
    (
        "Bilder von Cockpits am Bildschirm. Wichtig ist die Reaktionszeit.",
        {
            "goal": "Werden rote Symbole schneller erkannt?",
            "conditions": ["Rot", "Gelb"],
        },
        "Was machen die Teilnehmer?",
        {"tasks": _has("cockpit"), "results": _has("reaktion")},
        ["measures", "people", "minutes"],
    ),
    (
        "They write unit tests in VS Code. We have two Python modules of similar size.",
        {"goal": "Does Copilot make people faster?", "conditions": ["Copilot", "None"]},
        "What will people do?",
        {"tasks": lambda v: isinstance(v, list) and len(v) == 2},
        ["tasksEach", "people", "minutes"],
    ),
    (
        "Let everyone do every condition",
        {**_TWO, "comparison": "separate groups"},
        "",
        {"comparison": _is("same people")},
        ["people", "minutes", "tasks"],
    ),
    (
        "Find opening hours, renew a book and find an article. On both sites, please.",
        _TWO,
        "What will people do?",
        {"tasks": _has("opening", "renew", "article")},
        ["people", "minutes", "measures"],
    ),
    (
        "A summary of a text sounds good. I can just use my computer in my room.",
        {**_TWO, "people": 25, "minutes": 30},
        "What will people do?",
        {"tasks": _names(1, "summar")},
        ["outside"],
    ),
    (
        "They see both kinds, and we swap the labels for half of the 50 students.",
        {"goal": "Does a label change ratings?", "conditions": ["Human", "AI"]},
        "What will people do?",
        {"comparison": _is("same people"), "people": _is(50)},
        ["outside"],
    ),
    (
        "40 pictures in total, half labelled human and half AI. We must swap these "
        "labels for half of the participants to control for bias.",
        {"goal": "Does a label change ratings?", "conditions": ["Human", "AI"]},
        _PEOPLE,
        {"comparison": _is("same people")},
        ["people", "outside"],
    ),
    (
        "They rate 40 paintings, half with each label, from 1 to 7.",
        {"goal": "Does a label change ratings?", "conditions": ["Human", "AI"]},
        "What will people do?",
        {"tasks": lambda value: "20" in str(value) and "40" not in str(value)},
        ["people", "outside"],
    ),
    (
        "I don't have a lab, so maybe I observe them one by one at a desk in my room?",
        {**_TWO, "people": 25, "outside": "everyday life"},
        "Would a study with one person at a time at a computer help as a first step?",
        {"fits": _is(True)},
        ["outside"],
    ),
    (
        "No, the point is what they do at home all week.",
        {**_TWO, "people": 25, "outside": "everyday life"},
        "Would a study with one person at a time at a computer help as a first step?",
        {"fits": _is(False)},
        ["minutes", "tasks"],
    ),
    (
        "looks good, let's go with that",
        {**_TWO, "people": 24, "minutes": 45, "measures": ["E14"]},
        "Shall I leave it like this?",
        {"done": _is(True)},
        ["conditions", "people", "measures"],
    ),
    (
        "enough questions, just give me a draft",
        _TWO,
        _PEOPLE,
        {"handOver": _is(True)},
        ["people", "conditions"],
    ),
    (
        "Forget that. I'd rather study how people read news on their phone.",
        _TWO,
        "",
        {"startOver": _is(True), "goal": _has("news")},
        ["people", "minutes"],
    ),
]


def _ask(client, case) -> tuple[list[str], float]:
    message, before, question, expected, unsaid = case
    plan = Plan()
    design_dialogue.note(plan, before)
    turns = []
    if question:
        asked = [{"topic": "", "ask": question, "options": []}]
        turns = [{"role": "platform", "text": "Good.", "questions": asked}]
    started = time.monotonic()
    try:
        heard = design_dialogue.understand(client, message, plan, turns)
    except (design_dialogue.Unreachable, design_dialogue.Unreadable) as problem:
        return [f"{type(problem).__name__}: {problem}"], time.monotonic() - started
    wrong = [
        f"{key}: {heard.get(key)!r}"
        for key, ok in expected.items()
        if not (key in heard and ok(heard[key]))
    ]
    wrong += [
        f"{key} made up: {heard[key]!r}"
        for key in unsaid
        if heard.get(key) and heard[key] != before.get(key)
    ]
    return wrong, time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+")
    parser.add_argument("--at-once", type=int, default=2)
    parser.add_argument("--quiet", action="store_true", help="only the scores")
    args = parser.parse_args()
    client = assistant.make_client()
    if client is None:
        parser.error("no model is connected: set LLM_API_KEY or LLM_BASE_URL")
    for model in args.models:
        client.model = model
        with ThreadPoolExecutor(args.at_once) as pool:
            results = list(pool.map(lambda case: _ask(client, case), CASES))
        right = sum(not wrong for wrong, _ in results)
        seconds = sorted(took for _, took in results)[len(results) // 2]
        print(f"{model}: {right} of {len(CASES)} noted right, {seconds:.1f} s each")
        if not args.quiet:
            for (message, *_), (wrong, _) in zip(CASES, results, strict=True):
                if wrong:
                    print(f"  {message[:70]}\n      " + "; ".join(wrong)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
