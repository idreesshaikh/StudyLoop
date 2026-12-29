import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import type { Area, AreaResult, SessionOverview } from '@shared/study'
import { length, names, trialAt } from '../lib/areas'
import { clock, count, lasted } from '../lib/format'
import { Transport, playOrPause, usePosition } from './Transport'

/** The apps with a lane of their own; the rest share one. */
const APPS = 5
/** An app in front for less than this share of the session has no lane. */
const LISTED = 0.01

const HEIGHTS = { app: 14, trial: 14, gaze: 32, typing: 14, ai: 14, area: 14 }
const GAP = 10

interface Lane {
  id: string
  kind: keyof typeof HEIGHTS
  label: string
  /** The time it took, and the share of gaze lost meanwhile. */
  time?: string
  lost?: string
  spans?: [number, number][]
  /** When it was there at all; the whole session without it. */
  shown?: [number, number][]
}

const percent = (value: number | null): string => value === null ? '' : `${Math.round(value)}%`

/** One lane each, named where it is drawn, so nothing has to be looked up in a legend. */
function lanesOf({ apps, trials, gaze, typing, prompts, tools, accepted, durationMs }: SessionOverview, areas: Area[], results: AreaResult[]): Lane[] {
  const listed = apps.filter((app) => app.ms >= durationMs * LISTED)
  const [own, rest] = [listed.slice(0, APPS), listed.slice(APPS)]
  const seen = gaze.filter((value): value is number => value !== null)
  return [
    ...own.map((app): Lane => ({ id: app.name, kind: 'app', label: app.name, time: lasted(app.ms), lost: percent(app.lossPct), spans: app.spans })),
    ...rest.length ? [{ id: 'rest', kind: 'app' as const, label: count(rest.length, 'other app'), time: lasted(rest.reduce((sum, app) => sum + app.ms, 0)), spans: rest.flatMap((app) => app.spans) }] : [],
    ...trials.length ? [{ id: 'trials', kind: 'trial' as const, label: 'Trials', time: count(trials.flatMap(({ spans }) => spans).length, 'trial'), spans: trials.flatMap(({ spans }) => spans) }] : [],
    ...gaze.length ? [{ id: 'gaze', kind: 'gaze' as const, label: 'Eye tracking', lost: seen.length ? percent(100 - seen.reduce((sum, value) => sum + value, 0) / seen.length * 100) : '' }] : [],
    ...typing.length ? [{ id: 'typing', kind: 'typing' as const, label: 'Typing' }] : [],
    ...prompts.length || tools.length || accepted.length ? [{ id: 'ai', kind: 'ai' as const, label: 'AI use', time: prompts.length + accepted.length ? count(prompts.length + accepted.length, 'use') : '' }] : [],
    ...names(areas).map((name, index): Lane => {
      // While a new name is measured, the area keeps what it had.
      const result = results.find((item) => item.name === name) ?? results[index]
      return { id: `area ${name}`, kind: 'area', label: name, time: result && length(result.ms), spans: result?.visits, shown: result?.shown }
    })
  ]
}

const at = (spans: [number, number][], ms: number): boolean => spans.some(([from, to]) => ms >= from && ms < to)

/** Up to nine marks, 48 px or more apart: whole minutes, or seconds in a session shorter than two. */
export function ruler(durationMs: number, width: number): { ms: number; label: string }[] {
  const [unit, each, sizes] = durationMs < 120_000 ? ['s', 1000, [5, 10, 15, 30, 60]] as const : ['min', 60_000, [1, 2, 5, 10, 15, 30, 60, 120, 240]] as const
  const step = sizes.find((size) => durationMs / each / size <= Math.min(9, width / 48)) ?? sizes.at(-1)!
  return Array.from({ length: Math.floor(durationMs / each / step) + 1 }, (_, index) =>
    ({ ms: index * step * each, label: index ? String(index * step) : `0 ${unit}` }))
}

/** Its place on the page while the session is read; the video already plays. */
export const StripReading = ({ video }: { video: RefObject<HTMLVideoElement | null> | null }): React.JSX.Element =>
  <section className="timeline">{video && <Transport video={video} says="" />}<div className="rows strip strip--reading" /></section>

/**
 * One session as one picture: each app in front, an experiment's trials, the share of gaze the tracker saw, typing, and AI use, on one
 * clock with the video. Press or drag anywhere to move the video there; the space bar plays it.
 */
export function SessionStrip({ overview, video, areas = [], results = [] }: {
  overview: SessionOverview
  video: RefObject<HTMLVideoElement | null> | null
  areas?: Area[]
  results?: AreaResult[]
}): React.JSX.Element {
  const { durationMs, stepMs, apps, gaze, typing, prompts, tools, accepted } = overview
  const plot = useRef<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(0)
  const [position, setPosition] = usePosition(video, overview)
  const [hover, setHover] = useState<number | null>(null)

  useLayoutEffect(() => {
    const element = plot.current
    if (!element) return
    const observer = new ResizeObserver(() => setWidth(element.clientWidth))
    observer.observe(element)
    setWidth(element.clientWidth)
    return () => observer.disconnect()
  }, [])

  function seek(ms: number): void {
    const next = Math.min(durationMs, Math.max(0, ms))
    setPosition(next)
    if (video?.current) video.current.currentTime = Math.max(0, (next - overview.video.startMs) / 1000)
  }
  const pointed = (event: PointerEvent<HTMLElement>): number => {
    const box = event.currentTarget.getBoundingClientRect()
    return (event.clientX - box.left) / box.width * durationMs
  }
  function press(event: KeyboardEvent): void {
    if (event.key === ' ') {
      event.preventDefault()
      return playOrPause(video?.current ?? null)
    }
    const step = { ArrowLeft: -5e3, ArrowRight: 5e3, ArrowDown: -5e3, ArrowUp: 5e3, PageDown: -6e4, PageUp: 6e4, Home: -Infinity, End: Infinity }[event.key]
    if (step === undefined) return
    event.preventDefault()
    seek(step === -Infinity ? 0 : step === Infinity ? durationMs : position + step)
  }

  const lanes = lanesOf(overview, areas, results)
  const tops = lanes.map((_, index) => lanes.slice(0, index).reduce((sum, lane) => sum + HEIGHTS[lane.kind] + GAP, 0))
  const height = Math.max(0, (tops.at(-1) ?? 0) + (lanes.length ? HEIGHTS[lanes.at(-1)!.kind] : 0))

  const x = (ms: number): number => ms / durationMs * width
  const bar = Math.max(0.5, x(stepMs))
  const busiest = Math.max(1, ...typing)
  /** Bars of a lane's own height, one per step. */
  const bars = (values: number[], top: number, tall: number): string => values.map((value, index) => value > 0
    ? `M${(index * bar).toFixed(2)},${top + tall}v${(-value * tall).toFixed(2)}h${bar.toFixed(2)}V${top + tall}z` : '').join('')

  const shown = hover ?? position
  const app = apps.find(({ spans }) => at(spans, shown))
  const seen = gaze[Math.floor(shown / stepMs)]
  const says = [clock(Math.floor(shown / 1000)), app?.name, seen != null && `${100 - Math.round(seen * 100)}% of gaze lost`, trialAt(overview, shown)].filter(Boolean).join(', ')

  return (
    <section className="timeline" aria-label="Timeline">
      {video ? <Transport video={video} says={says} /> : <p className="transport" aria-hidden="true">{says}</p>}
      <div className={`rows strip${gaze.length ? '' : ' strip--unseen'}`}>
        <header><span>Time</span>{gaze.length > 0 && <span>Gaze lost</span>}</header>
        <div className="strip-body">
          <div className="strip-names" style={{ height }}>
            {lanes.map(({ id, kind, label }, index) => <span key={id} title={label} style={{ top: tops[index] + HEIGHTS[kind] / 2 }}>{label}</span>)}
          </div>
          <div ref={plot} className="strip-plot" style={{ height }} tabIndex={0} role="slider" aria-label="Position in the session" aria-valuemin={0}
            aria-valuemax={Math.round(durationMs / 1000)} aria-valuenow={Math.round(position / 1000)} aria-valuetext={hover === null ? says : clock(Math.floor(position / 1000))}
            onKeyDown={press} onPointerLeave={() => setHover(null)}
            onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); seek(pointed(event)) }}
            onPointerMove={(event) => { const ms = Math.min(durationMs, Math.max(0, pointed(event))); setHover(ms); if (event.buttons & 1) seek(ms) }}>
            {width > 0 && <svg width={width} height={height} aria-hidden="true">
              {lanes.map(({ id, kind, spans, shown = [[0, durationMs]] }, index) => {
                const [top, tall] = [tops[index], HEIGHTS[kind]]
                return <g key={id}>
                  {kind !== 'ai' && shown.map(([from, to]) => <rect key={from} x={x(from)} y={top} width={Math.max(1, x(to) - x(from))} height={tall} className="strip-ground" />)}
                  {/* One trial follows another: a gap tells them apart. */}
                  {spans?.map(([from, to]) => <rect key={from} x={x(from)} y={top} width={Math.max(1, x(to) - x(from) - (kind === 'trial' ? 1 : 0))} height={tall} className="strip-app" />)}
                  {kind === 'gaze' && <path d={bars(gaze.map((value) => value ?? 0), top, tall)} className="strip-bars" />}
                  {kind === 'typing' && <path d={bars(typing.map((value) => value && 0.25 + 0.75 * value / busiest), top, tall)} className="strip-bars" />}
                  {/* A prompt or an accepted suggestion is a dot, an agent's tool call a line, as in StudyLoop. */}
                  {kind === 'ai' && <>
                    {tools.map((ms, item) => <line key={item} x1={x(ms)} x2={x(ms)} y1={top + 2} y2={top + tall - 2} className="strip-tool" />)}
                    {[...prompts, ...accepted].map((ms, item) => <circle key={item} cx={x(ms)} cy={top + tall / 2} r={4} className="strip-prompt" />)}
                  </>}
                </g>
              })}
            </svg>}
            {hover !== null && <i className="strip-hover" style={{ left: `${hover / durationMs * 100}%` }} />}
            <i className="strip-now" style={{ left: `${position / durationMs * 100}%` }} />
          </div>
          {(['time', 'lost'] as const).map((key) => <div key={key} className="strip-values" style={{ height }}>
            {lanes.map((lane, index) => lane[key] && <span key={lane.id} style={{ top: tops[index] + HEIGHTS[lane.kind] / 2 }}>{lane[key]}</span>)}
          </div>)}
          <div className="strip-ruler" aria-hidden="true">
            {ruler(durationMs, width).map(({ ms, label }) => <span key={ms} style={{ left: `${ms / durationMs * 100}%` }}>{label}</span>)}
          </div>
        </div>
      </div>
    </section>
  )
}
