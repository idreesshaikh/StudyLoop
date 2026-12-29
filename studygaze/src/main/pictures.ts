import { promises as fs } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { checkedPictures, trialOf, type Pictures } from '@shared/protocol'
import { drawn } from '@shared/schedule'
import type { Box } from '@shared/study'
import { cellsOf } from '@shared/questionnaire/table'
import { isFolder } from './studies'

/*
 * Pictures a study shows its participants. They are copied into the study, one folder for each choice, so that a
 * recorded session's pictures stay as its participant saw them. What was shown when goes into the session's
 * trials.csv, the table that any other experiment writes.
 */

const FOLDER = 'pictures'
const PICTURE = /\.(png|jpe?g)$/i
const SIGNATURES = ['89504e47', 'ffd8ff']
export const TRIALS = 'trials.csv'

export const pictureAt = (study: string, folder: string, file: string): string => {
  checkedPictures({ folder, files: [file], seconds: null, random: false })
  return join(study, FOLDER, folder, file)
}
export const pictureFolder = (study: string, folder: string): string => dirname(pictureAt(study, folder, 'a.png'))

/** Copies the chosen pictures, or those in the chosen folder and two levels of folders inside it, into the study. */
export async function addPictures(study: string, chosen: string[]): Promise<Pick<Pictures, 'folder' | 'files'>> {
  const whole = chosen.length === 1 && await isFolder(chosen[0])
  const from = whole ? chosen[0] : dirname(chosen[0])
  const inside = async (path: string, depth: number): Promise<string[]> => {
    if (!await isFolder(join(from, path))) return [path]
    if (depth > 2) return []
    const names = (await fs.readdir(join(from, path))).filter((name) => !name.startsWith('.'))
    return (await Promise.all(names.map((name) => inside(join(path, name), depth + 1)))).flat()
  }
  const visible = whole ? await inside('', 0) : (await Promise.all(chosen.map((path) => inside(basename(path), 1)))).flat()
  const files = visible.filter((name) => PICTURE.test(name)).sort(new Intl.Collator('en', { numeric: true }).compare)
  const other = visible.find((name) => /\.(heic|heif|webp|gif|tiff?|bmp|svg|avif|pdf)$/i.test(name))
  if (other) throw new Error(`“${other}” is neither PNG nor JPEG. Export it as one of them first.`)
  if (!files.length) throw new Error(`There are no PNG or JPEG pictures in “${basename(from)}”.`)
  const names = files.map(trialOf)
  const twice = names.find((name, index) => names.indexOf(name) !== index)
  if (twice !== undefined) throw new Error(`Two pictures are called “${twice}”. Rename one, or the data can’t tell them apart.`)
  for (const file of files) {
    const handle = await fs.open(join(from, file))
    const start = await handle.read(Buffer.alloc(4), 0, 4, 0).then(({ buffer }) => buffer.toString('hex')).finally(() => handle.close())
    if (!SIGNATURES.some((signature) => start.startsWith(signature))) throw new Error(`“${file}” can’t be read as a picture.`)
  }

  const name = basename(from).replace(/^\.+/, '') || 'Pictures'
  let folder = name
  for (let n = 2; await isFolder(join(study, FOLDER, folder)); n++) folder = `${name} ${n}`
  checkedPictures({ folder, files, seconds: null, random: false })
  const to = join(study, FOLDER, folder)
  try {
    for (const file of files) {
      await fs.mkdir(dirname(join(to, file)), { recursive: true, mode: 0o700 })
      await fs.copyFile(join(from, file), join(to, file))
    }
  } catch (error) {
    await fs.rm(to, { recursive: true, force: true })
    throw new Error(`The pictures could not be copied into the study. ${String(error)}`)
  }
  return { folder, files }
}

/** The names of the trials a session has, each once. */
export async function shownIn(session: string): Promise<string[]> {
  const text = await fs.readFile(join(session, TRIALS), 'utf8').catch(() => '')
  return [...new Set(cellsOf(text).slice(1).map(([, name]) => name).filter(Boolean))]
}

/** The pictures a session has still to show, in its order: the same one whenever it is asked for. */
export async function left({ files, random }: Pictures, seed: string, session: string | null): Promise<string[]> {
  const shown = session ? await shownIn(session) : []
  return (random ? drawn(files, seed) : files).filter((file) => !shown.includes(trialOf(file)))
}

/** A picture's name as its trial, in a table. */
const quoted = (file: string): string => `"${trialOf(file).replace(/"/g, '""')}"`

/** Notes in the session what is on the screen from this moment on, and where; nothing when a picture has gone. */
export async function note(session: string, time: number, file: string | null, place: Box | null): Promise<void> {
  const path = join(session, TRIALS)
  const header = await fs.access(path).then(() => '', () => 'time,trial,x,y,width,height\n')
  const row = [time.toFixed(1), file === null ? '' : quoted(file),
    ...[place?.x, place?.y, place?.width, place?.height].map((share) => Number.isFinite(share) ? share!.toFixed(5) : '')]
  await fs.appendFile(path, `${header}${row.join()}\n`, { mode: 0o600 })
}

/** Keeps in the session how a picture was rated with a question of one of the study's questionnaires. */
export async function rate(session: string, file: string, survey: string, question: string, rating: number): Promise<void> {
  const path = join(session, 'ratings.csv')
  const header = await fs.access(path).then(() => '', () => 'time,trial,questionnaire,question,rating\n')
  await fs.appendFile(path, `${header}${Date.now()},${quoted(file)},${survey},${question},${rating}\n`, { mode: 0o600 })
}
