import type { Area, AreaResult, Box, Look, SessionOverview } from '@shared/study'

/** The part of a box the pointer took hold of: its edges, or none of them for its inside. */
export interface Grip { left?: boolean; right?: boolean; top?: boolean; bottom?: boolean }

/** What a new box is pulled out of the point by. */
export const CORNER: Grip = { right: true, bottom: true }

const limit = (value: number, most = 1): number => Math.min(most, Math.max(0, value))
const round = (value: number): number => Math.round(value * 10000) / 10000

/** The part of a box at a point, an edge up to (dx, dy) away; null beside the box. */
export function gripAt({ x, y, width, height }: Box, [px, py]: [number, number], dx: number, dy: number): Grip | null {
  if (px < x - dx || px > x + width + dx || py < y - dy || py > y + height + dy) return null
  const near = (value: number, edge: number, by: number): boolean => Math.abs(value - edge) <= by
  return { left: near(px, x, dx), right: near(px, x + width, dx), top: near(py, y, dy), bottom: near(py, y + height, dy) }
}

/** The box after a pull: it stays on the screen, and an edge pulled past the other turns it over. */
export function pulled({ x, y, width, height }: Box, { left, right, top, bottom }: Grip, dx: number, dy: number): Box {
  const inside = !left && !right && !top && !bottom
  const span = (from: number, size: number, low: boolean | undefined, high: boolean | undefined, by: number): [number, number] => {
    if (inside) return [round(limit(from + by, 1 - size)), size]
    const [a, b] = [low ? limit(from + by) : from, high ? limit(from + size + by) : from + size].sort((one, other) => one - other)
    return [round(a), round(round(b) - round(a))]
  }
  const [[l, w], [t, h]] = [span(x, width, left, right, dx), span(y, height, top, bottom, dy)]
  return { x: l, y: t, width: w, height: h }
}

export function cursor(grip: Grip | null): string {
  if (!grip) return 'crosshair'
  const { left, right, top, bottom } = grip
  if ((left && top) || (right && bottom)) return 'nwse-resize'
  if ((right && top) || (left && bottom)) return 'nesw-resize'
  return left || right ? 'ew-resize' : top || bottom ? 'ns-resize' : 'move'
}

/** The app in front at a time from the session's start. */
export const frontAt = ({ apps }: SessionOverview, ms: number): string | undefined =>
  apps.find(({ spans }) => spans.some(([from, to]) => ms >= from && ms < to))?.name

/** The trial shown at a time from the session's start. */
export const trialAt = ({ trials }: SessionOverview, ms: number): string | undefined =>
  trials.find(({ spans }) => spans.some(([from, to]) => ms >= from && ms < to))?.name

export const names = (areas: Area[]): string[] => [...new Set(areas.map((area) => area.name))]

/** The planned areas that aren't drawn yet. */
const undrawn = (planned: string[], areas: Area[]): string[] =>
  planned.filter((name) => !areas.some((area) => area.name.trim().toLowerCase() === name.toLowerCase()))

/** What stands beside the button that draws them. `here` are those of the picture or video that is shown. */
export function toDraw(planned: string[], all: Area[], here: Area[], drawing: false | string): string | false {
  const [next] = undrawn(planned, here)
  if (drawing) return next ? `Drag around “${next}”` : `Drag on the ${drawing}`
  const left = undrawn(planned, all)
  return left.length > 0 && (left.length === 1 ? `“${left[0]}” isn’t drawn yet` : `${left.length} aren’t drawn yet: ${left.join(', ')}`)
}

/** What a new area is called: the next one the study planned, or a number. */
export function freeName(areas: Area[], planned: string[] = []): string {
  const [next] = undrawn(planned, areas)
  if (next) return next
  let number = areas.length + 1
  while (areas.some((area) => area.name === `Area ${number}`)) number++
  return `Area ${number}`
}

/** The cells a focus map has each way, whatever the area's shape: it is stretched over the area. */
export const CELLS = 128

/** Every value spread as a normal curve along the rows (step 1) or the columns (step CELLS), without adding to it. */
function spreadAlong(values: Float32Array, sigma: number, step: number): Float32Array {
  const across = step === 1 ? CELLS : 1
  const weights = Array.from({ length: Math.ceil(3 * sigma) + 1 }, (_, away) => Math.exp(-(away ** 2) / (2 * sigma ** 2)))
  const all = 2 * weights.reduce((one, other) => one + other) - weights[0]
  const result = new Float32Array(values.length)
  for (let line = 0; line < CELLS; line++) for (let cell = 0; cell < CELLS; cell++) {
    const value = values[line * across + cell * step]
    if (!value) continue
    const last = Math.min(CELLS - 1, cell + weights.length - 1)
    for (let to = Math.max(0, cell - weights.length + 1); to <= last; to++) result[line * across + to * step] += value * weights[Math.abs(to - cell)] / all
  }
  return result
}

/** How long each cell was looked at, every fixation spread by the gaze error; all as shares of what the map covers. */
function heat(points: [x: number, y: number, ms: number][], [dx, dy]: [number, number]): Float32Array {
  const cell = (share: number): number => Math.floor(limit(share, 0.9999) * CELLS)
  const sums = new Float32Array(CELLS * CELLS)
  for (const [x, y, ms] of points) sums[cell(y) * CELLS + cell(x)] += ms
  return spreadAlong(spreadAlong(sums, Math.max(0.5, dx * CELLS), 1), Math.max(0.5, dy * CELLS), CELLS)
}

/** Each cell as a share of the one with the most. */
function relative(map: Float32Array): Float32Array {
  const most = map.reduce((one, other) => Math.max(one, other))
  return map.map((value) => value / most)
}

/** How long each cell of an area was looked at, as a share of the cell looked at longest: only on the app and in the
 * trial in the picture, since in another one there was something else at that place. A fixation is spread by the measured
 * gaze error; without one, or without fixations while the area was there, there is no map. */
export function focus({ x, y, width, height, from_ms = 0, to_ms = Infinity }: Area, { points, spread }: AreaResult, front = '', during = (_at: number): boolean => true): Float32Array | null {
  const there = points.filter(([, , , at, app]) => at >= from_ms && at < to_ms && app === front && during(at))
  if (!spread || !there.length) return null
  return relative(heat(there.map(([px, py, ms]) => [(px - x) / width, (py - y) / height, ms]), [spread[0] / width, spread[1] / height]))
}

/** Everyone's map of one picture. Each session weighs the same, however long it looked. */
export function focusOfAll(looks: Look[]): Float32Array | null {
  const all = new Float32Array(CELLS * CELLS)
  for (const { points, spread } of looks) if (spread && points.length) {
    const whole = points.reduce((sum, [, , ms]) => sum + ms, 0)
    heat(points.map(([x, y, ms]) => [x, y, ms / whole]), spread).forEach((value, cell) => { all[cell] += value })
  }
  return all.some(Boolean) ? relative(all) : null
}

/** A mean in ms with the standard deviation, which a single value has none of. */
export interface Mean { mean: number; sd: number | null }

export function meanOf(values: number[]): Mean | null {
  if (!values.length) return null
  const mean = values.reduce((sum, value) => sum + value) / values.length
  return { mean, sd: values.length > 1 ? Math.sqrt(values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (values.length - 1)) : null }
}

const written = ({ mean, sd }: Mean, unit = 1): string => [mean, sd].filter((value) => value !== null).map((value) => (value / unit).toFixed(1)).join(' ± ')

/** "1.4 ± 0.3 s". */
export const seconds = (value: Mean | null): string => value ? `${written(value, 1000)} s` : '—'

/** How a picture was rated with a statement: in how many sessions, and "5.2 ± 0.9". Of two answers it is the second's share, "63%". */
export function ratedAs(statement: string, looks: Look[], two = false): { sessions: number; rating: string } {
  const given = looks.flatMap(({ ratings }) => ratings[statement] ?? [])
  const mean = meanOf(given)
  return { sessions: given.length, rating: !mean ? '—' : two ? `${Math.round(mean.mean * 100)}%` : written(mean) }
}

/** What everyone looked at in an area of a picture, which may have several parts: in how many sessions, for how long in all of them, and when
 * those that did looked first. A fixation counts where its centre is, as in the exported tables. */
export function lookedAt(parts: Box[], looks: Look[]): { sessions: number; time: Mean | null; first: Mean | null } {
  const inside = looks.map(({ points }) => points.filter(([px, py]) =>
    parts.some(({ x, y, width, height }) => px >= x && px < x + width && py >= y && py < y + height)))
  const firsts = inside.filter((points) => points.length).map((points) => Math.min(...points.map(([, , , at]) => at)))
  return { sessions: firsts.length, time: meanOf(inside.map((points) => points.reduce((sum, [, , ms]) => sum + ms, 0))), first: meanOf(firsts) }
}

/** "18.9 s", "1:19 min". */
export const length = (ms: number): string => ms < 59_950 ? `${(ms / 1000).toFixed(1)} s`
  : `${Math.floor(Math.round(ms / 1000) / 60)}:${String(Math.round(ms / 1000) % 60).padStart(2, '0')} min`

/** "26.6 s (25.7 s to 26.6 s)": the time on an area, and on the same area made smaller and larger by the gaze error where that changes it. */
export function between({ ms, lowMs, highMs }: Pick<AreaResult, 'ms' | 'lowMs' | 'highMs'>): string {
  const [low, high] = [lowMs, highMs].map((value) => length(value ?? ms))
  return low === high ? length(ms) : `${length(ms)} (${low} to ${high})`
}
