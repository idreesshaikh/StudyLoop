import { checkedQuestionnaires, type Questionnaire } from './questionnaires'
import { PARTICIPANT_ID } from './study'

/** StudyLoop's aiAccess.conditions.<name>.agent: the AI a condition provides and requests. It is never a check. */
interface AgentSetup {
  channel?: 'none' | 'browser-chat' | 'terminal' | 'ide-extension'
  model?: string
  reasoning?: 'on' | 'off' | 'default'
}

interface AccessRule {
  aiAllowed: boolean
  allowedTools?: string[]
  enforcement: string[]
  verification: string[]
}

/** What a picture is called in the data: its file's name without the ending, after the folders it is in. */
export const trialOf = (file: string): string => file.replace(/\.(png|jpe?g)$/i, '').replace(/\s+/g, ' ').trim().normalize('NFC')

/** Pictures the app shows while it records, one after another over the whole screen. */
export interface Pictures {
  /** Their folder in the study's own `pictures`. */
  folder: string
  /** In the order of their names. One in a folder, “Bold/Tides/1.png”, is only for the condition and the task its folders are named after. */
  files: string[]
  /** How long each one stays. Null waits for the participant to press the space bar. */
  seconds: number | null
  /** Whether each session draws an order of its own. */
  random: boolean
}

/** The Finder writes “/” in a folder's name as “:” on the drive. */
const called = (name: string): string => name.normalize('NFC').replace(/:/g, '/').replace(/\s+/g, ' ').trim().toLowerCase()
export const foldersOf = (file: string): string[] => file.split('/').slice(0, -1)
/** The pictures that are for all of these conditions and tasks: every folder they are in is named after one. */
export function picturesFor(files: string[], names: (string | null | undefined)[]): string[] {
  const theirs = names.map((name) => called(name ?? ''))
  return files.filter((file) => foldersOf(file).every((folder) => theirs.includes(called(folder))))
}
/** The pictures one session shows. */
export const picturesOf = ({ plan, condition, taskId }: { plan?: StudyPlan; condition?: string | null; taskId?: string | null }): string[] =>
  picturesFor(plan?.pictures?.files ?? [], [condition, plan?.tasks.find((task) => task.id === taskId)?.title])

export interface StudyPlan {
  aiAccess?: { conditions: Record<string, AccessRule>; deviationStrategy: string }
  /** The conditions in which people work without AI, by StudyLoop's name for them. */
  controlConditions?: string[]
  studyId: string
  title: string
  protocolVersion: number
  sha256: string
  conditions: string[]
  tasks: { id: string; title: string; conditions?: string[] }[]
  /** Absent in protocols that don't state a design, and in plans saved before the schedule check. */
  participants?: {
    design: 'within-subjects' | 'between-subjects'
    counterbalanced: boolean
    /** The conditions are groups people belong to already, such as novices and experts: nobody draws them. */
    groups?: true
    /** The conditions of each group of people, where each person does several of them but not all, such as both tools as a novice. */
    arms?: string[][]
    /** How many participants the study is to have. */
    planned?: number
    tasksPerCondition?: number
    /** Where the study runs, such as its labs. New Session asks for one of several. */
    places?: string[]
    /** The researcher's own schedule, instead of a computed one: a row for each session, in each participant's order. */
    table?: { file: string; rows: { participant: string; condition: string; taskId: string }[] }
  }
  agents?: Record<string, AgentSetup>
  /** What the study records besides the screen (instruments.recorders, protocol 7): some of OWN_RECORDERS, or a connected recorder's name. Absent until somebody says. */
  recorders?: string[]
  /** The websites the browser is recorded on, as host names. */
  sites?: string[]
  /** What sets each condition apart, factor by factor, e.g. { hint: 'confirming' }. The participant never sees it. */
  levels?: Levels
  /** The questionnaires StudyGaze asks. Absent when StudyCode asks them, in VS Code. */
  surveys?: Questionnaire[]
  /** They lie in the study's folder, so they are chosen in this app, also for a study from StudyLoop. */
  pictures?: Pictures
  /** Set up in this app, not in StudyLoop: no website knows the study. */
  local?: true
  /** StudyCode records too, so participants join with a link from StudyLoop, which knows their condition. Otherwise this app gives it out. */
  linked?: true
}

/** The recorders outside this app that it knows, by StudyLoop's names. A Mac offers those switched on in its Settings. */
export const EXTENSIONS = ['browser', 'intellij', 'vscode', 'agents'] as const

/** What this app starts, reads and checks itself. Any other recorder describes itself when it connects. */
export const OWN_RECORDERS = ['gaze', ...EXTENSIONS] as const

/** A host name; a page of one's own on this Mac is at localhost. */
export const SITE = /^(localhost|([a-z0-9][a-z0-9-]*\.)+[a-z0-9-]+)$/

const agentChoices = {
  channel: ['none', 'browser-chat', 'terminal', 'ide-extension'],
  reasoning: ['on', 'off', 'default']
} as const
const FACTOR = /^[A-Za-z][A-Za-z0-9_-]{0,39}$/

function record(raw: unknown, what: string): Record<string, unknown> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error(`Invalid StudyLoop ${what}.`)
  return raw as Record<string, unknown>
}

type Levels = Record<string, Record<string, string>>

/** A key's own value: a condition may be called "constructor" or "__proto__", so no lookup may reach the prototype. */
export function own<T>(map: Record<string, T> | undefined, key: string): T | undefined {
  return map && Object.hasOwn(map, key) ? map[key] : undefined
}

function put<T>(map: Record<string, T>, key: string, value: T): void {
  Object.defineProperty(map, key, { value, enumerable: true, writable: true, configurable: true })
}

/** Adds each condition's levels, factor by factor, to ``levels``. */
function checkedLevels(raw: unknown, conditions: string[], levels: Levels = {}): Levels {
  for (const [condition, value] of Object.entries(raw === undefined ? {} : record(raw, 'condition levels'))) {
    if (!conditions.includes(condition)) throw new Error('Condition levels name an unknown condition.')
    for (const [factor, level] of Object.entries(record(value, 'condition levels'))) {
      if (!FACTOR.test(factor)) throw new Error('Invalid StudyLoop factor name.')
      put(levels, condition, { ...own(levels, condition), [factor]: checkedText(level, `level of ${factor}`, 80) })
    }
  }
  return levels
}

/** The AI setup per condition. Any other field is the condition's own level, as older protocols put it there. */
function checkedAgents(raw: unknown, conditions: string[], levels: Levels): Record<string, AgentSetup> | undefined {
  if (raw === undefined || raw === null) return undefined
  const agents: Record<string, AgentSetup> = {}
  for (const [condition, value] of Object.entries(record(raw, 'agent settings'))) {
    if (!conditions.includes(condition)) throw new Error('Agent settings name an unknown condition.')
    const setup: AgentSetup = {}
    for (const [field, item] of Object.entries(record(value, 'agent settings'))) {
      if (field === 'model') setup.model = checkedText(item, 'agent model', 120)
      else if (Object.hasOwn(agentChoices, field)) {
        if (!(agentChoices[field as keyof typeof agentChoices] as readonly unknown[]).includes(item)) throw new Error(`Invalid StudyLoop agent ${field}.`)
        Object.assign(setup, { [field]: item })
      } else checkedLevels({ [condition]: { [field]: item } }, conditions, levels)
    }
    put(agents, condition, setup)
  }
  return Object.keys(agents).length ? agents : undefined
}

/** One line a researcher can read before the session, e.g. "Terminal agent, qwen3-8b, reasoning off". */
export function agentSummary(setup: AgentSetup | undefined): string | null {
  if (!setup) return null
  const channel = { none: 'No AI agent', 'browser-chat': 'Browser chat', terminal: 'Terminal agent', 'ide-extension': 'IDE extension' }
  const parts = [
    setup.channel && channel[setup.channel],
    setup.model,
    setup.reasoning && setup.reasoning !== 'default' && `reasoning ${setup.reasoning}`
  ].filter(Boolean)
  return parts.length ? parts.join(', ') : null
}

export function checkedText(value: unknown, label: string, limit = 240): string {
  // Characters, not UTF-16 units, and no control or line-separator characters of any kind.
  if (typeof value !== 'string' || !value.trim() || [...value.trim()].length > limit || /[\p{Cc}\u2028\u2029]/u.test(value)) {
    throw new Error(`Invalid ${label}. Use 1 to ${limit} characters on one line.`)
  }
  return value.trim()
}

function choices(raw: unknown): string[] {
  if (!Array.isArray(raw) || !raw.length || raw.length > 500) throw new Error('Invalid StudyLoop conditions.')
  const names = raw.map(item => checkedText(item, 'condition', 80))
  // Café typed in two Unicode forms is one condition.
  if (new Set(names.map(name => name.normalize('NFC'))).size !== names.length) throw new Error('Duplicate condition in protocol.')
  return names
}

function accessRules(raw: StudyPlan['aiAccess'], conditions: string[]): StudyPlan['aiAccess'] {
  if (raw === undefined) return undefined
  if (!raw?.conditions || typeof raw.conditions !== 'object' || Array.isArray(raw.conditions) ||
      !Object.keys(raw.conditions).length || !['itt', 'per-protocol', 'as-treated', 'exclusion'].includes(raw.deviationStrategy)) {
    throw new Error('Invalid StudyLoop AI access policy.')
  }
  function channels(value: unknown, allowed: string[]): string[] {
    const names = choices(value)
    if (names.some(name => !allowed.includes(name))) throw new Error('Unknown AI access check.')
    return names
  }
  const rules = Object.entries(raw.conditions).map(([name, rule]) => {
    if (!conditions.includes(name) || typeof rule?.aiAllowed !== 'boolean') throw new Error('Invalid AI access condition.')
    if (rule.allowedTools !== undefined && !Array.isArray(rule.allowedTools)) throw new Error('Invalid AI tool list.')
    return [name, {
      aiAllowed: rule.aiAllowed,
      enforcement: channels(rule.enforcement, ['none', 'instruction', 'locked-environment', 'screen-recording', 'proctor']),
      verification: channels(rule.verification, ['none', 'self-report', 'ide-telemetry', 'agent-hooks', 'screen-recording', 'proctor']),
      ...(rule.allowedTools ? { allowedTools: rule.allowedTools.map(tool => checkedText(tool, 'allowed tool')) } : {})
    }] as const
  })
  return { conditions: Object.fromEntries(rules), deviationStrategy: raw.deviationStrategy }
}

function checkedDesign(raw: StudyPlan['participants'], conditions: string[], tasks: StudyPlan['tasks']): StudyPlan['participants'] {
  if (raw === undefined) return undefined
  if (!['within-subjects', 'between-subjects'].includes(raw?.design) || typeof raw.counterbalanced !== 'boolean') {
    throw new Error('Invalid StudyLoop participant design.')
  }
  const { planned, tasksPerCondition: each, arms } = raw
  const places = raw.places === undefined ? undefined : choices(raw.places)
  if (planned !== undefined && (!Number.isInteger(planned) || planned < 1)) throw new Error('Invalid number of participants in the StudyLoop protocol.')
  if (each !== undefined && (!Number.isInteger(each) || each < 1 || each > 60)) throw new Error('Invalid StudyLoop tasks per condition.')
  if (arms !== undefined && (raw.design !== 'within-subjects' || !Array.isArray(arms) || arms.some((own) => !Array.isArray(own) || own.length !== arms[0].length) ||
      String([...arms.flat()].sort()) !== String([...conditions].sort()))) throw new Error('Invalid groups in the StudyLoop protocol.')
  const table = raw.table && { file: checkedText(raw.table.file, 'table name'), rows: raw.table.rows.map(({ participant, condition, taskId }) => {
    if (!PARTICIPANT_ID.test(participant) || !conditions.includes(condition) || !(tasks.length ? tasks.some(({ id }) => id === taskId) : taskId === '')) {
      throw new Error('The schedule’s table names something the study doesn’t have.')
    }
    return { participant, condition, taskId }
  }) }
  return { design: raw.design, counterbalanced: raw.counterbalanced, ...(raw.groups ? { groups: true } : {}), ...(arms ? { arms } : {}), ...(planned ? { planned } : {}), ...(each ? { tasksPerCondition: each } : {}), ...(places ? { places } : {}), ...(table ? { table } : {}) }
}

/** What sets the condition apart, for the researcher, e.g. "hint: confirming, Terminal agent". */
export function assignmentSummary(plan: StudyPlan, condition: string): string {
  return [...Object.entries(own(plan.levels, condition) ?? {}).map(([factor, level]) => `${factor}: ${level}`), agentSummary(own(plan.agents, condition))]
    .filter(Boolean).join(', ')
}

export function checkedPictures(raw: Pictures): Pictures {
  const name = (value: unknown): string => {
    const text = checkedText(value, 'picture name')
    if (/^\.|[/\\]/.test(text) || text !== value) throw new Error('Invalid picture name.')
    return text
  }
  const { seconds } = raw
  if (!Array.isArray(raw.files) || !raw.files.length || raw.files.length > 2000 || typeof raw.random !== 'boolean') throw new Error('Invalid pictures.')
  if (seconds !== null && !(typeof seconds === 'number' && seconds >= 0.1 && seconds <= 3600)) throw new Error('Show each picture for 0.1 to 3,600 seconds.')
  const inFolders = (value: unknown): string => {
    const parts = String(value).split('/')
    if (parts.length > 3) throw new Error('Invalid picture name.')
    return parts.map(name).join('/')
  }
  return { folder: name(raw.folder), files: raw.files.map(inFolders), seconds, random: raw.random }
}

export function checkedPlan(raw: StudyPlan): StudyPlan {
  if (!Number.isInteger(raw?.protocolVersion) || raw.protocolVersion < 1 || raw.protocolVersion > 7 ||
      typeof raw.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(raw.sha256) ||
      !Array.isArray(raw.tasks) || raw.tasks.length > 500) throw new Error('Unsupported StudyLoop protocol.')
  const conditions = choices(raw.conditions)
  const tasks = raw.tasks.map(task => {
    const id = checkedText(task?.id, 'task ID')
    const title = checkedText(task?.title, 'task title')
    const allowed = task.conditions === undefined ? undefined : choices(task.conditions)
    if (allowed?.some(c => !conditions.includes(c))) throw new Error('Task references an unknown condition.')
    return { id, title, conditions: allowed }
  })
  if (new Set(tasks.map(t => t.id)).size !== tasks.length) throw new Error('Duplicate task ID in protocol.')
  const levels = checkedLevels(raw.levels, conditions)
  const agents = checkedAgents(raw.agents, conditions, levels)
  const aiAccess = accessRules(raw.aiAccess, conditions)
  const controls = raw.controlConditions === undefined ? [] : choices(raw.controlConditions)
  if (controls.some(name => !conditions.includes(name))) throw new Error('A condition without AI is not one of the study’s.')
  const participants = checkedDesign(raw.participants, conditions, tasks)
  const recorders = raw.recorders
  if (recorders !== undefined && (!Array.isArray(recorders) || recorders.length > 12 ||
      recorders.some(name => typeof name !== 'string' || !/^[a-z][a-z0-9-]{1,39}$/.test(name)))) {
    throw new Error('Invalid StudyLoop recorders.')
  }
  const { sites } = raw
  if (sites !== undefined && (!Array.isArray(sites) || sites.length > 100 || sites.some(site => typeof site !== 'string' || !SITE.test(site)))) {
    throw new Error('Name each website by its address, such as wikipedia.org.')
  }
  const surveys = checkedQuestionnaires(raw.surveys, conditions, tasks.map(({ id }) => id))
  return { studyId: checkedText(raw.studyId, 'study ID'), title: checkedText(raw.title, 'study title'),
    protocolVersion: raw.protocolVersion, sha256: raw.sha256, conditions, tasks, ...(participants ? { participants } : {}),
    ...(aiAccess ? { aiAccess } : {}), ...(controls.length ? { controlConditions: controls } : {}), ...(agents ? { agents } : {}),
    ...(recorders ? { recorders: [...new Set(recorders)] } : {}), ...(sites?.length ? { sites } : {}), ...(Object.keys(levels).length ? { levels } : {}),
    ...(surveys.length ? { surveys } : {}), ...(raw.pictures ? { pictures: checkedPictures(raw.pictures) } : {}), ...(raw.local === true ? { local: true } : {}), ...(raw.linked === true ? { linked: true } : {}) }
}

/** Whether people work without AI in this condition. */
export const withoutAi = (plan: StudyPlan | undefined, condition: string | null): boolean => condition !== null &&
  (own(plan?.aiAccess?.conditions, condition)?.aiAllowed === false || Boolean(plan?.controlConditions?.includes(condition)))

export function checkAssignment(plan: StudyPlan, taskId: string | undefined, condition: string | null): void {
  const task = plan.tasks.find(t => t.id === taskId)
  if ((plan.tasks.length || taskId) && !task) throw new Error('Choose one of the study’s tasks.')
  if (!condition || !(task?.conditions ?? plan.conditions).includes(condition)) {
    throw new Error('Choose a condition this task allows.')
  }
}
