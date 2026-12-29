import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, expect, it } from 'vitest'
import type { StudySession } from '@shared/study'
import { readStudy, writeStudy } from '../src/main/studies'

const plan = { studyId: 'reading', title: 'Reading', protocolVersion: 7, sha256: 'a'.repeat(64), conditions: ['ai'], tasks: [{ id: 'one', title: 'One' }] }
let folder: string
beforeEach(async () => { folder = await mkdtemp(join(tmpdir(), 'studies-')) })
afterEach(() => rm(folder, { recursive: true, force: true }))

it('reads a study from its file, or from its sessions before it had one', async () => {
  expect(await readStudy(folder, [{ plan } as StudySession])).toMatchObject({ name: 'Reading', plan })
  await writeStudy(folder, { name: 'Code reading' })
  await writeStudy(folder, { plan })
  expect(await readStudy(folder, [])).toEqual({ folder, name: 'Code reading', plan })
  // Emptied in Setup, it has no plan, whatever its sessions were recorded with.
  await writeStudy(folder, { plan: null })
  expect(await readStudy(folder, [{ plan } as StudySession])).toEqual({ folder, name: 'Code reading' })
})

it('says that a protocol can’t be read, takes no other in its place, and accepts a new one', async () => {
  const file = join(folder, 'study.json')
  await writeFile(file, JSON.stringify({ name: 'Reading', plan: { ...plan, protocolVersion: 99 } }))
  const study = await readStudy(folder, [{ plan } as StudySession])
  expect(study).toMatchObject({ name: 'Reading', problem: expect.stringContaining('Import it from StudyLoop again') })
  expect(study.plan).toBeUndefined()
  await writeStudy(folder, { plan })
  expect(await readStudy(folder, [])).toEqual({ folder, name: 'Reading', plan })
})

it('never writes over a damaged study.json', async () => {
  const file = join(folder, 'study.json')
  await writeFile(file, '{"name": "Rea')
  expect((await readStudy(folder, [])).problem).toContain('can’t be read')
  await expect(writeStudy(folder, { name: 'New' })).rejects.toThrow('can’t be read')
  expect(await readFile(file, 'utf8')).toBe('{"name": "Rea')
})
