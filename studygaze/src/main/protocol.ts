import { createHash } from 'node:crypto'
import { promises as fs } from 'node:fs'
import { basename } from 'node:path'
import { loadAll, JSON_SCHEMA } from 'js-yaml'
import { checkedPlan, type StudyPlan } from '@shared/protocol'
import type { Survey } from '@shared/questionnaire/model'
import type { Questionnaire } from '@shared/questionnaires'
import { assign } from '@shared/schedule'

const limit = 2_000_000

/** What StudyCode records or runs. */
const STUDYCODE = ['tern', 'kite', 'metrics', 'agentCapture', 'taskHarness']

/** Whether participants join with a link and work with StudyCode, which then asks the questionnaires: `gives_links` in
 * StudyLoop's protocol/capture.py. */
const linked = ({ recorders, ...instruments }: Record<string, unknown> = {}): boolean =>
  !Array.isArray(recorders) || !recorders.length || STUDYCODE.some((name) => name in instruments)

/** StudyLoop's content_hash: SHA-256 of the JSON with its keys sorted and no spaces.
 * YAML's 1.0 reads as 1 here and as 1.0 there; StudyLoop's builder writes whole numbers without a point. */
export function contentHash(value: unknown): string {
  const sorted = JSON.stringify(value, (_, item) => item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : 1)) : item)
  return createHash('sha256').update(sorted).digest('hex')
}

/** A questionnaire's own hash, by which StudyLoop knows its answers. Every language asks the same questions. */
export const surveyHash = ({ translations: _, ...survey }: Survey): string => contentHash(survey)

/** The questionnaires StudyGaze asks: those of a study it records without StudyCode. */
function questionnaires(instruments: Record<string, unknown> = {}): Questionnaire[] | undefined {
  const { surveys } = instruments
  if (!Array.isArray(surveys) || linked(instruments)) return undefined
  return surveys.map(({ contentHash: _, ...survey }) => ({ ...survey, sha256: surveyHash(survey) }))
}

/** The AI chats StudyBrowser reads, by the names people give them. Claude Code is none: it works in a terminal. */
const CHATS: [RegExp, string][] = [[/chat ?gpt/i, 'chatgpt.com'], [/\bclaude\b(?! code)/i, 'claude.ai']]

/** The websites of the chats a study names, or of all of them where it counts prompts and names no AI. */
function chatSites({ aiAccess }: StudyPlan, measures: unknown): string[] {
  const names = Object.values(aiAccess?.conditions ?? {}).flatMap(({ allowedTools }) => allowedTools ?? []).join('\n')
  const prompts = JSON.stringify(measures ?? []).includes('"session.aiPrompts"')
  return CHATS.filter(([name]) => names ? name.test(names) : prompts).map(([, site]) => site)
}

/** The conditions of each group of people, where only the first of two factors is something everyone does both of: `arms` in
 * StudyLoop's protocol/assignment.py. */
const splitBy = ([first, second]: string[][]): string[][] => second.map((level) => first.map((own) => `${own} + ${level}`))

/** Everyone's sessions, where StudyLoop gave each participant's condition with their link: it can't be computed here. */
function drawnTable(plan: StudyPlan, drawn: Record<string, string>, file: string): StudyPlan {
  const rows = Object.entries(drawn).flatMap(([participant, condition]) => assign(plan, Number(participant.slice(1)) - 1, condition)
    .map(({ taskId, condition }) => ({ participant, condition, taskId: plan.tasks.length ? taskId : '' })))
  return checkedPlan({ ...plan, participants: { ...plan.participants!, table: { file, rows } } })
}

export async function readStudyLoop(path: string): Promise<StudyPlan> {
  const stat = await fs.stat(path)
  if (!stat.isFile()) throw new Error('Choose a study file exported from StudyLoop.')
  if (stat.size > limit) throw new Error('The study file is larger than 2 MB.')
  const content = await fs.readFile(path, 'utf8')
  let documents
  try {
    documents = loadAll(content, null, { schema: JSON_SCHEMA }) as [Partial<StudyPlan> & {
      study?: { id: string; title: string }
      factors?: string[][]
      aiAccess?: { conditions?: Record<string, { agent?: unknown }> }
      instruments?: { recorders?: string[] } & Record<string, unknown>
      measures?: unknown
    }, { drawnConditions?: Record<string, string> }?]
  } catch {
    throw new Error('Could not read the study file. Export it from StudyLoop again.')
  }
  const [raw, after] = documents
  if (!raw?.study || !raw.protocolVersion || !raw.conditions) throw new Error('Expected a StudyLoop protocol.')
  const agents = Object.fromEntries(Object.entries(raw.aiAccess?.conditions ?? {})
    .filter(([, policy]) => policy?.agent !== undefined).map(([name, policy]) => [name, policy.agent]))
  const split = raw.participants && 'secondFactor' in raw.participants && raw.factors
  const plan = checkedPlan({ studyId: raw.study.id, title: raw.study.title, conditions: raw.conditions,
    protocolVersion: raw.protocolVersion, aiAccess: raw.aiAccess, controlConditions: raw.controlConditions, tasks: raw.tasks ?? [], participants: split ? { ...raw.participants!, arms: splitBy(split) } : raw.participants, recorders: raw.instruments?.recorders,
    surveys: questionnaires(raw.instruments), linked: linked(raw.instruments) || undefined, agents: Object.keys(agents).length ? agents as StudyPlan['agents'] : undefined,
    // Of the protocol alone, by which StudyLoop knows its versions: it stays the same as participants are added.
    sha256: createHash('sha256').update(after ? content.slice(0, content.lastIndexOf('\n---\n') + 1) : content).digest('hex') })
  const sites = plan.recorders?.includes('browser') ? chatSites(plan, raw.measures) : []
  if (sites.length) plan.sites = sites
  return after?.drawnConditions ? drawnTable(plan, after.drawnConditions, basename(path)) : plan
}
