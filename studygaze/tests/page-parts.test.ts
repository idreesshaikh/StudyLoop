// What StudyBrowser sends about the parts of a study's page, from a real page in Electron's own Chromium.
import { execFile } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

const EXTENSION = join(__dirname, '../browser-extension')
const electron = createRequire(import.meta.url)('electron') as unknown as string
let folder = ''
let rows: Record<string, any>[] = []
let changing: Record<string, any>[] = []
let prototype: Record<string, any>[] = []

const steps = [
  '0',
  'scrollTo(0, 100000)',
  "scrollTo(0, 0); document.querySelector('.fold').classList.remove('fold')",
  "document.body.insertAdjacentHTML('beforeend', '<div class=\"notice\" style=\"height: 700px\">Cookies?</div>')",
  "document.querySelector('.notice').remove(); history.pushState(null, '', '/another')",
  '0',
  '0',
  '0',
  '0', // the parts can take 6 s to come, and the steps so far would leave them 6.4
]
const PICTURE = `data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"/>')}`
const changes = [
  '0',
  "for (const id of ['mac', 'windows']) document.getElementById(id).classList.toggle('closed')",
  `document.getElementById('clock').textContent = '58 seconds left'; document.getElementById('late').src = '${PICTURE}'`,
  "document.querySelector('details').open = true; document.querySelector('.fold').style.maxHeight = 'none'",
  "document.querySelector('pre').scrollIntoView()",
  "history.pushState(null, '', '/two'); setTimeout(() => { document.querySelector('main').innerHTML = '<h1>Two</h1><p>New words.</p>' }, 1200)",
  '0',
  "location.hash = '#/three'; document.querySelector('main').innerHTML = '<h1>Three</h1>'",
]

/** A prompt and its answer as Streamlit 1.69 and Gradio 6.34 draw them. */
const streamlit = ['user', 'assistant'].map((who) => `<div data-testid="stChatMessage"><div aria-hidden="true">icon</div>
  <div data-testid="stChatMessageContent" role="group" aria-label="Chat message from ${who}"><p>Streamlit ${who}</p></div></div>`).join('')
const gradio = ['user', 'bot'].map((who) => `<div class="message-row"><div data-testid="${who}"><p>Gradio ${who}</p></div></div>
  <div><button>Copy</button></div>`).join('')
const chats = ['0', '0', ...[streamlit, '', gradio].map((html) => `document.querySelector('.talk').innerHTML = ${JSON.stringify(html)}`)]

beforeAll(async () => {
  folder = await mkdtemp(join(tmpdir(), 'studygaze-parts-'))
  const { build } = await import(join(EXTENSION, 'node_modules/esbuild/lib/main.js'))
  await build({ entryPoints: [join(EXTENSION, 'src/watch-entry.ts')], bundle: true, format: 'iife', target: 'chrome116', outfile: join(folder, 'watch.js'), logLevel: 'warning' })
  const open = async (page: string, does: string[]) => {
    const { stdout } = await promisify(execFile)(electron, [
      ...process.platform === 'linux' ? ['--no-sandbox'] : [], // its sandbox needs an owner that npm can't give it
      join(__dirname, 'fixtures/page-parts-main.cjs'), join(folder, 'watch.js'), join(__dirname, 'fixtures', page), JSON.stringify(does)
    ], { timeout: 40_000, killSignal: 'SIGKILL' })
    return JSON.parse(stdout.slice(stdout.indexOf('[{')))
  }
  ;[rows, changing, prototype] = await Promise.all([open('guide.html', steps), open('app.html', changes), open('prototype.html', chats)])
}, 60_000)

afterAll(() => rm(folder, { recursive: true, force: true }))

const told = () => rows.filter((row) => row.k === 'parts')
const layouts = () => rows.filter((row) => row.k === 'layout')

it('tells each part of the page’s content once, under its headings', () => {
  expect(told()[0].parts.map(({ part, kind, section, text, words }: any) => [part, kind, section, text, words])).toEqual([
    [1, 'heading', 'Getting started', 'Getting started', 2],
    [2, 'text', 'Getting started', 'Lamp is a small library (lamp) for lights.', 8],
    [3, 'heading', 'Getting started › Install', 'Install', 1],
    [4, 'code', 'Getting started › Install', 'npm install lamp npm test', 5],
    [5, 'list', 'Getting started › Install', 'Needs Node', 2],
    [6, 'list', 'Getting started › Install', 'Version 24', 2],
    [7, 'list', 'Getting started › Install', 'Runs offline', 2],
    [8, 'heading', 'Getting started › Options', 'Options', 1],
    [9, 'table', 'Getting started › Options', 'colour warm', 2],
    [10, 'table', 'Getting started › Options', 'power 40', 2],
    [11, 'picture', 'Getting started › Options', 'A lamp', 2],
    [12, 'heading', 'Getting started › Troubleshooting', 'Troubleshooting', 1],
    [13, 'text', 'Getting started › Troubleshooting', 'Same words.', 2],
    [14, 'text', 'Getting started › Troubleshooting', 'Same words.', 2],
  ])
  // What was folded away is a part from when it can be seen, and the others keep their numbers.
  expect(told()[1].parts).toEqual([{ part: 15, after: 11, kind: 'text', section: 'Getting started › Options', text: 'Only for experts.', words: 3 }])
})

it('says where the parts in view are, and no others', () => {
  const [first] = layouts()
  expect(first).toMatchObject({ doc: told()[0].doc, view: [1000, 700] })
  expect(first.site).toBeUndefined()
  const boxes = Object.fromEntries(first.boxes.map(({ part, box }: any) => [part, box]))
  expect(boxes[1]).toEqual([200, 50, 600, 24])
  expect(boxes[4][3]).toBe(120)
  // A list item around another list is as large as its own words.
  expect(boxes[5][3]).toBeLessThan(26)
  expect(boxes[6][1]).toBeGreaterThanOrEqual(boxes[5][1] + boxes[5][3] - 6)
  expect(boxes[12]).toBeUndefined()
  const scrolled = layouts().find(({ boxes }) => boxes.some(({ part }: any) => part === 14))!
  expect(scrolled.boxes.map(({ part }: any) => part)).toEqual([12, 13, 14])
})

it('gives no box to what something else covers', () => {
  const covered = layouts().find(({ boxes }) => boxes.length === 0)
  expect(covered).toBeDefined()
})

it('starts again on another page of the same app', () => {
  const last = told().at(-1)!
  expect(last).toMatchObject({ conversation: '/another' })
  expect(last.doc).not.toBe(told()[0].doc)
  expect(last.parts).toHaveLength(15)
})

describe('a page that changes', () => {
  const told = () => changing.filter((row) => row.k === 'parts')
  const first = () => told().filter(({ doc }) => doc === told()[0].doc).map(({ parts }) => parts.map((one: any) => [one.part, one.after, one.kind, one.text]))

  it('tells what there is to see, callouts and folded questions too', () => {
    expect(first()[0]).toEqual([
      [1, 0, 'heading', 'Guide'], [2, 1, 'heading', 'macOS'], [3, 2, 'text', 'Use brew.'], [4, 3, 'text', 'Never forget the backup.'],
      [5, 4, 'text', "It can't be undone."], [6, 5, 'list', 'Needs Node'], [7, 6, 'text', 'More'], [8, 7, 'heading', 'Is it free?'],
      [9, 8, 'text', '59 seconds left'], [10, 9, 'picture', ''], [11, 10, 'code', 'one long program']
    ])
  })

  it('tells what comes later in its place, and nothing again under another heading, or because a clock runs', () => {
    expect(first().slice(1)).toEqual([
      [[12, 1, 'heading', 'Windows'], [13, 12, 'text', 'Use winget.']],
      [[14, 9, 'picture', '']],
      [[15, 7, 'text', 'Rarely needed.'], [16, 8, 'text', 'It is.']]
    ])
  })

  it('leaves out what a header that stays in place covers', () => {
    const boxes = changing.filter((row) => row.k === 'layout').map(({ boxes }) => boxes).find((boxes) => boxes.length === 1 && boxes[0].part === 11)
    expect(boxes[0].box[1]).toBeGreaterThanOrEqual(56)
    expect(boxes[0].box[1] + boxes[0].box[3]).toBe(700)
  })

  it('waits for the content of the next page in an app, whose address may be behind the #', () => {
    const [two, three] = told().filter(({ doc }) => doc !== told()[0].doc)
    expect(two).toMatchObject({ conversation: '/two', parts: [{ text: 'Two' }, { text: 'New words.' }] })
    expect(three).toMatchObject({ conversation: '/two#/three', parts: [{ text: 'Three' }] })
  })
})

it('tells the chat of a study’s own prototype apart from the rest of its page', () => {
  expect(prototype.filter((row) => row.k === 'parts').flatMap(({ parts }) => parts.map(({ text }: any) => text))).toEqual(['Write a letter to your landlord.'])
  expect(prototype.filter((row) => row.k === 'chat').map(({ role, text }) => [role, text])).toEqual([
    ['assistant', 'How can I help?'],
    ['user', 'Streamlit user'], ['assistant', 'Streamlit assistant'],
    ['user', 'Gradio user'], ['assistant', 'Gradio bot'],
  ])
  const layout = prototype.find((row) => row.k === 'layout')!
  expect(layout.boxes.map(({ part }: any) => part)).toEqual([1])
  // The box to write in is the one beside the messages, not the lower one of the letter.
  expect(layout.chat.map(({ area, box }: any) => [area, box])).toEqual([['answer', [600, 0, 400, 24]], ['composer', [600, 400, 400, 40]]])
})
