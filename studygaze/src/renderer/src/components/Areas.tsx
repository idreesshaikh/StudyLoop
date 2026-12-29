import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject } from 'react'
import { ImageDown, Trash2 } from 'lucide-react'
import type { Area, AreaResult, Box, SessionAreas, SessionOverview, StudySession } from '@shared/study'
import { CELLS, CORNER, between, cursor, focus, freeName, frontAt, gripAt, length, pulled, trialAt, type Grip } from '../lib/areas'
import { clock, cn, count } from '../lib/format'
import type { Lab } from '../lib/lab'
import { usePosition } from './Transport'
import { Button, Row, Select, Switch, TextInput } from './UI'

/** A click, not an area. */
const SMALLEST = 0.01

export interface Areas {
  /** Null until they are read. */
  drawn: SessionAreas | null
  /** Shown at once; saved and measured when nothing has changed for a moment. */
  save: (areas: Area[]) => void
  /** Reads them again, after a copy. */
  read: () => void
}

/** The session's areas, measured again when its fixations were. */
export function useAreas(row: StudySession, tell: Lab['tell']): Areas {
  const { participant, session, fixations, artifacts, trials } = row
  const [drawn, setDrawn] = useState<SessionAreas | null>(null)
  const turn = useRef(0)
  const waiting = useRef<{ areas: Area[]; timer: number } | null>(null)

  const ask = (next?: Area[]): void => {
    const mine = ++turn.current
    tell(async () => {
      const answer = await window.lab.areas({ participant, session }, next)
      if (mine === turn.current) setDrawn(answer)
    })
  }
  const flush = (): void => {
    if (!waiting.current) return
    window.clearTimeout(waiting.current.timer)
    ask(waiting.current.areas)
    waiting.current = null
  }
  const possible = artifacts.includes('gaze') && artifacts.includes('screen')
  useEffect(() => { if (possible) ask() }, [possible, fixations?.count, fixations?.outOfDate, trials])
  useEffect(() => flush, [])

  return { drawn, read: () => ask(), save: (areas) => {
    turn.current++ // an answer on its way is about what was there before
    setDrawn((previous) => previous && { ...previous, areas, takers: 0 })
    if (waiting.current) window.clearTimeout(waiting.current.timer)
    waiting.current = { areas, timer: window.setTimeout(flush, 250) }
  } }
}

/** How dark the places are that were never looked at. */
const DARK = 0.75

/** What was looked at in an area shows through: a heatmap that darkens the rest, so what was looked at can be read. */
export function Focus({ map, ref, ...props }: { map: Float32Array; ref: RefObject<HTMLCanvasElement | null>; style?: React.CSSProperties }): React.JSX.Element {
  useEffect(() => {
    const picture = new ImageData(CELLS, CELLS)
    map.forEach((value, cell) => { picture.data[cell * 4 + 3] = 255 * DARK * (1 - value) })
    ref.current!.getContext('2d')!.putImageData(picture, 0, 0)
  }, [map])
  return <canvas ref={ref} width={CELLS} height={CELLS} aria-hidden="true" {...props} />
}

/** What shows a map over it, and the size it has of its own. */
type Shown = HTMLVideoElement | HTMLImageElement
const sizeOf = (shown: Shown): [number, number] =>
  shown instanceof HTMLVideoElement ? [shown.videoWidth, shown.videoHeight] : [shown.naturalWidth, shown.naturalHeight]

/** A part of a video or picture in its own size, with the map of what was looked at in it. */
export async function pictureOf(shown: Shown, { x, y, width, height }: Box, map: HTMLCanvasElement): Promise<Uint8Array> {
  const canvas = document.createElement('canvas')
  const [across, down] = sizeOf(shown)
  canvas.width = Math.max(1, Math.round(width * across))
  canvas.height = Math.max(1, Math.round(height * down))
  const context = canvas.getContext('2d')!
  context.drawImage(shown, x * across, y * down, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height)
  context.drawImage(map, 0, 0, canvas.width, canvas.height)
  const file = await new Promise<Blob | null>((done) => canvas.toBlob(done, 'image/png'))
  if (!file) throw new Error('The picture could not be made.')
  return new Uint8Array(await file.arrayBuffer())
}

/** Covers a picture of this shape, and not what is beside it, in a frame of 16 by 9. */
export const covering = (shape: number): React.CSSProperties => ({ aspectRatio: shape, ...shape > 16 / 9 ? { width: '100%' } : { height: '100%' } })

const place = ({ x, y, width, height }: Box): React.CSSProperties =>
  ({ left: `${x * 100}%`, top: `${y * 100}%`, width: `${width * 100}%`, height: `${height * 100}%` })

/** Its name stands above it and hides none of it, unless that is outside the picture. */
const named = ({ x, y }: Box): string => cn('area', y < 0.06 && 'area--top', x > 0.7 && 'area--right')

/** Where the areas of a picture are, while nobody changes them. */
export const Outlines = ({ shape, areas }: { shape: number; areas: Area[] }): React.JSX.Element =>
  <div className="area-layer area-layer--still" style={covering(shape)}>
    {areas.map((area, index) => <div key={index} className={named(area)} style={place(area)}><span>{area.name}</span></div>)}
  </div>

type Change = (next: Partial<Area>) => void

/** What is known of one area, beside it: its name, when it counts, and what was looked at in it. */
function AreaPanel({ area, children, says, onChange, onPicture, onDelete, onClose }: {
  area: Area
  /** When it counts. */
  children: ReactNode
  says: ReactNode
  onChange: Change
  /** Null while there is nothing to see. */
  onPicture?: (() => void) | null
  onDelete: () => void
  onClose: () => void
}): React.JSX.Element {
  const panel = useRef<HTMLDivElement | null>(null)
  const field = useRef<HTMLInputElement | null>(null)
  const [name, setName] = useState(area.name)
  useEffect(() => { panel.current?.showPopover(); field.current?.select() }, [])
  return (
    <div ref={panel} popover="manual" className="area-panel" role="dialog" aria-label={area.name}
      onKeyDown={(event) => { if (event.key === 'Escape' || (event.key === 'Enter' && event.target === field.current)) { event.stopPropagation(); onClose() } }}>
      <TextInput ref={field} aria-label="Name" value={name} maxLength={80} spellCheck={false} onChange={({ target }) => {
        setName(target.value)
        if (target.value.trim()) onChange({ name: target.value.trim() })
      }} />
      <div>
        {children}
        <div className="row">
          <div className="row-text" role="status">{says}</div>
          <div className="area-tools">
            {onPicture !== undefined && <Button variant="plain" className="button--icon" aria-label="Save as a picture…" title="Save as a picture…" disabled={!onPicture} onClick={() => onPicture?.()}><ImageDown size={16} aria-hidden="true" /></Button>}
            <Button variant="plain" className="button--icon" aria-label="Delete the area" title="Delete the area" onClick={onDelete}><Trash2 size={16} aria-hidden="true" /></Button>
          </div>
        </div>
      </div>
    </div>
  )
}

/** When an area on a video counts. */
function AreaTimes({ area, trials, position, onChange }: { area: Area; /** Their names. */ trials: string[]; position: number; onChange: Change }): React.JSX.Element {
  /** The app the switch turns on and off again. */
  const app = useRef(area.app)
  const { from_ms: from, to_ms: to } = area
  const now = Math.round(position)
  const at = (label: string, value: number | undefined, otherwise: string, key: 'from_ms' | 'to_ms', possible: boolean): React.JSX.Element =>
    <Row label={label}><span>{value === undefined ? otherwise : clock(Math.floor(value / 1000))}</span>
      {value === undefined ? <Button aria-label={`${label}: set to where the video is`} title="Set to where the video is" disabled={!possible} onClick={() => onChange({ [key]: now })}>Set Here</Button>
        : <Button aria-label={`${label}: clear`} onClick={() => onChange({ [key]: undefined })}>Clear</Button>}</Row>
  return <>
    {app.current && <Row label={`Only in ${app.current}`} control><Switch checked={area.app !== undefined} onChange={(on) => onChange({ app: on ? app.current : undefined })} /></Row>}
    {(trials.length > 0 || area.trial) && <Row label="During" control><Select value={area.trial ?? ''} onChange={({ target }) => onChange({ trial: target.value || undefined })}>
      <option value="">Whole session</option>
      {[...new Set([...trials, ...area.trial ? [area.trial] : []])].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).map((name) => <option key={name}>{name}</option>)}</Select></Row>}
    {at('From', from, 'Start', 'from_ms', now < (to ?? Infinity))}
    {at('To', to, 'End', 'to_ms', now > (from ?? 0))}
  </>
}

/** Over what is recorded of one session, while its areas are drawn. */
export function VideoAreas({ video, shape, overview, areas, planned, results, onChange, onPicture, onDone }: {
  video: RefObject<HTMLVideoElement | null>
  shape: number
  overview: SessionOverview
  areas: Area[]
  planned: string[]
  results: AreaResult[]
  onChange: (areas: Area[]) => void
  onPicture: (name: string, make: () => Promise<Uint8Array>) => void
  onDone: () => void
}): React.JSX.Element {
  const [position] = usePosition(video, overview)
  const front = frontAt(overview, position)
  const trial = trialAt(overview, position)
  const resultOf = ({ name }: Area): AreaResult | undefined => results.find((result) => result.name === name)
  // Only what is on the screen now: over another app's or trial's picture the map would say something untrue.
  const look = useCallback((area: Area) => {
    const result = resultOf(area)
    return result ? focus(area, result, front, (at) => trialAt(overview, at) === trial) : null
  }, [results, front, trial])
  return <AreaLayer shape={shape} areas={areas} planned={planned} fresh={{ ...front && { app: front }, ...trial && { trial } }} look={look} onChange={onChange} onDone={onDone}
    there={({ from_ms = 0, to_ms = Infinity, app, trial: during }) => position >= from_ms && position < to_ms && (!app || app === front) && (!during || during === trial)}
    onPicture={(area, map) => onPicture(area.name, () => pictureOf(video.current!, area, map))}
    rows={(area, change) => <AreaTimes area={area} trials={overview.trials.map(({ name }) => name)} position={position} onChange={change} />}
    says={(area) => {
      const result = resultOf(area)
      return result && <>
        <span title={result.lowMs === null ? undefined : 'In brackets: with the area smaller, and larger, by the measured gaze error'}>{between(result)}</span>
        <small>{count(result.fixations, 'fixation')} in {count(result.visits.length, 'visit')}</small></>
    }} />
}

/** Over a video or picture while areas are drawn on it: drag for a new one, drag one or its edge to change it, press one to name it. */
export function AreaLayer({ shape, areas, planned, fresh, there = () => true, look, rows, says, onChange, onPicture, onDone }: {
  /** The width by the height of what is under it. */
  shape: number
  areas: Area[]
  /** What the study wants drawn, in order. */
  planned: string[]
  /** What a new area has besides its place. */
  fresh: Partial<Area>
  /** Whether an area counts in what is shown now. */
  there?: (area: Area) => boolean
  /** The map for an area. */
  look?: (area: Area) => Float32Array | null
  /** For the panel beside the chosen area: when it counts, and what was looked at in it. */
  rows: (area: Area, change: Change) => ReactNode
  says: (area: Area) => ReactNode
  onChange: (areas: Area[]) => void
  onPicture?: (area: Area, map: HTMLCanvasElement) => void
  onDone: () => void
}): React.JSX.Element {
  const layer = useRef<HTMLDivElement | null>(null)
  const [selected, select] = useState<number | null>(null)
  const [held, hold] = useState<{ index: number; grip: Grip; from: [number, number]; box: Box; now: Box } | null>(null)

  // With enlarged text the button that starts this stands below the video.
  useEffect(() => { void layer.current?.scrollIntoView({ block: 'nearest' }) }, [])
  // Escape first leaves the area, then the drawing.
  useEffect(() => {
    const leave = (event: globalThis.KeyboardEvent): void => { if (event.key === 'Escape' && !event.defaultPrevented && selected === null) onDone() }
    window.addEventListener('keydown', leave)
    return () => window.removeEventListener('keydown', leave)
  })

  const change = (index: number, next: Partial<Area>): void => onChange(areas.map((area, item) => item === index ? { ...area, ...next } : area))
  const remove = (index: number): void => { select(null); onChange(areas.filter((_, item) => item !== index)) }
  /** All of them, those that count now over those that don't, and the chosen one on top. */
  const shown = areas.map((area, index) => ({ area, index, order: index === selected ? 2 : Number(there(area)) })).sort((a, b) => a.order - b.order)

  const point = ({ clientX, clientY }: PointerEvent): [number, number] => {
    const { left, top, width, height } = layer.current!.getBoundingClientRect()
    return [(clientX - left) / width, (clientY - top) / height]
  }
  function under([x, y]: [number, number]): { index: number; grip: Grip } | null {
    const { width, height } = layer.current!.getBoundingClientRect()
    for (const { area, index } of [...shown].reverse()) {
      const grip = gripAt(area, [x, y], 6 / width, 6 / height)
      if (grip) return { index, grip }
    }
    return null
  }
  const moved = (event: PointerEvent, { box, grip, from }: NonNullable<typeof held>): Box => {
    const [x, y] = point(event)
    return pulled(box, grip, x - from[0], y - from[1])
  }

  function press(event: PointerEvent<HTMLDivElement>): void {
    if (event.button !== 0) return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    const from = point(event)
    const hit = under(from)
    const box = hit ? areas[hit.index] : { x: from[0], y: from[1], width: 0, height: 0 }
    hold({ index: hit?.index ?? areas.length, grip: hit?.grip ?? CORNER, from, box, now: box })
    select(hit?.index ?? null)
  }
  function drag(event: PointerEvent<HTMLDivElement>): void {
    if (held) return hold({ ...held, now: moved(event, held) })
    event.currentTarget.style.cursor = cursor(under(point(event))?.grip ?? null)
  }
  function release(event: PointerEvent<HTMLDivElement>): void {
    if (!held) return
    hold(null)
    const { index } = held
    const { x, y, width, height } = moved(event, held)
    const [dx, dy] = point(event).map((value, axis) => Math.abs(value - held.from[axis]))
    if (width < SMALLEST || height < SMALLEST || Math.max(dx, dy) < SMALLEST / 4) return
    if (index < areas.length) return change(index, { x, y, width, height })
    onChange([...areas, { name: freeName(areas, planned), x, y, width, height, ...fresh }])
    select(index)
  }
  /** The arrow keys move an area, and with Shift its lower right corner. */
  function type(event: KeyboardEvent, index: number): void {
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
    if (event.key === 'Backspace' || event.key === 'Delete') remove(index)
    else if (event.key === 'Escape') select(null)
    else if (step) {
      const { x, y, width, height } = pulled(areas[index], event.shiftKey ? CORNER : {}, step[0] * 0.002, step[1] * 0.002)
      if (width >= SMALLEST && height >= SMALLEST) change(index, { x, y, width, height })
    } else return
    event.preventDefault()
  }

  const chosen = selected === null ? undefined : areas[selected]
  const map = useMemo(() => chosen && look ? look(chosen) : null, [chosen, look])
  const canvas = useRef<HTMLCanvasElement | null>(null)
  /** While the area is pulled the map would say something untrue. */
  const seen = map && !held && there(chosen!) ? map : null
  return <>
    <div ref={layer} className="area-layer" style={covering(shape)}
      onPointerDown={press} onPointerMove={drag} onPointerUp={release} onPointerCancel={() => hold(null)}>
      {shown.map(({ area, index, order }) => <button key={index} type="button" className={cn(named(held?.index === index ? held.now : area), !order && 'area--away')} aria-pressed={index === selected}
        style={place(held?.index === index ? held.now : area)} onKeyDown={(event) => type(event, index)}
        // The pointer is followed above; this is Return and the space bar.
        onClick={({ detail }) => { if (detail === 0) select(index) }}>{seen && index === selected && <Focus map={seen} ref={canvas} />}<span>{area.name}</span></button>)}
      {held?.index === areas.length && <div className="area" style={place(held.now)} />}
    </div>
    {chosen && !held && <AreaPanel key={selected} area={chosen} says={says(chosen)} onChange={(next) => change(selected!, next)}
      onPicture={onPicture && (seen && (() => onPicture(chosen, canvas.current!)))} onDelete={() => remove(selected!)} onClose={() => select(null)}>{rows(chosen, (next) => change(selected!, next))}</AreaPanel>}
  </>
}
