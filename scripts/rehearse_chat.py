"""Rehearse the design conversation with simulated researchers.

Each researcher in ``rehearsals/chat/researchers.json`` has an opening message, facts
they only tell when asked, a way of talking, and the study a methodologist would expect
at the end. A model plays them against a running server, answering questions and
reading the plan as a person would. The script then checks the plan they ended with, and
a second reading of the transcript lists what was asked twice, ignored or made up.

    uv run --no-sync --env-file .env.local python scripts/rehearse_chat.py \\
        --base http://127.0.0.1:8123 --out .research-artifacts/chat/before

With ``--people scripts/rehearsals/chat/published.json`` they bring the question and the
practical limits of ten published human-AI studies, and the plan is compared with what
the authors did. A difference is a reason to look, not always a mistake.

Simulated people are a regression check, never evidence about researchers.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from middleware import assistant, design_dialogue

PEOPLE = Path(__file__).parent / "rehearsals" / "chat" / "researchers.json"
MEASURE_WORDS = {
    "time": ("time", "speed", "duration of the task"),
    "felt": ("usab", "ease", "frustrat", "workload", "statement"),
    "fixation": ("fixation", "gaze"),
    "own": ("statement", "own", "trust", "beaut"),
    "understand": ("understand", "comprehen"),
    "workload": ("tlx", "workload"),
    "quiz": ("quiz", "score", "correct", "test", "understand"),
    "security": ("secur",),
}

PLAY = """You play a researcher who plans a study with an assistant in a web tool. Stay
in character, and never help the assistant beyond what this person would say.

WHO YOU ARE ({field})
Way of talking: {style}
What you know (tell a fact only when it is asked for or clearly matters now; never list
everything unless your way of talking says so):
{facts}
If you are asked something that is not among these facts, answer as such a person would:
decide simply, or say you don't know.

HOW IT WORKS
The assistant replies with text and sometimes one question. The plan so far is shown
beside the chat; "suggested" marks what the assistant chose for you. Read it as this
person would. When it is complete and you can live with it, you are done, and also when
the assistant says that nothing is left to decide. When something in it contradicts your
facts, say so. When you see that this tool can't do your study, you are done too. Give
up when a person would.

Answer with one JSON object:
{{"message": what you type next or "", "mood": 1 (annoyed) to 5 (pleased),
"state": "going", "done" or "gave up"}}"""

READ = """You are a methodologist reading a conversation between a researcher and a
study-design assistant. Judge only what is there. The researcher's hidden facts:
{facts}

Answer with one JSON object:
{{"asked_again": [questions of the assistant whose answer the researcher had already
given, quoted],
"ignored": [facts or corrections the researcher stated and the assistant ignored or
contradicted],
"made_up": [claims the assistant made about literature or the researcher that have no
basis in the conversation. The numbers of people a study needs, and how large a
difference it can show, are computed and right],
"taught": [one line for each time the assistant's reason or warning would have saved
this person from a real mistake],
"missed": [serious problems of the final plan that the assistant never mentioned],
"design_fits": true or false, "human": 1 to 5 (5: like a good colleague with a plan for
the conversation; 1: like a form or a loop), "useful": 1 to 5, "why": two sentences}}"""


def call(base: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        base + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=240) as res:
        return json.loads(res.read())


def think(model: str, system: str, user: str) -> dict:
    client = assistant.make_client()
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 2500,
        "temperature": 0.3,
    }
    for attempt in range(6):
        try:
            res = client.post(client.base_url, body, client.headers)
            content = res["choices"][0]["message"]["content"]
            return json.loads(assistant.answer_text(content))
        except (ValueError, KeyError, urllib.error.URLError, TimeoutError) as exc:
            if attempt == 5:
                raise
            print(f"  waiting for the simulator: {exc}", file=sys.stderr)
            time.sleep(3 * 2**attempt)
    raise AssertionError("unreachable")


def shown(reply: dict) -> str:
    lines = [reply["text"]]
    for question in reply.get("questions") or []:
        options = " | ".join(question.get("options") or [])
        lines.append(
            (f"QUESTION: {question['ask']}" if question["ask"] else "BUTTONS:")
            + (f" [{options}]" if options else "")
        )
    return "\n".join(line for line in lines if line)


def outline(compiled: dict, chosen: set[str]) -> str:
    """The plan as the page shows it; ``chosen`` are the parts the assistant chose."""
    plan = compiled.get("protocol") or {}
    people, visit = plan.get("participants") or {}, plan.get("session") or {}
    conditions = list(map(str, plan.get("conditions") or []))
    several = len(conditions) != 1
    own = [
        item["text"]
        for survey in (plan.get("instruments") or {}).get("surveys") or []
        if isinstance(survey, dict) and survey.get("id") == "statements"
        for item in survey.get("items") or []
    ]
    fields = {
        "Question": "researchQuestions",
        "Compared": "conditions",
        "Design": "design",
        "Who": "participantDescription",
        "People": "plannedParticipants",
        "Tasks": "tasks",
        "Measured": "measureIds",
        "Minutes per person": "sessionMinutes",
    }
    rows = {
        "Question": "; ".join(q["text"] for q in plan.get("researchQuestions") or []),
        "Compared" if several else "People use": "; ".join(conditions),
        "Design": people.get("design") if several else "",
        "Order": (
            "the same for everyone"
            if people.get("counterbalanced") is False
            else "balanced, half start with the other one"
        )
        if several and people.get("design") == "within-subjects"
        else "",
        "Who": people.get("description"),
        "People": people.get("planned"),
        "Tasks": "; ".join(t.get("description", "") for t in plan.get("tasks") or []),
        "Measured": "; ".join(
            [
                str(m.get("construct") if isinstance(m, dict) else m)
                for m in plan.get("measures") or []
                if not (own and isinstance(m, dict) and m.get("id") == "statements")
            ]
            + own
        ),
        "Minutes per person": visit.get("durationMinutes"),
    }
    lines = [
        f"{name}{' (suggested)' if fields.get(name) in chosen else ''}: {value}"
        for name, value in rows.items()
        if value
    ]
    lines.append("Complete" if compiled.get("valid") else "Not complete yet")
    return "\n".join(lines)


def rehearse(person: dict, args) -> dict:
    study = call(args.base, "/studies", {"name": f"Rehearsal {person['id']}"})["id"]
    at = f"/studies/{study}/conversation"
    play = PLAY.format(
        field=person["field"],
        style=person["style"],
        facts="\n".join(f"- {fact}" for fact in person["facts"]),
    )
    log, asked, waits, moods = [], [], [], []
    chosen: set[str] = set()
    fits = person["expect"]["supported"]
    message, state = person["opening"], "going"
    compiled: dict = {}
    while state == "going" and len(waits) < args.limit:
        log.append(("RESEARCHER", message))
        started = time.monotonic()
        reply = call(args.base, f"{at}/turns", {"text": message})
        waits.append(time.monotonic() - started)
        for move in reply.get("moves") or []:
            if (move.get("patch") or {}).get("part") == "plan":
                chosen = {row["field"] for row in move["patch"].get("suggested") or []}
        asked += [q["ask"] for q in reply.get("questions") or []]
        log.append(("ASSISTANT", shown(reply)))
        compiled = call(args.base, f"{at}/compile", {})
        talk = "\n\n".join(f"{who}: {text}" for who, text in log)
        act = think(
            args.simulator,
            play,
            f"THE CONVERSATION SO FAR\n{talk}\n\nTHE PLAN BESIDE THE CHAT\n"
            f"{outline(compiled, chosen)}\n\nWhat do you do now?",
        )
        moods.append(int(act.get("mood") or 3))
        state = act.get("state") or "going"
        message = str(act.get("message") or "").strip() or "ok"
        if state == "done" and fits and not compiled["valid"]:
            state = "going"
    talk = "\n\n".join(f"{who}: {text}" for who, text in log)
    plan = compiled.get("protocol") or {}
    verdict = think(
        args.judge,
        READ.format(facts="\n".join(f"- {fact}" for fact in person["facts"])),
        f"{talk}\n\nFINAL PLAN\n{outline(compiled, chosen) if plan else 'none'}",
    )
    result = {
        "id": person["id"],
        "study": study,
        "end": state if state != "going" else "never finished",
        "valid": bool(compiled.get("valid")),
        "messages": len(waits),
        "questions": len(asked),
        "misfits": misfits(person, compiled),
        "wait": round(statistics.median(waits), 1),
        "mood": moods[-1],
        **verdict,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{person['id']}.md").write_text(
        f"# {person['id']}\n\n{talk}\n\n```json\n"
        f"{json.dumps(result, indent=1, ensure_ascii=False)}\n```\n\n```yaml\n"
        f"{compiled.get('yaml', '')}\n```\n"
    )
    return result


def misfits(person: dict, compiled: dict) -> list[str]:
    """Where the plan differs from what a methodologist would expect."""
    expect = person["expect"]
    if not expect["supported"]:
        return ["turned into a study it isn't"] if compiled.get("valid") else []
    if not compiled.get("valid"):
        return ["no valid plan"]
    plan = compiled["protocol"]
    people, out = plan.get("participants") or {}, []
    if expect.get("design") and people.get("design") not in expect["design"]:
        out.append(f"design is {people.get('design')}")
    if "groups" in expect and bool(people.get("groups")) != expect["groups"]:
        out.append("existing groups" if people.get("groups") else "groups assigned")
    if expect.get("fixedOrder") and people.get("counterbalanced") is not False:
        out.append("order is balanced")
    for name, value in (
        ("conditions", len(plan.get("conditions") or [])),
        ("participants", people.get("planned") or 0),
        ("minutes", (plan.get("session") or {}).get("durationMinutes") or 0),
    ):
        low, high = expect.get(name, [0, 10**6])
        if not low <= value <= high:
            out.append(f"{name}: {value}, not {low} to {high}")
    said = " ".join(task.get("description", "") for task in plan.get("tasks") or [])
    if expect.get("tasks", "") not in said:
        out.append(f"the tasks don't say {expect['tasks']}")
    names = json.dumps(plan.get("measures") or [], ensure_ascii=False).lower()
    out += [
        f"doesn't measure {kind}"
        for kind in expect.get("measures", [])
        if not any(word in names for word in MEASURE_WORDS[kind])
    ]
    if not design_dialogue.about_code(*person["facts"]) and any(
        row.get("id") in design_dialogue.USE_CODE for row in plan.get("measures") or []
    ):
        out.append("measures program code, which nobody works with")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8123")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--people", type=Path, default=PEOPLE)
    parser.add_argument("--who", nargs="*", help="only these researchers")
    parser.add_argument("--simulator", default="mistral-medium-latest")
    parser.add_argument("--judge", default="mistral-medium-latest")
    parser.add_argument("--limit", type=int, default=14, help="messages at most")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    people = json.loads(args.people.read_text())
    people = [p for p in people if not args.who or p["id"] in args.who]

    def one(person: dict) -> dict:
        try:
            return rehearse(person, args)
        except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
            return {"id": person["id"], "end": f"failed: {exc!r}"[:200]}

    with ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(one, people))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(
        json.dumps(results, indent=1, ensure_ascii=False)
    )
    for r in results:
        again, ignored = len(r.get("asked_again", [])), len(r.get("ignored", []))
        print(
            f"{r['id']:24} {r['end'][:40]:15} msgs {r.get('messages', '-'):>2} "
            f"asked {r.get('questions', '-'):>2} again {again} ignored {ignored} "
            f"human {r.get('human', '-')} useful {r.get('useful', '-')} "
            f"{r.get('wait', '-')}s  {'; '.join(r.get('misfits', []))}"
        )
    ok = [r for r in results if r["end"] in ("done", "gave up") and not r["misfits"]]
    print(f"{len(ok)} of {len(results)} ended with the right study")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
