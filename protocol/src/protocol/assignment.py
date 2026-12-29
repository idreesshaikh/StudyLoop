"""Who does which task, under which condition, in what order."""

from __future__ import annotations

import contextlib
import math
from dataclasses import dataclass
from itertools import product

from protocol.errors import ProtocolError

IMPLICIT_TASK_ID = "task"

# Pilot participants are P901 to P999. They try the study out, so they get places
# of their own and never use up one in the order the real participants are given.
FIRST_PILOT = 901
LAST_PILOT = 999


def is_pilot(participant_id: str) -> bool:
    """Whether the ID is one StudyLoop gives to a pilot participant."""
    digits = participant_id[1:]
    return (
        participant_id[:1] == "P"
        and digits.isdecimal()
        and FIRST_PILOT <= int(digits) <= LAST_PILOT
    )


@dataclass(frozen=True)
class Block:
    """One session's worth of work: a task, under a condition."""

    index: int
    task_id: str
    condition: str


def combined(factors: list[list[str]]) -> list[str]:
    """The conditions of a study with two factors: every combination of their levels."""
    return [" + ".join(levels) for levels in product(*factors)]


def one_level_each(protocol: dict) -> bool:
    """Whether each person has only one level of the second factor, such as novices and
    experts who both work with and without a tool."""
    people = protocol.get("participants") or {}
    return bool(protocol.get("factors")) and people.get("secondFactor") == (
        "between-subjects"
    )


#: What two factors can tell: whether the difference one makes depends on the other, and
#: the difference each makes.
ANSWERS = ("interaction", "first", "second")


def main_answer(protocol: dict) -> str:
    """The one of these the conclusion rests on. Empty when all three count alike, or
    the study has no two factors."""
    main = protocol.get("mainAnswer") if protocol.get("factors") else ""
    return main if main in ANSWERS else ""


def answers_sharing(protocol: dict, answer: str) -> int:
    """How many answers share the significance level with this one: none with the main
    one, and the other two with each other."""
    main = main_answer(protocol)
    return 1 if main == answer else 2 if main else 3


def answer_text(protocol: dict, answer: str) -> str:
    """What this answer is about, in the study's own names."""
    (a, b), (x, y) = protocol["factors"]
    if answer == "interaction":
        return f"whether {a} and {b} differ more in {x} or in {y}"
    return f"{a} against {b}" if answer == "first" else f"{x} against {y}"


def arms(protocol: dict) -> dict[str, list[str]]:
    """The conditions that each group of people works under, by the group's name. One
    group without a name when everyone works under all of them."""
    conditions = list(protocol.get("conditions") or [])
    if (protocol.get("participants") or {}).get("design") != "within-subjects":
        return {condition: [condition] for condition in conditions}
    if one_level_each(protocol):
        first, second = protocol["factors"]
        return {level: combined([first, [level]]) for level in second}
    return {"": conditions}


def without_group(protocol: dict) -> dict[str, str]:
    """What each condition is called while nobody knows whose it is: its level of the
    first factor, where people have one level of the second each."""
    first = protocol["factors"][0] if one_level_each(protocol) else []
    return {
        condition: first[i] if first else condition
        for group in arms(protocol).values()
        for i, condition in enumerate(group)
    }


def existing_groups(protocol: dict) -> list[str]:
    """The groups people belong to already, so that none is drawn; empty otherwise."""
    people = protocol.get("participants") or {}
    return list(arms(protocol)) if people.get("groups") else []


def _arm(protocol: dict, index: int, given: str | None) -> tuple[list[str], int]:
    """A person's conditions, and their turn among the people who have the same ones.
    Without a condition they were ``given``, the groups take turns."""
    groups = list(arms(protocol).values())
    own = next((g for g in groups if given in g), groups[index % len(groups)])
    return own, index // len(groups)


def tasks_of(protocol: dict) -> list[dict]:
    """The protocol's declared tasks, or the single implicit one."""
    declared = protocol.get("tasks") or []
    if declared:
        return list(declared)
    session = protocol.get("session") or {}
    return [
        {
            "id": IMPLICIT_TASK_ID,
            "title": "The study task",
            "description": session.get("taskDescription", ""),
        }
    ]


def _eligible(task: dict, condition: str) -> bool:
    """Whether a task may run under a condition."""
    allowed = task.get("conditions")
    return not allowed or condition in allowed


def some_tasks(protocol: dict, condition: str) -> bool:
    """Whether somebody whose only condition this is does just some of its tasks. Which
    ones then changes from person to person, so each task is done equally often."""
    most = (protocol.get("participants") or {}).get("tasksPerCondition")
    can = sum(_eligible(task, condition) for task in tasks_of(protocol))
    return bool(most) and most < can


def _crossed(protocol: dict) -> bool:
    """Protocol 7 crosses task order with condition order; 1-6 keep their rotation.

    An applied protocol never changes its schedule, so the older rule stays."""
    return int(protocol.get("protocolVersion") or 0) >= 7


def _balanced_orders(n: int) -> list[list[int]]:
    """A Williams square over ``n`` items: every item takes each position equally
    often, and follows every other item equally often (an odd ``n`` needs each row
    reversed as well)."""
    first = [0]
    for step in range(1, n):
        first.append((step + 1) // 2 if step % 2 else n - step // 2)
    rows = [[(item + row) % n for item in first] for row in range(n)]
    return rows + [row[::-1] for row in rows] if n % 2 and n > 1 else rows


def _spread(turn: int, n: int) -> int:
    """The ``turn``-th of ``n`` rows, far apart, so a small sample varies early."""
    stride = max(1, round(n * 0.618))
    while math.gcd(stride, n) != 1:
        stride += 1
    return turn * stride % n


def _match_tasks(slots: list[str], tasks: list[dict]) -> list[str]:
    """A task for each condition slot, in the order given. A task is repeated only
    when the slots cannot be filled without repeating one."""
    for copies in range(1, len(slots) + 1):
        options = [task for _ in range(copies) for task in tasks]
        holder: dict[int, int] = {}

        def place(
            slot: int,
            seen: set[int],
            options: list[dict] = options,
            holder: dict[int, int] = holder,
        ) -> bool:
            fits = [i for i, t in enumerate(options) if _eligible(t, slots[slot])]
            for i in fits:
                if i not in holder:
                    holder[i] = slot
                    return True
            for i in fits:
                if i not in seen:
                    seen.add(i)
                    if place(holder[i], seen):
                        holder[i] = slot
                        return True
            return False

        if all(place(slot, set()) for slot in range(len(slots))):
            chosen = {slot: options[i]["id"] for i, slot in holder.items()}
            return [chosen[slot] for slot in range(len(slots))]
    raise ProtocolError("the tasks cannot fill every session")


def _assign_crossed(protocol: dict, index: int, given: str | None) -> list[Block]:
    conditions, turn = _arm(protocol, index, given)
    tasks = tasks_of(protocol)
    participants = protocol.get("participants") or {}
    balanced = bool(participants.get("counterbalanced"))
    rounds = participants.get("tasksPerCondition")
    if participants.get("design") != "within-subjects":
        [condition] = conditions
        eligible = [t for t in tasks if _eligible(t, condition)]
        order = list(range(len(eligible)))
        if balanced or some_tasks(protocol, condition):
            rows = _balanced_orders(len(eligible))
            order = rows[_spread(turn, len(rows))]
        chosen = [eligible[i]["id"] for i in order[: rounds or len(order)]]
        return [Block(i, task, condition) for i, task in enumerate(chosen)]
    orders = (
        _balanced_orders(len(conditions))
        if balanced
        else [list(range(len(conditions)))]
    )
    slots = [
        conditions[i]
        for again in range(rounds or 1)
        for i in orders[(turn + again) % len(orders)]
    ]
    rows = _balanced_orders(len(tasks))
    row = rows[_spread(turn // len(orders), len(rows))]
    matched = _match_tasks(slots, [tasks[i] for i in row])
    return [
        Block(i, task, condition)
        for i, (task, condition) in enumerate(zip(matched, slots, strict=True))
    ]


def cycle_length(protocol: dict) -> int:
    """How many participants it takes before the schedule repeats. A
    between-subjects cycle counts the tasks, not the random draw of a condition."""
    conditions = list(protocol.get("conditions") or [])
    tasks = tasks_of(protocol)
    if not _crossed(protocol):
        sizes = [sum(_eligible(t, c) for t in tasks) for c in conditions]
        return math.lcm(max(1, len(conditions)), *(n for n in sizes if n))
    participants = protocol.get("participants") or {}
    rotates = bool(participants.get("counterbalanced"))
    if participants.get("design") != "within-subjects":
        sizes = [
            sum(_eligible(t, c) for t in tasks)
            for c in conditions
            if rotates or some_tasks(protocol, c)
        ]
        rows = [len(_balanced_orders(n)) for n in sizes if n]
        return len(conditions) * math.lcm(*rows)
    groups = arms(protocol)
    each = len(next(iter(groups.values())))
    orders = len(_balanced_orders(each)) if rotates else 1
    return len(groups) * orders * len(_balanced_orders(len(tasks)))


def planned_numbers(protocol: dict) -> list[int]:
    """The numbers the planned participants get in StudyGaze: 1 and on, or in several
    places a range for each. Two labs that can't see each other's sessions then never
    give out the same one."""
    people = protocol.get("participants") or {}
    planned = people.get("planned") or 0
    places = len(people.get("places") or []) or 1
    if places == 1:
        return list(range(1, min(planned, FIRST_PILOT - 1) + 1))
    share = math.ceil(planned / places)
    # Room for half as many again: people drop out, and labs don't recruit equally fast.
    apart = min(50 * math.ceil(share * 1.5 / 50) or 50, (FIRST_PILOT - 1) // places)
    return [
        place * apart + number
        for place in range(places)
        for number in range(1, min((planned + places - 1 - place) // places, apart) + 1)
    ]


def sessions_per_participant(protocol: dict) -> int:
    """How many sessions one participant takes part in, at most."""
    counts = [1]
    for conditions in filter(None, arms(protocol).values()):
        with contextlib.suppress(ProtocolError):
            counts.append(len(sessions_given(protocol, 0, conditions[0])))
    return max(counts)


def sessions_given(protocol: dict, index: int, condition: str | None) -> list[Block]:
    """The blocks of a participant whose ``condition`` is known, which says what else
    they do where people differ in it."""
    same = "" in arms(protocol)
    return assign(protocol, index, between_condition=None if same else condition)


def assign(
    protocol: dict,
    participant_index: int,
    *,
    between_condition: str | None = None,
) -> list[Block]:
    """The ordered blocks for one participant, 0-based index.

    ``between_condition`` pins a participant to the group that has it, an allocation
    already drawn and stored on their enrollment token. Omitting it keeps the stable
    round-robin schedule used by previews, simulations and older callers.
    """
    if participant_index < 0:
        raise ProtocolError("participant_index must be 0 or greater")
    conditions = list(protocol.get("conditions") or [])
    if not conditions:
        raise ProtocolError("protocol declares no conditions")
    tasks = tasks_of(protocol)
    participants = protocol.get("participants") or {}
    within = participants.get("design") == "within-subjects"
    if between_condition is not None:
        if "" in arms(protocol):
            raise ProtocolError(
                "a within-subjects participant cannot be pinned to one condition"
            )
        if between_condition not in conditions:
            raise ProtocolError(
                f"condition {between_condition!r} is not declared in the protocol"
            )
    for condition in conditions:
        if (within or condition == between_condition) and not any(
            _eligible(t, condition) for t in tasks
        ):
            raise ProtocolError(
                f"protocol declares no task that can run under condition {condition!r}"
            )
    if _crossed(protocol):
        return _assign_crossed(protocol, participant_index, between_condition)
    # Counterbalancing is what rotation is *for*; without it every participant gets the
    # identical order, which is a defensible choice only when the researcher made it
    # deliberately.
    rotate = participant_index if participants.get("counterbalanced") else 0

    if not within:
        condition = between_condition or conditions[participant_index % len(conditions)]
        eligible = [t for t in tasks if _eligible(t, condition)]
        if not eligible:
            raise ProtocolError(
                f"protocol declares no task that can run under condition {condition!r}"
            )
        ordered = _rotated(eligible, rotate)
        return [Block(i, task["id"], condition) for i, task in enumerate(ordered)]

    # The two rotations must be independent.
    ordered_conditions = _rotated(conditions, rotate)
    blocks: list[Block] = []
    for position, condition in enumerate(ordered_conditions):
        eligible = [t for t in tasks if _eligible(t, condition)]
        if not eligible:
            raise ProtocolError(
                f"protocol declares no task that can run under condition {condition!r}"
            )
        identity = conditions.index(condition)
        task = eligible[(participant_index + identity) % len(eligible)]
        blocks.append(Block(position, task["id"], condition))
    return blocks


def _rotated(items: list, by: int) -> list:
    """Rotate ``items`` left by ``by`` for the participant's Latin-square row."""
    if not items:
        return []
    offset = by % len(items)
    return items[offset:] + items[:offset]


def validity_threats(protocol: dict) -> list[str]:
    """What the assignment can't balance out, so that it threatens the comparison."""
    threats: list[str] = []
    conditions = list(protocol.get("conditions") or [])
    tasks = protocol.get("tasks") or []
    participants = protocol.get("participants") or {}
    # With one condition there is no order to balance and no comparison to confound.
    within = participants.get("design") == "within-subjects" and len(conditions) > 1

    each = len(next(iter(arms(protocol).values()), []))
    needed = each * (participants.get("tasksPerCondition") or 1)
    if within and len(tasks) < needed:
        count = {0: "No task is", 1: "Only 1 task is"}.get(
            len(tasks), f"Only {len(tasks)} tasks are"
        )
        threats.append(
            f"{count} described for the {needed} sessions of each participant, so they "
            "repeat a task and practice affects the comparison. Describe "
            f"{needed} tasks."
        )
    if within and not participants.get("counterbalanced"):
        threats.append(
            "Every participant meets the conditions in the same order, so practice and "
            "fatigue fall on the last one. Balance the order unless the study needs "
            "this one."
        )
    for task in tasks:
        allowed = task.get("conditions")
        if allowed and len(allowed) < len(conditions):
            threats.append(
                f"“{task.get('title') or task.get('id')}” runs only with "
                f"{' and '.join(allowed)}, so a difference between conditions could "
                "be a difference between tasks."
            )
    if within and participants.get("counterbalanced"):
        threats.extend(_tied_tasks(protocol))
    return threats


def _tied_tasks(protocol: dict) -> list[str]:
    """Tasks that the within-subjects rotation always puts at the same position.

    The schedule repeats after ``cycle`` participants, so one cycle shows every
    order the rotation can give. A task tied to a position mixes its own effect
    with the order effect, and unequal numbers per order then bias the comparison.
    """
    conditions = list(protocol.get("conditions") or [])
    tasks = tasks_of(protocol)
    if len(tasks) < 2 or not all(
        any(_eligible(t, c) for t in tasks) for c in conditions
    ):
        return []
    cycle = min(cycle_length(protocol), 1000)
    seen: dict[int, set[str]] = {}
    for index in range(cycle):
        for block in assign(protocol, index):
            seen.setdefault(block.index, set()).add(block.task_id)
    used = set().union(*seen.values())
    tied = {p: ids for p, ids in seen.items() if len(ids) < len(used)}
    if not tied:
        return []
    titles = {t["id"]: t.get("title") or t["id"] for t in tasks}
    ordinal = ("first", "second", "third", "fourth", "fifth", "sixth")
    where = " and ".join(
        f"the {ordinal[p] if p < len(ordinal) else f'number {p + 1}'} session always "
        f"has {' or '.join(f'“{titles[i]}”' for i in sorted(ids))}"
        for p, ids in sorted(tied.items())
    )
    fix = (
        "Let every task run in every condition"
        if _crossed(protocol)
        else "Have equal numbers finish each order"
    )
    return [
        f"Tasks are tied to the session order: {where}. If different numbers of "
        "participants finish each order, that biases the comparison. "
        f"{fix}, or adjust for order in the analysis."
    ]
