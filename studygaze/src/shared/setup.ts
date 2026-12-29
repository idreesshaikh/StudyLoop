import INSTRUMENTS from './instruments.json'
import type { Pictures, StudyPlan } from './protocol'
import { withConditions, type Survey } from './questionnaire/model'
import { RESULTS } from './questionnaires'
import type { StudySession } from './study'

/** What the Setup page states about a study. The app makes the study's plan from it. */
export interface StudySetup {
  /** Names the study in its sessions and seeds the drawing of conditions, so it never changes. */
  id: string
  conditions: string[]
  tasks: string[]
  /** How many participants the study is to have; null until it is said. A table says it by itself. */
  planned: number | null
  /** Groups are between-subjects too, but people belong to them already. */
  design: 'within-subjects' | 'between-subjects' | 'groups'
  balanced: boolean
  /** The researcher's own schedule, read from a file. The conditions, the tasks and the design are then the table's. */
  table: { file: string; rows: { participant: string; condition: string; task: string }[] } | null
  /** Tasks per condition. Null leaves it to the app: every task once, as far as the conditions share them evenly. */
  each: number | null
  /** What participants are asked, in this order. */
  questionnaires: Survey[]
  /** What the researcher enters about each session: a number, or yes or no when it is a question. */
  results: string[]
  /** What the app shows while it records; null when participants work with something else. */
  pictures: Pictures | null
  /** What is recorded besides the screen; null until it is said. */
  recorders: string[] | null
  sites: string[]
}

/** The condition of a study that compares nothing, as in StudyLoop. */
export const EVERYONE = 'Everyone'

/** The highest number that can be entered, as in StudyLoop. */
export const HIGHEST = 100_000
/** The highest number that a result's own name states: "Score (out of 20)", "Score /20" or "Score (0 to 20)", as StudyLoop's `_highest_in` reads it. */
const highestIn = (result: string): number => {
  const [, stated] = /\bout of (\d{1,5})\b/i.exec(result) ?? /(?:\/|\b0 ?(?:to|[-–—])) ?(\d{1,5})(?: ?points)?\)?$/i.exec(result) ?? []
  return Number(stated) > 1 ? Number(stated) : HIGHEST
}
/** A result's name without the range at its end, for where the range stands beside it. */
export const withoutRange = (result: string): string => result.replace(/[\s(,:]*(?:\bout of|\/|\b0 ?(?:to|[-–—])) ?\d{1,5}(?: ?points)?\)?$/i, '') || result
/** Whether a result is a question, which yes or no answers. */
export const isQuestion = (result: string): boolean => /[?？؟]$/.test(result)

/** The questionnaires that come with the app, each free to use, as StudyLoop has them. */
export const READY = INSTRUMENTS as Survey[]

/** What a study records besides the screen: what its setup says, or before anyone said it, what its last session recorded. */
export function recordersOf(plan: StudyPlan | undefined, sessions: StudySession[], eyeTracking: boolean): string[] {
  // The gaze on code is the eye tracker's.
  if (plan?.recorders) return plan.recorders.includes('intellij') ? [...new Set(['gaze', ...plan.recorders])] : plan.recorders
  const last = sessions.find((row) => row.requested && !row.simulated)?.requested
  if (!last) return eyeTracking ? ['gaze'] : []
  const { gaze, browser, codegrits, vscode, agents } = last
  return Object.entries({ gaze: gaze !== 'none', browser, intellij: codegrits, vscode, agents }).filter(([, on]) => on).map(([name]) => name)
}

/** The websites it is recorded on, by the same rule. */
export const sitesOf = (plan: StudyPlan | undefined, sessions: StudySession[]): string[] =>
  plan?.sites ?? sessions.find((row) => row.browser?.sites?.length)?.browser?.sites ?? []

/** The host names in a text: "https://en.wikipedia.org/wiki/Cat, localhost:3000". */
export const hostsIn = (text: string): string[] =>
  [...new Set(text.toLowerCase().split(/[\s,;]+/).map((site) => site.replace(/^[a-z]+:\/\//, '').replace(/^[*.]+/, '').replace(/[:/?#].*$/, '')).filter(Boolean))]

/** The names in a text box, one per line. A repeated one counts once, also when its accents are typed differently. */
export const lines = (text: string): string[] =>
  [...new Map(text.split('\n').map((line) => line.replace(/\s+/g, ' ').trim()).filter(Boolean).map((line) => [line.normalize('NFC'), line])).values()]

/** Whether a participant does several conditions, so that their order matters first. */
export const several = ({ conditions, design }: Pick<StudySetup, 'conditions' | 'design'>): boolean => conditions.length > 1 && design === 'within-subjects'

/** The setup after a change. Conditions start out in a balanced order, tasks alone in the listed one. */
export function changed(setup: StudySetup, changes: Partial<StudySetup>): StudySetup {
  const next = { ...setup, ...changes }
  return changes.balanced === undefined && several(next) !== several(setup) ? { ...next, balanced: several(next) } : next
}

/** How many tasks a participant does in each of their conditions. */
export function tasksEach({ conditions, tasks, design, each }: Pick<StudySetup, 'conditions' | 'tasks' | 'design' | 'each'>): number {
  const all = Math.max(1, tasks.length)
  const shared = several({ conditions, design }) ? Math.max(1, Math.floor(all / conditions.length)) : all
  return each !== null && each <= all ? each : shared
}

/** What a table says about the study: its conditions and tasks, in the order they appear, and whether anyone works in several conditions.
 * It can't say that people belonged to their conditions already, so existing groups stay what they are. */
export function setupFrom(table: NonNullable<StudySetup['table']>, before?: StudySetup['design']): Pick<StudySetup, 'table' | 'conditions' | 'tasks' | 'design' | 'each'> {
  const each = (of: 'condition' | 'task'): string[] => [...new Set(table.rows.map((row) => row[of]))].filter(Boolean)
  const met = new Map<string, string>()
  const several = table.rows.some(({ participant, condition }) => {
    const before = met.get(participant)
    met.set(participant, condition)
    return before !== undefined && before !== condition
  })
  return { table, conditions: each('condition'), tasks: each('task'), design: several ? 'within-subjects' : before === 'groups' ? before : 'between-subjects', each: null }
}

/** A questionnaire without its hash. Studies set up before 12-28 kept a ready one without its source, which is part of its hash. */
function plain({ sha256: _, ...survey }: Survey & { sha256?: string }): Survey {
  const words = (one: Survey): string => JSON.stringify(one.items.map(({ id, text }) => [id, text]))
  const ready = READY.find(({ id, version }) => id === survey.id && version === survey.version)
  return ready && !survey.source && words(ready) === words(survey) ? ready : survey
}

/** What a study says so far: its plan, or the conditions that were typed for its sessions before it had one. */
export function setupOf(plan: StudyPlan | undefined, sessions: StudySession[]): StudySetup {
  const typed = [...new Set(sessions.map((row) => row.condition).reverse())].filter((name) => name !== null)
  const { conditions, participants, tasks, surveys } = plan ?? { conditions: typed }
  const table = plan?.local && participants?.table
  const compared = conditions.length > 1
  const setup: StudySetup = {
    id: plan?.studyId ?? crypto.randomUUID(), conditions: conditions[0] === EVERYONE && !compared ? [] : conditions, tasks: tasks?.map((task) => task.title) ?? [],
    planned: participants?.planned ?? null, design: !compared || !participants ? 'within-subjects' : participants.groups && !participants.arms ? 'groups' : participants.design, balanced: table ? true : participants?.counterbalanced ?? compared, each: null,
    table: table ? { file: table.file, rows: table.rows.map(({ participant, condition, taskId }) =>
      ({ participant, condition: condition === EVERYONE && !compared ? '' : condition, task: tasks?.find(({ id }) => id === taskId)?.title ?? '' })) } : null,
    questionnaires: surveys?.filter((survey) => !survey.answeredBy).map(plain)
      .map((survey) => survey.tasks ? { ...survey, tasks: survey.tasks.map((asked) => tasks?.find(({ id }) => id === asked)?.title ?? asked) } : survey) ?? [],
    results: surveys?.find((survey) => survey.id === RESULTS)?.items.map((item) => item.text) ?? [],
    pictures: plan?.pictures ?? null, recorders: plan?.recorders ?? null, sites: sitesOf(plan, sessions)
  }
  // StudyLoop leaves it out for one task in each of several conditions.
  const stated = participants?.tasksPerCondition ?? (compared && !plan?.local && participants?.design === 'within-subjects' ? 1 : null)
  return { ...setup, each: stated === tasksEach(setup) ? null : stated }
}

/** The IDs of tasks or results in the data: their words in small letters and digits, so that one means the same wherever it stands. */
function idsOf(titles: string[], gap: '-' | '_', most: number, nameless: string): string[] {
  const used = new Set<string>()
  return titles.map((title) => {
    const words = title.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().match(/[a-z0-9]+/g) ?? [nameless]
    const slug = words.join(gap).slice(0, most)
    let id = slug
    for (let n = 2; used.has(id); n++) id = `${slug}${gap}${n}`
    used.add(id)
    return id
  })
}

const taskIds = (tasks: string[]): string[] => idsOf(tasks, '-', 60, 'task')

/** The conditions or the tasks with other names, and what is asked or read with some of them only with those. */
export function withNames(setup: Pick<StudySetup, 'conditions' | 'tasks' | 'questionnaires'>, which: 'conditions' | 'tasks', next: string[]): Partial<StudySetup> {
  const before = setup[which]
  // Typed in its line, a name is another one; a line that comes or goes changes none of the others.
  const now = (name: string): string => before.length === next.length && !next.includes(name) ? next[before.indexOf(name)] ?? name : name
  const renamed = <T extends { conditions?: string[]; tasks?: string[] }>(part: T): T => part[which] ? { ...part, [which]: part[which].map(now) } : part
  return { [which]: next, questionnaires: setup.questionnaires.map((survey) => renamed({ ...survey, items: survey.items.map((item) => renamed(item)) })) }
}

/** What participants are asked and what the researcher enters, without the hashes. A result's ID names its column in the tables, where SPSS takes 64 characters. */
export function surveysOf({ conditions, tasks, questionnaires, results }: Pick<StudySetup, 'conditions' | 'tasks' | 'questionnaires' | 'results'>): Survey[] {
  const entered = idsOf(results, '_', 40, 'result')
  const ids = taskIds(tasks)
  // One whose conditions are gone is asked in all of them, and so with tasks.
  const some = (chosen: string[] | undefined, all: string[]): string[] | null => {
    const known = chosen?.filter((name) => all.includes(name)) ?? []
    return known.length && known.length < all.length ? known : null
  }
  return [
    ...questionnaires.map(({ conditions: compared, tasks: done, ...survey }) => {
      const [inThese, withThese] = [some(compared, conditions), some(done, tasks)]
      return { ...withConditions(survey, conditions), ...inThese && { conditions: inThese }, ...withThese && { tasks: withThese.map((name) => ids[tasks.indexOf(name)]) } }
    }),
    ...results.length ? [{ id: RESULTS, version: '1.0', title: 'Results', timing: 'post-task' as const, answeredBy: 'researcher' as const, scoring: 'none' as const, items: results.map((text, index) => ({ id: entered[index], text,
      scale: isQuestion(text) ? { min: 0, max: 1, step: 1, lowLabel: 'No', highLabel: 'Yes' } : { min: 0, max: highestIn(text), step: 0.01, lowLabel: 'Lowest', highLabel: 'Highest' } })) }] : []
  ]
}

/** The plan as StudyLoop would state it, without its hash and questionnaires. Null when nothing is set up. */
export function planOf(setup: StudySetup, title: string): Omit<StudyPlan, 'sha256' | 'surveys'> | null {
  const { table } = setup
  const compared = setup.conditions.length > 1
  const ids = taskIds(setup.tasks)
  if (!setup.planned && !setup.recorders && ![setup.conditions, setup.tasks, setup.questionnaires, setup.results, setup.pictures?.files ?? []].some((stated) => stated.length)) return null
  return {
    studyId: setup.id, title, protocolVersion: 7, local: true, conditions: setup.conditions.length ? setup.conditions : [EVERYONE],
    tasks: setup.tasks.map((name, index) => ({ id: ids[index], title: name })),
    participants: {
      design: compared && setup.design === 'within-subjects' ? setup.design : 'between-subjects',
      ...compared && setup.design === 'groups' ? { groups: true } : {},
      ...table ? { counterbalanced: false, table: { file: table.file, rows: table.rows.map(({ participant, condition, task }) =>
        ({ participant, condition: condition || EVERYONE, taskId: ids[setup.tasks.indexOf(task)] ?? '' })) } }
        : { counterbalanced: setup.balanced, tasksPerCondition: tasksEach(setup), ...setup.planned ? { planned: setup.planned } : {} }
    },
    ...setup.pictures ? { pictures: setup.pictures } : {}, ...setup.recorders ? { recorders: setup.recorders } : {}, ...setup.sites.length ? { sites: setup.sites } : {}
  }
}
