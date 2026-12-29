import { promises as fs } from 'node:fs'
import { basename } from 'node:path'
import { cellsOf, decoded } from '@shared/questionnaire/table'
import { lines, type StudySetup } from '@shared/setup'
import { studyLoopParticipant } from '@shared/study'

/**
 * The researcher's own schedule: a row for each session, with the participant, the condition and the task. A
 * participant does their rows in the order of the file, or of its session column.
 */
export async function readSchedule(path: string): Promise<NonNullable<StudySetup['table']>> {
  if ((await fs.stat(path)).size > 2_000_000) throw new Error('The table is larger than 2 MB.')
  const [[, header] = [0, []], ...rows] = cellsOf(decoded(await fs.readFile(path)))
    .map((row, index) => [index + 1, row.map((cell) => cell.replace(/\s+/g, ' '))] as const).filter(([, row]) => row.some(Boolean))
  const column = (name: string): number => header.findIndex((title) => title.toLowerCase() === name)
  const [who, condition, task, turn] = ['participant', 'condition', 'task', 'session'].map(column)
  if (who < 0 || condition < 0 && task < 0) throw new Error('The table’s first row must name its columns: participant, condition and task.')
  if (!rows.length) throw new Error('The table has no sessions.')

  /** One spelling for each name, however its accents were typed. */
  const named = (at: number): Map<string, string> => new Map(lines(rows.map(([, row]) => row[at] ?? '').join('\n')).map((name) => [name.normalize('NFC'), name]))
  const names = { condition: named(condition), task: named(task) }
  const seen = new Set<string>()
  const found = rows.map(([number, row]) => {
    const cell = (at: number, of: 'condition' | 'task'): string => {
      const name = at < 0 ? '' : names[of].get((row[at] ?? '').normalize('NFC'))
      if (name === undefined) throw new Error(`Row ${number} has no ${of}.`)
      return name
    }
    const id = /^P?0*([1-9]\d*)$/i.exec(row[who] ?? '')?.[1]
    if (!id) throw new Error(`Row ${number}: “${row[who] ?? ''}” isn’t a participant ID. Write P01 or 1.`)
    const participant = studyLoopParticipant(`P${id.padStart(2, '0')}`)
    const session = turn < 0 ? 0 : Number(/\d+/.exec(row[turn] ?? '')?.[0])
    if (Number.isNaN(session)) throw new Error(`Row ${number}: “${row[turn] ?? ''}” isn’t a session number.`)
    if (turn >= 0 && seen.has(`${participant} ${session}`)) throw new Error(`Row ${number}: ${participant} already has a session ${session}.`)
    seen.add(`${participant} ${session}`)
    return { participant, session, condition: cell(condition, 'condition'), task: cell(task, 'task') }
  }).sort((a, b) => a.session - b.session)
  return { file: basename(path), rows: found.map(({ session: _, ...row }) => row) }
}
