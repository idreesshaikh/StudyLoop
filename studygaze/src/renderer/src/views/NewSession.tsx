import { Folder, Trash2 } from 'lucide-react'
import { foldersOf, picturesOf } from '@shared/protocol'
import { questionsOf } from '@shared/questionnaire/model'
import { languageName } from '@shared/questionnaire/words'
import { keysSaid, languagesIn, momentOf, ratedWith } from '@shared/questionnaires'
import { placesOf } from '@shared/schedule'
import { recordersOf } from '@shared/setup'
import { VIEWING_DISTANCE_CM, type GazeSource, type StudyIds, type StudySnapshot, type StudyTracker } from '@shared/study'
import { SHOW_IN_FILES } from '@shared/system'
import { Accuracy, KEEPS, RECORD, RECORDERS } from '../components/Recorders'
import { Button, Group, Row, Select, Switch, TextInput, Toolbar } from '../components/UI'
import { asPilot, connectedOf, draftFor, inPlace, rateOf, readiness, type Draft } from '../lib/draft'
import { facts } from '../lib/format'
import { TIMED } from '../lib/session'
import type { Devices } from '../lib/lab'

const nextSteps = { ask: 'Ask Questionnaires…', calibrate: 'Calibrate', start: 'Start Recording' }

function trackerState(tracker: StudyTracker | null): { detail: string; wrong?: boolean } {
  if (!tracker) return { detail: 'Looking…' }
  if (tracker.status === 'missing') return { detail: 'Not connected', wrong: true }
  return tracker.message ? { detail: tracker.message, wrong: true } : { detail: tracker.model ?? 'Connected' }
}

/** Who takes part, and what the study records. Switching a recorder off keeps its row, for this session only. */
export function NewSession({ snapshot, draft, devices, busy, onDraft, onAsk, onRun, onFolder, onShow, onTrash }: {
  snapshot: StudySnapshot
  draft: Draft
  devices: Devices
  busy: boolean
  onDraft: (draft: Draft) => void
  onAsk: () => void
  onRun: (command: 'calibrate' | 'start') => void
  onFolder: () => void
  onShow: (ids: StudyIds) => void
  onTrash: (ids: StudyIds) => void
}): React.JSX.Element {
  const { ids, current, plan, conditions, simulated, schedule, asked, step, blocker, notes } = readiness(snapshot, draft, devices)
  const { browser } = snapshot
  const { tracker, display } = devices
  const set = (changes: Partial<Draft>): void => onDraft({ ...draft, ...changes })
  /** The session's folder already says who, what and how; only its consent and its recorders can still change. */
  const kept = busy || Boolean(current)
  const due = schedule?.scheduled
  const dueTask = due && due.taskId !== draft.taskId && plan?.tasks.find((task) => task.id === due.taskId)?.title
  const dueCondition = due && due.condition !== draft.condition && facts(due.condition)
  /** Said also when all is well, so that the row doesn't move when it isn't. */
  const asPlanned = schedule?.position.startsWith('Session') ? 'As scheduled' : undefined
  const { pictures } = plan ?? {}
  const ratings = ratedWith(plan, draft.condition ? draft : undefined)
  const languages = languagesIn(plan)
  const places = placesOf(plan)
  /** Null while it depends on a condition nobody has chosen yet. */
  const shown = draft.condition || !pictures?.files.some((file) => foldersOf(file).length) ? picturesOf({ plan, ...draft }).length : null
  const names = recordersOf(snapshot.study?.plan, snapshot.sessions, snapshot.eyeTracking)
  const gazed = draft.gaze !== 'none' || names.includes('gaze')
  const others = [...new Set([...connectedOf(names), ...draft.recorders])]
  const rates = tracker?.status === 'found' && !tracker.message ? tracker.frequencies.map(Math.round) : []
  const gaze = draft.gaze === 'tobii' && rates.length > 1
    ? `tobii ${rateOf(draft, devices) ?? Math.round(tracker?.defaultHz ?? tracker?.frequencyHz ?? rates[0])}` : draft.gaze

  return <>
    <Toolbar title={simulated ? 'Simulated Session' : 'New Session'} subtitle={ids ? [ids.participant, ids.session].join(', ') : undefined}
      note={busy ? '' : blocker || (step === 'start' && !pictures ? TIMED : '')}>
      {current && <>
        <Button variant="plain" className="button--icon" aria-label="Move to Trash…" title="Move to Trash…" disabled={busy} onClick={() => onTrash(current)}><Trash2 size={16} aria-hidden="true" /></Button>
        <Button variant="plain" className="button--icon" aria-label={SHOW_IN_FILES} title={SHOW_IN_FILES} onClick={() => onShow(current)}><Folder size={16} aria-hidden="true" /></Button>
      </>}
      {!snapshot.eyeTracking && draft.gaze !== 'none'
        ? <Button variant="primary" className="button--next" onClick={() => void window.lab.openSettings()}>Open Settings…</Button>
        : <Button variant="primary" className="button--next" disabled={busy || Boolean(blocker)} onClick={() => step === 'ask' ? onAsk() : onRun(step)}>{nextSteps[step]}</Button>}
    </Toolbar>
    <div className="page">
      <div className="columns">
        <div className="column">
          <Group title="Participant">
            <Row label="Participant" detail={schedule?.position || (ids ? `Session ${ids.session}` : 'An ID, such as P01')} control>
              <TextInput value={draft.participant} disabled={busy} spellCheck={false} autoCapitalize="characters" placeholder="P01"
                onChange={(event) => onDraft(draftFor(snapshot, event.target.value, draft))} />
            </Row>
            {places.length > 0 && <Row label="Place" detail={plan?.linked || plan?.participants?.table ? undefined : 'Each has participant numbers of its own'} control>
              <Select value={draft.place} disabled={kept} onChange={(event) => onDraft(inPlace(snapshot, draft, event.target.value))}>
                {!draft.place && <option value="" hidden>Choose…</option>}
                {places.map((place) => <option key={place} value={place}>{place}</option>)}
              </Select>
            </Row>}
            {(plan?.tasks.length ?? 0) > 1 && <Row label="Task" wrong={Boolean(dueTask)} detail={dueTask ? `The schedule gives “${dueTask}”` : asPlanned} control>
              <Select value={draft.taskId} disabled={kept} onChange={(event) => set({ taskId: event.target.value })}>
                <option value="" hidden>Choose…</option>
                {plan?.tasks.map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}
              </Select>
            </Row>}
            {(plan?.conditions.length ?? 0) > 1 && <Row label="Condition" wrong={Boolean(dueCondition)} detail={dueCondition ? `The schedule gives “${dueCondition}”` : plan?.participants?.groups && !(plan.participants.arms && draft.condition) ? 'The group they belong to' : asPlanned} control>
              <Select value={draft.condition} disabled={kept} onChange={(event) => set({ condition: event.target.value })}>
                <option value="" hidden>Choose…</option>
                {conditions?.map((name) => <option key={name} value={name}>{facts(name)}</option>)}
              </Select>
            </Row>}
            {gazed && <Row label="Viewing distance" detail="From the eyes to the screen, about 65 cm suits Tobii trackers" control>
              <span className="unit"><TextInput type="number" min={VIEWING_DISTANCE_CM.min} max={VIEWING_DISTANCE_CM.max} step="any"
                value={draft.distance}
                disabled={kept && Boolean(current?.calibration) || busy || draft.gaze === 'none'}
                onChange={(event) => set({ distance: event.target.value })} /><span aria-hidden="true">cm</span></span>
            </Row>}
            {languages.length > 1 && <Row label="Language" detail="Of the questionnaires" control>
              <Select value={draft.language} disabled={busy} onChange={(event) => set({ language: event.target.value })}>
                {languages.map((language) => <option key={language} value={language}>{languageName(language)}</option>)}
              </Select>
            </Row>}
            <Row label="Pilot" detail="Kept apart from the study’s participants" control>
              <Switch checked={draft.pilot && !simulated} disabled={kept || simulated} onChange={(pilot) => onDraft(asPilot(snapshot, draft, pilot))} />
            </Row>
            <Row label="Consent" detail="The participant agreed to everything recorded here" control>
              <Switch checked={draft.consent} disabled={busy} onChange={(consent) => set({ consent })} />
            </Row>
          </Group>
          {(pictures || ratings.length > 0 || asked.length > 0) && <Group title="Session">
            {(pictures || ratings.length > 0) && <Row label="Pictures" wrong={!pictures || shown === 0} detail={!pictures ? 'None chosen in Setup yet' : shown === 0 ? 'None of the study’s pictures is for this session'
              : facts('begins with the space bar', pictures.seconds === null ? 'which also goes on to the next' : `${pictures.seconds} s each`, pictures.random && 'random order')}>{pictures ? shown ?? '—' : 0}</Row>}
            {ratings.length > 0 && <Row label="Ratings" detail={`After each picture, with ${keysSaid(ratings[0].scale)}`}>{ratings.length}</Row>}
            {(['before', 'during', 'after'] as const).map((moment) => {
              const now = asked.filter(({ timing }) => momentOf(timing) === moment)
              return now.length > 0 && <Row key={moment} label={`Questions ${moment}`} detail={now.map(({ title }) => title).join(', ')}>
                {now.reduce((sum, survey) => sum + questionsOf(survey).length, 0)}</Row>
            })}
          </Group>}
          {notes.map((note) => <p key={note} className="note" role="status">{note}</p>)}
        </div>
        <div className="column">
          <Group title="Recorded" detail="Chosen in Setup">
            <Row label={RECORDERS.screen} detail={display ? `${display.name}, ${display.width} × ${display.height}` : display === null ? 'No main display' : 'Looking…'}>Always</Row>
            {gazed && <Row label={RECORDERS.gaze} {...draft.gaze === 'none' ? { detail: 'No gaze' } : !snapshot.eyeTracking ? { detail: 'Not on this computer yet', wrong: true } : trackerState(tracker)} control>
              <Select value={gaze} disabled={kept && Boolean(current?.calibration) || busy} onChange={(event) => {
                const [source, rate] = event.target.value.split(' ')
                set({ gaze: source as GazeSource, gazeRate: rate ? Number(rate) : draft.gazeRate })
              }}>
                {rates.length > 1 ? rates.map((rate) => <option key={rate} value={`tobii ${rate}`}>Tobii, {rate} Hz</option>) : <option value="tobii">Tobii</option>}
                <option value="none">Off</option>
              </Select>
            </Row>}
            {(draft.browser !== 'off' || names.includes('browser')) && <Row label={RECORDERS.browser} wrong={draft.browser !== 'off' && (!browser.connected || browser.outdated || !browser.siteAccess)}
              detail={draft.browser === 'off' || (browser.connected && !browser.outdated && browser.siteAccess) ? browser.allowlist.join(', ') || 'No websites yet'
                : !browser.connected ? 'Not connected' : browser.outdated ? 'Needs a reload' : 'Needs site access'} control>
              <Select value={draft.browser} disabled={busy} onChange={(event) => set({ browser: event.target.value as Draft['browser'] })}>
                <option value="off">Off</option>
                <option value="text">Pages</option>
                <option value="replay">Pages and a replay</option>
              </Select>
            </Row>}
            {(draft.codegrits || names.includes('intellij')) && <Row label={RECORDERS.intellij} detail={draft.gaze === 'tobii' ? RECORD.intellij : 'Needs the Tobii tracker'} control>
              <Switch checked={draft.codegrits && draft.gaze === 'tobii'} disabled={busy || draft.gaze !== 'tobii'} onChange={(codegrits) => set({ codegrits })} />
            </Row>}
            {(draft.vscode || names.includes('vscode')) && <Row label={RECORDERS.vscode} detail={RECORD.vscode} control>
              <Switch checked={draft.vscode} disabled={busy} onChange={(vscode) => set({ vscode })} />
            </Row>}
            {(draft.agents || names.includes('agents')) && <Row label={RECORDERS.agents} wrong={draft.agents && !snapshot.agentProject} detail={snapshot.agentProject ? `In ${snapshot.agentProject.split('/').pop()}` : draft.agents ? 'No folder yet' : RECORD.agents} control>
              <Button variant="plain" aria-label="Choose the folder agents run in…" title={snapshot.agentProject ?? 'The folder participants run coding agents in'}
                disabled={busy} onClick={onFolder}>Folder…</Button>
              <Switch checked={draft.agents} disabled={busy} onChange={(agents) => set({ agents })} />
            </Row>}
            {others.map((name) => {
              const found = browser.recorders.find((item) => item.recorder === name)
              const on = draft.recorders.includes(name)
              return <Row key={name} label={found?.title ?? name} wrong={on && !found} detail={found ? <span title={found.captures.join(' ')}>{KEEPS[found.content]}</span> : 'Not connected'} control>
                <Switch checked={on} disabled={busy} onChange={(on) => set({ recorders: on ? [...draft.recorders, name] : draft.recorders.filter((other) => other !== name) })} />
              </Row>
            })}
          </Group>
          {gazed && <Accuracy row={current} />}
        </div>
      </div>
    </div>
  </>
}
