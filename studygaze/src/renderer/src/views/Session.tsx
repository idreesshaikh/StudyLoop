import { useEffect, useRef, useState } from 'react'
import { Folder, Trash2 } from 'lucide-react'
import { onScale, type Item } from '@shared/questionnaire/model'
import type { Questionnaire, Responses } from '@shared/questionnaires'
import { HIGHEST, withoutRange } from '@shared/setup'
import { EXCLUSIONS, lacksFixations, type Exclusion, type SessionOverview, type StudyCommand, type StudyIds, type StudySession } from '@shared/study'
import { SHOW_IN_FILES } from '@shared/system'
import { VideoAreas, useAreas } from '../components/Areas'
import { Accuracy, RECORDERS } from '../components/Recorders'
import { SessionStrip, StripReading } from '../components/SessionStrip'
import { playOrPause } from '../components/Transport'
import { Button, Group, Row, Select, Switch, TextInput, Toolbar } from '../components/UI'
import { clock, count, day, facts, time } from '../lib/format'
import type { Lab } from '../lib/lab'
import { toDraw } from '../lib/areas'
import { about, canValidate, overLimit, askedAfter } from '../lib/session'

/** Where a video that hasn't been played stands: past the switching of windows a recording starts with. */
const POSTER = 10

/** Sessions already read, by study, session, trials, whether their replay exists, which finds the video's exact start, and what is wrong with them. */
const read = new Map<string, SessionOverview | null>()

function useOverview(folder: string, row: StudySession): SessionOverview | null | undefined {
  const { participant, session } = row
  const key = [folder, participant, session, row.trials, row.artifacts.includes('replay'), row.warnings.length].join('/')
  const [, drawn] = useState(0)
  useEffect(() => {
    if (read.has(key)) return
    let stopped = false
    // Passing over a session with the arrow keys doesn't read it. Without a timeline the session is still all there.
    const timer = window.setTimeout(() => void window.lab.overview({ participant, session }).catch(() => null).then((overview) => {
      read.set(key, overview)
      if (!stopped) drawn((value) => value + 1)
    }), 120)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [key])
  return read.get(key)
}

/** What each recorder saved, in the order it was chosen in. */
export function Recorded({ row }: { row: StudySession }): React.JSX.Element {
  const { requested, gaze, browser } = row
  const has = (name: StudySession['artifacts'][number]): boolean => row.artifacts.includes(name)
  const agents = has('agent-transcript')
  const over = overLimit(row)
  return (
    <Group title="Recorded">
      <Row label={RECORDERS.screen} wrong={!has('screen')} detail={has('screen') && requested?.videoQuality}>{!has('screen') ? 'Missing' : row.durationMs === null ? 'Saved' : clock(Math.floor(row.durationMs / 1000))}</Row>
      {requested?.gaze !== 'none' && <Row label={RECORDERS.gaze} wrong={over || !gaze?.samples}
        detail={!gaze?.samples ? undefined : over ? `Over the ${gaze?.limitPct}% limit` : facts(gaze.rateHz != null && gaze.samples > 1 && `At ${Number(gaze.rateHz.toFixed(1))} Hz`, gaze.limitPct != null && `within the ${gaze.limitPct}% limit`)}>
        {!gaze?.samples || gaze.lossPct == null ? 'No samples' : `${gaze.lossPct.toFixed(1)}% lost`}</Row>}
      {(requested?.browser || browser) && <Row label={RECORDERS.browser} wrong={!browser} detail={browser && browser.prompts > 0 && `${count(browser.prompts, 'prompt')}, ${count(browser.responses, 'reply', 'replies')}`}>
        {browser ? count(browser.events, 'event') : 'Missing'}</Row>}
      {(row.codegritsEnabled || requested?.codegrits || has('codegrits')) && <Row label={RECORDERS.intellij} wrong={!has('codegrits')}>{has('codegrits') ? count(row.codegritsRuns, 'run') : 'Missing'}</Row>}
      {(requested?.vscode || has('vscode')) && <Row label={RECORDERS.vscode} wrong={!has('vscode')}>{has('vscode') ? 'Saved' : 'Missing'}</Row>}
      {(requested?.agents || agents) && <Row label={RECORDERS.agents} wrong={!agents} detail={!agents && 'No conversation from their folder was found'}>{agents ? 'Saved' : 'Missing'}</Row>}
      {row.recorders.map((item) => <Row key={item.folder} label={item.title}>{count(item.events, 'event')}</Row>)}
    </Group>
  )
}

/** What a row says in red already, or asks for with its button. */
const SAID = /^(Simulated gaze\.|The screen video is missing|No gaze samples|The tracker never found an eye|No calibration was within|The browser recorded nothing|[\d.]+% of gaze samples have neither eye valid, over|More gaze was lost|VS Code recorded nothing|The coding agents recorded nothing|CodeGRITS’s files are missing|The questionnaire “)/

/** Data that was lost or damaged. Nothing is there when all went well. */
export function Attention({ row, problems = [] }: { row: Pick<StudySession, 'warnings'>; problems?: string[] }): React.JSX.Element | null {
  const warnings = [...new Set([...row.warnings, ...problems].map((text) => text.replaceAll("'", '’').replace(/\.?$/, '.')))].filter((text) => !SAID.test(text))
  return warnings.length ? <Group title="Needs attention">{warnings.map((warning) => <p key={warning} className="finding">{warning}</p>)}</Group> : null
}

/** Whether the session counts, and if not, why. A pilot and a simulated one never do. */
export function InAnalysis({ row, disabled, onChange }: { row: StudySession; disabled: boolean; onChange: (reason: Exclusion | null) => void }): React.JSX.Element {
  const never = row.simulated ? 'simulated' : row.role === 'pilot' && 'a pilot'
  if (never) return <Row label="In the analysis">No, {never}</Row>
  const reasons = [...new Set([...EXCLUSIONS.slice(row.requested?.gaze === 'none' ? 2 : 0), ...row.excluded ? [row.excluded] : []])]
  return (
    <Row label="In the analysis" control>
      <Select className="input--reason" disabled={disabled} value={row.excluded || ''} onChange={(event) => onChange(event.target.value as Exclusion || null)}>
        <option value="">Yes</option>
        {reasons.map((reason) => <option key={reason} value={reason}>No, {reason}</option>)}
      </Select>
    </Row>
  )
}

/** What the researcher counts or judges in this session. A number is saved when its box is left. */
export function Results({ items, entered, onSave }: { items: Pick<Item, 'id' | 'text' | 'scale'>[]; entered: Responses; onSave: (results: Responses) => void }): React.JSX.Element {
  const [typed, setTyped] = useState(() => Object.fromEntries(items.map(({ id }) => [id, entered[id] === undefined ? '' : String(entered[id])])))
  const right = ({ id, scale }: Pick<Item, 'id' | 'scale'>): boolean => !typed[id] || onScale(scale!, Number(typed[id]))
  const saved = useRef(JSON.stringify(typed))
  const save = (): void => {
    if (!items.every(right) || JSON.stringify(typed) === saved.current) return
    saved.current = JSON.stringify(typed)
    onSave(Object.fromEntries(items.filter(({ id }) => typed[id]).map(({ id }) => [id, Number(typed[id])])))
  }
  // Going to another session leaves the box too.
  const leave = useRef(save)
  leave.current = save
  useEffect(() => () => leave.current(), [])
  return <Group title="Results">
    {items.map((item) => {
      const { id, text } = item
      const { min, max, lowLabel, highLabel } = item.scale!
      const change = (value: string): void => setTyped({ ...typed, [id]: value })
      return max - min === 1
        ? <Row key={id} label={text} control><Select value={typed[id]} onChange={(event) => change(event.target.value)} onBlur={save}>
            <option value="">Not entered</option>
            {[highLabel, lowLabel].map((name, index) => <option key={name} value={index ? min : max}>{name}</option>)}
          </Select></Row>
        : <Row key={id} label={max < HIGHEST ? withoutRange(text) : text} wrong={!right(item)} detail={(max < HIGHEST || !right(item)) && `${min} to ${max.toLocaleString()}`} control>
            <TextInput type="number" min={min} max={max} step="any" placeholder="Not entered" value={typed[id]} onChange={(event) => change(event.target.value)}
              onBlur={save} onKeyDown={(event) => { if (event.key === 'Enter') save() }} /></Row>
    })}
  </Group>
}

/** A finished session: its video on one clock with everything else, and beside it the list it was recorded with. */
export function Session({ row, folder, name, results, planned, busy, act, tell, onResults, onRun, onAsk, onNew, onShow, onTrash }: {
  row: StudySession
  /** The study's, so two studies' P01 are never taken for one. */
  folder: string
  name: string
  /** What the study's setup says is entered about it. */
  results?: Questionnaire
  /** The areas the study wants drawn on its video. */
  planned: string[]
  busy: boolean
  act: Lab['act']
  tell: Lab['tell']
  onResults: (results: Responses) => void
  /** Says whether it worked. */
  onRun: (command: StudyCommand) => Promise<boolean>
  onAsk: () => void
  onNew: () => void
  onShow: () => void
  onTrash: () => void
}): React.JSX.Element {
  const overview = useOverview(folder, row)
  const video = useRef<HTMLVideoElement | null>(null)
  const [plain, setPlain] = useState(false)
  const [broken, setBroken] = useState(false)
  const [full, setFull] = useState(false)
  const { drawn, save, read } = useAreas(row, tell)
  const [drawing, setDrawing] = useState(false)
  /** The video's width by its height, once it is known. */
  const [shape, setShape] = useState<number | null>(null)
  /** Where to go once the other video is loaded; the poster until someone moves the video. */
  const position = useRef(POSTER)
  const has = (name: StudySession['artifacts'][number]): boolean => row.artifacts.includes(name)
  const replay = has('replay')
  const source = replay && !plain ? 'replay' : has('screen') ? 'screen' : null
  const due = canValidate(row)
  const ring = [...new Set([Math.min, Math.max].map((end) => end(...row.ringDeg).toFixed(1)))].join('° to ')
  const asked = askedAfter(row)
  const missing = asked.some((item) => item.state === 'missing')
  const free = !busy
  const tool = (command: StudyCommand, label: string, name: string): React.JSX.Element =>
    <Button aria-label={name} title={name} disabled={!free} onClick={() => void onRun(command)}>{label}</Button>

  useEffect(() => {
    const change = (): void => setFull(document.fullscreenElement !== null)
    document.addEventListener('fullscreenchange', change)
    return () => document.removeEventListener('fullscreenchange', change)
  }, [])

  /** The player's own controls, where the timeline can't be: over the whole display, or for a session that has none. */
  const controls = full || overview === null
  const player = source && !broken ? video : null

  const copy = (from: StudyIds, to?: StudyIds): void => void act(() => window.lab.copyAreas(from, to)).then(read)
  const ids = { participant: row.participant, session: row.session }
  const areas = drawn?.areas ?? []
  const measurable = !lacksFixations(row)
  /** Areas are measured from the fixations, so those are found first. */
  const measure = (next: () => void): void => {
    video.current?.pause()
    if (measurable) next()
    else void onRun('fixations').then((worked) => { if (worked) next() })
  }

  return <>
    <Toolbar title={name} subtitle={about(row, `${day(row.timestamp)} at ${time.format(row.timestamp)}`)}>
      <Button variant="plain" className="button--icon" aria-label="Move to Trash…" title="Move to Trash…" disabled={!free} onClick={onTrash}><Trash2 size={16} aria-hidden="true" /></Button>
      <Button variant="plain" className="button--icon" aria-label={SHOW_IN_FILES} title={SHOW_IN_FILES} onClick={onShow}><Folder size={16} aria-hidden="true" /></Button>
      {due ? <Button variant="primary" className="button--next" disabled={!free} onClick={() => void onRun('validate')}>Check Accuracy</Button>
        : missing ? <Button variant="primary" className="button--next" disabled={!free} onClick={onAsk}>Ask Questionnaires…</Button>
        : <Button variant="primary" className="button--next" disabled={!free} onClick={onNew}>New Session</Button>}
    </Toolbar>
    <div className="page">
      <div className="columns">
        <div className="column">
          {player ? <div className="screen"><video ref={player} crossOrigin="anonymous" controls={controls} preload="metadata" onClick={() => { if (!controls) playOrPause(video.current) }} aria-label={source === 'replay' ? 'Screen video with the gaze on it' : 'Screen video'}
            src={`gaze-media://study/${row.participant}/${row.session}/${source}`} onError={() => setBroken(true)}
            onLoadedMetadata={({ currentTarget: player }) => { setShape(player.videoWidth / player.videoHeight); player.currentTime = Math.min(position.current, player.duration / 2) }}
            // The first press of Play starts at the start, not at the picture shown until then.
            onPlay={({ currentTarget: player }) => { if (position.current === POSTER) player.currentTime = position.current = 0 }}
            // Switching to the other video sets the old one back to the start, which is nobody's doing.
            onTimeUpdate={({ currentTarget: player }) => { if (player.readyState && Math.abs(player.currentTime - POSTER) > 0.05) position.current = player.currentTime }} />
            {drawing && shape && overview && <VideoAreas video={player} shape={shape} overview={overview} areas={areas} planned={planned} results={drawn!.results} onChange={save} onPicture={(name, make) => void act(async () => window.lab.savePicture(`${row.participant} ${row.session} ${name}`, await make()))} onDone={() => setDrawing(false)} />}</div>
            : <p className="stage">{broken ? `This video can’t be played here. ${SHOW_IN_FILES} opens its folder.` : 'No video was saved.'}</p>}
          {overview ? <SessionStrip key={`${folder}/${row.participant}/${row.session}`} overview={overview} video={player} areas={areas} results={drawn?.results} /> : overview === undefined && <StripReading video={player} />}
          <Attention row={row} problems={overview?.problems} />
        </div>
        <div className="column">
          <Recorded row={row} />
          {row.requested?.gaze !== 'none' && <Accuracy row={row} due={due} after="Not measured" />}
          {results && <Results items={results.items} entered={row.results ?? {}} onSave={onResults} />}
          <Group title="Analysis">
            <InAnalysis row={row} disabled={!free} onChange={(reason) => void act(() => window.lab.exclude(row, reason))} />
            {has('gaze') && has('screen') && <Row label="Gaze on the video" detail={row.ringDeg.length > 0 && `The ring is the measured error, ${ring}°`} control>
              {replay ? <Switch checked={!plain} onChange={(on) => setPlain(!on)} /> : tool('replay', 'Generate', 'Generate the gaze replay')}</Row>}
            {has('gaze') && <Row label="Fixations" wrong={row.fixations?.outOfDate}
              detail={row.fixations?.outOfDate ? 'Older than the CodeGRITS alignment' : row.fixations?.medianMs != null ? `Median ${Math.round(row.fixations.medianMs)} ms` : undefined}>
              {row.fixations && !row.fixations.outOfDate ? row.fixations.count.toLocaleString() : tool('fixations', 'Detect', 'Detect fixations')}</Row>}
            {has('gaze') && has('screen') && <Row label="Areas" wrong={Boolean(measurable && drawn?.problem)}
              detail={(!drawing && measurable && drawn?.problem) || (drawn && toDraw(planned, areas, areas, drawing && 'video'))}>
              {drawn?.other && !drawing && !areas.length && <Button disabled={!free} title={`Copy the areas of ${drawn.other.participant} ${drawn.other.session}`} onClick={() => measure(() => copy(drawn.other!, ids))}>
                Copy {drawn.other.participant === row.participant ? drawn.other.session : drawn.other.participant}’s</Button>}
              {Boolean(drawn?.takers) && measurable && !drawing && <Button disabled={!free} title="The other sessions of the same task and condition that have none of their own" onClick={() => copy(ids)}>
                Copy to {drawn!.takers} {drawn!.takers === 1 ? 'Other' : 'Others'}</Button>}
              <Button aria-label={drawing ? 'Done drawing areas' : 'Draw areas on the video'} disabled={!drawing && (!free || !drawn || !player || !overview)}
                onClick={() => measure(() => setDrawing(!drawing))}>{drawing ? 'Done' : areas.length ? 'Edit' : 'Draw'}</Button></Row>}
            {asked.length > 0 && <Row label="Questionnaires">{asked.every((item) => item.state === 'answered') ? asked.length === 1 && asked[0].score != null ? `Score ${Number(asked[0].score.toFixed(1))}` : 'Answered' : missing && !due ? 'Due now'
              : <Button aria-label="Ask questionnaires…" disabled={!free} onClick={onAsk}>{missing ? 'Ask…' : 'Skipped, Ask…'}</Button>}</Row>}
            {row.codegritsEnabled && !has('codegrits') && <Row label="Code positions" detail="From CodeGRITS">{tool('import-codegrits', 'Import', 'Import CodeGRITS')}</Row>}
          </Group>
        </div>
      </div>
    </div>
  </>
}
