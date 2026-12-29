import { promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { Area, AreaResult, Box, Look, SessionOverview } from '@shared/study'
import { checkedAreas, copyAreas, lastDrawn, readAreas, takers, writeAreas } from '../src/main/areas'
import { CELLS, CORNER, between, cursor, focus, focusOfAll, freeName, gripAt, length, lookedAt, names, pulled, ratedAs, seconds, toDraw, trialAt } from '../src/renderer/src/lib/areas'

const box = { x: 0.2, y: 0.2, width: 0.4, height: 0.4 }
const area = (name: string, more: Partial<Area> = {}): Area => ({ name, ...box, ...more })

describe('what was looked at in an area', () => {
  const result = (...points: AreaResult['points']): AreaResult => ({ name: 'Chat', ms: 0, lowMs: 0, highMs: 0, fixations: 0, visits: [], shown: [], points, spread: [0.01, 0.02] })
  const at = (map: Float32Array | null, x: number, y: number): number => map![Math.floor((y - box.y) / box.height * CELLS) * CELLS + Math.floor((x - box.x) / box.width * CELLS)]

  it('is clearest where the eyes were longest, and spread by the gaze error', () => {
    const map = focus(area('Chat'), result([0.3, 0.3, 200, 0, 'Safari'], [0.5, 0.5, 300, 900, 'Safari'], [0.5, 0.5, 100, 2000, 'Safari']), 'Safari')
    expect(at(map, 0.5, 0.5)).toBe(1)
    expect(at(map, 0.3, 0.3)).toBeCloseTo(0.5)
    // One error away, to the side as far as down: about 0.6 of the most, give or take a cell.
    for (const value of [at(map, 0.51, 0.5), at(map, 0.5, 0.52)]) expect(Math.abs(value - Math.exp(-0.5))).toBeLessThan(0.16)
    expect(at(map, 0.4, 0.4)).toBeCloseTo(0)
  })

  it('gives a range only where the gaze error changes the time', () => {
    expect(between({ ms: 26600, lowMs: 25700, highMs: 26600 })).toBe('26.6 s (25.7 s to 26.6 s)')
    for (const lowMs of [22900, 22880, null]) expect(between({ ms: 22900, lowMs, highMs: lowMs })).toBe('22.9 s')
  })

  it('leaves out other apps, other times, and a session whose error is not known', () => {
    const seen = result([0.3, 0.3, 200, 500, 'Safari'], [0.5, 0.5, 200, 1500, 'Safari'], [0.4, 0.4, 900, 500, 'Terminal'])
    const map = focus(area('Chat', { to_ms: 1000 }), seen, 'Safari')
    expect([at(map, 0.3, 0.3), at(map, 0.5, 0.5), at(map, 0.4, 0.4)].map(Math.round)).toEqual([1, 0, 0])
    expect(focus(area('Chat'), seen, 'Finder')).toBeNull()
    // Another trial had another picture in the same place.
    const overview = { trials: [{ name: 'cat', spans: [[0, 1000], [3000, 4000]] }, { name: 'dog', spans: [[1000, 2000]] }] } as unknown as SessionOverview
    expect([500, 1500, 2500, 3000].map((ms) => trialAt(overview, ms))).toEqual(['cat', 'dog', undefined, 'cat'])
    const dog = focus(area('Chat'), seen, 'Safari', (ms) => trialAt(overview, ms) === 'dog')
    expect([at(dog, 0.3, 0.3), at(dog, 0.5, 0.5)].map(Math.round)).toEqual([0, 1])
    expect(focus(area('Chat'), { ...seen, spread: null }, 'Safari')).toBeNull()
  })
})

describe('what everyone looked at on a picture', () => {
  const look = (...points: Look['points']): Look => ({ points, spread: [0.01, 0.01], ratings: {} })
  const at = (map: Float32Array | null, x: number, y: number): number => map![Math.floor(y * CELLS) * CELLS + Math.floor(x * CELLS)]

  it('weighs each session the same, however long it looked', () => {
    const map = focusOfAll([look([0.2, 0.2, 100, 0]), look([0.8, 0.8, 5000, 0]), look([0.8, 0.8, 100, 0]), { points: [[0.5, 0.5, 900, 0]], spread: null, ratings: {} }, look()])
    expect(at(map, 0.8, 0.8)).toBe(1)
    expect(at(map, 0.2, 0.2)).toBeCloseTo(0.5)
    expect(at(map, 0.5, 0.5)).toBe(0)
    expect(focusOfAll([look()])).toBeNull()
  })

  it('says how many looked, for how long, and when first', () => {
    const left = { x: 0, y: 0, width: 0.5, height: 1 }
    const looks = [look([0.1, 0.5, 200, 900], [0.9, 0.5, 200, 100], [0.2, 0.5, 100, 400]), look([0.4, 0.5, 300, 100]), look([0.5, 0.5, 400, 0]), look()]
    const said = (parts: Box[], from = looks): unknown[] => { const { sessions, time, first } = lookedAt(parts, from); return [sessions, seconds(time), seconds(first)] }
    expect(lookedAt([left], looks)).toMatchObject({ time: { mean: 150 }, first: { mean: 250 } })
    expect(said([left])).toEqual([2, '0.1 ± 0.2 s', '0.3 ± 0.2 s'])
    expect(said([left, { ...left, x: 0.5 }])).toEqual([3, '0.3 ± 0.2 s', '0.1 ± 0.1 s'])
    expect(said([left], looks.slice(1, 2))).toEqual([1, '0.3 s', '0.1 s'])
    expect(said([left], [])).toEqual([0, '—', '—'])
  })

  it('says how it was rated by those who did', () => {
    const given: Look['ratings'][] = [{ nice: 6 }, { nice: 3 }, {}]
    const looks = given.map((ratings) => ({ ...look(), ratings }))
    expect([ratedAs('nice', looks), ratedAs('nice', looks.slice(1)), ratedAs('calm', looks)]).toEqual([
      { sessions: 2, rating: '4.5 ± 2.1' }, { sessions: 1, rating: '3.0' }, { sessions: 0, rating: '—' }])
    const bought = [1, 0, 1].map((buy) => ({ ...look(), ratings: { buy } }))
    expect([ratedAs('buy', bought, true), ratedAs('nice', bought, true)]).toEqual([{ sessions: 3, rating: '67%' }, { sessions: 0, rating: '—' }])
  })
})

describe('drawing an area', () => {
  it('takes hold of the inside, an edge or a corner', () => {
    const grip = (x: number, y: number) => gripAt(box, [x, y], 0.01, 0.01)
    expect(cursor(grip(0.4, 0.4))).toBe('move')
    expect(cursor(grip(0.6, 0.4))).toBe('ew-resize')
    expect(cursor(grip(0.4, 0.195))).toBe('ns-resize')
    expect(cursor(grip(0.6, 0.6))).toBe('nwse-resize')
    expect(cursor(grip(0.6, 0.2))).toBe('nesw-resize')
    expect(cursor(grip(0.65, 0.4))).toBe('crosshair')
  })

  it('keeps an area on the screen and its size while it is moved', () => {
    expect(pulled(box, {}, 0.9, -0.9)).toEqual({ x: 0.6, y: 0, width: 0.4, height: 0.4 })
  })

  it('pulls one edge and leaves the other where it was, also past it', () => {
    expect(pulled(box, { right: true }, 0.1, 0.3)).toEqual({ ...box, width: 0.5 })
    expect(pulled(box, { right: true }, -0.5, 0)).toEqual({ ...box, x: 0.1, width: 0.1 })
    expect(pulled({ x: 0.5, y: 0.5, width: 0, height: 0 }, CORNER, -0.2, -0.7)).toEqual({ x: 0.3, y: 0, width: 0.2, height: 0.5 })
  })

  it('names a new one by a number that is free, and counts two of one name once', () => {
    expect(freeName([])).toBe('Area 1')
    expect(freeName([area('Chat'), area('Area 3')])).toBe('Area 4')
    // What the study planned comes first, in its order.
    const planned = ['Price tag', 'Warning sign']
    expect([freeName([], planned), freeName([area('price tag ')], planned), freeName(planned.map((name) => area(name)), planned)]).toEqual(['Price tag', 'Warning sign', 'Area 3'])
    expect(names([area('Chat'), area('Code'), area('Chat')])).toEqual(['Chat', 'Code'])
  })

  it('says which planned areas are still to be drawn', () => {
    const planned = ['Price tag', 'Warning sign']
    const tag = [area('Price tag')]
    expect(toDraw([], [], [], false)).toBe(false)
    expect(toDraw([], [], [], 'video')).toBe('Drag on the video')
    expect(toDraw(planned, [], [], false)).toBe('2 aren’t drawn yet: Price tag, Warning sign')
    expect(toDraw(planned, tag, [], false)).toBe('“Warning sign” isn’t drawn yet')
    // On a second picture the first one comes again.
    expect(toDraw(planned, tag, [], 'picture')).toBe('Drag around “Price tag”')
    expect(toDraw(planned, tag, tag, 'picture')).toBe('Drag around “Warning sign”')
    expect(toDraw(planned, planned.map((name) => area(name)), planned.map((name) => area(name)), 'picture')).toBe('Drag on the picture')
  })

  it('says a length as a researcher would', () => {
    expect([length(400), length(59_940), length(59_960), length(79_043)]).toEqual(['0.4 s', '59.9 s', '1:00 min', '1:19 min'])
  })
})

describe('areas.json', () => {
  let root: string
  const session = async (participant: string, taskId: string, condition?: string): Promise<string> => {
    const directory = join(root, participant, 'S01')
    await fs.mkdir(directory, { recursive: true })
    await fs.writeFile(join(directory, 'studygaze-study.json'), JSON.stringify({ taskId, condition }))
    return directory
  }
  beforeEach(async () => { root = await fs.mkdtemp(join(tmpdir(), 'studygaze-areas-')) })
  afterEach(() => fs.rm(root, { recursive: true, force: true }))

  it('is there while there are areas, and nothing else is left in the folder', async () => {
    const directory = await session('P01', 'one')
    expect(await readAreas(directory)).toEqual([])
    await writeAreas(directory, [area('Chat', { from_ms: 5, app: 'Safari' })])
    expect(await readAreas(directory)).toEqual([area('Chat', { from_ms: 5, app: 'Safari' })])
    expect(await fs.readdir(directory)).toEqual(['areas.json', 'studygaze-study.json'])
    await writeAreas(directory, [])
    expect(await fs.readdir(directory)).toEqual(['studygaze-study.json'])
  })

  it('takes only what an area has, and says which one is wrong', async () => {
    expect(checkedAreas([{ ...area(' Chat '), extra: 1, from_ms: null }, area('Eyes', { app: 'PsychoPy', trial: 'cat' })])).toEqual([area('Chat'), area('Eyes', { app: 'PsychoPy', trial: 'cat' })])
    for (const wrong of [area(' '), area('Chat', { x: NaN }), area('Chat', { to_ms: -1 }), null]) expect(() => checkedAreas([wrong])).toThrow()
    const directory = await session('P01', 'one')
    await fs.writeFile(join(directory, 'areas.json'), 'not JSON')
    await expect(readAreas(directory)).rejects.toThrow('areas.json in the folder “S01” can’t be read')
  })

  it('offers the areas drawn last for the same task, or else for the same condition', async () => {
    const [first, second, other] = [await session('P01', 'one'), await session('P02', 'one'), await session('P03', 'two')]
    const ids = { participant: 'P04', session: 'S01' }
    await session('P04', 'one')
    expect(await lastDrawn(root, ids)).toBeNull()
    for (const [index, directory] of [second, first, other].entries()) {
      await writeAreas(directory, [area('Chat')])
      await fs.utimes(join(directory, 'areas.json'), index, index)
    }
    expect(await lastDrawn(root, ids)).toEqual({ participant: 'P01', session: 'S01' })
    // Another text on the same page: the condition says more than the task.
    await session('P05', 'three', 'With AI')
    expect(await lastDrawn(root, { participant: 'P05', session: 'S01' })).toBeNull()
    await writeAreas(await session('P06', 'four', 'With AI'), [area('Chat')])
    expect(await lastDrawn(root, { participant: 'P05', session: 'S01' })).toEqual({ participant: 'P06', session: 'S01' })
  })

  it('goes to every session of the same task and condition, and never over areas of their own', async () => {
    const from = { participant: 'P01', session: 'S01' }
    const people = await Promise.all(['P01', 'P02', 'P03', 'P04'].map((name) => session(name, 'one', 'With AI')))
    people.push(await session('P05', 'one', 'Without AI'), await session('P06', 'two', 'With AI'))
    for (const directory of people) {
      await fs.mkdir(join(directory, 'gaze'))
      await fs.writeFile(join(directory, 'gaze', 'gaze.h5'), '')
    }
    await session('P07', 'one', 'With AI') // prepared, not recorded
    const [first, second, third, fourth] = people
    const who = async (): Promise<string> => (await takers(root, from, await readAreas(first))).map((ids) => ids.participant).join()
    await writeAreas(first, [area('Pop-up', { to_ms: 5 })])
    expect(await who()).toBe('')
    await writeAreas(first, [area('Chat'), area('Pop-up', { to_ms: 5 })])
    await writeAreas(third, [area('Mine')])
    expect(await who()).toBe('P02,P04')
    expect(await copyAreas(root, from)).toBe('Copied to 2 sessions. “Pop-up” had a time of its own, so draw it there.')
    expect(await Promise.all([second, third, fourth].map(readAreas))).toEqual([[area('Chat')], [area('Mine')], [area('Chat')]])
    expect(await who()).toBe('')
    // Drawn anew: the copies follow, except the one that was changed since.
    await writeAreas(fourth, [area('Chat', { x: 0.2 })])
    await writeAreas(first, [area('Chat', { x: 0.1 })])
    expect(await who()).toBe('P02')
    expect(await copyAreas(root, from, { participant: 'P05', session: 'S01' })).toBeNull()
    expect(await readAreas(people[4])).toEqual([area('Chat', { x: 0.1 })])
  })
})
