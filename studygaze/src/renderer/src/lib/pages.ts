import type { PagePart, PageResults } from '@shared/study'
import { meanOf, type Mean } from './areas'

export type Page = PageResults['pages'][number]

export interface PartRow {
  kind: PagePart['kind']
  text: string
  /** How many of the sessions had it in view, and how many looked at it. */
  inView: number
  lookedAt: number
  time: Mean | null
}

/** A part, or the heading at this place with everything under it. */
function under(parts: PagePart[], at: number): PagePart[] {
  const { kind, section } = parts[at]
  if (kind !== 'heading') return [parts[at]]
  const end = parts.findIndex((part, index) => index > at && (!`${part.section} › `.startsWith(`${section} › `) || part.kind === 'heading' && part.section === section))
  return parts.slice(at, end < 0 ? undefined : end)
}

/** A page as its parts in order, with what the sessions of a condition, or all, looked at. A heading stands for its whole section. */
export function outline({ parts, conditions }: Page, condition = ''): { sessions: number; rows: PartRow[] } {
  const counts = conditions.map((name) => !condition || name === condition)
  return {
    sessions: counts.filter(Boolean).length,
    rows: parts.map(({ kind, text }, at) => {
      const shown = conditions.map(() => 0)
      const looked = conditions.map(() => 0)
      for (const { looks } of under(parts, at)) for (const [session, shownMs, ms] of looks) {
        shown[session] += shownMs
        looked[session] += ms
      }
      const mine = (values: number[]): number[] => values.filter((_, session) => counts[session])
      return { kind, text, inView: mine(shown).filter(Boolean).length, lookedAt: mine(looked).filter(Boolean).length, time: meanOf(mine(looked)) }
    })
  }
}
