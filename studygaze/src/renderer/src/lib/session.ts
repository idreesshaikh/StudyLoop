import { momentOf, questionnairesFor, type Questionnaire } from '@shared/questionnaires'
import type { StudyAccuracyCheck, StudyHealth, StudyIds, StudySession } from '@shared/study'
import { facts } from './format'

export const sameSession = (a: StudyIds, b: StudyIds): boolean => a.participant === b.participant && a.session === b.session

/** Recording, or stopped without a stop: it has to be ended before anything else can start. */
export const isOpen = (row: StudySession): boolean => row.stage === 'recording' || row.stage === 'interrupted'

/** Whether the accuracy after the recording can still be measured: later, the participant no longer sits as they did. */
export const canValidate = (row: StudySession): boolean => row.stage === 'saved' && !row.validation &&
  Boolean(row.calibration?.savedTrackerCalibration) && Date.now() - row.timestamp - (row.durationMs ?? 0) < 60 * 60000

/** Said beside the button that starts and the one that stops: afterwards it is too late to know. */
export const TIMED = 'Time on task runs from start to stop'

/** What a session is called: by its number too when the participant has several. */
export const nameOf = (row: StudySession, sessions: StudySession[]): string =>
  row.participant + (sessions.some((other) => other.participant === row.participant && other !== row) ? ` ${row.session}` : '')

/** What stands where a recorded session has its date. */
export const STATES: Partial<Record<StudySession['stage'], string>> = { prepared: 'Not recorded yet', recording: 'Recording', interrupted: 'Interrupted' }

/** What keeps it out of the analysis, in a word. */
export const leftOut = (row: StudySession): string | undefined =>
  row.simulated ? 'simulated' : row.role === 'pilot' ? 'pilot' : row.excluded && 'excluded'

/** Whether it is one of those whose web pages can be shown together, part by part. */
export const openedPages = (row: StudySession): boolean => row.stage === 'saved' && !leftOut(row) && Boolean(row.fixations?.pages)

/** Whether every word of a search is somewhere in what the list says of it, but for its date, as in StudyLoop. */
export const matchesSearch = (row: StudySession, query: string): boolean => {
  const said = [row.participant, row.session, leftOut(row), row.condition, row.stage === 'saved' ? 'recorded' : STATES[row.stage],
    row.plan?.tasks.find((task) => task.id === row.taskId)?.title].join(' ').toLowerCase()
  return query.toLowerCase().split(/\s+/).every((word) => said.includes(word))
}

/** What it was about, in the order of the list. The task comes last, since the longest is what a narrow window cuts. */
export const about = (row: StudySession, when: string): string =>
  facts(leftOut(row), (row.plan?.conditions.length ?? 2) > 1 && row.condition, when,
    row.plan?.tasks.find((task) => task.id === row.taskId)?.title)

/** What it asks once the recording is over. */
export const askedAfter = (row: StudySession): NonNullable<StudySession['questionnaires']> =>
  row.questionnaires?.filter((item) => momentOf(item.timing) === 'after') ?? []

/** What it still asks while it records: first what the researcher opens, then the rest by its minute. */
export const askedDuring = (row: StudySession): Questionnaire[] => questionnairesFor(row.plan, row)
  .filter(({ id, timing }) => momentOf(timing) === 'during' && row.questionnaires?.find((item) => item.id === id)?.state === 'missing')
  .sort((a, b) => (a.minutes ?? -1) - (b.minutes ?? -1))
/** When a questionnaire opens by itself, if it does. */
export const opensAt = (row: StudySession, survey?: Questionnaire): number | undefined =>
  survey?.minutes === undefined ? undefined : row.timestamp + survey.minutes * 60_000

export const overLimit = (row: StudySession): boolean => row.gaze?.samples !== 0 && row.gaze?.lossPct != null &&
  row.gaze.limitPct != null && row.gaze.lossPct > row.gaze.limitPct

/** A second StudyBrowser that a running capture keeps out: worth saying, but the capture itself is unaffected. */
export const keptOut = (error: string | null): boolean =>
  Boolean(error?.startsWith('StudyBrowser is also installed') && error.includes('kept out of this recording'))

/** The newest absence the recorder noticed (a minute or more without eyes), unless an accuracy check measured an eye
 *  and ended after it: accuracy changes most when the participant leaves the desk and comes back. A check begun as
 *  they sat down counts. */
export function uncheckedAbsence(away: StudyHealth['away'], checks: StudyAccuracyCheck[] = []): { minutes: number; until: number } | null {
  if (away?.lastFrom == null || away.lastTo == null) return null
  const until = away.lastTo
  if (checks.some((check) => (check.leftDeg != null || check.rightDeg != null) &&
    (check.endedAt ?? check.shownAt ?? -Infinity) > until)) return null
  return { minutes: Math.max(1, Math.round((until - away.lastFrom) / 60000)), until }
}
