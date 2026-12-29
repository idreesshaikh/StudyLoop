import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, describe, expect, it } from 'vitest'
import { checkedPlan, type StudyPlan } from '@shared/protocol'
import { assign, checkSchedule, conditionOpen, nextParticipant, ownPlan } from '@shared/schedule'
import { planOf, setupFrom, setupOf, type StudySetup } from '@shared/setup'
import type { StudySession } from '@shared/study'
import { readSchedule } from '../src/main/schedule-file'

const setup: StudySetup = { id: 'a-study', conditions: [], tasks: [], planned: null, design: 'within-subjects', balanced: true, table: null, each: null, questionnaires: [], results: [], pictures: null, recorders: null, sites: [] }
const planned = (changes: Partial<StudySetup>): StudyPlan => checkedPlan({ ...planOf({ ...setup, ...changes }, 'Study')!, sha256: 'a'.repeat(64) })
const recorded = (plan: StudyPlan, participant: string, condition: string, over: Partial<StudySession> = {}): StudySession =>
  ({ participant, session: 'S01', stage: 'saved', role: 'participant', plan, condition, timestamp: 1, ...over }) as StudySession

describe('a schedule of the researcher’s own', () => {
  const folder = mkdtempSync(join(tmpdir(), 'schedule-'))
  afterAll(() => rmSync(folder, { recursive: true }))
  const read = (content: string | Buffer): ReturnType<typeof readSchedule> => {
    const path = join(folder, 'order.csv')
    writeFileSync(path, content)
    return readSchedule(path)
  }
  const table = 'participant,condition,task\nP02,With AI,Fix\nP02,Without AI,Add\nP01,Without AI,Fix\n'
  const from = async (content: string): Promise<StudyPlan> => planned(setupFrom(await read(content)))

  it('reads what spreadsheets and scripts save', async () => {
    const rows = [{ participant: 'P02', condition: 'With AI', task: 'Fix' }, { participant: 'P02', condition: 'Without AI', task: 'Add' }, { participant: 'P01', condition: 'Without AI', task: 'Fix' }]
    expect(await read(table)).toEqual({ file: 'order.csv', rows })
    for (const same of [table.replaceAll(',', ';'), table.replaceAll(',', '\t'), table.replaceAll('\n', '\r\n'), `\ufeff\n${table}\n,,\n`,
      table.replaceAll('P0', ''), table.replaceAll('P0', 'p00'), table.replace('With AI', '" With  AI"'), Buffer.from(`\ufeff${table}`, 'utf16le')]) {
      expect((await read(same)).rows, JSON.stringify(same.toString())).toEqual(rows)
    }
    expect((await read('participant,task\n1,"Read, then ""answer"""\n')).rows).toEqual([{ participant: 'P01', condition: '', task: 'Read, then "answer"' }])
    expect((await read(Buffer.from('participant,condition\n1,K\xfcrzer\n', 'latin1'))).rows[0].condition).toBe('Kürzer')
    // Typed with two kinds of accent: still one condition.
    expect(setupFrom(await read('participant,condition\n1,Cafe\u0301\n2,Caf\u00e9\n')).conditions).toHaveLength(1)
  })

  it('follows a session column, and otherwise the order of the rows', async () => {
    const given = await read('Session,Participant,Condition\n2,P01,A\nS1,P01,B\n1,P02,A\n')
    expect(given.rows.map(({ participant, condition }) => participant + condition)).toEqual(['P01B', 'P02A', 'P01A'])
  })

  it('says which row is wrong', async () => {
    const wrong: [string, string][] = [
      ['who,condition\n1,A\n', 'must name its columns'], ['participant,order\n1,2\n', 'must name its columns'], ['', 'must name its columns'],
      ['participant,condition\n', 'no sessions'], ['participant,condition\n1,A\n\n2,\n', 'Row 4 has no condition.'], ['participant,task\n1\n', 'Row 2 has no task.'],
      ['participant,condition\nAnna,A\n', 'Row 2: “Anna” isn’t a participant ID'], ['participant,condition\n0,A\n', 'isn’t a participant ID'],
      ['participant,session,condition\n1,x,A\n', 'Row 2: “x” isn’t a session number.'], ['participant,session,condition\n1,1,A\nP01,1,B\n', 'Row 3: P01 already has a session 1.']
    ]
    for (const [content, says] of wrong) await expect(read(content), content).rejects.toThrow(says)
  })

  it('states the whole design, and comes back from the plan the same', async () => {
    expect(setupFrom(await read(table))).toMatchObject({ conditions: ['With AI', 'Without AI'], tasks: ['Fix', 'Add'], design: 'within-subjects' })
    expect(setupFrom(await read(table), 'groups').design).toBe('within-subjects')
    const groups = planned(setupFrom(await read('participant,condition\n1,Expert\n2,Novice\n'), 'groups'))
    expect([groups.participants?.groups, setupOf(groups, []).design, conditionOpen(groups)]).toEqual([true, 'groups', false])
    expect(setupFrom(await read('participant,condition\n1,A\n1,A\n2,B\n')).design).toBe('between-subjects')
    for (const content of [table, 'participant,task\n1,Fix\n', 'participant,condition\n1,A\n2,B\n', 'participant,condition\n1,A\n']) {
      const next = { ...setup, ...setupFrom(await read(content)) }
      const plan = planned(next)
      const again = setupOf(plan, [])
      expect(again, content).toEqual({ ...next, design: again.design }) // which says nothing with one condition
      expect(plan.participants).not.toHaveProperty('tasksPerCondition')
    }
  })

  it('gives everyone their rows, in the table’s order of participants', async () => {
    const plan = await from(table)
    const check = (participant: string, sessions: StudySession[] = []) =>
      checkSchedule(plan, sessions, { participant, session: 'S09' }, 'participant', { taskId: '', condition: '' })
    expect(check('P02')).toEqual({ position: 'Session 1 of 2', note: '', scheduled: { taskId: 'fix', condition: 'With AI' } })
    expect(check('P02', [recorded(plan, 'P02', 'With AI')]).scheduled).toEqual({ taskId: 'add', condition: 'Without AI' })
    expect(check('P01').position).toBe('Session 1 of 1')
    expect(check('P03')).toEqual({ position: '', note: 'P03 isn’t in order.csv.' })
    // Pilots go through what the first participants will.
    expect(['P901', 'P902', 'P903'].map((id) => check(id).scheduled?.condition)).toEqual(['With AI', 'Without AI', 'With AI'])
    expect(nextParticipant(plan, [])).toBe('P02')
    expect(nextParticipant(plan, [recorded(plan, 'P02', 'With AI')])).toBe('P02')
    const done = [recorded(plan, 'P02', 'With AI'), recorded(plan, 'P02', 'Without AI', { session: 'S02' })]
    expect(nextParticipant(plan, [recorded(plan, 'P07', 'With AI'), ...done])).toBe('P01') // P07 is not in the table
    expect(nextParticipant(plan, [...done, recorded(plan, 'P01', 'Without AI')])).toBe('P03')
  })

  it('keeps in a session only what its participant was to do', async () => {
    const plan = await from(table)
    expect(checkedPlan(ownPlan(plan, 'P01')).participants?.table?.rows).toEqual([{ participant: 'P01', condition: 'Without AI', taskId: 'fix' }])
    expect(checkedPlan(ownPlan(plan, 'P03')).participants?.table?.rows).toEqual([])
    expect(assign(ownPlan(plan, 'P902'), 901)).toEqual(assign(plan, 901))
    const computed = planned({ tasks: ['Fix'] })
    expect(ownPlan(computed, 'P01')).toBe(computed)
    expect(() => checkedPlan({ ...plan, conditions: ['With AI', 'Other'] })).toThrow('names something the study doesn’t have')
  })
})
