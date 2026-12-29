import { expect, it } from 'vitest'
import type { PagePart } from '@shared/study'
import { seconds } from '../src/renderer/src/lib/areas'
import { outline } from '../src/renderer/src/lib/pages'

const part = (kind: PagePart['kind'], section: string, text: string, ...looks: PagePart['looks']): PagePart => ({ kind, section, text, looks })
const page = {
  page: 'docs.example.org/start', conditions: ['Short', 'Long', 'Long'],
  parts: [
    part('heading', 'Start', 'Start', [0, 900, 100], [1, 900, 0], [2, 900, 0]),
    part('text', 'Start', 'Hello', [0, 900, 300], [1, 900, 0], [2, 900, 0]),
    part('heading', 'Start › Usage', 'Usage', [0, 900, 0], [1, 0, 0], [2, 500, 0]),
    part('code', 'Start › Usage', 'run()', [0, 900, 1000], [1, 0, 0], [2, 500, 500]),
    part('heading', 'Start › Usage', 'Usage', [1, 500, 200]), // another section of that name, not on everyone's page
    part('heading', 'More', 'More', [0, 0, 0], [1, 500, 0], [2, 0, 0])
  ]
}

it('counts who saw each part of a page, and a heading for its whole section', () => {
  const { sessions, rows } = outline(page)
  expect(sessions).toBe(3)
  expect(rows.map(({ text, inView, lookedAt }) => [text, inView, lookedAt])).toEqual([
    ['Start', 3, 3], ['Hello', 3, 1], ['Usage', 2, 2], ['run()', 2, 2], ['Usage', 1, 1], ['More', 1, 0]
  ])
  expect(seconds(rows[3].time)).toBe('0.5 ± 0.5 s') // who didn't look counts with 0
})

it('shows one condition alone', () => {
  const { sessions, rows } = outline(page, 'Long')
  expect(sessions).toBe(2)
  expect([rows[0].lookedAt, rows[1].lookedAt, rows[3].lookedAt]).toEqual([2, 0, 1])
})
