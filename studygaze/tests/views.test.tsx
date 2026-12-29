import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { lacksFixations, type SessionOverview, type StudySession, type StudySnapshot } from '@shared/study'
import type { StudyPlan } from '@shared/protocol'
import { asPilot, draftFor, inPlace, nextDraft, readiness, type Draft } from '../src/renderer/src/lib/draft'
import type { Devices } from '../src/renderer/src/lib/lab'
import { day, lasted } from '../src/renderer/src/lib/format'
import { canValidate, leftOut, matchesSearch, nameOf, uncheckedAbsence } from '../src/renderer/src/lib/session'
import { Accuracy } from '../src/renderer/src/components/Recorders'
import { SessionStrip, ruler } from '../src/renderer/src/components/SessionStrip'
import { Sidebar } from '../src/renderer/src/components/Sidebar'
import { NewSession } from '../src/renderer/src/views/NewSession'
import { Recording } from '../src/renderer/src/views/Recording'
import { surveysOf } from '@shared/setup'
import { Attention, InAnalysis, Recorded, Results } from '../src/renderer/src/views/Session'

const requested = { gaze: 'tobii' as const, codegrits: false, browser: false, replay: false, videoQuality: '720p' as const }
const row: StudySession = {
  participant: 'P01', session: 'S01', stage: 'saved', condition: null, timestamp: 1000, durationMs: 3701000, requested,
  codegritsEnabled: false, codegritsRuns: 0, calibration: null, validation: null, accuracyChecks: [], browser: null, gaze: null,
  fixations: null, ringDeg: [], artifacts: ['folder', 'screen'], recorders: [], warnings: []
}
const eye = { accuracyDeg: 0.42, precisionDeg: 0.11, lossPct: 1 }
const calibration = { accepted: true, savedTrackerCalibration: true, standardPrecision: true, distanceCm: 65, attempts: 1, left: eye, right: eye } as unknown as NonNullable<StudySession['calibration']>
const browser = {
  connected: false, watching: false, port: 0, token: '', extensionPath: '', extensionVersion: null, outdated: false, siteAccess: false,
  watchId: null, events: 0, replay: false, replayEvents: 0, prompts: 0, responses: 0, chatWarning: null,
  lastEventAt: null, error: null, allowlist: [], recorders: []
}
const snapshotOf = (sessions: StudySession[] = [], over: Partial<StudySnapshot> = {}): StudySnapshot => ({
  study: { folder: '/studies/Reading', name: 'Reading' }, eyeTracking: true, extensions: [], agentProject: null,
  sessions, activity: null, browser, simulated: null, ...over
})
const devices = {
  display: { index: 0, name: 'Studio Display', width: 2560, height: 1440, isMain: true, physicalMm: null },
  tracker: { status: 'found', model: 'Tobii Pro Spark', frequencies: [60], frequencyHz: 60, defaultHz: 60, message: null }
} as unknown as Devices
const plan = {
  studyId: 'reading', title: 'Reading', protocolVersion: 1, sha256: 'a'.repeat(64), conditions: ['alone', 'ai'],
  tasks: [{ id: 'one', title: 'One' }, { id: 'two', title: 'Two' }], participants: { design: 'within-subjects', counterbalanced: true }
} as NonNullable<StudySession['plan']>

/** What a reader sees: the text without its tags. */
const textOf = (element: React.ReactElement): string => renderToStaticMarkup(element).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
const seen = (over: Partial<SessionOverview> = {}): SessionOverview => ({
  durationMs: 1_200_000, stepMs: 60_000, video: { startMs: 900, measured: true }, typing: [], tools: [], apps: [], trials: [], gaze: [], prompts: [], accepted: [], problems: [],
  ...over
})

describe('a new session', () => {
  const page = (snapshot: StudySnapshot, draft: Draft = nextDraft(snapshot)): string => renderToStaticMarkup(createElement(NewSession, {
    snapshot, draft, devices, busy: false, onDraft: () => {}, onAsk: () => {}, onRun: () => {}, onFolder: () => {}, onShow: () => {}, onTrash: () => {} }))
  const missing = (snapshot: StudySnapshot, draft: Partial<Draft> = {}, on: Devices = devices): string =>
    readiness(snapshot, { ...nextDraft(snapshot), distance: '65', consent: true, ...draft }, on).blocker

  it('names what the study records and nothing else, and ties each label to its control', () => {
    const every = ['Screen', 'Eye tracking', 'Browser', 'JetBrains IDE', 'VS Code', 'Coding agents', 'Viewing distance', 'Accuracy']
    const shown = (recorders?: string[]): string[] => {
      const html = page(snapshotOf([], { study: { folder: '/s', name: 'S', plan: { ...plan, recorders } } }))
      return every.filter((name) => html.includes(`>${name}<`))
    }
    expect(shown()).toEqual(['Screen', 'Eye tracking', 'Viewing distance', 'Accuracy'])
    expect(shown([])).toEqual(['Screen'])
    expect(shown(['browser', 'agents'])).toEqual(['Screen', 'Browser', 'Coding agents'])
    const html = page(snapshotOf([], { study: { folder: '/s', name: 'S', plan: { ...plan, recorders: ['gaze', 'browser', 'intellij', 'vscode', 'agents', 'eeg'] } } }))
    for (const name of every) expect(html).toContain(name)
    expect(html).toMatch(/>eeg<.*Not connected/)
    expect(html).not.toContain('IntelliJ')
    const label = html.match(/<label for="([^"]+)">Eye tracking<\/label>/)
    expect(html).toMatch(new RegExp(`<select[^>]+id="${label![1]}"`))
  })

  it('asks for a condition and a task only when the study has several', () => {
    const labels = (over: object): string[] => [...page(snapshotOf([], { study: { folder: '/s', name: 'S', plan: { ...plan, ...over } } }))
      .matchAll(/<label[^>]*>(Condition|Task)</g)].map((match) => match[1])
    expect(labels({})).toEqual(['Task', 'Condition'])
    expect(labels({ conditions: ['alone'], tasks: [plan.tasks[0]] })).toEqual([])
  })

  it('takes the next participant, their task and their condition from the schedule, and says when a choice differs', () => {
    const snapshot = snapshotOf([{ ...row, plan, condition: 'alone', taskId: 'one', role: 'participant' }], { study: { folder: '/s', name: 'S', plan } })
    const draft = nextDraft(snapshot)
    expect(draft).toMatchObject({ participant: 'P01', taskId: 'two', condition: 'ai' })
    expect(page(snapshot, draft)).not.toContain('The schedule gives')
    expect(page(snapshot, draft).match(/>As scheduled</g)).toHaveLength(2) // the rows keep their two lines
    expect(page(snapshot, { ...draft, condition: 'alone' })).toContain('The schedule gives “AI”')
  })

  it('says what the start of a recording means, once nothing else is missing', () => {
    const [none, said] = [snapshotOf(), 'Time on task runs from start to stop']
    const ready = { ...nextDraft(none), consent: true, gaze: 'none' as const }
    expect(page(none, ready)).toContain(said)
    expect(page(none, { ...ready, consent: false })).not.toContain(said)
  })

  it('starts with what the last real session recorded', () => {
    const last = { ...requested, gaze: 'none' as const, agents: true, vscode: true }
    const rows = [{ ...row, simulated: true, requested }, { ...row, requested: last }]
    expect(nextDraft(snapshotOf(rows))).toMatchObject({ gaze: 'none', agents: true, vscode: true, codegrits: false, browser: 'off', consent: false, distance: '' })
    // Setup decides once it says so: a session recorded without the tracker doesn't switch it off for the next.
    expect(nextDraft(snapshotOf(rows, { study: { folder: '/s', name: 'S', plan: { ...plan, recorders: ['gaze', 'eeg'] } } })))
      .toMatchObject({ gaze: 'tobii', agents: false, vscode: false, recorders: ['eeg'] })
  })

  it('leaves everything but the screen and the eye tracker to be switched on in a study’s first session', () => {
    expect(nextDraft(snapshotOf())).toMatchObject({ gaze: 'tobii', codegrits: false, vscode: false, agents: false, browser: 'off' })
  })

  it('names the first thing still missing, in the order of the fields', () => {
    const none = snapshotOf()
    expect(missing(none)).toBe('')
    expect(missing(none, { participant: 'Anna' })).toContain('participant ID')
    expect(missing(none, { distance: '650' })).toContain('from 20 to 200 cm')
    expect(missing(none, { distance: '', gaze: 'none' })).toBe('')
    expect(missing(none, { consent: false })).toContain('consent')
    expect(missing(none, {}, { ...devices, tracker: { ...devices.tracker!, status: 'missing' } })).toBe('Connect the eye tracker to this computer with its USB cable.')
    expect(missing(none, { browser: 'text' })).toBe('Name the websites to record in Setup, or turn the browser off.')
    expect(missing(snapshotOf([], { browser: { ...browser, allowlist: ['wikipedia.org'] } }), { browser: 'text' })).toContain('StudyBrowser')
    const chrome = { ...browser, allowlist: ['wikipedia.org'], connected: true, siteAccess: true }
    expect(missing(snapshotOf([], { browser: chrome }), { browser: 'text' })).toBe('')
    expect(missing(snapshotOf([], { browser: { ...chrome, outdated: true } }), { browser: 'text' })).toContain('Reload StudyBrowser')
    expect(missing(none, { agents: true })).toBe('Choose the folder coding agents run in, or turn them off.')
    expect(missing(snapshotOf([], { agentProject: '/work/task' }), { agents: true })).toBe('')
    expect(missing(none, { recorders: ['eeg'] })).toBe('eeg isn’t connected. Connect it, or turn it off.')
    expect(missing(snapshotOf([], { eyeTracking: false }), { gaze: 'tobii' })).toContain('Add eye tracking in Settings')
    // Without gaze there is no distance to measure and nothing to calibrate.
    expect(readiness(none, { ...nextDraft(none), gaze: 'none', consent: true }, devices)).toMatchObject({ step: 'start', blocker: '' })
  })

  it('keeps simulated sessions out of a study with real ones', () => {
    expect(missing(snapshotOf([row], { simulated: 'synthetic gaze' }))).toContain('a study of their own')
    expect(missing(snapshotOf([{ ...row, simulated: true }], { simulated: 'synthetic gaze' }))).toBe('')
    expect(missing(snapshotOf([{ ...row, simulated: true }]))).toContain('a study of their own')
  })

  it('says which pictures and questions a session has', () => {
    const items = Array.from({ length: 10 }, (_, index) => ({ id: `sus_${index}`, text: '', scale: { min: 1, max: 7 } }))
    const withPictures = (files: string[], condition = 'ai', timing = 'post-task'): string => {
      const surveys = [{ id: 'sus', title: 'System Usability Scale', timing, items }] as unknown as StudyPlan['surveys']
      const snapshot = snapshotOf([row], { study: { folder: '/s', name: 'S', plan: { ...plan, surveys, pictures: { folder: 'Texts', files, seconds: 5, random: true } } } })
      const draft = nextDraft(snapshot)
      return page(snapshot, { ...draft, condition }).replace(/<[^>]+>/g, '|')
    }
    const html = withPictures(['alone/1.png', 'ai/1.png', 'ai/2.png'])
    expect(html).toMatch(/Pictures\|+Begins with the space bar, 5 s each, random order\|+2\|/)
    expect(html).toMatch(/Questions after\|+System Usability Scale\|+10\|/)
    expect(withPictures(['alone/1.png'])).toMatch(/None of the study’s pictures is for this session\|+0\|/)
    expect(html).not.toContain('After each picture')
    expect(withPictures(['ai/1.png'], 'ai', 'each-picture')).toMatch(/Ratings\|+After each picture, with the keys 1 to 7\|+10\|/)
    expect(withPictures(['alone/1.png'], '')).toMatch(/random order\|+—\|/)
    expect(page(snapshotOf([], { study: { folder: '/s', name: 'S', plan } }))).not.toContain('Questions after')
  })

  it('records nothing for a study whose protocol can’t be read', () => {
    expect(missing(snapshotOf([], { study: { folder: '/s', name: 'S', problem: 'study.json can’t be read.' } }))).toBe('study.json can’t be read.')
  })

  it('gives a pilot an ID of its own, and keeps one that was typed', () => {
    const snapshot = snapshotOf([{ ...row, participant: 'P901' }, row], { study: { folder: '/s', name: 'S', plan } })
    const draft = { ...draftFor(snapshot, nextDraft(snapshot).participant, nextDraft(snapshot)), distance: '65', consent: true }
    const pilot = asPilot(snapshot, draft, true)
    expect(pilot).toMatchObject({ participant: 'P902', pilot: true, distance: '65', consent: true })
    expect(asPilot(snapshot, pilot, false)).toEqual(draft)
    expect(asPilot(snapshot, { ...draft, participant: 'P50' }, true)).toMatchObject({ participant: 'P50', pilot: true })
  })

  it('asks for the place once, and gives its next number', () => {
    const labs = { ...plan, participants: { ...plan.participants!, planned: 40, places: ['Hamburg', 'Christchurch'] } }
    const inStudy = (sessions: StudySession[] = []): StudySnapshot => snapshotOf(sessions, { study: { folder: '/s', name: 'S', plan: labs } })
    const first = inStudy()
    expect(nextDraft(first)).toMatchObject({ participant: 'P01', place: '' })
    expect(missing(first)).toBe('Choose the place.')
    const there = inPlace(first, { ...nextDraft(first), distance: '65', consent: true }, 'Christchurch')
    expect(there).toMatchObject({ participant: 'P51', place: 'Christchurch', distance: '65', consent: true })
    expect(readiness(first, there, devices)).toMatchObject({ blocker: '', input: { participant: 'P51', place: 'Christchurch' } })
    expect(asPilot(first, there, true)).toMatchObject({ participant: 'P950', pilot: true, place: 'Christchurch' })
    // A number that was typed stays, unless it is one of the other place's.
    expect(inPlace(first, { ...there, participant: 'P60' }, 'Hamburg')).toMatchObject({ participant: 'P60', place: 'Hamburg' })
    expect(missing(first, { ...there, participant: 'P60', place: 'Hamburg' })).toBe('P60 is one of the numbers of Christchurch.')
    // The next session is where the last one was.
    const done = inStudy([{ ...row, participant: 'P51', session: 'S02', plan: labs, condition: 'ai', place: 'Christchurch' }, { ...row, participant: 'P51', plan: labs, condition: 'alone', place: 'Christchurch' }])
    expect(nextDraft(done)).toMatchObject({ participant: 'P52', place: 'Christchurch' })
    expect(page(done)).toMatch(/>Place</)
    expect(page(snapshotOf([], { study: { folder: '/s', name: 'S', plan } }))).not.toMatch(/>Place</)
  })

  it('goes on in a session that is already calibrated, as it was prepared', () => {
    const prepared: StudySession = { ...row, stage: 'prepared', calibration, plan, condition: 'ai', taskId: 'two', role: 'participant' }
    const snapshot = snapshotOf([prepared], { study: { folder: '/s', name: 'S', plan } })
    const draft = draftFor(snapshot, 'p01', nextDraft(snapshot))
    expect(draft).toMatchObject({ condition: 'ai', taskId: 'two', distance: '65', consent: false })
    expect(readiness(snapshot, { ...draft, consent: true }, devices)).toMatchObject({ step: 'start', blocker: '', ids: { participant: 'P01', session: 'S01' } })
  })
})

describe('a recording', () => {
  const page = (over: Partial<StudySession>, health: object | null = null, web: object = {}): string => textOf(createElement(Recording, {
    row: { ...row, stage: 'recording', ...over }, name: nameOf(row, []), snapshot: snapshotOf([], { browser: { ...browser, ...web } }), health: health as never, busy: false, onRun: () => {}, onShow: () => {}, onAsk: () => {} }))

  it('says what it is about while it runs, as it does afterwards', () => {
    expect(page({ plan, taskId: 'two', condition: 'ai' })).toMatch(/P01 AI, recording since [^,]+, Two /)
    expect(page({ plan: { ...plan, conditions: ['ai'] }, taskId: 'two', condition: 'ai' })).toMatch(/P01 Recording since [^,]+, Two /)
    expect(page({})).toContain('P01 Recording since ')
    expect([[], [{ ...row, session: 'S02' }]].map((others) => nameOf(row, [row, ...others]))).toEqual(['P01', 'P01 S01'])
  })

  it('shows the same list as before it, and only what is recorded', () => {
    expect(page({})).toMatch(/Recorded Screen On Eye tracking Starting… Accuracy/)
    expect(page({ requested: { ...requested, gaze: 'none' } })).not.toMatch(/Eye tracking|Left eye|Check Accuracy/)
  })

  it('counts the pictures it has shown, in a study with pictures', () => {
    const shown = page({ plan: { ...plan, pictures: { folder: 'Paintings', files: ['a.png', 'b.png'], seconds: 5, random: true } }, pictures: 1 })
    expect(shown).toMatch(/Show Pictures .*Pictures 1 of 2 shown/)
    expect(page({ plan })).not.toContain('Pictures')
    // Those of its own condition; and nothing to show where none is for it.
    const own = { ...plan, pictures: { folder: 'Texts', files: ['ai/1.png', 'alone/1.png', 'alone/2.png'], seconds: 5, random: true } }
    expect(page({ plan: own, condition: 'alone', pictures: 1 })).toContain('Pictures 1 of 2 shown')
    expect(page({ plan: { ...own, pictures: { ...own.pictures, files: ['ai/1.png'] } }, condition: 'alone' })).not.toContain('Pictures')
  })

  it('says which question comes next, in a study that asks during the recording', () => {
    const asks = (id: string, minutes?: number) => ({ id, version: '1.0', title: id, timing: 'during-task' as const, minutes, scoring: 'none' as const, sha256: '', items: [{ id: `${id}_1`, text: 'How is it going?', write: 'line' as const }] })
    const surveys = [asks('Late', 60), asks('Halfway', 30), asks('Whenever')]
    const state = (...states: string[]) => surveys.map(({ id, title, timing }, i) => ({ id, title, timing, state: states[i] as 'missing', score: null }))
    const at = (over: Partial<StudySession>): string => page({ plan: { ...plan, surveys }, timestamp: new Date(2026, 0, 5, 9, 0).getTime(), ...over })
    expect(at({ questionnaires: state('missing', 'missing', 'missing') })).toMatch(/Ask Questions .*Questions Next: Whenever 0 of 3 asked/)
    expect(at({ questionnaires: state('missing', 'missing', 'skipped') })).toMatch(/Questions Next at 0?9:30[^:]*: Halfway 1 of 3 asked/)
    expect(at({ questionnaires: state('answered', 'answered', 'answered') })).toContain('Questions 3 of 3 asked')
    expect(page({ plan })).not.toContain('Questions')
  })

  it('says what needs attention, above all a recorder that stopped', () => {
    expect(page({}, { running: true, ok: true, problems: [], exited: false })).not.toContain('Needs attention')
    expect(page({}, { running: true, ok: false, problems: ['No gaze for 40 s.'], exited: false })).toContain('No gaze for 40 s.')
    expect(page({ requested: { ...requested, browser: true } }, null, { watching: true })).toContain('The browser isn’t being recorded.')
    const crashed = page({}, { running: false, ok: false, problems: ['No gaze for 40 s.'], exited: true })
    expect(crashed).toContain('Recover Session')
    expect(crashed).not.toContain('No gaze for 40 s.')
  })

  it('suggests an accuracy check after the participant was away until one has run', () => {
    const away = { count: 2, lastFrom: 1_000_000, lastTo: 1_000_000 + 4.6 * 60_000 }
    expect(uncheckedAbsence(null, undefined)).toBeNull()
    expect(uncheckedAbsence(away, undefined)).toEqual({ minutes: 5, until: away.lastTo })
    expect(uncheckedAbsence(away, [{ shownAt: 900_000, endedAt: 910_000, leftDeg: 0.5, rightDeg: 0.6 }])).not.toBeNull() // before it
    const after = { shownAt: away.lastTo + 5000, endedAt: away.lastTo + 15_000, leftDeg: null, rightDeg: 0.7 }
    expect(uncheckedAbsence(away, [after])).toBeNull()
    expect(uncheckedAbsence(away, [{ ...after, rightDeg: null }])).not.toBeNull() // it found no eyes: no check
    expect(uncheckedAbsence(away, [{ ...after, shownAt: away.lastTo - 1500 }])).toBeNull() // begun as they sat down
    expect(page({}, { running: true, ok: true, problems: [], exited: false, away })).toContain('The tracker found no eyes for 5 min until')
  })
})

describe('a saved session', () => {
  const saw = { events: 9, replayEvents: 0, startedAt: null, endedAt: null, error: null, replayError: null }
  const recorded = (over: Partial<StudySession>): string => textOf(createElement(Recorded, { row: { ...row, ...over } }))
  const find = (over: Partial<StudySession>, problems?: string[]): string => textOf(createElement(Attention, { row: { ...row, ...over }, problems }))

  it('lists only what was recorded, and tells missing from none and from zero', () => {
    expect(recorded({ requested: { ...requested, gaze: 'none' } })).toBe(' Recorded Screen 720p 01:01:41 ')
    expect(recorded({ requested: { ...requested, browser: true } })).toMatch(/Eye tracking No samples Browser Missing/)
    expect(recorded({ requested: { ...requested, agents: true } })).toMatch(/Coding agents No conversation from their folder was found Missing/)
    expect(recorded({ requested: { ...requested, agents: true }, artifacts: ['agent-transcript'] })).toMatch(/Coding agents Saved/)
    expect(renderToStaticMarkup(createElement(Recorded, { row: { ...row, artifacts: ['folder'] } })).match(/is-danger/g)).toHaveLength(2)
    expect(recorded({ gaze: { samples: 9000, lossPct: 0, rateHz: 59.94 } })).toContain('At 59.9 Hz 0.0% lost')
    expect(recorded({ recorders: [{ folder: 'studyhelp', title: 'StudyHelp', events: 1204 }] })).toContain('StudyHelp 1,204 events')
    expect(recorded({ browser: { ...saw, prompts: 0, responses: 0 } })).toMatch(/Browser 9 events/)
    expect(recorded({ browser: { ...saw, prompts: 13, responses: 12 } })).toMatch(/Browser 13 prompts, 12 replies 9 events/)
  })

  it('says what was lost, once, and nothing when all went well', () => {
    expect(find({})).toBe('')
    expect(find({ warnings: ['Simulated gaze. Exclude this session from participant analysis.', 'VS Code recorded nothing.', 'The questionnaire “SUS” was not asked.'] })).toBe('')
    expect(find({ warnings: ['VS Code recorded nothing.', 'Browser capture: Chrome was closed.'] })).toBe(' Needs attention Browser capture: Chrome was closed. ')
    const lost = { gaze: { samples: 8, rateHz: 60, lossPct: 47.8, limitPct: 20 }, warnings: ['47.8% of gaze samples have neither eye valid, over the limit.'] }
    expect(recorded(lost)).toContain('Over the 20% limit 47.8% lost')
    expect(find(lost)).toBe('')
    expect(find({ ...lost, warnings: ['More gaze was lost than the limit allows.'] })).toBe('')
    // The files are checked when the session is opened; what the list of sessions knew already isn't said again.
    const damaged = 'The session’s own details were damaged and put together again.'
    expect(find({ warnings: [damaged] }, ["The session's own details were damaged and put together again", "The video can't be read at picture 0", 'The screen video is missing']))
      .toBe(` Needs attention ${damaged} The video can’t be read at picture 0. `)
  })

  it('counts in the analysis until the researcher says why not, and a pilot never does', () => {
    const counts = (over: Partial<StudySession>): string =>
      renderToStaticMarkup(createElement(InAnalysis, { row: { ...row, ...over }, disabled: false, onChange: () => {} }))
    const chosen = (over: Partial<StudySession>): string | undefined => /<option[^>]* selected=""[^>]*>(.*?)<\/option>/.exec(counts(over))?.[1].replaceAll('<!-- -->', '')
    expect(chosen({})).toBe('Yes')
    expect(chosen({ excluded: 'technical problem' })).toBe('No, technical problem')
    expect(chosen({ excluded: 'written by hand' })).toBe('No, written by hand')
    expect(counts({ requested: { ...requested, gaze: 'none' } })).not.toMatch(/gaze lost|calibration/)
    expect([counts({ role: 'pilot' }), counts({ simulated: true })].map((html) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()))
      .toEqual(['In the analysis No, a pilot', 'In the analysis No, simulated'])
    expect([leftOut(row), leftOut({ ...row, excluded: 'not finished' })]).toEqual([undefined, 'excluded'])
    const plan = { tasks: [{ id: 't1', title: 'Volcanoes' }] } as StudySession['plan']
    const found = (query: string): boolean => matchesSearch({ ...row, excluded: 'not finished', plan, taskId: 't1' }, query)
    expect(['', row.participant.toLowerCase(), `excluded ${row.participant}`, 'recorded volcanoes', 'pilot'].map(found)).toEqual([true, true, true, true, false])
  })

  it('has a box for each result the researcher enters, with a range only where there is one', () => {
    const [own] = surveysOf({ conditions: [], tasks: [], questionnaires: [], results: ['Errors', 'Finished?'] })
    const box = (items = own.items, entered = {}): string => renderToStaticMarkup(createElement(Results, { items, entered, onSave: () => {} }))
    expect(box().replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()).toBe('Results Errors Finished? Not entered Yes No')
    expect(box()).toContain('placeholder="Not entered"')
    expect(box(own.items, { errors: 0, finished: 1 })).toMatch(/value="0".*value="1" selected=""/)
    const [errors, finished] = own.items
    expect(box([{ ...errors, scale: { ...errors.scale!, max: 20 } }, finished])).toContain('0 to 20')
  })

  it('shows accuracy per eye before, during and after, with the precision that was measured', () => {
    const table = (over: Partial<StudySession>): string => textOf(createElement(Accuracy, { row: { ...row, ...over }, after: 'Not measured' }))
    expect(table({})).toContain('Before — — After Not measured')
    expect(table({ calibration, validation: calibration })).toContain('Before Precision, RMS-S2S 0.42° 0.11° 0.42° 0.11° After Precision')
    expect(table({ calibration: { ...calibration, standardPrecision: false } })).not.toContain('Precision')
    expect(table({ calibration: { ...calibration, accepted: false } })).toContain('Outside the limits')
    expect(table({ accuracyChecks: [{ shownAt: null, leftDeg: 0.5, rightDeg: null }] })).toContain('Check 1 0.50° —')
  })

  it('asks for the accuracy afterwards only while the participant can still sit there', () => {
    const ended = (minutesAgo: number, over: Partial<StudySession> = {}): StudySession =>
      ({ ...row, calibration, timestamp: Date.now() - minutesAgo * 60_000, durationMs: 0, ...over })
    expect(canValidate(ended(5))).toBe(true)
    expect(canValidate(ended(5, { validation: calibration }))).toBe(false)
    expect(canValidate(ended(120))).toBe(false)
  })

  it('waits for fixations before it measures areas', () => {
    const found = { count: 9, medianMs: 200, precisionDeg: 0.3, outOfDate: false, pages: 0 }
    const saved = (over: Partial<StudySession>): StudySession => ({ ...row, artifacts: ['gaze'], ...over })
    expect(lacksFixations(saved({ fixations: null }))).toBe(true)
    expect(lacksFixations(saved({ fixations: found }))).toBe(false)
    expect(lacksFixations(saved({ fixations: { ...found, outOfDate: true } }))).toBe(true)
    expect(lacksFixations(saved({ fixations: null, artifacts: ['screen'] }))).toBe(false)
  })

  it('draws the session on one clock and says it for a screen reader', () => {
    const overview = seen({
      apps: [{ name: 'IntelliJ IDEA', ms: 1_190_000, lossPct: 24, spans: [[0, 1_190_000]] }, { name: 'Finder', ms: 5000, lossPct: 0, spans: [[1_190_000, 1_195_000]] }],
      gaze: Array.from({ length: 20 }, (_, index) => index ? 0.5 : null), prompts: [60_000] })
    const html = renderToStaticMarkup(createElement(SessionStrip, { overview, video: { current: null } }))
    expect(html).toContain('aria-label="Play"')
    expect(renderToStaticMarkup(createElement(SessionStrip, { overview, video: null }))).not.toContain('aria-label="Play"') // no video to play
    expect(html).toContain('role="slider"')
    expect(html).toContain('aria-valuemax="1200"')
    expect(html).toContain('aria-valuetext="00:00:00, IntelliJ IDEA"') // no samples yet, which is not 0% seen
    expect(html).toMatch(/20 min.*24%/)
    expect(html).not.toContain('Finder') // under a hundredth of the session
    expect(html).not.toContain('Trials')
    expect(html).toContain('Gaze lost')
    expect(renderToStaticMarkup(createElement(SessionStrip, { overview: { ...overview, gaze: [] }, video: null }))).not.toContain('Gaze lost')
    const trials = [{ name: 'cat', spans: [[0, 5000], [9000, 12_000]] as [number, number][] }, { name: 'dog', spans: [[5000, 9000]] as [number, number][] }]
    const shown = renderToStaticMarkup(createElement(SessionStrip, { overview: { ...overview, trials }, video: null }))
    expect(shown).toMatch(/Trials.*3 trials/)
    expect(shown).toContain('aria-valuetext="00:00:00, IntelliJ IDEA, cat"')
    expect(html).not.toContain('Typing') // no editor recorded, so no empty lane suggests that nobody typed
  })
})

it('gives a short session in seconds, in the list and on the ruler', () => {
  expect([400, 33_400, 61_000, 2_746_000, 11_100_000].map(lasted)).toEqual(['1 s', '33 s', '1 min', '46 min', '3 h 05 min'])
  const marks = (seconds: number): string => ruler(seconds * 1000, 600).map(({ label }) => label).join(' ')
  expect(marks(33)).toBe('0 s 5 10 15 20 25 30')
  expect(marks(119)).toBe('0 s 15 30 45 60 75 90 105')
  expect(marks(120)).toBe('0 min 1 2')
  expect(marks(2747)).toBe('0 min 10 20 30 40')
})

it('says the day the way people do', () => {
  const now = new Date(2026, 0, 2, 9)
  expect([new Date(2026, 0, 2, 0, 5), new Date(2026, 0, 1, 23), new Date(2025, 11, 24)].map((at) => day(at.getTime(), now)))
    .toEqual(['today', 'yesterday', new Date(2025, 11, 24).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })])
})

it('lists the sessions as a researcher tells them apart', () => {
  const sidebar = (sessions: StudySession[], over: object = { plan }): React.ReactElement => createElement(Sidebar, {
    study: { folder: '/s', name: 'Reading', ...over }, sessions, selected: null, page: null, creating: false, finding: 0, renaming: false,
    onSelect: () => {}, onPage: () => {}, onNew: () => {}, onRename: () => {} })
  const list = (...of: Parameters<typeof sidebar>): string => textOf(sidebar(...of))
  const [first, second] = [{ ...row, condition: 'ai' }, { ...row, session: 'S02', condition: 'alone' }]
  expect(list([first])).toMatch(/P01 1 h 02 min AI, /) // one session needs no number
  expect(list([second, first])).toMatch(/P01 S02 .*P01 S01 /)
  expect(list([first], { plan: { ...plan, conditions: ['ai'] } })).not.toMatch(/ai,/i) // nothing is compared
  expect(list([first])).not.toContain('Pictures')
  // Web pages are there once a session that counts has been given their parts.
  const onPage: StudySession = { ...first, fixations: { count: 9, medianMs: 200, precisionDeg: 0.3, outOfDate: false, pages: 1 } }
  expect([first, onPage, { ...onPage, simulated: true }].map((one) => list([one]).includes('Pages'))).toEqual([false, true, false])
  expect(list([first], { plan: { ...plan, pictures: { folder: 'Art', files: ['a.png'], seconds: 5, random: true } } })).toContain('Setup Pictures Sessions')
  expect(list([{ ...first, simulated: true }])).toContain('Simulated, ai')
  expect(list([{ ...first, stage: 'recording' }])).toContain('Recording')
  const marked = (excluded?: string): boolean => renderToStaticMarkup(sidebar([{ ...first, warnings: ['Something'], excluded }])).includes('Has something to check')
  expect([marked(), marked('technical problem')]).toEqual([true, false]) // checked, and decided
  expect(renderToStaticMarkup(sidebar([{ ...first, simulated: true, warnings: ['Simulated gaze.'] }]))).not.toContain('Has something to check')
  expect(list([])).toContain('Sessions None yet')
  const startable = (stage: StudySession['stage']): boolean => !/<button[^>]*aria-label="New Session"[^>]*disabled=""/.test(renderToStaticMarkup(sidebar([{ ...first, stage }])))
  expect([startable('saved'), startable('recording')]).toEqual([true, false]) // one at a time
})
