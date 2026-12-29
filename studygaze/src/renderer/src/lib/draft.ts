import { languagesIn, momentOf, type Questionnaire } from '@shared/questionnaires'
import { OWN_RECORDERS, assignmentSummary, type StudyPlan } from '@shared/protocol'
import { asksIn, checkSchedule, nextInLine, nextParticipant, nextPilot, placeWith, placesOf, sessionIdFor, type ScheduleCheck, type SessionKind } from '@shared/schedule'
import { recordersOf } from '@shared/setup'
import {
  NO_AGENT_FOLDER, PARTICIPANT_ID, VIEWING_DISTANCE_CM, isPilotId, studyLoopParticipant, validViewingDistance,
  type GazeSource, type StudyIds, type StudyInput, type StudySession, type StudySnapshot
} from '@shared/study'
import type { Devices } from './lab'
import { sameSession } from './session'

/** What a study records. It stays the same from one participant to the next. */
export interface Recording {
  gaze: GazeSource
  gazeRate: number | null
  codegrits: boolean
  vscode: boolean
  agents: boolean
  browser: 'off' | 'text' | 'replay'
  recorders: string[]
}

/** The session being prepared, as typed. */
export interface Draft extends Recording {
  participant: string
  pilot: boolean
  taskId: string
  condition: string
  distance: string
  /** What they are asked in; empty in a study with one language. */
  language: string
  /** Where the session is; empty in a study with one place, and until somebody says. */
  place: string
  consent: boolean
}

/** What a session was prepared to record. */
function recordingOf(row: StudySession): Recording {
  const { requested } = row
  const browser = requested?.browser ?? Boolean(row.browser)
  return {
    gaze: requested?.gaze ?? 'tobii', gazeRate: requested?.gazeRateHz ?? null, codegrits: requested?.codegrits ?? Boolean(row.codegritsEnabled),
    vscode: requested?.vscode ?? false, agents: requested?.agents ?? false, browser: !browser ? 'off' : requested?.replay ? 'replay' : 'text', recorders: []
  }
}

/** What this study's sessions record beyond what the app records itself. */
export const connectedOf = (recorders: string[]): string[] => recorders.filter((name) => name !== 'screen' && !OWN_RECORDERS.some((own) => own === name))

/** What the study records, as its Setup says, at the rate and with the replay the last session had. */
function recordingFor({ study, sessions, eyeTracking }: StudySnapshot): Recording {
  const last = sessions.find((row) => row.requested && !row.simulated)?.requested
  const names = recordersOf(study?.plan, sessions, eyeTracking)
  const on = (name: typeof OWN_RECORDERS[number]): boolean => names.includes(name)
  return {
    gaze: on('gaze') ? 'tobii' : 'none', gazeRate: last?.gazeRateHz ?? null, codegrits: on('intellij'), vscode: on('vscode'), agents: on('agents'),
    browser: !on('browser') ? 'off' : last?.replay ? 'replay' : 'text', recorders: connectedOf(names)
  }
}

const isSimulated = (snapshot: StudySnapshot, gaze: GazeSource): boolean => Boolean(snapshot.simulated) && gaze === 'tobii'

/** The IDs a typed participant records under: StudyLoop's spelling, or the one their folder already has. */
function idsFor(typed: string, sessions: StudySession[]): StudyIds | null {
  const id = typed.trim().toUpperCase()
  if (!PARTICIPANT_ID.test(id)) return null
  const name = studyLoopParticipant(id)
  return { participant: sessions.find((row) => studyLoopParticipant(row.participant) === name)?.participant ?? name, session: sessionIdFor(name, sessions) }
}

const kindOf = (snapshot: StudySnapshot, draft: Pick<Draft, 'gaze' | 'pilot'>): SessionKind =>
  isSimulated(snapshot, draft.gaze) ? 'simulated' : draft.pilot ? 'pilot' : 'participant'

/** The task and condition StudyLoop scheduled, or the only ones there are. */
function scheduled(snapshot: StudySnapshot, draft: Draft): Draft {
  const plan = snapshot.study?.plan
  const ids = idsFor(draft.participant, snapshot.sessions)
  const found = plan && ids && checkSchedule(plan, snapshot.sessions, ids, kindOf(snapshot, draft), { taskId: '', condition: '' }).scheduled
  return { ...draft, taskId: found?.taskId || (plan?.tasks.length === 1 ? plan.tasks[0].id : ''),
    condition: found?.condition || (plan?.conditions.length === 1 ? plan.conditions[0] : '') }
}

/** Where they were before, or else what is chosen, or where the last session was. */
function placeFor({ study, sessions }: StudySnapshot, participant: string, chosen = ''): string {
  const offered = placesOf(study?.plan)
  const said = sessions.filter(({ place }) => place && offered.includes(place))
  return offered.length ? said.find((row) => studyLoopParticipant(row.participant) === participant)?.place ?? (chosen || said[0]?.place || '') : ''
}

/** The language they were asked in before, or whoever came last was, here if anyone came here. */
function languageFor({ study, sessions }: StudySnapshot, participant: string, place: string): string {
  const offered = languagesIn(study?.plan)
  const said = sessions.filter(({ language }) => language && offered.includes(language))
  return offered.length < 2 ? '' : (said.find((row) => studyLoopParticipant(row.participant) === participant) ?? said.find((row) => row.place === place) ?? said[0])?.language ?? offered[0]
}

/** A session for this participant: the one already prepared for them, or a new one as StudyLoop scheduled it. */
export function draftFor(snapshot: StudySnapshot, participant: string, recording: Recording & { place?: string }): Draft {
  const ids = idsFor(participant, snapshot.sessions)
  const place = placeFor(snapshot, ids?.participant ?? '', recording.place)
  const prepared = ids && snapshot.sessions.find((row) => sameSession(row, ids))
  if (prepared) return {
    ...recordingOf(prepared), recorders: recording.recorders, participant, pilot: prepared.role === 'pilot', taskId: prepared.taskId ?? '',
    condition: prepared.condition ?? '', distance: prepared.calibration?.distanceCm?.toString() ?? '', language: prepared.language ?? languageFor(snapshot, ids.participant, place), place: prepared.place ?? place, consent: false
  }
  return scheduled(snapshot, { ...recording, participant, pilot: isPilotId(participant), taskId: '', condition: '', distance: '', language: languageFor(snapshot, ids?.participant ?? '', place), place, consent: false })
}

export function nextDraft(snapshot: StudySnapshot): Draft {
  const { study, sessions } = snapshot
  const recording = recordingFor(snapshot)
  return draftFor(snapshot, nextParticipant(study?.plan, sessions, isSimulated(snapshot, recording.gaze), placeFor(snapshot, '')), recording)
}

/** Whoever was next elsewhere makes way for who is next here; another ID that was typed stays. */
export function inPlace(snapshot: StudySnapshot, draft: Draft, place: string): Draft {
  const nextAt = (place: string): string => draft.pilot ? nextPilot(snapshot.sessions, placesOf(snapshot.study?.plan), place)
    : nextParticipant(snapshot.study?.plan, snapshot.sessions, isSimulated(snapshot, draft.gaze), place)
  const next = draftFor(snapshot, draft.participant === nextAt(draft.place) ? nextAt(place) : draft.participant, { ...draft, place })
  return { ...next, pilot: draft.pilot, place, distance: next.distance || draft.distance, consent: draft.consent }
}

/** Pilots are counted apart, under IDs of their own, unless the researcher typed another one. */
export function asPilot(snapshot: StudySnapshot, draft: Draft, pilot: boolean): Draft {
  const next = nextParticipant(snapshot.study?.plan, snapshot.sessions, isSimulated(snapshot, draft.gaze), draft.place)
  const participant = pilot && draft.participant === next ? nextPilot(snapshot.sessions, placesOf(snapshot.study?.plan), draft.place) : !pilot && isPilotId(draft.participant) ? next : draft.participant
  const base = draftFor(snapshot, participant, draft)
  return { ...scheduled(snapshot, { ...base, pilot }), distance: base.distance || draft.distance, consent: draft.consent }
}

interface Readiness {
  ids: StudyIds | null
  /** The session once it has a folder: after its questionnaires or its calibration. */
  current: StudySession | undefined
  plan: StudyPlan | undefined
  /** The conditions the task allows, of someone whose group nobody knows the first of each; undefined without a protocol. */
  conditions: string[] | undefined
  simulated: boolean
  schedule: ScheduleCheck | null
  /** The questionnaires before and after this session. */
  asked: Questionnaire[]
  /** Those before it that nobody has answered or declined yet. */
  unasked: Questionnaire[]
  step: 'ask' | 'calibrate' | 'start'
  /** The first thing still missing before the step: what can be prepared, then the participant's consent. */
  blocker: string
  /** What the researcher should know, without it being in the way. */
  notes: string[]
  input: StudyInput
}

/** The chosen sampling rate, while this tracker offers it; null leaves it to Titta's default for the model. */
export const rateOf = (draft: Recording, { tracker }: Devices): number | null =>
  draft.gaze === 'tobii' && tracker?.frequencies.some((rate) => Math.round(rate) === draft.gazeRate) ? draft.gazeRate : null

const trackerProblem = ({ tracker }: Devices): string => !tracker ? 'Looking for the eye tracker…'
  : tracker.status === 'missing' ? 'Connect the eye tracker to this computer with its USB cable.' : tracker.message ?? ''

/** Everything the New Session page says, from what was typed and what this Mac has. */
export function readiness(snapshot: StudySnapshot, draft: Draft, devices: Devices): Readiness {
  const { sessions, browser } = snapshot
  const ids = idsFor(draft.participant, sessions)
  const current = ids ? sessions.find((row) => sameSession(row, ids)) : undefined
  // A session keeps the protocol it was prepared with, whatever the study has imported since.
  const plan = current ? current.plan : snapshot.study?.plan
  const task = plan?.tasks.find((item) => item.id === draft.taskId)
  const schedule = plan && ids ? checkSchedule(plan, sessions, ids, kindOf(snapshot, draft), draft) : null
  const conditions = plan && (task?.conditions ?? plan.conditions).filter((name) => !schedule?.begins || schedule.begins.includes(name))
  const simulated = isSimulated(snapshot, draft.gaze)
  const screenOnly = draft.gaze === 'none'
  const distance = draft.distance.trim() ? Number(draft.distance) : null
  const calibrated = Boolean(current?.calibration)
  const role = current?.role ?? (draft.pilot ? 'pilot' : 'participant')
  const asked = asksIn(plan, sessions, { participant: ids?.participant ?? '', session: ids?.session ?? '', condition: draft.condition, taskId: draft.taskId, role })
  const unasked = asked.filter(({ timing }) => momentOf(timing) === 'before')
    .filter(({ id }) => (current?.questionnaires?.find((item) => item.id === id)?.state ?? 'missing') === 'missing')
  const step = unasked.length ? 'ask' : calibrated || screenOnly ? 'start' : 'calibrate'
  const { display } = devices
  const gone = draft.recorders.find((name) => !browser.recorders.some((item) => item.recorder === name))

  const elsewhere = plan && ids && !simulated && role === 'participant' ? placeWith(plan, Number(ids.participant.slice(1))) : undefined

  const who = snapshot.study?.problem ? snapshot.study.problem
    // Made-up gaze never lies among real sessions.
    : sessions.some((row) => Boolean(row.simulated) !== simulated && (row.calibration || row.stage !== 'prepared')) ? 'Simulated sessions need a study of their own.'
    : !ids ? 'Type a participant ID, such as P01.'
    : placesOf(plan).length && !draft.place ? 'Choose the place.'
    : elsewhere && elsewhere !== draft.place ? `${ids.participant} is one of the numbers of ${elsewhere}.`
    : plan?.tasks.length && !task ? 'Choose a task.'
    : conditions && !conditions.includes(draft.condition) ? 'Choose a condition.' : ''
  const how = !screenOnly && !snapshot.eyeTracking ? 'Add eye tracking in Settings, or turn it off.'
    : draft.gaze === 'tobii' && !validViewingDistance(distance) ? `Enter the viewing distance, from ${VIEWING_DISTANCE_CM.min} to ${VIEWING_DISTANCE_CM.max} cm.`
    : display === undefined ? 'Looking for the display…'
    : !display ? 'No main display was found.'
    : draft.gaze === 'tobii' && !simulated && !calibrated && trackerProblem(devices) ? trackerProblem(devices)
    : current?.calibration?.displayName && current.calibration.displayName !== display.name ? `Make ${current.calibration.displayName} the main display again: it was calibrated there.`
    : draft.browser !== 'off' && !browser.allowlist.length ? 'Name the websites to record in Setup, or turn the browser off.'
    : draft.browser !== 'off' && !browser.connected ? 'Open Chrome with StudyBrowser, connected in Settings, or turn the browser off.'
    : draft.browser !== 'off' && browser.outdated ? 'Reload StudyBrowser in chrome://extensions, or turn the browser off.'
    : draft.browser !== 'off' && !browser.siteAccess ? 'Give StudyBrowser access to the study’s sites, or turn the browser off.'
    : draft.agents && !snapshot.agentProject ? NO_AGENT_FOLDER
    : gone ? `${gone} isn’t connected. Connect it, or turn it off.`
    : !draft.consent ? 'Confirm the participant’s consent.' : ''

  const next = nextInLine(plan, sessions, simulated, draft.place)
  return {
    ids, current, plan, conditions, simulated, schedule, asked, unasked, step,
    blocker: step === 'ask' ? who : who || how,
    notes: [
      plan && draft.condition ? assignmentSummary(plan, draft.condition) : '',
      schedule?.note ?? '',
      next.instead && next.participant === ids?.participant ? `${next.participant} comes next: it has the ${plan?.participants?.design === 'between-subjects' ? 'condition' : 'order'} of ${next.instead}, who is excluded.` : ''
    ].filter(Boolean),
    input: {
      participant: ids?.participant ?? '', session: ids?.session ?? '', plan, taskId: draft.taskId || undefined, condition: draft.condition.trim() || null,
      role: simulated ? undefined : role, language: draft.language || undefined, place: draft.place || undefined,
      distanceCm: draft.gaze === 'tobii' ? distance : null, consent: draft.consent, displayIndex: display?.index ?? null,
      gaze: draft.gaze, gazeRateHz: rateOf(draft, devices), codegrits: draft.codegrits && draft.gaze === 'tobii',
      vscode: draft.vscode, agents: draft.agents, browserCapture: draft.browser !== 'off', browserReplay: draft.browser === 'replay', recorders: draft.recorders
    }
  }
}
