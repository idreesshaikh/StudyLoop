import type { KeyboardEvent } from 'react'

/** Moves through a list of buttons with two of the arrow keys, choosing each, as in any Mac source list. */
export function arrows(event: KeyboardEvent<HTMLElement>, back: string, on: string, rowsOf = 'button'): void {
  if (event.key !== back && event.key !== on) return
  const rows = [...event.currentTarget.querySelectorAll<HTMLButtonElement>(`${rowsOf}:enabled`)]
  const next = rows[rows.indexOf(document.activeElement as HTMLButtonElement) + (event.key === on ? 1 : -1)]
  event.preventDefault()
  next?.focus()
  next?.click()
}
