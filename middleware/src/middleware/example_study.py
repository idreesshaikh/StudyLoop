"""
``python -m middleware seed-example``: one clearly labelled SYNTHETIC study.

A fresh install has nothing in Run or Data. This seeds a single example study
so the whole loop is visible: a protocol, the papers it rests on, a saved
recruitment plan, participant links, and simulated sessions.

The papers are real; nothing else here is a finding. Every event carries
``payload.synthetic = true``.
Only this study can hold such rows, and its pages, notebook, report and data
bundle all say what they are (``/studies/{id}/status`` reports
``syntheticExample``).

Apart from the study row, its protocol draft (written exactly as
``POST /studies`` writes them, but under a fixed id) and its papers, whose
lookup would need the network, all rows
are created by calling the real HTTP routes in-process: plan, mint, redeem,
capture-config and ingest. The stored rows are therefore shaped, stamped and
flagged exactly like captured data.
"""

from __future__ import annotations

import os
import random
import warnings
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import yaml

from middleware.settings import Settings

EXAMPLE_STUDY_ID = "example-copilot-and-bug-fixing-synthetic-data"
EXAMPLE_TITLE = "Example: Copilot and bug fixing (synthetic data)"
CONDITIONS = ["without AI", "with Copilot"]
CONTROL, TREATMENT = CONDITIONS

SEED = 20261110
PLANNED_PARTICIPANTS = 26
# Participants with two finished sessions each; one more has an interrupted one.
COMPLETED_PARTICIPANTS = 12
INTERRUPTED_PARTICIPANT = COMPLETED_PARTICIPANTS + 1
# (participant, block) -> the imperfection that session shows.
TASK_MISMATCH = (7, 1)  # editor opened on the other task; one event lost
AI_IN_CONTROL = (5, CONTROL)  # assistant events captured in the control arm

EVENT_SCHEMA_VERSION = 6
FIRST_DAY = datetime(2026, 10, 5, tzinfo=UTC)  # a Monday
HARNESS_TESTS = 6

METR = "arxiv:2507.09089"
PENG = "arxiv:2302.06590"
ZIEGLER = "arxiv:2205.06537"
HART = "doi:10.1177/154193120605000909"
#: The real papers the design rests on, and what each one supports in the protocol.
SOURCES = {
    METR: (
        "Measuring the Impact of Early-2025 AI on Experienced Open-Source Developer "
        "Productivity",
        ["Joel Becker", "Nate Rush", "Elizabeth Barnes", "David Rein"],
        2025,
        "arXiv",
        ["RQ-1"],
    ),
    PENG: (
        "The Impact of AI on Developer Productivity: Evidence from GitHub Copilot",
        ["Sida Peng", "Eirini Kalliamvakou", "Peter Cihon", "Mert Demirer"],
        2023,
        "arXiv",
        ["RQ-1", "E1"],
    ),
    ZIEGLER: (
        "Productivity Assessment of Neural Code Completion",
        [
            "Albert Ziegler",
            "Eirini Kalliamvakou",
            "X. Alice Li",
            "Andrew Rice",
            "Devon Rifkin",
            "Shawn Simister",
            "Ganesh Sittampalam",
            "Edward Aftandilian",
        ],
        2022,
        "MAPS",
        ["S32"],
    ),
    HART: (
        "NASA-Task Load Index (NASA-TLX); 20 Years Later",
        ["Sandra G. Hart"],
        2006,
        "Proceedings of the Human Factors and Ergonomics Society Annual Meeting",
        ["S39"],
    ),
}
#: Work around them, as Semantic Scholar has it: which of the sources each paper
#: cites, and which of them cite it.
RELATED = [
    (
        "arxiv:2410.12944",
        "How Much Does AI Impact Development Speed? An Enterprise-Based Randomized "
        "Controlled Trial",
        [
            "Elise Paradis",
            "Kate Grey",
            "Quinn Madison",
            "Daye Nam",
            "Andrew Macvean",
            "Vahid Meimand",
            "Nan Zhang",
            "Ben Ferrari-Church",
            "Satish Chandra",
        ],
        2024,
        [PENG, ZIEGLER],
        [METR],
    ),
    (
        "doi:10.1145/3661145",
        "Significant Productivity Gains through Programming with Large Language Models",
        [
            "Thomas Weber",
            "Maximiliane Brandmaier",
            "Albrecht Schmidt",
            "Sven Mayer",
        ],
        2024,
        [PENG, ZIEGLER],
        [METR],
    ),
    (
        "arxiv:2304.11771",
        "Generative AI at Work",
        ["Erik Brynjolfsson", "Danielle Li", "Lindsey Raymond"],
        2023,
        [PENG],
        [METR],
    ),
    (
        "arxiv:2206.15000",
        "Grounded Copilot: How Programmers Interact with Code-Generating Models",
        ["Shraddha Barke", "Michael B. James", "Nadia Polikarpova"],
        2022,
        [],
        [PENG],
    ),
    (
        "arxiv:2404.02806",
        "The RealHumanEval: Evaluating Large Language Models' Abilities to Support "
        "Programmers",
        [
            "Hussein Mozannar",
            "Valerie Chen",
            "Mohammed Alsobay",
            "Subhro Das",
            "Sebastian Zhao",
            "Dennis Wei",
            "Manish Nagireddy",
            "Prasanna Sattigeri",
            "Ameet Talwalkar",
            "David Sontag",
        ],
        2024,
        [PENG, ZIEGLER, HART],
        [],
    ),
]


def is_example_study(study_id: str) -> bool:
    return study_id == EXAMPLE_STUDY_ID


def example_protocol() -> dict:
    """A protocol like the one any plan makes, with the papers it rests on."""
    from middleware import designs

    task = "Synthetic example task; no materials exist."
    protocol = designs.protocol(
        {
            "id": EXAMPLE_STUDY_ID,
            "title": EXAMPLE_TITLE,
            "plan": {
                "question": "Does GitHub Copilot change the time developers take to "
                "reach a first passing test on a bug-fixing task?",
                "conditions": CONDITIONS,
                "controlConditions": [CONTROL],
                "participantDescription": "Simulated professional developers "
                "(synthetic example)",
                "plannedParticipants": PLANNED_PARTICIPANTS,
                "tasks": [
                    {"title": f"Bug-fixing task {letter}", "description": task}
                    for letter in "AB"
                ],
                "sessionMinutes": 45,
                "measureIds": ["E1", "S39", "S32"],
            },
        }
    )
    protocol["study"].update(
        researchers=["StudyLoop example (synthetic data)"],
        ethicsRef="Not applicable: synthetic example, no participants",
    )
    protocol["aiAccess"] = {
        "conditions": {
            CONTROL: {
                "aiAllowed": False,
                "allowedTools": [],
                "enforcement": ["instruction"],
                "verification": ["ide-telemetry", "screen-recording"],
            },
            TREATMENT: {
                "aiAllowed": True,
                "allowedTools": ["GitHub Copilot"],
                "enforcement": ["instruction"],
                "verification": ["ide-telemetry"],
            },
        },
        "deviationStrategy": "itt",
    }
    protocol["literature"] = [
        {"paperRef": ref, "justifies": supports}
        for ref, (*_, supports) in SOURCES.items()
    ]
    return protocol


def _example_literature(added_at: str) -> list:
    """The sources, what each supports in the protocol, and the work around them."""
    from middleware.db import Paper, PaperEdge, PaperLink

    rows: list = []
    for ref, (title, authors, year, venue, supports) in SOURCES.items():
        scheme, _, identifier = ref.partition(":")
        rows.append(
            Paper(
                study_id=EXAMPLE_STUDY_ID,
                paper_ref=ref,
                title=title,
                authors=authors,
                year=year,
                venue=venue,
                added_at=added_at,
                **{"arxiv_id" if scheme == "arxiv" else "doi": identifier},
            )
        )
        rows += [
            PaperLink(study_id=EXAMPLE_STUDY_ID, paper_ref=ref, target=target)
            for target in supports
        ]
    for ref, title, authors, year, cites, cited_by in RELATED:
        rows += [
            PaperEdge(
                study_id=EXAMPLE_STUDY_ID,
                src_ref=source,
                dst_ref=ref,
                kind=kind,
                dst_title=title,
                dst_authors=authors,
                dst_year=year,
            )
            for kind, sources in (("citations", cites), ("references", cited_by))
            for source in sources
        ]
    return rows


def _example_conversation(created_at: str) -> list:
    """The conversation the example was planned in: one question, then the plan and
    what it can and can't show."""
    from middleware.db import ConversationTurn

    said = [
        (
            "researcher",
            "I want to know whether GitHub Copilot changes how quickly developers "
            "fix bugs, and whether it changes how hard the work feels.",
            [],
        ),
        (
            "platform",
            "Each developer can fix one bug without AI and one with Copilot. You then "
            "compare people with themselves and need far fewer of them.",
            [
                {
                    "topic": "people",
                    "ask": "Who can take part, how many can you get, and how long can "
                    "each stay?",
                    "options": [],
                }
            ],
        ),
        (
            "researcher",
            f"{PLANNED_PARTICIPANTS} professional developers. They fix seeded bugs in "
            "a small service.",
            [],
        ),
        (
            "platform",
            "Everyone fixes two bugs, one with each, and never the same bug twice. "
            "Half of them start with Copilot, so practice falls on both equally. With "
            f"{PLANNED_PARTICIPANTS} people this study reliably shows only fairly "
            "large differences (d = 0.6 or more); a medium one needs 34. If you can’t "
            "get more, enter the difference you expect under Plan.",
            [{"topic": "next", "ask": "", "options": ["Plan 34 people"]}],
        ),
    ]
    rows: list = []
    for seq, (role, text, questions) in enumerate(said, start=1):
        rows.append(
            ConversationTurn(
                id=f"example-turn-{seq}",
                study_id=EXAMPLE_STUDY_ID,
                seq=seq,
                role=role,
                author="Example researcher" if role == "researcher" else "Platform",
                text=text,
                retrieved_refs=[],
                recommendations=[],
                questions=questions,
                created_at=created_at,
                source="llm" if role == "platform" else "",
            )
        )
    return rows


@contextmanager
def _quiet_app_env():
    """Building the app must not start filling the literature library."""
    patch = {"MIDDLEWARE_LITERATURE": "0"}
    before = {k: os.environ.get(k) for k in patch}
    os.environ.update(patch)
    try:
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _Clock:
    """The server clock while seeding, so stored receive times are fixed too."""

    def __init__(self) -> None:
        self.now = FIRST_DAY

    def __call__(self) -> datetime:
        return self.now


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _session_start(participant: int, block: int) -> datetime:
    """Two participants per weekday; the second block starts an hour later."""
    day = (participant - 1) // 2
    start = FIRST_DAY + timedelta(days=day + 2 * (day // 5))
    hour = 9.5 if participant % 2 else 14
    return start + timedelta(hours=hour + block)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _traits(rng: random.Random) -> dict:
    """One simulated participant: a baseline and a personal response to the tool."""
    return {
        "baselineMin": _clamp(rng.gauss(22, 5), 11, 34),
        "copilotDeltaMin": rng.gauss(-3.5, 4.5),
        "workload": rng.gauss(55, 12),
        "workloadDelta": rng.gauss(-7, 9),
    }


def _answers(rng: random.Random, survey: dict, workload: float, ai_use: int) -> dict:
    """Plausible answers: TLX items track workload, reverse-keyed items mirror it."""
    offsets = {"performance": -15, "frustration": -8}
    out = {}
    for item in survey["items"]:
        scale = item["scale"]
        low, high, step = scale["min"], scale["max"], scale.get("step", 1)
        if item["id"] == "ai_use":
            raw = ai_use
        elif item["id"] == "comprehension":
            raw = rng.randint(high - 2, high)
        else:
            raw = workload + offsets.get(item["id"], 0) + rng.gauss(0, 8)
            if item.get("reverse"):
                raw = low + high - raw
        out[item["id"]] = int(_clamp(round(raw / step) * step, low, high))
    return out


def _session_events(
    rng: random.Random,
    protocol: dict,
    config: dict,
    *,
    participant: int,
    block: int,
    condition: str,
    traits: dict,
    start: datetime,
    interrupted: bool,
) -> tuple[list[dict], list[dict], datetime]:
    """One session as (editor payloads, harness payloads, end time)."""
    from protocol.questionnaires import score_survey
    from protocol.versioning import version_record

    minutes = traits["baselineMin"] + rng.gauss(0, 2.5) - 1.0 * block
    workload = traits["workload"] + rng.gauss(0, 5)
    if condition == TREATMENT:
        minutes += traits["copilotDeltaMin"]
        workload += traits["workloadDelta"]
    first_green_ms = int(_clamp(minutes, 7, 41) * 60_000)
    if interrupted:
        first_green_ms = 19 * 60_000  # never reached: the session stops before it
    ai_events = condition == TREATMENT or (participant, condition) == AI_IN_CONTROL

    timeline: list[tuple[int, str, dict]] = [
        (
            0,
            "session_start",
            {
                "plannedDurationMin": protocol["session"]["durationMinutes"],
                "fatigueIntervalMin": 15,
                "fatigueJitterPercent": 20,
                "ide": "vscode",
                "ideVersion": "1.105.0",
                "extensionVersion": "synthetic",
                "platform": "synthetic",
                "workspace": None,
            },
        ),
        (
            400,
            "environment_snapshot",
            {
                "recordedAt": _iso(start),
                "declaredTool": "GitHub Copilot" if condition == TREATMENT else "none",
                "modelName": None,
                "modelNameSource": "unknown",
                "provenance": config["settings"].get("studycode.provenance", {}),
                "auditCapture": {
                    "aiLifecycle": True,
                    "editBursts": True,
                    "clipboard": True,
                },
                "captureConfigVersion": config["captureConfigVersion"],
            },
        ),
    ]
    work_ms = first_green_ms if not interrupted else 9 * 60_000
    bursts = rng.randint(9, 14) if not interrupted else 4
    suggestion = 0
    for at in sorted(rng.randint(20_000, work_ms - 5_000) for _ in range(bursts)):
        roll = rng.random()
        if condition == TREATMENT and roll < 0.38:
            origin = "ai"
        elif roll > 0.93:
            origin = "paste"
        else:
            origin = "human"
        chars = rng.randint(90, 420) if origin == "ai" else rng.randint(15, 170)
        if origin == "ai":
            suggestion += 1
            sid = f"sg-{suggestion}"
            timeline.append(
                (
                    at - 200,
                    "ai_suggestion",
                    {
                        "suggestionId": sid,
                        "action": "accepted",
                        "charCount": chars,
                        "lineCount": max(1, chars // 45),
                    },
                )
            )
        timeline.append(
            (
                at,
                "edit_burst",
                {
                    "file": f"src/module_{rng.randint(1, 3)}.py",
                    "charsAdded": chars,
                    "charsDeleted": rng.randint(0, 40),
                    "linesTouched": max(1, chars // 45 + rng.randint(0, 2)),
                    "durationMs": 40 if origin == "ai" else rng.randint(900, 9_000),
                    "origin": origin,
                },
            )
        )
    if ai_events and condition == CONTROL:
        for n, at in enumerate((6 * 60_000, 6 * 60_000 + 2_500), start=1):
            timeline.append(
                (
                    at,
                    "ai_suggestion",
                    {
                        "suggestionId": f"sg-{n}",
                        "action": "accepted" if n == 1 else "dismissed",
                    },
                )
            )
    for mark in (15, 30):
        if mark * 60_000 < work_ms:
            level = 2 + mark // 15 + rng.choice((-1, 0, 0, 1))
            timeline.append(
                (
                    mark * 60_000 + rng.randint(5_000, 60_000),
                    "fatigue_response",
                    {
                        "trigger": "timer",
                        "scaleId": "fatigue",
                        "points": 7,
                        "value": int(_clamp(level, 1, 7)),
                        "skipped": False,
                        "cancelled": False,
                        "msToAnswer": rng.randint(1_800, 6_500),
                        "deferralMs": 0,
                        "minutesIntoSession": mark,
                    },
                )
            )

    harness: list[tuple[int, dict]] = []
    failing = HARNESS_TESTS
    for at in sorted(
        rng.randint(90_000, work_ms - 20_000) for _ in range(rng.randint(2, 4))
    ):
        failing = max(1, failing - rng.randint(1, 2))
        harness.append(
            (
                at,
                {
                    "trigger": "save",
                    "passed": False,
                    "failed": failing,
                    "total": HARNESS_TESTS,
                },
            )
        )
    end_ms = work_ms + rng.randint(120_000, 240_000)
    if not interrupted:
        green = {
            "passed": True,
            "failed": 0,
            "total": HARNESS_TESTS,
            "firstGreenMs": first_green_ms,
        }
        harness.append((first_green_ms, {"trigger": "save", **green}))
        harness.append((end_ms - 500, {"trigger": "session-end", **green}))
        # The contaminated control session admits a little AI use.
        reported_ai = rng.randint(2, 4) if condition == TREATMENT else int(ai_events)
        for k, survey in enumerate(protocol["instruments"]["surveys"]):
            responses = _answers(rng, survey, workload, reported_ai)
            timeline.append(
                (
                    end_ms - 60_000 + k * 20_000,
                    "survey_response",
                    {
                        "instrumentId": survey["id"],
                        "instrumentVersion": survey["version"],
                        "instrumentHash": version_record(survey)["sha256"],
                        "timing": survey["timing"],
                        "responses": responses,
                        "msToComplete": rng.randint(15_000, 50_000),
                        "score": score_survey(survey, responses),
                    },
                )
            )
        timeline.append((end_ms, "session_end", {"reason": "completed"}))

    def stamped(at: int, kind: str, payload: dict) -> dict:
        return {
            "v": EVENT_SCHEMA_VERSION,
            "ts": _iso(start + timedelta(milliseconds=at)),
            "mono": at,
            "type": kind,
            # The marker every reader already honours for simulated rows.
            "payload": {**payload, "synthetic": True},
        }

    timeline.sort(key=lambda item: item[0])
    editor = [stamped(*item) for item in timeline]
    outcomes = [stamped(at, "task_outcome", payload) for at, payload in harness]
    return editor, outcomes, start + timedelta(milliseconds=end_ms)


def _ok(response):
    if response.status_code >= 400:
        raise RuntimeError(
            f"{response.request.method} {response.request.url.path} -> "
            f"{response.status_code}: {response.text[:400]}"
        )
    return response.json()


def seed_example(settings: Settings | None = None) -> dict:
    """Create the example study once; a second call changes nothing."""
    from middleware.db import (
        ProtocolDraftRow,
        Study,
        make_session_factory,
    )

    settings = settings or Settings()
    factory = make_session_factory(settings.db_url)
    with factory() as s:
        if s.get(Study, EXAMPLE_STUDY_ID) is not None:
            return {"studyId": EXAMPLE_STUDY_ID, "created": False}

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from fastapi.testclient import TestClient
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError(
            "seed-example drives the service in-process and needs httpx; "
            "run `uv sync --package middleware` first"
        ) from exc
    from protocol.assignment import assign

    from middleware.app import create_app

    protocol = example_protocol()
    clock = _Clock()
    with factory() as s:
        s.add(Study(id=EXAMPLE_STUDY_ID, name=EXAMPLE_TITLE))
        s.add(
            ProtocolDraftRow(
                study_id=EXAMPLE_STUDY_ID,
                yaml=yaml.safe_dump(
                    protocol, sort_keys=False, default_flow_style=False
                ),
                compilation_id="",
                updated_at=_iso(clock()),
            )
        )
        s.add_all(_example_conversation(_iso(clock())))
        s.add_all(_example_literature(_iso(clock())))
        s.commit()

    # Local single-user access: the seed is an operator command with the database
    # in hand, so it does not need (or have) a signed-in identity.
    local = replace(
        settings, auth="none", token=None, protocol_path=None, spa_required=False
    )
    with _quiet_app_env():
        app = create_app(local, clock=clock)
    # Only this temporary in-process app can mint/redeem the illustrative
    # links while building fixtures. A running service never enables this.
    app.state.seeding_example = True
    base = f"/studies/{EXAMPLE_STUDY_ID}"
    # A fixed simulation, not a secret.
    rng = random.Random(SEED)  # noqa: S311
    sessions = events = flagged = 0
    with TestClient(app) as client:
        try:
            _ok(
                client.post(
                    f"{base}/plan",
                    json={
                        "design": "within-subjects",
                        "test": "wilcoxon",
                        "distribution": "normal",
                        "effect": 3.0,  # minutes
                        "sd": 5.0,
                        "alpha": 0.05,
                        "target_power": 0.8,
                        "dropout": 0.0,
                        "counterbalanced": True,
                        "planned_n": PLANNED_PARTICIPANTS,
                        "measure_id": "E1",
                    },
                )
            )
            links = _ok(
                client.post(
                    f"{base}/enrollment/tokens",
                    json={"count": PLANNED_PARTICIPANTS, "grain": "participant"},
                )
            )
            for participant in range(1, INTERRUPTED_PARTICIPANT + 1):
                link = links[participant - 1]
                traits = _traits(rng)
                interrupted_participant = participant == INTERRUPTED_PARTICIPANT
                blocks = assign(protocol, participant - 1)
                for block in blocks[: 1 if interrupted_participant else None]:
                    start = _session_start(participant, block.index)
                    clock.now = start
                    if block.index == 0:
                        token = link["connectionString"].rsplit("#", 1)[-1]
                        credential = _ok(
                            client.post("/pair/redeem", json={"token": token})
                        )["sessionCredential"]
                    bearer = {"Authorization": f"Bearer {credential}"}
                    session_id = (
                        f"example-synthetic-{link['participantId']}-{block.index + 1}"
                    )
                    config = _ok(
                        client.get(
                            f"{base}/capture-config",
                            params={"sessionId": session_id},
                            headers=bearer,
                        )
                    )
                    editor, outcomes, end = _session_events(
                        rng,
                        protocol,
                        config,
                        participant=participant,
                        block=block.index,
                        condition=block.condition,
                        traits=traits,
                        start=start,
                        interrupted=interrupted_participant,
                    )
                    mismatch = (participant, block.index) == TASK_MISMATCH
                    other_task = next(
                        b.task_id for b in blocks if b.task_id != block.task_id
                    )
                    keys = {
                        "sessionId": session_id,
                        "participantId": link["participantId"],
                        "condition": block.condition,
                    }
                    editor = [
                        {
                            **keys,
                            "taskId": other_task if mismatch else block.task_id,
                            "seq": seq,
                            **event,
                        }
                        for seq, event in enumerate(editor)
                    ]
                    # Lost events are reported as gaps, never hidden.
                    lost = (
                        {3, 4} if interrupted_participant else {6} if mismatch else ()
                    )
                    editor = [e for e in editor if e["seq"] not in lost]
                    outcomes = [
                        {**keys, "taskId": block.task_id, "seq": seq, **event}
                        for seq, event in enumerate(outcomes)
                    ]
                    clock.now = end + timedelta(seconds=2)
                    for source, batch in (
                        ("studycode", editor),
                        ("task-harness", outcomes),
                    ):
                        stored = _ok(
                            client.post(
                                "/ingest/events",
                                json={"source": source, "events": batch},
                                headers=bearer,
                            )
                        )
                        events += stored["inserted"]
                        flagged += stored["flagged"]
                    sessions += 1
        except Exception:
            # Leave nothing half-seeded: a rerun must start from an empty study.
            client.delete(base)
            raise
    return {
        "studyId": EXAMPLE_STUDY_ID,
        "created": True,
        "title": EXAMPLE_TITLE,
        "participantLinks": len(links),
        "sessions": sessions,
        "events": events,
        "flaggedEvents": flagged,
    }
