import { promises as fs } from 'node:fs'
import { basename, join } from 'node:path'
import { PARTICIPANT_ID, SESSION_ID, type Area, type StudyIds } from '@shared/study'
import { ASSIGNMENT } from './study-files'
import { writeWhole } from './whole'

const FILE = 'areas.json'

/** What the window drew, field by field. StudyTrace checks the sizes and times when it measures. */
export function checkedAreas(value: unknown): Area[] {
  if (!Array.isArray(value) || value.length > 2000) throw new Error('That is more areas than can be kept.')
  return value.map((item) => {
    const { name, x, y, width, height, from_ms, to_ms, app, trial } = (item ?? {}) as Area
    if (typeof name !== 'string' || !name.trim() || name.length > 80) throw new Error('An area needs a name of up to 80 characters.')
    if (![x, y, width, height, from_ms ?? 0, to_ms ?? 0].every((number) => Number.isFinite(number) && number >= 0)) throw new Error(`“${name}” has no place on the screen.`)
    return { name: name.trim(), x, y, width, height, ...from_ms != null && { from_ms }, ...to_ms != null && { to_ms }, ...typeof app === 'string' && { app }, ...typeof trial === 'string' && { trial } }
  })
}

/** The areas of a session, or of the study's pictures, by the folder they are in. */
export async function readAreas(directory: string): Promise<Area[]> {
  const text = await fs.readFile(join(directory, FILE), 'utf8').catch((error: NodeJS.ErrnoException) => {
    if (error.code === 'ENOENT') return '{"areas":[]}'
    throw error
  })
  try {
    return checkedAreas(JSON.parse(text)?.areas)
  } catch (error) {
    throw new Error(`${FILE} in the folder “${basename(directory)}” can’t be read. ${(error as Error).message}`)
  }
}

/** Without areas there is no file, as before the first was drawn. `from` is the session they are a copy of, until someone changes them. */
export const writeAreas = (directory: string, areas: Area[], from?: string): Promise<void> =>
  areas.length ? writeWhole(join(directory, FILE), JSON.stringify({ from, areas }, null, 2) + '\n') : fs.rm(join(directory, FILE), { force: true })

const about = async (directory: string): Promise<{ taskId?: string; condition?: string | null }> =>
  fs.readFile(join(directory, ASSIGNMENT), 'utf8').then((text) => JSON.parse(text) ?? {}, () => ({}))

async function everySession(root: string): Promise<StudyIds[]> {
  const folders = async (path: string, named: RegExp): Promise<string[]> => (await fs.readdir(path).catch(() => [])).filter((name) => named.test(name))
  return (await Promise.all((await folders(root, PARTICIPANT_ID)).map(async (participant) =>
    (await folders(join(root, participant), SESSION_ID)).map((session) => ({ participant, session }))))).flat()
}

/** The session whose areas were drawn last, of the same task, or else of the same condition: where someone saw the same things, or much the same. */
export async function lastDrawn(root: string, ids: StudyIds): Promise<StudyIds | null> {
  const drawn = (await Promise.all((await everySession(root)).map(async (other) => {
    const stat = await fs.lstat(join(root, other.participant, other.session, FILE)).catch(() => null)
    return stat?.isFile() ? [{ other, at: stat.mtimeMs }] : []
  }))).flat().sort((a, b) => b.at - a.at)
  const mine = await about(join(root, ids.participant, ids.session))
  const theirs = await Promise.all(drawn.map(({ other }) => about(join(root, other.participant, other.session))))
  const at = theirs.findIndex(({ taskId }) => taskId === mine.taskId)
  return drawn[at < 0 ? theirs.findIndex(({ condition }) => condition && condition === mine.condition) : at]?.other ?? null
}

/** The areas that were there all along. When the others were differs from session to session. */
const lasting = (areas: Area[]): Area[] => areas.filter(({ from_ms, to_ms }) => from_ms === undefined && to_ms === undefined)
const nameOf = ({ participant, session }: StudyIds): string => `${participant}/${session}`

/**
 * The other sessions of the same task and condition that can take these areas: with gaze, and without areas or with an
 * older copy of these. Areas that were drawn or changed there stay.
 */
export async function takers(root: string, ids: StudyIds, areas: Area[]): Promise<StudyIds[]> {
  const wanted = lasting(areas)
  if (!wanted.length) return []
  const mine = await about(join(root, ids.participant, ids.session))
  const found = await Promise.all((await everySession(root)).filter((other) => nameOf(other) !== nameOf(ids)).map(async (other) => {
    const directory = join(root, other.participant, other.session)
    const theirs = await about(directory)
    if (theirs.taskId !== mine.taskId || (theirs.condition ?? null) !== (mine.condition ?? null)) return []
    if (!await fs.access(join(directory, 'gaze', 'gaze.h5')).then(() => true, () => false)) return []
    const takes = await fs.readFile(join(directory, FILE), 'utf8').then((text) => {
      const saved = JSON.parse(text)
      return saved.from === nameOf(ids) && JSON.stringify(saved.areas) !== JSON.stringify(wanted)
    }).catch((error: NodeJS.ErrnoException) => error.code === 'ENOENT')
    return takes ? [other] : []
  }))
  return found.flat()
}

/** Copies a session's areas to one, or to every one that can take them, and says what the researcher should know. */
export async function copyAreas(root: string, from: StudyIds, to?: StudyIds): Promise<string | null> {
  const areas = await readAreas(join(root, from.participant, from.session))
  const sessions = to ? [to] : await takers(root, from, areas)
  const copied = lasting(areas)
  for (const { participant, session } of sessions) await writeAreas(join(root, participant, session), copied, nameOf(from))
  const left = [...new Set(areas.map((area) => area.name))].filter((name) => !copied.some((area) => area.name === name))
  return [to ? '' : `Copied to ${sessions.length} ${sessions.length === 1 ? 'session' : 'sessions'}.`,
    left.length ? `${left.map((name) => `“${name}”`).join(', ')} had a time of ${left.length === 1 ? 'its' : 'their'} own, so draw ${left.length === 1 ? 'it' : 'them'} ${to ? 'here' : 'there'}.` : ''
  ].filter(Boolean).join(' ') || null
}
