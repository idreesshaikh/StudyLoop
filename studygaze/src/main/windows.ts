import { app, BrowserWindow, screen, type Display } from 'electron'
import { MAC } from '@shared/system'

/** Tells every window: the study's own and Settings. */
export function broadcast(channel: string, ...args: unknown[]): void {
  for (const window of BrowserWindow.getAllWindows()) window.webContents.send(channel, ...args)
}

/** In front of every app, also while StudyGaze is hidden, as it is during a recording. */
export function toFront(window: BrowserWindow): void {
  if (MAC) app.show()
  if (window.isMinimized()) window.restore()
  window.show()
  app.focus({ steal: true })
}

/** The main display is the one recorded, so the participant sits at it. */
const atParticipant = (window: BrowserWindow): boolean => screen.getDisplayMatching(window.getBounds()).id === screen.getPrimaryDisplay().id

function centre(window: BrowserWindow, { workArea }: Display): void {
  const size = window.getBounds()
  const width = Math.min(size.width, workArea.width), height = Math.min(size.height, workArea.height)
  window.setBounds({ x: Math.round(workArea.x + (workArea.width - width) / 2), y: Math.round(workArea.y + (workArea.height - height) / 2), width, height })
}

/** For what they answer themselves. */
export function toParticipant(window: BrowserWindow): void {
  if (!atParticipant(window)) centre(window, screen.getPrimaryDisplay())
}

/** Off the participant's display, if this Mac has a second one. */
export function toResearcher(window: BrowserWindow): void {
  const second = screen.getAllDisplays().find(({ id }) => id !== screen.getPrimaryDisplay().id)
  if (second && atParticipant(window)) centre(window, second)
}

/** Out of the way, and back when its icon is chosen. */
export function hide(window: BrowserWindow): void {
  if (MAC) app.hide()
  else window.minimize()
}

/** Gives the keyboard back to the app the participant works in. On a second display the window stays in view, else it hides. */
export function aside(window: BrowserWindow): void {
  if (!MAC && !atParticipant(window)) return window.blur()
  hide(window)
  if (MAC) setTimeout(() => { if (!window.isDestroyed() && !atParticipant(window)) app.show() }, 300)
}
