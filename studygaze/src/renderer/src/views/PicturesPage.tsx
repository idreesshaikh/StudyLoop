import { useEffect, useMemo, useRef, useState } from 'react'
import { ImageDown } from 'lucide-react'
import { foldersOf, picturesFor, trialOf, type Pictures } from '@shared/protocol'
import { points } from '@shared/questionnaire/model'
import type { Rated } from '@shared/questionnaires'
import { lacksFixations, type Area, type Look, type PictureResults, type StudySession } from '@shared/study'
import { AreaLayer, covering, Focus, Outlines, pictureOf } from '../components/Areas'
import { Button, Group, Row, Select, Switch, Toolbar } from '../components/UI'
import { focusOfAll, lookedAt, names, ratedAs, seconds, toDraw } from '../lib/areas'
import { count, facts } from '../lib/format'
import type { Lab } from '../lib/lab'
import { arrows } from '../lib/arrows'

/** The picture that was looked at last, to come back to. */
let last = ''

const WHOLE = { x: 0, y: 0, width: 1, height: 1 }

/** The study's pictures: what everyone looked at on each, and the areas that are drawn there once for every session. */
export function PicturesPage({ pictures: { folder, files }, planned, statements, conditions, sessions, busy, act, tell }: {
  pictures: Pictures
  /** The areas the study wants to know about. */
  planned: string[]
  /** What each picture is rated with. */
  statements: Rated[]
  conditions: string[]
  sessions: StudySession[]
  busy: boolean
  act: Lab['act']
  tell: Lab['tell']
}): React.JSX.Element {
  const [file, choose] = useState(files.includes(last) ? last : files[0])
  last = file
  const [found, setFound] = useState<PictureResults | null>(null)
  const [areas, setAreas] = useState<Area[] | null>(null)
  const [condition, compare] = useState('')
  const [mapped, setMapped] = useState(true)
  const [drawing, setDrawing] = useState(false)
  /** The picture's width by its height, once it is there. */
  const [shape, setShape] = useState<number | null>(null)
  const image = useRef<HTMLImageElement | null>(null)
  const canvas = useRef<HTMLCanvasElement | null>(null)
  /** One after another, so that the newest areas are the ones that stay. */
  const saving = useRef<Promise<unknown>>(Promise.resolve())

  /** Whether a picture was shown in more than one condition: otherwise the picture says which one it was. */
  const shared = conditions.length > 1 && files.some((name) => !foldersOf(name).some((folder) => picturesFor([`${folder}/`], conditions).length))
  const saved = sessions.filter((row) => row.stage === 'saved')
  const without = saved.filter((row) => !row.simulated && row.role !== 'pilot' && lacksFixations(row))
  const measured = saved.map((row) => [row.participant, row.session, row.fixations?.count, row.fixations?.outOfDate, row.trials].join('/')).join()
  useEffect(() => tell(async () => setAreas(await window.lab.pictureAreas(folder))), [])
  useEffect(() => {
    let stopped = false
    tell(async () => {
      const results = await window.lab.pictureResults(folder)
      if (!stopped) setFound(results)
    })
    return () => { stopped = true }
  }, [measured])

  const trial = trialOf(file)
  const looksIn = (name: string): Look[] => (found?.sessions ?? []).filter((one) => !name || one.condition === name).flatMap(({ pictures }) => pictures[trial] ?? [])
  const looks = useMemo(() => looksIn(condition), [found, condition, trial])
  const map = useMemo(() => focusOfAll(looks), [looks])
  const mine = areas?.filter((area) => !area.trial || area.trial === trial) ?? []
  const save = (next: Area[]): void => {
    const all = [...areas!.filter((area) => !mine.includes(area)), ...next]
    setAreas(all)
    tell(() => saving.current = saving.current.catch(() => {}).then(() => window.lab.pictureAreas(folder, all)))
  }
  /** Which sessions are not in the map of all, and why. */
  const apart = condition ? [] : found?.notes ?? []
  const seen = map && mapped && !drawing && shape ? map : null

  return <>
    <Toolbar title={trial} subtitle={`Picture ${files.indexOf(file) + 1} of ${files.length}`}>
      <Button variant="plain" className="button--icon" aria-label="Save as a picture…" title="Save as a picture…" disabled={busy || !seen}
        onClick={() => void act(async () => window.lab.savePicture([trial, condition, count(looks.length, 'session')].filter(Boolean).join(', '), await pictureOf(image.current!, WHOLE, canvas.current!)))}><ImageDown size={16} aria-hidden="true" /></Button>
    </Toolbar>
    <div className="page">
      <div className="columns">
        <div className="column">
          <div className="screen">
            <img key={file} ref={image} crossOrigin="anonymous" src={`gaze-media://study/pictures/${encodeURIComponent(folder)}/${encodeURIComponent(file)}`} alt={trial}
              onLoad={({ currentTarget: { naturalWidth, naturalHeight } }) => setShape(naturalWidth / naturalHeight)} />
            {seen && <Focus map={seen} ref={canvas} style={covering(shape!)} />}
            {drawing && shape && areas && <AreaLayer key={`areas/${file}`} shape={shape} areas={mine} planned={planned} fresh={{ trial }} onChange={save} onDone={() => setDrawing(false)}
              rows={(area, change) => <Row label="On every picture" control><Switch checked={!area.trial} onChange={(on) => change({ trial: on ? undefined : trial })} /></Row>}
              says={(area) => {
                const { sessions, time } = lookedAt([area], looks)
                return looks.length > 0 && <><span>{seconds(time)}</span><small>{sessions} of {count(looks.length, 'session')}</small></>
              }} />}
            {!drawing && shape && <Outlines shape={shape} areas={mine} />}
          </div>
          <nav className="filmstrip" aria-label="Pictures" onKeyDown={(event) => arrows(event, 'ArrowLeft', 'ArrowRight')}>
            {files.map((name) => <button key={name} type="button" aria-label={trialOf(name)} title={trialOf(name)} aria-current={name === file || undefined}
              onClick={() => { if (name !== file) { setShape(null); choose(name) } }}><img loading="lazy" decoding="async" src={`gaze-media://study/pictures/${encodeURIComponent(folder)}/${encodeURIComponent(name)}`} alt="" /></button>)}
          </nav>
          {statements.length > 0 && <Group title="Ratings" detail="Mean ± SD"><table className="figures">
            <thead><tr><td /><th scope="col">Sessions</th><td /><th scope="col">Rating</th></tr></thead>
            <tbody>{statements.flatMap(({ survey, id, text, scale }) => (shared ? conditions : ['']).map((under) => {
              const theirs = looksIn(under)
              const two = points(scale).length === 2
              const { sessions, rating } = ratedAs(`${survey}/${id}`, theirs, two)
              return <tr key={`${survey}/${id}/${under}`}><th scope="row">{text}<small>{facts(under, two ? `share of “${scale.highLabel}”` : `${scale.min} to ${scale.max}`)}</small></th>
                <td>{theirs.length ? `${sessions} of ${theirs.length}` : '—'}</td><td /><td>{rating}</td></tr>
            }))}</tbody></table></Group>}
          {mine.length > 0 && <Group title="Areas" detail="Mean ± SD"><table className="figures">
            <thead><tr><td /><th scope="col">Sessions</th><th scope="col">Time</th><th scope="col">First look</th></tr></thead>
            <tbody>{names(mine).flatMap((name) => (shared ? conditions : ['']).map((under) => {
              const theirs = looksIn(under)
              const { sessions, time, first } = lookedAt(mine.filter((area) => area.name === name), theirs)
              return <tr key={`${name}/${under}`}><th scope="row">{name}{under && <small>{facts(under)}</small>}</th>
                <td>{theirs.length ? `${sessions} of ${theirs.length}` : '—'}</td><td>{seconds(time)}</td><td>{seconds(first)}</td></tr>
            }))}</tbody></table></Group>}
        </div>
        <div className="column">
          <Group title="Analysis">
            <Row label="Focus map" detail={!found ? undefined : looks.length ? <span title={apart.join('\n')}>{facts(count(looks.length, 'session'), apart.length > 0 && `${apart.length} left out`)}</span> : 'Nothing to show yet'} control>
              <Switch checked={mapped && Boolean(map)} disabled={!map || drawing} onChange={setMapped} /></Row>
            {shared && <Row label="Condition" control><Select value={condition} onChange={({ target }) => compare(target.value)}>
              <option value="">All</option>{conditions.map((name) => <option key={name}>{name}</option>)}</Select></Row>}
            <Row label="Fixations" detail={without.length > 0 && `Missing in ${count(without.length, 'session')}`}>
              {without.length ? <Button disabled={busy} onClick={() => void act(window.lab.detectFixations)}>Detect</Button> : looks.reduce((sum, { points }) => sum + points.length, 0).toLocaleString()}</Row>
            <Row label="Areas" detail={areas && toDraw(planned, areas, mine, drawing && 'picture')}>
              <Button aria-label={drawing ? 'Done drawing areas' : 'Draw areas on the picture'} disabled={!areas || !shape} onClick={() => setDrawing(!drawing)}>{drawing ? 'Done' : mine.length ? 'Edit' : 'Draw'}</Button></Row>
          </Group>
        </div>
      </div>
    </div>
  </>
}
