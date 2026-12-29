import { promises as fs } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { checkedPlan, checkedText, type StudyPlan } from '@shared/protocol'
import { PARTICIPANT_ID, SESSION_ID, type OpenStudy, type StudySession } from '@shared/study'
import { listStudySessions } from './study-files'
import { writeWhole } from './whole'

/*
 * A study is a folder: its participants' folders (P01, P02 …) and a study.json with its name and its plan.
 * It is StudyTrace's --root, so two studies can both have a P01. A folder recorded before studies had one of their own
 * has no study.json; its sessions say what it is, and nothing is written into it until the researcher changes something.
 */

const STUDY_FILE = 'study.json'

/** Nothing when the folder has no study.json; a damaged one is an error, so it is never written over. */
async function saved(folder: string): Promise<Record<string, unknown>> {
  const file = join(folder, STUDY_FILE)
  try {
    const raw: unknown = JSON.parse(await fs.readFile(file, 'utf8'))
    if (raw && typeof raw === 'object' && !Array.isArray(raw)) return raw as Record<string, unknown>
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return {}
  }
  throw new Error('study.json can’t be read. Restore it, or move it out of the study’s folder.')
}

function attempt<T>(read: () => T): T | undefined {
  try { return read() } catch { return undefined }
}

/** The study in a folder, from its study.json or, without one, from its newest session. */
export async function readStudy(folder: string, sessions: StudySession[]): Promise<OpenStudy> {
  let problem: string | undefined
  const file = await saved(folder).catch((error: Error) => { problem = error.message; return {} as Record<string, unknown> })
  // No plan and none stated: a study recorded before it had a file. One that was emptied in Setup says null.
  const plan = file.plan ? attempt(() => checkedPlan(file.plan as StudyPlan)) : problem || file.plan === null ? undefined : sessions.find((row) => row.plan)?.plan
  if (file.plan && !plan) problem = 'The study’s setup in study.json can’t be read. Import it from StudyLoop again, or restore the file.'
  const name = attempt(() => checkedText(file.name, 'study name')) ?? plan?.title ??
    sessions.find((row) => row.studyName)?.studyName ?? basename(folder)
  return { folder, name, ...(plan ? { plan } : {}), ...(problem ? { problem } : {}) }
}

/** Changes what study.json says and keeps the rest of it. */
export async function writeStudy(folder: string, changes: { name?: string; plan?: StudyPlan | null }): Promise<void> {
  const next = { format: 'studygaze-study', version: 1, ...await saved(folder), ...JSON.parse(JSON.stringify(changes)) }
  try {
    await writeWhole(join(folder, STUDY_FILE), JSON.stringify(next, null, 2) + '\n')
  } catch (error) {
    throw new Error(`Could not save the study. ${String(error)}`)
  }
}

export const isFolder = (path: string): Promise<boolean> => fs.stat(path).then((stat) => stat.isDirectory(), () => false)
export const hasStudyFile = (folder: string): Promise<boolean> => fs.access(join(folder, STUDY_FILE)).then(() => true, () => false)

/** The study a chosen folder belongs to: a participant's or a session's folder stands for the study above it. */
export async function studyAt(path: string): Promise<string> {
  const name = basename(path)
  const folder = SESSION_ID.test(name) ? dirname(dirname(path)) : PARTICIPANT_ID.test(name) ? dirname(path) : path
  if (await hasStudyFile(folder) || (await listStudySessions(folder)).length) return folder
  throw new Error('No study in that folder. Choose the folder that holds the participants’ folders, such as P01.')
}
