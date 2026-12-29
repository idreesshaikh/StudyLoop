import type { Pictures, StudyPlan } from './protocol'
import type { Rated, Responses, SessionQuestionnaire } from './questionnaires'
import type { StudySetup } from './setup'

interface StudyContext {
  role?: 'pilot' | 'participant'
  studyName?: string
  plan?: StudyPlan
  taskId?: string
}

export interface StudyIds {
  participant: string
  session: string
}

/** Where gaze comes from: a Tobii eye tracker, or nowhere (screen only). */
export type GazeSource = 'tobii' | 'none'
type VideoQuality = '720p' | '1080p' | 'native'

export interface StudyInput extends StudyIds, StudyContext {
  distanceCm: number | null
  codegrits: boolean
  /** The participant agreed to the browser recording and the connected recorders used here. */
  consent?: boolean
  agents?: boolean
  /** Set by the main process from the saved task folder; the renderer's value is ignored. */
  agentProject?: string
  vscode?: boolean
  gaze?: GazeSource
  /** Tobii sampling rate in Hz; unset keeps the rate Titta sets for the tracker's model. */
  gazeRateHz?: number | null
  displayIndex?: number | null
  condition?: string | null
  browserCapture?: boolean
  browserReplay?: boolean
  /** Connected recorders the participant agreed to, by recorder name. */
  recorders?: string[]
  /** What the participant is asked in, such as "de". */
  language?: string
  /** Where the session is, in a study that runs in several places. */
  place?: string
}

/** A recorder connected through the browser bridge, described by its recorder.json. */
export interface ConnectedRecorder {
  recorder: string
  title: string
  version: string
  captures: string[]
  content: 'metadata-only' | 'redacted' | 'full'
  recording: boolean
  events: number
  lastEventAt: number | null
  /** Disconnected during the recording; its file waits for it to come back. */
  away?: boolean
}

/** A recorder folder of a saved session, read from its recorder.json. */
export interface SessionRecorder {
  folder: string
  title: string
  events: number
}

export interface BrowserCaptureStatus {
  connected: boolean
  watching: boolean
  port: number
  token: string
  extensionPath: string
  extensionVersion: string | null
  /** Chrome runs an older StudyBrowser than this app comes with, which misses what is new. */
  outdated: boolean
  siteAccess: boolean
  watchId: string | null
  events: number
  replay: boolean
  replayEvents: number
  prompts: number
  responses: number
  /** Set when an AI chat page's layout was not recognised, so its transcript is missing. */
  chatWarning: string | null
  lastEventAt: number | null
  error: string | null
  /** The websites it may record: the open study's. */
  allowlist: string[]
  /** Other recorders connected through the same local socket. */
  recorders: ConnectedRecorder[]
}

interface BrowserCaptureSummary {
  events: number
  replayEvents: number
  prompts: number
  responses: number
  startedAt: string | null
  endedAt: string | null
  error: string | null
  replayError: string | null
  /** The websites it was recorded on. */
  sites?: string[]
}

export type StudyCommand =
  | 'preflight' | 'smoke' | 'calibrate' | 'start' | 'stop'
  | 'validate' | 'recover' | 'replay' | 'fixations' | 'import-codegrits' | 'check-accuracy' | 'add-eye-tracking'

export const CANCELLABLE_STUDY_COMMANDS: readonly StudyCommand[] = [
  'preflight', 'smoke', 'calibrate', 'validate', 'replay', 'fixations', 'add-eye-tracking'
]

export interface StudyEyeMetrics {
  accuracyDeg: number | null
  precisionDeg: number | null
  lossPct: number | null
}

export interface StudyCalibration {
  accepted: boolean
  /** False for records that hold Titta's own precision figure, which is not RMS-S2S: their precision is left out. */
  standardPrecision: boolean
  displayName: string | null
  distanceCm: number | null
  attempts: number | null
  /** The accuracy it was accepted by. */
  limitDeg?: number | null
  left: StudyEyeMetrics
  right: StudyEyeMetrics
  regions: Record<string, number>
  savedTrackerCalibration: boolean
}

/** One accuracy check made during recording (StudyTrace's accuracy_checks.jsonl): per eye, the mean accuracy over the
 * validation targets; null for an eye without gaze. */
export interface StudyAccuracyCheck {
  shownAt: number | null
  /** When the last target went away. */
  endedAt?: number | null
  leftDeg: number | null
  rightDeg: number | null
}

export type StudyArtifact = 'vscode' | 'folder' | 'screen' | 'gaze' | 'codegrits' | 'timeline' | 'replay' | 'fixations' | 'alignment' | 'browser' | 'browser-replay' | 'ai-transcript' | 'agent-transcript'

export const NO_AGENT_FOLDER = 'Choose the folder coding agents run in, or turn them off.'

/** Why a session is left out of the analysis: what eye-tracking studies report. The first two need gaze. */
export const EXCLUSIONS = ['too much gaze lost', 'inaccurate calibration', 'technical problem', 'instructions not followed', 'not finished', 'another reason'] as const
export type Exclusion = typeof EXCLUSIONS[number]

export interface StudySession extends StudyIds, StudyContext {
  simulated?: boolean
  /** Left out of the analysis by the researcher, and why. */
  excluded?: string
  requested?: { browser: boolean; replay: boolean; codegrits: boolean; gaze?: GazeSource; gazeRateHz?: number; videoQuality?: VideoQuality; agents?: boolean; vscode?: boolean }
  stage: 'prepared' | 'recording' | 'interrupted' | 'saved'
  startupFailed?: boolean
  condition: string | null
  /** The language the participant was asked in, where the study has several. */
  language?: string
  /** Where it was, where the study runs in several places. */
  place?: string
  timestamp: number
  durationMs: number | null
  calibration: StudyCalibration | null
  validation: StudyCalibration | null
  accuracyChecks: StudyAccuracyCheck[]
  gaze: { limitPct?: number | null; samples: number | null; lossPct: number | null; rateHz: number | null } | null
  /** What `studytrace fixations` found (derived/fixations.json, with its CSV); null before it has run. `outOfDate`:
   * CodeGRITS was aligned after they were detected, so their code lines are missing or misplaced. `precisionDeg` is
   * the fixations' median RMS-S2S, from the mean of the eyes found, as I2MC computes it. */
  fixations: { count: number; medianMs: number | null; precisionDeg: number | null; outOfDate: boolean; /** Web pages whose parts they were given. */ pages: number } | null
  /** When its trials were imported or shown (Unix ms); absent without any. */
  trials?: number
  /** How many of the study's pictures it has shown; absent in a study without pictures. */
  pictures?: number
  /** The measured errors the ring in the gaze video shows, in order of time; empty without a ring. */
  ringDeg: number[]
  codegritsRuns: number
  codegritsEnabled: boolean
  browser: BrowserCaptureSummary | null
  artifacts: StudyArtifact[]
  /** Recorder folders that follow the recorder contract, other than the built-in ones. */
  recorders: SessionRecorder[]
  /** What the participant is asked in this condition; absent when StudyGaze asks nothing. */
  questionnaires?: SessionQuestionnaire[]
  /** What the researcher has entered about it so far. */
  results?: Responses
  warnings: string[]
}

export interface StudyHealth {
  running: boolean
  ok: boolean
  problems: string[]
  samplesSaved: number | null
  /** Every recorder process has exited without a stop: the session needs recovering, not stopping. */
  exited?: boolean
  /** Minutes of recording before stopping could no longer save the screen video; null until its rate is known. */
  diskMinutesLeft?: number | null
  /** Times the tracker found no eyes for a minute or more, and the newest one (Unix ms); null before the first. */
  away?: { count: number; lastFrom: number | null; lastTo: number | null } | null
}

/** A finished session over time, from `studytrace session-overview`: times and counts, never text. Every time is in ms
 * from the session's start. */
export interface SessionOverview {
  durationMs: number
  /** The length of one step of `gaze` and `typing`. */
  stepMs: number
  /** When the video's first frame was taken; not `measured` until a replay has found the sync flash. */
  video: { startMs: number; measured: boolean }
  /** Most used first. */
  apps: { name: string; ms: number; lossPct: number | null; spans: [number, number][] }[]
  /** What an experiment's script wrote down as shown, by name; empty without one. */
  trials: { name: string; spans: [number, number][] }[]
  /** The share of gaze samples with an eye, 0 to 1; null where no samples were recorded. Empty without gaze. */
  gaze: (number | null)[]
  /** Editor events with typing; empty when no editor was recorded. */
  typing: number[]
  /** When the participant prompted an AI, an agent used a tool, and an inline suggestion was accepted. */
  prompts: number[]
  tools: number[]
  accepted: number[]
  /** What is missing, damaged or at odds in its files. */
  problems: string[]
}

/** A place on the screen or a picture, as shares of its width and height. */
export interface Box { x: number; y: number; width: number; height: number }

/** A rectangle drawn on a session's video, as shares of the screen, or on one of the study's pictures, as shares of that.
 * Two with one name are one area that moved. */
export interface Area extends Box {
  name: string
  /** From the session's start; without them it is there from the start, to the end. */
  from_ms?: number
  to_ms?: number
  /** It counts only while this app is looked at. */
  app?: string
  /** It counts only in the trials of this name; without it, one on a picture is on every picture. */
  trial?: string
}

/** Whether a session's fixations are still to be found before its areas can be measured. */
export const lacksFixations = ({ artifacts, fixations }: StudySession): boolean =>
  artifacts.includes('gaze') && (!fixations || fixations.outOfDate)

/** What was looked at in an area. Times are in ms, spans from the session's start. */
export interface AreaResult {
  name: string
  ms: number
  /** With the area smaller, and larger, by the measured gaze error; null when none was measured. */
  lowMs: number | null
  highMs: number | null
  fixations: number
  visits: [number, number][]
  shown: [number, number][]
  /** Its fixations: where, as shares of the screen, how long, when and on which app. */
  points: [x: number, y: number, ms: number, at: number, app: string][]
  /** The measured gaze error as shares of the screen's width and height; null when none was measured. */
  spread: [number, number] | null
}

export interface SessionAreas {
  areas: Area[]
  results: AreaResult[]
  /** Why the areas can't be measured. */
  problem: string | null
  /** While this session has none: the one of the same task whose areas can be copied. */
  other: StudyIds | null
  /** How many other sessions of its task and condition can take its areas. */
  takers: number
}

/** What one session looked at on one picture: where, as shares of the picture, how long, and when since it appeared. */
export interface Look {
  points: [x: number, y: number, ms: number, at: number][]
  /** The measured gaze error as shares of the picture's width and height; null when none was measured. */
  spread: [number, number] | null
  /** How it was rated, by questionnaire and question: "statements/i_like_it". */
  ratings: Record<string, number>
}

/** A heading, paragraph, list item, table row, code block or picture of a web page, and for each session that had it on
 * the page how long it was in view and looked at. The session is its place in the page's `conditions`. */
export interface PagePart {
  /** The headings above it, joined by " › "; a heading's own is the last. */
  section: string
  kind: 'heading' | 'text' | 'list' | 'table' | 'code' | 'picture'
  text: string
  looks: [session: number, shownMs: number, ms: number][]
}

export interface PageResults {
  pages: { page: string; /** Of each session that opened it. */ conditions: (string | null)[]; parts: PagePart[] }[]
  /** What was left out, and why. */
  notes: string[]
}

/** What everyone looked at on the study's pictures, each by its name in the data. */
export interface PictureResults {
  sessions: (StudyIds & { condition: string | null; pictures: Record<string, Look> })[]
  /** Which sessions were left out, and why. */
  notes: string[]
}

export interface StudyActivity {
  command: StudyCommand
  output: string
  running: boolean
  exitCode: number | null
  prompt: 'recalibrate' | 'validate' | null
  cancelled: boolean
}

/** The eye tracker on this Mac, read without changing it. */
export interface StudyTracker {
  status: 'found' | 'missing' | 'simulated' | 'error'
  model: string | null
  serial: string | null
  /** The rate the tracker runs at now. */
  frequencyHz: number | null
  /** Every rate the tracker offers, ascending. */
  frequencies: number[]
  /** The rate Titta calibrates this model at; null when Titta has no settings for it. */
  defaultHz: number | null
  /** Why the tracker cannot be used, or null. */
  message: string | null
}


/** The study the window is in. Its folder holds its participants' folders and nobody else's. */
export interface OpenStudy {
  folder: string
  name: string
  plan?: StudyPlan
  /** Why its study.json or protocol can't be read. Nothing is recorded until it can: a session keeps the protocol it had. */
  problem?: string
}

export interface StudySnapshot {
  /** Whether this Mac has the eye-tracking part, which calibrates, records gaze and finds fixations. */
  eyeTracking: boolean
  /** The EXTENSIONS switched on in Settings, which every study's Setup offers. */
  extensions: string[]
  /** Null until a study is opened: no session is read or shown outside its study. */
  study: OpenStudy | null
  /** The folder this study's participants run coding agents in, whose agent logs are imported after stop. */
  agentProject: string | null
  sessions: StudySession[]
  activity: StudyActivity | null
  browser: BrowserCaptureStatus
  /** Set when StudyGaze was opened with STUDYTRACE_SIMULATE: the gaze source it replays, or 'synthetic'. */
  simulated?: string | null
}

export interface StudyDisplay {
  index: number
  name: string
  width: number
  height: number
  isMain: boolean
  physicalMm: [number, number] | null
}

/** One questionnaire as the participant left it: null responses mean they chose not to answer. */
export interface QuestionnaireAnswer {
  id: string
  responses: Responses | null
  msToComplete: number
}

export interface StudyApi {
  /** One of the known studies or, without a folder, one the researcher chooses. Null when they cancel. */
  openStudy: (folder?: string) => Promise<StudySnapshot | null>
  /** A study of made-up people with finished sessions, to look around in. */
  openExample: () => Promise<StudySnapshot>
  /** Asks for a name and a place and makes the folder; from a StudyLoop protocol when asked for one first. */
  newStudy: (fromProtocol: boolean) => Promise<StudySnapshot | null>
  renameStudy: (name: string) => Promise<StudySnapshot>
  /** Takes the open study off the list. Its folder stays where it is. */
  removeStudy: () => Promise<StudySnapshot>
  showStudy: () => Promise<void>
  /** The Mac's own menu under the study's name. What is chosen arrives as a command. */
  studyMenu: (at: { x: number; y: number }) => Promise<void>
  /** Makes the open study's plan from its Setup page. */
  saveSetup: (setup: StudySetup) => Promise<void>
  /** The researcher's own schedule, from a file they choose. Null when cancelled. */
  importSchedule: () => Promise<StudySetup['table']>
  /** Copies pictures the researcher chooses into the study. Null when cancelled. */
  addPictures: () => Promise<Pick<Pictures, 'folder' | 'files'> | null>
  /** Shows them on the participant's screen until the last one is over or Esc is pressed. For a session that records,
   * those it hasn't shown yet, and it keeps when each appeared; otherwise it is a look at them that saves nothing. */
  showPictures: (pictures: Pictures, ids?: StudyIds) => Promise<StudySnapshot>
  /** For the window that shows them: which, in what order, what each is rated with, and when each was there; null when it had gone. */
  pictures: () => Promise<Pick<Pictures, 'folder' | 'files' | 'seconds'> & { statements: Rated[]; begin: string }>
  pictureShown: (time: number, file: string | null, place: Box | null) => Promise<void>
  pictureRated: (file: string, survey: string, question: string, rating: number) => Promise<void>
  /** The areas drawn on the study's pictures in this folder; `next` replaces them first. */
  pictureAreas: (folder: string, next?: Area[]) => Promise<Area[]>
  pictureResults: (folder: string) => Promise<PictureResults>
  /** What everyone looked at on the web pages the study recorded, the one most of them opened first. */
  pageResults: () => Promise<PageResults>
  /** Finds the fixations of every session that still lacks them. */
  detectFixations: () => Promise<StudySnapshot>
  /** Reads a protocol into the open study. Null when the researcher cancels. */
  importProtocol: () => Promise<StudySnapshot | null>
  /** A study that StudyLoop on this computer hands over with a link. */
  receiveStudy: (link: string) => Promise<StudySnapshot | null>
  displays: () => Promise<StudyDisplay[]>
  onDisplayChange: (callback: () => void) => () => void
  snapshot: () => Promise<StudySnapshot>
  health: (ids: StudyIds) => Promise<StudyHealth>
  /** The finished session over time; null when it has no known length. */
  overview: (ids: StudyIds) => Promise<SessionOverview | null>
  /** The areas drawn on a session's video and what was looked at in them; `next` replaces them first. */
  areas: (ids: StudyIds, next?: Area[]) => Promise<SessionAreas>
  /** Copies a session's areas to another, or without one to every session that can take them. A receipt, or null. */
  copyAreas: (from: StudyIds, to?: StudyIds) => Promise<string | null>
  /** Saves a PNG where the researcher chooses. A receipt, or null when cancelled. */
  savePicture: (name: string, png: Uint8Array) => Promise<string | null>
  /** The connected eye tracker; refresh looks again instead of answering from the last look. */
  tracker: (refresh?: boolean) => Promise<StudyTracker>
  chooseAgentFolder: () => Promise<StudySnapshot>
  openSettings: () => Promise<void>
  openConfig: () => Promise<void>
  run: (command: StudyCommand, input: StudyInput) => Promise<StudySnapshot>
  answer: (retry: boolean) => Promise<void>
  cancel: () => Promise<void>
  /** Asks first. The session's folder goes to the Mac's Trash, from which it can be put back. */
  trashSession: (ids: StudyIds) => Promise<StudySnapshot>
  exclude: (ids: StudyIds, reason: Exclusion | null) => Promise<StudySnapshot>
  showSession: (ids: StudyIds) => Promise<void>
  /** Saves a participant's answers in the session folder; before a session's first recording it also makes the folder. */
  answerQuestionnaire: (input: StudyInput, answer: QuestionnaireAnswer) => Promise<StudySnapshot>
  /** Whether questionnaires fill the screen. While it records the window comes to the front for them and goes away again. */
  cover: (on: boolean, during: boolean) => Promise<void>
  /** All of a finished session's results, each time one is entered, corrected or taken out. */
  enterResults: (ids: StudyIds, results: Responses) => Promise<void>
  /** Every finished participant session of the open study as tables, with a codebook and a methods draft, in a new folder.
   * This and the next four return what was done, or null when cancelled. */
  exportStudy: () => Promise<string | null>
  /** What participants asked an AI, each prompt with its answer in a row of one table. */
  exportPrompts: () => Promise<string | null>
  /** Results from a table, entered into the sessions it names once the researcher agrees. */
  importResults: () => Promise<string | null>
  /** Trials an experiment's script wrote down, each given to the session it falls in; says how many. */
  importTrials: () => Promise<string | null>
  /** Every finished session of the open study in one StudyLoop file. Asks who was a pilot when a recording doesn't say. */
  exportForStudyLoop: () => Promise<string | null>
  setExtensions: (names: string[]) => Promise<StudySnapshot>
  copyBrowserToken: () => Promise<void>
  openBrowserExtension: () => Promise<void>
  onActivity: (callback: (activity: StudyActivity | null) => void) => () => void
  onBrowserStatus: (callback: (status: BrowserCaptureStatus) => void) => () => void
  onCommand: (callback: (command: MenuCommand, folder?: string) => void) => () => void
}

/** What a menu asks the window to do. */
export type MenuCommand = 'new-session' | 'setup' | 'find' | 'open-example' | 'new-study' | 'new-study-from-protocol' | 'receive-study' | 'open-study' | 'rename-study' |
  'import-protocol' | 'import-trials' | 'import-results' | 'show-study' | 'remove-study' | 'export-study' | 'export-prompts' | 'export-for-studyloop'

export const PARTICIPANT_ID = /^P[0-9]{2,}$/
export const SESSION_ID = /^S[0-9]{2,}$/

/** StudyLoop gives pilots P901 to P999, so they use up no place in the study. */
export const isPilotId = (id: string): boolean => /^P0*9(?!00$)[0-9]{2}$/.test(id.trim().toUpperCase())

/** StudyLoop's spelling of a participant ID. P07 and P007 are the same participant, written P07. */
export function studyLoopParticipant(id: string): string {
  // The digits as text: a JavaScript number would round a long one, and StudyLoop's are exact integers.
  return PARTICIPANT_ID.test(id) ? `P${id.slice(1).replace(/^0+(?=\d)/, '').padStart(2, '0')}` : id
}

/** StudyTrace's mark on calibration records whose precision is RMS-S2S and STD as Niehorster et al. (2020) define them
 * (studytrace.calibration.PRECISION). Titta 2.2.2's own figures, in records without it, are not these measures. */
export const STANDARD_PRECISION = 'RMS-S2S and STD of the gaze direction per validation target (Niehorster et al., 2020, ' +
  'Eq. 1 and 2, doi:10.3758/s13428-020-01400-9), mean over targets'

/** Eye-to-screen distances StudyTrace accepts, in centimetres. A check on the unit: 650 (millimetres) or 0.65 (metres)
 * would scale every visual angle, and with it every accuracy figure and fixation threshold. */
export const VIEWING_DISTANCE_CM = { min: 20, max: 200 } as const

export function validViewingDistance(cm: unknown): cm is number {
  return typeof cm === 'number' && Number.isFinite(cm) && cm >= VIEWING_DISTANCE_CM.min && cm <= VIEWING_DISTANCE_CM.max
}

export function validStudyIds(ids: StudyIds): boolean {
  return Boolean(ids && typeof ids.participant === 'string' && typeof ids.session === 'string' &&
    PARTICIPANT_ID.test(ids.participant) && SESSION_ID.test(ids.session))
}
