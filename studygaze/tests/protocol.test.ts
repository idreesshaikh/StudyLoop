import { describe, expect, it } from 'vitest'
import { agentSummary, assignmentSummary, checkAssignment, checkedPlan, type StudyPlan, withoutAi } from '@shared/protocol'
import { assign, balancedAfter, checkSchedule, ownPlan } from '@shared/schedule'
import type { StudySession } from '@shared/study'
import { readStudyLoop } from '../src/main/protocol'
import { promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

describe('StudyLoop import', () => {
  const protocol = `protocolVersion: 7
study:
  id: usability
  title: "Interface comparison"
  researchers: [Private]
conditions: [A, B]
tasks:
  - id: search
    title: "Find a result"
    conditions: [A]
  - id: inspect
    title: "Compare"
participants:
  design: between-subjects
  counterbalanced: true
`
  async function read(text: string): Promise<StudyPlan> {
    const dir = await fs.mkdtemp(join(tmpdir(), 'gaze-protocol-'))
    try {
      await fs.writeFile(join(dir, 'usability-study.yaml'), text)
      return await readStudyLoop(join(dir, 'usability-study.yaml'))
    } finally { await fs.rm(dir, { recursive: true, force: true }) }
  }

  it('keeps which task goes with which condition, and leaves the researchers out', async () => {
    const plan = await read(protocol)
    expect(plan.studyId).toBe('usability')
    expect(JSON.stringify(plan)).not.toMatch(/private/i)
    expect(() => checkAssignment(plan, 'search', 'B')).toThrow('condition')
    expect(() => checkAssignment(plan, 'inspect', 'B')).not.toThrow()
    expect(() => checkAssignment(plan, '', 'A')).toThrow('task')
    expect(() => checkedPlan({ ...plan, tasks: [plan.tasks[0], plan.tasks[0]] })).toThrow('Duplicate')
    expect(() => checkedPlan({ ...plan, protocolVersion: 8 })).toThrow('Unsupported')
    expect(() => checkedPlan({ ...plan, conditions: ['B'] })).toThrow('unknown')
  })

  it('records the chats a study names, or every one it knows where prompts are counted and none is named', async () => {
    const recorders = 'instruments: {recorders: [screen, browser]}\n'
    const prompts = 'measures: [{id: E17, construct: prompts, fields: [session.aiPrompts]}]\n'
    const may = (tools: string): string => `aiAccess: {deviationStrategy: itt, conditions: {A: {aiAllowed: true, allowedTools: [${tools}], enforcement: [locked-environment], verification: [screen-recording]}}}\n`
    expect((await read(protocol + recorders + prompts + may('ChatGPT 5, Claude Code'))).sites).toEqual(['chatgpt.com'])
    expect((await read(protocol + recorders + prompts + may('Gemini'))).sites).toBeUndefined()
    expect((await read(protocol + recorders + prompts)).sites).toEqual(['chatgpt.com', 'claude.ai'])
    expect((await read(protocol + recorders)).sites).toBeUndefined()
    expect((await read(protocol + prompts)).sites).toBeUndefined()
  })

  it('takes the condition StudyLoop drew for each participant', async () => {
    const alone = await read(protocol)
    const plan = await read(`${protocol}---\ndrawnConditions:\n  P01: B\n  P03: A\n`)
    expect(plan.sha256).toBe(alone.sha256) // the same version of the protocol, however many participants it has
    const due = (participant: string) => checkSchedule(plan, [], { participant, session: 'S01' }, 'participant', { taskId: '', condition: '' })
    expect(due('P01')).toEqual({ position: 'Session 1 of 1', note: '', scheduled: { taskId: 'inspect', condition: 'B' } })
    expect(due('P03')).toMatchObject({ position: 'Session 1 of 2', scheduled: { condition: 'A' } })
    expect(due('P02').note).toBe('P02 isn’t in usability-study.yaml. Create their link in StudyLoop, then import its study file again.')
    expect(checkSchedule(alone, [], { participant: 'P01', session: 'S01' }, 'participant', { taskId: '', condition: '' }).note).toContain('Create the link of P01 there')
    expect(ownPlan(plan, 'P01').participants?.table?.rows).toEqual([{ participant: 'P01', condition: 'B', taskId: 'inspect' }])
    await expect(read(`${protocol}---\ndrawnConditions:\n  P01: C\n`)).rejects.toThrow()
    const groups = await read(`${protocol}  groups: true\n---\ndrawnConditions:\n  P01: B\n`)
    expect(groups.participants).toMatchObject({ groups: true, table: { rows: [{ participant: 'P01', condition: 'B' }] } })
  })

  it('gives each group of people its own conditions, and asks a new participant only for the group', async () => {
    const mixed = `protocolVersion: 7
study: {id: tools, title: Tools}
factors: [[Old, New], [Novices, Experts]]
conditions: [Old + Novices, Old + Experts, New + Novices, New + Experts]
tasks:
  - {id: t1, title: First}
  - {id: t2, title: Second}
participants: {design: within-subjects, counterbalanced: true, secondFactor: between-subjects%}
`
    const recorders = 'instruments: {recorders: [gaze]}\n'
    const drawn = await read(mixed.replace('%', '') + recorders)
    const arms = [['Old + Novices', 'New + Novices'], ['Old + Experts', 'New + Experts']]
    expect(drawn.participants?.arms).toEqual(arms)
    expect(checkedPlan(JSON.parse(JSON.stringify(drawn)))).toEqual(drawn) // as saved with the session
    expect(() => checkedPlan({ ...drawn, participants: { ...drawn.participants!, arms: [arms[0], arms[0]] } })).toThrow('groups')
    expect(balancedAfter(drawn)).toEqual({ conditions: 4, all: 8 })
    const own = (index: number): string => assign(drawn, index).map(({ condition }) => condition).sort().reverse().join()
    for (const pair of [0, 1, 2, 3]) expect([own(pair * 2), own(pair * 2 + 1)].sort()).toEqual(arms.map((arm) => [...arm].sort().reverse().join()).sort())
    const due = (plan: StudyPlan, participant: string, condition = '') => checkSchedule(plan, [], { participant, session: 'S01' }, 'participant', { taskId: '', condition })
    expect(due(drawn, 'P01')).toMatchObject({ note: '', position: 'Session 1 of 2' })
    expect(due(drawn, 'P01').begins).toBeUndefined()

    const groups = await read(mixed.replace('%', ', groups: true') + recorders)
    // The third participant starts with the new one, whichever group they are in.
    expect(due(groups, 'P03')).toEqual({ note: '', position: 'Session 1 of 2', scheduled: { taskId: 't1', condition: '' }, begins: ['New + Novices', 'New + Experts'] })
    expect(due(groups, 'P03', 'Old + Experts').scheduled).toEqual({ taskId: 't1', condition: 'New + Experts' })
    const first = { participant: 'P03', session: 'S01', stage: 'saved', role: 'participant', plan: groups, condition: 'New + Experts', timestamp: 1 } as StudySession
    const next = checkSchedule(groups, [first], { participant: 'P03', session: 'S02' }, 'participant', { taskId: '', condition: '' })
    expect(next).toEqual({ note: '', position: 'Session 2 of 2', scheduled: { taskId: 't2', condition: 'Old + Experts' } })

    // With a link, StudyLoop says who is what, and both sessions follow from it.
    const linked = await read(`${mixed.replace('%', '')}---\ndrawnConditions:\n  P02: New + Experts\n`)
    expect(linked.participants?.table?.rows.map(({ condition }) => condition)).toEqual(['Old + Experts', 'New + Experts'])
  })

  it('gives out the conditions itself when nobody joins with a link', async () => {
    const alone = await read(`${protocol}instruments:\n  recorders: [gaze]\n`)
    expect([alone.linked, (await read(protocol)).linked, (await read(`${protocol}instruments:\n  recorders: [gaze]\n  studycode: {}\n`)).linked]).toEqual([undefined, true, true])
    const due = (plan: StudyPlan, participant: string, condition = '') => checkSchedule(plan, [], { participant, session: 'S01' }, 'participant', { taskId: '', condition })
    const pair = ['P01', 'P02'].map((participant) => due(alone, participant).scheduled!.condition)
    expect(pair.sort()).toEqual(['A', 'B'])
    expect(due(alone, 'P01').note).toBe('')
    // People bring their group along: New Session asks for it.
    const groups = await read(`${protocol}  groups: true\ninstruments:\n  recorders: [gaze]\n`)
    expect(due(groups, 'P01')).toMatchObject({ note: '', scheduled: { condition: '' } })
    expect(due(groups, 'P01', 'B')).toMatchObject({ note: '', scheduled: { taskId: 'inspect', condition: 'B' } })
  })
})

it("reads an older protocol: a condition's own agent fields become its levels", async () => {
  const plan = await readStudyLoop(join(process.cwd(), 'demo/agent-debugging/protocol.yaml'))
  for (const condition of ['socratic', 'direct']) expect(() => checkAssignment(plan, 'D03', condition)).not.toThrow()
  expect(() => checkAssignment(plan, 'D03', 'unassigned')).toThrow('condition')
  expect(plan.tasks[0]).toEqual({ id: 'D03', title: expect.any(String), conditions: undefined })
  expect(plan.levels).toEqual({ socratic: { tutoring: 'socratic' }, direct: { tutoring: 'direct' } })
  expect(agentSummary(plan.agents?.socratic)).toBe('Terminal agent')
  expect(assignmentSummary(plan, 'direct')).toBe('tutoring: direct, Terminal agent')
  expect(checkedPlan(JSON.parse(JSON.stringify(plan)))).toEqual(plan) // as saved with the session
})

it('checks condition levels', () => {
  const base = { studyId: 's', title: 't', protocolVersion: 6, sha256: 'a'.repeat(64), conditions: ['A', 'B'], tasks: [] }
  expect(checkedPlan({ ...base, levels: { A: { hint: 'confirming' } } }).levels).toEqual({ A: { hint: 'confirming' } })
  expect(checkedPlan(base).levels).toBeUndefined()
  expect(() => checkedPlan({ ...base, levels: { C: { hint: 'x' } } })).toThrow('unknown condition')
  expect(() => checkedPlan({ ...base, levels: { A: { 'two words': 'x' } } })).toThrow('factor name')
  expect(() => checkedPlan({ ...base, levels: { A: { hint: '' } } })).toThrow('level of hint')
})

it('reads conditions named like JavaScript object members, and one-line text by its characters', () => {
    const base = { studyId: 's', title: 'T', protocolVersion: 6, sha256: 'a'.repeat(64), tasks: [] }
    // As JSON gives them: "__proto__" is then an ordinary key.
    const plan = checkedPlan(JSON.parse(`{"studyId":"s","title":"T","protocolVersion":6,"sha256":"${'a'.repeat(64)}","tasks":[],
      "conditions":["control","constructor","__proto__"], "levels":{"__proto__":{"hint":"on"}},
      "agents":{"constructor":{"channel":"terminal","toString":"x"}}, "aiAccess":{"deviationStrategy":"itt",
      "conditions":{"control":{"aiAllowed":false,"enforcement":["instruction"],"verification":["self-report"]}}}}`))
    expect(assignmentSummary(plan, 'constructor')).toBe('toString: x, Terminal agent')
    expect(assignmentSummary(plan, '__proto__')).toBe('hint: on')
    expect(() => checkAssignment(plan, undefined, 'toString')).toThrow()
    expect(() => checkedPlan({ ...base, conditions: ['Caf\u00e9', 'Cafe\u0301'] })).toThrow('Duplicate')
    for (const text of ['a\u2028b', 'a\u0085b']) expect(() => checkedPlan({ ...base, conditions: [text] })).toThrow('one line')
    expect(checkedPlan({ ...base, conditions: ['\u{1F600}'.repeat(80)] }).conditions).toHaveLength(1)
  })

it('checks agent settings and keeps them optional', () => {
  const base = { studyId: 's', title: 't', protocolVersion: 6, sha256: 'a'.repeat(64), conditions: ['A', 'B'], tasks: [] }
  expect(checkedPlan(base).agents).toBeUndefined()
  const plan = checkedPlan({ ...base, agents: { A: { channel: 'ide-extension', model: 'qwen3-8b', reasoning: 'off' } } })
  expect(agentSummary(plan.agents?.A)).toBe('IDE extension, qwen3-8b, reasoning off')
  expect(() => checkedPlan({ ...base, agents: { C: {} } })).toThrow('unknown condition')
  expect(() => checkedPlan({ ...base, agents: { A: { channel: 'email' } } as never })).toThrow('agent channel')
  expect(() => checkedPlan({ ...base, agents: { A: { verified: true } } as never })).toThrow('level of verified')
})

it('retains the declared access checks without claiming compliance', async () => {
  const plan = await readStudyLoop(join(process.cwd(), 'demo/agent-debugging/protocol.yaml'))
  expect(plan.aiAccess).toMatchObject({
    deviationStrategy: 'itt',
    conditions: { socratic: { aiAllowed: true, enforcement: ['instruction'], verification: ['self-report'] } }
  })
  expect(() => checkedPlan({ ...plan, aiAccess: { ...plan.aiAccess!, deviationStrategy: 'guess' } })).toThrow('AI access')
  expect(checkedPlan(plan)).toEqual(plan)
})

it('keeps the recorders a study needs, each once, and that it needs none', () => {
  const plan = checkedPlan({ studyId: 's', title: 'S', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['A'], tasks: [],
    recorders: ['gaze', 'screen', 'browser', 'studyhelp', 'gaze'] })
  expect(plan.recorders).toEqual(['gaze', 'screen', 'browser', 'studyhelp'])
  expect(checkedPlan({ ...plan, recorders: [] }).recorders).toEqual([])
  expect(checkedPlan({ ...plan, recorders: undefined })).not.toHaveProperty('recorders')
  expect(() => checkedPlan({ ...plan, recorders: ['../x'] })).toThrow('recorders')
})

it('knows the conditions without AI, from the rules or from their names alone', () => {
  const base = { studyId: 's', title: 'S', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['Without AI', 'With AI'], tasks: [] }
  const plan = checkedPlan({ ...base, controlConditions: ['Without AI'] })
  expect(plan.controlConditions).toEqual(['Without AI'])
  expect(['Without AI', 'With AI', null].map((condition) => withoutAi(plan, condition))).toEqual([true, false, false])
  const rule = (aiAllowed: boolean) => ({ aiAllowed, enforcement: ['none'], verification: ['none'] })
  expect(withoutAi(checkedPlan({ ...base, aiAccess: { deviationStrategy: 'itt', conditions: { 'Without AI': rule(false), 'With AI': rule(true) } } }), 'Without AI')).toBe(true)
  expect(checkedPlan(base).controlConditions).toBeUndefined()
  expect(() => checkedPlan({ ...base, controlConditions: ['No AI'] })).toThrow('without AI')
})
