import type { StudyPlan } from './protocol'
import { inLanguage, isSurvey, languagesOf, points, problemsOf, questionsOf, type Question, type Responses, type Scale, type Survey, type Timing } from './questionnaire/model'

/** A questionnaire of the study, with StudyLoop's hash of it: StudyLoop reads only answers that carry it. */
export type Questionnaire = Survey & { sha256: string }

/** What its random order is drawn from, so that a questionnaire that is opened again comes in the same one. */
export const seedOf = ({ id }: Survey, { participant, session }: { participant: string; session: string }): string => `${participant}/${session}/${id}`

/** One questionnaire of a session: whether the participant answered it, chose not to, or was never asked. */
export interface SessionQuestionnaire {
  id: string
  title: string
  timing: Timing
  state: 'answered' | 'skipped' | 'missing'
  score: number | null
}

/** The questionnaire that holds what the researcher enters, as in StudyLoop. */
export const RESULTS = 'results'
/** The questionnaires that no participant answers, and who does: the gaze says how much each planned area was looked at. */
const ANSWERED_BY: Record<string, Survey['answeredBy']> = { [RESULTS]: 'researcher', areas: 'gaze' }

/** The keys a picture is rated with, and what they are called. Two answers have the arrow that points to each. */
export const keysOf = (scale: Scale): string[] => points(scale).length === 2 ? ['ArrowLeft', 'ArrowRight'] : points(scale).map(String)
export const keysSaid = (scale: Scale): string => points(scale).length === 2 ? 'the arrow keys' : `the keys ${scale.min} to ${scale.max}`

export function checkedQuestionnaires(raw: unknown, conditions: string[], tasks: string[]): Questionnaire[] {
  if (raw === undefined) return []
  if (!Array.isArray(raw) || raw.length > 40) throw new Error('Invalid questionnaires.')
  for (const survey of raw as unknown[]) {
    if (!isSurvey(survey) || !/^[0-9a-f]{64}$/.test((survey as Questionnaire).sha256)) throw new Error('Invalid questionnaire.')
    const [problem] = problemsOf(survey)
    if (problem) throw new Error(`“${survey.title || 'Questionnaire'}” can’t be asked yet. ${problem.text}`)
    if ([survey, ...survey.items].some((part) => part.conditions?.some((name) => !conditions.includes(name)))) throw new Error(`“${survey.title}” names an unknown condition.`)
    if (survey.tasks?.some((id) => !tasks.includes(id))) throw new Error(`“${survey.title}” names an unknown task.`)
    if (survey.answeredBy && (survey.answeredBy !== ANSWERED_BY[survey.id] || survey.timing !== 'post-task' || survey.scoring !== 'none' || survey.items.some(({ scale }) => !scale))) {
      throw new Error(`Invalid ${survey.id}.`)
    }
  }
  if (new Set(raw.map(({ id }) => id)).size !== raw.length) throw new Error('Duplicate questionnaire in the study.')
  return raw
}

export type Moment = 'before' | 'during' | 'after'
/** When something is asked: before, during or after a session, or after each of its pictures. */
export const momentOf = (timing: Timing): Moment | 'picture' =>
  timing === 'each-picture' ? 'picture' : timing === 'during-task' ? 'during' : timing === 'pre-task' || timing === 'before-study' ? 'before' : 'after'

/** What a session is of, as far as its questionnaires go by it. */
interface Doing { condition: string | null; taskId?: string }
const fits = ({ conditions, tasks }: Survey, { condition, taskId }: Doing): boolean =>
  (!conditions || conditions.includes(condition ?? '')) && (!tasks || tasks.includes(taskId ?? ''))

/** What participants are asked in such a session and around it, in the study's order. */
export const questionnairesFor = (plan: StudyPlan | undefined, session: Doing): Questionnaire[] =>
  (plan?.surveys ?? []).filter((survey) => !survey.answeredBy && momentOf(survey.timing) !== 'picture' && fits(survey, session))

/** What the researcher enters about such a session, such as its errors or whether it worked. */
export const resultsFor = (plan: StudyPlan | undefined, session: Doing): Questionnaire | undefined =>
  plan?.surveys?.find((survey) => survey.answeredBy === 'researcher' && fits(survey, session))

/** The areas the study wants to know about, by the names they are drawn under. A question mark only says what is asked of one. */
export const areasIn = (plan: StudyPlan | undefined): string[] =>
  [...new Set(plan?.surveys?.find((survey) => survey.answeredBy === 'gaze')?.items.map(({ text }) => text.replace(/[\s?？؟]+$/, '')))]

/** A question that each picture is rated with, and which questionnaire it is from. */
export type Rated = Question & { survey: string; scale: Scale }
/** What each picture is rated with: in the study, or in such a session and its language. */
export const ratedWith = (plan: StudyPlan | undefined, session?: Doing & { language?: string }): Rated[] =>
  (plan?.surveys ?? []).filter((survey) => momentOf(survey.timing) === 'picture' && (!session || fits(survey, session)))
    .flatMap((survey) => questionsOf(inLanguage(survey, session?.language ?? '')).map((question) => ({ ...question, scale: question.scale!, survey: survey.id })))

/** The languages a study's participants can be asked in, the first one its questionnaires were written in. */
export const languagesIn = (plan: StudyPlan | undefined): string[] =>
  [...new Set((plan?.surveys ?? []).filter((survey) => !survey.answeredBy).flatMap(languagesOf))]

export type { Responses }
