import type { StudyPlan } from './protocol'
import { isOnce } from './questionnaire/model'
import { momentOf, questionnairesFor, type Moment, type Questionnaire } from './questionnaires'
import { PARTICIPANT_ID, isPilotId, studyLoopParticipant, type StudyIds, type StudySession } from './study'

/** One session of StudyLoop's schedule: a task under a condition. */
interface Block {
  index: number
  taskId: string
  condition: string
}

/** Participants a computed schedule shows while nobody said how many there will be. Everyone after them gets their sessions the same way. */
const SHOWN = 6
/** The most participants a study can plan here: P901 and on are pilots. */
export const MOST = 900

type Table = NonNullable<NonNullable<StudyPlan['participants']>['table']>

const rotated = <T,>(items: T[], by: number): T[] => {
  const offset = items.length ? by % items.length : 0
  return [...items.slice(offset), ...items.slice(0, offset)]
}

/** A Williams square: each item takes every position, and follows every other item, equally often. */
function balancedOrders(n: number): number[][] {
  const first = Array.from({ length: n }, (_, step) => step % 2 ? (step + 1) / 2 : (n - step / 2) % n)
  const rows = first.map((_, row) => first.map(item => (item + row) % n))
  return n % 2 && n > 1 ? [...rows, ...rows.map(row => [...row].reverse())] : rows
}

const gcd = (a: number, b: number): number => b ? gcd(b, a % b) : a

/** The turn-th of n rows, far apart, so a small sample varies early. */
function spread(turn: bigint, n: number): number {
  let stride = Math.max(1, Math.round(n * 0.618))
  while (gcd(stride, n) !== 1) stride++
  return Number(turn * BigInt(stride) % BigInt(n))
}

/** A task for each condition slot, repeating one only when the slots can't be filled otherwise. */
function matchTasks(slots: string[], tasks: StudyPlan['tasks']): string[] {
  const fits = (task: StudyPlan['tasks'][number], slot: number): boolean => !task.conditions?.length || task.conditions.includes(slots[slot])
  for (let copies = 1; copies <= slots.length; copies++) {
    const options = Array.from({ length: copies }, () => tasks).flat()
    const holder = new Map<number, number>()
    const place = (slot: number, seen: Set<number>): boolean => {
      const usable = options.flatMap((task, i) => fits(task, slot) ? [i] : [])
      const free = usable.find(i => !holder.has(i))
      if (free !== undefined) { holder.set(free, slot); return true }
      for (const i of usable) {
        if (seen.has(i)) continue
        seen.add(i)
        if (place(holder.get(i)!, seen)) { holder.set(i, slot); return true }
      }
      return false
    }
    if (slots.every((_, slot) => place(slot, new Set()))) {
      const chosen = new Map([...holder].map(([i, slot]) => [slot, options[i].id]))
      return slots.map((_, slot) => chosen.get(slot)!)
    }
  }
  throw new Error('The protocol’s tasks cannot fill every session.')
}

/** Names in a drawn order: the same one for this seed on every computer (FNV-1a, mulberry32, Fisher and Yates). */
export function drawn<T>(names: T[], seed: string): T[] {
  let state = 0x811c9dc5
  for (const character of seed) state = Math.imul(state ^ character.codePointAt(0)!, 0x01000193)
  const order = [...names]
  for (let last = order.length - 1; last > 0; last--) {
    state = state + 0x6d2b79f5 | 0
    let mixed = Math.imul(state ^ state >>> 15, 1 | state)
    mixed = mixed + Math.imul(mixed ^ mixed >>> 7, 61 | mixed) ^ mixed
    const other = Math.floor(((mixed ^ mixed >>> 14) >>> 0) / 2 ** 32 * (last + 1))
    ;[order[last], order[other]] = [order[other], order[last]]
  }
  return order
}

const named = (number: number | bigint): string => `P${String(number).padStart(2, '0')}`

/** The places somebody has to choose from. */
export const placesOf = (plan: StudyPlan | undefined): string[] => (plan?.participants?.places?.length ?? 0) > 1 ? plan!.participants!.places! : []

/**
 * The numbers of the planned participants: a range for each of several places, so that two labs which can't see each other's sessions
 * never give out the same one. StudyLoop's planned_numbers() (protocol/src/protocol/assignment.py) says the same.
 */
export function rangesOf(plan: StudyPlan): { place?: string; first: number; last: number; count: number }[] {
  const { planned = SHOWN, table } = plan.participants ?? {}
  const places = placesOf(plan), many = places.length
  // Where they join with a link, StudyLoop numbers them; a table has its own numbers.
  if (!many || plan.linked || table) return [{ first: 1, last: MOST, count: Math.min(planned, MOST) }]
  // Room for half as many again: people drop out, and labs don't recruit equally fast.
  const apart = Math.min(50 * Math.ceil(Math.ceil(planned / many) * 1.5 / 50), Math.floor(MOST / many))
  return places.map((place, at) => ({ place, first: at * apart + 1, last: (at + 1) * apart, count: Math.min(Math.floor((planned + many - 1 - at) / many), apart) }))
}

/** The place this number belongs to. */
export const placeWith = (plan: StudyPlan, number: number): string | undefined =>
  rangesOf(plan).find(({ first, last }) => number >= first && number <= last)?.place

/** The participants a table lists, in its order. */
export const listed = (table: Table): string[] => [...new Set(table.rows.map((row) => row.participant))]

/** A participant's rows in the researcher's own table. Pilots it doesn't list, P901 and on, try out its first participants' sessions. */
export function rowsOf(table: Table, participant: string): Table['rows'] {
  const people = listed(table)
  const as = people.includes(participant) || !isPilotId(participant) ? participant : people[(Number(participant.slice(1)) - 901) % people.length]
  return table.rows.filter((row) => row.participant === as)
}

/** The plan as a session keeps it: from a table, only what its participant was to do. */
export function ownPlan(plan: StudyPlan, participant: string): StudyPlan {
  const { table } = plan.participants ?? {}
  return table ? { ...plan, participants: { ...plan.participants!, table: { ...table, rows: rowsOf(table, studyLoopParticipant(participant)) } } } : plan
}

/** The conditions each group of people works under: one group with all of them, or a group for each, unless the plan says more. */
const armsOf = ({ conditions, participants }: Pick<StudyPlan, 'conditions' | 'participants'>): string[][] =>
  participants?.design !== 'within-subjects' ? conditions.map((condition) => [condition]) : participants.arms ?? [conditions]

/** After how many participants every condition, and every condition with every task, has come equally often. */
export function balancedAfter({ conditions, tasks, participants }: Pick<StudyPlan, 'conditions' | 'tasks' | 'participants'>): { conditions: number; all: number } {
  const within = participants?.design === 'within-subjects'
  const turns = (n: number): number => balancedOrders(n).length
  const arms = armsOf({ conditions, participants })
  const each = arms.length * (participants?.counterbalanced ? turns(arms[0].length) : 1)
  const rotated = within || participants?.counterbalanced || (participants?.tasksPerCondition ?? tasks.length) < tasks.length
  return { conditions: each, all: each * (tasks.length && rotated ? turns(tasks.length) : 1) }
}

/** Protocol 7: task order is balanced separately from condition order. */
function assignCrossed(plan: StudyPlan, index: bigint, betweenCondition: string | undefined,
  tasks: StudyPlan['tasks'], eligible: (condition: string) => StudyPlan['tasks']): Block[] {
  const { conditions, participants } = plan
  const each = participants?.tasksPerCondition
  const arms = armsOf(plan), size = BigInt(arms.length), turn = index / size
  // One of each group to every so many participants, in an order that varies.
  const block = plan.linked ? arms : drawn(arms, `${plan.studyId} ${turn}`)
  const own = arms.find((arm) => arm.includes(betweenCondition!)) ?? block[Number(index % size)]
  if (participants?.design !== 'within-subjects') {
    const condition = betweenCondition ?? own[0]
    const allowed = eligible(condition)
    const rows = balancedOrders(allowed.length)
    // Which of the tasks somebody does changes from person to person, even where the order is fixed.
    const order = participants?.counterbalanced || (each && each < allowed.length) ? rows[spread(turn, rows.length)] : allowed.map((_, i) => i)
    return order.slice(0, each ?? order.length).map((task, i) => ({ index: i, taskId: allowed[task].id, condition }))
  }
  conditions.forEach(eligible)
  const orders = participants.counterbalanced ? balancedOrders(own.length) : [own.map((_, i) => i)]
  const slots = Array.from({ length: each ?? 1 }, (_, round) =>
    orders[Number((turn + BigInt(round)) % BigInt(orders.length))].map(i => own[i])).flat()
  const rows = balancedOrders(tasks.length)
  const matched = matchTasks(slots, rows[spread(turn / BigInt(orders.length), rows.length)].map(i => tasks[i]))
  return slots.map((condition, i) => ({ index: i, taskId: matched[i], condition }))
}

/**
 * StudyLoop's assign() (protocol/src/protocol/assignment.py), kept identical by tests/fixtures/studyloop-schedule.json.
 * Where people differ in their conditions, theirs are drawn here, or by StudyLoop when it creates the participant's link; pass one of those as betweenCondition.
 */
export function assign(plan: StudyPlan, participantIndex: number | bigint, betweenCondition?: string): Block[] {
  const { conditions, participants } = plan
  // Exact integers, as in Python: a participant number can be longer than a JavaScript number holds.
  const index = BigInt(participantIndex)
  if (participants?.table) {
    const name = named(index + 1n)
    const rows = rowsOf(participants.table, name)
    if (!rows.length) throw new Error(`${name} isn’t in ${participants.table.file}.${plan.linked ? ' Create their link in StudyLoop, then import its study file again.' : ''}`)
    return rows.map(({ taskId, condition }, index) => ({ index, taskId, condition }))
  }
  const mod = (offset: number, size: number): number => Number((index + BigInt(offset)) % BigInt(size))
  const tasks: StudyPlan['tasks'] = plan.tasks.length ? plan.tasks : [{ id: 'task', title: 'The study task' }]
  const eligible = (condition: string): StudyPlan['tasks'] => {
    const allowed = tasks.filter(task => !task.conditions?.length || task.conditions.includes(condition))
    if (!allowed.length) throw new Error(`The protocol has no task for condition ${condition}.`)
    return allowed
  }
  if (plan.protocolVersion >= 7) return assignCrossed(plan, index, betweenCondition, tasks, eligible)
  if (participants?.design !== 'within-subjects') {
    const condition = betweenCondition ?? conditions[mod(0, conditions.length)]
    const allowed = eligible(condition)
    return rotated(allowed, participants?.counterbalanced ? mod(0, allowed.length) : 0).map((task, index) => ({ index, taskId: task.id, condition }))
  }
  return rotated(conditions, participants?.counterbalanced ? mod(0, conditions.length) : 0).map((condition, position) => {
    const allowed = eligible(condition)
    return { index: position, taskId: allowed[mod(conditions.indexOf(condition), allowed.length)].id, condition }
  })
}

export interface ScheduleCheck {
  /** Where the session stands in the participant's own, such as "Session 1 of 2"; empty when that can't be known. */
  position: string
  /** What the researcher has to look up, or why nothing could be compared; empty otherwise. */
  note: string
  /** The scheduled task and condition, as far as the protocol file says, when they aren't both chosen. Nothing is, once all are recorded. */
  scheduled?: { taskId: string; condition: string }
  /** The condition each group begins with, while nobody knows which group the participant is in. */
  begins?: string[]
}

export type SessionKind = 'simulated' | 'pilot' | 'participant'

const kindOf = (row: StudySession): SessionKind | undefined => row.simulated ? 'simulated' : isPilotId(row.participant) ? 'pilot' : row.role
/** A rejected calibration or a failed start uses up a session ID, not a place in the schedule. */
const took = (row: StudySession): boolean => row.stage !== 'prepared' && !row.startupFailed

/** A participant's sessions that count, the earliest first. Pilot, simulated and real sessions are counted separately. */
const taken = (plan: StudyPlan, sessions: StudySession[], participant: string, kind: SessionKind): StudySession[] =>
  sessions.filter(row => studyLoopParticipant(row.participant) === participant && row.plan?.studyId === plan.studyId && took(row) &&
    kindOf(row) === kind).sort((a, b) => a.timestamp - b.timestamp)

/** A condition of a participant who has only some of them, once a session was recorded under it: it tells the others. */
const conditionOf = (plan: StudyPlan, sessions: StudySession[]): string | undefined =>
  !plan.participants || armsOf(plan).length < 2 || plan.participants.table ? undefined
    : sessions.find(row => row.condition !== null && plan.conditions.includes(row.condition))?.condition ?? undefined

/** Whether a new participant's condition can't be known here: it is the group they belong to already, or comes with a link
 * StudyLoop's study file didn't list yet. */
export const conditionOpen = ({ participants, conditions, linked }: StudyPlan): boolean =>
  Boolean(participants && armsOf({ participants, conditions }).length > 1 && !participants.table && (linked || participants.groups))

/**
 * Compares the chosen task and condition with the study's schedule. As in StudyLoop, participant P01 has position 0,
 * and the step is the number of sessions already recorded.
 */
export function checkSchedule(plan: StudyPlan, sessions: StudySession[], ids: StudyIds, kind: SessionKind,
  chosen: { taskId: string; condition: string }): ScheduleCheck {
  const unknown = (note: string): ScheduleCheck => ({ position: '', note })
  if (!plan.participants) return unknown('')
  if (!PARTICIPANT_ID.test(ids.participant)) return unknown('')
  const number = BigInt(ids.participant.slice(1))
  if (number < 1n) return unknown('Participants are numbered from 1.')

  const name = studyLoopParticipant(ids.participant)
  const current = sessions.find(row => row.participant === ids.participant && row.session === ids.session)
  const earlier = taken(plan, sessions, name, kind).filter(row => row !== current &&
    (!current || current.stage === 'prepared' || row.timestamp < current.timestamp))
  const known = conditionOf(plan, earlier)

  let blocks: Block[]
  try {
    blocks = assign(plan, number - 1n, known ?? (conditionOpen(plan) && chosen.condition || undefined))
  } catch (error) {
    return unknown(error instanceof Error ? error.message : String(error))
  }
  const conditionKnown = !conditionOpen(plan) || known !== undefined
  const lookUp = conditionKnown || !plan.linked ? '' : `StudyLoop ${plan.participants.groups ? 'keeps each participant’s group' : `draws the ${plan.participants.arms ? 'group' : 'condition'}`}. Create the link of ${name} there, then import its study file again.`
  if (lookUp && !chosen.condition) return unknown(lookUp)
  const block = blocks[earlier.length]
  if (!block) return { position: blocks.length === 1 ? 'Already recorded' : `All ${blocks.length} sessions recorded`, note: lookUp }
  const scheduled = {
    taskId: plan.tasks.length ? block.taskId : chosen.taskId,
    condition: conditionKnown || chosen.condition ? block.condition : ''
  }
  return {
    ...(scheduled.taskId !== chosen.taskId || scheduled.condition !== chosen.condition) && { scheduled },
    position: `Session ${block.index + 1} of ${blocks.length}`,
    note: lookUp,
    ...!conditionKnown && plan.participants.arms && { begins: plan.participants.arms.map(([one]) => assign(plan, number - 1n, one)[0].condition) }
  }
}

/** What the conditions of all groups in one place have in common: “Old tool” of “Old tool + Novices” and “Old tool + Experts”. */
function withoutGroup(names: string[]): string {
  let same = 0
  while (same < names[0].length && names.every((name) => name[same] === names[0][same])) same++
  return names[0].slice(0, Math.max(0, names[0].lastIndexOf(' + ', same)))
}

/** A participant's sessions by their number, in the one condition they already had when they have only one. While nobody can know their
 * group, a session names only what is the same for every group. */
export function scheduleOf(plan: StudyPlan, sessions: StudySession[], number: number, kind: SessionKind = 'participant'): Block[] {
  const known = conditionOf(plan, taken(plan, sessions, named(number), kind))
  const blocks = assign(plan, number - 1, known)
  if (known !== undefined || !conditionOpen(plan)) return blocks
  const each = plan.participants?.arms?.map(([one]) => assign(plan, number - 1, one))
  return blocks.map((block, at) => ({ ...block, condition: each ? withoutGroup(each.map((own) => own[at].condition)) : '' }))
}

/** Who does what, and how many of their sessions are recorded: everyone in the table, or everyone planned and anyone recorded besides them. */
export function grid(plan: StudyPlan, sessions: StudySession[]): { participant: string; blocks: Block[]; done: number }[] {
  const real: SessionKind = sessions.length && sessions.every((row) => row.simulated) ? 'simulated' : 'participant'
  const { table } = plan.participants ?? {}
  const numbers = table ? listed(table).map((name) => Number(name.slice(1))) : [...new Set([
    ...rangesOf(plan).flatMap(({ first, count }) => Array.from({ length: count }, (_, index) => first + index)),
    ...sessions.filter((row) => row.plan?.studyId === plan.studyId && took(row) && kindOf(row) === real).map((row) => Number(row.participant.slice(1))).filter((number) => number > 0)
  ])].sort((a, b) => a - b)
  return numbers.map((number) => {
    const participant = named(number), kind = isPilotId(participant) ? 'pilot' : real
    return { participant, blocks: scheduleOf(plan, sessions, number, kind),
      done: taken(plan, sessions, participant, kind).filter((row) => row.stage === 'saved' && !row.excluded).length }
  })
}

/**
 * The first free number whose order is still missing in this round of orders, the conditions' and the whole schedule's.
 * Without exclusions that is the next one. A place follows from the number, so a missing order can only be made up further on.
 */
function evenNumber(plan: StudyPlan, first: number, taken: number[], counted: number[]): number {
  const missing = (turns: number, order: (blocks: Block[]) => unknown): ((number: number) => boolean) => {
    const of = (number: number): string => JSON.stringify(order(assign(plan, number - 1)))
    const left = Array.from({ length: turns * Math.ceil((counted.length + 1) / turns) }, (_, index) => of(index + 1))
    for (const had of counted.map(of)) if (left.includes(had)) left.splice(left.indexOf(had), 1)
    return (number) => left.includes(of(number))
  }
  const { conditions, all } = balancedAfter(plan)
  const fits = [missing(conditions, conditionsOf), missing(all, (blocks) => blocks)]
  for (let number = first; number < first + taken.length + 2 * all; number++) {
    if (!taken.includes(number) && fits.every((fit) => fit(number))) return number
  }
  return first
}

const conditionsOf = (blocks: Block[]): string[] => blocks.map((block) => block.condition)

/**
 * Who comes next: someone who has started and has sessions left, then the first participant nobody has recorded. That is
 * counted from the lowest number there is, so a second lab whose participants start at P51 goes on with P52. Each place has its own.
 * Someone with an excluded session is not waited for, and a new participant makes up for their order: `instead` says
 * for whom, when the number skips ahead for it.
 */
export function nextInLine(plan: StudyPlan | undefined, sessions: StudySession[], simulated = false, place = ''): { participant: string; instead?: string } {
  const kind = simulated ? 'simulated' : 'participant'
  const range = plan && rangesOf(plan).find((one) => one.place === place)
  // Sessions recorded before roles were asked for have none.
  const numbersIn = (rows: StudySession[]): number[] => [...new Set(rows.filter(row => took(row) && (kindOf(row) ?? 'participant') === kind)
    .map(row => Number(studyLoopParticipant(row.participant).slice(1))))].filter(Number.isSafeInteger).sort((a, b) => a - b)
  const everywhere = numbersIn(sessions), numbers = range ? numbersIn(sessions.filter((row) => row.place === place)) : everywhere
  if (!plan?.participants) return { participant: named((numbers.at(-1) ?? 0) + 1) }
  const dropped: number[] = []
  for (const number of numbers) {
    const rows = taken(plan, sessions, named(number), kind)
    try {
      const due = number > 0 && rows.length ? scheduleOf(plan, sessions, number, kind).length : 0
      if (rows.some((row) => row.excluded)) { if (rows.filter((row) => !row.excluded).length < due) dropped.push(number) }
      else if (rows.length < due) return { participant: named(number) }
    } catch { /* not in the schedule */ }
  }
  const { table } = plan.participants
  const names = table ? listed(table).filter((name) => !isPilotId(name)) : []
  const came = (name: string): boolean => numbers.includes(Number(name.slice(1)))
  const waiting = names.slice(Math.max(0, names.findIndex(came))).find((name) => !came(name)) ?? names.find((name) => !came(name))
  if (waiting) return { participant: waiting }
  let first = numbers.find((number) => number > 0) ?? range?.first ?? 1
  while (everywhere.includes(first)) first++
  if (!dropped.length || table || conditionOpen(plan)) return { participant: named(first) }
  try {
    const next = evenNumber(plan, first, everywhere, numbers.filter((number) => number > 0 && !dropped.includes(number)))
    const same = String(conditionsOf(assign(plan, next - 1)))
    const instead = next === first ? undefined : dropped.filter((number) => String(conditionsOf(assign(plan, number - 1))) === same).at(-1)
    return { participant: named(next), ...instead && { instead: named(instead) } }
  } catch { return { participant: named(first) } }
}

export const nextParticipant = (...from: Parameters<typeof nextInLine>): string => nextInLine(...from).participant

/** The first pilot ID that nobody has used. Each place has its own. */
export function nextPilot(sessions: StudySession[], places: string[] = [], place = ''): string {
  let next = 901 + Math.max(0, places.indexOf(place)) * Math.floor(99 / Math.max(1, places.length))
  while (sessions.some((row) => studyLoopParticipant(row.participant) === named(next))) next++
  return named(next)
}

/** The session ID to record under: one already prepared and still usable, otherwise the next free number. */
export function sessionIdFor(participant: string, sessions: StudySession[]): string {
  const own = sessions.filter(row => studyLoopParticipant(row.participant) === participant)
  const ready = own.find(row => row.stage === 'prepared' &&
    (!row.calibration || (row.calibration.accepted && row.calibration.savedTrackerCalibration)))
  if (ready) return ready.session
  return `S${String(Math.max(0, ...own.map(row => Number(row.session.slice(1)))) + 1).padStart(2, '0')}`
}

/**
 * The questionnaires of a session. One that is asked once comes before the participant's first session whose study had it, or after
 * their last. Pilots are asked like everyone else.
 */
export function asksIn(plan: StudyPlan | undefined, sessions: StudySession[], who: StudyIds & { condition: string | null; taskId?: string; role?: 'pilot' | 'participant' },
  moment?: Moment): Questionnaire[] {
  const asked = questionnairesFor(plan, who).filter(({ timing }) => !moment || momentOf(timing) === moment)
  if (!plan || !asked.some(({ timing }) => isOnce(timing))) return asked
  const name = studyLoopParticipant(who.participant)
  const pilot = (role: StudySession['role']): boolean => role === 'pilot' || isPilotId(name)
  const own = sessions.filter((row) => studyLoopParticipant(row.participant) === name && row.plan?.studyId === plan.studyId && pilot(row.role) === pilot(who.role))
  const current = own.find((row) => row.session === who.session)
  const others = own.filter((row) => row !== current)
  const earlier = others.filter((row) => took(row) && (!current || !took(current) || row.timestamp < current.timestamp))
  const elsewhere = (id: string): boolean => others.some((row) => row.questionnaires?.some((item) => item.id === id && item.state !== 'missing'))
  let due = 1
  try { due = plan.participants ? scheduleOf(plan, sessions, Number(name.slice(1)), pilot(who.role) ? 'pilot' : 'participant').length : 1 } catch { /* not in the schedule */ }
  return asked.filter(({ id, timing }) => timing === 'before-study' ? !elsewhere(id) && !earlier.some((row) => row.plan?.surveys?.some((survey) => survey.id === id))
    : timing === 'after-study' ? !elsewhere(id) && earlier.length + 1 >= due : true)
}
