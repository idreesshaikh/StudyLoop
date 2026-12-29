import { execFileSync } from 'node:child_process'
import { promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { app, dialog, shell, type BrowserWindow } from 'electron'
import { READY, setupFrom, setupOf } from '@shared/setup'
import { MAC } from '@shared/system'
import { STANDARD_PRECISION, type StudyActivity, type StudyInput } from '@shared/study'
import { artifactPath, listStudySessions, studyDirectory, studySession } from '../src/main/study-files'
import { connectedRecorderNames, simulatedTracker, studytraceArguments, StudyController } from '../src/main/study'
import type { BrowserBridge } from '../src/main/browser-bridge'
import { writeStudy } from '../src/main/studies'
import { Recorder } from '../src/main/recorder'

/** Every window of the app: what a command prints goes to all of them. */
const { windows } = vi.hoisted(() => ({ windows: [] as object[] }))
vi.mock('electron', () => ({
  app: { show: vi.fn(), hide: vi.fn(), focus: vi.fn() },
  screen: { getPrimaryDisplay: () => ({ id: 1 }), getAllDisplays: () => [{ id: 1 }], getDisplayMatching: () => ({ id: 1 }) },
  dialog: { showSaveDialog: vi.fn(), showOpenDialog: vi.fn(), showMessageBox: vi.fn() },
  shell: { trashItem: vi.fn(), openExternal: vi.fn(async () => undefined) },
  powerSaveBlocker: { start: vi.fn(() => 5), stop: vi.fn() },
  BrowserWindow: { getAllWindows: () => windows, getFocusedWindow: () => null }
}))

const input: StudyInput = { role: 'pilot', participant: 'P031', session: 'S02', distanceCm: 63, codegrits: true, condition: 'A', browserCapture: true, consent: true }
let root: string

/** The recorder as a checkout has it: everything already there, settings and output beside the source. */
const recorderIn = (home: string, source = home, python = join(source, '.venv', 'bin', 'python')): Recorder => new Recorder(source, home, python)

async function put(path: string, value: unknown): Promise<void> {
  await fs.mkdir(dirname(path), { recursive: true })
  await fs.writeFile(path, JSON.stringify(value))
}

/** Opens the study that the saved preferences name, as the researcher does in the list of studies. */
async function enter(controller: StudyController, folder: string): Promise<void> {
  await fs.mkdir(folder, { recursive: true })
  await controller.initialize()
  await controller.openStudy(folder)
}

beforeEach(async () => { root = await fs.mkdtemp(join(tmpdir(), 'studygaze-test-')) })
afterEach(async () => { windows.length = 0; await fs.rm(root, { recursive: true, force: true }) })

describe('StudyTrace integration', () => {
  it('opens a copy of the example study, keeps what was changed in it, and starts anew once it was deleted', async () => {
    const example = join(root, 'app', 'example'), settings = join(root, 'user', 'settings.json'), copy = join(root, 'user', 'Example Study')
    await fs.mkdir(example, { recursive: true })
    await writeStudy(example, { name: 'Example Study' })
    await put(join(example, 'P01', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
    await fs.mkdir(dirname(settings), { recursive: true })
    const controller = new StudyController({} as BrowserWindow, settings, '', { snapshot: () => ({}), setAllowlist: (_: string[]) => {} } as BrowserBridge, { initialize: async () => {} } as Recorder, { example })
    await controller.initialize()
    expect((await controller.openExample()).study).toMatchObject({ name: 'Example Study' })
    await controller.renameStudy('Mine')
    expect((await controller.openExample()).study).toMatchObject({ name: 'Mine' })
    expect(JSON.parse(await fs.readFile(settings, 'utf8')).studies).toHaveLength(1)
    await fs.rm(copy, { recursive: true })
    expect((await controller.openExample()).study).toMatchObject({ name: 'Example Study' })
    expect(await fs.readdir(join(example, 'P01'))).toEqual(['S01'])
  })

  it('surfaces browser capture events and warnings in a saved session', async () => {
    await put(join(root, 'P032', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
    await put(join(root, 'P032', 'S01', 'browser', 'session.json'), {
      startedAt: '2026-12-06T10:00:00.000Z',
      endedAt: '2026-12-06T10:05:00.000Z',
      events: 3,
      error: 'Extension disconnected.'
    })
    await put(join(root, 'P032', 'S01', 'browser', 'events.jsonl'), { k: 'page', text: 'Evidence' })
    const row = await studySession(root, { participant: 'P032', session: 'S01' })
    expect(row?.browser).toMatchObject({ events: 3, error: 'Extension disconnected.' })
    expect(row?.warnings).toContain('Browser capture: Extension disconnected.')
    expect(row?.artifacts).toContain('browser')
    expect(await artifactPath(await studyDirectory(root, { participant: 'P032', session: 'S01' }), 'browser'))
      .toContain(join('P032', 'S01', 'browser'))
  })

  it('points out prompts to an AI in a condition without AI, and only there', async () => {
    const plan = { studyId: 's', title: 'S', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['Without AI', 'With AI'], controlConditions: ['Without AI'], tasks: [] }
    const warningsOf = async (session: string, condition: string, prompts: number): Promise<string> => {
      await put(join(root, 'P01', session, 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
      await put(join(root, 'P01', session, 'browser', 'session.json'), { events: 9, prompts, responses: prompts })
      await put(join(root, 'P01', session, 'studygaze-study.json'), { participant: 'P01', session, plan, condition })
      return (await studySession(root, { participant: 'P01', session }))!.warnings.join()
    }
    expect(await warningsOf('S01', 'Without AI', 1)).toContain('1 prompt to an AI in a condition without AI.')
    expect(await warningsOf('S02', 'With AI', 4)).not.toContain('to an AI')
    expect(await warningsOf('S03', 'Without AI', 0)).not.toContain('to an AI')
  })

  it('passes the measured distance, capture options, and validate-only flag to StudyTrace', () => {
    expect(studytraceArguments('start', input, '/recordings with spaces', '/Study/config.toml')).toEqual([
      'start', 'P031', 'S02', '--distance', '63', '--codegrits', '--root', '/recordings with spaces', '--config', '/Study/config.toml'
    ])
    expect(studytraceArguments('validate', input, '/recordings', '/Study/config.toml')).toEqual([
      'calibrate', 'P031', 'S02', '--validate-only', '--root', '/recordings', '--config', '/Study/config.toml'
    ])
    expect(() => studytraceArguments('start', { ...input, distanceCm: Infinity }, root, 'config.toml')).toThrow('distance')
    for (const wrongUnit of [650, 0.65, 19.9, 200.1]) { // millimetres, metres, or out of reach of any tracker's box
      expect(() => studytraceArguments('calibrate', { ...input, distanceCm: wrongUnit }, root, 'config.toml')).toThrow('from 20 to 200')
    }
    expect(studytraceArguments('calibrate', { ...input, distanceCm: 20 }, root, 'config.toml')).toContain('20')
    expect(() => studytraceArguments('stop', { ...input, participant: '../P031' }, root, 'config.toml')).toThrow('participant')
    // A check during recording names the session only: it shows targets on the session's own display.
    expect(studytraceArguments('check-accuracy', input, '/recordings', '/Study/config.toml')).toEqual([
      'check-accuracy', 'P031', 'S02', '--root', '/recordings', '--config', '/Study/config.toml'
    ])
  })

  it('passes a chosen Tobii sampling rate to every command that configures the tracker', () => {
    const at250 = { ...input, gaze: 'tobii' as const, gazeRateHz: 250 }
    for (const command of ['calibrate', 'validate', 'preflight', 'start'] as const) {
      const args = studytraceArguments(command, at250, '/r', '/c.toml')
      expect(args[args.indexOf('--gaze-rate') + 1]).toBe('250')
    }
    expect(studytraceArguments('start', { ...input, gaze: 'tobii' }, '/r', '/c.toml')).not.toContain('--gaze-rate')
    expect(() => studytraceArguments('start', { ...at250, gazeRateHz: 59.5 }, '/r', '/c.toml')).toThrow('sampling rate')
  })

  it('starts screen-only sessions without distance or CodeGRITS', () => {
    const screenOnly = { ...input, gaze: 'none' as const, distanceCm: null }
    expect(studytraceArguments('start', screenOnly, '/r', '/c.toml')).toEqual([
      'start', 'P031', 'S02', '--gaze', 'none', '--root', '/r', '--config', '/c.toml'
    ])
    expect(() => studytraceArguments('calibrate', screenOnly, '/r', '/c.toml')).toThrow('Screen-only')
    expect(() => studytraceArguments('start', { ...input, gaze: 'mouse' as never }, '/r', '/c.toml')).toThrow('gaze source')
  })

  it('reads the study output format and skips folders that point outside the library', async () => {
    const session = join(root, 'P031', 'S02')
    await put(join(session, 'metadata.json'), {
      created_unix_ms: 1234, ended_unix_ms: 5678, codegrits_runs: ['1234'], codegrits_enabled: true
    })
    await put(join(session, 'calibration.json'), {
      accepted: true, viewing_distance_cm: 63, attempts: 1, left: { accuracy_deg: 0.41, precision_rms_s2s_deg: 0.11, data_loss_pct: 1.5 },
      right: { accuracy_deg: null }, regions: { center: 0.44 }, calibration_blob: { sha256: 'saved' }
    })
    await put(join(session, 'gaze', 'summary.json'), { n_samples: 300, effective_rate_hz: 58, missing_pct: 2 })
    await put(join(session, 'derived', 'alignment_report.json'), { within_tolerance: false, offset_ms: 175 })
    await put(join(session, 'screen.mov'), 'sample video')
    await fs.writeFile(join(session, 'accuracy_checks.jsonl'),
      '{"check": 1, "shown_unix_ms": [2000, 11500], "left": {"accuracy_deg": 0.52}, "right": null}\n[1]\n{torn')

    const outside = join(root, 'external')
    await put(join(outside, 'timeline.csv'), 'outside')
    await fs.symlink(join(outside, 'timeline.csv'), join(session, 'derived', 'timeline.csv'))
    await fs.symlink(outside, join(root, 'P031', 'S03'))

    const results = await listStudySessions(root)
    expect(results).toHaveLength(1)
    expect(results[0]).toMatchObject({
      stage: 'saved', durationMs: 4444, artifacts: ['folder', 'screen', 'alignment'],
      gaze: { samples: 300, lossPct: 2, rateHz: 58 }, codegritsRuns: 1,
      accuracyChecks: [{ shownAt: 2000, endedAt: 11500, leftDeg: 0.52, rightDeg: null }],
      calibration: {
        accepted: true, savedTrackerCalibration: true, distanceCm: 63, standardPrecision: false,
        left: { accuracyDeg: 0.41, precisionDeg: null, lossPct: 1.5 }, right: { accuracyDeg: null }, regions: { center: 0.44 }
      },
      warnings: expect.arrayContaining(['CodeGRITS’s gaze isn’t aligned with the recorder’s: its code lines may be wrong or missing.', 'The gaze file (gaze/gaze.h5) is missing.', 'The list of events (derived/timeline.csv) is missing.', 'CodeGRITS’s files are missing.'])
    })
    expect(await artifactPath(session, 'timeline')).toBeNull()
    await expect(studyDirectory(root, { ...input, session: 'S03' })).rejects.toThrow('ordinary folders')
  })

  it('shows precision only from records that measured RMS-S2S, not Titta\'s own figure', async () => {
    await put(join(root, 'P031', 'S01', 'calibration.json'), {
      accepted: true, settings: { precision: STANDARD_PRECISION },
      left: { precision_rms_s2s_deg: 0.16 }, right: { precision_rms_s2s_deg: 0.17 }
    })
    await put(join(root, 'P031', 'S01', 'metadata.json'), { created_unix_ms: 1000 })
    const [session] = await listStudySessions(root)
    expect(session.calibration).toMatchObject({ standardPrecision: true, left: { precisionDeg: 0.16 }, right: { precisionDeg: 0.17 } })
  })

  it('gives the error the ring in the gaze video shows, only with that video', async () => {
    const derived = join(root, 'P031', 'S01', 'derived')
    await put(join(root, 'P031', 'S01', 'metadata.json'), { created_unix_ms: 1000 })
    await put(join(derived, 'replay_report.json'), { ring: { measured: [[1000, 0.432], [2000, 0.321]] }, warnings: [] })
    expect((await listStudySessions(root))[0].ringDeg).toEqual([])
    await put(join(derived, 'gaze-replay.mp4'), 'video')
    expect((await listStudySessions(root))[0].ringDeg).toEqual([0.432, 0.321])
    await put(join(derived, 'replay_report.json'), { ring: { error_deg: 0.562 }, warnings: [] })  // an older video's ring kept its size
    expect((await listStudySessions(root))[0].ringDeg).toEqual([0.562])
    await put(join(derived, 'replay_report.json'), { ring: null, warnings: [] })  // a session without a measured accuracy
    expect((await listStudySessions(root))[0].ringDeg).toEqual([])
  })

  it('asks for fixations again when CodeGRITS was aligned after them, as StudyTrace decides', async () => {
    const session = join(root, 'P031', 'S01')
    const aligned = join(session, 'derived', 'alignment_report.json')
    await put(join(session, 'metadata.json'), { created_unix_ms: 1000 })
    await put(join(session, 'derived', 'fixations.json'), { fixations: 10, code: { offset_ms: 12.35 } })
    const python = process.env.STUDYTRACE_PYTHON
    const outOfDate = async (): Promise<boolean | undefined> => {
      const ours = (await listStudySessions(root))[0].fixations?.outOfDate
      if (python && ours !== undefined) {  // the export's rule, on the same folder
        const theirs = execFileSync(python, ['-c', 'import sys\nfrom studytrace.fixations import out_of_date\nprint(bool(out_of_date(sys.argv[1])), end="")', session], { encoding: 'utf8' })
        expect(theirs).toBe(ours ? 'True' : 'False')
      }
      return ours
    }
    expect(await outOfDate()).toBeUndefined()  // the report without its CSV is not counted
    await fs.writeFile(join(session, 'derived', 'fixations.csv'), 'start_system_us\n')
    expect(await outOfDate()).toBe(false)  // no alignment
    await put(aligned, { offset_ms: 40, within_tolerance: 'yes' })
    expect(await outOfDate()).toBe(false)  // a damaged report, which StudyTrace does not use
    await put(aligned, { offset_ms: 12.349, within_tolerance: true })
    expect(await outOfDate()).toBe(false)  // placed with the alignment's offset
    await put(aligned, { offset_ms: 40, within_tolerance: false })
    expect(await outOfDate()).toBe(true)  // aligned again since
    await put(join(session, 'derived', 'fixations.json'), { fixations: 10 })
    await fs.utimes(aligned, 1, 1)
    expect(await outOfDate()).toBe(false)  // aligned before them and still no code lines: a new run changes nothing
    await fs.utimes(aligned, Date.now() / 1000 + 60, Date.now() / 1000 + 60)
    expect(await outOfDate()).toBe(true)  // aligned after them
  }, 20000)  // it starts StudyTrace's Python six times, each about a second on a busy Mac

  it.runIf(process.env.STUDYTRACE_PYTHON)('marks standard precision exactly as StudyTrace writes it', () => {
    const written = execFileSync(process.env.STUDYTRACE_PYTHON!, ['-c', 'from studytrace.calibration import PRECISION; print(PRECISION, end="")'], { encoding: 'utf8' })
    expect(written).toBe(STANDARD_PRECISION)
  })

  it('keeps one folder per participant: P07 and P007 are the same person', async () => {
    await fs.mkdir(join(root, 'P07', 'S01'), { recursive: true })
    await expect(studyDirectory(root, { participant: 'P007', session: 'S02' })).rejects.toThrow('Use P07.')
    expect(await studyDirectory(root, { participant: 'P07', session: 'S02' })).toBe(join(root, 'P07', 'S02'))
    expect(await studyDirectory(root, { participant: 'P70', session: 'S01' })).toBe(join(root, 'P70', 'S01'))
    await expect(studyDirectory(root, { participant: 'P7', session: 'S01' })).rejects.toThrow('like P01')
    await fs.mkdir(join(root, 'elsewhere'))
    await fs.symlink(join(root, 'elsewhere'), join(root, 'P08'))
    await expect(studyDirectory(root, { participant: 'P008', session: 'S01' })).rejects.toThrow('Use P08.')
    expect(await studyDirectory(root, { participant: 'P99999999999999999', session: 'S01' })).toContain('P99999999999999999')
  })

  it('lists every session when one of its files cannot be read', async () => {
    const help = join(root, 'P07', 'S01', 'studyhelp')
    await fs.mkdir(help, { recursive: true })
    await put(join(help, 'recorder.json'), { contract: 1, recorder: 'studyhelp', title: 'StudyHelp', version: '1', captures: ['x'], content: 'metadata-only', events: ['events.jsonl'] })
    await fs.writeFile(join(help, 'events.jsonl'), '{}\n')
    await fs.mkdir(join(root, 'P07', 'S01', 'codegrits_raw'))
    await fs.chmod(join(help, 'events.jsonl'), 0o000)
    await fs.chmod(join(root, 'P07', 'S01', 'codegrits_raw'), 0o000)
    try {
      await put(join(root, 'P08', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 2000 })
      expect((await listStudySessions(root)).map((row) => row.participant).sort()).toEqual(['P07', 'P08'])
    } finally {
      await fs.chmod(join(help, 'events.jsonl'), 0o600)
      await fs.chmod(join(root, 'P07', 'S01', 'codegrits_raw'), 0o700)
    }
  })

  it('makes the one recordings folder of an older version its first study', async () => {
    const settings = join(root, 'settings', 'studytrace.json')
    await put(settings, { recordingsRoot: '/old/recordings' })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge
    const controller = new StudyController({} as never, settings, '/test/studygaze_bridge.py', browser, recorderIn(root))
    await controller.initialize()
    expect(controller.menu).toEqual({ open: null, linked: false, studies: [{ folder: '/old/recordings', name: 'recordings' }] })
    await expect(controller.openStudy('/old/recordings')).rejects.toThrow('Connect its drive')
  })

  it('keeps the agent task folder with its study', async () => {
    const settings = join(root, 'settings', 'studytrace.json')
    await put(settings, { recordingsRoot: join(root, 'rec'), agentProject: '/work/task' })
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge
    const controller = new StudyController({} as never, settings, '/test/studygaze_bridge.py', browser, recorderIn(root))
    await enter(controller, join(root, 'rec'))
    expect((await controller.snapshot()).agentProject).toBe('/work/task')

    vi.mocked(dialog.showSaveDialog).mockResolvedValueOnce({ canceled: false, filePath: join(root, 'Another') })
    expect(await controller.newStudy(false)).toMatchObject({ agentProject: null, study: { name: 'Another' } })
  })

  it('offers the extensions switched on for this Mac in every study', async () => {
    const settings = join(root, 'settings', 'studytrace.json')
    const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge
    const open = async (): Promise<StudyController> => {
      const controller = new StudyController({} as never, settings, '/test/studygaze_bridge.py', browser, recorderIn(root))
      await controller.initialize()
      return controller
    }
    const controller = await open()
    expect((await controller.snapshot()).extensions).toEqual([])
    // Also before there is a study, and nothing the app doesn't know.
    expect((await controller.setExtensions(['vscode', 'browser', 'other'])).extensions).toEqual(['browser', 'vscode'])
    vi.mocked(dialog.showSaveDialog).mockResolvedValueOnce({ canceled: false, filePath: join(root, 'One') })
    await controller.newStudy(false)
    vi.mocked(dialog.showOpenDialog).mockResolvedValueOnce({ canceled: false, filePaths: [root] })
    await controller.chooseAgentFolder()
    expect((await (await open()).snapshot()).extensions).toEqual(['browser', 'vscode'])
  })

  it('requires an accepted calibration, presents retries, and keeps a recording available after relaunch', async () => {
    const trace = join(root, 'my Study')
    const recordings = join(trace, 'recordings')
    const config = join(root, 'preferences.json')
    await put(config, { recordingsRoot: recordings })
    await put(join(trace, 'config.toml'), {})
    await put(join(trace, 'src', 'studytrace', 'cli.py'), 'fixture only')
    const python = join(trace, '.venv', 'bin', 'python')
    await fs.mkdir(dirname(python), { recursive: true })
    await fs.writeFile(python, `#!${process.execPath}
const fs = require('node:fs');
const path = require('node:path');
const args = process.argv.slice(process.argv[3] === '-m' ? 5 : 4);
const [command, participant, session, ...flags] = args;
const directory = path.join(flags[flags.indexOf('--root') + 1], participant, session);
const write = (file, data) => fs.writeFileSync(path.join(directory, file), JSON.stringify(data));
fs.mkdirSync(directory, { recursive: true });
if (command === 'calibrate') {
  process.stdout.write('Recalibrate? [Y/n] ');
  process.stdin.once('data', (chunk) => {
    write('calibration.json', {
      accepted: chunk.toString().trim() === 'y', viewing_distance_cm: 63, calibration_blob: { sha256: 'saved' }
    });
    process.stdin.destroy();
  });
} else if (command === 'start') {
  if (process.env.STUDYGAZE_ARM_BROWSER === '1') {
    process.stdout.write('STUDYGAZE_ARM_')
    console.log('BROWSER')
    process.stdin.once('data', chunk => {
      if (chunk.toString().trim() !== 'BROWSER_READY') process.exitCode = 1
      process.stdin.destroy()
    })
  }
  write('session.json', { pids: { recorder: process.ppid }, codegrits_started: flags.includes('--codegrits') });
  write('metadata.json', { created_unix_ms: 1000 });
} else if (command === 'health') {
  console.log(JSON.stringify({ running: true, ok: true, problems: [], samplesSaved: 140 }));
} else if (command === 'stop') {
  fs.unlinkSync(path.join(directory, 'session.json'));
  write('metadata.json', { created_unix_ms: 1000, ended_unix_ms: 2000 });
  console.log('WARNING: The end flash could not be read.');
  process.exitCode = 2;
} else if (command === 'fixations') {
  fs.mkdirSync(path.join(directory, 'derived'), { recursive: true });
  fs.writeFileSync(path.join(directory, 'derived', 'fixations.csv'), 'start_system_us');
  write('derived/fixations.json', { fixations: 2, median_duration_ms: 210.4, median_rms_deg: 0.418, stretches: 3, stretches_given_up: 1, warnings: [] });
  console.log('2 fixations (median 210 ms)');
}
`, { mode: 0o700 })
    const seen: StudyActivity[] = []
    const win = {
      show: vi.fn(), getBounds: () => ({}), isMinimized: () => false, minimize: vi.fn(), isDestroyed: () => false,
      webContents: { send: (_: string, value: StudyActivity) => { seen.push({ ...value }) } }
    } as unknown as BrowserWindow
    windows.push(win)
    let connected = false
    const browser = {
      snapshot: () => ({ connected, watching: connected, port: 8765, token: 'test', extensionPath: '/test/browser-extension', extensionVersion: null, outdated: false,
        siteAccess: true, watchId: null, events: 0, replay: false, replayEvents: 0, prompts: 0, responses: 0, chatWarning: null, lastEventAt: null, error: null, allowlist: [] }),
      checkReady: vi.fn(async () => { if (!connected) throw new Error('Connect Chrome') }),
      recordUnavailable: vi.fn(async () => undefined), startWatch: vi.fn(async () => undefined), stopWatch: vi.fn(async () => undefined),
      dispose: vi.fn(), setAllowlist: vi.fn(), tokenValue: 'test',
      recorders: { list: () => [], start: vi.fn(async () => []), stop: vi.fn(async () => []) }
    } as unknown as BrowserBridge
    const create = () => new StudyController(win, config, '/test/studygaze_bridge.py', browser, recorderIn(trace))
    const controller = create()
    await enter(controller, recordings)
    await expect(controller.run('start', input)).rejects.toThrow('accepted tracker calibration')
    const calibration = controller.run('calibrate', input)
    await vi.waitFor(() => expect(seen.at(-1)?.prompt, JSON.stringify(seen)).toBe('recalibrate'), { timeout: 3000 })
    controller.answer(true)
    const calibrated = await calibration
    expect(calibrated.sessions[0]?.calibration?.accepted).toBe(true)
    expect(calibrated.sessions[0]?.condition).toBe('A')
    expect(calibrated.sessions[0]?.role).toBe('pilot')
    await expect(controller.run('start', { ...input, condition: 'B' })).rejects.toThrow('another task, condition or role')
    await expect(controller.run('start', { ...input, role: 'participant' })).rejects.toThrow('another task, condition or role')
    expect(JSON.parse(await fs.readFile(join(recordings, 'P031', 'S02', 'studygaze-study.json'), 'utf8')))
      .toMatchObject({ condition: 'A' })
    await expect(controller.run('calibrate', { ...input, condition: 'x'.repeat(81) })).rejects.toThrow('80')
    await expect(controller.run('start', { ...input, distanceCm: 64 })).rejects.toThrow('saved with')
    await expect(controller.run('start', input)).rejects.toThrow('Connect Chrome')
    connected = true
    await expect(controller.run('start', { ...input, consent: false })).rejects.toThrow('consent')
    const withCode = { ...input, vscode: true }
    expect((await controller.run('start', withCode)).sessions[0]).toMatchObject({ stage: 'recording', codegritsEnabled: true })
    // VS Code asks to follow this very session.
    expect(shell.openExternal).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/^vscode:\/\/idreesrazak\.studycode\/follow\?session=.*P031%2FS02$/))
    expect(browser.startWatch).toHaveBeenCalledWith(withCode, recordings, { domReplay: false, consent: true })
    // The participant is back in the app they work in.
    expect(MAC ? app.hide : win.minimize).toHaveBeenCalledOnce()
    expect(app.show).not.toHaveBeenCalled()
    expect(controller.hasOpenRecording).toBe(true)
    for (const command of ['fixations', 'replay'] as const) {
      await expect(controller.run(command, input), command).rejects.toThrow('open recording first')
    }
    controller.releaseDisplay()

    const reopened = create()
    await reopened.initialize()
    expect(reopened.hasOpenRecording).toBe(true)
    expect(await reopened.health(input)).toMatchObject({ running: true, ok: true, samplesSaved: 140 })
    // It opens in the study that records, and stays there until the recording has stopped.
    expect((await reopened.snapshot()).study).toMatchObject({ folder: recordings, name: 'recordings' })
    await expect(reopened.removeStudy()).rejects.toThrow('Stop it before leaving its study')
    const stopped = await reopened.run('stop', input)
    expect(stopped.sessions[0]).toMatchObject({ stage: 'saved', durationMs: 1000 })
    expect(stopped.activity?.exitCode).toBe(0)
    expect(reopened.hasOpenRecording).toBe(false)
    const afterStop = create()
    await enter(afterStop, recordings)
    expect((await afterStop.snapshot()).sessions[0]?.warnings).toContain('The end flash could not be read.')
    await expect(afterStop.run('fixations', input)).rejects.toThrow('saved session with gaze data')
    await fs.mkdir(join(recordings, 'P031', 'S02', 'gaze'), { recursive: true })
    await fs.writeFile(join(recordings, 'P031', 'S02', 'gaze', 'gaze.h5'), 'gaze')
    const classified = (await afterStop.run('fixations', input)).sessions[0]
    expect(classified).toMatchObject({ fixations: { count: 2, medianMs: 210.4, precisionDeg: 0.418, outOfDate: false } })
    expect(classified?.artifacts).toContain('fixations')
    expect(classified?.warnings).toContain('Fixation detection gave up on 1 of 3 stretches of gaze; they have no fixations.')
  })
})

it('accepts only recorder names the contract allows from the renderer', () => {
  expect(connectedRecorderNames(undefined)).toEqual([])
  expect(connectedRecorderNames(['studyhelp', 'studyhelp'])).toEqual(['studyhelp'])
  for (const value of ['studyhelp', ['../agent'], ['StudyHelp'], Array(17).fill('studyhelp')]) {
    expect(() => connectedRecorderNames(value)).toThrow('Choose connected recorders')
  }
})

it('forwards the capture settings to StudyTrace', () => {
  const request = { ...input, gaze: 'none' as const, agents: true, vscode: false }
  const args = studytraceArguments('start', request, '/r', '/c')
  expect(args).toContain('--no-vscode')
  expect(args).not.toContain('--codegrits')
  const folderOf = (more: object): string | undefined => {
    const args = studytraceArguments('start', { ...request, ...more }, '/r', '/c')
    return args[args.indexOf('--agent-project') + 1]
  }
  expect(folderOf({ agentProject: '/work/task' })).toBe('/work/task')
  // Off here is off, whatever config.toml says.
  expect(folderOf({ agents: false, agentProject: '/work/task' })).toBe('')
})

it('distinguishes intentionally disabled gaze from missing plugin evidence', async () => {
  await put(join(root, 'P031', 'S02', 'metadata.json'), {
    capture: { gaze: 'none', video: '720p', agents: true }, gaze_summary: { status: 'disabled' }
  })
  const row = await studySession(root, input)
  expect(row?.requested).toMatchObject({ gaze: 'none', videoQuality: '720p', agents: true })
  expect(row?.warnings).toContain('The coding agents recorded nothing.')
  expect(row?.warnings.join(' ')).not.toMatch(/gaze/i)
})

if (process.env.STUDYTRACE_PYTHON) it('gates the actual Python session on Chrome and rejects unavailable replay', async () => {
  const trace = join(root, 'test trace')
  const config = join(root, 'preferences.json')
  const bridge = join(root, 'fixture.py')
  await put(config, { recordingsRoot: join(trace, 'recordings') })
  await put(join(trace, 'config.toml'), {})
  await fs.symlink(dirname(dirname(process.env.STUDYTRACE_PYTHON!)), join(trace, '.venv'), 'dir')
  const engine = join(process.cwd(), '..', 'studytrace')
  await fs.writeFile(bridge, `
import sys, time
from pathlib import Path
from dataclasses import replace
from studytrace.session import SessionServices, start_session
from studytrace.config import load_config
root = Path(sys.argv[sys.argv.index('--root') + 1])
cfg = load_config(Path(${JSON.stringify(join(engine,'config.toml'))}))
cfg = replace(cfg, capture=replace(cfg.capture, gaze='none'))
def spawn(argv, log, on_spawn):
    on_spawn(${process.pid})  # a live process: the app checks that a session's processes still run
def flash(index):
    print("FLASH_SENT", flush=True)
    return [time.time_ns()]
live = {${process.pid}}
services = SessionServices(spawn, lambda pid,_:live.discard(pid) or True, flash, live.__contains__, lambda _:100_000_000_000,
    lambda:time.time_ns()//1000000, lambda cfg:(0,1920,1080), start_screen=lambda *_:${process.pid})
start_session(sys.argv[2], sys.argv[3], cfg, None, root=root, services=services)
`)
  let watching = false
  const browser = {
    checkReady: async () => undefined,
    get watching() { return watching },
    snapshot: () => ({ connected: true, watching, replay: false }), setAllowlist: () => {},
    startWatch: async () => { watching = true },
    stopWatch: async () => { watching = false },
    recorders: { list: () => [], start: async () => [], stop: async () => [] }
  } as unknown as BrowserBridge
  const win = { show: vi.fn(), getBounds: () => ({}), isMinimized: () => false, minimize: vi.fn(), isDestroyed: () => true } as unknown as BrowserWindow
  const controller = new StudyController(win, config, bridge, browser, recorderIn(trace, engine))
  await enter(controller, join(trace, 'recordings'))
  const request = { ...input, codegrits: false, gaze: 'none' as const, distanceCm: null }
  const rejected = await controller.run('start', { ...request, browserReplay: true })
  expect(rejected.activity?.output).toContain('Chrome startup failed')
  expect(rejected.activity?.output).not.toContain('FLASH_SENT')
  expect(watching).toBe(false)
  const success = await controller.run('start', { ...request, session: 'S03' })
  expect(success.activity?.output).toContain('FLASH_SENT')
  expect(success.activity?.exitCode).toBe(0)
  expect(watching).toBe(true)
  expect(success.sessions.find(row => row.session === 'S03')?.stage).toBe('recording')
  controller.releaseDisplay()
}, 15000)

describe('simulated tracker banner', () => {
  it('names what the simulator replays, and nothing when it is off', () => {
    expect(simulatedTracker(undefined)).toBeNull()
    expect(simulatedTracker('  ')).toBeNull()
    expect(simulatedTracker('synthetic')).toBe('synthetic gaze')
    expect(simulatedTracker('/Users/x/studytrace/recordings/P44/S01/')).toBe('P44/S01')
  })
})

it('labels a previously simulated session even after reopening without the simulator', async () => {
  const directory = join(root, input.participant, input.session)
  await put(join(directory, 'metadata.json'), { created_unix_ms: 10, ended_unix_ms: 100 })
  await put(join(directory, 'calibration.json'), { settings: { simulated: true } })
  const saved = await studySession(root, input)
  expect(saved?.simulated).toBe(true)
  expect(saved?.warnings.join()).not.toMatch(/made up|simulated/i) // its row says so already, so it needs no triangle
})

it('moves a session to the Trash only once that is confirmed, and never one that is recording', async () => {
  const config = join(root, 'preferences.json')
  await put(config, { recordingsRoot: join(root, 'recordings') })
  const controller = new StudyController({} as never, config, '', { snapshot: () => ({}), setAllowlist: () => {} } as unknown as BrowserBridge, recorderIn(root))
  await enter(controller, join(root, 'recordings'))
  const folder = (session: string): string => join(root, 'recordings', input.participant, session)
  await put(join(folder('S01'), 'metadata.json'), { created_unix_ms: 10, ended_unix_ms: 100 })
  await put(join(folder('S02'), 'calibration.json'), { accepted: true })
  const ask = vi.mocked(dialog.showMessageBox)
  const trash = vi.mocked(shell.trashItem).mockImplementation((path) => fs.rm(path, { recursive: true }))
  const sessions = async (id: string): Promise<string[]> =>
    (await controller.trashSession({ participant: input.participant, session: id })).sessions.map((row) => row.session).sort()

  ask.mockResolvedValueOnce({ response: 2, checkboxChecked: false })
  expect(await sessions('S01')).toEqual(['S01', 'S02'])
  expect(trash).not.toHaveBeenCalled()

  ask.mockResolvedValue({ response: 0, checkboxChecked: false })
  expect(await sessions('S01')).toEqual(['S02'])
  expect(ask).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({
    message: 'Move P031 / S01 to the Trash?', detail: expect.stringContaining('recorded participant data'),
    buttons: ['Move to Trash', 'Move P031’s 2 Sessions', 'Cancel'], defaultId: 2, cancelId: 2
  }))
  await expect(sessions('S01')).rejects.toThrow('no longer in this study')

  await put(join(folder('S03'), 'session.json'), { pids: { screen: process.pid } })
  await expect(sessions('S03')).rejects.toThrow('Stop the recording first')
  await fs.rm(folder('S03'), { recursive: true })

  // The participant's folder goes with their last session.
  expect(await sessions('S02')).toEqual([])
  await expect(fs.stat(dirname(folder('S02')))).rejects.toThrow()

  // Who withdraws goes with everything, in one step.
  for (const id of ['S01', 'S02']) await put(join(folder(id), 'metadata.json'), { created_unix_ms: 10, ended_unix_ms: 100 })
  await put(join(root, 'recordings', 'P032', 'S01', 'metadata.json'), { created_unix_ms: 10, ended_unix_ms: 100 })
  ask.mockResolvedValue({ response: 1, checkboxChecked: false })
  const left = (await controller.trashSession({ participant: input.participant, session: 'S01' })).sessions
  expect(left.map((row) => row.participant)).toEqual(['P032'])
  await expect(fs.stat(dirname(folder('S01')))).rejects.toThrow()
})

it('leaves a finished session out of the analysis, says why, and counts it again', async () => {
  const config = join(root, 'preferences.json')
  await put(config, { recordingsRoot: join(root, 'recordings') })
  const controller = new StudyController({} as never, config, '', { snapshot: () => ({}), setAllowlist: () => {} } as unknown as BrowserBridge, recorderIn(root))
  await enter(controller, join(root, 'recordings'))
  const ids = { participant: input.participant, session: 'S01' }
  const folder = join(root, 'recordings', ids.participant, ids.session)
  const file = join(folder, 'studygaze-study.json')
  const exclude = async (reason: Parameters<typeof controller.exclude>[1]): Promise<string | undefined> =>
    (await controller.exclude(ids, reason)).sessions[0].excluded

  await put(join(folder, 'calibration.json'), { accepted: true })
  await expect(exclude('not finished')).rejects.toThrow('Only a finished session')
  await put(join(folder, 'metadata.json'), { created_unix_ms: 10, ended_unix_ms: 100 })
  // Recorded in the terminal: nothing says yet what it was.
  expect(await exclude('too much gaze lost')).toBe('too much gaze lost')
  expect(JSON.parse(await fs.readFile(file, 'utf8'))).toEqual({ ...ids, excluded: 'too much gaze lost' })

  const study = { ...ids, role: 'participant', condition: 'control' }
  await put(file, study)
  await expect(exclude('it didn’t fit' as never)).rejects.toThrow('Choose one of the reasons')
  expect(await exclude('technical problem')).toBe('technical problem')
  expect(await exclude(null)).toBeUndefined()
  expect(JSON.parse(await fs.readFile(file, 'utf8'))).toEqual(study)

  await fs.writeFile(file, '{')
  await expect(exclude('not finished')).rejects.toThrow()
  expect(await fs.readFile(file, 'utf8')).toBe('{')
})

if (process.env.STUDYTRACE_PYTHON) it('exports a study through the packaged Python entry point', async () => {
  const config = join(root, 'preferences.json')
  await put(config, { recordingsRoot: join(root, 'recordings') })
  await fs.symlink(dirname(dirname(process.env.STUDYTRACE_PYTHON!)), join(root, '.venv'), 'dir')
  const browser = { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge
  const controller = new StudyController({} as never, config, '', browser, recorderIn(root, join(process.cwd(), '..', 'studytrace')))
  const session = join(root, 'recordings', input.participant, input.session)
  await put(join(session, 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
  await enter(controller, join(root, 'recordings'))
  const save = vi.mocked(dialog.showSaveDialog)
  // It goes into one file, each session in the role it was recorded in, and no other study's.
  const plan = { studyId: 'reading', title: 'Reading', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['ai'], tasks: [{ id: 'one', title: 'One' }] }
  const saved = { studyId: 'reading', studyName: 'Reading', taskId: 'one', condition: 'ai', plan }
  for (const [participant, study] of [['P41', { ...saved, role: 'participant' }], ['P42', { ...saved, role: 'pilot' }]] as const) {
    await put(join(root, 'recordings', participant, 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
    await put(join(root, 'recordings', participant, 'S01', 'studygaze-study.json'), study)
  }
  const studyPath = join(root, 'whole.json')
  await writeStudy(join(root, 'recordings'), { plan })
  save.mockResolvedValueOnce({ canceled: true, filePath: '' })
  expect(await controller.exportForStudyLoop()).toBeNull()
  save.mockResolvedValue({ canceled: false, filePath: studyPath })
  expect(await controller.exportForStudyLoop()).toContain('2 sessions saved to “whole.json”')
  expect(save).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({ message: expect.stringMatching(/^Every finished session: /) }))
  const whole = JSON.parse(await fs.readFile(studyPath, 'utf8'))
  expect(whole.studyId).toBe('reading')
  expect(whole.rows.map((row: { sessionId: string; payload: { pilot?: boolean } }) => [row.sessionId, row.payload.pilot]))
    .toEqual([['P41-S01', undefined], ['P42-S01', true]])
  await expect(controller.exportForStudyLoop()).rejects.toThrow('already taken')
  await writeStudy(join(root, 'recordings'), { plan: { ...plan, studyId: 'another' } })
  await expect(controller.exportForStudyLoop()).rejects.toThrow('no finished session')
  await writeStudy(join(root, 'recordings'), { plan })
  await put(join(root, 'recordings', 'P43', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
  await put(join(root, 'recordings', 'P43', 'S01', 'studygaze-study.json'), saved)
  // Without a protocol the folder is the study, so its methods draft covers every session in it.
  const other = join(root, 'Named only')
  await put(join(other, 'P01', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
  await writeStudy(other, { name: 'Named / only' })
  vi.mocked(dialog.showOpenDialog).mockResolvedValueOnce({ canceled: false, filePaths: [other] })
  await controller.openStudy()
  await expect(controller.exportForStudyLoop()).rejects.toThrow('StudyLoop doesn’t know it')
  const tables = join(root, 'tables')
  await put(join(other, 'P01', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900, simulated: true })
  await expect(controller.exportStudy()).rejects.toThrow('simulated or a pilot')
  await put(join(other, 'P01', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
  save.mockResolvedValueOnce({ canceled: false, filePath: tables })
  expect(await controller.exportStudy()).toBe(`1 session saved to “${basename(tables)}”`)
  expect(save).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({ defaultPath: 'Named-only-export' }))
  expect(await fs.readdir(tables)).toEqual(['columns.csv', 'methods.md', 'sessions.csv'])
  expect(await fs.readFile(join(tables, 'sessions.csv'), 'utf8')).toMatch(/\nP01,S01,1,/)
  await enter(controller, join(root, 'recordings'))
  // P43 is from before roles were asked for: the researcher says whose it was. P44 was simulated, which needs no answer.
  await put(join(root, 'recordings', 'P44', 'S01', 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 3900 })
  await put(join(root, 'recordings', 'P44', 'S01', 'studygaze-study.json'), saved)
  await put(join(root, 'recordings', 'P44', 'S01', 'gaze/recording_meta.json'), { device: { model: 'Simulated tracker' } })
  const ask = vi.mocked(dialog.showMessageBox)
  ask.mockReset()
  ask.mockResolvedValueOnce({ response: 2, checkboxChecked: false })
  expect(await controller.exportForStudyLoop()).toBeNull()
  ask.mockResolvedValueOnce({ response: 1, checkboxChecked: false })
  const asked = join(root, 'asked.json')
  save.mockResolvedValueOnce({ canceled: false, filePath: asked })
  await controller.exportForStudyLoop()
  expect(ask).toHaveBeenCalledTimes(2)
  expect(JSON.parse(await fs.readFile(asked, 'utf8')).rows.map((row: { sessionId: string; payload: { pilot?: boolean; synthetic?: boolean } }) =>
    [row.sessionId, row.payload.pilot, row.payload.synthetic])).toEqual([['P41-S01', undefined, undefined], ['P42-S01', true, undefined], ['P43-S01', true, undefined], ['P44-S01', undefined, true]])
  await put(join(session, 'session.json'), { pids: {} })
  await expect(controller.exportForStudyLoop()).rejects.toThrow('Stop or recover')
  expect(controller.busy).toBe(false)
})

describe('studies', () => {
  const plan = { studyId: 'reading', title: 'Reading: with AI', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['alone', 'ai'],
    tasks: [{ id: 'one', title: 'One' }] }
  const [open, save, ask] = [vi.mocked(dialog.showOpenDialog), vi.mocked(dialog.showSaveDialog), vi.mocked(dialog.showMessageBox)]
  const choose = (path: string) => open.mockResolvedValueOnce({ canceled: false, filePaths: [path] })
  const create = (): StudyController => new StudyController({} as never, join(root, 'preferences.json'), '', { snapshot: () => ({}), setAllowlist: () => {} } as unknown as BrowserBridge, recorderIn(root))
  async function session(folder: string, ids: string, study: object = {}): Promise<void> {
    await put(join(folder, ids, 'metadata.json'), { created_unix_ms: 1_700_000_000_000, ended_unix_ms: 1_700_000_060_000 })
    await put(join(folder, ids, 'studygaze-study.json'), study)
  }

  it('makes the old recordings folder its first study, opens the last one, and shows sessions only inside it', async () => {
    const old = join(root, 'StudyTrace', 'recordings')
    await put(join(root, 'preferences.json'), { recordingsRoot: old })
    await session(old, 'P44/S01', { plan, studyName: plan.title, condition: 'ai' })
    const before = await fs.readdir(old)
    const controller = create()
    await controller.initialize()
    expect(await controller.snapshot()).toMatchObject({ study: { folder: old, name: 'Reading: with AI', plan }, sessions: [{ participant: 'P44' }] })
    // Looking at an old study writes nothing into it.
    expect(await fs.readdir(old)).toEqual(before)
    await expect(controller.openStudy('/etc')).rejects.toThrow('from the list')
    ask.mockResolvedValueOnce({ response: 0, checkboxChecked: false })
    expect(await controller.removeStudy()).toMatchObject({ study: null, sessions: [] })
    await expect(controller.trashSession({ participant: 'P44', session: 'S01' })).rejects.toThrow('Open a study first')
  })

  it('gives a new study a folder of its own, so two studies can both have a P01', async () => {
    const controller = create()
    await controller.initialize()
    expect(controller.menu).toEqual({ studies: [], open: null, linked: false })
    save.mockResolvedValueOnce({ canceled: true, filePath: '' })
    expect(await controller.newStudy(false)).toBeNull()
    save.mockResolvedValueOnce({ canceled: false, filePath: join(root, 'Debugging') })
    const first = (await controller.newStudy(false))!.study!
    expect(first).toEqual({ folder: await fs.realpath(join(root, 'Debugging')), name: 'Debugging' })
    await session(first.folder, 'P01/S01')

    save.mockResolvedValueOnce({ canceled: false, filePath: join(root, 'Debugging') })
    await expect(controller.newStudy(false)).rejects.toThrow('already there')

    await put(join(root, 'protocol.json'), { study: { id: 'reading', title: plan.title }, protocolVersion: 7, conditions: plan.conditions, tasks: plan.tasks })
    choose(join(root, 'protocol.json'))
    // A name a folder can't have is suggested without its colon, and kept as the study's name.
    save.mockImplementationOnce((async (_: unknown, options: { defaultPath: string }) => ({ canceled: false, filePath: options.defaultPath })) as never)
    const second = (await controller.newStudy(true))!
    expect(second.study).toMatchObject({ folder: join(dirname(first.folder), 'Reading- with AI'), name: plan.title, plan: { studyId: 'reading' } })
    expect(second.sessions).toEqual([])

    // The list and what each study is outlive the app; the last opened comes first.
    const again = create()
    await again.initialize()
    expect(again.menu).toMatchObject({ open: second.study!.folder, studies: [{ name: plan.title }, { name: 'Debugging' }] })
    expect((await again.openStudy(first.folder))!.sessions).toHaveLength(1)
    expect((await again.renameStudy('  Debugging alone ')).study).toMatchObject({ name: 'Debugging alone' })
    expect(again.menu.studies[0].name).toBe('Debugging alone')
    await expect(again.renameStudy(' ')).rejects.toThrow('Invalid study name')
  })

  it('keeps another study’s protocol out, and takes a newer version of its own', async () => {
    const folder = join(root, 'recordings')
    await put(join(root, 'preferences.json'), { recordingsRoot: folder })
    await session(folder, 'P01/S01', { plan, condition: 'ai' })
    const controller = create()
    await enter(controller, folder)
    const protocol = { protocolVersion: 7, conditions: ['alone', 'ai', 'agent'], tasks: plan.tasks }
    await put(join(root, 'other.json'), { ...protocol, study: { id: 'other', title: 'Other' } })
    await put(join(root, 'newer.json'), { ...protocol, study: { id: 'reading', title: 'Reading 2' } })
    choose(join(root, 'other.json'))
    await expect(controller.importProtocol()).rejects.toThrow('“Other” is another study')
    choose(join(root, 'newer.json'))
    expect((await controller.importProtocol())!.study).toMatchObject({ name: 'Reading 2', plan: { conditions: ['alone', 'ai', 'agent'] } })
    // Its pictures are chosen here, and a newer version from StudyLoop doesn't take them away.
    const pictures = { folder: 'Texts', files: ['a.png'], seconds: 5, random: true }
    await controller.saveSetup({ id: 'other', conditions: ['x'], tasks: [], pictures, recorders: ['browser'], sites: ['wikipedia.org'] } as never)
    const { plan: with_ } = (await controller.snapshot()).study!
    expect(with_).toMatchObject({ studyId: 'reading', conditions: ['alone', 'ai', 'agent'], pictures, recorders: ['browser'], sites: ['wikipedia.org'] })
    choose(join(root, 'newer.json'))
    const again = (await controller.importProtocol())!
    expect(again.study!.plan).toEqual(with_)
    expect(again.extensions).toEqual(['browser']) // on in Settings, where it is connected
  })

  it('asks before StudyLoop’s setup takes the place of one made here', async () => {
    const folder = join(root, 'Made here')
    await put(join(root, 'preferences.json'), { recordingsRoot: folder })
    await fs.mkdir(folder)
    const controller = create()
    await enter(controller, folder)
    const pictures = { folder: 'Texts', files: ['a.png'], seconds: null, random: false }
    await controller.saveSetup({ ...setupOf(undefined, []), conditions: ['mine', 'too'], pictures })
    await put(join(root, 'study.json'), { protocolVersion: 7, conditions: ['alone', 'ai'], tasks: plan.tasks, study: { id: 'reading', title: 'Reading' } })
    for (const [response, conditions] of [[1, ['mine', 'too']], [0, ['alone', 'ai']]] as const) {
      choose(join(root, 'study.json'))
      ask.mockResolvedValueOnce({ response, checkboxChecked: false })
      await controller.importProtocol()
      expect((await controller.snapshot()).study!.plan).toMatchObject({ conditions, pictures })
    }
  })

  it('is set up in the app, and keeps that plan apart from StudyLoop’s', async () => {
    const folder = join(root, 'Set up here')
    await put(join(root, 'preferences.json'), { recordingsRoot: folder })
    await session(folder, 'P01/S01', { condition: 'ai' })
    const controller = create()
    await enter(controller, folder)
    const setup = { sites: [], id: 'here', conditions: ['ai', 'alone'], tasks: ['Read'], design: 'between-subjects', balanced: true, each: null, questionnaires: [READY[0], { id: 'own', version: '1.0', title: 'My own', timing: 'after-study', items: [{ id: 'why', text: 'Why?', write: 'lines' }], scoring: 'none' }], results: [] } as const
    const save = (over: object = {}): Promise<void> => controller.saveSetup({ ...setup, ...over } as never)
    await save()
    const { study } = await controller.snapshot()
    expect(study).toMatchObject({ name: 'Set up here', plan: { studyId: 'here', local: true, conditions: ['ai', 'alone'], surveys: [{ id: 'raw-nasa-tlx' }, { id: 'own', items: [{ id: 'why' }] }] } })
    await expect(save({ questionnaires: [{ ...setup.questionnaires[1], items: [] }] })).rejects.toThrow('“My own” can’t be asked yet. Add a question.')
    // Its name is not what participants were given, so it changes no hash.
    const renamed = (await controller.renameStudy('Reading alone')).study!
    expect(renamed.plan).toEqual({ ...study!.plan, title: 'Reading alone' })
    await save({ tasks: ['Read', 'Write'] })
    expect((await controller.snapshot()).study!.plan!.sha256).not.toBe(study!.plan!.sha256)
    await expect(save({ conditions: ['x'.repeat(81), 'alone'] })).rejects.toThrow('1 to 80 characters')
    await expect(controller.exportForStudyLoop()).rejects.toThrow('StudyLoop doesn’t know it')
    // Or with a schedule of the researcher's own.
    open.mockResolvedValueOnce({ canceled: true, filePaths: [] })
    expect(await controller.importSchedule()).toBeNull()
    await fs.writeFile(join(root, 'order.csv'), 'participant,condition\n1,ai\n2,alone\n')
    choose(join(root, 'order.csv'))
    const table = (await controller.importSchedule())!
    await save(setupFrom(table))
    expect((await controller.snapshot()).study!.plan).toMatchObject({ conditions: ['ai', 'alone'], tasks: [], participants: { table: { file: 'order.csv',
      rows: [{ participant: 'P01', condition: 'ai', taskId: '' }, { participant: 'P02', condition: 'alone', taskId: '' }] } } })
    await save({ conditions: [], tasks: [], questionnaires: [] })
    expect((await controller.snapshot()).study!.plan).toBeUndefined()
    await put(join(folder, 'P02', 'S01', 'session.json'), { pids: {} })
    await writeStudy(folder, { plan: null })
    await expect(save()).rejects.toThrow('Stop or recover')
  })

  it('finds a study from any folder in it, and takes one off the list without touching it', async () => {
    const folder = join(await fs.realpath(root), 'Found')
    await session(folder, 'P07/S01')
    await fs.mkdir(join(root, 'Empty'))
    const controller = create()
    await controller.initialize()
    for (const chosen of ['', 'P07', 'P07/S01']) {
      choose(join(folder, chosen))
      expect((await controller.openStudy())!.study!.folder).toBe(folder)
    }
    choose(join(root, 'Empty'))
    await expect(controller.openStudy()).rejects.toThrow('No study in that folder')
    expect(controller.menu.studies).toHaveLength(1)
    ask.mockResolvedValueOnce({ response: 1, checkboxChecked: false })
    expect((await controller.removeStudy()).study).not.toBeNull()
    ask.mockResolvedValueOnce({ response: 0, checkboxChecked: false })
    expect((await controller.removeStudy()).study).toBeNull()
    expect(controller.menu).toEqual({ studies: [], open: null, linked: false })
    expect((await listStudySessions(folder))).toHaveLength(1)
  })
})

if (process.env.STUDYTRACE_PYTHON) it('measures the areas drawn on a video, and saves every session’s with the study', async () => {
  const [recordings, config] = [join(root, 'recordings'), join(root, 'preferences.json')]
  await put(config, { studies: [{ folder: recordings }] })
  await fs.symlink(dirname(dirname(process.env.STUDYTRACE_PYTHON!)), join(root, '.venv'), 'dir')
  const controller = new StudyController({} as never, config, '', { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge,
    recorderIn(root, join(process.cwd(), '..', 'studytrace')))
  const [first, second] = [{ participant: 'P01', session: 'S01' }, { participant: 'P02', session: 'S01' }]
  for (const { participant, session } of [first, second]) {
    await put(join(recordings, participant, session, 'metadata.json'), { created_unix_ms: 1000, ended_unix_ms: 61000 })
    await fs.mkdir(join(recordings, participant, session, 'derived'))
  }
  await enter(controller, recordings)
  const chat = { name: 'Chat', x: 0.5, y: 0, width: 0.5, height: 1 }
  expect(await controller.areas(first)).toEqual({ areas: [], results: [], problem: null, other: null, takers: 0 })
  expect(await controller.areas(first, [chat])).toMatchObject({ areas: [chat], results: [], problem: 'no gaze was recorded' })
  await fs.writeFile(join(recordings, 'P01', 'S01', 'derived', 'fixations.csv'),
    'start_unix_ms,duration_ms,x_norm,y_norm\n2000,200,0.7,0.5\n3000,300,0.2,0.5\n9000,400,0.9,0.5\n')
  expect((await controller.areas(first)).results).toEqual([
    { name: 'Chat', ms: 600, lowMs: null, highMs: null, fixations: 2, visits: [[1000, 1200], [8000, 8400]], shown: [[0, 60000]],
      points: [[0.7, 0.5, 200, 1000, ''], [0.9, 0.5, 400, 8000, '']], spread: null }])
  expect(await controller.pictureResults('Art')).toEqual({ sessions: [], notes: ['P01/S01: no pictures were shown', 'P02/S01: no pictures were shown'] })
  const picture = join(root, 'P01 S01 Chat.png')
  vi.mocked(dialog.showSaveDialog).mockResolvedValueOnce({ canceled: false, filePath: picture })
  expect(await controller.savePicture('P01 S01 Chat/2', new Uint8Array([1, 2]))).toBe('Saved “P01 S01 Chat.png”')
  expect(vi.mocked(dialog.showSaveDialog).mock.lastCall?.at(-1)).toMatchObject({ defaultPath: 'P01 S01 Chat-2.png' })
  expect([...await fs.readFile(picture)]).toEqual([1, 2])
  expect((await controller.areas(second)).other).toEqual(first)
  await expect(controller.areas(first, [{ ...chat, name: '' }])).rejects.toThrow('needs a name')
  const filePath = join(root, 'tables')
  vi.mocked(dialog.showSaveDialog).mockResolvedValueOnce({ canceled: false, filePath })
  expect(await controller.exportStudy()).toBe(`2 sessions saved to “${basename(filePath)}”\nNot in areas.csv: P02 S01 (no areas are drawn on its video or pictures)`)
  expect((await fs.readFile(join(filePath, 'areas.csv'), 'utf8')).split('\n')[1]).toMatch(/^P01,S01,1,,,Chat,0.5,,,,,60000,2,600,/)

  // Fixations a session still lacks are detected first, in one go that can be cancelled.
  await fs.mkdir(join(recordings, 'P02', 'S01', 'gaze'))
  await fs.writeFile(join(recordings, 'P02', 'S01', 'gaze', 'gaze.h5'), 'not gaze')
  const told: (StudyActivity | null)[] = []
  windows.push({ webContents: { send: (channel: string, activity: StudyActivity | null) => { if (channel === 'study:activity') told.push(activity && { ...activity }) } } })
  const again = join(root, 'again')
  vi.mocked(dialog.showSaveDialog).mockResolvedValue({ canceled: false, filePath: again })
  expect(await controller.exportStudy()).toContain('Not in apps.csv, trials.csv and fixations.csv: P02 S01 (its recording can\'t be read')
  expect(told.some((activity) => activity?.running && activity.command === 'fixations')).toBe(true)
  expect(told.at(-1)).toBeNull()
  await fs.rm(again, { recursive: true })
  const execute = vi.spyOn(controller as unknown as { execute: (command: string, args: string[]) => Promise<void> }, 'execute')
    .mockImplementation(async () => { Object.assign(controller, { activity: { cancelled: true } }) })
  expect(await controller.exportStudy()).toBeNull()
  expect(execute).toHaveBeenLastCalledWith('fixations', ['fixations', '--root', recordings, '--config', expect.any(String)])
  await expect(fs.stat(again)).rejects.toThrow()
  expect(controller.busy).toBe(false)
})

if (process.env.STUDYTRACE_PYTHON) it('writes every prompt into a table, and enters what somebody made of them as results', async () => {
  const [recordings, config, start] = [join(root, 'recordings'), join(root, 'preferences.json'), 1_800_000_000_000]
  await put(config, { studies: [{ folder: recordings }] })
  await fs.symlink(dirname(dirname(process.env.STUDYTRACE_PYTHON!)), join(root, '.venv'), 'dir')
  const controller = new StudyController({} as never, config, '', { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge,
    recorderIn(root, join(process.cwd(), '..', 'studytrace')))
  for (const session of ['P01/S01', 'P02/S01', 'P03/S01']) await put(join(recordings, session, 'metadata.json'), { created_unix_ms: start, ended_unix_ms: start + 60_000 })
  await enter(controller, recordings)
  const [open, save, ask] = [vi.mocked(dialog.showOpenDialog), vi.mocked(dialog.showSaveDialog), vi.mocked(dialog.showMessageBox)]
  const file = join(root, 'reading-prompts.csv')
  save.mockResolvedValueOnce({ canceled: false, filePath: file })
  await expect(controller.exportPrompts()).rejects.toThrow('no participant sent a prompt to an AI')
  await fs.mkdir(join(recordings, 'P01', 'S01', 'browser'))
  await fs.writeFile(join(recordings, 'P01', 'S01', 'browser', 'events.jsonl'), ['Why?', 'And how?'].map((text, at) =>
    JSON.stringify({ k: 'chat', t: start + 1000 * (at + 1), site: 'chatgpt', role: 'user', index: 2 * at, conversation: '/c/1', text }) + '\n').join(''))
  save.mockResolvedValueOnce({ canceled: false, filePath: file })
  expect(await controller.exportPrompts()).toBe('2 prompts from 1 session saved to “reading-prompts.csv”')
  expect((await fs.readFile(file, 'utf8')).split('\n')[1]).toBe('P01,S01,1,,,1,1,chatgpt.com,/c/1,Why?,')

  await expect(controller.importResults()).rejects.toThrow('has no results. Name them first')
  await controller.saveSetup({ ...setupOf(undefined, []), results: ['Asks why', 'Finished?'] })
  await controller.enterResults({ participant: 'P02', session: 'S01' }, { asks_why: 5 })
  const table = async (text: string) => { await fs.writeFile(file, text); open.mockResolvedValueOnce({ canceled: false, filePaths: [file] }) }
  await table('participant,session,prompt,asks why,finished?\nP01,S01,Why?,1,x\nP01,S01,And how?,,x\nP02,S01,Hm,1,\nP09,S01,Hm,1,\n')
  ask.mockReset()
  ask.mockResolvedValueOnce({ response: 1, checkboxChecked: false })
  expect(await controller.importResults()).toBeNull()
  expect(ask.mock.lastCall!.at(-1)).toMatchObject({ message: 'Enter 4 results in 2 sessions?', detail: 'The rows of each session were added up.\n' +
    '1 result entered before will be replaced. The session’s folder keeps the old ones.\nNot in the table: P03 S01.\nNot in this study: P09 S01.' })
  await table('participant,session,Asks why,Finished?\nP01,S01,2,yes\nP02,S01,1,\n')
  ask.mockResolvedValueOnce({ response: 0, checkboxChecked: false })
  expect(await controller.importResults()).toBe('3 results entered in 2 sessions')
  expect((await listStudySessions(recordings)).map((row) => [row.participant, row.results])).toEqual(expect.arrayContaining([
    ['P01', { asks_why: 2, finished: 1 }], ['P02', { asks_why: 1 }], ['P03', undefined]]))
  await table('participant,session,Finished\nP01,S01,no\n')
  ask.mockResolvedValueOnce({ response: 1, checkboxChecked: false })
  expect(await controller.importResults()).toBeNull()
  expect(ask.mock.lastCall!.at(-1)).toMatchObject({ detail: 'No column for: Asks why.\n1 result entered before will be replaced. The session’s folder keeps the old ones.\nNot in the table: P02 S01, P03 S01.' })
  await table('participant,session,Finished?\nP01,S01,3\n')
  await expect(controller.importResults()).rejects.toThrow('“Finished?” is 3 in P01 S01. It goes from 0 to 1.')
})

if (process.env.STUDYTRACE_PYTHON) it('gives each session the trials an experiment wrote down while it was recorded', async () => {
  const [recordings, config, start] = [join(root, 'recordings'), join(root, 'preferences.json'), 1_800_000_000_000]
  await put(config, { studies: [{ folder: recordings }] })
  await fs.symlink(dirname(dirname(process.env.STUDYTRACE_PYTHON!)), join(root, '.venv'), 'dir')
  const controller = new StudyController({} as never, config, '', { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge,
    recorderIn(root, join(process.cwd(), '..', 'studytrace')))
  await put(join(recordings, 'P01', 'S01', 'metadata.json'), { created_unix_ms: start, ended_unix_ms: start + 60_000 })
  await enter(controller, recordings)
  const [open, file] = [vi.mocked(dialog.showOpenDialog), join(root, 'experiment.csv')]
  await fs.writeFile(file, `time,trial\n${start / 1000 + 5},cat\n${start / 1000 + 9},dog\n${start / 1000 + 90},cow\n`)
  open.mockResolvedValueOnce({ canceled: true, filePaths: [] })
  expect(await controller.importTrials()).toBeNull()
  expect((await listStudySessions(recordings))[0].trials).toBeUndefined()
  open.mockResolvedValueOnce({ canceled: false, filePaths: [file] })
  expect(await controller.importTrials()).toBe('2 trials in 1 session; 1 row outside every session')
  expect((await listStudySessions(recordings))[0].trials).toBeGreaterThan(0)
  expect((await controller.overview({ participant: 'P01', session: 'S01' }))!.trials).toEqual([
    { name: 'cat', spans: [[5000, 9000]] }, { name: 'dog', spans: [[9000, 60_000]] }])
  await fs.writeFile(file, 'time,trial\n12.5,cat\n')
  open.mockResolvedValueOnce({ canceled: false, filePaths: [file] })
  await expect(controller.importTrials()).rejects.toThrow('“12.5” is not a time on this computer\'s clock')
})
