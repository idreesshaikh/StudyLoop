/** "1 event", "1,200 events". */
export function count(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`
}

export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(' ')
}

/** What went wrong, without Electron's own words around it. */
export function errorMessage(reason: unknown): string {
  return reason instanceof Error ? reason.message.replace(/^Error invoking remote method '[^']+': (Error: )?/, '') : String(reason)
}

/** "25 min", "3 h 05 min". */
export function minutes(n: number): string {
  const hours = Math.floor(n / 60)
  return hours ? `${hours} h ${String(n % 60).padStart(2, '0')} min` : `${n} min`
}

/** About how long something took: "33 s", then as `minutes` says it. */
export function lasted(ms: number): string {
  return ms < 59_500 ? `${Math.max(1, Math.round(ms / 1000))} s` : minutes(Math.round(ms / 60_000))
}

/** 75 s is "00:01:15". */
export function clock(totalSeconds: number): string {
  return [Math.floor(totalSeconds / 3600), Math.floor(totalSeconds / 60) % 60, totalSeconds % 60]
    .map((n) => String(n).padStart(2, '0')).join(':')
}

/** Facts in one line that starts with a capital: "Without AI, Dec 24", "AI only, Dec 24". */
export function facts(...parts: (string | false | null | undefined)[]): string {
  const text = parts.filter(Boolean).join(', ')
  return text.replace(/^(ai\b|.)/, (start) => start.toUpperCase())
}

export const time = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' })

/** "today", "yesterday", "Dec 24", or "Dec 24, 2025" once the year is over. */
export function day(at: number, now = new Date()): string {
  const then = new Date(at)
  const midnight = (date: Date): number => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const ago = Math.round((midnight(now) - midnight(then)) / 86_400_000)
  if (ago === 0) return 'today'
  if (ago === 1) return 'yesterday'
  return then.toLocaleDateString(undefined, { day: 'numeric', month: 'short', ...then.getFullYear() !== now.getFullYear() && { year: 'numeric' } })
}
