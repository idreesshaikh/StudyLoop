import { promises as fs } from 'node:fs'
import { EventEmitter } from 'node:events'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { BrowserWindow } from 'electron'
import { checkedPlan, picturesFor, picturesOf, type Pictures } from '@shared/protocol'
import { planOf, setupOf, surveysOf } from '@shared/setup'
import { addPictures, left, note, pictureAt, shownIn } from '../src/main/pictures'
import { writeStudy } from '../src/main/studies'
import { StudyController } from '../src/main/study'
import type { BrowserBridge } from '../src/main/browser-bridge'
import type { Recorder } from '../src/main/recorder'

vi.mock('electron', () => ({ app: { show: () => {}, focus: () => {} }, BrowserWindow: { getAllWindows: () => [] }, dialog: {}, shell: {}, powerSaveBlocker: { start: () => 1, stop: () => {} } }))

const PNG = Buffer.from('89504e470d0a1a0a', 'hex')
let root: string, study: string, chosen: string
beforeEach(async () => {
  root = await fs.realpath(await fs.mkdtemp(join(tmpdir(), 'studygaze-pictures-')))
  study = join(root, 'study'); chosen = join(root, 'Paintings')
  await fs.mkdir(study); await fs.mkdir(chosen)
  for (const name of ['10 Lake.png', '2 Forest.PNG', '1 Harbour, night.png']) await fs.writeFile(join(chosen, name), PNG)
})
afterEach(() => fs.rm(root, { recursive: true, force: true }))

const pictures = (files: string[], over: Partial<Pictures> = {}): Pictures => ({ folder: 'Paintings', files, seconds: 5, random: true, ...over })

it('copies a folder of pictures into the study, by name, and leaves those of earlier sessions alone', async () => {
  await fs.writeFile(join(chosen, '.DS_Store'), '')
  await fs.writeFile(join(chosen, 'notes.txt'), '')
  const files = ['1 Harbour, night.png', '2 Forest.PNG', '10 Lake.png']
  expect(await addPictures(study, [chosen])).toEqual({ folder: 'Paintings', files })
  expect(await addPictures(study, [join(chosen, '2 Forest.PNG')])).toEqual({ folder: 'Paintings 2', files: ['2 Forest.PNG'] })
  expect((await fs.readdir(join(study, 'pictures', 'Paintings'))).sort()).toEqual([...files].sort())
  expect(pictureAt(study, 'Paintings', '2 Forest.PNG')).toBe(join(study, 'pictures', 'Paintings', '2 Forest.PNG'))
  for (const [folder, file] of [['..', 'study.json'], ['Paintings', '../../study.json'], ['Paintings', '.hidden.png']]) {
    expect(() => pictureAt(study, folder, file)).toThrow('Invalid picture name')
  }
})

it('keeps the folders that say which condition or task a picture is for', async () => {
  for (const file of ['Bold/Tides/1.png', 'Bold/Tides/10.png', 'Bold/Bees/1.png', 'Plain/Tides/1.png', 'Plain/Tides/drafts/1.png', '.old/1.png']) {
    await fs.mkdir(join(chosen, file, '..'), { recursive: true })
    await fs.writeFile(join(chosen, file), PNG)
  }
  const { files } = await addPictures(study, [chosen])
  expect(files).toEqual(['1 Harbour, night.png', '2 Forest.PNG', '10 Lake.png', 'Bold/Bees/1.png', 'Bold/Tides/1.png', 'Bold/Tides/10.png', 'Plain/Tides/1.png'])
  for (const file of files) await fs.access(pictureAt(study, 'Paintings', file))
  // The folders of the conditions themselves, chosen together.
  expect((await addPictures(study, [join(chosen, 'Bold'), join(chosen, 'Plain')])).files).toEqual(files.slice(3))

  const plan = checkedPlan({ ...planOf({ ...setupOf(undefined, []), conditions: ['bold', 'Plain'], tasks: ['Tides', 'Bees'], pictures: pictures(files) }, 'Study')!, sha256: 'a'.repeat(64) })
  const loose = files.slice(0, 3), id = (title: string) => plan.tasks.find((task) => task.title === title)!.id
  expect(picturesOf({ plan, condition: 'bold', taskId: id('Tides') })).toEqual([...loose, 'Bold/Tides/1.png', 'Bold/Tides/10.png'])
  expect(picturesOf({ plan, condition: 'Plain', taskId: id('Bees') })).toEqual(loose)
  expect(picturesOf({ plan })).toEqual(loose)
  // The Finder’s “With/without” is “With:without” on the drive.
  expect(picturesFor(['With:without/1.png'], ['With/without'])).toHaveLength(1)
})

it('says which picture can’t be used, and copies none', async () => {
  const refused = async (name: string, bytes: Buffer | string, reason: string): Promise<void> => {
    await fs.writeFile(join(chosen, name), bytes)
    await expect(addPictures(study, [chosen])).rejects.toThrow(reason)
    await fs.rm(join(chosen, name))
  }
  await refused('phone.heic', PNG, '“phone.heic” is neither PNG nor JPEG')
  await refused('renamed.jpg', 'ftypheic', '“renamed.jpg” can’t be read as a picture')
  await refused('10 Lake.jpg', PNG, 'Two pictures are called “10 Lake”')
  await fs.mkdir(join(root, 'Empty'))
  await expect(addPictures(study, [join(root, 'Empty')])).rejects.toThrow('no PNG or JPEG pictures in “Empty”')
  await expect(fs.access(join(study, 'pictures'))).rejects.toThrow()
})

it('draws an order for each session and goes on after the last one shown', async () => {
  const files = Array.from({ length: 12 }, (_, index) => `${index + 1}.png`)
  const order = await left(pictures(files), 's P01 S01', study)
  expect(order).not.toEqual(files)
  expect([...order].sort()).toEqual([...files].sort())
  expect(await left(pictures(files), 's P02 S01', study)).not.toEqual(order)
  expect(await left(pictures(files, { random: false }), 's P01 S01', study)).toEqual(files)

  await note(study, 1790000000000.4, null, null)
  await note(study, 1790000001000, order[0], null)
  await note(study, 1790000006000, null, null)
  expect(await left(pictures(files), 's P01 S01', study)).toEqual(order.slice(1))
})

it('writes the table that StudyTrace reads trials from', async () => {
  await note(study, 1790000000000.44, '1 “Harbour”, "night".png', { x: 0.125, y: 0, width: 0.75, height: 1 })
  await note(study, 1790000005000, null, null)
  expect(await fs.readFile(join(study, 'trials.csv'), 'utf8')).toBe('time,trial,x,y,width,height\n1790000000000.4,"1 “Harbour”, ""night""",0.12500,0.00000,0.75000,1.00000\n1790000005000.0,,,,,\n')
  expect(await shownIn(study)).toEqual(['1 “Harbour”, "night"'])
})

it('keeps the pictures in the plan, which refuses a path in their names', () => {
  const setup = { ...setupOf(undefined, []), pictures: pictures(['a.png']) }
  const plan = checkedPlan({ ...planOf(setup, 'Study')!, sha256: 'a'.repeat(64) })
  expect(plan.pictures).toEqual(setup.pictures)
  expect(setupOf(plan, []).pictures).toEqual(setup.pictures)
  expect(planOf({ ...setup, pictures: null }, 'Study')).toBeNull()
  for (const wrong of [pictures(['../a.png']), pictures(['a/../../b.png']), pictures(['a//b.png']), pictures(['a/b/c/d.png']), pictures([]), pictures(['a.png'], { seconds: 0 }), pictures(['a.png'], { folder: 'a/b' })]) {
    expect(() => checkedPlan({ ...plan, pictures: wrong })).toThrow()
  }
})

it('shows a recording’s pictures, notes them in its folder, and ends the one that Esc cut short', async () => {
  const { files } = await addPictures(study, [chosen])
  const shown = pictures(files, { random: false })
  const setup = { ...setupOf(undefined, []), pictures: shown, questionnaires: [{ id: 'taste', version: '1.0', title: 'Taste', timing: 'each-picture' as const, language: 'en', scoring: 'none' as const, translations: { de: { liked: 'Gefällt mir' } },
    items: [{ id: 'liked', text: 'I like it', scale: { min: 1, max: 7, lowLabel: 'No', highLabel: 'Yes' } }] }] }
  const surveys = surveysOf(setup).map((survey) => ({ ...survey, sha256: 'b'.repeat(64) }))
  const plan = checkedPlan({ ...planOf(setup, 'Study')!, surveys, sha256: 'a'.repeat(64) })
  await writeStudy(study, { name: 'Study', plan })
  const ids = { participant: 'P01', session: 'S01' }
  const session = join(study, 'P01', 'S01')
  await fs.mkdir(session, { recursive: true })
  await fs.writeFile(join(session, 'studygaze-study.json'), JSON.stringify({ plan, condition: 'Everyone', language: 'de' }))
  await fs.writeFile(join(session, 'metadata.json'), JSON.stringify({ created_unix_ms: 1000 }))
  await fs.writeFile(join(session, 'session.json'), JSON.stringify({ pids: { recorder: process.pid } }))
  await fs.writeFile(join(root, 'settings.json'), JSON.stringify({ studies: [{ folder: study }] }))
  let screen = new EventEmitter()
  const win = { show: vi.fn(), isMinimized: () => false } as unknown as BrowserWindow
  const controller = new StudyController(win, join(root, 'settings.json'), '', { snapshot: () => ({}), setAllowlist: (_: string[]) => {} } as BrowserBridge, { initialize: async () => {} } as Recorder,
    { pictures: () => { screen = new EventEmitter(); return screen as BrowserWindow } })
  await controller.initialize()
  const show = async (steps: [number, string | null][], who?: typeof ids): Promise<Awaited<ReturnType<typeof controller.showPictures>>> => {
    const done = controller.showPictures(shown, who)
    await vi.waitFor(() => expect(screen.listenerCount('closed')).toBe(1))
    for (const [time, file] of steps) {
      await controller.pictureShown(time, file, null)
      if (file) await controller.pictureRated(file, 'taste', 'liked', 6)
    }
    for (const [file, survey, question, rating] of [[files[0], 'taste', 'liked', 8], [files[0], 'taste', 'another', 6], [files[0], 'other', 'liked', 6], ['x.png', 'taste', 'liked', 6]] as const) await controller.pictureRated(file, survey, question, rating)
    expect(controller['showing']).toMatchObject(who ? { begin: 'Drücken Sie die Leertaste, um zu beginnen.', statements: [{ text: 'Gefällt mir' }] } : { begin: 'Press the space bar to begin.', statements: [{ text: 'I like it' }] })
    screen.emit('closed')
    return done
  }
  const face = { name: 'Face', x: 0.1, y: 0.1, width: 0.2, height: 0.2, trial: '2 Forest' }
  expect(await controller.pictureAreas('Paintings')).toEqual([])
  expect(await controller.pictureAreas('Paintings', [face])).toEqual([face])
  expect(JSON.parse(await fs.readFile(join(study, 'pictures', 'Paintings', 'areas.json'), 'utf8'))).toEqual({ areas: [face] })
  await expect(controller.pictureAreas('..', [face])).rejects.toThrow('Invalid picture name')
  await show([[1790000000000, files[0]]]) // A look at them keeps nothing.
  expect(await shownIn(session)).toEqual([])
  await expect(fs.access(join(session, 'ratings.csv'))).rejects.toThrow()
  const [row] = (await show([[1790000000000, null], [1790000001000, files[0]]], ids)).sessions
  expect(row.pictures).toBe(1)
  expect(row.questionnaires).toBeUndefined() // Nothing is asked after the session.
  expect(await fs.readFile(join(session, 'ratings.csv'), 'utf8')).toMatch(/^time,trial,questionnaire,question,rating\n\d{13},"[^"]+",taste,liked,6\n$/)
  expect((await fs.readFile(join(session, 'trials.csv'), 'utf8')).trim().split('\n').at(-1)).toMatch(/^\d{13}\.0,,,,,$/)
  await controller.pictureShown(1790000002000, files[1], null) // Nothing is shown any more.
  expect((await show([[1790000003000, files[1]], [1790000004000, null], [1790000005000, files[2]], [1790000006000, null]], ids)).sessions[0].pictures).toBe(3)
  await expect(controller.showPictures(shown, ids)).rejects.toThrow('shown every picture')
  await fs.rm(join(study, 'pictures', 'Paintings', files[2]))
  await expect(controller.showPictures(shown)).rejects.toThrow(`“${files[2]}” is no longer in the study’s folder`)
  await fs.rm(join(session, 'session.json'))
  await fs.rm(join(session, 'metadata.json'))
  // Said before a recording starts, not once the participant sits in front of it.
  await expect(controller.run('start', { ...ids, plan, condition: 'Everyone', gaze: 'none', distanceCm: null, codegrits: false, consent: true })).rejects.toThrow('no longer in the study’s folder')
  await expect(controller.showPictures(shown, ids)).rejects.toThrow('isn’t recording')
  controller.releaseDisplay()
})
