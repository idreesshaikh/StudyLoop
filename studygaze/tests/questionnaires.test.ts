import { existsSync, promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { StudyInput } from '@shared/study'
import INSTRUMENTS from '@shared/instruments.json'
import type { StudyPlan } from '@shared/protocol'
import { setupOf, surveysOf, withNames, withoutRange } from '@shared/setup'
import CASES from '@shared/questionnaire/cases.json'
import { checkedResponses, countAs, countedAs, inCondition, inLanguage, isSurvey, measuresOf, missedChecks, points, problemsOf, questionsOf, score, scores, shuffled, untranslated, withRight, type Responses, type Survey } from '@shared/questionnaire/model'
import { areasIn, checkedQuestionnaires, languagesIn, momentOf, questionnairesFor, resultsFor, seedOf } from '@shared/questionnaires'
import { asksIn } from '@shared/schedule'
import { cellsOf, withRows } from '@shared/questionnaire/table'
import { contentHash, readStudyLoop, surveyHash } from '../src/main/protocol'
import { StudyController } from '../src/main/study'
import { studySession } from '../src/main/study-files'
import { Recorder } from '../src/main/recorder'
import type { BrowserBridge } from '../src/main/browser-bridge'

vi.mock('electron', () => ({ powerSaveBlocker: { start: vi.fn(), stop: vi.fn() } }))

// StudyLoop's shipped questionnaires with its own hash and score of one set of answers (protocol.versioning, protocol.measures).
type Case = { instrument: Survey; sha256: string; responses: Responses; score: number | null }
let cases: Case[]
let root: string

beforeEach(async () => {
  root = await fs.mkdtemp(join(tmpdir(), 'studygaze-questions-'))
  cases = JSON.parse(await fs.readFile(join(import.meta.dirname, 'fixtures', 'questionnaires.json'), 'utf8'))
})
afterEach(async () => { await fs.rm(root, { recursive: true, force: true }) })

async function put(path: string, value: unknown): Promise<void> {
  await fs.mkdir(dirname(path), { recursive: true })
  await fs.writeFile(path, JSON.stringify(value))
}

async function imported(instruments: Record<string, unknown>): Promise<StudyPlan> {
  const file = join(root, 'protocol.json')
  await put(file, { protocolVersion: 7, study: { id: 'study', title: 'Study' }, conditions: ['A', 'B'],
    tasks: [{ id: 't1', title: 'Task' }], instruments })
  return readStudyLoop(file)
}

describe('questionnaires', () => {
  it('hashes and scores them as StudyLoop does', () => {
    expect(cases.length).toBeGreaterThan(4)
    for (const { instrument, sha256, responses, score: expected } of cases) {
      expect(contentHash(instrument), instrument.id).toBe(sha256)
      const survey = { ...instrument, sha256 }
      expect(checkedResponses(survey, responses)).toEqual(responses)
      const own = score(survey, responses)
      if (expected === null) expect(own).toBeNull()
      else expect(own).toBeCloseTo(expected, 9)
    }
  })

  /** Both apps make and ask the same questionnaires: the folder is StudyLoop's. */
  const theirs = join(import.meta.dirname, '../../platform/src/questionnaire')
  it.runIf(existsSync(theirs))('has StudyLoop’s own files', async () => {
    const own = join(import.meta.dirname, '../src/shared/questionnaire')
    for (const name of await fs.readdir(own)) expect(await fs.readFile(join(own, name), 'utf8'), name).toBe(await fs.readFile(join(theirs, name), 'utf8'))
  })

  it('ships the ones it offers word for word as StudyLoop has them, each free to use', () => {
    expect(INSTRUMENTS.map(({ id }) => id)).toEqual(['raw-nasa-tlx', 'sus', 's-tias'])
    for (const survey of INSTRUMENTS) {
      expect(contentHash(survey)).toBe(cases.find(({ instrument }) => instrument.id === survey.id)!.sha256)
      expect(survey.licence).toMatch(/permits use|freely available|CC BY 4\.0/)
    }
  })

  it('follows the cases that StudyLoop follows', () => {
    const survey = CASES.survey as unknown as Survey
    expect([isSurvey(survey), problemsOf(survey), surveyHash(survey), measuresOf(survey)]).toEqual([true, [], CASES.hash, CASES.measures])
    for (const { name, responses, checked, scores: expected, missed } of CASES.answers as unknown as { name: string; responses: Responses; checked: Responses | null; scores: object; missed: string[] }[]) {
      expect(checkedResponses(survey, responses), name).toEqual(checked)
      if (checked) expect([scores(survey, checked), missedChecks(survey, checked).map(({ id }) => id)], name).toEqual([expected, missed])
    }
    const { scales: _, translations: __, ...rest } = survey
    expect(measuresOf({ ...rest, scoring: 'none', items: CASES.unscored.items } as Survey)).toEqual(CASES.unscored.measures)
    for (const { name, change } of CASES.wrong) expect(problemsOf({ ...rest, scoring: 'none', ...change } as Survey), name).not.toEqual([])
    // Another language says the same, where it says something.
    expect([inLanguage(survey, 'de').title, inLanguage(survey, 'fr').title]).toEqual(['Über Sie', 'About you'])
    expect(untranslated(survey, 'de').length).toBeGreaterThan(0)
  })

  it('counts the right answers once more under the names the researcher gives them', () => {
    const yes = { min: 0, max: 1, step: 1, lowLabel: 'No', highLabel: 'Yes' }
    const cases = withRight({ id: 'cases', version: '1.0', title: 'Cases', timing: 'post-task', scoring: 'none', items: [
      { id: 'a', text: 'Is A real? The AI says yes.', scale: yes, correct: 1 },
      { id: 'b', text: 'Is B real? The AI says yes.', scale: yes, correct: 0 },
      { id: 'c', text: 'Which are real? The AI says all.', scale: yes, rows: [{ id: 'c1', text: 'C1', correct: 0 }, { id: 'c2', text: 'C2' }] }
    ] })
    let survey = countAs(cases, cases.items[0], 'When the AI is right')
    for (const at of [1, 2]) survey = countAs(survey, survey.items[at], 'When the AI is wrong')
    expect(survey.scales).toEqual([
      { id: 'right', label: 'Right answers', items: ['a', 'b', 'c1'], rule: 'right' },
      { id: 'when_the_ai_is_right', label: 'When the AI is right', items: ['a'], rule: 'right' },
      { id: 'when_the_ai_is_wrong', label: 'When the AI is wrong', items: ['b', 'c1'], rule: 'right' }
    ])
    expect(scores(survey, { a: 1, b: 1, c1: 0 })).toEqual({ right: 2, when_the_ai_is_right: 1, when_the_ai_is_wrong: 1 })
    // A statement that gets its right answer later counts like the others of its question.
    const items = survey.items.map((item) => item.rows ? { ...item, rows: item.rows.map((row) => ({ ...row, correct: 0 })) } : item)
    expect(withRight({ ...survey, items }).scales?.at(-1)?.items).toEqual(['b', 'c1', 'c2'])
    // Under another name, or none, it leaves the score it was in, and an empty one goes.
    expect(countedAs(countAs(survey, survey.items[0], 'When the AI is wrong'), survey.items[0])).toBe('When the AI is wrong')
    expect(countAs(survey, survey.items[0], '').scales?.map(({ id }) => id)).toEqual(['right', 'when_the_ai_is_wrong'])
    expect(problemsOf(survey)).toEqual([])
  })

  it('shows each condition its own texts, and asks the same in all', () => {
    const yes = { min: 0, max: 1, step: 1, lowLabel: 'No', highLabel: 'Yes' }
    const survey: Survey = { id: 'cases', version: '1.0', title: 'Cases', timing: 'post-task', scoring: 'none', items: [
      { id: 'case', text: 'Is this review real?', scale: yes }, { id: 'again', text: '', page: true, before: 'shown' }, { id: 'advice', text: 'The AI says no.', passage: true },
      { id: 'why', text: 'It names no detail of the hotel.', passage: true, conditions: ['Explained'] }, { id: 'case_2', text: 'And now?', scale: yes }
    ] }
    const seen = (one: Survey): string[] => one.items.map(({ id }) => id)
    expect(problemsOf(survey)).toEqual([])
    expect(seen(inCondition(survey, 'Explained'))).toEqual(seen(survey))
    expect(seen(inCondition(survey, 'Plain'))).toEqual(['case', 'again', 'advice', 'case_2'])
    expect(measuresOf(inCondition(survey, 'Plain'))).toEqual(measuresOf(survey))
    // Setup lets a text follow its condition: renamed, gone for now, and back; in the plan nobody reads it meanwhile.
    const setup = { ...setupOf(undefined, []), conditions: ['Plain', 'Explained'], questionnaires: [survey] }
    const renamed = { ...setup, ...withNames(setup, 'conditions', ['Plain', 'With reasons']) }
    expect(renamed.questionnaires[0].items[3].conditions).toEqual(['With reasons'])
    const without = { ...renamed, ...withNames(renamed, 'conditions', ['Plain']) }
    expect(seen(surveysOf(without)[0])).toEqual(['case', 'again', 'advice', 'case_2'])
    expect(surveysOf({ ...without, ...withNames(without, 'conditions', ['Plain', 'With reasons']) })).toEqual(surveysOf(renamed))
    const asked = surveysOf(renamed).map((one) => ({ ...one, sha256: 'a'.repeat(64) }))
    expect(checkedQuestionnaires(asked, renamed.conditions, [])).toBe(asked)
    expect(() => checkedQuestionnaires(asked, ['Plain'], [])).toThrow('unknown condition')
  })

  it('takes nothing for a questionnaire that isn’t one', () => {
    const survey = CASES.survey as unknown as Survey
    const [age, tools] = survey.items
    for (const wrong of [null, [], {}, { ...survey, title: 3 }, { ...survey, items: [null] }, { ...survey, items: [{ ...age, scale: tools.options }] }, { ...survey, items: [{ id: 'a', text: 'Neither' }] },
      { ...survey, items: [{ ...age, conditions: ['A'] }] }, { ...survey, items: [{ ...age, before: 'shown' }] }, { ...survey, items: [{ ...age, rows: [{ id: 'b', text: '' }] }] }, { ...survey, items: [{ id: 'a', text: 'Endless', scale: { min: 0, max: 1e9, lowLabel: 'a', highLabel: 'b' } }] }, { ...survey, translations: { de: { age: 4 } } }]) {
      expect(isSurvey(wrong), JSON.stringify(wrong)?.slice(0, 90)).toBe(false)
    }
    const rated = (scale: object) => problemsOf({ ...survey, timing: 'each-picture', items: [{ id: 'a', text: 'Nice?', scale: { min: 1, max: 9, lowLabel: 'a', highLabel: 'b', ...scale } }] }).length
    expect([rated({}), rated({ min: 0 }), rated({ min: 0, max: 100, step: 100 }), rated({ max: 10 }), rated({ step: 0.5 })]).toEqual([0, 0, 0, 1, 1])
  })

  it('keeps the questionnaires of a study from before they could be edited, and their hashes', () => {
    // Its own statements and a ready questionnaire without its source, as such a study's plan has them.
    const scale = { min: 1, max: 7, step: 1, lowLabel: 'Strongly disagree', highLabel: 'Strongly agree' }
    const [first, second, german, chinese] = ['I felt in control', 'I felt in control!', 'Ich fühlte mich überfordert', '我能集中注意力']
    const items = [['i_felt_in_control', first], ['i_felt_in_control_2', second], ['ich_fuhlte_mich_uberfordert', german], ['statement', chinese]].map(([id, text]) => ({ id, text, scale }))
    const own = { id: 'statements', version: '1.0', title: 'Statements', timing: 'post-task', scoring: 'none', instructions: 'How much do you agree with each statement?', items, sha256: '' }
    const { source: _, licence: __, validation: ___, ...sus } = INSTRUMENTS[1]
    const setup = setupOf({ conditions: ['A'], tasks: [], surveys: [{ ...sus, sha256: '' }, own] } as unknown as StudyPlan, [])
    expect(surveysOf(setup).map(contentHash)).toEqual([contentHash(INSTRUMENTS[1]), '3099dec23b26ea344202a8f17855d8c2f4dd6fa2a0182debfa4889823465cfc7'])
  })

  it('makes the same questionnaire of what the researcher enters as StudyLoop, and accepts it in part', () => {
    const [survey] = surveysOf({ ...setupOf(undefined, []), results: ['Errors', 'Score (out of 20)', 'Finished the task?'] })
    // StudyLoop's protocol/tests/test_v6_measures.py expects the same hash.
    expect(contentHash(survey)).toBe('84e7b72fbd4192b1382e1522164038bd144c696a7ee88cc342460fe7108089c2')
    const [results] = checkedQuestionnaires([{ ...survey, sha256: 'a'.repeat(64) }], [], [])
    expect(checkedResponses(results, {})).toEqual({})
    expect(checkedResponses(results, { errors: 7.5, other: 1 })).toEqual({ errors: 7.5 })
    for (const wrong of [{ errors: -1 }, { errors: 100_001 }, { errors: 0.001 }, { errors: '3' }, { finished_the_task: 0.5 }, { score_out_of_20: 21 }]) expect(checkedResponses(results, wrong)).toBeNull()
    const highest = { 'Score /20': 20, 'ECG score (0–20 points)': 20, 'Quality, 0 to 10': 10, 'Mistakes/100 words': 100_000, 'Accuracy (0 to 1)': 100_000, 'Errors in task 0-3b': 100_000 }
    const [named] = surveysOf({ ...setupOf(undefined, []), results: Object.keys(highest) })
    expect(Object.fromEntries(named.items.map(({ text, scale }) => [text, scale!.max]))).toEqual(highest)
    expect(['Score (out of 20)', ...Object.keys(highest).slice(0, 4), '0 to 20'].map(withoutRange)).toEqual(['Score', 'Score', 'ECG score', 'Quality', 'Mistakes/100 words', '0 to 20'])
    // Participants are never asked, and nothing else can be entered.
    const plan = { surveys: [results] } as StudyPlan
    expect(questionnairesFor(plan, { condition: null })).toEqual([])
    expect(resultsFor(plan, { condition: null })).toBe(results)
    for (const other of [{ id: 'sus' }, { timing: 'pre-task' }, { scoring: 'mean' }, { answeredBy: 'participant' }]) {
      expect(() => checkedQuestionnaires([{ ...results, ...other }], [], [])).toThrow('Invalid')
    }
  })

  it('knows the areas a study wants drawn, and asks nobody about them', () => {
    const items = ['Price tag', 'Warning sign ?', 'Price tag?'].map((text, index) => ({ id: `area_${index}`, text, scale: { min: 0, max: index ? 1 : 100, step: index ? 1 : 0.01, lowLabel: 'No', highLabel: 'Yes' } }))
    const survey = { id: 'areas', version: '1.0', title: 'Areas', timing: 'post-task', answeredBy: 'gaze', scoring: 'none', items, sha256: 'a'.repeat(64) }
    const plan = { surveys: checkedQuestionnaires([survey], [], []) } as StudyPlan
    expect(areasIn(plan)).toEqual(['Price tag', 'Warning sign'])
    expect(areasIn(undefined)).toEqual([])
    expect([questionnairesFor(plan, { condition: null }), resultsFor(plan, { condition: null }), languagesIn(plan)]).toEqual([[], undefined, []])
    expect(() => checkedQuestionnaires([{ ...survey, answeredBy: 'researcher' }], [], [])).toThrow('Invalid areas.')
  })

  it('accepts only answers on the scale, and any that are missing', () => {
    const survey = { ...cases.find((row) => row.instrument.id === 'raw-nasa-tlx')!.instrument, sha256: '' }
    const all = Object.fromEntries(survey.items.map((item) => [item.id, 55]))
    expect(checkedResponses(survey, all)).toEqual(all)
    for (const wrong of [51, 105, -5, '55', NaN]) expect(checkedResponses(survey, { ...all, [survey.items[0].id]: wrong })).toBeNull()
    const { [survey.items[0].id]: _, ...rest } = all
    expect([checkedResponses(survey, rest), score(survey, rest)]).toEqual([rest, null])
    expect(points({ min: 0, max: 1, step: 0.1, lowLabel: '', highLabel: '' })).toEqual([0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1])
  })

  it('asks them only in a study recorded without StudyCode, and only in their conditions', async () => {
    const [tlx, sus] = ['raw-nasa-tlx', 'sus'].map((id) => cases.find((row) => row.instrument.id === id)!.instrument)
    const surveys = [tlx, { ...sus, conditions: ['B'] }]
    const plan = await imported({ recorders: ['gaze'], surveys })
    expect(questionnairesFor(plan, { condition: 'A' }).map((item) => item.id)).toEqual(['raw-nasa-tlx'])
    expect(questionnairesFor(plan, { condition: 'B' }).map((item) => [item.id, momentOf(item.timing)])).toEqual([['raw-nasa-tlx', 'after'], ['sus', 'after']])
    expect((await imported({ recorders: ['gaze'], surveys, studycode: {} })).surveys).toBeUndefined()
    expect((await imported({ surveys })).surveys).toBeUndefined()
    await expect(imported({ recorders: ['gaze'], surveys: [tlx, tlx] })).rejects.toThrow('Duplicate')
    const [{ id }] = plan.tasks
    const some = await imported({ recorders: ['gaze'], surveys: [{ ...tlx, tasks: [id] }] })
    expect([id, 'other', undefined].map((taskId) => questionnairesFor(some, { condition: 'A', taskId }).length)).toEqual([1, 0, 0])
    await expect(imported({ recorders: ['gaze'], surveys: [{ ...tlx, tasks: ['gone'] }] })).rejects.toThrow('unknown task')
  })

  it('saves the answers before and after the recording in the session folder', async () => {
    const byId = (id: string) => cases.find((row) => row.instrument.id === id)!
    const [skill, tlx, sus] = [byId('pre-task-skill'), byId('raw-nasa-tlx'), byId('sus')]
    const rows = ['P07', 'P08'].map((participant) => ({ participant, condition: 'A', taskId: 't1' }))
    const plan: StudyPlan = { ...await imported({ recorders: ['screen'], surveys: [skill, tlx, sus].map((row) => row.instrument) }),
      participants: { design: 'between-subjects', counterbalanced: false, table: { file: 'order.csv', rows } } }
    await put(join(root, 'settings.json'), { recordingsRoot: join(root, 'rec') })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {}, recorders: { list: () => [] } } as unknown as BrowserBridge
    const controller = new StudyController({} as never, join(root, 'settings.json'), '/bridge.py', browser, new Recorder(root, root, ''))
    await controller.initialize()
    await fs.mkdir(join(root, 'rec'))
    await controller.openStudy(join(root, 'rec'))
    const ids = { participant: 'P07', session: 'S01' }
    const input: StudyInput = { ...ids, role: 'participant', plan, taskId: 't1', condition: 'A', gaze: 'none', distanceCm: null, codegrits: false }
    const states = async () => (await studySession(join(root, 'rec'), ids))?.questionnaires?.map((item) => item.state)

    const answer = { id: 'pre-task-skill', responses: skill.responses, msToComplete: 5200.4 }
    await expect(controller.answerQuestionnaire(input, { ...answer, responses: { [skill.instrument.items[0].id]: 'often' } })).rejects.toThrow('doesn’t fit')
    await expect(controller.answerQuestionnaire(input, { ...answer, id: 'sus' })).rejects.toThrow('now')
    await expect(controller.answerQuestionnaire({ ...input, participant: '../x' }, answer)).rejects.toThrow('participant')
    expect(await studySession(join(root, 'rec'), ids)).toBeNull()

    const snapshot = await controller.answerQuestionnaire(input, answer)
    expect(snapshot.sessions[0]).toMatchObject({ ...ids, stage: 'prepared', condition: 'A', role: 'participant' })
    expect(snapshot.sessions[0].plan?.participants?.table?.rows).toEqual(rows.slice(0, 1)) // nobody else's
    expect(await states()).toEqual(['answered', 'missing', 'missing'])
    await expect(controller.answerQuestionnaire(input, answer)).rejects.toThrow('already answered')
    await expect(controller.answerQuestionnaire({ ...input, condition: 'B' }, answer)).rejects.toThrow('another task, condition or role')

    await put(join(root, 'rec', 'P07', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
    expect((await controller.snapshot()).sessions[0].warnings).toContain(`The questionnaire “${sus.instrument.title}” was not asked.`)
    // After the recording the saved session says what to ask, whatever the window sends.
    const after = { ...ids, distanceCm: null, codegrits: false }
    await controller.answerQuestionnaire(after, { id: 'raw-nasa-tlx', responses: null, msToComplete: 100 })
    await controller.answerQuestionnaire(after, { id: 'raw-nasa-tlx', responses: tlx.responses, msToComplete: 9000 })
    await controller.answerQuestionnaire(after, { id: 'sus', responses: null, msToComplete: 100 })
    expect(await states()).toEqual(['answered', 'answered', 'skipped'])
    expect((await studySession(join(root, 'rec'), ids))?.questionnaires?.map((item) => item.score)).toEqual([skill.score, tlx.score, null])

    const lines = (await fs.readFile(join(root, 'rec', 'P07', 'S01', 'questionnaires.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
    expect(lines.map((row) => [row.seq, row.type])).toEqual([[0, 'pre_task_covariate'], [1, 'survey_skipped'], [2, 'survey_response'], [3, 'survey_skipped']])
    expect(lines[0]).toMatchObject({ v: 6, source: 'studytrace-questionnaires', participantId: 'P07', sessionId: 'P07-S01', payload: {
      instrumentId: 'pre-task-skill', instrumentVersion: skill.instrument.version, instrumentHash: skill.sha256, timing: 'pre-task',
      responses: skill.responses, msToComplete: 5200, score: skill.score } })
    expect(lines[1].payload).not.toHaveProperty('responses')
  })

  it('makes a page for each row of a table, with its texts, its right answer and what that counts as', () => {
    const options = [{ id: '1', text: 'Genuine' }, { id: '2', text: 'Made up' }]
    const survey = withRight({ id: 'reviews', version: '1.0', title: 'Reviews', timing: 'during-task', scoring: 'scales',
      items: [
        { id: 'use', text: 'Do you book hotels?', write: 'line' },
        { id: 'case_1', text: 'Case 1', page: true, random: true }, { id: 'about_1', text: '{Review}', passage: true },
        { id: 'alone_1', text: 'Is it genuine?', options, correct: '1' }, { id: 'again_1', text: '', page: true, before: 'shown' },
        { id: 'advice_1', text: 'The AI says: {advice}.', passage: true }, { id: 'why_1', text: '{ why }', passage: true, conditions: ['Explained'] },
        { id: 'final_1', text: 'What do you say now?', options, correct: '1', showIf: { item: 'alone_1', is: ['1', '2'] } },
        { id: 'end', text: 'The end', page: true }, { id: 'more', text: 'Anything else?', write: 'lines' }
      ],
      scales: [{ id: 'alone', label: 'Alone', items: ['alone_1'], rule: 'right' }, { id: 'ai_right', label: 'When the AI is right', items: ['final_1'], rule: 'right' }] })
    const table = 'Review;advice;WHY;Right answer;also counted as;notes\n"Good; ""really"" good.\nWe stayed.";made up;It is vague.;genuine;When the AI is wrong;x\n\nBad.;made up;;Made up;When the AI is right;\nFine.;genuine;Short.;Genuine;When the AI is right;\n'
    const made = withRows(survey, 1, cellsOf(table)) as Survey
    expect(made.items.map(({ id, text }) => `${id}: ${text}`)).toEqual([
      'use: Do you book hotels?',
      'case_1: Case 1', 'about_1: Good; "really" good.\nWe stayed.', 'alone_1: Is it genuine?', 'again_1: ', 'advice_1: The AI says: made up.', 'why_1: It is vague.', 'final_1: What do you say now?',
      'case_2: Case 2', 'about_2: Bad.', 'alone_2: Is it genuine?', 'again_2: ', 'advice_2: The AI says: made up.', 'final_2: What do you say now?',
      'case_3: Case 3', 'about_3: Fine.', 'alone_3: Is it genuine?', 'again_3: ', 'advice_3: The AI says: genuine.', 'why_3: Short.', 'final_3: What do you say now?',
      'end: The end', 'more: Anything else?'
    ])
    expect(made.items.flatMap(({ correct }) => correct ?? [])).toEqual(['1', '1', '2', '2', '1', '1'])
    expect(made.scales!.map(({ id, items }) => `${id}: ${items.join(' ')}`)).toEqual(['right: alone_1 final_1 alone_2 final_2 alone_3 final_3', 'alone: alone_1 alone_2 alone_3', 'ai_right: final_2 final_3', 'when_the_ai_is_wrong: final_1'])
    expect(made.items.find(({ id }) => id === 'final_3')!.showIf!.item).toBe('alone_3')
    expect([isSurvey(made), problemsOf(made)]).toEqual([true, []])
    for (const [content, says] of [
      ['review\n', 'one for each page'], ['words,advice\na,b\n', 'no column “Review”. It has words, advice.'], ['note\na\n', 'Write {note} on this page'],
      ['review,advice,why,right answer\na,b,c,Maybe\n', 'Row 2: “Maybe” is no answer to “Is it genuine?”.'], ['review,advice,why,right answer\na,b,c,\n', 'Row 2 has no right answer.'],
      [`review,advice,why\n${'a,b,c\n'.repeat(43)}`, 'up to 300 questions and pages. These would be 304.']
    ]) expect(withRows(survey, 1, cellsOf(content)), content.slice(0, 40)).toContain(says)
    expect(withRows({ ...survey, items: survey.items.map(({ correct: _, ...item }) => item) }, 1, cellsOf(table))).toContain('No question on this page has a right answer yet.')
  })

  it('draws a random order for each participant, in which every page comes at every place', () => {
    const page = { page: true, random: true } as const
    const items: Survey['items'] = [
      { id: 'before', text: 'Do you use an AI?', write: 'line' },
      { id: 'case_1', text: 'Case 1', ...page }, { id: 'a', text: 'Is it real?', write: 'line' }, { id: 'again', text: '', page: true, before: 'shown' }, { id: 'a2', text: 'And now?', write: 'line' },
      { id: 'case_2', text: 'Case 2', ...page }, { id: 'b', text: 'Is it real?', write: 'line' },
      { id: 'case_3', text: 'Case 3', ...page }, { id: 'c', text: 'Is it real?', write: 'line' },
      { id: 'end', text: 'The end', page: true },
      { id: 'which', text: 'What did you check?', several: true, random: true, options: [{ id: '1', text: 'The sender' }, { id: '2', text: 'None', alone: true }, { id: '3', text: 'The date' }] },
      { id: 'sure', text: '', random: true, scale: { min: 1, max: 5, lowLabel: 'No', highLabel: 'Yes' }, rows: [{ id: 'r1', text: 'I was sure' }, { id: 'r2', text: 'I guessed' }] }
    ]
    const survey: Survey = { id: 'cases', version: '1.0', title: 'Cases', timing: 'during-task', items, scoring: 'none' }
    expect(isSurvey(survey) && problemsOf(survey)).toEqual([])
    const seen = Array.from({ length: 900 }, (_, i) => shuffled(survey, seedOf(survey, { participant: `P${i + 1}`, session: 'S01' })))
    const place = (id: string, at: number): number => seen.filter((one) => one.items.filter(({ random, page }) => page && random)[at].id === id).length
    for (const id of ['case_1', 'case_2', 'case_3']) for (const at of [0, 1, 2]) expect(Math.abs(place(id, at) - 300), `${id} at ${at}`).toBeLessThan(60)
    const orders = seen.map((one) => questionsOf(one).map(({ id }) => id))
    expect(new Set(orders.map((ids) => ids.join())).size).toBe(6 * 2) // the statements' order as well
    for (const one of seen) {
      const ids = one.items.map(({ id }) => id)
      expect([ids[0], ids.indexOf('a2') - ids.indexOf('case_1'), ids.at(-3)]).toEqual(['before', 3, 'end'])
      expect(one.items.filter(({ page }) => page).map(({ text }) => text).filter(Boolean)).toEqual(['Case 1', 'Case 2', 'Case 3', 'The end'])
      expect(one.items.at(-2)!.options!.at(-1)!.text).toBe('None')
    }
    expect(shuffled(survey, 'P1/S01/cases')).toEqual(seen[0])
    // Titles that say something go with their page.
    const named = { ...survey, items: items.map((item) => item.id === 'case_2' ? { ...item, text: 'A letter' } : item) }
    expect(shuffled(named, 'x').items.find(({ id }) => id === 'case_2')!.text).toBe('A letter')
    for (const wrong of [{ id: 'again', random: true }, { id: 'a', random: true }]) expect(isSurvey({ ...survey, items: items.map((item) => item.id === wrong.id ? { ...item, ...wrong } : item) })).toBe(false)
  })

  it('asks during a recording only what is asked then', async () => {
    const [tlx, sus] = ['raw-nasa-tlx', 'sus'].map((id) => cases.find((row) => row.instrument.id === id)!)
    const items = tlx.instrument.items.flatMap((item, i) => [{ id: `page_${i}`, text: '', page: true as const, random: true as const }, item])
    const during = { ...tlx.instrument, items, timing: 'during-task' as const, minutes: 30 }
    const plan = await imported({ recorders: ['screen'], surveys: [during, sus.instrument] })
    expect(plan.surveys!.map(({ timing, minutes }) => [momentOf(timing), minutes])).toEqual([['during', 30], ['after', undefined]])
    for (const wrong of [{ minutes: -1 }, { minutes: 2.5 }, { timing: 'post-task' as const }]) await expect(imported({ recorders: ['screen'], surveys: [{ ...during, ...wrong }] })).rejects.toThrow('whole minutes after the start')
    const folder = join(root, 'study')
    const ids = { participant: 'P01', session: 'S01' }
    const file = (name: string): string => join(folder, 'P01', 'S01', name)
    await put(join(root, 'settings.json'), { recordingsRoot: folder })
    await put(file('studygaze-study.json'), { ...ids, plan, condition: 'A', role: 'participant' })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {}, recorders: { list: () => [] } } as unknown as BrowserBridge
    const controller = new StudyController({} as never, join(root, 'settings.json'), '/bridge.py', browser, new Recorder(root, root, ''))
    await controller.initialize()
    await controller.openStudy(folder)
    await put(file('session.json'), { pids: { recorder: process.pid } })
    const input = { ...ids, distanceCm: null, codegrits: false }
    const given = { responses: tlx.responses, msToComplete: 4000 }
    await expect(controller.answerQuestionnaire(input, { ...given, id: 'sus' })).rejects.toThrow('now')
    const { sessions: [row] } = await controller.answerQuestionnaire(input, { ...given, id: 'raw-nasa-tlx' })
    expect([row.stage, ...row.questionnaires!.map(({ state }) => state)]).toEqual(['recording', 'answered', 'missing'])
    expect(JSON.parse(await fs.readFile(file('questionnaires.jsonl'), 'utf8'))).toMatchObject({ type: 'survey_response', payload: { timing: 'during-task', score: tlx.score, order: questionsOf(shuffled(during, 'P01/S01/raw-nasa-tlx')).map(({ id }) => id) } })
    // Its recorder is gone: first the recording is saved.
    await put(file('session.json'), { pids: {} })
    await expect(controller.answerQuestionnaire(input, { ...given, id: 'raw-nasa-tlx' })).rejects.toThrow('Recover the recording')
  })

  it('asks once per participant what is asked once, in their language, and keeps every kind of answer', async () => {
    const about = CASES.survey as unknown as Survey
    const last: Survey = { id: 'last', version: '1.0', title: 'Last', timing: 'after-study', language: 'en', scoring: 'none', items: [{ id: 'more', text: 'Anything else?', write: 'lines', blank: 'free' }] }
    const folder = join(root, 'study')
    await fs.mkdir(folder)
    await put(join(root, 'settings.json'), { recordingsRoot: folder })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {}, recorders: { list: () => [] } } as unknown as BrowserBridge
    const controller = new StudyController({} as never, join(root, 'settings.json'), '/bridge.py', browser, new Recorder(root, root, ''))
    await controller.initialize()
    await controller.openStudy(folder)
    await controller.saveSetup({ ...setupOf(undefined, []), conditions: ['A', 'B'], questionnaires: [about, last] })
    const plan = (await controller.snapshot()).study!.plan!
    expect(languagesIn(plan)).toEqual(['en', 'de'])
    expect(plan.surveys![0].sha256).toBe(CASES.hash)
    const input = (session: string, participant = 'P01'): StudyInput => ({ participant, session, role: 'participant', plan, condition: 'A', gaze: 'none', distanceCm: null, codegrits: false, language: 'de' })
    const asks = async (session: string, participant = 'P01') => asksIn(plan, (await controller.snapshot()).sessions, input(session, participant) as never).map(({ id }) => id)
    expect([await asks('S01'), await asks('S01', 'P02')]).toEqual([['about-you'], ['about-you']])
    const [{ responses }] = CASES.answers as unknown as { responses: Responses }[]
    await controller.answerQuestionnaire(input('S01'), { id: 'about-you', responses, msToComplete: 100 })
    await put(join(folder, 'P01', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
    const [first] = (await controller.snapshot()).sessions
    expect([first.questionnaires?.map(({ id, state }) => `${id} ${state}`), first.language]).toEqual([['about-you answered'], 'de'])
    expect(first.warnings.join()).not.toContain('not asked')
    // Their second session is their last.
    expect(await asks('S02')).toEqual(['last'])
    await put(join(folder, 'P01', 'S02', 'studygaze-study.json'), { participant: 'P01', session: 'S02', plan, condition: 'B', role: 'participant', language: 'de' })
    await put(join(folder, 'P01', 'S02', 'metadata.json'), { created_unix_ms: 3000, ended_unix_ms: 4000 })
    const second = (await controller.snapshot()).sessions.find(({ session }) => session === 'S02')!
    expect([second.questionnaires?.map(({ id, state }) => `${id} ${state}`), second.warnings.at(-1)]).toEqual([['last missing'], 'The questionnaire “Last” was not asked.'])
    await controller.answerQuestionnaire(input('S02'), { id: 'last', responses: {}, msToComplete: 100 }) // left empty
    const written = async (session: string) => (await fs.readFile(join(folder, 'P01', session, 'questionnaires.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
    expect((await written('S01'))[0]).toMatchObject({ type: 'pre_task_covariate', payload: { timing: 'before-study', language: 'de', score: null, scores: { care: 4.5, effort: 9, right: 2 }, checksMissed: 0, responses: { tools: ['1', 'other'], tools_other: 'A colleague' } } })
    expect((await written('S02'))[0]).toMatchObject({ type: 'survey_skipped', payload: { language: 'en' } })
  })

  it('keeps every correction of a result, with what the study calls it now', async () => {
    const folder = join(root, 'study')
    await put(join(root, 'settings.json'), { recordingsRoot: folder })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {}, recorders: { list: () => [] } } as unknown as BrowserBridge
    const controller = new StudyController({} as never, join(root, 'settings.json'), '/bridge.py', browser, new Recorder(root, root, ''))
    await controller.initialize()
    await fs.mkdir(folder)
    await controller.openStudy(folder)
    await controller.saveSetup({ ...setupOf(undefined, []), tasks: ['Find it'] })
    const plan = (await controller.snapshot()).study!.plan!
    const session = join(folder, 'P01', 'S01')
    await put(join(session, 'studygaze-study.json'), { participant: 'P01', session: 'S01', plan, condition: 'Everyone' })
    await put(join(session, 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
    const ids = { participant: 'P01', session: 'S01' }
    await expect(controller.enterResults(ids, { errors: 3 })).rejects.toThrow('no such result')
    // Thought of after the session: the setup is still the one it was recorded with.
    await controller.saveSetup({ ...setupOf(plan, []), results: ['Errors', 'Finished?'] })
    expect((await controller.snapshot()).study!.plan!.sha256).toBe(plan.sha256)
    await Promise.all([controller.enterResults(ids, { errors: 3 }), controller.enterResults(ids, { errors: 4, finished: 1 })])
    await controller.enterResults(ids, { finished: 1 })
    await expect(controller.enterResults(ids, { finished: 2 })).rejects.toThrow('no such result')
    await expect(controller.enterResults({ ...ids, session: 'S02' }, {})).rejects.toThrow('finished')
    expect((await studySession(folder, ids))).toMatchObject({ results: { finished: 1 }, warnings: expect.not.arrayContaining([expect.stringContaining('not asked')]) })
    const lines = (await fs.readFile(join(session, 'questionnaires.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
    expect(lines.map((row) => [row.seq, row.type, row.payload.responses])).toEqual([[0, 'survey_response', { errors: 3 }], [1, 'survey_response', { errors: 4, finished: 1 }], [2, 'survey_response', { finished: 1 }]])
    const saved = JSON.parse(await fs.readFile(join(session, 'studygaze-study.json'), 'utf8'))
    expect(saved).toMatchObject({ participant: 'P01', plan: { sha256: plan.sha256 }, results: { id: 'results', items: [{ text: 'Errors' }, { text: 'Finished?' }] } })
  })
})
