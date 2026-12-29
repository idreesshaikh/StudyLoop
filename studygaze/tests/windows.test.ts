import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { BrowserWindow, Rectangle } from 'electron'
import { MAC } from '@shared/system'
import { aside, toFront, toParticipant, toResearcher } from '../src/main/windows'

const { app, screen } = vi.hoisted(() => ({ app: { show: vi.fn(), hide: vi.fn(), focus: vi.fn() }, screen: { displays: [] as { id: number; workArea: Rectangle }[] } }))
vi.mock('electron', () => ({
  app, BrowserWindow: {}, screen: {
    getPrimaryDisplay: () => screen.displays[0], getAllDisplays: () => screen.displays,
    getDisplayMatching: ({ x }: Rectangle) => screen.displays.find(({ workArea }) => x >= workArea.x && x < workArea.x + workArea.width)
  }
}))
const monitor = { id: 7, workArea: { x: 0, y: 25, width: 2560, height: 1415 } }
const laptop = { id: 1, workArea: { x: 2560, y: 200, width: 1200, height: 700 } }

let at: Rectangle
const window = { getBounds: () => at, setBounds: (next: Rectangle) => { at = next }, isDestroyed: () => false, isMinimized: () => false, show: vi.fn(), minimize: vi.fn(), blur: vi.fn() } as unknown as BrowserWindow
beforeEach(() => { vi.useFakeTimers(); vi.clearAllMocks(); at = { x: 640, y: 300, width: 1280, height: 840 } })
afterEach(() => { vi.useRealTimers() })

it('stands on the laptop while the participant sits at the monitor, and comes over only for their questions', () => {
  screen.displays = [monitor, laptop]
  toResearcher(window)
  expect(at).toEqual({ x: 2560, y: 200, width: 1200, height: 700 })
  aside(window)
  expect(MAC ? app.hide : window.blur).toHaveBeenCalledOnce()
  vi.runAllTimers()
  if (MAC) expect(app.show).toHaveBeenCalledOnce()
  else expect(window.minimize).not.toHaveBeenCalled()

  toParticipant(window)
  expect(at).toEqual({ x: 680, y: 383, width: 1200, height: 700 })
  at = { x: 2600, y: 220, width: 1100, height: 660 }
  toResearcher(window) // where the researcher put it on their own display, it stays
  expect(at.x).toBe(2600)
})

it('stays hidden while it records on the only display', () => {
  screen.displays = [monitor]
  const before = at
  toResearcher(window)
  toParticipant(window)
  expect(at).toBe(before)
  aside(window)
  expect(MAC ? app.hide : window.minimize).toHaveBeenCalledOnce()
  vi.runAllTimers()
  expect(app.show).not.toHaveBeenCalled()
  toFront(window)
  if (MAC) expect(app.show).toHaveBeenCalledOnce()
  expect(window.show).toHaveBeenCalledOnce()
  expect(app.focus).toHaveBeenCalledWith({ steal: true })
})
