import { promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { StudyPlan } from '@shared/protocol'
import { readStudyLoop } from './protocol'

/** StudyLoop on this computer hands a study over with `studygaze://study?from=ADDRESS`. Any page can hold such a link, so
 * the address has to be a study on this computer. */
const STUDY = /^http:\/\/127\.0\.0\.1:\d+\/studies\/[\w.%-]+$/

export const linkIn = (args: string[]): string | undefined => args.find((arg) => arg.startsWith('studygaze:'))

export function addressIn(link: string): string {
  const address = new URL(link).searchParams.get('from') ?? ''
  if (!STUDY.test(address)) throw new Error('This link doesn’t come from StudyLoop on this computer.')
  return address
}

async function inFolder<T>(work: (folder: string) => Promise<T>): Promise<T> {
  const folder = await fs.mkdtemp(join(tmpdir(), 'studygaze-'))
  try {
    return await work(folder)
  } finally {
    await fs.rm(folder, { recursive: true, force: true })
  }
}

export async function studyFrom(address: string): Promise<StudyPlan> {
  const answer = await fetch(`${address}/study-file`).catch(() => null)
  if (!answer?.ok) throw new Error('StudyLoop didn’t hand the study over. Open the study there and try again.')
  return inFolder(async (folder) => {
    await fs.writeFile(join(folder, 'study.yaml'), await answer.text())
    return readStudyLoop(join(folder, 'study.yaml'))
  })
}

/** Whether StudyLoop is open and still has the study. */
export const isThere = async (address: string): Promise<boolean> => (await fetch(`${address}/status`).catch(() => null))?.ok ?? false

/** Gives StudyLoop the export that `write` writes, and says what became of it. What is there already isn't added twice. */
export const sendTo = (address: string, write: (file: string) => Promise<string>): Promise<string> => inFolder(async (folder) => {
  const file = join(folder, 'studygaze.json')
  const said = await write(file)
  const body = new FormData()
  body.append('file', new Blob([await fs.readFile(file)]), 'studygaze.json')
  const answer = await fetch(`${address}/recordings`, { method: 'POST', body }).catch(() => null)
  const done = await answer?.json().catch(() => null) ?? {}
  if (!answer?.ok) throw new Error(`StudyLoop didn’t take the sessions. ${typeof done.detail === 'string' ? done.detail : 'Try again.'}`)
  const there = [done.added, done.updated, done.alreadyHere].flat().length
  return [`${there} ${there === 1 ? 'session is' : 'sessions are'} in StudyLoop`, ...said.split('\n').slice(1),
    ...done.leftOut.map((one: { session: string; reason: string }) => `note: ${one.session} was left out. ${one.reason}`)].join('\n')
})
