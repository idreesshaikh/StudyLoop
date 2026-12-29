import { execFile, spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { promisify } from 'node:util'
import { promises as fs } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, powerSaveBlocker, screen, shell, type Rectangle } from 'electron'
import {
  CANCELLABLE_STUDY_COMMANDS, EXCLUSIONS, NO_AGENT_FOLDER, VIEWING_DISTANCE_CM, validStudyIds, validViewingDistance, type Exclusion, type StudyActivity, type StudyCommand,
  type Area, type AreaResult, type Box, type PageResults, type PictureResults, type StudyIds, type QuestionnaireAnswer, type SessionAreas, type SessionOverview, type StudyDisplay, type StudyHealth, type StudyInput,
  type StudySession, type StudySnapshot, type StudyTracker, lacksFixations
} from '@shared/study'
import { ASSIGNMENT, QUESTIONNAIRES, artifactPath, listStudySessions, questionnaireEvents, studyDirectory, studySession } from './study-files'
import { checkedResponses, fits, isRandom, missedChecks, onScale, questionsOf, score, scores, shuffled } from '@shared/questionnaire/model'
import { wordsOf } from '@shared/questionnaire/words'
import { languagesIn, ratedWith, resultsFor, seedOf, type Questionnaire, type Rated, type Responses } from '@shared/questionnaires'
import { EXTENSIONS, checkAssignment, checkedPictures, checkedPlan, checkedText, picturesOf, type Pictures, type StudyPlan } from '@shared/protocol'
import { asksIn, ownPlan } from '@shared/schedule'
import { planOf, sitesOf, surveysOf, type StudySetup } from '@shared/setup'
import { contentHash, readStudyLoop, surveyHash } from './protocol'
import { addressIn, isThere, sendTo, studyFrom } from './studyloop'
import { addPictures, left, note, pictureAt, pictureFolder, rate } from './pictures'
import { readSchedule } from './schedule-file'
import { hasStudyFile, isFolder, readStudy, studyAt, writeStudy } from './studies'
import { checkedAreas, copyAreas, lastDrawn, readAreas, takers, writeAreas } from './areas'
import { BrowserBridge } from './browser-bridge'
import { studyActions, studyList, type MenuState } from './menu'
import { progress, type Recorder } from './recorder'
import { writeWhole } from './whole'
import { aside, broadcast, toFront, toParticipant, toResearcher } from './windows'

const commands: readonly StudyCommand[] = [
  'preflight', 'smoke', 'calibrate', 'start', 'stop',
  'validate', 'recover', 'replay', 'fixations', 'import-codegrits', 'check-accuracy', 'add-eye-tracking'
]
const hardwareCommands: readonly StudyCommand[] = ['preflight', 'smoke', 'calibrate', 'start', 'stop', 'validate', 'recover']
const withoutIds: readonly StudyCommand[] = ['preflight', 'smoke', 'add-eye-tracking']
const exec = promisify(execFile)
/** macOS checks each library the first time it is used: 73 s for all of eye tracking, which then loads in one. */
const FIRST_USE_MS = 300_000
const configuredDisplayCommands: readonly StudyCommand[] = ['smoke', 'preflight', 'calibrate', 'start', 'validate']
const bridgeCommands: readonly StudyCommand[] = [...configuredDisplayCommands, 'stop', 'check-accuracy']
// Work on a saved session that takes the processor or disk a recording needs: refused while one records.
const processingCommands: readonly StudyCommand[] = ['replay', 'fixations', 'import-codegrits', 'add-eye-tracking']

/** A study on this Mac, by its folder, and the folder its participants run coding agents in. */
interface KnownStudy {
  folder: string
  /** As it was last opened: the menu lists studies without reading their folders. */
  name: string
  agentProject?: string
  /** Its address in StudyLoop on this computer, which handed it over. */
  studyloop?: string
}

interface Preferences {
  /** The last opened first. */
  studies: KnownStudy[]
  extensions: string[]
}

const extensionsIn = (value: unknown): string[] => Array.isArray(value) ? EXTENSIONS.filter((name) => value.includes(name)) : []

function knownStudy(value: unknown): KnownStudy[] {
  const { folder, name, agentProject, studyloop } = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>
  return typeof folder === 'string'
    ? [{ folder, name: typeof name === 'string' && name ? name : basename(folder), ...(typeof agentProject === 'string' && { agentProject }),
      ...(typeof studyloop === 'string' && { studyloop }) }] : []
}

export function studytraceArguments(command: StudyCommand, input: StudyInput, recordingsRoot: string, configPath: string): string[] {
  if (!commands.includes(command)) throw new Error('Unknown study command.')
  const args: string[] = [command === 'validate' ? 'calibrate' : command]
  if (!withoutIds.includes(command)) {
    if (!validStudyIds(input)) throw new Error('Use a participant ID like P01 and a session ID like S01.')
    args.push(input.participant, input.session)
  }
  const screenOnly = input.gaze === 'none'
  if (input.gaze !== undefined && input.gaze !== 'tobii' && input.gaze !== 'none') throw new Error('Unknown gaze source.')
  if (screenOnly && command === 'calibrate') throw new Error('Screen-only sessions do not use gaze calibration.')
  if (command === 'calibrate' || (command === 'start' && !screenOnly)) {
    if (!validViewingDistance(input.distanceCm)) {
      throw new Error(`Enter the measured viewing distance in centimetres, from ${VIEWING_DISTANCE_CM.min} to ${VIEWING_DISTANCE_CM.max}.`)
    }
    args.push('--distance', String(input.distanceCm))
  }
  if (command === 'validate') args.push('--validate-only')
  if (input.codegrits === true && !screenOnly && (command === 'start' || command === 'preflight')) args.push('--codegrits')
  const configuring = ['calibrate', 'validate', 'preflight', 'start'].includes(command)
  if (configuring && input.gaze) args.push('--gaze', input.gaze)
  if (configuring && !screenOnly && input.gazeRateHz != null) {
    const rate = input.gazeRateHz
    if (!Number.isInteger(rate) || rate < 1 || rate > 2000) throw new Error('Choose a sampling rate the eye tracker offers.')
    args.push('--gaze-rate', String(rate))
  }
  if (command === 'start') {
    if (input.vscode !== undefined) args.push(input.vscode === true ? '--vscode' : '--no-vscode')
    if (input.agents !== undefined) args.push('--agent-project', input.agents && input.agentProject || '')
  }
  return [...args, '--root', recordingsRoot, '--config', configPath]
}

async function accessible(path: string): Promise<boolean> {
  return fs.access(path).then(() => true, () => false)
}

function pending(session: StudySession): boolean {
  return session.stage === 'recording' || session.stage === 'interrupted'
}

/** The recorder names the renderer ticked, checked: never more than the recorder contract allows. */
export function connectedRecorderNames(value: unknown): string[] {
  if (value === undefined) return []
  if (!Array.isArray(value) || value.length > 16 || !value.every((name) => typeof name === 'string' && /^[a-z][a-z0-9-]{1,39}$/.test(name))) {
    throw new Error('Choose connected recorders from the list.')
  }
  return [...new Set(value as string[])]
}

/** A protocol's condition is kept exactly as StudyLoop wrote it; a typed one has its spaces tidied. */
function studyCondition(value: unknown, plan: StudyPlan | undefined): string | null {
  if (value == null) return null
  if (typeof value !== 'string') throw new Error('The study condition must be text.')
  const normalized = plan ? value.trim() : value.replace(/\s+/g, ' ').trim()
  if (!normalized) return null
  if ([...normalized].length > 80) throw new Error('Keep the study condition to 80 characters or fewer.')
  return normalized
}

/** What a StudyTrace command that failed said last. */
const said = (error: { stderr?: unknown }): string | undefined =>
  String(error.stderr ?? '').trim().split('error: ').pop()?.split('\n').pop() || undefined

/** The bridge's tracker report, checked field by field. */
function trackerInfo(value: unknown): StudyTracker {
  const raw = value && typeof value === 'object' ? value as Record<string, unknown> : {}
  const text = (item: unknown): string | null => typeof item === 'string' && item.trim() ? item.trim() : null
  const rate = (item: unknown): number | null => typeof item === 'number' && Number.isFinite(item) && item > 0 ? item : null
  const status = raw.status === 'found' || raw.status === 'missing' || raw.status === 'simulated' ? raw.status : 'error'
  return {
    status,
    model: text(raw.model),
    serial: text(raw.serial),
    frequencyHz: rate(raw.frequencyHz),
    frequencies: Array.isArray(raw.frequencies)
      ? [...new Set(raw.frequencies.map(rate).filter((item): item is number => item !== null))].sort((a, b) => a - b) : [],
    defaultHz: rate(raw.defaultHz),
    message: text(raw.message) ?? (status === 'error' ? 'The eye tracker check did not answer.' : null)
  }
}

/** What STUDYTRACE_SIMULATE replays: the last two folders of a session path, or 'synthetic gaze'. */
export function simulatedTracker(value: string | undefined): string | null {
  const text = value?.trim()
  if (!text) return null
  return text === 'synthetic' ? 'synthetic gaze' : text.replace(/\/+$/, '').split('/').slice(-2).join('/')
}

/** A prepared session keeps the role, protocol, condition and task it was saved with. */
function checkSameAssignment(session: StudySession, input: StudyInput, condition: string | null, plan: StudyPlan | undefined): void {
  if (session.role && session.role !== input.role || session.plan?.sha256 !== plan?.sha256 || session.condition !== condition ||
      session.taskId !== (plan ? input.taskId || undefined : undefined)) {
    throw new Error('This session was prepared with another task, condition or role. Type its participant again to restore them.')
  }
}

/** What the app does around a study: the Dock badge, the menu bar, the Settings window and the one for pictures. */
export interface AppParts { /** The example study's folder. */ example?: string; badge?: (text: string) => void; changed?: () => void; settings?: () => void; pictures?: () => BrowserWindow }

export class StudyController {
  private preferences: Preferences = { studies: [], extensions: [] }
  /** The folder of the study the window is in. */
  private open: string | null = null
  private recording = false
  private process: ChildProcessWithoutNullStreams | null = null
  private operation = false
  private activity: StudyActivity | null = null
  private blocker: number | null = null
  /** Where the window stood before it went to the participant's display. */
  private stood: Rectangle | null = null
  private reserved = false
  private browserRequests = new Map<string, boolean>()
  private trackerInfo: StudyTracker | null = null
  /** The results being saved, one after another. */
  private entering: Promise<void> = Promise.resolve()
  /** What the window on the participant's screen shows, and the session that keeps when: none for a look at them. */
  private showing: (Pick<Pictures, 'folder' | 'files' | 'seconds'> & { statements: Rated[]; begin: string; session: string | null; last: string | null }) | null = null

  constructor(
    private readonly win: BrowserWindow,
    private readonly settingsFile: string,
    private readonly bridgePath: string,
    private readonly browser: BrowserBridge,
    private readonly recorder: Recorder,
    private readonly app: AppParts = {}
  ) {}

  get busy(): boolean { return this.operation }
  get hasOpenRecording(): boolean { return this.reserved }
  get menu(): MenuState { return { studies: this.preferences.studies, open: this.open, linked: this.known?.studyloop !== undefined } }
  /** StudyTrace's --root. Nothing reads or records sessions outside a study. */
  private get recordingsRoot(): string {
    if (this.open === null) throw new Error('Open a study first.')
    return this.open
  }
  /** For what is about this Mac and not a session, which has to work before there is a study. */
  private get anyRoot(): string { return this.open ?? this.recorder.home }
  private get known(): KnownStudy | undefined { return this.preferences.studies.find((study) => study.folder === this.open) }
  private get agentProject(): string | undefined { return this.known?.agentProject }

  async initialize(): Promise<void> {
    await this.recorder.initialize()
    const raw: Record<string, unknown> = await fs.readFile(this.settingsFile, 'utf8')
      .then((text) => JSON.parse(text) ?? {}).catch(() => ({}))
    this.preferences.extensions = extensionsIn(raw.extensions)
    // Every session used to lie in one recordings folder: that folder is the first study.
    this.preferences.studies = Array.isArray(raw.studies) ? raw.studies.flatMap(knownStudy)
      : knownStudy({ folder: raw.recordingsRoot, agentProject: raw.agentProject })
    // Back where the researcher left off. A study whose drive is away is not replaced by another one unasked.
    const [last] = this.preferences.studies
    if (last && await isFolder(last.folder)) this.open = last.folder
    await this.updateReservation().catch(() => {
      // Its drive went away in between.
    })
  }

  private async savePreferences(next: Preferences): Promise<void> {
    await fs.mkdir(dirname(this.settingsFile), { recursive: true })
    await writeWhole(this.settingsFile, JSON.stringify(next, null, 2))
    this.preferences = next
    this.app.changed?.()
  }

  /** One action at a time: they share StudyTrace, the folder and the window. */
  private async alone<T>(action: () => Promise<T>): Promise<T> {
    if (this.operation) throw new Error('Wait for the current study action to finish.')
    this.operation = true
    try {
      return await action()
    } finally {
      this.operation = false
    }
  }

  /** A session that records belongs to the study in view until it is stopped. */
  private async leave(): Promise<void> {
    await this.updateReservation().catch(() => {
      // Its drive is gone. What was known before still counts.
    })
    if (this.recording) throw new Error('A session is recording. Stop it before leaving its study.')
  }

  private async enter(folder: string): Promise<StudySnapshot> {
    this.open = folder
    this.activity = null
    await this.updateReservation()
    const { studies } = this.preferences
    const known = studies.find((study) => study.folder === folder)
    const snapshot = await this.snapshot()
    // What the study records is on in Settings too, where it is connected.
    await this.savePreferences({ ...this.preferences,
      extensions: extensionsIn([...this.preferences.extensions, ...snapshot.study!.plan?.recorders ?? []]),
      studies: [{ ...known, folder, name: snapshot.study!.name }, ...studies.filter((study) => study !== known)] })
    return this.snapshot()
  }

  openStudy(folder?: string): Promise<StudySnapshot | null> {
    return this.alone(async () => {
      await this.leave()
      if (folder !== undefined) {
        if (!this.preferences.studies.some((study) => study.folder === folder)) throw new Error('Choose a study from the list.')
        if (!await isFolder(folder)) throw new Error(`${folder} is not there. Connect its drive, or find the folder with Open Study…`)
        return this.enter(folder)
      }
      const result = await dialog.showOpenDialog(this.win, {
        title: 'Open Study', message: 'Choose the study’s folder, which holds its participants’ folders (P01, P02 …).',
        buttonLabel: 'Open Study', properties: ['openDirectory']
      })
      if (result.canceled || !result.filePaths[0]) return null
      const chosen = await studyAt(await fs.realpath(result.filePaths[0]))
      for (const known of this.preferences.studies) {
        if (await fs.realpath(known.folder).catch(() => null) === chosen) return this.enter(known.folder)
      }
      return this.enter(chosen)
    })
  }

  /** Opens a copy of the example study, which can be changed. Once its folder was deleted, it starts anew. */
  openExample(): Promise<StudySnapshot> {
    return this.alone(async () => {
      await this.leave()
      const folder = join(dirname(this.settingsFile), 'Example Study')
      if (!await hasStudyFile(folder)) {
        await fs.rm(folder, { recursive: true, force: true })
        await fs.cp(this.app.example!, folder, { recursive: true }).catch(async (error) => {
          await fs.rm(folder, { recursive: true, force: true })
          throw new Error(`Could not copy the example study. ${String(error)}`)
        })
      }
      return this.enter(await fs.realpath(folder))
    })
  }

  newStudy(fromProtocol: boolean): Promise<StudySnapshot | null> {
    return this.alone(async () => {
      await this.leave()
      const plan = fromProtocol ? await this.askProtocol() : null
      return fromProtocol && !plan ? null : this.makeStudy(plan)
    })
  }

  private async makeStudy(plan: StudyPlan | null): Promise<StudySnapshot | null> {
    let beside = homedir()
    for (const { folder } of this.preferences.studies) {
      if (await hasStudyFile(folder) && await isFolder(dirname(folder))) { beside = dirname(folder); break }
    }
    const suggested = (plan?.title ?? 'New study').replace(/[/:]/g, '-')
    const result = await dialog.showSaveDialog(this.win, {
      title: 'New Study', message: 'The study gets a folder with this name. All its recordings go there.',
      nameFieldLabel: 'Study name:', buttonLabel: 'Create', defaultPath: join(beside, suggested),
      showsTagField: false, properties: ['createDirectory']
    })
    if (result.canceled || !result.filePath) return null
    const folder = resolve(result.filePath)
    const name = basename(folder)
    await fs.mkdir(folder, { mode: 0o700 }).catch((error) => {
      throw error.code === 'EEXIST'
        ? new Error(`“${name}” is already there. Choose another name, or open it with Open Study…`) : error
    })
    await writeStudy(folder, { name: plan && name === suggested ? plan.title : name, plan: plan ?? undefined })
    return this.enter(await fs.realpath(folder))
  }

  /** A study that StudyLoop hands over: the one it handed over before, brought up to date, or a new one. */
  receiveStudy(link: string): Promise<StudySnapshot | null> {
    return this.alone(async () => {
      await this.leave()
      const studyloop = addressIn(link)
      const plan = await studyFrom(studyloop)
      let known: string | undefined
      for (const { folder } of this.preferences.studies) {
        if (!known && await hasStudyFile(folder) && (await readStudy(folder, [])).plan?.studyId === plan.studyId) known = folder
      }
      if (known) await this.enter(known)
      const snapshot = known ? await this.takePlan(plan) : await this.makeStudy(plan)
      if (snapshot) await this.savePreferences({ ...this.preferences, studies: this.preferences.studies.map((study) => study.folder === this.open ? { ...study, studyloop } : study) })
      return snapshot
    })
  }

  renameStudy(name: string): Promise<StudySnapshot> {
    return this.alone(async () => {
      const root = this.recordingsRoot
      const { plan } = await readStudy(root, [])
      name = checkedText(name, 'study name')
      await writeStudy(root, { name, ...(plan?.local && { plan: { ...plan, title: name } }) })
      return this.enter(root)
    })
  }

  /** Off the list only. The recordings are the researcher's to delete, in the Finder. */
  removeStudy(): Promise<StudySnapshot> {
    return this.alone(async () => {
      await this.leave()
      const folder = this.recordingsRoot
      const others = this.preferences.studies.filter((study) => study.folder !== folder)
      const { response } = await dialog.showMessageBox(this.win, {
        type: 'question', message: `Remove “${this.preferences.studies.find((study) => study.folder === folder)?.name}” from the list?`,
        detail: `Its folder and every recording in it stay where they are:\n${folder}\n\nOpen Study… puts it back on the list.`,
        buttons: ['Remove from List', 'Cancel'], defaultId: 0, cancelId: 1
      })
      if (response !== 0) return this.snapshot()
      this.open = null
      this.activity = null
      await this.updateReservation()
      await this.savePreferences({ ...this.preferences, studies: others })
      return this.snapshot()
    })
  }

  async showStudy(): Promise<void> {
    const error = await shell.openPath(this.recordingsRoot)
    if (error) throw new Error(`${this.recordingsRoot} is not there. Connect its drive, or find the folder with Open Study…`)
  }

  /** The study's menu, under its name. */
  studyMenu(at: { x: number; y: number }): void {
    const send = (...command: unknown[]): void => this.win.webContents.send('study:command', ...command)
    const zoom = this.win.webContents.getZoomFactor()
    Menu.buildFromTemplate([...studyList(this.menu, send), { type: 'separator' }, ...studyActions(this.menu, send)])
      .popup({ window: this.win, x: Math.round(Number(at?.x) * zoom) || 0, y: Math.round(Number(at?.y) * zoom) || 0 })
  }

  private async askProtocol(): Promise<StudyPlan | null> {
    const result = await dialog.showOpenDialog(this.win, {
      title: 'Import from StudyLoop', message: 'Choose the study file that you exported from the study in StudyLoop.', properties: ['openFile'],
      filters: [{ name: 'StudyLoop study file', extensions: ['yaml', 'yml'] }]
    })
    return result.canceled || !result.filePaths[0] ? null : readStudyLoop(result.filePaths[0])
  }

  /** The plan of a study that is set up here. Recorded sessions keep the one they had. */
  saveSetup(setup: StudySetup): Promise<void> {
    return this.alone(async () => {
      const root = this.recordingsRoot
      const sessions = await listStudySessions(root)
      const { name, plan: before, problem } = await readStudy(root, sessions)
      if (problem) throw new Error(problem)
      if (sessions.some(pending)) throw new Error('Stop or recover the current session first.')
      if (before && !before.local) {
        const { pictures, recorders, sites } = setup
        return writeStudy(root, { plan: checkedPlan({ ...before, pictures: pictures ?? undefined, recorders: recorders ?? undefined, sites }) })
      }
      const plan = planOf(setup, name)
      const surveys = surveysOf(setup).map((survey) => ({ ...survey, sha256: surveyHash(survey) }))
      // What is entered later is no part of what participants did, and in another language they did the same.
      const { title: _, ...content } = { ...plan, title: '', surveys: surveys.filter((survey) => !survey.answeredBy).map(({ translations: _, ...survey }) => survey) }
      await writeStudy(root, { plan: plan && checkedPlan({ ...plan, surveys, sha256: contentHash(content) }) })
    })
  }

  async importSchedule(): Promise<StudySetup['table']> {
    const { canceled, filePaths } = await dialog.showOpenDialog(this.win, {
      title: 'Import Schedule', message: 'Choose a table with a row for each session: participant, condition and task. Excel and Numbers save one as CSV.',
      properties: ['openFile'], filters: [{ name: 'Table', extensions: ['csv', 'tsv', 'txt'] }]
    })
    return canceled || !filePaths[0] ? null : readSchedule(filePaths[0])
  }

  addPictures(): Promise<Pick<Pictures, 'folder' | 'files'> | null> {
    return this.alone(async () => {
      const { canceled, filePaths } = await dialog.showOpenDialog(this.win, {
        title: 'Choose Pictures', message: 'The study keeps a copy. Pictures in a folder named after a condition or a task are shown only there.', buttonLabel: 'Choose',
        properties: ['openFile', 'openDirectory', 'multiSelections'], filters: [{ name: 'Pictures', extensions: ['png', 'jpg', 'jpeg'] }]
      })
      return canceled || !filePaths[0] ? null : addPictures(this.recordingsRoot, filePaths)
    })
  }

  picturePath(folder: string, file: string): string {
    return pictureAt(this.recordingsRoot, folder, file)
  }

  private async checkPictures({ folder, files }: Pictures): Promise<void> {
    for (const file of files) {
      if (!await accessible(this.picturePath(folder, file))) throw new Error(`“${file}” is no longer in the study’s folder, under pictures/${folder}.`)
    }
  }

  showPictures(raw: Pictures, ids?: StudyIds): Promise<StudySnapshot> {
    return this.alone(async () => {
      const pictures = checkedPictures(raw)
      const row = ids && await studySession(this.recordingsRoot, ids)
      if (ids && row?.stage !== 'recording') throw new Error('This session isn’t recording.')
      const session = ids ? await studyDirectory(this.recordingsRoot, ids) : null
      const files = await left(row ? { ...pictures, files: picturesOf(row) } : pictures, [row?.plan?.studyId, ids?.participant, ids?.session].join(' '), session)
      await this.checkPictures(pictures)
      if (!files.length) throw new Error('This session has shown every picture.')
      const plan = row ? row.plan : (await readStudy(this.recordingsRoot, [])).plan
      const { begin } = wordsOf(row?.language ?? languagesIn(plan)[0] ?? 'en')
      const showing = this.showing = { folder: pictures.folder, files, seconds: pictures.seconds, statements: ratedWith(plan, row || undefined), begin, session, last: null }
      try {
        const window = this.app.pictures!()
        await new Promise<void>((resolve) => window.once('closed', () => resolve()))
        // Esc, or a window that broke: its picture has gone too.
        if (showing.last !== null) await this.pictureShown(Date.now(), null, null)
      } finally {
        this.showing = null
        toFront(this.win)
      }
      return this.snapshot()
    })
  }

  async pictureShown(time: number, file: string | null, place: Box | null): Promise<void> {
    const { showing } = this
    if (!showing || !Number.isFinite(time) || file !== null && !showing.files.includes(file)) return
    showing.last = file
    if (showing.session) await note(showing.session, time, file, place)
  }

  async pictureRated(file: string, survey: string, id: string, rating: number): Promise<void> {
    const { showing } = this
    const question = showing?.statements.find((item) => item.survey === survey && item.id === id)
    if (!showing?.session || !question || !showing.files.includes(file) || !onScale(question.scale, rating)) return
    await rate(showing.session, file, survey, id, rating)
  }

  async pictureAreas(folder: string, next?: unknown): Promise<Area[]> {
    const directory = pictureFolder(this.recordingsRoot, folder)
    if (next !== undefined) await writeAreas(directory, checkedAreas(next))
    return readAreas(directory)
  }

  async pictureResults(folder: string): Promise<PictureResults> {
    pictureFolder(this.recordingsRoot, folder)
    const { stdout } = await exec(this.recorder.python, [
      '-m', 'studytrace.areas', '--root', this.recordingsRoot, `--pictures=${folder}`, '--json'
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: 120000, maxBuffer: 64 * 1024 * 1024 })
      .catch((error) => { throw new Error(said(error) ?? 'What was looked at on the pictures could not be read.') })
    return JSON.parse(stdout)
  }

  async pageResults(): Promise<PageResults> {
    const { stdout } = await exec(this.recorder.python, ['-m', 'studytrace.page_parts', '--root', this.recordingsRoot],
      { cwd: this.recorder.home, env: this.pythonEnv(), timeout: 120000, maxBuffer: 256 * 1024 * 1024 })
      .catch((error) => { throw new Error(said(error) ?? 'What was looked at on the pages could not be read.') })
    return JSON.parse(stdout)
  }

  detectFixations(): Promise<StudySnapshot> {
    return this.alone(async () => {
      if (!this.recorder.eyeTracking) throw new Error('Add eye tracking in Settings first.')
      await this.updateReservation()
      if (this.reserved) throw new Error('Stop or recover the current recording first.')
      await this.execute('fixations', ['fixations', '--root', this.recordingsRoot, '--config', this.recorder.config])
      return this.snapshot()
    })
  }

  importProtocol(): Promise<StudySnapshot | null> {
    return this.alone(async () => {
      await this.updateReservation()
      if (this.reserved) throw new Error('Stop or recover the current session first.')
      const plan = await this.askProtocol()
      return plan && this.takePlan(plan)
    })
  }

  private async takePlan(plan: StudyPlan): Promise<StudySnapshot | null> {
    const root = this.recordingsRoot
    const sessions = await listStudySessions(root)
    if (sessions.some((row) => row.plan && row.plan.studyId !== plan.studyId)) {
      throw new Error(`“${plan.title}” is another study than the one recorded here. Make a new study from its protocol, so their participants stay apart.`)
    }
    const { plan: before } = await readStudy(root, sessions)
    if (before?.local) {
      const { response } = await dialog.showMessageBox(this.win, {
        type: 'question', message: `Replace this study’s setup with “${plan.title}”?`,
        detail: 'Its conditions, tasks, participants and questionnaires then come from StudyLoop. Its pictures and what it records stay.',
        buttons: ['Replace', 'Cancel'], defaultId: 0, cancelId: 1
      })
      if (response !== 0) return null
    }
    const recorders = [...plan.recorders ?? [], ...before?.recorders ?? []]
    await writeStudy(root, { plan: checkedPlan({ ...plan, pictures: before?.pictures, recorders: recorders.length ? recorders : undefined, sites: before?.sites ?? plan.sites }) })
    return this.enter(root)
  }

  private async updateReservation(): Promise<void> {
    const sessions = this.open === null ? [] : await listStudySessions(this.open)
    this.reserved = sessions.some(pending)
    this.recording = sessions.some((session) => session.stage === 'recording')
    this.browserRequests.clear()
    for (const session of sessions) {
      if (pending(session) && session.requested?.browser) {
        this.browserRequests.set(session.participant + '/' + session.session, session.requested.replay)
      }
    }
    if (this.recording) {
      this.blocker ??= powerSaveBlocker.start('prevent-display-sleep')
    } else {
      this.releaseDisplay()
    }
  }

  releaseDisplay(): void {
    if (this.blocker !== null) powerSaveBlocker.stop(this.blocker)
    this.blocker = null
    this.app.badge?.('')
  }

  async snapshot(): Promise<StudySnapshot> {
    const sessions = this.open === null ? [] : await listStudySessions(this.open)
    const study = this.open === null ? null : await readStudy(this.open, sessions)
    this.browser.setAllowlist(sitesOf(study?.plan, sessions))
    return {
      eyeTracking: this.recorder.eyeTracking,
      extensions: this.preferences.extensions,
      study,
      agentProject: this.agentProject ?? null,
      sessions,
      activity: this.activity,
      browser: this.browser.snapshot(),
      simulated: simulatedTracker(process.env.STUDYTRACE_SIMULATE)
    }
  }

  async displays(): Promise<StudyDisplay[]> {
    const { stdout } = await exec(this.recorder.python, [
      '-u', this.bridgePath, 'displays', '--root', this.anyRoot, '--config', this.recorder.config
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: FIRST_USE_MS })
    const displays: unknown = JSON.parse(stdout)
    if (!Array.isArray(displays) || displays.some((display) =>
      !display || !Number.isInteger(display.index) || typeof display.name !== 'string' ||
      !Number.isInteger(display.width) || !Number.isInteger(display.height) ||
      typeof display.isMain !== 'boolean'
    )) {
      throw new Error('StudyTrace returned an invalid connected display list.')
    }
    return displays as StudyDisplay[]
  }

  chooseAgentFolder(): Promise<StudySnapshot> {
    return this.alone(async () => {
      await this.updateReservation().catch((error) => {
        if (this.reserved) throw error
      })
      if (this.reserved) throw new Error('Stop or recover the current session before changing folders.')
      const result = await dialog.showOpenDialog(BrowserWindow.getFocusedWindow() ?? this.win, {
        title: 'Choose the folder participants run coding agents in', defaultPath: this.agentProject,
        properties: ['openDirectory', 'createDirectory']
      })
      if (result.canceled || !result.filePaths[0]) return this.snapshot()
      const path = await fs.realpath(result.filePaths[0])
      const { studies } = this.preferences
      await this.savePreferences({ ...this.preferences, studies: studies.map((study) => study.folder === this.open ? { ...study, agentProject: path } : study) })
      this.activity = null
      await this.updateReservation()
      return this.snapshot()
    })
  }

  /** For a test, a false start, or a participant who withdraws. Always the Trash, never gone at once. */
  async trashSession(ids: StudyIds): Promise<StudySnapshot> {
    if (!validStudyIds(ids)) throw new Error('Choose a session.')
    return this.alone(async () => {
      const name = `${ids.participant} / ${ids.session}`
      const session = await studySession(this.recordingsRoot, ids)
      if (!session) throw new Error(`${name} is no longer in this study’s folder.`)
      if (session.stage === 'recording') throw new Error('Stop the recording first.')
      const directory = await studyDirectory(this.recordingsRoot, ids)
      const others = (await listStudySessions(this.recordingsRoot)).filter((row) => row.participant === ids.participant && row.session !== ids.session)
      const whole = others.length > 0 && !others.some((row) => row.stage === 'recording')
      const buttons = ['Move to Trash', ...whole ? [`Move ${ids.participant}’s ${others.length + 1} Sessions`] : [], 'Cancel']
      const { response } = await dialog.showMessageBox(this.win, {
        type: 'warning',
        message: `Move ${name} to the Trash?`,
        detail: session.simulated ? 'It holds made-up gaze, no participant’s data.'
          : session.stage === 'prepared' ? 'Nothing was recorded in this session yet.'
          : 'This is recorded participant data: its videos, gaze, events and everything made from them. ' +
            'You can put it back until you empty the Trash. Tables and files you exported still hold it.',
        buttons, defaultId: buttons.length - 1, cancelId: buttons.length - 1
      })
      if (response === buttons.length - 1) return await this.snapshot()
      await shell.trashItem(response ? dirname(directory) : directory)
      await fs.rmdir(dirname(directory)).catch(() => {
        // The participant has other sessions.
      })
      await this.updateReservation()
      return await this.snapshot()
    })
  }

  /** Keeps a session out of the analysis, with the reason, or counts it again. Its files stay as they are. */
  async exclude(ids: StudyIds, reason: Exclusion | null): Promise<StudySnapshot> {
    if (!validStudyIds(ids)) throw new Error('Choose a session.')
    if (reason !== null && !EXCLUSIONS.includes(reason)) throw new Error('Choose one of the reasons.')
    return this.alone(async () => {
      const session = await studySession(this.recordingsRoot, ids)
      if (session?.stage !== 'saved') throw new Error('Only a finished session can be left out.')
      await this.note(this.recordingsRoot, ids, { excluded: reason ?? undefined })
      return await this.snapshot()
    })
  }

  /** Adds to what StudyGaze knows of a session. */
  private async note(root: string, ids: StudyIds, facts: { excluded?: Exclusion } | { results: Questionnaire }): Promise<void> {
    const file = join(await studyDirectory(root, ids), ASSIGNMENT)
    // A session recorded in the terminal has no such file. One that can't be read is never written over.
    const saved = await fs.readFile(file, 'utf8').then((text) => JSON.parse(text), (error: NodeJS.ErrnoException) => {
      if (error.code === 'ENOENT') return ids
      throw error
    })
    await writeWhole(file, JSON.stringify({ ...saved, ...facts }, null, 2))
  }

  /** What the researcher enters about a finished session: errors counted in its video, a score, whether it worked. The
   * study's setup now says what that is, not the one the session was recorded with, so it can be thought of later.
   * Each time all of it is written again: a correction stays beside what it corrects, and the last counts. */
  enterResults(ids: StudyIds, raw: Responses): Promise<void> {
    const root = this.recordingsRoot
    const entered = this.entering.then(async () => {
      if (!validStudyIds(ids)) throw new Error('Choose a session.')
      const sessions = await listStudySessions(root)
      const session = sessions.find((row) => row.participant === ids.participant && row.session === ids.session)
      if (session?.stage !== 'saved') throw new Error('Results are entered once a session is finished.')
      const survey = resultsFor((await readStudy(root, sessions)).plan, session)
      const responses = survey && checkedResponses(survey, raw)
      if (!survey || !responses) throw new Error('The study’s setup has no such result.')
      await this.saveResults(root, ids, survey, responses)
    })
    this.entering = entered.catch(() => {})
    return entered
  }

  private async saveResults(root: string, ids: StudyIds, survey: Questionnaire, responses: Responses): Promise<void> {
    await this.note(root, ids, { results: survey })
    await this.writeAnswer(await studyDirectory(root, ids), ids, survey, 'survey_response', { responses })
  }

  /** Adds a line to a session's answers. */
  private async writeAnswer(directory: string, { participant, session }: StudyIds, survey: Questionnaire, type: string, given: object): Promise<void> {
    const events = await questionnaireEvents(directory)
    const file = join(directory, QUESTIONNAIRES)
    const line = JSON.stringify({
      v: 6, source: 'studytrace-questionnaires', seq: events.length, ts: new Date().toISOString(), type,
      participantId: participant, sessionId: `${participant}-${session}`,
      payload: { instrumentId: survey.id, instrumentVersion: survey.version, instrumentHash: survey.sha256, timing: survey.timing, ...given }
    }) + '\n'
    try {
      await writeWhole(file, (events.length ? await fs.readFile(file, 'utf8') : '') + line)
    } catch (error) {
      throw new Error(`Could not save the answers. ${String(error)}`)
    }
  }

  async openConfig(): Promise<void> {
    const error = await shell.openPath(this.recorder.config)
    if (error) throw new Error(error)
  }

  async showSession(ids: StudyIds): Promise<void> {
    const error = await shell.openPath(await studyDirectory(this.recordingsRoot, ids))
    if (error) throw new Error(error)
  }

  /** The study's finished sessions. StudyLoop reads only those recorded with the protocol of its own study; one set up
   * here is its folder. */
  private async finished(): Promise<{ rows: StudySession[]; studyId?: string; name: string }> {
    const sessions = await listStudySessions(this.recordingsRoot)
    const { plan, name } = await readStudy(this.recordingsRoot, sessions)
    const studyId = plan?.local ? undefined : plan?.studyId
    const rows = sessions.filter((row) => row.stage === 'saved' && (!studyId || row.plan?.studyId === studyId))
    return { rows, studyId, name: studyId ?? (name.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'study') }
  }

  exportForStudyLoop(): Promise<string | null> {
    return this.exportDataset({
      studyloop: this.known?.studyloop,
      title: 'Export for StudyLoop', filters: [{ name: 'StudyLoop dataset', extensions: ['json'] }],
      message: 'Every finished session: numbers, times and questionnaire answers, never what was said or typed. Import it in StudyLoop, under Run.'
    }, async () => {
      const { rows, studyId } = await this.finished()
      if (!rows.length) throw new Error('This study has no finished session.')
      if (!studyId) throw new Error('This study was set up here, so StudyLoop doesn’t know it. Export Study… has its tables.')
      const args = [`--study=${studyId}`]
      for (const participant of new Set(rows.filter((row) => !row.role && !row.simulated).map((row) => row.participant))) {
        const { response } = await dialog.showMessageBox(this.win, {
          type: 'question', message: `Was ${participant} a participant or a pilot?`,
          detail: 'The recording doesn’t say. StudyLoop analyses participants and leaves pilots out.',
          buttons: ['Participant', 'Pilot', 'Cancel'], defaultId: 0, cancelId: 2
        })
        if (response === 2) return null
        if (response === 1) args.push('--pilot', participant)
      }
      return { rows, name: `${studyId}-studygaze.json`, args }
    })
  }

  exportStudy(): Promise<string | null> {
    return this.exportDataset({
      title: 'Export Study', nameFieldLabel: 'Folder name:', message: 'Tables for R, SPSS or Excel, what each column means, and a methods draft. Never what was said or typed.'
    }, async () => {
      const { rows, studyId, name } = await this.finished()
      if (!rows.some((row) => !row.simulated && row.role !== 'pilot')) throw new Error(rows.length
        ? 'Every finished session is simulated or a pilot. The export only has participants.' : 'This study has no finished session.')
      return { rows, name: `${name}-export`, args: studyId ? [`--study=${studyId}`] : [], module: 'studytrace.study_tables' }
    })
  }

  /** What an experiment showed: rows of a time and a name, each of which StudyTrace gives to the session it falls in. */
  importTrials(): Promise<string | null> {
    return this.alone(async () => {
      const { canceled, filePaths } = await dialog.showOpenDialog(this.win, {
        title: 'Import Trials', message: 'Choose the files your experiment wrote, with a time and a name in each row. Every row goes to the session it falls in.',
        properties: ['openFile', 'multiSelections'], filters: [{ name: 'Table', extensions: ['csv', 'tsv', 'txt'] }]
      })
      if (canceled || !filePaths.length) return null
      const { stdout } = await exec(this.recorder.python, ['-m', 'studytrace.trials', ...filePaths, '--root', this.recordingsRoot], {
        cwd: this.recorder.home, env: this.pythonEnv(), timeout: 60000
      }).catch((error) => { throw new Error(said(error) ?? 'The trials could not be read.') })
      return stdout.trim()
    })
  }

  /** Every prompt to an AI with its answer, to sort by hand. The study's own export holds no word of a conversation. */
  exportPrompts(): Promise<string | null> {
    return this.exportDataset({
      title: 'Export AI Prompts', filters: [{ name: 'Table', extensions: ['csv'] }],
      message: 'What participants asked an AI and what it answered, with a row for each prompt. Read it before you share it: people tell an AI private things.'
    }, async () => {
      const { rows, studyId, name } = await this.finished()
      return { rows, name: `${name}-prompts.csv`, args: studyId ? [`--study=${studyId}`] : [], module: 'studytrace.prompts' }
    })
  }

  /** Results written into a table elsewhere, such as grades, or the types somebody gave each prompt. */
  importResults(): Promise<string | null> {
    return this.alone(async () => {
      const root = this.recordingsRoot
      const sessions = await listStudySessions(root)
      const survey = (await readStudy(root, sessions)).plan?.surveys?.find(({ answeredBy }) => answeredBy === 'researcher')
      if (!survey) throw new Error('This study has no results. Name them first, in Setup or in the StudyLoop protocol.')
      const names = survey.items.map(({ text }) => text)
      const { canceled, filePaths: [file] } = await dialog.showOpenDialog(this.win, {
        title: 'Import Results', message: `Choose a table with the columns participant and session, and one named like each result: ${names.join(', ')}. Several rows of a session are added up.`,
        properties: ['openFile'], filters: [{ name: 'Table', extensions: ['csv', 'tsv', 'txt'] }]
      })
      if (canceled || !file) return null
      const { stdout } = await exec(this.recorder.python, ['-m', 'studytrace.results', file, '--root', root, ...names.flatMap((name) => [`--result=${name}`])], {
        cwd: this.recorder.home, env: this.pythonEnv(), timeout: 60000
      }).catch((error) => { throw new Error(said(error) ?? 'The table could not be read.') })
      const table = JSON.parse(stdout) as { sessions: (StudyIds & { values: Record<string, number> })[]; added: boolean; unknown: string[]; missing: string[] }
      let replaced = 0
      const entries = table.sessions.map(({ participant, session, values }) => {
        const row = sessions.find((one) => one.participant === participant && one.session === session)
        if (row?.stage !== 'saved') throw new Error(`${participant} ${session} isn’t finished, so it has no results yet.`)
        const results = Object.fromEntries(survey.items.flatMap((item) => {
          if (values[item.text] === undefined) return []
          const { max } = item.scale!
          // Rows that are added up can say yes more than once.
          const value = max === 1 && table.added ? Math.min(values[item.text], 1) : values[item.text]
          if (!fits(item as Parameters<typeof fits>[0], value)) throw new Error(`“${item.text}” is ${value} in ${participant} ${session}. It goes from 0 to ${max}.`)
          if (row.results?.[item.id] !== undefined && row.results[item.id] !== value) replaced += 1
          return [[item.id, value]]
        }))
        return { ids: { participant, session }, results: { ...row.results, ...results }, given: Object.keys(results).length }
      })
      if (!entries.length) throw new Error('The table has no result for a session of this study.')
      const some = (n: number, one: string): string => `${n} ${one}${n === 1 ? '' : 's'}`
      const total = some(entries.reduce((sum, { given }) => sum + given, 0), 'result')
      const left = sessions.filter((row) => row.stage === 'saved' && !row.excluded && row.role !== 'pilot' && !table.sessions.some((one) => one.participant === row.participant && one.session === row.session))
      const { response } = await dialog.showMessageBox(this.win, {
        type: 'question', message: `Enter ${total} in ${some(entries.length, 'session')}?`,
        detail: [
          table.added && 'The rows of each session were added up.',
          table.missing.length > 0 && `No column for: ${table.missing.join(', ')}.`,
          replaced > 0 && `${some(replaced, 'result')} entered before will be replaced. The session’s folder keeps the old ones.`,
          left.length > 0 && `Not in the table: ${left.map((row) => `${row.participant} ${row.session}`).join(', ')}.`,
          table.unknown.length > 0 && `Not in this study: ${table.unknown.join(', ')}.`
        ].filter(Boolean).join('\n'),
        buttons: ['Enter', 'Cancel'], defaultId: 0, cancelId: 1
      })
      if (response !== 0) return null
      const entered = this.entering.then(async () => { for (const { ids, results } of entries) await this.saveResults(root, ids, survey, results) })
      this.entering = entered.catch(() => {})
      await entered
      return `${total} entered in ${some(entries.length, 'session')}`
    })
  }

  private async exportDataset(
    { studyloop, ...save }: Pick<Electron.SaveDialogOptions, 'title' | 'message' | 'nameFieldLabel' | 'filters'> & { /** Where it goes instead, if StudyLoop is open. */ studyloop?: string },
    choose: () => Promise<{ rows: StudySession[]; name: string; args: string[]; module?: string } | null>
  ): Promise<string | null> {
    return this.alone(async () => {
      await this.updateReservation()
      if (this.reserved) throw new Error('Stop or recover the current recording before exporting.')
      const chosen = await choose()
      if (!chosen) return null
      const { rows, name, args, module = 'studytrace.studyloop_export' } = chosen
      const write = async (path: string): Promise<string> => (await exec(this.recorder.python, ['-m', module,
        '--root', this.recordingsRoot, ...args, '--out', path], {
        cwd: this.recorder.home, env: this.pythonEnv(), timeout: 600000
      }).catch((error) => {
        throw new Error(said(error) ?? 'Could not export. Check the recordings and the destination.')
      // The exporter also runs in a terminal; here the same step has a button.
      })).stdout.trim().replace(/run `studytrace fixations [^`]*`/g, 'choose Detect beside Fixations')
      if (studyloop && await isThere(studyloop)) {
        if (!await this.detect(rows)) return null
        return await sendTo(studyloop, write)
      }
      const result = await dialog.showSaveDialog(this.win, { ...save, ...(studyloop && { message: `StudyLoop isn’t open, so this goes into a file. ${save.message}` }), defaultPath: name })
      if (result.canceled || !result.filePath) return null
      if (await accessible(result.filePath)) throw new Error('That name is already taken. Choose another one.')
      if (!await this.detect(rows)) return null
      return (await write(result.filePath)).replace(result.filePath, `“${basename(result.filePath)}”`)
    })
  }

  /** Detects the fixations these sessions still lack, so that an export needs no step of its own before it. The
   * exporter names a session whose gaze allows none. False when cancelled. */
  private async detect(rows: StudySession[]): Promise<boolean> {
    if (!this.recorder.eyeTracking || !rows.some(lacksFixations)) return true
    const ids = rows.length === 1 ? [rows[0].participant, rows[0].session] : []
    await this.execute('fixations', ['fixations', ...ids, '--root', this.recordingsRoot, '--config', this.recorder.config])
    const cancelled = this.activity?.cancelled
    this.activity = null
    this.publish()
    return !cancelled
  }

  async mediaPath(ids: StudyIds, artifact: 'screen' | 'replay'): Promise<string | null> {
    return artifactPath(await studyDirectory(this.recordingsRoot, ids), artifact)
  }

  async health(ids: StudyIds): Promise<StudyHealth> {
    await studyDirectory(this.recordingsRoot, ids)
    const { stdout } = await exec(this.recorder.python, [
      '-u', this.bridgePath, 'health', ids.participant, ids.session,
      '--root', this.recordingsRoot, '--config', this.recorder.config
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: 8000 })
    const status: StudyHealth = JSON.parse(stdout)
    if (this.reserved && !this.operation) {
      const browser = this.browser.snapshot()
      const replay = this.browserRequests.get(ids.participant + '/' + ids.session)
      const gap = replay !== undefined && (!browser.connected || !browser.watching || browser.error ||
        browser.chatWarning || (replay && !browser.replay))
      const away = this.browser.recorders.list().some((recorder) => recorder.away)
      this.app.badge?.(!status.ok || gap || away ? '!' : '')
    }
    if (!status.running && this.reserved && !this.operation) await this.updateReservation()
    return status
  }

  /** The finished session over time, and what is wrong with its files. StudyTrace reads the folder and changes nothing in it. */
  async overview(ids: StudyIds): Promise<SessionOverview | null> {
    await studyDirectory(this.recordingsRoot, ids)
    const { stdout } = await exec(this.recorder.python, [
      '-m', 'studytrace.overview', ids.participant, ids.session, '--root', this.recordingsRoot
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: 60000, maxBuffer: 16 * 1024 * 1024 })
    return JSON.parse(stdout)
  }

  /** The areas drawn on a session's video, replaced by `next` when there is one, and what was looked at in them. */
  async areas(ids: StudyIds, next?: unknown): Promise<SessionAreas> {
    const directory = await studyDirectory(this.recordingsRoot, ids)
    if (next !== undefined) await writeAreas(directory, checkedAreas(next))
    const areas = await readAreas(directory)
    if (!areas.length) return { areas, results: [], problem: null, other: await lastDrawn(this.recordingsRoot, ids), takers: 0 }
    const measured = await exec(this.recorder.python, [
      '-m', 'studytrace.areas', ids.participant, ids.session, '--root', this.recordingsRoot, '--json'
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: 60000, maxBuffer: 16 * 1024 * 1024 })
      .then(({ stdout }) => ({ found: JSON.parse(stdout) as Record<'row' | 'shown' | 'visits' | 'points' | 'spread', any>[], problem: null }),
        (error) => ({ found: [], problem: said(error) ?? 'The areas could not be measured.' }))
    return {
      areas, problem: measured.problem, other: null, takers: (await takers(this.recordingsRoot, ids, areas)).length,
      results: measured.found.map(({ row, shown, visits, points, spread }): AreaResult => ({
        name: row.area, ms: row.dwell_ms, lowMs: row.dwell_low_ms, highMs: row.dwell_high_ms, fixations: row.fixations, shown, points, spread,
        visits: visits.map((visit: { start_ms: number; end_ms: number }) => [visit.start_ms, visit.end_ms])
      }))
    }
  }

  async copyAreas(from: StudyIds, to?: StudyIds): Promise<string | null> {
    for (const ids of to ? [from, to] : [from]) await studyDirectory(this.recordingsRoot, ids)
    return copyAreas(this.recordingsRoot, from, to)
  }

  async savePicture(name: string, png: Uint8Array): Promise<string | null> {
    const { filePath } = await dialog.showSaveDialog(this.win, {
      title: 'Save Picture', defaultPath: `${name.replace(/[/:]/g, '-')}.png`, filters: [{ name: 'PNG picture', extensions: ['png'] }],
      message: 'Look for anything private in it before you share it.'
    })
    if (!filePath) return null
    await fs.writeFile(filePath, png)
    return `Saved “${basename(filePath)}”`
  }

  /** The connected eye tracker, read by the bridge without changing it. Discovery takes about 2 s without one. */
  async tracker(refresh = false): Promise<StudyTracker> {
    if (this.trackerInfo && !refresh) return this.trackerInfo
    if (this.operation || this.reserved) {
      if (this.trackerInfo) return this.trackerInfo
      throw new Error('Check the eye tracker when no session is open.')
    }
    const { stdout } = await exec(this.recorder.python, [
      '-u', this.bridgePath, 'tracker', '--root', this.anyRoot, '--config', this.recorder.config
    ], { cwd: this.recorder.home, env: this.pythonEnv(), timeout: FIRST_USE_MS })
    this.trackerInfo = trackerInfo(JSON.parse(stdout))
    return this.trackerInfo
  }

  private pythonEnv(): NodeJS.ProcessEnv {
    return { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: join(this.recorder.source, 'src') }
  }

  async run(command: StudyCommand, input: StudyInput): Promise<StudySnapshot> {
    if (this.operation) throw new Error('Wait for the current study action to finish.')
    const recorders = command === 'start' ? connectedRecorderNames(input.recorders) : []
    if (command === 'start' && (input.browserCapture === true || recorders.length) && input.consent !== true) {
      throw new Error('The participant’s consent is required to record the browser and connected recorders.')
    }
    const preparing = command === 'start' || command === 'calibrate'
    const plan = preparing && input.plan ? checkedPlan(input.plan) : undefined
    const condition = preparing ? studyCondition(input.condition, plan) : null
    if (preparing && input.role !== undefined && !['pilot', 'participant'].includes(input.role)) {
      throw new Error('Invalid recording role.')
    }
    if (plan) checkAssignment(plan, input.taskId, condition)
    if (command === 'start' && input.agents === true && !this.agentProject) throw new Error(NO_AGENT_FOLDER)
    // The agents' folder comes from the saved setting, never from the renderer.
    input = {
      ...input, recorders: recorders.length ? recorders : undefined,
      // Recorder events carry the same condition as the saved session.
      ...(preparing ? { condition } : {}),
      agentProject: command === 'start' && input.agents === true ? this.agentProject : undefined
    }
    const args = studytraceArguments(command, input, withoutIds.includes(command) ? this.anyRoot : this.recordingsRoot, this.recorder.config)
    if (configuredDisplayCommands.includes(command) && input.displayIndex != null) {
      if (!Number.isInteger(input.displayIndex) || input.displayIndex < 0) {
        throw new Error('Choose a connected participant display.')
      }
      args.push('--display-index', String(input.displayIndex))
    }
    this.operation = true
    let hidden = false
    let runtime: string | undefined
    try {
      const snapshot = await this.snapshot()
      if (!this.recorder.eyeTracking && (command === 'fixations' || configuredDisplayCommands.includes(command) && command !== 'smoke' && input.gaze !== 'none')) {
        throw new Error('Add eye tracking in Settings first.')
      }
      const idCommand = !withoutIds.includes(command)
      const session = idCommand ? await studySession(this.recordingsRoot, input) : null
      const studyName = session?.studyName ?? plan?.title ?? snapshot.study?.name
      if (hardwareCommands.includes(command) && command !== 'stop' && command !== 'recover' && snapshot.sessions.some(pending)) {
        throw new Error('Stop or recover the open recording before starting another hardware action.')
      }
      if (processingCommands.includes(command) && snapshot.sessions.some(pending)) {
        throw new Error('Stop or recover the open recording first: this would take the processor and disk it needs.')
      }
      if (command === 'calibrate' && session && (session.stage !== 'prepared' || session.calibration)) {
        throw new Error('This session already has a calibration or capture. Use a new session ID.')
      }
      if ((command === 'start' || command === 'calibrate' && session?.questionnaires) && session?.stage === 'prepared') {
        checkSameAssignment(session, input, condition, plan)
      }
      if (command === 'start' && plan) {
        const unasked = asksIn(plan, snapshot.sessions, { ...input, condition }, 'before')
          .find(({ id }) => (session?.questionnaires?.find((item) => item.id === id)?.state ?? 'missing') === 'missing')
        if (unasked) throw new Error(`Ask the questionnaire “${unasked.title}” before the recording starts.`)
        if (plan.pictures) await this.checkPictures(plan.pictures)
      }
      if (command === 'start' && input.gaze === 'none') {
        if (session && (session.stage !== 'prepared' || session.calibration)) {
          throw new Error('Use an unused session ID for screen only.')
        }
      } else if (command === 'start') {
        if (session?.stage !== 'prepared' || !session.calibration?.accepted || !session.calibration.savedTrackerCalibration) {
          throw new Error('Save an accepted tracker calibration for this session before recording.')
        }
        if ((session.requested?.gaze ?? 'tobii') !== (input.gaze ?? 'tobii')) {
          throw new Error('Use the gaze source selected at calibration.')
        }
        if (session.requested?.gazeRateHz !== undefined && session.requested.gazeRateHz !== (input.gazeRateHz ?? undefined)) {
          throw new Error('Use the sampling rate selected at calibration.')
        }
        if (session.calibration.distanceCm !== input.distanceCm) {
          throw new Error('Use the measured viewing distance saved with the session calibration.')
        }
      }
      if (command === 'start' && input.browserCapture === true) await this.browser.checkReady()
      const gone = recorders.filter((name) => !this.browser.recorders.list().some((item) => item.recorder === name))
      if (gone.length) throw new Error(gone.length === 1 ? `${gone[0]} is not connected. Reconnect it or untick it.` : `${gone.join(', ')} are not connected. Reconnect them or untick them.`)
      if (command === 'stop' || command === 'recover' || command === 'check-accuracy') {
        if (!session || !pending(session)) throw new Error('This session has no open recording.')
      }
      if (command === 'check-accuracy' && (session?.stage !== 'recording' || session.requested?.gaze === 'none')) {
        throw new Error('Accuracy can be checked while a session records gaze.')
      }
      if (command === 'validate' && (session?.stage !== 'saved' || !session.calibration?.savedTrackerCalibration || session.validation)) {
        throw new Error('Post-session validation requires a saved capture with its original calibration.')
      }
      if (command === 'replay' && (session?.stage !== 'saved' || !session.artifacts.includes('screen') ||
        !session.artifacts.includes('gaze') || session.artifacts.includes('replay'))) {
        throw new Error('Replay requires a saved screen recording and gaze data and an unused output path.')
      }
      if (command === 'fixations' && (session?.stage !== 'saved' || !session.artifacts.includes('gaze'))) {
        throw new Error('Fixations need a saved session with gaze data.')
      }
      if (command === 'import-codegrits' && session?.stage !== 'saved') {
        throw new Error('Save the recording before processing CodeGRITS data.')
      }

      if (configuredDisplayCommands.includes(command)) {
        runtime = await fs.mkdtemp(join(tmpdir(), 'studygaze-studytrace-'))
        args.push('--runtime-config', join(runtime, 'config.toml'))
      }
      if (command === 'calibrate') await fs.mkdir(this.recordingsRoot, { recursive: true })
      if (command === 'start' || command === 'stop') {
        this.blocker ??= powerSaveBlocker.start('prevent-display-sleep')
        // Nothing of StudyGaze stays on the participant's display.
        for (const window of BrowserWindow.getAllWindows()) if (window !== this.win) window.close()
        toResearcher(this.win)
        aside(this.win)
        hidden = true
      }

      if (command === 'start' && input.gaze === 'none') {
        const directory = await studyDirectory(this.recordingsRoot, input)
        await fs.mkdir(directory, { recursive: true, mode: 0o700 })
      }
      if (command === 'start') await this.persistStudy(input, condition, studyName, plan)
      // Close the browser trace first, so StudyTrace's timeline includes it when it finalizes the session.
      let browserWarning = ''
      if ((command === 'stop' || command === 'recover') && this.browser.watching) {
        await this.browser.stopWatch().catch((error) => { browserWarning = `\nWARNING: Browser capture: ${String(error)}\n` })
      }
      if (command === 'stop' || command === 'recover') {
        for (const problem of await this.browser.recorders.stop()) browserWarning += `\nWARNING: ${problem}\n`
      }
      await this.execute(command, args,
        command === 'start' && (input.browserCapture || recorders.length) ? input : undefined)
      if (command === 'preflight' && input.browserCapture && this.activity) {
        try {
          await this.browser.checkReady()
          this.activity.output += '\nStudyBrowser and the study page are ready.\n'
        } catch (error) {
          this.activity.output += '\nCheck failed: ' + String(error) + '\n'
          this.activity.exitCode = 1
        }
        this.publish()
      }
      if (command === 'start' && this.activity?.exitCode !== 0) await this.browser.recorders.stop()
      // StudyCode asks in VS Code before it follows. If nobody answers, the recorder's health says so after 15 s.
      if (command === 'start' && this.activity?.exitCode === 0 && input.vscode) {
        void shell.openExternal(`vscode://idreesrazak.studycode/follow?session=${encodeURIComponent(await studyDirectory(this.recordingsRoot, input))}`)
          .catch(() => {})
      }
      if (command === 'start' && input.browserCapture) {
        const status = this.browser.snapshot()
        if (this.activity?.exitCode !== 0 && this.browser.watching) {
          await this.browser.stopWatch().catch(error => {
            if (this.activity) this.activity.output += '\nChrome cleanup failed. ' + String(error)
          })
        }
        if (!status.watching || status.error || (input.browserReplay && !status.replay)) toFront(this.win)
      }
      if (browserWarning && this.activity) {
        this.activity.output += browserWarning
        this.publish()
      }
      if (command === 'calibrate' && this.activity?.exitCode === 0) await this.persistStudy(input, condition, studyName, plan)
      await this.updateReservation()
      if (command === 'stop' || command === 'recover') await this.persistWarnings(input, command)
      return await this.snapshot()
    } finally {
      if (runtime) await fs.rm(runtime, { recursive: true, force: true }).catch(console.error)
      if (hidden && (command === 'stop' || this.activity?.exitCode !== 0 || !this.reserved)) toFront(this.win)
      if (!this.reserved) this.releaseDisplay()
      this.operation = false
    }
  }

  answerQuestionnaire(input: StudyInput, answer: QuestionnaireAnswer): Promise<StudySnapshot> {
    return this.alone(async () => {
      const directory = await studyDirectory(this.recordingsRoot, input)
      const sessions = await listStudySessions(this.recordingsRoot)
      const session = sessions.find((row) => row.participant === input.participant && row.session === input.session)
      if (session?.stage === 'interrupted') throw new Error('Recover the recording first.')
      const moment = session?.stage === 'saved' ? 'after' : session?.stage === 'recording' ? 'during' : 'before'
      let { plan, condition } = session ?? { plan: undefined, condition: null }
      if (moment === 'before') {
        plan = input.plan ? checkedPlan(input.plan) : undefined
        condition = studyCondition(input.condition, plan)
        if (!plan) throw new Error('This study asks no questionnaires.')
        if (input.role !== undefined && !['pilot', 'participant'].includes(input.role)) throw new Error('Invalid recording role.')
        checkAssignment(plan, input.taskId, condition)
        if (session) checkSameAssignment(session, input, condition, plan)
      }
      const survey = asksIn(plan, sessions, { ...input, taskId: session?.taskId ?? input.taskId, role: session?.role ?? input.role, condition }, moment).find((item) => item.id === answer?.id)
      if (!survey) throw new Error('This session does not ask that questionnaire now.')
      if (session?.questionnaires?.find((item) => item.id === survey.id)?.state === 'answered') {
        throw new Error(`“${survey.title}” is already answered.`)
      }
      const given = answer.responses === null ? {} : checkedResponses(survey, answer.responses)
      if (!given) throw new Error('An answer doesn’t fit its question.')
      // Nothing answered is the same as leaving it out.
      const responses = Object.keys(given).length ? given : null
      if (!session) {
        await fs.mkdir(directory, { recursive: true, mode: 0o700 })
        await this.persistStudy(input, condition, plan?.title, plan)
      }
      const spoken = input.language ?? session?.language
      const language = spoken && survey.translations?.[spoken] ? spoken : survey.language
      const checks = questionsOf(survey).some((question) => question.attention)
      await this.writeAnswer(directory, input, survey, !responses ? 'survey_skipped' : moment === 'before' ? 'pre_task_covariate' : 'survey_response', {
        ...language ? { language } : {},
        ...responses ? { responses, msToComplete: Math.max(0, Math.round(Number(answer.msToComplete)) || 0), score: score(survey, responses),
          ...survey.scoring === 'scales' ? { scores: scores(survey, responses) } : {}, ...checks ? { checksMissed: missedChecks(survey, responses).length } : {},
          ...isRandom(survey) ? { order: questionsOf(shuffled(survey, seedOf(survey, input))).map(({ id }) => id) } : {} } : {}
      })
      return await this.snapshot()
    })
  }

  /** Over the participant's whole display while they answer. During a recording also in front of what they work with, and
   *  away again, so that they are back in it. */
  cover(on: boolean, during: boolean): void {
    if (on) {
      this.stood = this.win.getBounds()
      toParticipant(this.win)
      if (during) toFront(this.win)
    } else if (during) aside(this.win)
    this.win.setSimpleFullScreen(on && !this.win.isFullScreen())
    if (!on && this.stood) this.win.setBounds(this.stood)
  }

  /** Start Chrome capture and the connected recorders the participant agreed to, before the start flash. */
  private async armCapture(input: StudyInput): Promise<void> {
    if (input.browserCapture) await this.startBrowserCapture(input)
    if (!input.recorders?.length) return
    const problems = await this.browser.recorders.start({
      root: this.recordingsRoot, participant: input.participant, session: input.session,
      condition: input.condition ?? '', taskId: input.taskId ?? ''
    }, input.recorders)
    if (problems.length) throw new Error(problems.join(' '))
  }

  private async startBrowserCapture(input: StudyInput): Promise<void> {
    await this.browser.startWatch(input, this.recordingsRoot, {
      domReplay: input.browserReplay === true,
      consent: input.consent === true
    })
    const status = this.browser.snapshot()
    if (!status.connected || !status.watching || status.error || (input.browserReplay && !status.replay)) {
      throw new Error(status.error || 'Requested Chrome capture is unavailable.')
    }
  }

  setExtensions(names: unknown): Promise<StudySnapshot> {
    return this.alone(async () => {
      await this.savePreferences({ ...this.preferences, extensions: extensionsIn(names) })
      return this.snapshot()
    })
  }

  copyBrowserToken(): void {
    clipboard.writeText(this.browser.tokenValue)
  }

  async openBrowserExtension(): Promise<void> {
    const error = await shell.openPath(this.browser.extensionPathValue)
    if (error) throw new Error(error)
  }

  async dispose(): Promise<void> {
    await this.browser.dispose()
  }

  private async persistStudy(input: StudyInput, condition: string | null, studyName: string | undefined, plan: StudyInput['plan']): Promise<void> {
    const directory = await studyDirectory(this.recordingsRoot, input)
    const stat = await fs.stat(directory).catch(() => null)
    if (!stat?.isDirectory()) throw new Error('Session folder is missing.')
    try {
      const browser = input.browserCapture === true
      const metadata = {
        participant: input.participant, session: input.session, studyName, studyId: plan?.local ? undefined : plan?.studyId,
        plan: plan && ownPlan(plan, input.participant), taskId: plan ? input.taskId || undefined : undefined, condition, role: input.role,
        language: plan && languagesIn(plan).includes(input.language ?? '') ? input.language : undefined,
        place: plan?.participants?.places?.includes(input.place ?? '') ? input.place : undefined,
        requested: {
          browser, replay: browser && !!input.browserReplay, codegrits: !!input.codegrits && (input.gaze ?? 'tobii') === 'tobii',
          gaze: input.gaze ?? 'tobii',
          gazeRateHz: (input.gaze ?? 'tobii') === 'tobii' ? input.gazeRateHz ?? undefined : undefined,
          agents: input.agents, vscode: input.vscode
        },
        consent: input.consent === true,
        savedAt: new Date().toISOString()
      }
      await writeWhole(join(directory, ASSIGNMENT), JSON.stringify(metadata, null, 2))
    } catch (error) {
      throw new Error(`Could not save the study details. ${String(error)}`)
    }
  }

  private async persistWarnings(input: StudyInput, command: 'stop' | 'recover'): Promise<void> {
    if (!this.activity || (this.activity.exitCode !== 0 && !(command === 'stop' && this.activity.exitCode === 2))) return
    const warnings = this.activity.output.split(/\r?\n/).flatMap((line) =>
      line.startsWith('WARNING: ') ? [line.slice('WARNING: '.length)] : []
    )
    if (!warnings.length) return
    const directory = await studyDirectory(this.recordingsRoot, input)
    try {
      await writeWhole(join(directory, 'studygaze-finalization.json'), JSON.stringify({ warnings }, null, 2))
      this.activity.exitCode = 0 // the session's page says them
      this.publish()
    } catch (error) {
      this.activity.output += `\nCould not save the warnings to the session folder. ${String(error)}\n`
      this.activity.exitCode = 2
      this.publish()
    }
  }

  private publish(): void {
    broadcast('study:activity', this.activity)
  }

  private async execute(command: StudyCommand, args: string[], browserInput?: StudyInput): Promise<void> {
    const activity: StudyActivity = {
      command, output: '', running: true, exitCode: null, prompt: null, cancelled: false
    }
    this.activity = activity
    this.publish()
    const entrypoint = bridgeCommands.includes(command) ? [this.bridgePath] : ['-m', 'studytrace.cli']
    const env = this.pythonEnv()
    if (browserInput) env.STUDYGAZE_ARM_BROWSER = '1'
    else delete env.STUDYGAZE_ARM_BROWSER
    const { python, args: all } = command === 'add-eye-tracking' ? await this.recorder.adding()
      : { python: this.recorder.python, args: ['-u', ...entrypoint, ...args] }
    const packages = command === 'add-eye-tracking' ? await this.recorder.size() : 0
    const child = spawn(python, all, { cwd: this.recorder.home, env })
    this.process = child

    const append = (text: string): void => {
      activity.output = (activity.output + text).slice(-48_000)
        .replace('STUDYGAZE_ARM_BROWSER', browserInput?.browserCapture ? 'Connecting Chrome…' : 'Starting connected recorders…')
      if (!activity.cancelled && /Recalibrate\? \[Y\/n\] $/.test(activity.output)) activity.prompt = 'recalibrate'
      if (!activity.cancelled && /Validate again\? \[Y\/n\] $/.test(activity.output)) activity.prompt = 'validate'
      this.publish()
    }
    for (const stream of [child.stdout, child.stderr]) {
      stream.setEncoding('utf8')
      const says = packages ? progress(packages) : (text: string) => text
      stream.on('data', (text: string) => append(says(text)))
    }
    let browserStartup: Promise<void> | undefined
    let stdout = ''
    if (browserInput) child.stdout.on('data', (text: string) => {
      stdout = (stdout + text).slice(-4096)
      if (browserStartup || activity.cancelled || !/(^|\n)STUDYGAZE_ARM_BROWSER\r?\n/.test(stdout)) return
      browserStartup = this.armCapture(browserInput).then(() => {
        if (!child.stdin.destroyed) child.stdin.end('BROWSER_READY\n')
      }).catch(error => {
        append((browserInput.browserCapture ? '\nChrome startup failed. ' : '\nRecorder startup failed. ') + String(error) + '\n')
        if (!child.stdin.destroyed) child.stdin.end('ABORT\n')
      })
    })
    child.stdin.on('error', (error) => append(`\n${error.message}\n`))
    activity.exitCode = await new Promise<number>((resolve) => {
      child.on('error', (error) => append(`\n${error.message}\n`))
      child.once('close', (code) => resolve(code ?? 1))
    })
    await browserStartup
    // Used once here, so that nobody waits for that in front of the first calibration.
    if (packages && activity.exitCode === 0) {
      append('Checking it\n')
      await exec(python, ['-c', 'import I2MC, titta; from psychopy import event, visual'], { env, timeout: FIRST_USE_MS })
        .then(() => this.recorder.added(), (error) => {
          append(`ERROR: Eye tracking was added but doesn’t start. ${String(error.stderr).trim().split('\n').at(-1)}\n`)
          activity.exitCode = 1
        })
    }
    this.process = null
    activity.running = false
    activity.prompt = null
    this.publish()
  }

  answer(retry: boolean): void {
    if (!this.process || !this.activity?.prompt || typeof retry !== 'boolean') throw new Error('There is no calibration prompt to answer.')
    this.activity.prompt = null
    // input() prints no newline when it prompts through pipes.
    this.activity.output += retry ? 'Yes\n' : 'No\n'
    this.process.stdin.write(retry ? 'y\n' : 'n\n')
    this.publish()
  }

  cancel(): void {
    if (!this.process || !this.activity || !CANCELLABLE_STUDY_COMMANDS.includes(this.activity.command)) {
      throw new Error('This study action is not cancellable.')
    }
    if (this.process.kill('SIGINT')) {
      this.activity.cancelled = true
      this.activity.prompt = null
      this.publish()
    }
  }

  register(): () => void {
    const publishDisplay = (): void => broadcast('study:display-changed')
    screen.on('display-added', publishDisplay)
    screen.on('display-removed', publishDisplay)
    screen.on('display-metrics-changed', publishDisplay)
    const handlers: Record<string, (...args: any[]) => unknown> = {
      'open-study': (folder) => this.openStudy(folder),
      'open-example': () => this.openExample(),
      'new-study': (fromProtocol) => this.newStudy(fromProtocol === true),
      'rename-study': (name) => this.renameStudy(name),
      'remove-study': () => this.removeStudy(),
      'show-study': () => this.showStudy(),
      'study-menu': (at) => this.studyMenu(at),
      'save-setup': (setup) => this.saveSetup(setup),
      'import-schedule': () => this.importSchedule(),
      'add-pictures': () => this.addPictures(),
      'show-pictures': (pictures, ids) => this.showPictures(pictures, ids),
      pictures: () => this.showing,
      'picture-shown': (time, file, place) => this.pictureShown(time, file, place),
      'picture-rated': (file, survey, question, rating) => this.pictureRated(file, survey, question, rating),
      'picture-areas': (folder, next) => this.pictureAreas(folder, next),
      'picture-results': (folder) => this.pictureResults(folder),
      'page-results': () => this.pageResults(),
      'detect-fixations': () => this.detectFixations(),
      'receive-study': (link) => this.receiveStudy(String(link)),
      'import-protocol': () => this.importProtocol(),
      displays: () => this.displays(),
      snapshot: () => this.snapshot(),
      health: (ids) => this.health(ids),
      overview: (ids) => this.overview(ids),
      areas: (ids, next) => this.areas(ids, next),
      'copy-areas': (from, to) => this.copyAreas(from, to),
      'save-picture': (name, png) => this.savePicture(String(name), png),
      tracker: (refresh) => this.tracker(refresh === true),
      'choose-agent-folder': () => this.chooseAgentFolder(),
      'open-settings': () => this.app.settings?.(),
      'open-config': () => this.openConfig(),
      run: (command, input) => this.run(command, input),
      answer: (retry) => this.answer(retry),
      cancel: () => this.cancel(),
      'trash-session': (ids) => this.trashSession(ids),
      exclude: (ids, reason) => this.exclude(ids, reason),
      'show-session': (ids) => this.showSession(ids),
      'answer-questionnaire': (input, answer) => this.answerQuestionnaire(input, answer),
      cover: (on, during) => this.cover(on === true, during === true),
      'enter-results': (ids, results) => this.enterResults(ids, results),
      'export-study': () => this.exportStudy(),
      'export-prompts': () => this.exportPrompts(),
      'import-results': () => this.importResults(),
      'import-trials': () => this.importTrials(),
      'export-for-studyloop': () => this.exportForStudyLoop(),
      'set-extensions': (names) => this.setExtensions(names),
      'copy-browser-token': () => this.copyBrowserToken(),
      'open-browser-extension': () => this.openBrowserExtension()
    }
    for (const [name, handler] of Object.entries(handlers)) ipcMain.handle(`study:${name}`, (_, ...args) => handler(...args))
    return () => {
      screen.removeListener('display-added', publishDisplay)
      screen.removeListener('display-removed', publishDisplay)
      screen.removeListener('display-metrics-changed', publishDisplay)
      for (const name of Object.keys(handlers)) ipcMain.removeHandler(`study:${name}`)
      this.releaseDisplay()
    }
  }
}
