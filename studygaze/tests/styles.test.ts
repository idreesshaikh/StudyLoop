import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'

const css = readFileSync(new URL('../src/renderer/src/styles/global.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
const values = (property: string): string[] => [...css.matchAll(new RegExp(`(?<![\\w-])${property}: ([^;}]+)`, 'g'))].map((match) => match[1])
const pixels = (value: string): number[] => [...value.matchAll(/(\d+(?:\.\d+)?)px/g)].map((match) => Number(match[1]))

/* One scale for every page, so things line up: a new size is a decision here, not a number somewhere in the file. */
it('keeps text to one size per role', () => {
  const sizes = new Set(values('font-size').flatMap(pixels))
  // secondary, titles, the participant's screens, clock; everything else has the body's 13
  expect([...sizes].sort((a, b) => a - b)).toEqual([12, 15, 32, 56])
})

it('keeps corners to three sizes: small controls, controls and surfaces', () => {
  const radii = new Set(values('border-radius').flatMap(pixels))
  expect([...radii].filter((value) => value > 4).sort((a, b) => a - b)).toEqual([6, 8, 12])
})

it('keeps spacing on a four-point grid', () => {
  const off = ['gap', 'padding', 'margin', 'padding-(?:top|right|bottom|left)', 'margin-(?:top|right|bottom|left)']
    .flatMap((property) => values(property)).filter((value) => pixels(value).some((n) => n > 2 && n % 4 !== 0))
  expect(off).toEqual([])
})
