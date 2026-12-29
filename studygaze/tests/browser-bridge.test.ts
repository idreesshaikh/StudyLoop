import { execFileSync } from 'node:child_process'
import { createHmac, randomBytes } from 'node:crypto'
import { promises as fs } from 'node:fs'
import { createServer, type AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WebSocket } from 'ws'
import { BrowserBridge } from '../src/main/browser-bridge'
import { studySession } from '../src/main/study-files'
import { contractErrors, SCHEMAS } from '../src/shared/contract'

function hmac(token: string, value: string): string {
  return createHmac('sha256', token).update(value).digest('hex')
}

async function freePort(): Promise<number> {
  const server = createServer()
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const port = (server.address() as AddressInfo).port
  await new Promise<void>((resolve) => server.close(() => resolve()))
  return port
}

/** The messages in turn. The study's sites, which StudyGaze sends to every StudyBrowser, go to `sites`. */
function inbox(socket: WebSocket, sites: Record<string, unknown>[]): () => Promise<Record<string, unknown>> {
  const messages: Record<string, unknown>[] = []
  const waiting: ((message: Record<string, unknown>) => void)[] = []
  socket.on('message', (data) => {
    const message = JSON.parse(data.toString()) as Record<string, unknown>
    if (message.method === 'clock_sync') return
    if (message.type === 'domains') { sites.push(message); return }
    const resolve = waiting.shift()
    if (resolve) resolve(message)
    else messages.push(message)
  })
  return () => new Promise((resolve) => {
    const message = messages.shift()
    if (message) resolve(message)
    else waiting.push(resolve)
  })
}

// `autoPong: false` stands for a connection whose browser is gone: it cannot answer StudyGaze's ping.
async function authenticate(bridge: BrowserBridge, port: number, siteAccess = true, hello: Record<string, unknown> = {},
  options: WebSocket.ClientOptions = {}): Promise<{
  socket: WebSocket
  next: () => Promise<Record<string, unknown>>
  sites: Record<string, unknown>[]
  closed: Promise<{ code: number; reason: string }>
}> {
  const socket = new WebSocket(`ws://127.0.0.1:${port}`, options)
  const closed = new Promise<{ code: number; reason: string }>((resolve) => {
    socket.on('close', (code, reason) => resolve({ code, reason: reason.toString() }))
  })
  const sites: Record<string, unknown>[] = []
  const next = inbox(socket, sites)
  const challenge = await next()
  const cNonce = randomBytes(16).toString('hex')
  socket.send(JSON.stringify({
    type: 'auth',
    v: 2,
    cNonce,
    mac: hmac(bridge.tokenValue, `ext|${challenge.nonce}|${cNonce}`)
  }))
  expect(await next()).toMatchObject({ type: 'auth-ok' })
  socket.send(JSON.stringify({ type: 'hello', version: '0.2.0', siteAccess, ...hello }))
  socket.on('message', (data) => {
    const message = JSON.parse(data.toString()) as Record<string, unknown>
    if (message.method === 'clock_sync') {
      const now = Date.now()
      socket.send(JSON.stringify({ id: message.id, ok: true, result: { page: { now, origin: now, perf: 0 } } }))
    }
  })
  await new Promise((resolve) => setTimeout(resolve, 20))
  return { socket, next, sites, closed }
}

describe('browser bridge', () => {
  let root = ''

  afterEach(async () => {
    if (root) await fs.rm(root, { recursive: true, force: true })
  })

  it('asks an older StudyBrowser to reload itself, but never during a recording', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-'))
    await fs.mkdir(join(root, 'extension'))
    await fs.writeFile(join(root, 'extension', 'manifest.json'), JSON.stringify({ version: '0.10.0' }))
    const port = await freePort()
    const bridge = new BrowserBridge({ port, tokenFile: join(root, 'token'), extensionPath: join(root, 'extension'), onStatus: () => undefined })
    await bridge.initialize()
    const old = await authenticate(bridge, port, true, { version: '0.9.1' })
    await vi.waitFor(() => expect(old.sites).toEqual([{ type: 'domains', domains: [], version: '0.10.0' }]))
    expect(bridge.snapshot().outdated).toBe(true)
    await expect(bridge.startWatch({ participant: 'P001', session: 'S01' }, root)).rejects.toThrow('StudyBrowser is old. Reload it')
    old.socket.close()
    await old.closed
    const now = await authenticate(bridge, port, true, { version: '0.10.0' })
    await vi.waitFor(() => expect(now.sites).toEqual([{ type: 'domains', domains: [] }]))
    expect(bridge.snapshot().outdated).toBe(false)
    now.socket.close()
    await now.closed
    await bridge.dispose()
  })

  it('authenticates, records allowlisted evidence, redacts secrets, and writes a summary', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-'))
    const port = await freePort()
    const bridge = new BrowserBridge({
      port,
      tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'),
      onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)

    const started = bridge.startWatch({ participant: 'P001', session: 'S02' }, root)
    const start = await next()
    expect(start.method).toBe('watch_start')
    expect(start.params).toEqual({ allowlist: expect.arrayContaining(['claude.ai']) })
    socket.send(JSON.stringify({
      id: start.id,
      ok: true,
      result: { watchId: 'watch-1', tabId: 3, url: 'https://claude.ai/chat' }
    }))
    await started

    socket.send(JSON.stringify({
      type: 'watch',
      tabId: 3,
      entries: [
        { k: 'click', el: { tag: 'button', text: 'Show sources' }, url: 'https://claude.ai/chat' },
        { k: 'page', t: Date.now(), mono: Date.now(), text: 'Allowed page sk-abcdefghijklmnopqrstuvwxyz', url: 'https://claude.ai/chat' },
        { k: 'page', text: 'Blocked page', url: 'https://evil.example/' },
        { k: 'parts', doc: 'a', parts: [{ part: 1, text: 'export KEY=sk-abcdefghijklmnopqrstuvwxyz' }, { part: 2, text: 'Install' }], url: 'https://claude.ai/chat' },
        { k: 'input', el: { tag: 'input', secret: true }, value: 'hunter2', url: 'https://claude.ai/chat' }
      ]
    }))
    await new Promise((resolve) => setTimeout(resolve, 50))

    const stopped = bridge.stopWatch()
    const stop = await next()
    expect(stop.method).toBe('watch_stop')
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped

    const events = (await fs.readFile(join(root, 'P001', 'S02', 'browser', 'events.jsonl'), 'utf8'))
      .trim().split('\n').map((line) => JSON.parse(line) as Record<string, unknown>)
    expect(events.some((event) => event.kind === 'browser-header')).toBe(true)
    expect(events.some((event) => event.k === 'page' && event.text === 'Allowed page [redacted secret]')).toBe(true)
    expect(typeof events.find((event) => event.k === 'page' && event.text === 'Allowed page [redacted secret]')?.eventOffsetMs).toBe('number')
    expect(events.some((event) => event.text === 'Blocked page')).toBe(false)
    expect(events.find((event) => event.k === 'parts')?.parts).toEqual([{ part: 1, text: 'export KEY=[redacted secret]' }, { part: 2, text: 'Install' }])
    expect(events.find((event) => event.k === 'input')?.value).toBe('[redacted]')

    const header = events.find((event) => event.kind === 'browser-header') as Record<string, unknown>
    expect(header.clockSync).toMatchObject({ samples: 3, source: 'page' })
    expect(typeof header.clockOffsetMs).toBe('number')
    const summary = JSON.parse(await fs.readFile(join(root, 'P001', 'S02', 'browser', 'session.json'), 'utf8')) as Record<string, unknown>
    expect(summary.events).toBeGreaterThan(0)
    expect(summary.clockSync).toMatchObject({ samples: 3, source: 'page' })
    expect(summary.replayEvents).toBe(0)
    expect(summary.error).toBeNull()
    expect(summary.replayError).toBeNull()
    const described = JSON.parse(await fs.readFile(join(root, 'P001', 'S02', 'browser', 'recorder.json'), 'utf8')) as unknown
    expect(contractErrors(described, SCHEMAS.recorder)).toEqual([])
    expect(described).toMatchObject({ recorder: 'studybrowser', content: 'redacted', files: { 'session.json': 'Capture summary' } })
    socket.close()
    await bridge.dispose()
  })

  it('counts AI prompts and answers and writes a readable transcript', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-chat-'))
    const port = await freePort()
    const bridge = new BrowserBridge({
      port, tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'), onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)
    const started = bridge.startWatch({ participant: 'P001', session: 'S04' }, root)
    const start = await next()
    socket.send(JSON.stringify({ id: start.id, ok: true, result: { watchId: 'w', tabId: 5, url: 'https://chatgpt.com/' } }))
    await started
    const url = 'https://chatgpt.com/c/1'
    const t = Date.now()
    socket.send(JSON.stringify({ type: 'watch', tabId: 5, entries: [
      { i: 'a.1', k: 'chat', t, site: 'chatgpt', role: 'user', index: 0, text: 'Earlier question', initial: true, url },
      { i: 'a.2', k: 'chat', t: t + 1000, site: 'chatgpt', role: 'user', index: 2, text: 'My key is sk-abcdefghijklmnopqrstuvwxyz. How do prekeys work?', url },
      { i: 'a.3', k: 'chat', t: t + 5000, site: 'chatgpt', role: 'assistant', index: 3, text: 'Prekeys are uploaded ahead of time.', url },
      { i: 'a.4', k: 'chat', t: t + 9000, site: 'chatgpt', role: 'assistant', index: 3, text: 'Regenerated.', revision: 1, url }
    ] }))
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(bridge.snapshot()).toMatchObject({ prompts: 1, responses: 1 })
    const stopped = bridge.stopWatch()
    const stop = await next()
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped

    const folder = join(root, 'P001', 'S04', 'browser')
    const summary = JSON.parse(await fs.readFile(join(folder, 'session.json'), 'utf8')) as Record<string, unknown>
    expect(summary).toMatchObject({ prompts: 1, responses: 1, events: 4 })
    const transcript = await fs.readFile(join(folder, 'ai-transcript.md'), 'utf8')
    expect(transcript).toContain('# P001 / S04 · AI conversation')
    expect(transcript).toContain('· Participant (earlier in the conversation)')
    expect(transcript).toContain('My key is [redacted secret]. How do prekeys work?')
    expect(transcript).not.toContain('sk-abcdefghijklmnopqrstuvwxyz')
    expect(transcript).toMatch(/## 00:0\d · ChatGPT\n\nPrekeys are uploaded ahead of time\./)
    expect(transcript).toContain('ChatGPT (changed after it was first recorded)')
    expect(summary.chatWarning).toBeNull()
    const session = await studySession(root, { participant: 'P001', session: 'S04' })
    expect(session?.browser).toMatchObject({ prompts: 1, responses: 1 })
    expect(session?.artifacts).toContain('ai-transcript')
    socket.close()
    await bridge.dispose()
  })

  if (process.env.STUDYTRACE_PYTHON) it('joins a fresh Claude exchange to the actual StudyTrace timeline once', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-trace-'))
    const port = await freePort()
    const bridge = new BrowserBridge({
      port, tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'), onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)
    try {
      const session = { participant: 'P002', session: 'S04' }
      const started = bridge.startWatch(session, root, { consent: true })
      const start = await next()
      const tabId = 7
      const url = 'https://claude.ai/chat/study'
      socket.send(JSON.stringify({ id: start.id, ok: true, result: { watchId: 'w', tabId, url } }))
      await started
      const t = Date.now()
      const turn = { k: 'chat', site: 'claude', conversation: '/chat/study', url }
      const packet = JSON.stringify({ type: 'watch', tabId, entries: [
        { ...turn, i: 'p.1', role: 'user', index: 0, t, text: 'Which view should I compare?' },
        { ...turn, i: 'p.2', role: 'assistant', index: 1, t: t + 1, text: 'Compare the list and the map.' }
      ] })
      socket.send(packet)
      socket.send(packet)
      await vi.waitFor(() => expect(bridge.snapshot()).toMatchObject({ prompts: 1, responses: 1 }))
      const stopped = bridge.stopWatch()
      socket.send(JSON.stringify({ id: (await next()).id, ok: true, result: {} }))
      await stopped
      const result = execFileSync(process.env.STUDYTRACE_PYTHON!, ['-B', '-c', `
import json, sys
from pathlib import Path
from studytrace.timeline import build_timeline
from studytrace.check_capture import check_chat
session = Path(sys.argv[1])
timeline = build_timeline(session, '', 30)
rows = timeline[timeline.source == 'browser']
print(json.dumps([check_chat(session/'browser'), [json.loads(detail)['role'] for detail in rows.detail]]))
`, join(root, session.participant, session.session)], { encoding: 'utf8' })
      expect(JSON.parse(result)).toEqual([[1, []], ['user', 'assistant']])
    } finally {
      socket.close()
      await bridge.dispose()
    }
  })

  it('warns when an AI chat page layout is not recognised', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-unrecognized-'))
    const port = await freePort()
    const bridge = new BrowserBridge({
      port, tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'), onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)
    const started = bridge.startWatch({ participant: 'P001', session: 'S05' }, root)
    const start = await next()
    socket.send(JSON.stringify({ id: start.id, ok: true, result: { watchId: 'w', tabId: 5, url: 'https://chatgpt.com/' } }))
    await started
    socket.send(JSON.stringify({ type: 'watch', tabId: 5, entries: [
      { i: 'b.1', k: 'chat-unrecognized', t: Date.now(), site: 'chatgpt', url: 'https://chatgpt.com/c/1' }
    ] }))
    await new Promise((resolve) => setTimeout(resolve, 200))
    expect(bridge.snapshot().chatWarning).toMatch(/^ChatGPT changed its page layout/)
    const stopped = bridge.stopWatch()
    const stop = await next()
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped
    const session = await studySession(root, { participant: 'P001', session: 'S05' })
    expect(session?.warnings.some((warning) => warning.startsWith('ChatGPT changed its page layout'))).toBe(true)
    socket.close()
    await bridge.dispose()
  })

  it('refuses browser capture until study site access is granted', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-access-'))
    const port = await freePort()
    const bridge = new BrowserBridge({
      port,
      tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'),
      onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket } = await authenticate(bridge, port, false)

    await expect(bridge.startWatch({ participant: 'P001', session: 'S03' }, root))
      .rejects.toThrow('study site access is not granted')
    socket.close()
    await bridge.dispose()
  })

  it('records optional rrweb DOM replay and writes a self-contained player', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-replay-'))
    const extensionPath = join(root, 'extension')
    await fs.mkdir(join(extensionPath, 'vendor'), { recursive: true })
    await fs.writeFile(join(extensionPath, 'vendor', 'rrweb-player.js'),
      'window.rrwebPlayer = { default: function Player() {} };')
    await fs.writeFile(join(extensionPath, 'vendor', 'rrweb-player.css'), '.replayer-wrapper { background: #fff; }')

    const port = await freePort()
    const bridge = new BrowserBridge({
      port,
      tokenFile: join(root, 'token'),
      extensionPath,
      onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)

    const started = bridge.startWatch({ participant: 'P002', session: 'S03' }, root, { domReplay: true })
    const watch = await next()
    expect(watch.method).toBe('watch_start')
    socket.send(JSON.stringify({
      id: watch.id,
      ok: true,
      result: { watchId: 'watch-replay', tabId: 7, url: 'https://claude.ai/chat' }
    }))

    const record = await next()
    expect(record.method).toBe('session_record_start')
    const params = record.params as Record<string, unknown>
    expect(params).toEqual({ tabId: 7, recordingId: expect.any(String) })
    socket.send(JSON.stringify({ id: record.id, ok: true, result: { recording: true } }))
    await started

    socket.send(JSON.stringify({
      type: 'capture',
      stream: 'session',
      recordingId: params.recordingId,
      tabId: 7,
      entries: [
        { kind: 'rrweb', event: { type: 4, data: { href: 'https://claude.ai/chat' }, timestamp: 1 } },
        { kind: 'rrweb', event: { type: 2, data: { node: { type: 0 }, initialOffset: { left: 0, top: 0 } }, timestamp: 2 } }
      ]
    }))
    await new Promise((resolve) => setTimeout(resolve, 50))

    const stopped = bridge.stopWatch()
    const recordStop = await next()
    expect(recordStop.method).toBe('session_record_stop')
    socket.send(JSON.stringify({ id: recordStop.id, ok: true, result: { stopped: true } }))
    const stop = await next()
    expect(stop.method).toBe('watch_stop')
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped

    const replay = (await fs.readFile(join(root, 'P002', 'S03', 'browser', 'rrweb.jsonl'), 'utf8'))
      .trim().split('\n').map((line) => JSON.parse(line) as Record<string, unknown>)
    expect(replay).toHaveLength(2)
    expect(replay[0].event).toMatchObject({ type: 4 })

    const html = await fs.readFile(join(root, 'P002', 'S03', 'browser', 'replay.html'), 'utf8')
    expect(html).toContain('Browser replay')
    expect(html).toContain('window.rrwebPlayer')
    expect(html).toContain('"type":4')

    const summary = JSON.parse(await fs.readFile(join(root, 'P002', 'S03', 'browser', 'session.json'), 'utf8')) as Record<string, unknown>
    expect(summary.replayEvents).toBe(2)
    expect(summary.replayError).toBeNull()

    const parsed = await studySession(root, { participant: 'P002', session: 'S03' })
    expect(parsed?.browser?.replayEvents).toBe(2)
    expect(parsed?.artifacts).toContain('browser-replay')

    socket.close()
    await bridge.dispose()
  })

  it('leaves the DOM replay of pages outside the allowlist out, and takes it up again on the study site', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-scope-'))
    await fs.mkdir(join(root, 'extension', 'vendor'), { recursive: true })
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.js'), 'window.rrwebPlayer = { default: function Player() {} };')
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.css'), '')
    const port = await freePort()
    const bridge = new BrowserBridge({
      port,
      tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'),
      onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)

    const started = bridge.startWatch({ participant: 'P003', session: 'S04' }, root, { domReplay: true })
    const watch = await next()
    expect(watch.method).toBe('watch_start')
    socket.send(JSON.stringify({
      id: watch.id,
      ok: true,
      result: { watchId: 'watch-scope', tabId: 9, url: 'https://claude.ai/chat' }
    }))

    const record = await next()
    expect(record.method).toBe('session_record_start')
    socket.send(JSON.stringify({ id: record.id, ok: true, result: { recording: true } }))
    await started

    const replay = (tabId: number, events: unknown[]) => socket.send(JSON.stringify({
      type: 'capture', stream: 'session', recordingId: (record.params as { recordingId: string }).recordingId, tabId,
      entries: events.map((event) => ({ event }))
    }))
    const page = (href: string) => [{ type: 4, data: { href, width: 800, height: 600 } }, { type: 2, data: { href } }]
    replay(9, [...page('https://claude.ai/chat'), { type: 3, data: { n: 1 } }])
    socket.send(JSON.stringify({ type: 'watch', tabId: 9, entries: [{ k: 'nav', url: 'https://evil.example/', t: Date.now() }] }))
    replay(9, [{ type: 3, data: { n: 'late, from the old page' } }, ...page('https://evil.example/'), { type: 3, data: { n: 'evil' } }])
    // Back on the study site, under a new tab id (Chrome swapped it): the same recording goes on.
    replay(12, [...page('https://claude.ai/chat/2'), { type: 3, data: { n: 2 } }])
    await new Promise((resolve) => setTimeout(resolve, 100))

    const stopped = bridge.stopWatch()
    const recordStop = await next()
    expect(recordStop.method).toBe('session_record_stop')
    socket.send(JSON.stringify({ id: recordStop.id, ok: true, result: { stopped: true } }))
    const stop = await next()
    expect(stop.method).toBe('watch_stop')
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped

    const folder = join(root, 'P003', 'S04', 'browser')
    const summary = JSON.parse(await fs.readFile(join(folder, 'session.json'), 'utf8')) as Record<string, unknown>
    expect(summary).toMatchObject({ replayEvents: 6, replayError: null })
    const html = await fs.readFile(join(folder, 'replay.html'), 'utf8')
    expect(html).not.toContain('evil')
    const kinds = (await fs.readFile(join(folder, 'events.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line).kind)
    expect(kinds.filter((kind) => String(kind).startsWith('browser-replay-')).slice(1))
      .toEqual(['browser-replay-paused', 'browser-replay-tab', 'browser-replay-resumed'])

    socket.close()
    await bridge.dispose()
  })

  it('splits an hours-long DOM replay into linked pages that each start at a full snapshot', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-parts-'))
    await fs.mkdir(join(root, 'extension', 'vendor'), { recursive: true })
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.js'), 'window.rrwebPlayer = { default: function Player() {} };')
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.css'), '')
    const port = await freePort()
    const bridge = new BrowserBridge({
      port,
      tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'),
      onStatus: () => undefined,
      replayPartBytes: 200
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    const { socket, next } = await authenticate(bridge, port)

    const started = bridge.startWatch({ participant: 'P004', session: 'S01' }, root, { domReplay: true })
    const watch = await next()
    socket.send(JSON.stringify({ id: watch.id, ok: true, result: { watchId: 'watch-parts', tabId: 5, url: 'https://claude.ai/chat' } }))
    const record = await next()
    socket.send(JSON.stringify({ id: record.id, ok: true, result: { recording: true } }))
    await started

    // Three checkouts, five minutes apart; a mutation larger than the part size between them.
    const at = Date.UTC(2026, 11, 24, 9, 0, 0)
    const checkout = (minute: number) => [
      { type: 4, data: { href: 'https://claude.ai/chat', width: 800, height: 600 }, timestamp: at + minute * 60_000 },
      { type: 2, data: { node: { id: minute } }, timestamp: at + minute * 60_000 + 1 },
      { type: 3, data: { text: 'x'.repeat(300), minute }, timestamp: at + minute * 60_000 + 2 }
    ]
    const sent = [...checkout(0), ...checkout(5), ...checkout(10)]
    socket.send(JSON.stringify({
      type: 'capture', stream: 'session', recordingId: (record.params as { recordingId: string }).recordingId, tabId: 5,
      entries: sent.map((event) => ({ event }))
    }))
    await new Promise((resolve) => setTimeout(resolve, 100))

    const stopped = bridge.stopWatch()
    const recordStop = await next()
    socket.send(JSON.stringify({ id: recordStop.id, ok: true, result: { stopped: true } }))
    const stop = await next()
    socket.send(JSON.stringify({ id: stop.id, ok: true, result: {} }))
    await stopped

    const folder = join(root, 'P004', 'S01', 'browser')
    expect((await fs.readdir(folder)).filter((file) => file.includes('replay') && file.endsWith('.html')).sort())
      .toEqual(['replay-2.html', 'replay-3.html', 'replay.html'])
    expect((await fs.readdir(folder)).some((file) => file.endsWith('.part'))).toBe(false)
    const pages = await Promise.all(['replay.html', 'replay-2.html', 'replay-3.html'].map((file) => fs.readFile(join(folder, file), 'utf8')))
    const events = pages.map((html) => JSON.parse('[' + html.split('const events = [\n')[1].split('];\nconst target')[0] + ']') as { type: number }[])
    expect(events.map((part) => part.length)).toEqual([3, 3, 3])
    expect(events.map((part) => part[0].type)).toEqual([4, 4, 4])
    expect(events.flat()).toEqual(sent)
    // Each page links to its neighbours; the first and last only one way.
    expect(pages[0]).toContain(`'<a href="replay-2.html">Part 2 →</a>'`)
    expect(pages[0]).not.toContain('← Part')
    expect(pages[1]).toContain('<a href="replay.html">← Part 1</a>')
    expect(pages[1]).toContain(`'<a href="replay-3.html">Part 3 →</a>'`)
    expect(pages[1]).toContain('Part 2, from ')
    expect(pages[2]).toContain('<a href="replay-2.html">← Part 2</a>')
    expect(pages[2]).not.toContain('Part 4')
    const manifest = JSON.parse(await fs.readFile(join(folder, 'recorder.json'), 'utf8')) as { files: Record<string, string> }
    expect(manifest.files['replay.html']).toBe('Page replay (3 parts)')
    expect(Object.keys(manifest.files).some((file) => file.startsWith('replay-'))).toBe(false)

    socket.close()
    await bridge.dispose()
  })
})

describe('StudyBrowser in two Chrome profiles, and replay loss', () => {
  const A = '0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a'
  const B = '0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b'
  const TURNS = 'StudyBrowser is also installed in another Chrome profile or browser. Remove it there, or the two take turns.'
  const KEPT_OUT = 'StudyBrowser is also installed in another Chrome profile or browser. It is kept out of this recording; remove it there before the next one.'
  const ids = { participant: 'P010', session: 'S01' }
  let root = ''
  let bridge: BrowserBridge | null = null

  afterEach(async () => {
    await bridge?.dispose()
    bridge = null
    if (root) await fs.rm(root, { recursive: true, force: true })
  })

  async function open(): Promise<{ bridge: BrowserBridge; port: number }> {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-browser-profiles-'))
    await fs.mkdir(join(root, 'extension', 'vendor'), { recursive: true })
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.js'), 'window.rrwebPlayer = { default: function Player() {} };')
    await fs.writeFile(join(root, 'extension', 'vendor', 'rrweb-player.css'), '')
    const port = await freePort()
    bridge = new BrowserBridge({
      port, tokenFile: join(root, 'token'), extensionPath: join(root, 'extension'),
      onStatus: () => undefined
    })
    await bridge.initialize()
    bridge.setAllowlist(['claude.ai', 'chatgpt.com'])
    return { bridge, port }
  }

  async function until(check: () => boolean): Promise<void> {
    for (const end = Date.now() + 3000; !check();) {
      if (Date.now() > end) throw new Error('timed out')
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
  }

  async function watching(bridge: BrowserBridge, extension: Awaited<ReturnType<typeof authenticate>>, domReplay = false): Promise<string> {
    const started = bridge.startWatch(ids, root, { domReplay })
    const start = await extension.next()
    expect(start.method).toBe('watch_start')
    extension.socket.send(JSON.stringify({ id: start.id, ok: true, result: { watchId: 'watch-1', tabId: 3, url: 'https://claude.ai/chat' } }))
    let recordingId = ''
    if (domReplay) {
      const record = await extension.next()
      expect(record.method).toBe('session_record_start')
      recordingId = String((record.params as Record<string, unknown>).recordingId)
      extension.socket.send(JSON.stringify({ id: record.id, ok: true, result: { recording: true } }))
    }
    await started
    return recordingId
  }

  async function stopped(bridge: BrowserBridge, extension: Awaited<ReturnType<typeof authenticate>>, domReplay = false): Promise<void> {
    const stopping = bridge.stopWatch()
    for (const method of domReplay ? ['session_record_stop', 'watch_stop'] : ['watch_stop']) {
      const call = await extension.next()
      expect(call.method).toBe(method)
      extension.socket.send(JSON.stringify({ id: call.id, ok: true, result: {} }))
    }
    await stopping
  }

  async function rows(file: string): Promise<Record<string, unknown>[]> {
    return (await fs.readFile(join(root, ids.participant, ids.session, 'browser', file), 'utf8'))
      .trim().split('\n').map((line) => JSON.parse(line) as Record<string, unknown>)
  }

  const click = (label: string) => JSON.stringify({
    type: 'watch', tabId: 3, entries: [{ k: 'click', t: Date.now(), url: 'https://claude.ai/chat', el: { tag: 'button', text: label } }]
  })

  it('keeps a running capture for the install it started in, and says when another one tries to connect', async () => {
    const { bridge, port } = await open()
    const a = await authenticate(bridge, port, true, { instance: A })
    const b = await authenticate(bridge, port, true, { instance: B })
    expect((await b.closed).code).toBe(4000)
    expect(bridge.snapshot().error).toBe(TURNS)
    await watching(bridge, a)
    // A refusal from before the start does not count against the capture: StudyGaze checks the status right after it.
    expect(bridge.snapshot().error).toBeNull()

    a.socket.close() // the study profile's service worker restarts
    await until(() => !bridge.snapshot().connected)
    const other = await authenticate(bridge, port, true, { instance: B })
    expect(await other.closed).toEqual({ code: 4000, reason: 'StudyGaze is recording from StudyBrowser in another Chrome profile or browser' })
    const unnamed = await authenticate(bridge, port, true) // a StudyBrowser version without an install id
    expect((await unnamed.closed).code).toBe(4000)
    expect(bridge.snapshot().connected).toBe(false)

    const a2 = await authenticate(bridge, port, true, { instance: A }, { autoPong: false })
    expect(bridge.snapshot().connected).toBe(true)
    expect(bridge.snapshot().error).toBe(KEPT_OUT)
    a2.socket.send(click('after the restart'))
    // The same install connecting again replaces its old connection, even before that one is seen to close, once the
    // old one has not answered a ping. What the new one sent meanwhile is kept.
    const a3 = await authenticate(bridge, port, true, { instance: A })
    a3.socket.send(click('while the old connection is asked'))
    expect((await a2.closed).code).toBe(4000)
    expect(bridge.snapshot().connected).toBe(true)
    a3.socket.send(click('on the newest connection'))
    await new Promise((resolve) => setTimeout(resolve, 50))
    await stopped(bridge, a3)

    const events = await rows('events.jsonl')
    expect(events.filter((row) => row.k === 'click').map((row) => (row.el as Record<string, unknown>).text))
      .toEqual(['after the restart', 'while the old connection is asked', 'on the newest connection'])
    expect(events.filter((row) => row.kind === 'gap' || row.kind === 'resumed').map((row) => row.kind))
      .toEqual(['gap', 'resumed', 'gap', 'resumed'])
    const summary = JSON.parse(await fs.readFile(join(root, ids.participant, ids.session, 'browser', 'session.json'), 'utf8'))
    expect(summary).toMatchObject({ error: null, disconnects: 2, events: 3, replayDropped: 0 })
    a3.socket.close()
  })

  it('keeps a copied Chrome profile, which carries the same install id, out of a running capture', async () => {
    const { bridge, port } = await open()
    const a = await authenticate(bridge, port, true, { instance: A })
    await watching(bridge, a)
    a.socket.send(click('in the study profile'))
    // Both browsers are running: the study profile answers StudyGaze's ping, so the newcomer is the copy.
    const copy = await authenticate(bridge, port, true, { instance: A })
    copy.socket.send(click('in the copy'))
    expect(await copy.closed).toEqual({ code: 4004, reason: 'StudyBrowser in a copied Chrome profile: it makes a new install id' })
    expect(bridge.snapshot()).toMatchObject({ connected: true, error: KEPT_OUT })
    a.socket.send(click('still in the study profile'))

    // The study profile's service worker restarts, and its old connection is seen to close only while StudyGaze asks
    // it: the new connection takes its place then, without waiting out the question.
    a.socket.close()
    await until(() => !bridge.snapshot().connected)
    const quiet = await authenticate(bridge, port, true, { instance: A }, { autoPong: false })
    const back = await authenticate(bridge, port, true, { instance: A })
    back.socket.send(click('after the restart'))
    quiet.socket.close()
    await quiet.closed
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(bridge.snapshot().connected).toBe(true)
    await stopped(bridge, back)

    const events = await rows('events.jsonl')
    expect(events.filter((row) => row.k === 'click').map((row) => (row.el as Record<string, unknown>).text))
      .toEqual(['in the study profile', 'still in the study profile', 'after the restart'])
    back.socket.close()
  })

  it('asks again about the connection that holds the slot now, when two newcomers asked about the same one', async () => {
    const { bridge, port } = await open()
    const gone = await authenticate(bridge, port, true, { instance: A }, { autoPong: false })
    const first = await authenticate(bridge, port, true, { instance: A })
    const second = await authenticate(bridge, port, true, { instance: A })
    gone.socket.close() // both were waiting on it: the first takes its place, and the second must not replace the first
    expect(await second.closed).toEqual({ code: 4004, reason: 'StudyBrowser in a copied Chrome profile: it makes a new install id' })
    expect(first.socket.readyState).toBe(WebSocket.OPEN)
    expect(bridge.snapshot().connected).toBe(true)
    first.socket.close()
  })

  it('gives the capture back to its browser when a copy took the connection while that browser reconnected', async () => {
    const { bridge, port } = await open()
    const RUN = '1d1d1d1d-1d1d-4d1d-8d1d-1d1d1d1d1d1d'
    const COPY_RUN = '2e2e2e2e-2e2e-4e2e-8e2e-2e2e2e2e2e2e'
    const a = await authenticate(bridge, port, true, { instance: A, boot: RUN })
    await watching(bridge, a)
    a.socket.send(click('in the study profile'))
    a.socket.close() // the study profile's service worker restarts, and the copy's first try comes in the gap
    await until(() => !bridge.snapshot().connected)
    const copy = await authenticate(bridge, port, true, { instance: A, boot: COPY_RUN })
    expect(bridge.snapshot().connected).toBe(true)
    copy.socket.send(click('in the copy'))
    await new Promise((resolve) => setTimeout(resolve, 20))

    // The study profile returns with the run the capture started in: the copy answers the ping, and it is the one
    // that leaves, told to make a new install id.
    const back = await authenticate(bridge, port, true, { instance: A, boot: RUN })
    expect(await copy.closed).toEqual({ code: 4004, reason: 'StudyBrowser in a copied Chrome profile: it makes a new install id' })
    back.socket.send(click('after the restart'))
    // Another copy now finds the study profile answering, and leaves itself.
    const again = await authenticate(bridge, port, true, { instance: A, boot: COPY_RUN })
    expect((await again.closed).code).toBe(4004)
    expect(back.socket.readyState).toBe(WebSocket.OPEN)
    await new Promise((resolve) => setTimeout(resolve, 50))
    await stopped(bridge, back)

    const events = await rows('events.jsonl')
    expect(events.filter((row) => row.k === 'click').map((row) => (row.el as Record<string, unknown>).text))
      .toEqual(['in the study profile', 'in the copy', 'after the restart'])
    const marked = events.find((row) => row.reason === 'copied-profile') as Record<string, number>
    const copied = events.find((row) => row.k === 'click' && (row.el as Record<string, unknown>).text === 'in the copy')
    expect(marked).toMatchObject({ kind: 'gap' })
    expect(marked.from).toBeLessThanOrEqual(Number(copied?.receivedAt ?? copied?.t))
    expect(marked.at).toBeGreaterThanOrEqual(marked.from)
    back.socket.close()
  })

  it('lets a StudyBrowser without an install id resume a capture, as before', async () => {
    const { bridge, port } = await open()
    const a = await authenticate(bridge, port)
    await watching(bridge, a)
    a.socket.close()
    await until(() => !bridge.snapshot().connected)
    const again = await authenticate(bridge, port)
    expect(bridge.snapshot().connected).toBe(true)
    expect(bridge.snapshot().error).toBeNull()
    again.socket.send(click('resumed'))
    await new Promise((resolve) => setTimeout(resolve, 50))
    await stopped(bridge, again)
    expect((await rows('events.jsonl')).filter((row) => row.k === 'click')).toHaveLength(1)
    again.socket.close()
  })

  it('counts DOM replay events StudyBrowser had to leave out, and marks where they are missing', async () => {
    const { bridge, port } = await open()
    const a = await authenticate(bridge, port, true, { instance: A })
    const recordingId = await watching(bridge, a, true)
    const lost = (reason: string, events: number, from: number, to: number) =>
      ({ kind: 'rrweb', event: { type: 5, timestamp: from, data: { tag: 'bb-dropped', payload: { reason, events, from, to } } } })
    a.socket.send(JSON.stringify({
      type: 'capture', stream: 'session', recordingId, tabId: 3, entries: [
        { kind: 'rrweb', event: { type: 4, data: { href: 'https://claude.ai/chat' }, timestamp: 900 } },
        { kind: 'rrweb', event: { type: 2, data: { node: { type: 0 } }, timestamp: 901 } },
        lost('disconnected', 40, 1000, 5000),
        lost('too-large', 1, 6000, 6000),
        { kind: 'rrweb', event: { type: 4, data: { href: 'https://claude.ai/chat' }, timestamp: 7000 } },
        { kind: 'rrweb', event: { type: 2, data: { node: { type: 0 } }, timestamp: 7001 } }
      ]
    }))
    a.socket.send(click('during the replay'))
    const note = '40 page replay events were lost while Chrome was disconnected. The replay skips them. ' +
      'One page replay event was too large to send (over 24 MB) and is missing from the replay.'
    await until(() => bridge.snapshot().error === note)
    await stopped(bridge, a, true)

    const summary = JSON.parse(await fs.readFile(join(root, ids.participant, ids.session, 'browser', 'session.json'), 'utf8'))
    expect(summary).toMatchObject({ replayEvents: 6, replayDropped: 41, replayError: note, error: null })
    expect((await rows('events.jsonl')).filter((row) => row.kind === 'gap')).toEqual([
      expect.objectContaining({ reason: 'replay-dropped', cause: 'disconnected', events: 40, from: 1000, to: 5000, t: 1000, tabId: 3 }),
      expect.objectContaining({ reason: 'replay-dropped', cause: 'too-large', events: 1, from: 6000, to: 6000, t: 6000, tabId: 3 })
    ])
    const parsed = await studySession(root, ids)
    expect(parsed?.browser?.replayError).toBe(note)
    a.socket.close()
  })

  it('closes a message over 24 MB before reading it, and the capture waits for Chrome to come back', async () => {
    const { bridge, port } = await open()
    const a = await authenticate(bridge, port, true, { instance: A })
    await watching(bridge, a)
    a.socket.send('x'.repeat(24 * 1024 * 1024 + 1))
    expect((await a.closed).code).toBe(1009)
    await until(() => bridge.snapshot().error !== null)
    expect(bridge.snapshot().error).toBe('Chrome disconnected. Waiting for it to reconnect.')
    const again = await authenticate(bridge, port, true, { instance: A })
    expect(bridge.snapshot()).toMatchObject({ connected: true, error: null })
    again.socket.send(click('after the large message'))
    await new Promise((resolve) => setTimeout(resolve, 50))
    await stopped(bridge, again)
    const summary = JSON.parse(await fs.readFile(join(root, ids.participant, ids.session, 'browser', 'session.json'), 'utf8'))
    expect(summary).toMatchObject({ error: null, disconnects: 1, events: 1 })
    again.socket.close()
  })
})
