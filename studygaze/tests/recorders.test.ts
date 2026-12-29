import { execFileSync } from 'node:child_process'
import { createHmac, randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { createWriteStream, existsSync, promises as fs, readFileSync } from 'node:fs'
import { createServer, type AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { WebSocket } from 'ws'
import { contractErrors, SCHEMAS } from '../src/shared/contract'
import { BrowserBridge } from '../src/main/browser-bridge'
import { policyPayload } from '../src/main/recorders'
import { studySession } from '../src/main/study-files'

const cases = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'recorder-contract-cases.json'), 'utf8')) as
  { schema: 'study-event' | 'recorder'; valid: boolean; why: string; value: unknown }[]
const canonical = resolve(__dirname, '..', '..', 'protocol')

const manifest = {
  contract: 1, recorder: 'studyhelp', title: 'StudyHelp', version: '1.0.0',
  captures: ['When the participant opened the help panel.'], content: 'metadata-only'
}

describe('recorder contract', () => {
  it.each(cases.map((item) => [`${item.schema}: ${item.why}`, item] as const))('%s', (_, item) => {
    expect(contractErrors(item.value, SCHEMAS[item.schema]).length === 0).toBe(item.valid)
  })

  it.runIf(existsSync(canonical))('keeps the same schemas and cases as StudyLoop', () => {
    for (const [copy, original] of [
      ['src/shared/contract/study-event.schema.json', 'src/protocol/schema/study-event.schema.json'],
      ['src/shared/contract/recorder.schema.json', 'src/protocol/schema/recorder.schema.json'],
      ['tests/fixtures/recorder-contract-cases.json', 'tests/fixtures/recorder-contract-cases.json']
    ]) expect(readFileSync(resolve(__dirname, '..', copy), 'utf8')).toBe(readFileSync(join(canonical, original), 'utf8'))
  })

  it('holds each recorder to its content policy', () => {
    expect(policyPayload({ state: 'open', count: 2 }, 'metadata-only')).toEqual({ state: 'open', count: 2 })
    expect(policyPayload({ query: 'how do I sort' }, 'metadata-only')).toBeNull()
    expect(policyPayload({ text: 'key sk-abcdefghijklmnopqrstuvwxyz' }, 'redacted')).toEqual({ text: 'key [redacted secret]' })
    expect(policyPayload({ text: 'as typed' }, 'full')).toEqual({ text: 'as typed' })
  })

  it('uses the same bounded single-word policy as StudyTrace', () => {
    for (const value of ['https://example.com/page', 'hello!world', '', 'a'.repeat(41)]) {
      expect(policyPayload({ value }, 'metadata-only')).toBeNull()
    }
    expect(policyPayload({ state: 'focused' }, 'metadata-only')).toEqual({ state: 'focused' })
    expect(policyPayload({ 'bad!': true }, 'metadata-only')).toBeNull()
  })

  it('finds text however it is hidden, and refuses a payload nested too deep', () => {
    expect(policyPayload({ q: 'my\u200bpassword\u200bis\u200bhunter2' }, 'metadata-only')).toBeNull()
    expect(policyPayload({ 'my password is hunter2': true }, 'metadata-only')).toBeNull()
    expect(policyPayload({ q: Array(17).fill('word') }, 'metadata-only')).toBeNull()
    expect(policyPayload({ 'key sk-abcdefghijklmnopqrstuvwxyz': 1 }, 'redacted')).toEqual({ 'key [redacted secret]': 1 })
    let deep: unknown = {}
    for (let i = 0; i < 20_000; i++) deep = { a: deep }
    expect(() => policyPayload(deep, 'full')).toThrow('nests deeper')
  })
})

async function freePort(): Promise<number> {
  const server = createServer()
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const port = (server.address() as AddressInfo).port
  await new Promise<void>((done) => server.close(() => done()))
  return port
}

/** A recorder as a browser extension would write it: the handshake, then its manifest. */
async function connect(bridge: BrowserBridge, port: number, recorder: unknown): Promise<{
  socket: WebSocket; next: () => Promise<Record<string, unknown>>; closed: Promise<number>
}> {
  const socket = new WebSocket(`ws://127.0.0.1:${port}`)
  const queue: Record<string, unknown>[] = []
  const waiting: ((message: Record<string, unknown>) => void)[] = []
  socket.on('message', (data) => {
    const message = JSON.parse(data.toString()) as Record<string, unknown>
    const take = waiting.shift()
    if (take) take(message)
    else queue.push(message)
  })
  const closed = new Promise<number>((done) => socket.on('close', (code) => done(code)))
  const next = (): Promise<Record<string, unknown>> => new Promise((done) => {
    const message = queue.shift()
    if (message) done(message)
    else waiting.push(done)
  })
  const challenge = await next()
  const cNonce = randomBytes(16).toString('hex')
  const mac = createHmac('sha256', bridge.tokenValue).update(`ext|${challenge.nonce}|${cNonce}`).digest('hex')
  socket.send(JSON.stringify({ type: 'auth', v: 2, cNonce, mac }))
  expect(await next()).toMatchObject({ type: 'auth-ok' })
  socket.send(JSON.stringify({ type: 'hello', recorder }))
  return { socket, next, closed }
}

describe('connected recorders', () => {
  let root = ''
  let bridge: BrowserBridge | null = null

  afterEach(async () => {
    await bridge?.dispose()
    bridge = null
    if (root) await fs.rm(root, { recursive: true, force: true })
  })

  async function start(): Promise<number> {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-recorders-'))
    const port = await freePort()
    bridge = new BrowserBridge({
      port, tokenFile: join(root, 'token'),
      extensionPath: join(root, 'extension'), onStatus: () => undefined
    })
    await bridge.initialize()
    return port
  }

  it('records a recorder that joins with its manifest into its own session folder', async () => {
    const port = await start()
    const { socket, next } = await connect(bridge!, port, manifest)
    expect(await next()).toMatchObject({ type: 'joined', recorder: 'studyhelp' })
    expect(await next()).toEqual({ type: 'session', recording: false })
    expect(bridge!.snapshot().recorders).toMatchObject([{ recorder: 'studyhelp', title: 'StudyHelp', recording: false }])

    socket.send(JSON.stringify({ type: 'events', events: [{ type: 'help_opened', payload: {} }] }))
    expect(await next()).toMatchObject({ type: 'rejected', count: 1 })

    await fs.mkdir(join(root, 'P001', 'S01'), { recursive: true })  // StudyTrace makes the session folder first
    const session = { root, participant: 'P001', session: 'S01', condition: 'assisted', taskId: 't1' }
    expect(await bridge!.recorders.start(session, ['studyhelp'])).toEqual([])
    expect(await next()).toMatchObject({ type: 'session', recording: true, sessionId: 'P001-S01', condition: 'assisted' })
    const now = new Date().toISOString()
    socket.send(JSON.stringify({ type: 'events', events: [
      { type: 'help_opened', payload: { panel: 'hints', seconds: 4 } },
      { type: 'help_opened', payload: { query: 'how do I sort' } },
      { type: 'Help Opened', payload: {} },
      { type: 'help_closed', ts: now, mono: 1520, payload: { seconds: 9 } }
    ] }))
    expect(await next()).toMatchObject({ type: 'rejected', count: 2, reason: expect.stringContaining('metadata-only') })
    await new Promise((done) => setTimeout(done, 30))

    const problems = await bridge!.recorders.stop()
    expect(problems).toEqual(['StudyHelp: 2 events did not follow the contract and were left out.'])
    expect(await next()).toEqual({ type: 'session', recording: false })

    const folder = join(root, 'P001', 'S01', 'studyhelp')
    const saved = JSON.parse(await fs.readFile(join(folder, 'recorder.json'), 'utf8'))
    expect(contractErrors(saved, SCHEMAS.recorder)).toEqual([])
    expect(saved.events).toEqual(['events.jsonl'])
    const rows = (await fs.readFile(join(folder, 'events.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
    expect(rows.map((row) => [row.seq, row.type, row.source, row.taskId])).toEqual([
      [0, 'help_opened', 'studyhelp', 't1'], [1, 'help_closed', 'studyhelp', 't1']
    ])
    for (const row of rows) expect(contractErrors(row, SCHEMAS['study-event'])).toEqual([])
    expect(rows[1]).toMatchObject({ ts: now, mono: 1520, participantId: 'P001' })
    socket.close()
  })

  it.runIf(process.env.STUDYTRACE_PYTHON)('writes folders StudyTrace reads onto its timeline without warnings', async () => {
    const port = await start()
    const { socket, next } = await connect(bridge!, port, manifest)
    await next()
    await next()
    const directory = join(root, 'P001', 'S01')
    await fs.mkdir(directory, { recursive: true })
    const begin = Date.now() - 1_000
    await bridge!.recorders.start({ root, participant: 'P001', session: 'S01', condition: '', taskId: '' }, ['studyhelp'])
    await next()
    socket.send(JSON.stringify({ type: 'events', events: [{ type: 'help_opened', payload: { seconds: 2, panel: 'hints' } }] }))
    await new Promise((done) => setTimeout(done, 30))
    await bridge!.recorders.stop()
    await fs.writeFile(join(directory, 'metadata.json'), JSON.stringify({ created_unix_ms: begin, ended_unix_ms: Date.now() + 1_000 }))
    const script = [
      'import json, sys', 'from pathlib import Path', 'from studytrace.plugins import plugin_rows, plugin_warnings',
      'session = Path(sys.argv[1])', 'meta = json.loads((session / "metadata.json").read_text())',
      'rows = [row[1:4] for row in plugin_rows(session, meta["created_unix_ms"], meta["ended_unix_ms"])]',
      'print(json.dumps({"rows": rows, "warnings": plugin_warnings(session)}))'
    ].join('\n')
    const result = JSON.parse(execFileSync(process.env.STUDYTRACE_PYTHON!, ['-c', script, directory], { encoding: 'utf8' }))
    expect(result).toEqual({ rows: [['studyhelp', 'help_opened', '{"seconds": 2, "panel": "hints"}']], warnings: [] })
    socket.close()
  })

  it('refuses a second recorder of the same name, a reserved name and an invalid manifest', async () => {
    const port = await start()
    const first = await connect(bridge!, port, manifest)
    expect(await first.next()).toMatchObject({ type: 'joined' })
    const names = ['agent', 'activitywatch', 'logs', 'studyagent', 'studytrace-ide']
    for (const recorder of [manifest, ...names.map((name) => ({ ...manifest, recorder: name })), { ...manifest, content: 'none' }]) {
      const other = await connect(bridge!, port, recorder)
      expect(await other.next()).toMatchObject({ type: 'error' })
      expect(await other.closed).toBe(4003)
    }
    first.socket.close()
  })

  it('reports every event it leaves out: over the batch limit, at an impossible time, or nested too deep', async () => {
    const port = await start()
    const { socket, next } = await connect(bridge!, port, manifest)
    await next()
    await next()
    await fs.mkdir(join(root, 'P001', 'S01'), { recursive: true })
    await bridge!.recorders.start({ root, participant: 'P001', session: 'S01', condition: '', taskId: '' }, ['studyhelp'])
    await next()
    const deep = '{"a":'.repeat(5_000) + '{}' + '}'.repeat(5_000) // as text: writing it as JSON would need more stack than Linux gives
    socket.send(JSON.stringify({ type: 'events', events: Array(1_001).fill({ type: 'tick', payload: {} }) }))
    expect(await next()).toMatchObject({ type: 'rejected', count: 1, reason: expect.stringContaining('at most 1,000') })
    for (const event of ['"ts":"1999-02-31T23:00:00Z"', '"ts":"2001-01-01T00:00:00Z"', `"payload":${deep}`]) {
      socket.send(`{"type":"events","events":[{"type":"tick",${event}}]}`)
      expect(await next()).toMatchObject({ type: 'rejected', count: 1 })
    }
    socket.close()
    await new Promise((done) => setTimeout(done, 50))
    const problems = await bridge!.recorders.stop()
    expect(problems).toHaveLength(2)
    expect(problems[0]).toMatch(/^StudyHelp disconnected at \d\d:\d\d:\d\d and did not come back\. Its events stop there\.$/)
    expect(problems[1]).toBe('StudyHelp: 4 events did not follow the contract and were left out.')
  })

  it('takes a recorder back into the same file when it reconnects during the recording', async () => {
    const port = await start()
    const first = await connect(bridge!, port, manifest)
    await first.next()
    await first.next()
    await fs.mkdir(join(root, 'P001', 'S01'), { recursive: true })
    await bridge!.recorders.start({ root, participant: 'P001', session: 'S01', condition: '', taskId: '' }, ['studyhelp'])
    await first.next()
    first.socket.send(JSON.stringify({ type: 'events', events: [{ type: 'tick', payload: { n: 1 } }] }))
    await new Promise((done) => setTimeout(done, 50))
    first.socket.close()
    await new Promise((done) => setTimeout(done, 50))
    expect(bridge!.recorders.list()).toMatchObject([{ recorder: 'studyhelp', recording: true, away: true, events: 1 }])
    const changed = await connect(bridge!, port, { ...manifest, content: 'full' })
    expect(await changed.next()).toMatchObject({ type: 'error', message: expect.stringContaining('changed its recorder.json') })
    const reordered = {
      title: manifest.title, content: manifest.content, captures: manifest.captures,
      version: manifest.version, recorder: manifest.recorder, contract: manifest.contract
    }
    const second = await connect(bridge!, port, reordered)
    expect(await second.next()).toMatchObject({ type: 'joined' })
    expect(await second.next()).toMatchObject({ type: 'session', recording: true })
    second.socket.send(JSON.stringify({ type: 'events', events: [{ type: 'tick', payload: { n: 2 } }] }))
    await new Promise((done) => setTimeout(done, 50))
    const problems = await bridge!.recorders.stop()
    expect(problems).toEqual([expect.stringMatching(/^StudyHelp was disconnected once for \d+ s in all\. Its events have gaps there\.$/)])
    const rows = (await fs.readFile(join(root, 'P001', 'S01', 'studyhelp', 'events.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line))
    expect(rows.map((row) => [row.seq, row.payload.n])).toEqual([[0, 1], [1, 2]])
    second.socket.close()
  })

  it('says when a ticked recorder is not connected', async () => {
    await start()
    const session = { root, participant: 'P001', session: 'S01', condition: '', taskId: '' }
    expect(await bridge!.recorders.start(session, ['studyhelp'])).toEqual(['studyhelp is not connected, so it did not record.'])
    await bridge!.recorders.stop()
  })
})

describe('saved recorder folders', () => {
  let root = ''
  afterEach(async () => { if (root) await fs.rm(root, { recursive: true, force: true }) })

  it('lists them from their manifests, with what they counted', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-saved-'))
    const directory = join(root, 'P001', 'S01')
    await fs.mkdir(join(directory, 'studyhelp'), { recursive: true })
    await fs.writeFile(join(directory, 'studyhelp', 'recorder.json'), JSON.stringify({
      ...manifest, events: ['events.jsonl'], files: { 'notes.md': 'Notes' }
    }))
    await fs.writeFile(join(directory, 'studyhelp', 'events.jsonl'), '{}\n{}\n')
    await fs.writeFile(join(directory, 'studyhelp', 'notes.md'), 'notes')
    await fs.mkdir(join(directory, 'help'))
    await fs.writeFile(join(directory, 'help', 'recorder.json'), JSON.stringify(manifest))
    const session = await studySession(root, { participant: 'P001', session: 'S01' })
    expect(session?.recorders).toEqual([{ folder: 'studyhelp', title: 'StudyHelp', events: 2 }])
    expect(session?.warnings).toContain('help: the folder must be named studyhelp.')
  })

  it('counts every event in a recorder file over the old 50 MB limit', async () => {
    root = await fs.mkdtemp(join(tmpdir(), 'studygaze-saved-'))
    const directory = join(root, 'P001', 'S01')
    const folder = join(directory, 'studyhelp')
    await fs.mkdir(folder, { recursive: true })
    await fs.writeFile(join(folder, 'recorder.json'), JSON.stringify({ ...manifest, events: ['events.jsonl'] }))
    const linesPerChunk = 65_536 // exactly 1 MiB of 16-byte lines
    const chunks = 50 // 52.4 MB, above the old 50 MB cap that reported zero events
    const stream = createWriteStream(join(folder, 'events.jsonl'))
    const chunk = '{"type":"tick"}\n'.repeat(linesPerChunk)
    for (let i = 0; i < chunks; i++) if (!stream.write(chunk)) await once(stream, 'drain')
    stream.end()
    await once(stream, 'close')
    const session = await studySession(root, { participant: 'P001', session: 'S01' })
    expect(session?.recorders[0].events).toBe(linesPerChunk * chunks)
  })
})
