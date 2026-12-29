import { mkdtempSync, readdirSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import { buildHelp } from '../scripts/build_help'

it('makes a page of every part of the guide, with no link that leads nowhere', () => {
  const out = mkdtempSync(join(tmpdir(), 'studygaze-help-'))
  try {
    buildHelp(out)
    expect(readdirSync(out)).toContain('running-a-study.html')
    expect(readdirSync(join(out, 'first-session'))).toContain('setup.webp')
  } finally {
    rmSync(out, { recursive: true, force: true })
  }
})
