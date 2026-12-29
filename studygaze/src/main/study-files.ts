import { constants as fsConstants, promises as fs } from 'node:fs'
import type { FileHandle } from 'node:fs/promises'
import { join, sep } from 'node:path'
import {
  PARTICIPANT_ID, SESSION_ID, STANDARD_PRECISION, studyLoopParticipant, validStudyIds,
  type SessionRecorder, type StudyAccuracyCheck, type StudyArtifact, type StudyCalibration, type StudyEyeMetrics, type StudyIds,
  type StudySession
} from '@shared/study'
import { BUILT_IN_FOLDERS, readManifest, reservedName } from '@shared/contract'

import { checkedPlan, picturesOf, SITE, withoutAi } from '@shared/protocol'
import { shownIn } from './pictures'
import { RESULTS, questionnairesFor, type Responses, type SessionQuestionnaire } from '@shared/questionnaires'
import { asksIn } from '@shared/schedule'

type JsonRecord = Record<string, unknown>

const artifactNames: Record<Exclude<StudyArtifact, 'folder'>, string[]> = {
  vscode: ['vscode/events.jsonl'],
  screen: ['screen.mov', 'screen.mp4', 'screen.m4v', 'screen.mkv'],
  gaze: ['gaze/gaze.h5'],
  codegrits: ['codegrits_raw'],
  timeline: ['derived/timeline.csv'],
  replay: ['derived/gaze-replay.mp4'],
  fixations: ['derived/fixations.csv'],
  alignment: ['derived/alignment_report.json'],
  browser: ['browser/events.jsonl'],
  'browser-replay': ['browser/replay.html'],
  'ai-transcript': ['browser/ai-transcript.md'],
  'agent-transcript': ['agent/transcript.md']
}

function record(value: unknown): JsonRecord {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as JsonRecord : {}
}

function number(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** Whether CodeGRITS was aligned after the fixations were detected, as StudyTrace's `fixations.out_of_date` decides:
 * their code lines were placed with an offset more than 0.01 ms from the alignment's, or they have none and the
 * alignment report is newer than them. */
async function fixationsOutOfDate(directory: string, report: JsonRecord, alignment: JsonRecord): Promise<boolean> {
  const offset = number(alignment.offset_ms)
  if (offset === null || typeof alignment.within_tolerance !== 'boolean') return false
  const placed = number(record(report.code).offset_ms)
  if (placed !== null) return Math.abs(placed - offset) > 0.01
  const [fixations, aligned] = await Promise.all(['derived/fixations.json', 'derived/alignment_report.json']
    .map((name) => fs.lstat(join(directory, name), { bigint: true }).catch(() => null)))
  return !!fixations?.isFile() && !!aligned?.isFile() && aligned.mtimeNs > fixations.mtimeNs
}

async function readJson(path: string): Promise<JsonRecord> {
  try {
    const stat = await fs.lstat(path)
    if (!stat.isFile() || stat.size > 2_000_000) return {}
    return record(JSON.parse(await fs.readFile(path, 'utf8')))
  } catch {
    return {}
  }
}

function eye(value: unknown, standardPrecision: boolean): StudyEyeMetrics {
  const raw = record(value)
  return {
    accuracyDeg: number(raw.accuracy_deg),
    precisionDeg: standardPrecision ? number(raw.precision_rms_s2s_deg) : null,
    lossPct: number(raw.data_loss_pct)
  }
}

function calibration(raw: JsonRecord): StudyCalibration | null {
  if (typeof raw.accepted !== 'boolean') return null
  const display = record(raw.display)
  const regions = Object.fromEntries(Object.entries(record(raw.regions)).flatMap(([name, value]) =>
    typeof value === 'number' && Number.isFinite(value) ? [[name, value]] : []
  ))
  const standardPrecision = record(raw.settings).precision === STANDARD_PRECISION
  return {
    accepted: raw.accepted,
    standardPrecision,
    displayName: typeof display.name === 'string' ? display.name : null,
    distanceCm: number(raw.viewing_distance_cm),
    attempts: number(raw.attempts),
    limitDeg: number(record(raw.settings).max_accuracy_deg),
    left: eye(raw.left, standardPrecision),
    right: eye(raw.right, standardPrecision),
    regions,
    savedTrackerCalibration: typeof record(raw.calibration_blob).sha256 === 'string'
  }
}

export async function studyDirectory(root: string, ids: StudyIds): Promise<string> {
  if (!validStudyIds(ids)) throw new Error('Use a participant ID like P01 and a session ID like S01.')
  const participant = join(root, ids.participant)
  const directory = join(participant, ids.session)
  const stats = await Promise.all([participant, directory].map((path) => fs.lstat(path).catch((error: NodeJS.ErrnoException) => {
    if (error.code === 'ENOENT') return null
    throw error
  })))
  if (stats.some((stat) => stat && !stat.isDirectory())) throw new Error('The session path must contain ordinary folders.')
  if (!stats[0]) {
    const same = studyLoopParticipant(ids.participant)
    // Any entry counts, a linked folder too: it still names this participant.
    const names = await fs.readdir(root).catch(() => [] as string[])
    const other = names.filter((name) => PARTICIPANT_ID.test(name)).sort().find((name) => studyLoopParticipant(name) === same)
    if (other) throw new Error(`This participant's sessions are in ${other}. Use ${other}.`)
  }
  return directory
}

export async function artifactPath(directory: string, artifact: StudyArtifact): Promise<string | null> {
  if (artifact === 'folder') {
    return (await fs.lstat(directory).catch(() => null))?.isDirectory() ? directory : null
  }
  if (artifact === 'browser') {
    const base = await fs.realpath(directory).catch(() => null)
    if (!base) return null
    const resolved = await fs.realpath(join(base, 'browser')).catch(() => null)
    if (!resolved?.startsWith(base + sep)) return null
    const directoryStat = await fs.stat(resolved).catch(() => null)
    const events = await fs.stat(join(resolved, 'events.jsonl')).catch(() => null)
    return directoryStat?.isDirectory() && events?.isFile() && events.size > 0 ? resolved : null
  }
  if (!Object.hasOwn(artifactNames, artifact)) return null
  const base = await fs.realpath(directory).catch(() => null)
  if (!base) return null
  for (const relative of artifactNames[artifact]) {
    const resolved = await fs.realpath(join(base, relative)).catch(() => null)
    if (!resolved?.startsWith(base + sep)) continue
    const stat = await fs.stat(resolved).catch(() => null)
    if (!stat) continue
    if (artifact === 'codegrits' ? stat.isDirectory() && ((await fs.readdir(resolved).catch(() => [])).length > 0)
      : stat.isFile() && stat.size > 0) return resolved
  }
  return null
}

/** The accuracy checks StudyTrace made during recording, one JSON line each; a torn or odd line is skipped. */
async function accuracyChecks(path: string): Promise<StudyAccuracyCheck[]> {
  try {
    const stat = await fs.lstat(path)
    if (!stat.isFile() || stat.size > 2_000_000) return []
    return (await fs.readFile(path, 'utf8')).split('\n').flatMap((line) => {
      let raw: unknown
      try { raw = JSON.parse(line) } catch { return [] }
      if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return []
      const row = raw as JsonRecord
      const [shown, ended] = Array.isArray(row.shown_unix_ms) ? [number(row.shown_unix_ms[0]), number(row.shown_unix_ms[1])] : [null, null]
      return [{ shownAt: shown, endedAt: ended, leftDeg: number(record(row.left).accuracy_deg), rightDeg: number(record(row.right).accuracy_deg) }]
    })
  } catch {
    return []
  }
}

export const QUESTIONNAIRES = 'questionnaires.jsonl'
/** What StudyGaze knows of a session: its participant, condition and task, whether it is left out, and what its results are called. */
export const ASSIGNMENT = 'studygaze-study.json'

/** The Study Event lines StudyGaze wrote when questionnaires were answered or skipped, in order. */
export async function questionnaireEvents(directory: string): Promise<{ type: string; id: string; score: number | null; responses: Responses }[]> {
  const path = join(directory, QUESTIONNAIRES)
  const stat = await fs.lstat(path).catch(() => null)
  if (!stat) return []
  if (!stat.isFile() || stat.size > 10_000_000) throw new Error(`${QUESTIONNAIRES} is linked or too large.`)
  return (await fs.readFile(path, 'utf8')).split('\n').filter(Boolean).map((line) => {
    const row = record(JSON.parse(line))
    const payload = record(row.payload)
    return { type: String(row.type), id: String(payload.instrumentId), score: number(payload.score), responses: record(payload.responses) as Responses }
  })
}

const NEWLINE = 10
const COUNT_CHUNK = 1024 * 1024

/** Count newline-delimited events without loading the whole file: multi-hour sessions write tens or hundreds of MB. */
async function lines(path: string): Promise<number | null> {
  let handle: FileHandle
  try {
    const stat = await fs.lstat(path)
    if (!stat.isFile()) return null
    handle = await fs.open(path, fsConstants.O_RDONLY | fsConstants.O_NOFOLLOW)
  } catch {
    return null
  }
  try {
    const buffer = Buffer.allocUnsafe(COUNT_CHUNK)
    let count = 0
    while (true) {
      const { bytesRead } = await handle.read(buffer, 0, buffer.length, null)
      if (!bytesRead) return count
      const chunk = buffer.subarray(0, bytesRead)
      for (let index = chunk.indexOf(NEWLINE); index !== -1; index = chunk.indexOf(NEWLINE, index + 1)) count++
    }
  } catch {
    return null
  } finally {
    await handle.close().catch(() => {})
  }
}

/** A StudyTrace warning as a sentence of its own, a folder's name left as it is; recordings before 12-25 word the gaze limit at more length. */
function sentence(warning: string): string {
  const text = warning.trim().replace(/ \(validation data-loss limit ([\d.]+)%\); inspect the recording quality$/, ', over the $1% limit')
  return (/^[\w-]+: /.test(text) ? text : text.charAt(0).toUpperCase() + text.slice(1)) + (/[.!?”"]$/.test(text) ? '' : '.')
}

/** Recorder folders that follow the recorder contract, read from their recorder.json; problems become warnings. */
async function sessionRecorders(directory: string): Promise<{ recorders: SessionRecorder[]; problems: string[] }> {
  const recorders: SessionRecorder[] = []
  const problems: string[] = []
  const entries = await fs.readdir(directory, { withFileTypes: true }).catch(() => [])
  for (const entry of entries.filter((item) => item.isDirectory()).sort((a, b) => a.name.localeCompare(b.name))) {
    if ((BUILT_IN_FOLDERS as readonly string[]).includes(entry.name)) continue
    const folder = join(directory, entry.name)
    const file = join(folder, 'recorder.json')
    const stat = await fs.lstat(file).catch(() => null)
    if (!stat) continue
    let raw: unknown = null
    try {
      if (!stat.isFile() || stat.size > 64_000) throw new Error('recorder.json is missing, linked or too large')
      raw = JSON.parse(await fs.readFile(file, 'utf8'))
    } catch (error) {
      problems.push(`${entry.name}: ${error instanceof SyntaxError ? 'recorder.json is not JSON' : (error as Error).message}`)
      continue
    }
    const read = readManifest(raw)
    if ('problem' in read) {
      problems.push(`${entry.name}: ${read.problem}`)
      continue
    }
    const { manifest } = read
    if (manifest.recorder !== entry.name) {
      problems.push(`${entry.name}: the folder must be named ${manifest.recorder}`)
      continue
    }
    if (reservedName(manifest.recorder)) {
      problems.push(`${entry.name}: ${manifest.recorder} is a name StudyTrace uses`)
      continue
    }
    const counts = await Promise.all((manifest.events ?? []).map((name) => lines(join(folder, name))))
    recorders.push({ folder: entry.name, title: manifest.title, events: counts.reduce<number>((sum, count) => sum + (count ?? 0), 0) })
  }
  return { recorders, problems }
}

/** Whether any of a session's recorder processes still runs. A session whose processes all exited needs recovering. */
function anyAlive(pids: unknown): boolean {
  return Object.values(record(pids)).some((pid) => {
    if (typeof pid !== 'number' || !Number.isSafeInteger(pid) || pid <= 1) return false
    try {
      process.kill(pid, 0)
      return true
    } catch (error) {
      return (error as NodeJS.ErrnoException).code === 'EPERM' // it exists, owned by someone else
    }
  })
}

export async function studySession(root: string, ids: StudyIds): Promise<StudySession | null> {
  const directory = await studyDirectory(root, ids)
  const stat = await fs.stat(directory).catch(() => null)
  if (!stat) return null
  const [stateFile, state, meta, study, pre, post, alignment, replay, fixationReport, gazeSummary, browserSummary, finalization, tracker, files, checks] = await Promise.all([
    fs.lstat(join(directory, 'session.json')).catch(() => null),
    readJson(join(directory, 'session.json')),
    readJson(join(directory, 'metadata.json')),
    readJson(join(directory, ASSIGNMENT)),
    readJson(join(directory, 'calibration.json')),
    readJson(join(directory, 'validation_post.json')),
    readJson(join(directory, 'derived/alignment_report.json')),
    readJson(join(directory, 'derived/replay_report.json')),
    readJson(join(directory, 'derived/fixations.json')),
    readJson(join(directory, 'gaze/summary.json')),
    readJson(join(directory, 'browser/session.json')),
    readJson(join(directory, 'studygaze-finalization.json')),
    readJson(join(directory, 'gaze/recording_meta.json')),
    Promise.all((Object.keys(artifactNames) as Exclude<StudyArtifact, 'folder'>[])
      .map(async (key) => await artifactPath(directory, key) ? key : null)),
    accuracyChecks(join(directory, 'accuracy_checks.jsonl'))
  ])
  const { recorders, problems } = await sessionRecorders(directory)
  const begin = number(meta.created_unix_ms)
  const end = number(meta.ended_unix_ms)
  const dated = begin ?? number(pre.timestamp_unix_ms) ?? stat.mtimeMs
  const simulated = [state, meta, pre, tracker].some(row => {
    const device = record(row.device)
    return row.simulated || record(row.calibration).simulated || record(row.settings).simulated ||
      device.serial === 'SIMULATED' || device.model === 'Simulated tracker'
  })
  const gaze = Object.keys(gazeSummary).length ? gazeSummary : record(meta.gaze_summary)
  const warnings = [finalization.warnings, replay.warnings, fixationReport.warnings].flatMap((list) =>
    Array.isArray(list) ? list.filter((value): value is string => typeof value === 'string') : []
  )
  warnings.push(...problems)
  // StudyTrace's own warnings come first and are more specific: add ours only for what they do not already say.
  const said = (topic: string) => warnings.some((warning) => warning.toLowerCase().includes(topic))
  if (alignment.within_tolerance === false) warnings.push('CodeGRITS’s gaze isn’t aligned with the recorder’s: its code lines may be wrong or missing.')
  const givenUp = number(fixationReport.stretches_given_up)
  if (givenUp) warnings.push(`Fixation detection gave up on ${givenUp} of ${number(fixationReport.stretches) ?? '?'} stretches of gaze; they have no fixations.`)
  if (meta.metadata_rebuilt) warnings.push('The session’s own details were damaged and put together again.')
  if (meta.startup_failed) warnings.push('The recording didn’t start.')
  if (meta.recovered === true) warnings.push('The recording was interrupted and recovered: look through it before you use it.')
  if (typeof browserSummary.chatWarning === 'string' && browserSummary.chatWarning) warnings.push(browserSummary.chatWarning)
  const browserEvents = number(browserSummary.events)
  const ring = record(replay.ring)
  const replayEvents = number(browserSummary.replayEvents)
  const browser = Object.keys(browserSummary).length ? {
    events: Math.max(0, Math.trunc(browserEvents ?? 0)),
    replayEvents: Math.max(0, Math.trunc(replayEvents ?? 0)),
    prompts: Math.max(0, Math.trunc(number(browserSummary.prompts) ?? 0)),
    responses: Math.max(0, Math.trunc(number(browserSummary.responses) ?? 0)),
    startedAt: typeof browserSummary.startedAt === 'string' ? browserSummary.startedAt : null,
    endedAt: typeof browserSummary.endedAt === 'string' ? browserSummary.endedAt : null,
    error: typeof browserSummary.error === 'string' && browserSummary.error.trim() ? browserSummary.error.trim() : null,
    replayError: typeof browserSummary.replayError === 'string' && browserSummary.replayError.trim()
      ? browserSummary.replayError.trim() : null,
    sites: Array.isArray(browserSummary.allowlist) ? browserSummary.allowlist.filter((site): site is string => typeof site === 'string' && SITE.test(site)) : []
  } : null
  const request = record(study.requested)
  const capture = record(meta.capture)
  const provider = capture.gaze ?? request.gaze
  const quality = capture.video ?? request.videoQuality
  const requested: StudySession['requested'] = typeof request.browser === 'boolean' || provider ? {
    gaze: provider === 'none' ? 'none' : 'tobii',
    gazeRateHz: number(capture.gaze_rate_hz ?? request.gazeRateHz) || undefined,
    videoQuality: quality === 'native' || quality === '720p' || quality === '1080p' ? quality : undefined,
    agents: (capture.agents ?? request.agents) === true, vscode: (capture.vscode ?? request.vscode) === true,
    browser: request.browser === true, replay: request.replay === true, codegrits: request.codegrits === true
  } : undefined
  let plan
  if (study.plan) {
    try { plan = checkedPlan(study.plan as Parameters<typeof checkedPlan>[0]) }
    catch { warnings.push('Could not read the saved StudyLoop protocol.') }
  }
  const condition = typeof study.condition === 'string' && study.condition.trim() ? study.condition.trim() : null
  const taskId = typeof study.taskId === 'string' ? study.taskId : undefined
  const toShow = picturesOf({ plan, condition, taskId }).length
  const pictures = toShow ? (await shownIn(directory)).length : undefined
  if (pictures !== undefined && pictures < toShow && !stateFile && Object.keys(meta).length) warnings.push(`Only ${pictures} of ${toShow} pictures were shown.`)
  if (browser?.prompts && withoutAi(plan, condition)) warnings.push(`${browser.prompts} prompt${browser.prompts === 1 ? '' : 's'} to an AI in a condition without AI.`)
  const asked = questionnairesFor(plan, { condition, taskId })
  let questionnaires: SessionQuestionnaire[] | undefined
  const events = await questionnaireEvents(directory).catch((): Awaited<ReturnType<typeof questionnaireEvents>> => {
    warnings.push(`Could not read ${QUESTIONNAIRES}.`)
    return []
  })
  if (asked.length) {
    questionnaires = asked.map(({ id, title, timing }) => {
      const own = events.filter((event) => event.id === id)
      const answer = own.find((event) => event.type !== 'survey_skipped')
      return { id, title, timing, state: answer ? 'answered' : own.length ? 'skipped' : 'missing', score: answer?.score ?? null }
    })
  }
  if (!stateFile && (Object.keys(meta).length || files.includes('screen') || files.includes('gaze'))) {
    if (!files.includes('screen')) warnings.push('The screen video is missing.')
    const samples = number(gaze.n_samples) ?? 0
    if (provider !== 'none' && !samples) warnings.push('No gaze samples were saved.')
    else if (provider !== 'none' && samples && !files.includes('gaze')) warnings.push('The gaze file (gaze/gaze.h5) is missing.')
    if (requested?.vscode && !files.includes('vscode')) warnings.push('VS Code recorded nothing.')
    if (requested?.agents && !files.includes('agent-transcript')) warnings.push('The coding agents recorded nothing.')
    if (!files.includes('timeline')) warnings.push('The list of events (derived/timeline.csv) is missing.')
    if ((meta.codegrits_enabled || requested?.codegrits) && !files.includes('codegrits')) warnings.push('CodeGRITS’s files are missing.')
    if (requested?.browser && (!files.includes('browser') || !browser?.events)) warnings.push('The browser recorded nothing.')
    else if (requested?.browser && !browser?.endedAt) warnings.push('The browser recording didn’t finish.')
    if (requested?.replay && (!browser?.replayEvents || !files.includes('browser-replay'))) warnings.push('The page replay is missing or empty.')
    const quality = record(record(meta.config).quality)
    // StudyTrace's stop warning already states the loss and the limit; add ours only when that warning is absent.
    if ((number(gaze.missing_pct) ?? 0) > (number(quality.max_data_loss_pct) ?? 100) && !said('neither eye valid')) warnings.push('More gaze was lost than the limit allows.')
  }
  if (browser?.error) warnings.push(`Browser capture: ${browser.error}`)
  if (browser?.replayError) warnings.push(`Browser replay: ${browser.replayError}`)
  return {
    participant: ids.participant, session: ids.session, simulated,
    role: study.role === 'pilot' || study.role === 'participant' ? study.role : undefined,
    excluded: typeof study.excluded === 'string' && study.excluded.trim() || undefined,
    studyName: plan?.title ?? (typeof study.studyName === 'string' ? study.studyName : undefined),
    plan, requested, taskId,
    stage: stateFile ? (state.startup_failed || state.startup_in_progress || !Object.keys(state).length || !anyAlive(state.pids)
      ? 'interrupted' : 'recording')
      : Object.keys(meta).length || files.includes('screen') || files.includes('gaze') ? 'saved' : 'prepared',
    condition, ...(typeof study.language === 'string' && study.language ? { language: study.language } : {}),
    ...(typeof study.place === 'string' && study.place ? { place: study.place } : {}),
    startupFailed: meta.startup_failed || state.startup_failed ? true : undefined,
    timestamp: Math.abs(dated) <= 8.64e15 ? dated : stat.mtimeMs,
    durationMs: begin !== null && end !== null && end >= begin ? end - begin : null,
    calibration: calibration(pre),
    validation: calibration(post),
    accuracyChecks: checks,
    gaze: Object.keys(gaze).length ? {
      limitPct: number(record(record(meta.config).quality).max_data_loss_pct),
      samples: number(gaze.n_samples),
      lossPct: number(gaze.missing_pct),
      rateHz: number(gaze.effective_rate_hz)
    } : null,
    trials: (await fs.lstat(join(directory, 'trials.csv')).catch(() => null))?.mtimeMs, ...(pictures !== undefined ? { pictures } : {}),
    ringDeg: (!files.includes('replay') ? [] : Array.isArray(ring.measured) ? ring.measured.map((at) => number(at?.[1])) : [number(ring.error_deg)]).filter((deg) => deg !== null),
    fixations: files.includes('fixations') && number(fixationReport.fixations) !== null ? {
      count: number(fixationReport.fixations) as number,
      medianMs: number(fixationReport.median_duration_ms),
      precisionDeg: number(fixationReport.median_rms_deg),
      outOfDate: await fixationsOutOfDate(directory, fixationReport, alignment),
      pages: number(record(fixationReport.page_parts).pages) ?? 0
    } : null,
    codegritsRuns: Array.isArray(meta.codegrits_runs) ? meta.codegrits_runs.length : 0,
    codegritsEnabled: meta.codegrits_enabled === true || state.codegrits_started === true,
    browser,
    artifacts: ['folder', ...files.filter((file): file is Exclude<StudyArtifact, 'folder'> => file !== null)],
    recorders,
    ...(questionnaires ? { questionnaires } : {}),
    results: events.filter((event) => event.id === RESULTS).at(-1)?.responses,
    warnings: [...new Set(warnings.map(sentence))]
  }
}

async function matchingDirectories(root: string, pattern: RegExp): Promise<string[]> {
  try {
    return (await fs.readdir(root, { withFileTypes: true }))
      .filter((entry) => entry.isDirectory() && pattern.test(entry.name)).map((entry) => entry.name)
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []
    throw error
  }
}

/** Every session, with the questionnaires that are asked in it: whose turn one is that comes only once depends on the others. */
export async function listStudySessions(root: string): Promise<StudySession[]> {
  const sessions: StudySession[] = []
  for (const participant of await matchingDirectories(root, PARTICIPANT_ID)) {
    const ids = await matchingDirectories(join(root, participant), SESSION_ID)
    const rows = await Promise.all(ids.map((session) => studySession(root, { participant, session })))
    for (const row of rows) if (row) sessions.push(row)
  }
  return sessions.sort((a, b) => b.timestamp - a.timestamp).map((row) => {
    if (!row.questionnaires) return row
    const due = asksIn(row.plan, sessions, row).map(({ id }) => id)
    const { questionnaires: known, ...rest } = row
    const questionnaires = known.filter(({ id, state }) => state !== 'missing' || due.includes(id))
    const missing = row.stage === 'saved' ? questionnaires.filter(({ state }) => state === 'missing') : []
    return { ...rest, ...(questionnaires.length ? { questionnaires } : {}), warnings: [...row.warnings, ...missing.map(({ title }) => `The questionnaire “${title}” was not asked.`)] }
  })
}
