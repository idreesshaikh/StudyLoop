import { describe, expect, it } from 'vitest'
import { checkedPlan, type StudyPlan } from '@shared/protocol'
import { assign, balancedAfter, checkSchedule, grid, nextInLine, nextParticipant, nextPilot, placeWith, rangesOf, sessionIdFor } from '@shared/schedule'
import { isPilotId, studyLoopParticipant, type StudySession } from '@shared/study'
import schedules from './fixtures/studyloop-schedule.json'

const plan: StudyPlan = checkedPlan({
  studyId: 's1', title: 'Study', protocolVersion: 6, sha256: 'a'.repeat(64), conditions: ['A', 'B'],
  tasks: [{ id: 't1', title: 'First' }, { id: 't2', title: 'Second' }],
  participants: { design: 'within-subjects', counterbalanced: true }
})
const between: StudyPlan = { ...plan, linked: true, participants: { design: 'between-subjects', counterbalanced: false } }

function recorded(session: string, extra: Partial<StudySession> = {}): StudySession {
  return {
    participant: 'P002', session, stage: 'saved', role: 'participant', plan, condition: 'B', timestamp: Number(session.slice(1)),
    durationMs: 1000, calibration: null, validation: null, accuracyChecks: [], gaze: null, codegritsRuns: 0, codegritsEnabled: false,
    browser: null, fixations: null, ringDeg: [], artifacts: [], recorders: [], warnings: [], ...extra
  }
}
const at = (session: string, participant = 'P002') => ({ participant, session })

it("gives exactly StudyLoop's assign() for every schedule in the fixture", () => {
  expect(schedules.reduce((count, study) => count + study.schedules.length, 0)).toBeGreaterThan(2000)
  for (const { schedules: rows, ...study } of schedules) {
    for (const [index, arm, blocks] of rows as [number, string | null, unknown[]][]) {
      const found = assign({ ...plan, linked: true, ...study } as StudyPlan, index, arm ?? undefined)
      expect(found.map(b => [b.index, b.taskId, b.condition]), JSON.stringify({ ...study, index, arm })).toEqual(blocks)
    }
  }
})

describe('schedule check', () => {
  // P002 has position 1, so a counterbalanced within-subjects study gives B first, then A.
  it('gives the scheduled task and condition only while a choice differs', () => {
    const check = (taskId: string, condition: string) => checkSchedule(plan, [], at('S01'), 'participant', { taskId, condition })
    expect(check('t1', 'B')).toEqual({ position: 'Session 1 of 2', note: '' })
    for (const [task, condition] of [['t2', 'A'], ['', ''], ['t1', 'A']]) expect(check(task, condition).scheduled).toEqual({ taskId: 't1', condition: 'B' })
  })

  it('counts recorded sessions, not session numbers', () => {
    const check = (sessions: StudySession[], ids: { participant: string; session: string }, kind: 'participant' | 'pilot' = 'participant') =>
      checkSchedule(plan, sessions, ids, kind, { taskId: '', condition: '' })
    const uncounted = [
      recorded('S01', { stage: 'prepared' }), recorded('S02', { role: 'pilot' }), recorded('S03', { simulated: true, role: undefined }),
      recorded('S04', { startupFailed: true }), recorded('S05', { plan: { ...plan, studyId: 'other' } }),
      recorded('S06', { participant: 'P003' })
    ]
    expect(check(uncounted, at('S07')).position).toBe('Session 1 of 2')
    expect(check(uncounted, at('S07'), 'pilot').position).toBe('Session 2 of 2')
    expect(check([...uncounted, recorded('S07', { stage: 'interrupted' })], at('S08')))
      .toEqual({ position: 'Session 2 of 2', note: '', scheduled: { taskId: 't2', condition: 'A' } })
    // An already saved session keeps the step it had.
    expect(check([recorded('S01'), recorded('S02')], at('S01')).position).toBe('Session 1 of 2')
    expect(check([recorded('S01'), recorded('S02')], at('S03'))).toEqual({ position: 'All 2 sessions recorded', note: '' })
    // Saved under the other spelling of the participant's ID.
    expect(check([recorded('S01')], at('S02', 'P02')).position).toBe('Session 2 of 2')
  })

  it('never guesses a condition that comes with a link, but holds a participant to the one already recorded', () => {
    const check = (taskId: string, condition: string, sessions: StudySession[] = []) =>
      checkSchedule(between, sessions, at(sessions.length ? 'S02' : 'S01'), 'participant', { taskId, condition })
    expect(check('t1', 'A')).toEqual({ position: 'Session 1 of 2', note: 'StudyLoop draws the condition. Create the link of P02 there, then import its study file again.' })
    expect(check('t2', 'A').scheduled).toEqual({ taskId: 't1', condition: 'A' })
    expect(check('', '')).toEqual({ position: '', note: check('t1', 'A').note })
    expect(check('t2', 'A', [recorded('S01')])).toEqual({ position: 'Session 2 of 2', note: '', scheduled: { taskId: 't2', condition: 'B' } })
  })

  it('gives the only condition of a study that compares nothing', () => {
    expect(checkSchedule({ ...between, conditions: ['Everyone'] }, [], at('S01'), 'participant', { taskId: '', condition: '' }))
      .toEqual({ position: 'Session 1 of 2', note: '', scheduled: { taskId: 't1', condition: 'Everyone' } })
  })

  it('says when the schedule cannot be known', () => {
    const note = (value: StudyPlan, participant = 'P001') => checkSchedule(value, [], at('S01', participant), 'participant', { taskId: 't1', condition: 'A' }).note
    expect(note({ ...plan, participants: undefined })).toBe('')  // Setup says it already
    expect(note(plan, 'P000')).toContain('from 1')
    expect(note({ ...plan, tasks: [{ id: 't1', title: 'First', conditions: ['A'] }] })).toContain('no task for condition B')
    expect(() => checkedPlan({ ...plan, participants: { design: 'crossover', counterbalanced: true } as never })).toThrow('design')
  })

  it('says who comes next: someone with sessions left, then the first participant nobody recorded', () => {
    const by = (participant: string, ...sessions: string[]) => sessions.map((session) => recorded(session, { participant }))
    expect(nextParticipant(plan, [])).toBe('P01')
    expect(nextParticipant(plan, by('P01', 'S01'))).toBe('P01')
    expect(nextParticipant(plan, by('P01', 'S01', 'S02'))).toBe('P02')
    expect(nextParticipant(plan, [...by('P01', 'S01', 'S02'), ...by('P03', 'S01')])).toBe('P03')
    expect(nextParticipant(plan, [...by('P01', 'S01', 'S02'), ...by('P003', 'S01', 'S02')])).toBe('P02')
    // Neither a pilot nor a simulation takes a participant's number.
    expect(nextParticipant(plan, [recorded('S01', { participant: 'P01', role: 'pilot' }), recorded('S01', { participant: 'P02', simulated: true, role: undefined })])).toBe('P01')
    // Without a protocol that says how many sessions there are, the next number.
    expect(nextParticipant(undefined, by('P44', 'S01'))).toBe('P45')
    // A second lab, whose participants start at P51.
    expect(nextParticipant(plan, by('P51', 'S01', 'S02'))).toBe('P52')
  })

  describe('after an exclusion', () => {
    const four: StudyPlan = { ...plan, protocolVersion: 7, conditions: ['A', 'B', 'C', 'D'], tasks: [] }
    const done = (numbers: number[], excluded: number[], of = four): StudySession[] => numbers.flatMap((number) => {
      const blocks = assign(of, number - 1)
      return blocks.map((block, index) => recorded(`S0${index + 1}`, { plan: of, participant: `P${String(number).padStart(2, '0')}`, condition: block.condition,
        ...excluded.includes(number) && { excluded: 'not finished' } }))
    })
    /** Everyone recorded until so many count, always the one who comes next. */
    const conduct = (of: StudyPlan, drop: number, enough: number): number[] => {
      const numbers: number[] = []
      while (numbers.filter((number) => number !== drop).length < enough) numbers.push(Number(nextParticipant(of, done(numbers, [drop], of)).slice(1)))
      return numbers
    }
    const orders = (of: StudyPlan, numbers: number[]): string[] => numbers.map((number) => JSON.stringify(assign(of, number - 1))).sort()

    it('no longer waits for someone who has a session excluded, unless they did it again', () => {
      const first = recorded('S01', { participant: 'P01', condition: 'A' })
      expect(nextParticipant(plan, [{ ...first, excluded: 'not finished' }])).toBe('P02')
      expect(nextInLine(plan, [{ ...first, excluded: 'technical problem' }, { ...first, session: 'S02' }, { ...first, session: 'S03' }])).toEqual({ participant: 'P02' })
    })

    it('makes up for the missing order before the next round of orders begins, and says for whom', () => {
      expect(nextInLine(four, done([1, 2, 3], [3]))).toEqual({ participant: 'P04' })
      expect(nextInLine(four, done([1, 2, 3, 4], [3]))).toEqual({ participant: 'P07', instead: 'P03' })
      expect(nextInLine(four, done([1, 2, 3, 4, 7], [3]))).toEqual({ participant: 'P05' })
      expect(nextInLine(four, done([1, 2, 3, 4, 7, 5, 6, 8], [3]))).toEqual({ participant: 'P11', instead: 'P03' })
    })

    it('ends every full round with the orders it would have had without the exclusion', () => {
      const tasks = [1, 2, 3].map((n) => ({ id: `t${n}`, title: `T${n}` }))
      for (const of of [four, { ...four, tasks: tasks.slice(0, 2), conditions: ['A', 'B'] }, { ...four, conditions: ['A', 'B', 'C'], tasks },
        { ...four, participants: { design: 'between-subjects', counterbalanced: true, tasksPerCondition: 1 }, conditions: ['A', 'B'], tasks }] as StudyPlan[]) {
        const { all, conditions } = balancedAfter(of)
        const natural = Array.from({ length: all }, (_, index) => index + 1)
        for (const drop of [1, Math.ceil(all / 2), all]) {
          expect(orders(of, conduct(of, drop, all).filter((number) => number !== drop))).toEqual(orders(of, natural))
        }
        const alone = (numbers: number[]): string[] => numbers.map((number) => String(assign(of, number - 1).map((block) => block.condition))).sort()
        expect(alone(conduct(of, 1, conditions).filter((number) => number !== 1))).toEqual(alone(natural.slice(0, conditions)))
      }
    })
  })

  it('gives each place numbers of its own, as StudyLoop does', () => {
    const run = (planned: number, places: string[], over: Partial<StudyPlan> = {}): StudyPlan =>
      checkedPlan({ ...plan, protocolVersion: 7, ...over, participants: { ...plan.participants!, planned, places } })
    const numbers = (plan: StudyPlan): number[] => rangesOf(plan).flatMap(({ first, count }) => Array.from({ length: count }, (_, at) => first + at))
    const two = run(5, ['Hamburg', 'Christchurch'])
    // The same as in StudyLoop's test_assignment.py.
    expect(numbers(two)).toEqual([1, 2, 3, 51, 52])
    expect(numbers(run(100, ['Hamburg', 'Christchurch']))).toEqual([...Array(50).keys()].flatMap((at) => at + 1).concat([...Array(50).keys()].map((at) => at + 101)))
    const most = numbers(run(1000, [...'abcdefghijkl']))
    expect([Math.max(...most) < 901, new Set(most).size]).toEqual([true, most.length])
    for (const one of [run(5, ['Hamburg']), run(5, ['Hamburg', 'Christchurch'], { linked: true })]) expect(numbers(one)).toEqual([1, 2, 3, 4, 5])
    expect([50, 51, 100, 101, 901].map((number) => placeWith(two, number))).toEqual(['Hamburg', 'Christchurch', 'Christchurch', undefined, undefined])

    const at = (participant: string, place?: string): StudySession[] =>
      ['S01', 'S02'].map((session, index) => recorded(session, { participant, place, plan: two, condition: index ? 'B' : 'A' }))
    expect(['Hamburg', 'Christchurch', ''].map((place) => nextParticipant(two, [], false, place))).toEqual(['P01', 'P51', 'P01'])
    const both = [...at('P01', 'Hamburg'), ...at('P51', 'Christchurch'), ...at('P52', 'Christchurch')]
    expect(['Hamburg', 'Christchurch'].map((place) => nextParticipant(two, both, false, place))).toEqual(['P02', 'P53'])
    // Two labs of one folder never get the same number, whoever typed it.
    expect(nextParticipant(two, [...at('P01', 'Hamburg'), ...at('P02')], false, 'Hamburg')).toBe('P03')
    expect(grid(two, both).map(({ participant, done }) => `${participant} ${done}`)).toEqual(['P01 2', 'P02 0', 'P03 0', 'P51 2', 'P52 2'])
    expect(['Hamburg', 'Christchurch', ''].map((place) => nextPilot([], ['Hamburg', 'Christchurch'], place))).toEqual(['P901', 'P950', 'P901'])
  })

  it('goes on in a session that was prepared, and never in one whose calibration was refused', () => {
    const calibration = (accepted: boolean) => ({ accepted, savedTrackerCalibration: true }) as StudySession['calibration']
    expect(sessionIdFor('P02', [])).toBe('S01')
    expect(sessionIdFor('P02', [recorded('S01')])).toBe('S02')
    expect(sessionIdFor('P02', [recorded('S01'), recorded('S02', { stage: 'prepared' })])).toBe('S02')
    expect(sessionIdFor('P02', [recorded('S01', { stage: 'prepared', calibration: calibration(true) })])).toBe('S01')
    expect(sessionIdFor('P02', [recorded('S01', { stage: 'prepared', calibration: calibration(false) })])).toBe('S02')
  })

  it('knows the IDs StudyLoop gives to pilots', () => {
    expect(['P901', 'p999', ' P0950 '].every(isPilotId)).toBe(true)
    expect(['P01', 'P900', 'P1000', 'P9010', 'P90', '901', ''].some(isPilotId)).toBe(false)
  })

  it('reads a long participant number exactly, as StudyLoop does', () => {
    expect(studyLoopParticipant('P0099999999999999999')).toBe('P99999999999999999')
    expect(studyLoopParticipant('P100000000000000000000000')).toBe('P100000000000000000000000')
    // StudyLoop: index 12345678901234566, rotation index % 2 = 0, so the first condition comes first.
    const check = (participant: string) => checkSchedule(plan, [], at('S01', participant), 'participant', { taskId: 't1', condition: 'A' })
    expect(check('P12345678901234567')).toEqual({ position: 'Session 1 of 2', note: '' })
    expect(check('P' + '9'.repeat(400)).position).toBe('Session 1 of 2')
  })
})
