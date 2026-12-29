"""Write tests/fixtures/studyloop-schedule.json from StudyLoop's own assign(), to check StudyGaze's copy of it.

    ../.venv/bin/python -B scripts/schedule_fixture.py

Run it again when protocol/src/protocol/assignment.py changes.
"""

import itertools
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/studyloop-schedule.json"

TASKS = {
    "none": [],
    "one": [{"id": "t1", "title": "T1"}],
    "three": [{"id": f"t{n}", "title": f"T{n}"} for n in (1, 2, 3)],
    "four": [{"id": f"t{n}", "title": f"T{n}"} for n in (1, 2, 3, 4)],
    "restricted": [
        {"id": "t1", "title": "T1", "conditions": ["A"]},
        {"id": "t2", "title": "T2"},
        {"id": "t3", "title": "T3", "conditions": ["B", "C"]},
    ],
}


def main():
    source = Path(__file__).resolve().parents[2] / "protocol/src"
    sys.path.insert(0, str(source))
    from protocol.assignment import arms, combined, sessions_given

    if Path(sys.modules["protocol.assignment"].__file__).parents[1] != source:
        raise SystemExit("Imported another copy of the protocol package")

    def schedules_of(protocol):
        given = [c for own in arms(protocol).values() for c in own]
        given = given if len(arms(protocol)) > 1 else []
        return [
            [index, arm, [[b.index, b.task_id, b.condition] for b in blocks]]
            for index in range(9)
            for arm in (None, *given)
            for blocks in [sessions_given(protocol, index, arm)]
        ]

    cases = []
    # Version 6 stands for every protocol up to it: version 7 balances the task order as well.
    for (
        version,
        each,
    ), design, counterbalanced, conditions, tasks in itertools.product(
        ((6, None), (7, None), (7, 2)),
        ("within-subjects", "between-subjects"),
        (True, False),
        (["A", "B"], ["A", "B", "C"]),
        TASKS.values(),
    ):
        tasks = [
            {**t, "conditions": [c for c in t["conditions"] if c in conditions]}
            if "conditions" in t
            else t
            for t in tasks
        ]
        participants = {
            "design": design,
            "counterbalanced": counterbalanced,
            **({"tasksPerCondition": each} if each else {}),
        }
        protocol = {
            "protocolVersion": version,
            "conditions": conditions,
            "tasks": tasks,
            "participants": participants,
        }
        cases.append({**protocol, "schedules": schedules_of(protocol)})
        if (version, design, conditions) == (7, "within-subjects", ["A", "B"]):
            # Two groups of people who both do A and B.
            factors = [conditions, ["X", "Y"]]
            protocol |= {
                "factors": factors,
                "conditions": combined(factors),
                "tasks": [
                    {
                        **t,
                        "conditions": [
                            f"{c} + {g}" for c in t["conditions"] for g in "XY"
                        ],
                    }
                    if "conditions" in t
                    else t
                    for t in tasks
                ],
                "participants": participants | {"secondFactor": "between-subjects"},
            }
            both = {"arms": list(arms(protocol).values())}
            schedules = schedules_of(protocol)
            cases.append(
                {
                    **protocol,
                    "participants": protocol["participants"] | both,
                    "schedules": schedules,
                }
            )
    OUT.write_text(
        "[\n"
        + ",\n".join(json.dumps(c, separators=(",", ":")) for c in cases)
        + "\n]\n"
    )
    count = sum(len(case["schedules"]) for case in cases)
    print(f"Wrote {count} schedules to {OUT.name}")


if __name__ == "__main__":
    main()
