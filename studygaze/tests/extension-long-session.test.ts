// Hours-long sessions through the REAL StudyBrowser service worker (bundled from source, run in a simulated Chrome:
// tests/fixtures/chrome-sim.mjs) and the REAL BrowserBridge: a participant closes tabs and restarts Chrome.
import { promises as fs } from 'node:fs'
import { createServer, type AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { BrowserBridge } from '../src/main/browser-bridge'
// @ts-expect-error a plain JS fixture
import { Browser, sleep, useWorker } from './fixtures/chrome-sim.mjs'

const EXTENSION = join(__dirname, '../browser-extension')

beforeAll(async () => {
  const { build } = await import(join(EXTENSION, 'node_modules/esbuild/lib/main.js'))
  const bundle = await build({
    entryPoints: [join(EXTENSION, 'src/background.ts')], bundle: true, format: 'iife', write: false,
    target: 'chrome116', define: { __BB_VERSION__: '"test"' }, logLevel: 'warning',
  })
  useWorker(bundle.outputFiles[0].text)
}, 60_000)

async function freePort(): Promise<number> {
  const server = createServer()
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const port = (server.address() as AddressInfo).port
  await new Promise<void>((resolve) => server.close(() => resolve()))
  return port
}

async function waitFor(check: () => boolean, label: string, ms = 8000): Promise<void> {
  for (const end = Date.now() + ms; Date.now() < end;) {
    if (check()) return
    await sleep(25)
  }
  throw new Error(`timed out waiting for ${label}`)
}

const ids = { participant: 'P900', session: 'S01' }
let root = ''
let bridge: BrowserBridge
let browsers: { dispose(): void }[] = []

async function connected() {
  root = await fs.mkdtemp(join(tmpdir(), 'studygaze-long-'))
  const port = await freePort()
  bridge = new BrowserBridge({
    port, tokenFile: join(root, 'token'), extensionPath: EXTENSION,
    onStatus: () => undefined,
  })
  await bridge.initialize()
  bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
  const browser = new Browser({ name: 'A', token: bridge.tokenValue, port })
  browsers.push(browser)
  const tab = browser.openTab('https://chatgpt.com/c/abc')
  await waitFor(() => bridge.snapshot().connected && bridge.snapshot().siteAccess, 'the extension to connect')
  return { browser, tab, port }
}

async function started(domReplay = false) {
  const { browser, tab, port } = await connected()
  await bridge.startWatch(ids, root, { domReplay })
  tab.page.watch.push({ t: Date.now(), k: 'click', el: { tag: 'button' } })
  await waitFor(() => bridge.snapshot().events >= 2, 'the first events')
  if (domReplay) await waitFor(() => tab.page.rec?.recording === true, 'the page recorder')
  return { browser, tab, port }
}

const folder = () => join(root, ids.participant, ids.session, 'browser')
async function rows(file: string): Promise<Record<string, any>[]> {
  return (await fs.readFile(join(folder(), file), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
}
const summary = async () => JSON.parse(await fs.readFile(join(folder(), 'session.json'), 'utf8'))
/** Point the extension at another port, as its options page does: it drops the connection and dials the new one. */
const usePort = (browser: any, port: number) => browser.sw.ctx.chrome.storage.local.set({ port })
const filler = (n: number, chars: number) => ({ type: 3, timestamp: Date.now(), data: { source: 0, n, text: 'x'.repeat(chars) } })

async function typed(): Promise<number> {
  const text = await fs.readFile(join(root, ids.participant, ids.session, 'browser', 'events.jsonl'), 'utf8')
  return text.trim().split('\n').map((line) => JSON.parse(line))
    .filter((row) => typeof row.value === 'string' && row.value.startsWith('later')).length
}

afterEach(async () => {
  for (const browser of browsers) browser.dispose()
  browsers = []
  await bridge?.dispose()
  if (root) await fs.rm(root, { recursive: true, force: true })
})

describe('browser capture over hours', () => {
  it('goes on after the participant closes the last study tab and opens the site again', async () => {
    const { browser, tab } = await started()
    browser.closeTab(tab.id)
    await sleep(300)
    expect([...browser.registered.keys()]).toContain('bb-watch')
    const reopened = browser.openTab('https://chatgpt.com/')
    await sleep(500)
    reopened.page.injectWatch()
    await sleep(300)
    for (let i = 0; i < 10; i++) reopened.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await sleep(800)
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
  }, 30_000)

  it('keeps a study tab loaded while it is captured and gives the setting back at the stop', async () => {
    const { browser, tab } = await started()
    const other = browser.openTab('https://example.org/', { active: false })
    other.autoDiscardable = false  // the participant's own choice, left alone
    await waitFor(() => tab.autoDiscardable === false, 'the study tab to be kept loaded')
    await bridge.stopWatch()
    await waitFor(() => tab.autoDiscardable === true, 'the setting to be given back')
    expect(other.autoDiscardable).toBe(false)
  }, 30_000)

  it('gives the setting back when site access is taken away mid-capture', async () => {
    const { browser, tab } = await started()
    await waitFor(() => tab.autoDiscardable === false, 'the study tab to be kept loaded')
    browser.granted = false
    browser.ensureSW().fire('permissions.onRemoved', { origins: ['https://example.org/*'] })
    await waitFor(() => tab.autoDiscardable === true, 'the setting to be given back')
  }, 30_000)

  it('marks when Chrome freezes a study tab and when it runs again', async () => {
    const { browser, tab } = await started()
    const other = browser.openTab('https://example.org/', { active: false })
    const before = bridge.snapshot().events
    for (const [id, change] of [[tab.id, { frozen: true }], [other.id, { frozen: true }], [tab.id, { frozen: false }]] as const) {
      browser.ensureSW().fire('tabs.onUpdated', id, change, { id, url: 'https://example.org/' })
    }
    await waitFor(() => bridge.snapshot().events >= before + 2, 'the two marks')
    await bridge.stopWatch()
    const marks = (await rows('events.jsonl')).filter((row) => row.k === 'frozen' || row.k === 'unfrozen')
    expect(marks.map((row) => [row.k, row.tabId])).toEqual([['frozen', tab.id], ['unfrozen', tab.id]])
  }, 30_000)

  it('names the addresses of study sites only, also when a study tab moves on to another site and back', async () => {
    const { browser, tab } = await started()
    const sw = browser.ensureSW()
    const sent: string[] = []
    const socket = [...sw.sockets].at(-1) as WebSocket
    const send = socket.send.bind(socket)
    socket.send = (data) => { sent.push(String(data)); send(data) }
    const at = (url: string) => ({ frameId: 0, tabId: tab.id, url, timeStamp: Date.now() })
    sw.fire('wn.onHistoryStateUpdated', at('https://chatgpt.com/c/next'))
    sw.fire('wn.onReferenceFragmentUpdated', at('https://chatgpt.com/c/next#part'))
    sw.fire('wn.onCommitted', at('https://private.example/mail'))
    await waitFor(() => tab.autoDiscardable === true, 'the setting to be given back')
    sw.fire('wn.onHistoryStateUpdated', at('https://private.example/mail/7'))
    await sleep(100)
    await bridge.stopWatch()
    const page = (await rows('events.jsonl')).filter((row) => row.k === 'nav' && row.via === 'hint' || row.k === 'left')
    expect(page.map((row) => row.url ?? row.k)).toEqual(['https://chatgpt.com/c/next', 'https://chatgpt.com/c/next#part', 'left'])
    expect(sent.join()).not.toContain('private.example')
  }, 30_000)

  it('ends the replay without a word when the participant closed its tab, and says so when the page does not answer', async () => {
    const { browser, tab } = await started(true)
    await tab.page.rec.send([{ type: 4, timestamp: Date.now(), data: { href: tab.page.url, width: 1280, height: 800 } }, filler(0, 10)])
    browser.closeTab(tab.id)
    await sleep(100)
    await bridge.stopWatch()
    expect(await summary()).toMatchObject({ replayEvents: 2, replayError: null, error: null })

    const again = browser.openTab('https://chatgpt.com/c/def')
    await bridge.startWatch({ ...ids, session: 'S02' }, root, { domReplay: true })
    await waitFor(() => again.page.rec?.recording === true, 'the page recorder')
    again.page.window.__bbRec.stop = () => new Promise(() => undefined)
    await again.page.rec.send([{ type: 4, timestamp: Date.now(), data: { href: again.page.url, width: 1280, height: 800 } }])
    await bridge.stopWatch()
    const second = JSON.parse(await fs.readFile(join(root, ids.participant, 'S02', 'browser', 'session.json'), 'utf8'))
    expect(second.replayError).toBe('The last moments of the page replay may be missing.')
  }, 30_000)

  it('records that a tab was closed when Chrome had stopped the service worker', async () => {
    const { browser, tab } = await started()
    const other = browser.openTab('https://claude.ai/new')
    await sleep(100)
    browser.killSW()
    browser.closeTab(tab.id) // starts the worker again
    await waitFor(() => bridge.snapshot().connected, 'the extension to reconnect')
    await sleep(300)
    await bridge.stopWatch()
    expect((await rows('events.jsonl')).filter((row) => row.k === 'closed').map((row) => row.tabId)).toEqual([tab.id])
    expect(browser.tabs.has(other.id)).toBe(true)
  }, 30_000)

  it('counts a service-worker restart as a gap it came back from, not a failed capture', async () => {
    const { browser, tab } = await started()
    browser.killSW()
    await sleep(50)
    for (let i = 0; i < 10; i++) tab.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await waitFor(() => tab.page.watch.buf.length === 0 && bridge.snapshot().connected, 'the page to hand over its events', 15_000)
    expect(bridge.snapshot().error).toBeNull()
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
    const folder = join(root, ids.participant, ids.session, 'browser')
    const summary = JSON.parse(await fs.readFile(join(folder, 'session.json'), 'utf8'))
    expect(summary).toMatchObject({ error: null, disconnects: 1 })
    const kinds = (await fs.readFile(join(folder, 'events.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line).kind)
    expect(kinds.indexOf('resumed')).toBeGreaterThan(kinds.indexOf('gap'))
  }, 30_000)

  it('goes on after Chrome restarts and restores its tabs under new ids', async () => {
    const { browser } = await started()
    const [restored] = browser.restartChrome()
    await waitFor(() => bridge.snapshot().connected, 'the extension to reconnect')
    await sleep(500)
    for (let i = 0; i < 10; i++) restored.page.watch?.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await sleep(1000)
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
  }, 30_000)

  it('keeps the capture for the Chrome profile it started in when StudyBrowser is also installed in another', async () => {
    const { browser, tab, port } = await connected()
    const other = new Browser({ name: 'B', token: bridge.tokenValue, port })
    other.nextTabId = 5000
    browsers.push(other)
    other.ensureSW()
    await waitFor(() => other.log.some((entry: unknown[]) => entry[0] === 'ws-close' && entry[1] === 4000), 'the second profile to be turned away')
    expect(bridge.snapshot().error).toBe('StudyBrowser is also installed in another Chrome profile or browser. Remove it there, or the two take turns.')
    await bridge.startWatch(ids, root)
    expect(bridge.snapshot().error).toBeNull()

    browser.killSW() // the study profile's service worker restarts; the other profile tries at once
    await waitFor(() => !bridge.snapshot().connected, 'the disconnect')
    await usePort(other, port)
    await waitFor(() => other.log.filter((entry: unknown[]) => entry[0] === 'ws-close' && entry[1] === 4000).length === 2, 'the second refusal')
    expect(other.log.filter((entry: unknown[]) => entry[0] === 'ws-close').at(-1))
      .toEqual(['ws-close', 4000, 'StudyGaze is recording from StudyBrowser in another Chrome profile or browser'])
    expect(other.local).toMatchObject({ bbStatus: 'replaced' })

    for (let i = 0; i < 10; i++) tab.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await waitFor(() => tab.page.watch.buf.length === 0 && bridge.snapshot().connected, 'the study profile to come back', 15_000)
    expect(bridge.snapshot().error).toBe('StudyBrowser is also installed in another Chrome profile or browser. It is kept out of this recording; remove it there before the next one.')
    expect(browser.local.bbInstance).toMatch(/^[0-9a-f-]{36}$/)
    expect(other.local.bbInstance).not.toBe(browser.local.bbInstance)
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
    expect((await rows('events.jsonl')).filter((row) => typeof row.tabId === 'number' && row.tabId >= 5000)).toEqual([])
    expect(await summary()).toMatchObject({ error: null, disconnects: 1 })
  }, 30_000)

  it('gives the capture back to the study profile when its copy connected while the study profile restarted', async () => {
    const { browser, tab, port } = await started()
    const run = browser.session.bbBoot
    browser.killSW() // the study profile's service worker stops; the copy's first try comes in the gap
    await waitFor(() => !bridge.snapshot().connected, 'the study profile to disconnect')
    const copy = new Browser({ name: 'A copy', token: bridge.tokenValue, port })
    copy.local.bbInstance = browser.local.bbInstance
    copy.nextTabId = 5000
    browsers.push(copy)
    copy.ensureSW()
    await waitFor(() => bridge.snapshot().connected, 'the copy to take the connection')
    browser.ensureSW()
    await waitFor(() => copy.log.some((entry: unknown[]) => entry[0] === 'ws-close' && entry[1] === 4004), 'the copy to be told')
    await waitFor(() => copy.local.bbInstance !== browser.local.bbInstance, 'the copy to make a new install id')
    expect(browser.session.bbBoot).toBe(run) // a restarted service worker keeps its browser's run
    await waitFor(() => bridge.snapshot().connected, 'the study profile to take the connection back')

    for (let i = 0; i < 10; i++) tab.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await waitFor(() => tab.page.watch.buf.length === 0, 'the study profile to hand over its events')
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
    expect((await rows('events.jsonl')).filter((row) => row.reason === 'copied-profile')).toHaveLength(1)
  }, 30_000)

  it('makes StudyBrowser in a copied Chrome profile take a new install id, and keeps it out of the capture', async () => {
    const { browser, tab, port } = await started()
    // The profile folder was copied with StudyBrowser's storage, so the copy starts with the same install id.
    const copy = new Browser({ name: 'A copy', token: bridge.tokenValue, port })
    copy.local.bbInstance = browser.local.bbInstance
    copy.nextTabId = 5000
    browsers.push(copy)
    copy.ensureSW()
    await waitFor(() => copy.log.some((entry: unknown[]) => entry[0] === 'ws-close' && entry[1] === 4004), 'the copy to be told')
    await waitFor(() => copy.local.bbInstance !== browser.local.bbInstance, 'the copy to make a new install id')
    expect(copy.local.bbInstance).toMatch(/^[0-9a-f-]{36}$/)
    expect(copy.local).toMatchObject({ bbStatus: 'replaced' })
    expect(browser.session.bbBoot).toMatch(/^[0-9a-f-]{36}$/) // one id per run of each browser, never copied
    expect(copy.session.bbBoot).toMatch(/^[0-9a-f-]{36}$/)
    expect(copy.session.bbBoot).not.toBe(browser.session.bbBoot)
    expect(bridge.snapshot()).toMatchObject({
      connected: true,
      error: 'StudyBrowser is also installed in another Chrome profile or browser. It is kept out of this recording; remove it there before the next one.'
    })

    for (let i = 0; i < 10; i++) tab.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    await waitFor(() => tab.page.watch.buf.length === 0, 'the study profile to hand over its events')
    await bridge.stopWatch()
    expect(await typed()).toBe(10)
    expect((await rows('events.jsonl')).filter((row) => typeof row.tabId === 'number' && row.tabId >= 5000)).toEqual([])
    expect(await summary()).toMatchObject({ error: null, disconnects: 0 })
  }, 30_000)

  it('marks DOM replay the extension had to drop while Chrome was disconnected, and takes a fresh snapshot', async () => {
    const { browser, tab, port } = await started(true)
    const rec = tab.page.rec
    await rec.send([{ type: 4, timestamp: Date.now(), data: { href: tab.page.url, width: 1280, height: 800 } }, filler(0, 10)])
    await waitFor(() => bridge.snapshot().replayEvents === 2, 'the first replay batch')

    await usePort(browser, await freePort())
    await waitFor(() => bridge.snapshot().error === 'Chrome disconnected. Waiting for it to reconnect.', 'the disconnect')
    // 30 batches of about 300 kB while the outbox holds 4 MB; watch events stay with the page meanwhile.
    for (let n = 1; n <= 30; n++) expect(await rec.send([filler(n, 300_000)])).toMatchObject({ accepted: true })
    for (let i = 0; i < 10; i++) tab.page.watch.push({ t: Date.now(), k: 'input', value: `later ${i}`, el: { tag: 'textarea' } })
    expect(rec.snapshots).toBe(0)

    await usePort(browser, port)
    await waitFor(() => rec.snapshots === 1 && tab.page.watch.buf.length === 0, 'the outbox and the page to hand over', 15_000)
    await waitFor(() => (bridge.snapshot().error ?? '').includes('lost while Chrome was disconnected'), 'the loss to be reported')
    await bridge.stopWatch()

    const replay = (await rows('rrweb.jsonl')).map((row) => row.event)
    const kept = replay.filter((event) => event.type === 3 && event.data.n >= 1).map((event) => event.data.n)
    const markers = replay.filter((event) => event.type === 5 && event.data.tag === 'bb-dropped')
    const gaps = (await rows('events.jsonl')).filter((row) => row.kind === 'gap' && row.reason === 'replay-dropped')
    const result = await summary()
    // Every batch sent in the outage is either in the replay, in order, or counted as dropped; the oldest went first.
    expect(kept.length).toBeGreaterThan(0)
    expect(kept).toEqual(Array.from({ length: kept.length }, (_, i) => 31 - kept.length + i))
    expect(result.replayDropped).toBe(30 - kept.length)
    expect(markers).toHaveLength(1)
    expect(markers[0].data.payload).toMatchObject({ reason: 'disconnected', events: 30 - kept.length })
    expect(gaps).toEqual([expect.objectContaining({ cause: 'disconnected', events: 30 - kept.length })])
    // The marker stands where the events were missing; the fresh snapshot comes after the rest.
    expect(replay.indexOf(markers[0])).toBeLessThan(replay.findIndex((event) => event.data?.n === kept[0]))
    expect(replay.slice(-2).map((event) => event.type)).toEqual([4, 2])
    expect(result.replayError).toBe(`${30 - kept.length} page replay events were lost while Chrome was disconnected. The replay skips them.`)
    expect(result.error).toBeNull()
    expect(await typed()).toBe(10)
  }, 30_000)

  it('sends a replay batch over 24 MB in parts, and leaves out only an event too large to send', async () => {
    const { browser, tab } = await started(true)
    const rec = tab.page.rec
    const big = Array.from({ length: 8 }, (_, n) => filler(n + 1, 3_500_000))
    expect(await rec.send([{ type: 4, timestamp: Date.now(), data: { href: tab.page.url, width: 1280, height: 800 } }, ...big]))
      .toMatchObject({ accepted: true })
    await waitFor(() => bridge.snapshot().replayEvents === 9, 'the 28 MB batch', 15_000)
    const huge = filler(99, 25 * 1024 * 1024)
    expect(await rec.send([filler(9, 10), huge, filler(10, 10)])).toMatchObject({ accepted: true })
    await waitFor(() => bridge.snapshot().replayEvents === 12, 'the batch with the huge event', 15_000)
    expect(bridge.snapshot()).toMatchObject({ connected: true,
      error: 'One page replay event was too large to send (over 24 MB) and is missing from the replay.' })
    expect(browser.log.filter((entry: unknown[]) => entry[0] === 'ws-close')).toEqual([])
    await bridge.stopWatch()

    const replay = (await rows('rrweb.jsonl')).map((row) => row.event)
    expect(replay.filter((event) => event.type === 3).map((event) => event.data.n)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    expect(replay.filter((event) => event.type === 5)).toEqual([
      { type: 5, timestamp: huge.timestamp, data: { tag: 'bb-dropped', payload: { reason: 'too-large', events: 1, from: huge.timestamp, to: huge.timestamp } } },
    ])
    expect(await summary()).toMatchObject({ replayDropped: 1, replayEvents: 12, error: null })
  }, 60_000)
})
