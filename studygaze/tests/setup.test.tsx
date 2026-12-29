import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { checkedPlan, type StudyPlan } from '@shared/protocol'
import { assign, balancedAfter, checkSchedule, grid, nextParticipant, scheduleOf } from '@shared/schedule'
import { READY, changed, hostsIn, lines, planOf, recordersOf, setupFrom, setupOf, sitesOf, surveysOf, tasksEach, withNames, type StudySetup } from '@shared/setup'
import type { Survey } from '@shared/questionnaire/model'
import { keysOf, keysSaid } from '@shared/questionnaires'
import type { StudySession } from '@shared/study'
import { Setup } from '../src/renderer/src/views/Setup'

const setup: StudySetup = { id: 'a-study', conditions: ['With AI', 'Without AI'], tasks: ['Fix the bug', 'Add the feature'],
  planned: null, design: 'within-subjects', balanced: true, table: null, each: null, questionnaires: [], results: [], pictures: null, recorders: null, sites: [] }
const own: Survey = { id: 'control', version: '1.0', title: 'Control', timing: 'post-task', language: 'en', scoring: 'none', translations: { de: { felt: 'Ich hatte die Kontrolle' } },
  items: [{ id: 'felt', text: 'I felt in control', scale: { min: 1, max: 5, lowLabel: 'No', highLabel: 'Yes' } }] }
const planned = (changes: Partial<StudySetup> = {}): StudyPlan => checkedPlan({ ...planOf({ ...setup, ...changes }, 'Study')!, sha256: 'a'.repeat(64) })
const many = (count: number): number[] => Array.from({ length: count }, (_, index) => index)
const recorded = (plan: StudyPlan, participant: string, condition: string, over: Partial<StudySession> = {}): StudySession =>
  ({ participant, session: 'S01', stage: 'saved', role: 'participant', plan, condition, timestamp: 1, ...over }) as StudySession

describe('a study set up in the app', () => {
  it('reads names one per line, each once, however its accents and spaces were typed', () => {
    expect(lines('  With   AI \n\nWithout AI\nWith AI\n')).toEqual(['With AI', 'Without AI'])
    expect(lines('Cafe\u0301\nCaf\u00e9')).toHaveLength(1)
    expect(lines(' \n')).toEqual([])
  })

  it('becomes a plan, and the same setup again', () => {
    expect(planned()).toMatchObject({ studyId: 'a-study', title: 'Study', protocolVersion: 7, local: true, conditions: setup.conditions,
      tasks: [{ id: 'fix-the-bug', title: 'Fix the bug' }, { id: 'add-the-feature', title: 'Add the feature' }],
      participants: { design: 'within-subjects', counterbalanced: true, tasksPerCondition: 1 } })
    for (const changes of [{}, { design: 'between-subjects' }, { design: 'groups' }, { balanced: false }, { each: 2 }, { planned: 24 }, { conditions: [], tasks: [], planned: 24 }, { conditions: [], tasks: [], questionnaires: READY }, { questionnaires: [own, { ...READY[0], conditions: ['With AI'], tasks: ['Fix the bug'] }] }, { questionnaires: [{ ...own, timing: 'each-picture' }], pictures: { folder: 'Art', files: ['a.png'], seconds: 5, random: true } }, { conditions: [] },
      { recorders: ['gaze', 'browser'], sites: ['wikipedia.org'] }, { conditions: [], tasks: [], recorders: [] }] as Partial<StudySetup>[]) {
      const next = { ...setup, ...changes }
      const plan = { ...planned(changes), surveys: surveysOf(next) as StudyPlan['surveys'] }
      expect(setupOf(plan, [])).toEqual(next)
    }
    expect(planOf({ ...setup, conditions: [], tasks: [] }, 'Study')).toBeNull()
    // Two titles that read the same as an ID, and one without a Latin letter.
    expect(planned({ tasks: ['Fix it!', 'Fix it?', '修复'] }).tasks.map((task) => task.id)).toEqual(['fix-it', 'fix-it-2', 'task'])
  })

  it('asks a questionnaire in the conditions it is for, also once they have other names', () => {
    const only = { ...setup, questionnaires: [{ ...own, conditions: ['With AI'] }] }
    expect(withNames(only, 'conditions', ['With AI!', 'Without AI'])).toEqual({ conditions: ['With AI!', 'Without AI'], questionnaires: [{ ...own, conditions: ['With AI!'] }] })
    const asked = (conditions: string[]) => surveysOf({ ...only, ...withNames(only, 'conditions', conditions) })[0].conditions
    expect([asked(['Without AI']), asked(['With AI', 'Without AI', 'By hand']), asked(['With AI'])]).toEqual([undefined, ['With AI'], undefined])
    // With the tasks too, which a plan names by their IDs.
    const bug = { ...setup, questionnaires: [{ ...own, tasks: ['Fix the bug'] }] }
    const done = (tasks: string[]) => surveysOf({ ...bug, ...withNames(bug, 'tasks', tasks) })[0].tasks
    expect([done(['Fix the bug', 'Add the feature']), done(['Fix a bug', 'Add the feature']), done(['Fix the bug']), done(['Add the feature'])]).toEqual([['fix-the-bug'], ['fix-a-bug'], undefined, undefined])
  })

  it('says which keys a picture is rated with', () => {
    const scale = { lowLabel: 'No', highLabel: 'Yes' }
    expect([{ ...scale, min: 1, max: 7 }, { ...scale, min: 0, max: 1 }].map((one) => [keysOf(one), keysSaid(one)])).toEqual([
      [['1', '2', '3', '4', '5', '6', '7'], 'the keys 1 to 7'], [['ArrowLeft', 'ArrowRight'], 'the arrow keys']])
  })

  it('gives everyone every task once, as far as the conditions share them evenly', () => {
    const each = (conditions: number, tasks: number, design: StudySetup['design'] = 'within-subjects', stated: number | null = null): number =>
      tasksEach({ conditions: many(conditions).map(String), tasks: many(tasks).map(String), design, each: stated })
    expect([each(2, 4), each(2, 3), each(3, 2), each(2, 0), each(0, 3), each(2, 3, 'between-subjects')]).toEqual([2, 1, 1, 1, 3, 3])
    expect([each(2, 4, 'within-subjects', 3), each(2, 2, 'within-subjects', 3)]).toEqual([3, 1]) // a stated number, while there are as many tasks
  })

  it('records what its setup says, or else what the last session did', () => {
    const requested = { gaze: 'none' as const, browser: true, replay: false, codegrits: false, vscode: true }
    const last = recorded(planned(), 'P01', 'With AI', { requested, browser: { sites: ['claude.ai'] } as StudySession['browser'] })
    expect(recordersOf(undefined, [], true)).toEqual(['gaze'])
    expect(recordersOf(undefined, [], false)).toEqual([])
    expect(recordersOf(planned(), [last], true)).toEqual(['browser', 'vscode'])
    expect(recordersOf(planned({ recorders: [] }), [last], true)).toEqual([])
    expect(recordersOf(planned({ recorders: ['screen', 'intellij'] }), [last], true)).toEqual(['gaze', 'screen', 'intellij']) // the gaze on code
    expect([sitesOf(planned(), [last]), sitesOf(planned({ sites: ['localhost'] }), [last]), sitesOf(undefined, [])]).toEqual([['claude.ai'], ['localhost'], []])
  })

  it('takes a website’s name from an address however it was typed or pasted', () => {
    expect(hostsIn('https://en.wikipedia.org/wiki/Cat?x=1, *.GitHub.com\nlocalhost:3000 github.com')).toEqual(['en.wikipedia.org', 'github.com', 'localhost'])
    expect(planned({ sites: ['localhost', 'en.wikipedia.org'] }).sites).toEqual(['localhost', 'en.wikipedia.org'])
    expect(() => planned({ sites: ['wikipedia'] })).toThrow('such as wikipedia.org')
  })

  it('starts with the conditions typed for sessions recorded before it had a setup', () => {
    const rows = [recorded(planned(), 'P02', 'B'), recorded(planned(), 'P01', 'A'), recorded(planned(), 'P03', 'A', { condition: null })]
    expect(setupOf(undefined, rows.map((row) => ({ ...row, plan: undefined }))).conditions).toEqual(['A', 'B'])
    expect(setupOf(undefined, []).id).toMatch(/^[0-9a-f-]{36}$/)
  })

  it('lists everyone planned, and anyone recorded besides them, with how much of theirs is recorded', () => {
    const plan = planned({ planned: 3 })
    const rows = [recorded(plan, 'P01', 'With AI'), recorded(plan, 'P01', 'Without AI', { session: 'S02' }), recorded(plan, 'P02', 'With AI'),
      recorded(plan, 'P02', 'Without AI', { excluded: 'a technical problem' }), recorded(plan, 'P05', 'With AI', { stage: 'recording' }),
      recorded(plan, 'P901', 'With AI', { role: 'pilot' }), recorded(plan, 'P06', 'With AI', { startupFailed: true })] as StudySession[]
    const found = (from: StudyPlan, sessions: StudySession[]): string[] => grid(from, sessions).map(({ participant, blocks, done }) => `${participant} ${done}/${blocks.length}`)
    expect(found(plan, rows)).toEqual(['P01 2/2', 'P02 1/2', 'P03 0/2', 'P05 0/2'])
    expect(found(planned(), [])).toHaveLength(6) // nobody said how many
    expect(found(plan, [recorded(plan, 'P02', 'With AI', { simulated: true })])).toEqual(['P01 0/2', 'P02 1/2', 'P03 0/2']) // a rehearsal
  })

  it('balances the order after as many participants as it says', () => {
    for (const changes of [{}, { tasks: ['1', '2', '3'] }, { conditions: ['A', 'B', 'C'] }, { conditions: ['A', 'B', 'C', 'D'], tasks: [] }, { design: 'between-subjects' }] as Partial<StudySetup>[]) {
      const plan = planned(changes)
      const { conditions, all } = balancedAfter(plan)
      const firsts = (participants: number, of: 'condition' | 'taskId'): number[] => {
        const count = new Map<string, number>()
        for (const index of many(participants)) { const block = assign(plan, index)[0]; count.set(block[of], (count.get(block[of]) ?? 0) + 1) }
        return [...count.values()]
      }
      expect(new Set(firsts(conditions, 'condition')).size, JSON.stringify(changes)).toBe(1)
      expect(firsts(conditions, 'condition')).toHaveLength(plan.conditions.length)
      expect(new Set(firsts(all, 'taskId')).size).toBe(1)
      expect(assign(plan, 0).map((block) => block.taskId)).toEqual(assign(plan, all).map((block) => block.taskId))
    }
  })

  it('draws between-subjects conditions itself: one of each in every block, in an order that varies', () => {
    const plan = planned({ design: 'between-subjects', conditions: ['A', 'B', 'C'] })
    const given = many(3000).map((index) => assign(plan, index)[0].condition)
    const blocks = many(1000).map((index) => given.slice(index * 3, index * 3 + 3).join(''))
    expect(blocks.every((block) => [...block].sort().join('') === 'ABC')).toBe(true)
    // Each of the six orders about 167 times; 5 standard deviations are 59.
    for (const order of ['ABC', 'ACB', 'BAC', 'BCA', 'CAB', 'CBA']) expect(Math.abs(blocks.filter((block) => block === order).length - 1000 / 6)).toBeLessThan(59)
    expect(many(30).map((index) => assign({ ...plan }, index)[0].condition)).toEqual(given.slice(0, 30)) // the same tomorrow
    expect(many(30).map((index) => assign({ ...plan, studyId: 'another' }, index)[0].condition)).not.toEqual(given.slice(0, 30))
  })

  it('tells the researcher the condition, and keeps a participant in the one they had', () => {
    const plan = planned({ design: 'between-subjects' })
    const first = assign(plan, 0)[0]
    const check = (sessions: StudySession[], session: string) => checkSchedule(plan, sessions, { participant: 'P01', session }, 'participant', { taskId: '', condition: '' })
    expect(check([], 'S01')).toEqual({ position: 'Session 1 of 2', note: '', scheduled: { taskId: first.taskId, condition: first.condition } })
    const other = plan.conditions.find((name) => name !== first.condition)!
    expect(check([recorded(plan, 'P01', other)], 'S02').scheduled?.condition).toBe(other)
    // Renamed since: the plan decides again.
    expect(plan.conditions).toContain(check([recorded(plan, 'P01', 'Old name')], 'S02').scheduled?.condition)
    expect(nextParticipant(plan, [recorded(plan, 'P01', other)])).toBe('P01')
    expect(scheduleOf(plan, [recorded(plan, 'P01', other)], 1).map((block) => block.condition)).toEqual([other, other])
  })
})

describe('groups that people belong to already', () => {
  const plan = planned({ design: 'groups', conditions: ['Novices', 'Experts'] })
  const novice = recorded(plan, 'P01', 'Novices')

  it('never says which group a new participant is in, but gives them their task', () => {
    const check = (condition: string, sessions: StudySession[] = [], session = 'S01') =>
      checkSchedule(plan, sessions, { participant: 'P01', session }, 'participant', { taskId: '', condition })
    const taskId = assign(plan, 0)[0].taskId
    expect(plan.participants).toMatchObject({ design: 'between-subjects', groups: true })
    expect(check('')).toEqual({ position: 'Session 1 of 2', note: '', scheduled: { taskId, condition: '' } })
    expect(check('Experts').scheduled).toEqual({ taskId, condition: 'Experts' })
    expect(check('', [novice], 'S02').scheduled?.condition).toBe('Novices')
  })

  it('leaves the group open in the schedule until it is known', () => {
    expect(grid({ ...plan, participants: { ...plan.participants!, planned: 2 } }, [novice]).map(({ blocks }) => blocks.map(({ condition }) => condition)))
      .toEqual([['Novices', 'Novices'], ['', '']])
    // Nobody makes up for an excluded novice: whoever comes next brings their own group along.
    expect(nextParticipant(plan, [{ ...novice, excluded: 'Asleep' }])).toBe('P02')
  })
})

describe('the Setup page', () => {
  const page = (plan: StudyPlan | undefined, sessions: StudySession[] = [], recording = false, extensions: string[] = []): string => renderToStaticMarkup(createElement(Setup, {
    study: { folder: '/s', name: 'Study', plan }, snapshot: { sessions, browser: { recorders: [{ recorder: 'eeg', title: 'EEG', captures: [], content: 'metadata-only' }] } as never, eyeTracking: true, extensions }, recording, onNew: vi.fn(), onImport: vi.fn(), onTable: vi.fn(), onPictures: vi.fn(), onPreview: vi.fn(), onSave: vi.fn() }))
  const editable = (html: string): boolean => !/<textarea[^>]*readonly/i.test(html)

  it('shows who does what as soon as there is something to do', () => {
    expect(page(undefined)).not.toContain('Schedule')
    const html = page(planned())
    expect(html).toContain('Session 2')
    expect(html).not.toContain('Session 3')
    expect(html).toContain('Balanced after every 4 participants, the conditions alone after 2')
    expect(page(planned({ balanced: false, tasks: [] }))).toContain('The same for everyone')
  })

  it('gives everyone the tasks as listed, and shares them out when each does only some', () => {
    const alone = changed(setupOf(undefined, []), { tasks: ['Read', 'Build', 'Test'] })
    const all = page(planned(alone))
    expect(all).toContain('The same for everyone')
    expect(changed(alone, { conditions: ['Old', 'New'] }).balanced).toBe(true)
    expect(changed({ ...alone, balanced: true }, { planned: 20 }).balanced).toBe(true)
    const some = page(planned({ ...alone, each: 1 }))
    expect(some).toContain('Changes by participant')
    const offered = (html: string): number => html.split('value="listed"').length
    expect(offered(some)).toBe(offered(all) - 1)
  })

  it('says that a participant’s group is asked for, and that one session needs no order', () => {
    expect(page(planned({ design: 'groups' }))).toContain('New Session asks for each participant’s group')
    expect(page(planned({ design: 'groups', tasks: [] }))).toContain('>None</option>')
  })

  it('says that each does the conditions of their own group, and how many sessions that is', () => {
    const conditions = ['Old + Novices', 'Old + Experts', 'New + Novices', 'New + Experts']
    const html = page({ ...planned({ conditions }), local: undefined, participants: { design: 'within-subjects', counterbalanced: true, groups: true,
      arms: [['Old + Novices', 'New + Novices'], ['Old + Experts', 'New + Experts']] } })
    for (const text of ['>Within-subjects<', 'Each does those of their group', '>Tasks per condition<', '2 sessions each', 'New Session asks for each participant’s group']) expect(html).toContain(text)
  })

  it('names a session by its version while nobody knows the group, and by its condition afterwards', () => {
    const arms = [['Old + Novices', 'New + Novices'], ['Old + Experts', 'New + Experts']]
    const plan = { ...planned({ conditions: arms.flat() }), local: undefined, participants: { design: 'within-subjects' as const, counterbalanced: true, groups: true as const, arms } }
    const order = (number: number, sessions: StudySession[] = []) => scheduleOf(plan, sessions, number).map((block) => block.condition)
    expect([1, 2, 3, 4].map((number) => order(number).join())).toEqual(['Old,New', 'Old,New', 'New,Old', 'New,Old'])
    expect(order(3, [recorded(plan, 'P03', 'New + Experts')])).toEqual(['New + Experts', 'Old + Experts'])
  })

  it('says when everyone gets a task twice, unless there is only one', () => {
    const tasks = ['Tides', 'Bees']
    const three = { conditions: ['One', 'Two', 'Three'] }
    expect(page(planned({ ...three, tasks }))).toContain('With 3 sessions and 2 tasks, everyone repeats a task.')
    for (const plan of [planned(), planned({ ...three, tasks: tasks.slice(0, 1) }), planned({ ...three, design: 'between-subjects', tasks })]) expect(page(plan)).not.toContain('repeats a task')
  })

  it('switches on what the study records, and names a website that isn’t one', () => {
    const switches = (html: string): Record<string, boolean> => Object.fromEntries([...html.matchAll(/<label[^>]*>([^<]+)<\/label>(?:<small[^>]*>[^<]*<\/small>)?<\/div><div class="row-value"><input type="checkbox"[^>]*?( checked="")?[^>]*?\/>/g)]
      .map(([input, name]) => [name, input.includes('checked=""')]))
    // Only what this Mac was told to offer in Settings, and whatever is connected.
    expect(switches(page(undefined))).toEqual({ 'Eye tracking': true, EEG: false })
    expect(page(undefined)).not.toContain('Websites')
    expect(switches(page(undefined, [], false, ['agents', 'browser']))).toEqual({ 'Eye tracking': true, Browser: false, 'Coding agents': false, EEG: false })
    const plan = planned({ recorders: ['browser', 'eeg', 'thermometer'], sites: ['wikipedia.org'] })
    expect(switches(page(plan))).toEqual({ 'Eye tracking': false, Browser: true, EEG: true, thermometer: true })
    expect(page(plan, [], false, ['intellij'])).toMatch(/Needs eye tracking.*Not connected/)
    expect(page(plan)).toMatch(/value="wikipedia\.org"/)
    // Also in a study from StudyLoop, which knows nothing of this Mac.
    expect(page({ ...plan, local: undefined })).not.toMatch(/value="wikipedia\.org"[^>]*disabled/)
  })

  it('states the pictures it shows, which are chosen here for a study from StudyLoop too', () => {
    expect(page(undefined)).toContain('PNG or JPEG files')
    const plan = planned({ pictures: { folder: 'Paintings', files: ['a.png', 'b.png'], seconds: null, random: false } })
    const html = page(plan)
    for (const text of ['2 pictures', '>Paintings<', 'Until the space bar', 'By the pictures’ names']) expect(html).toContain(text)
    const imported = page({ ...plan, local: undefined })
    expect(imported).toContain('Made in StudyLoop. Only its pictures and what it records are changed here.')
    expect([editable(imported), /<select[^>]*disabled=""[^>]*><option value="">Nothing/.test(imported)]).toEqual([false, false])
    const surveys = surveysOf({ ...setup, questionnaires: [{ ...own, timing: 'each-picture' }] }) as StudyPlan['surveys']
    expect(page({ ...plan, surveys, pictures: undefined, local: undefined })).toContain('is-danger" role="status">“Control” is asked after each picture. Choose the pictures.')
  })

  it('lists what participants are asked, with a way to change it and to add more', () => {
    const of = (over: Partial<StudyPlan> = {}): string => page({ ...planned(), surveys: surveysOf({ ...setup, questionnaires: [{ ...own, conditions: ['With AI'], tasks: ['Fix the bug'] }, READY[0]] }) as StudyPlan['surveys'], ...over })
    const html = of()
    for (const text of ['After each session, in With AI, with “Fix the bug”, 1 question, English and German', 'aria-label="Edit Control…"', 'aria-label="Remove Control"', 'New Questionnaire…', 'From a File…', `<option value="${READY[1].id}">`]) expect(html).toContain(text)
    expect(html).not.toContain(`<option value="${READY[0].id}">`) // it is there already
    const imported = of({ local: undefined })
    expect(imported).toContain('After each session, in With AI')
    expect(imported).not.toMatch(/Edit Control|New Questionnaire/)
    expect(page({ ...planned(), local: undefined })).toContain('StudyGaze asks nothing')
  })

  it('names a folder of pictures that is for nobody', () => {
    const of = (...files: string[]): string => page(planned({ conditions: ['Plain', 'Bold'], pictures: { folder: 'Texts', files, seconds: 5, random: true } }))
    expect(of('Plain/1.png', 'bold/1.png')).toContain('2 pictures, 2 folders')
    expect(of('Plain/1.png', 'bold/1.png')).not.toContain('No condition or task')
    expect(of('Plain/1.png', 'Blod/1.png')).toContain('<p class="toolbar-note is-danger" role="status">No condition or task is called “Blod”, so its pictures aren’t shown.')
    expect(of('Plian/1.png', 'Blod/1.png')).toContain('No condition or task is called “Plian” or “Blod”, so their pictures aren’t shown.')
  })

  it('shows a schedule of the researcher’s own in full, with nothing left to type', () => {
    const rows = Array.from({ length: 9 }, (_, index) => ({ participant: `P1${index}`, condition: index % 2 ? 'A' : 'B', task: '' }))
    const html = page(planned(setupFrom({ file: 'order.csv', rows: [...rows, { participant: 'P10', condition: 'A', task: '' }] })))
    expect(html).toContain('P18')
    expect(html).toContain('<option value="table" selected="">order.csv</option>')
    expect(html).toContain('>9</div>') // the planned participants
    expect(html).toContain('1 to 2 sessions each')
    expect(html.match(/<small[^>]*>From the table/g)).toHaveLength(3)
    expect(html.match(/<textarea[^>]*readonly/gi)).toHaveLength(2) // the results stay the researcher's
  })

  it('protects a setup that participants were recorded with, and one made in StudyLoop', () => {
    const plan = planned()
    expect(editable(page(plan))).toBe(true)
    expect(editable(page(plan, [recorded(plan, 'P901', 'With AI', { role: 'pilot' })]))).toBe(true) // a pilot is there to change it
    const kept = page(plan, [recorded(plan, 'P01', 'With AI')])
    expect(editable(kept)).toBe(false)
    expect(kept).toContain('1 session recorded with this setup.')
    expect(kept).toContain('>Change<')
    // It reads as text, without a control that nobody could use.
    expect(kept).not.toMatch(/<select|<input/)
    for (const text of ['>Within-subjects<', '>Balanced<', '>On<', '>Off<']) expect(kept).toContain(text)
    expect(editable(page(plan, [], true))).toBe(false)
    expect(page(planned({ planned: 12, tasks: [] }), [recorded(plan, 'P01', 'With AI'), recorded(plan, 'P01', 'Without AI', { session: 'S02' })])).toContain('1 finished')
    // What only StudyLoop can change is text: the menus left are the pictures’.
    const theirs = page({ ...planned({ planned: 24 }), local: undefined })
    for (const text of ['>24<', '>Within-subjects<', '>Balanced<']) expect(theirs).toContain(text)
    expect([theirs.includes('<option value="between-subjects"'), theirs.includes('>Statements<'), theirs.match(/<select/g)?.length]).toEqual([false, false, 1])
    expect(theirs).toContain('>Pictures<')
    expect(theirs).not.toContain('Picture order')
    const between = { ...plan, local: undefined, participants: { design: 'between-subjects' as const, counterbalanced: true } }
    const imported = page({ ...between, linked: true })
    expect(editable(imported)).toBe(false)
    expect(imported).toContain('Drawn in StudyLoop')
    expect(page(between)).toContain('<th scope="row">P01</th>') // nobody joins with a link, so the app gives out the conditions
    const known = page({ ...plan, local: undefined, participants: { design: 'between-subjects', counterbalanced: true,
      table: { file: 'loop-study.yaml', rows: ['P01', 'P901'].map((participant) => ({ participant, condition: 'With AI', taskId: plan.tasks[0].id })) } } })
    expect(known.match(/0 of 1/g)).toHaveLength(2)
    expect(known).toContain('Changes by participant') // the order is still StudyLoop's
    expect(known).not.toContain('loop-study.yaml')
    expect(page({ ...plan, local: undefined, participants: undefined })).toContain('Not stated')
    // The areas a study from StudyLoop is about, and where they are drawn.
    const items = [{ id: 'price_tag', text: 'Price tag?', scale: { min: 0, max: 1, step: 1, lowLabel: 'No', highLabel: 'Yes' } }]
    const areas = { id: 'areas', version: '1.0', title: 'Areas', timing: 'post-task' as const, answeredBy: 'gaze' as const, scoring: 'none' as const, items, sha256: 'a'.repeat(64) }
    const looked = page({ ...plan, local: undefined, surveys: [areas] })
    for (const text of ['>Areas<', 'You draw them on the sessions’ videos', '>Price tag</textarea>']) expect(looked).toContain(text)
    expect(looked).not.toContain('>Results<')
  })
})
