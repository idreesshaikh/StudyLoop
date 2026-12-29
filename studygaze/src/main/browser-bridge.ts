import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { createReadStream, createWriteStream, promises as fs, readFileSync, type WriteStream } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { WebSocketServer, WebSocket } from 'ws'
import type { BrowserCaptureStatus, StudyIds } from '@shared/study'
import { RecorderHost } from './recorders'

const WS_AUTH_VERSION = 2
const AUTH_TIMEOUT_MS = 10_000
const CALL_TIMEOUT_MS = 30_000
const CONNECT_WAIT_MS = 5_000
const TOKEN_BYTES = 16
// The largest message StudyGaze reads. The ws server closes a connection that sends a larger one (1009) before it is
// buffered; StudyBrowser splits its replay batches to stay far below it (browser-extension/src/background.ts).
const MESSAGE_MAX_BYTES = 24 * 1024 * 1024
// StudyBrowser keeps a random id per install, so per Chrome profile; older versions send none.
const INSTANCE = /^[0-9a-f-]{8,64}$/i
// How long a StudyBrowser that was turned away still counts as present: it tries again about once a minute.
const OTHER_EXTENSION_MS = 150_000
// A copied Chrome profile folder carries the same install id. When that id says hello while its old connection is still
// open, StudyGaze pings the old one: a browser answers pings by itself, while a restarted service worker's connection
// is gone and cannot. An answer within this time means two browsers share the id, and the newcomer is told to make a
// new one (COPY_CLOSE_CODE, StudyBrowser's background.ts); no answer means the same install came back. Which of two
// such browsers is the copy: StudyBrowser also sends an id for each run of its browser, which a copied profile never
// shares (`boot`), and a capture keeps the run it started in; a copy that took the connection while that browser
// reconnected leaves it again when the browser returns.
const COPY_PROBE_MS = 2_000
const COPY_CLOSE_CODE = 4004

/** One connection's handshake. The first message after it decides the role: StudyBrowser, or another recorder. */
interface Peer {
  challenge: string
  authed: boolean
  timer: NodeJS.Timeout
  /** The same StudyBrowser connected again and took this connection's place. */
  replaced?: boolean
  /** Messages held while StudyGaze asks the old connection with the same install id whether it is still there. */
  held?: WebSocket.RawData[]
  /** The connection that question was about, found gone: this one may take its place while it holds the slot. */
  probed?: WebSocket
}

interface PendingCall {
  resolve: (value: unknown) => void
  reject: (error: Error) => void
  timer: NodeJS.Timeout
}

interface ReplayState {
  recordingId: string
  tabId: number
  stream: WriteStream
  path: string
  events: number
  stopping?: boolean
  /** The tab is on a page outside the allowlist: its replay events are dropped until an allowlisted page loads. */
  paused?: boolean
}

interface ClockSync {
  offsetMs: number
  rttMs: number
  samples: number
  at: string
  source: 'page'
}

interface WatchState {
  watchId: string
  ids: StudyIds
  /** The StudyBrowser install the capture started in; only it may resume the capture. null: a version without an id. */
  instance: string | null
  /** The run of the browser the capture started in (`boot`), which tells that browser from a copy of its profile. */
  boot: string | null
  directory: string
  stream: WriteStream
  events: number
  startedAt: string
  readyAt?: string
  stopRequestedAt?: string
  tabId: number | null
  lastUrlByTab: Map<number, string>
  seen: Set<string>
  clockOffsetMs: number | null
  clockSync: ClockSync | null
  replay: ReplayState | null
  replayEvents: number
  /** Replay events StudyBrowser had to leave out: dropped while Chrome was disconnected, or too large to send. */
  replayDropped: number
  replayTooLarge: number
  replayFile: string | null
  replayError: string | null
  error: string | null
  chat: ChatTurn[]
  chatUnrecognized: Set<string>
  /** Chrome's connection during the capture: when it dropped (null while connected), how often and how long. */
  /** A second StudyBrowser was turned away after this capture started. */
  otherRefused: boolean
  disconnectedAt: number | null
  disconnects: number
  disconnectedMs: number
}

interface ChatTurn {
  t: number
  site: string
  role: 'user' | 'assistant'
  text: string
  initial: boolean
  revision: number
  partial: boolean
  thread: string
  conversation: string
  index: number | null
}

interface BrowserWatchOptions {
  domReplay?: boolean
  consent?: boolean
}

interface BrowserBridgeOptions {
  port: number
  tokenFile: string
  extensionPath: string
  onStatus: (status: BrowserCaptureStatus) => void
  /** Event bytes in one replay page before the next full snapshot starts another (tests set it low). */
  replayPartBytes?: number
}

// 50 MB of events opened in 0.5 s with a 549 MB renderer (Electron, synthetic chat page, 12-24).
const REPLAY_PART_BYTES = 64 * 1024 * 1024

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function hmac(token: string, value: string): string {
  return createHmac('sha256', token).update(value).digest('hex')
}

function redactText(value: string): string {
  return value
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g, '[redacted private key]')
    .replace(/\b(?:sk|rk)-[A-Za-z0-9_-]{20,}\b/g, '[redacted secret]')
    .replace(/\b(?:gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b/g, '[redacted secret]')
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[character] ?? character)
}

function equalHex(left: string, right: string): boolean {
  if (!/^[0-9a-f]{64}$/i.test(left) || !/^[0-9a-f]{64}$/i.test(right)) return false
  return timingSafeEqual(Buffer.from(left, 'hex'), Buffer.from(right, 'hex'))
}

/** Prompts and answers the participant produced during the session; history already on screen is not counted. */
function chatCounts(chat: ChatTurn[]): { prompts: number; responses: number } {
  const fresh = chat.filter((turn) => !turn.initial && !turn.revision)
  return {
    prompts: fresh.filter((turn) => turn.role === 'user').length,
    responses: fresh.filter((turn) => turn.role === 'assistant').length
  }
}

function transcriptWarning(chat: ChatTurn[]): string | null {
  const pending = new Set<string>()
  for (const turn of chat) {
    if (turn.initial) continue
    if (turn.partial || turn.text.endsWith('\n[…]')) return 'An AI turn was still streaming or truncated. Review the browser transcript.'
    if (turn.index === null) return 'Missing AI turn index. Review the browser transcript.'
    const key = (path: string, index: number) => JSON.stringify([turn.thread, path, index])
    if (turn.role === 'user' && !turn.revision) pending.add(key(turn.conversation, turn.index))
    if (turn.role === 'assistant') {
      for (const origin of [turn.conversation, '/', '/new']) {
        if (pending.delete(key(origin, turn.index - 1))) break
      }
    }
  }
  return pending.size ? 'A new prompt has no complete response. Check the browser transcript.' : null
}

const SITE_NAMES: Record<string, string> = { chatgpt: 'ChatGPT', claude: 'Claude' }

function chatWarning(sites: Set<string> | undefined): string | null {
  if (!sites?.size) return null
  const names = [...sites].map((site) => SITE_NAMES[site] ?? site).join(' and ')
  return `${names} changed its page layout, so its transcript is missing. The text of its pages is in browser/events.jsonl. Look for a newer StudyGaze.`
}

/** What the page replay is missing because StudyBrowser had to leave events out; null when it is complete. */
function replayLoss(watch: WatchState): string | null {
  const disconnected = watch.replayDropped - watch.replayTooLarge
  const notes = []
  if (disconnected > 0) {
    notes.push(`${disconnected.toLocaleString('en')} page replay ${disconnected === 1 ? 'event was' : 'events were'} lost while Chrome was disconnected. The replay skips ${disconnected === 1 ? 'it' : 'them'}.`)
  }
  if (watch.replayTooLarge > 0) {
    notes.push(`${watch.replayTooLarge === 1 ? 'One page replay event was' : `${watch.replayTooLarge.toLocaleString('en')} page replay events were`} too large to send (over 24 MB) and ${watch.replayTooLarge === 1 ? 'is' : 'are'} missing from the replay.`)
  }
  return notes.length ? notes.join(' ') : null
}

function joined(...notes: (string | null | undefined)[]): string | null {
  const kept = notes.filter((note): note is string => Boolean(note))
  return kept.length ? kept.join(' ') : null
}

/** A readable record of the AI conversation, in the order it happened. events.jsonl stays the source data. */
function chatTranscript(watch: WatchState): string {
  const start = Date.parse(watch.startedAt)
  const clock = (t: number): string => {
    const seconds = Math.max(0, Math.round((t - start) / 1000))
    return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
  }
  const lines = [`# ${watch.ids.participant} / ${watch.ids.session} · AI conversation`, '',
    `Browser capture started ${watch.startedAt}. Times are minutes:seconds from that point.`, '']
  for (const turn of watch.chat) {
    const who = turn.role === 'user' ? 'Participant' : SITE_NAMES[turn.site] ?? turn.site
    const notes = [turn.initial && 'earlier in the conversation', turn.revision && 'changed after it was first recorded',
      turn.partial && 'still streaming when the page closed'].filter(Boolean)
    lines.push(`## ${clock(turn.t)} · ${who}${notes.length ? ` (${notes.join(', ')})` : ''}`, '', turn.text, '')
  }
  return lines.join('\n')
}

export class BrowserBridge {
  private server: WebSocketServer | null = null
  private socket: WebSocket | null = null
  /** The install id of the StudyBrowser in the extension slot, or of the last one there; null for a version without one. */
  private extensionInstance: string | null = null
  /** The browser run (`boot`) of the StudyBrowser in the extension slot, and since when it holds the slot. */
  private extensionBoot: string | null = null
  private extensionSince = 0
  /** When a second StudyBrowser (another Chrome profile or browser) was last turned away. */
  private otherExtensionAt: number | null = null
  private otherExtensionTimer: NodeJS.Timeout | null = null
  private peers = new Map<WebSocket, Peer>()
  readonly recorders = new RecorderHost(() => this.scheduleNotify())
  private pending = new Map<string, PendingCall>()
  private token = ''
  private allowlist: string[] = []
  private extensionVersion: string | null = null
  private outdated = false
  private siteAccess = false
  private watch: WatchState | null = null
  private lastEventAt: number | null = null
  private error: string | null = null
  private notifyTimer: NodeJS.Timeout | null = null
  private disposed = false

  constructor(private readonly options: BrowserBridgeOptions) {}

  get tokenValue(): string {
    return this.token
  }

  /** The version in the app's own folder, which Chrome runs only once it has reloaded it. */
  private ownVersion(): string | null {
    try {
      return String(JSON.parse(readFileSync(join(this.options.extensionPath, 'manifest.json'), 'utf8')).version)
    } catch {
      return null
    }
  }

  get extensionPathValue(): string {
    return this.options.extensionPath
  }

  get watching(): boolean {
    return this.watch !== null
  }

  async initialize(): Promise<void> {
    this.token = await this.loadToken()
    await this.listen()
  }

  private async loadToken(): Promise<string> {
    try {
      const existing = (await fs.readFile(this.options.tokenFile, 'utf8')).trim()
      if (existing.length >= 16) return existing
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error
    }
    const token = randomBytes(TOKEN_BYTES).toString('hex')
    await fs.mkdir(join(this.options.tokenFile, '..'), { recursive: true, mode: 0o700 })
    await fs.writeFile(this.options.tokenFile, token + '\n', { mode: 0o600, flag: 'wx' })
    return token
  }

  private async listen(): Promise<void> {
    try {
      const server = new WebSocketServer({ host: '127.0.0.1', port: this.options.port, maxPayload: MESSAGE_MAX_BYTES })
      this.server = server
      server.on('connection', (socket) => this.accept(socket))
      await new Promise<void>((resolve) => {
        let done = false
        const finish = (): void => {
          if (done) return
          done = true
          resolve()
        }
        server.on('listening', () => {
          this.error = null
          this.scheduleNotify()
          finish()
        })
        server.on('error', (error) => {
          this.error = (error as NodeJS.ErrnoException).code === 'EADDRINUSE'
            ? 'Another StudyGaze has the browser. Quit it and open this one again.'
            : `StudyGaze can’t reach the browser: ${messageOf(error)}`
          this.scheduleNotify()
          finish()
        })
        setTimeout(finish, 1_500)
      })
    } catch (error) {
      this.error = `Could not start browser capture: ${messageOf(error)}`
      this.scheduleNotify()
    }
  }

  private accept(socket: WebSocket): void {
    const peer: Peer = {
      challenge: randomBytes(32).toString('hex'),
      authed: false,
      timer: setTimeout(() => {
        if (!peer.authed) socket.close(4002, 'handshake timed out')
      }, AUTH_TIMEOUT_MS)
    }
    this.peers.set(socket, peer)
    socket.send(JSON.stringify({ type: 'challenge', v: WS_AUTH_VERSION, nonce: peer.challenge }))
    socket.on('message', (data) => this.onMessage(socket, data))
    socket.on('close', () => this.onClose(socket))
    socket.on('error', () => undefined)
  }

  private onMessage(socket: WebSocket, data: WebSocket.RawData): void {
    const peer = this.peers.get(socket)
    if (!peer || peer.replaced) return
    // Larger than MESSAGE_MAX_BYTES never gets here: the server's maxPayload closes the connection (1009) first.
    const raw = Array.isArray(data) ? Buffer.concat(data).toString()
      : Buffer.isBuffer(data) ? data.toString() : Buffer.from(data as ArrayBuffer).toString()
    let message: Record<string, unknown>
    try {
      message = JSON.parse(raw) as Record<string, unknown>
    } catch {
      return
    }
    if (!message || typeof message !== 'object') return
    if (!peer.authed) {
      this.onAuth(socket, peer, message)
      return
    }
    if (peer.held) {
      peer.held.push(data)
      return
    }
    if (this.recorders.has(socket)) {
      try {
        this.recorders.receive(socket, message)
      } catch (error) {
        // Nothing a recorder sends may take down the app.
        console.warn('A recorder message could not be handled:', error instanceof Error ? error.message : error)
      }
      return
    }
    if (socket !== this.socket) {
      if (message.type === 'hello' && message.recorder !== undefined) {
        this.recorders.join(socket, message.recorder)
        return
      }
      // StudyBrowser says hello first, with its install id. A capture can only be resumed by the install it started
      // in: StudyBrowser in a second Chrome profile or browser with the same token must never take it over.
      const instance = message.type === 'hello' && typeof message.instance === 'string' && INSTANCE.test(message.instance)
        ? message.instance : null
      const boot = message.type === 'hello' && typeof message.boot === 'string' && INSTANCE.test(message.boot)
        ? message.boot : null
      if (this.socket && instance !== null && instance === this.extensionInstance) {
        if (peer.probed !== this.socket && this.socket.readyState === WebSocket.OPEN) {
          this.probeCopy(socket, peer, this.socket, data, boot)
          return
        }
        // The same install connected again, so its old connection is gone even if its close has not arrived yet.
        const stale = this.socket
        const old = this.peers.get(stale)
        if (old) old.replaced = true
        this.releaseExtension(stale)
        stale.close(4000, 'Replaced by a newer connection from the same browser')
      }
      const owner = this.watch?.instance ?? null
      if (this.socket || (owner !== null && instance !== owner)) {
        this.noteOtherExtension()
        // 4000 makes StudyBrowser wait a minute before it tries again.
        socket.close(4000, this.socket ? 'Another extension is already connected'
          : 'StudyGaze is recording from StudyBrowser in another Chrome profile or browser')
        return
      }
      this.socket = socket
      this.extensionInstance = instance
      this.extensionBoot = boot
      this.extensionSince = Date.now()
      this.siteAccess = false
    }
    if (message.type === 'ping') {
      socket.send(JSON.stringify({ type: 'pong' }))
      return
    }
    if (message.type === 'hello') {
      this.extensionVersion = typeof message.version === 'string' ? message.version : null
      const own = this.ownVersion()
      this.outdated = own !== null && (this.extensionVersion ?? '0').localeCompare(own, 'en', { numeric: true }) < 0
      this.siteAccess = message.siteAccess === true
      const watch = this.watch
      if (watch?.disconnectedAt != null) {
        const gapMs = Date.now() - watch.disconnectedAt
        watch.disconnects++
        watch.disconnectedMs += gapMs
        watch.disconnectedAt = null
        this.writeRecord({ kind: 'resumed', reason: 'extension-reconnected', gapMs, at: Date.now() })
      }
      this.error = watch?.error ?? null
      // An older StudyBrowser reloads itself for this version, unless it is recording.
      socket.send(JSON.stringify({ type: 'domains', domains: this.allowlist, ...(this.outdated && !watch ? { version: own } : {}) }))
      if (!this.watch && message.recording === true) { // one that a crash of StudyGaze left running
        void this.call('session_record_stop', {}).catch(() => undefined)
        void this.call('watch_stop', {}).catch(() => undefined)
      }
      this.scheduleNotify()
      return
    }
    if (message.type === 'siteAccess') {
      this.siteAccess = message.granted === true
      this.scheduleNotify()
      return
    }
    if (message.type === 'watch') {
      this.onWatch(message)
      return
    }
    if (message.type === 'capture' && message.stream === 'session') {
      this.onReplay(message)
      return
    }
    if (typeof message.id === 'string') {
      const pending = this.pending.get(message.id)
      if (!pending) return
      this.pending.delete(message.id)
      clearTimeout(pending.timer)
      if (message.ok) pending.resolve(message.result)
      else pending.reject(new Error(typeof message.error === 'string' ? message.error : 'Browser extension error.'))
    }
  }

  private onAuth(socket: WebSocket, peer: Peer, message: Record<string, unknown>): void {
    if (message.type !== 'auth' || message.v !== WS_AUTH_VERSION || typeof message.cNonce !== 'string' ||
      typeof message.mac !== 'string' || !/^[0-9a-f]{32,128}$/i.test(message.cNonce)) {
      socket.close(4001, 'authentication failed')
      return
    }
    const expected = hmac(this.token, `ext|${peer.challenge}|${message.cNonce}`)
    if (!equalHex(expected, message.mac)) {
      socket.close(4001, 'authentication failed')
      return
    }
    peer.authed = true
    clearTimeout(peer.timer)
    socket.send(JSON.stringify({
      type: 'auth-ok',
      v: WS_AUTH_VERSION,
      mac: hmac(this.token, `srv|${message.cNonce}|${peer.challenge}`)
    }))
    this.scheduleNotify()
  }

  /**
   * A hello with the install id of the connection StudyBrowser already holds. Its messages wait while the old
   * connection is pinged: if it answers, a copied profile is running beside it, and the one of the two that is not the
   * capture's browser run leaves (the newcomer, unless the old connection is the copy); if it closes or stays silent,
   * the same install came back and the hello goes on as usual.
   */
  private probeCopy(socket: WebSocket, peer: Peer, old: WebSocket, hello: WebSocket.RawData, boot: string | null): void {
    peer.held = []
    let settled = false
    const settle = (answered: boolean): void => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      old.off('pong', onPong)
      old.off('close', onGone)
      const held = peer.held ?? []
      peer.held = undefined
      if (socket.readyState !== WebSocket.OPEN) return
      const ownRun = this.watch?.boot ?? null
      const oldIsCopy = answered && this.socket === old && ownRun !== null && boot === ownRun && this.extensionBoot !== ownRun
      if (answered && !oldIsCopy) {
        this.noteOtherExtension()
        socket.close(COPY_CLOSE_CODE, 'StudyBrowser in a copied Chrome profile: it makes a new install id')
        return
      }
      if (oldIsCopy) {
        // The copy took the connection while the capture's browser reconnected: its events since then are marked.
        this.noteOtherExtension()
        this.writeRecord({ kind: 'gap', reason: 'copied-profile', from: this.extensionSince, at: Date.now() })
        const stale = this.peers.get(old)
        if (stale) stale.replaced = true
        this.releaseExtension(old)
        old.close(COPY_CLOSE_CODE, 'StudyBrowser in a copied Chrome profile: it makes a new install id')
      }
      peer.probed = old
      for (const data of [hello, ...held]) this.onMessage(socket, data)
    }
    const onPong = (): void => settle(true)
    const onGone = (): void => settle(false)
    const timer = setTimeout(() => settle(false), COPY_PROBE_MS)
    timer.unref?.()
    old.once('pong', onPong)
    old.once('close', onGone)
    try {
      old.ping()
    } catch {
      settle(false)
    }
  }

  private onClose(socket: WebSocket): void {
    const peer = this.peers.get(socket)
    if (peer) clearTimeout(peer.timer)
    this.peers.delete(socket)
    this.recorders.leave(socket)
    this.releaseExtension(socket)
  }

  /** StudyBrowser's connection is gone: calls on it fail, and a running capture waits for the same install to return. */
  private releaseExtension(socket: WebSocket): void {
    if (this.socket !== socket) return
    this.socket = null
    for (const [id, pending] of this.pending) {
      clearTimeout(pending.timer)
      pending.reject(new Error('Browser extension disconnected.'))
      this.pending.delete(id)
    }
    this.siteAccess = false
    if (this.watch) {
      // Pages keep their events until the extension takes them, so a blip need not lose anything: say it live,
      // and keep it as an error only if Chrome does not come back.
      this.watch.disconnectedAt ??= Date.now()
      this.error = 'Chrome disconnected. Waiting for it to reconnect.'
      this.writeRecord({ kind: 'gap', reason: 'extension-disconnected', at: Date.now() })
    }
    this.scheduleNotify()
  }

  private noteOtherExtension(): void {
    this.otherExtensionAt = Date.now()
    if (this.watch?.readyAt) this.watch.otherRefused = true
    if (this.otherExtensionTimer) clearTimeout(this.otherExtensionTimer)
    // Update the status once it has stopped trying, so the warning does not outlive it.
    this.otherExtensionTimer = setTimeout(() => {
      this.otherExtensionTimer = null
      this.scheduleNotify()
    }, OTHER_EXTENSION_MS + 100)
    this.otherExtensionTimer.unref?.()
    this.scheduleNotify()
  }

  /**
   * StudyBrowser in a second Chrome profile or browser with the same token. Before a capture the two take turns at the
   * connection; a capture keeps it for the install it started in. During a capture only a refusal after its start
   * counts, so the check right after the start (study.ts) never fails on a warning from before it.
   */
  private otherExtension(): string | null {
    const at = this.otherExtensionAt
    if (at === null || Date.now() - at > OTHER_EXTENSION_MS) return null
    const turns = 'StudyBrowser is also installed in another Chrome profile or browser. Remove it there, or the two take turns.'
    const watch = this.watch
    if (!watch) return turns
    if (!watch.otherRefused) return null
    // A version without an install id cannot be told apart from the other one, so they still take turns.
    return watch.instance === null ? turns
      : 'StudyBrowser is also installed in another Chrome profile or browser. It is kept out of this recording; remove it there before the next one.'
  }

  private onWatch(message: Record<string, unknown>): void {
    const active = this.watch
    if (!active || (active.watchId && message.watchId && active.watchId !== message.watchId)) return
    if (typeof message.dropped === 'number' && message.dropped > 0) {
      active.error = this.error = 'Chrome reported dropped events.'
      this.writeRecord({ kind: 'gap', reason: 'events-dropped', count: message.dropped, at: Date.now() })
    }
    const entries = Array.isArray(message.entries) ? message.entries : []
    const tabId = typeof message.tabId === 'number' ? message.tabId : null
    const frameId = typeof message.frameId === 'number' ? message.frameId : undefined
    for (const entry of entries) {
      if (!entry || typeof entry !== 'object') continue
      const row = entry as Record<string, unknown>
      if (typeof row.i === 'string') {
        const key = `${tabId}:${frameId}:${row.i}`
        if (active.seen.has(key)) continue
        active.seen.add(key)
      }
      const watch = this.watch
      if (watch?.replay && tabId === watch.replay.tabId && typeof row.url === 'string' && !this.allowedUrl(row.url)) {
        this.pauseReplay(watch.replay, true)
      }
      this.writeRecord({ ...row, tabId, frameId })
    }
  }

  private onReplay(message: Record<string, unknown>): void {
    const watch = this.watch
    const replay = watch?.replay
    if (!watch || !replay) return
    if (message.recordingId !== replay.recordingId) return
    if (typeof message.tabId === 'number' && message.tabId !== replay.tabId) {
      // Chrome can give a tab a new id (a discarded tab reloaded, a prerendered page shown); the extension moves the
      // recording with it, and the recording id is what identifies it.
      this.writeRecord({ kind: 'browser-replay-tab', from: replay.tabId, tabId: message.tabId, at: Date.now() })
      replay.tabId = message.tabId
    }
    const entries = Array.isArray(message.entries) ? message.entries : []
    for (const entry of entries) {
      if (!entry || typeof entry !== 'object') continue
      const event = (entry as Record<string, unknown>).event
      if (!event || typeof event !== 'object') continue
      const meta = event as { type?: unknown; data?: { href?: unknown; tag?: unknown; payload?: unknown } }
      if (meta.type === 4) { // rrweb's Meta: a page starts, and everything after it is that page
        this.pauseReplay(replay, typeof meta.data?.href !== 'string' || !this.allowedUrl(meta.data.href))
      }
      if (replay.paused) continue
      replay.stream.write(JSON.stringify({
        event,
        tabId: typeof message.tabId === 'number' ? message.tabId : replay.tabId,
        receivedAt: Date.now()
      }) + '\n')
      replay.events++
      watch.replayEvents = replay.events
      // An rrweb custom event StudyBrowser put where it had to leave events out; the player skips it.
      if (meta.type === 5 && meta.data?.tag === 'bb-dropped') this.replayLost(watch, replay, meta.data.payload)
    }
    if (entries.length) this.scheduleNotify()
  }

  /** Count what the replay is missing and mark it in the trace, so the session shows where the replay has a hole. */
  private replayLost(watch: WatchState, replay: ReplayState, payload: unknown): void {
    const lost = payload && typeof payload === 'object' ? payload as Record<string, unknown> : {}
    const events = typeof lost.events === 'number' && Number.isSafeInteger(lost.events) && lost.events > 0 ? lost.events : 1
    const tooLarge = lost.reason === 'too-large'
    const time = (value: unknown): number | undefined => typeof value === 'number' && Number.isFinite(value) ? value : undefined
    watch.replayDropped += events
    if (tooLarge) watch.replayTooLarge += events
    const from = time(lost.from)
    // `t`, when known, puts the record where the replay is missing events, not where the news arrived.
    this.writeRecord({
      kind: 'gap', reason: 'replay-dropped', cause: tooLarge ? 'too-large' : 'disconnected', events,
      from, to: time(lost.to), ...(from === undefined ? {} : { t: from }), tabId: replay.tabId, at: Date.now()
    })
  }

  /** Leave out the replay of pages outside the allowlist, and take it up again on the next allowlisted page. */
  private pauseReplay(replay: ReplayState, paused: boolean): void {
    if (Boolean(replay.paused) === paused) return
    replay.paused = paused
    this.writeRecord({ kind: paused ? 'browser-replay-paused' : 'browser-replay-resumed', tabId: replay.tabId, at: Date.now() })
  }

  private writeRecord(entry: Record<string, unknown>): void {
    const watch = this.watch
    if (!watch) return
    const tabId = typeof entry.tabId === 'number' ? entry.tabId : watch.tabId
    if (tabId !== null && typeof entry.url === 'string') watch.lastUrlByTab.set(tabId, entry.url)
    const url = typeof entry.url === 'string' ? entry.url : tabId === null ? undefined : watch.lastUrlByTab.get(tabId)
    // Records of the capture itself, not of a page: kept whatever page the tab is on.
    const control = ['browser-header', 'browser-watch-start', 'browser-watch-stop', 'browser-error', 'gap', 'resumed',
      'browser-replay-tab', 'browser-replay-paused', 'browser-replay-resumed'].includes(String(entry.kind))
    if (!control && !this.allowedUrl(url)) return
    const sanitized = this.redact(entry)
    const eventOffsetMs = typeof entry.t === 'number' && Number.isFinite(entry.t) &&
      typeof entry.mono === 'number' && Number.isFinite(entry.mono)
      ? entry.t - entry.mono
      : null
    if (watch.clockOffsetMs === null && typeof entry.mono === 'number') {
      watch.clockOffsetMs = eventOffsetMs ?? Date.now() - entry.mono
    }
    watch.stream.write(JSON.stringify({
      ...sanitized,
      tabId,
      receivedAt: Date.now(),
      clockOffsetMs: watch.clockOffsetMs,
      eventOffsetMs
    }) + '\n')
    if (!control && typeof entry.k === 'string') {
      watch.events++
      this.lastEventAt = Date.now()
      if (entry.k === 'chat-unrecognized' && typeof entry.site === 'string') watch.chatUnrecognized.add(entry.site)
      if (entry.k === 'chat' && (entry.role === 'user' || entry.role === 'assistant') && typeof sanitized.text === 'string') {
        watch.chat.push({
          t: typeof entry.t === 'number' ? entry.t : Date.now(),
          site: typeof entry.site === 'string' ? entry.site : 'chat',
          role: entry.role,
          text: sanitized.text,
          initial: entry.initial === true,
          revision: typeof entry.revision === 'number' ? entry.revision : 0,
          thread: JSON.stringify([tabId, entry.frameId ?? 0, entry.site]),
          conversation: typeof entry.conversation === 'string' ? entry.conversation : new URL(String(url)).pathname,
          index: typeof entry.index === 'number' ? entry.index : null,
          partial: entry.partial === true
        })
      }
    }
    this.scheduleNotify()
  }

  private redact(entry: Record<string, unknown>): Record<string, unknown> {
    let next = entry
    if (typeof next.text === 'string') next = { ...next, text: redactText(next.text) }
    if (typeof next.value === 'string') next = { ...next, value: redactText(next.value) }
    if (next.k === 'parts' && Array.isArray(next.parts)) {
      next = { ...next, parts: next.parts.map((part) => typeof part?.text === 'string' ? { ...part, text: redactText(part.text) } : part) }
    }
    if (next.k !== 'submit' && next.el && typeof next.el === 'object' && (next.el as Record<string, unknown>).secret === true) {
      return { ...next, value: '[redacted]' }
    }
    if (next.k === 'submit' && Array.isArray(next.fields)) {
      return {
        ...next,
        fields: next.fields.map((field) => field && typeof field === 'object' && (field as Record<string, unknown>).secret === true
          ? { ...(field as Record<string, unknown>), value: '[redacted]' }
          : field)
      }
    }
    return next
  }

  private allowedUrl(value: string | undefined): boolean {
    if (!value) return false
    try {
      const url = new URL(value)
      if (url.protocol !== 'https:' && url.protocol !== 'http:') return false
      const host = url.hostname.toLowerCase()
      return this.allowlist.some((domain) => host === domain || host.endsWith(`.${domain}`))
    } catch {
      return false
    }
  }

  async checkReady(): Promise<void> {
    if (!this.connected || !this.siteAccess) throw new Error('Connect Chrome and grant study site access, or disable browser capture.')
    const result = await this.call('clock_sync', { allowlist: this.allowlist }, 3000) as { page?: unknown }
    if (!result?.page) {
      // With StudyBrowser in a second profile, the connected one may not be the one with the study tab.
      throw new Error(joined(`Bring a ${this.allowlist.join(' or ')} tab to the front in Chrome, then start again. The calibration is kept.`,
        this.otherExtension()) as string)
    }
  }

  async recordUnavailable(ids: StudyIds, recordingsRoot: string, message: string): Promise<void> {
    const directory = join(recordingsRoot, ids.participant, ids.session, 'browser')
    await fs.mkdir(directory, { recursive: true, mode: 0o700 })
    const now = new Date().toISOString()
    await fs.writeFile(join(directory, 'session.json'), JSON.stringify({
      startedAt: now,
      endedAt: now,
      events: 0,
      replayEvents: 0,
      prompts: 0,
      responses: 0,
      watchId: null,
      error: message,
      replayError: null,
      allowlist: this.allowlist,
      extensionVersion: this.extensionVersion
    }, null, 2), { mode: 0o600 })
    this.error = message
    this.scheduleNotify()
  }

  async startWatch(ids: StudyIds, recordingsRoot: string, options: BrowserWatchOptions = {}): Promise<void> {
    if (this.watch) throw new Error('Browser capture is already running.')
    await this.waitConnected()
    if (this.outdated) throw new Error('StudyBrowser is old. Reload it in chrome://extensions, then start again.')
    if (!this.siteAccess) {
      throw new Error('Browser capture cannot start because study site access is not granted. Open the extension options and grant study site access.')
    }
    const clock = await this.alignClock()
    const directory = join(recordingsRoot, ids.participant, ids.session, 'browser')
    await fs.mkdir(directory, { recursive: true, mode: 0o700 })
    const file = join(directory, 'events.jsonl')
    const stream = createWriteStream(file, { flags: 'wx', mode: 0o600 })
    const watch: WatchState = {
      watchId: '',
      ids,
      instance: this.extensionInstance,
      boot: this.extensionBoot,
      directory,
      stream,
      events: 0,
      startedAt: new Date().toISOString(),
      tabId: null,
      lastUrlByTab: new Map(),
      seen: new Set(),
      clockOffsetMs: clock?.offsetMs ?? null,
      clockSync: clock,
      replay: null,
      replayEvents: 0,
      replayDropped: 0,
      replayTooLarge: 0,
      replayFile: null,
      replayError: null,
      error: null,
      chat: [],
      chatUnrecognized: new Set(),
      otherRefused: false,
      disconnectedAt: null,
      disconnects: 0,
      disconnectedMs: 0
    }
    stream.on('error', error => {
      watch.error = this.error = 'Browser file write failed: ' + messageOf(error)
      this.scheduleNotify()
    })
    this.watch = watch
    this.lastEventAt = null
    this.error = null
    this.writeRecord({
      kind: 'browser-header',
      startedAt: watch.startedAt,
      serverEpochMs: Date.now(),
      participant: ids.participant,
      session: ids.session,
      allowlist: this.allowlist,
      extensionVersion: this.extensionVersion,
      port: this.options.port,
      domReplay: options.domReplay === true,
      consent: options.consent === true,
      clockSync: clock
    })
    try {
      const result = await this.call('watch_start', { allowlist: this.allowlist }) as Record<string, unknown>
      const watchId = typeof result.watchId === 'string' ? result.watchId : ''
      if (!watchId) throw new Error('The browser extension did not return a watch ID.')
      if (typeof result.url !== 'string' || !this.allowedUrl(result.url)) throw new Error('Active Chrome tab is outside the allowlist.')
      watch.watchId = watchId
      watch.tabId = typeof result.tabId === 'number' ? result.tabId : null
      if (typeof result.url === 'string' && watch.tabId !== null) watch.lastUrlByTab.set(watch.tabId, result.url)
      this.writeRecord({ kind: 'browser-watch-start', watchId, tabId: watch.tabId, url: result.url })
      if (options.domReplay === true && watch.tabId !== null) {
        if (typeof result.url === 'string' && this.allowedUrl(result.url)) {
          await this.startReplay(watch)
        } else {
          watch.replayError = 'DOM replay starts only on an allowlisted page.'
          this.writeRecord({ kind: 'browser-error', message: watch.replayError })
        }
      }
      watch.readyAt = new Date().toISOString()
      this.scheduleNotify()
    } catch (error) {
      const message = messageOf(error)
      watch.error = message
      this.error = message
      this.writeRecord({ kind: 'browser-error', message })
      if (this.connected) await this.call('watch_stop', {}, 3_000).catch(() => undefined)
      await this.finishWatch(message)
      throw error
    }
  }

  private async startReplay(watch: WatchState): Promise<void> {
    if (watch.tabId === null || watch.replay) return
    const recordingId = `${watch.ids.participant}-${watch.ids.session}-${Date.now().toString(36)}`
    const file = join(watch.directory, 'rrweb.jsonl')
    const stream = createWriteStream(file, { flags: 'wx', mode: 0o600 })
    stream.on('error', error => {
      watch.replayError = this.error = 'DOM replay file write failed: ' + messageOf(error)
      this.scheduleNotify()
    })
    watch.replay = { recordingId, tabId: watch.tabId, stream, path: file, events: 0 }
    watch.replayFile = file
    try {
      await this.call('session_record_start', { tabId: watch.tabId, recordingId }, 20_000)
      this.writeRecord({ kind: 'browser-replay-start', recordingId, tabId: watch.tabId })
    } catch (error) {
      const message = messageOf(error)
      watch.replayError = message
      watch.replay = null
      watch.replayFile = null
      await new Promise<void>((resolve) => stream.end(() => resolve()))
      await fs.unlink(file).catch(() => undefined)
      this.writeRecord({ kind: 'browser-error', message: `DOM replay: ${message}` })
    }
  }

  async stopWatch(): Promise<void> {
    const watch = this.watch
    if (!watch) return
    watch.stopRequestedAt ??= new Date().toISOString()
    let error: string | null = null
    await this.stopReplay(watch)
    if (this.connected && watch.watchId) {
      try {
        await this.call('watch_stop', {})
      } catch (cause) {
        error = messageOf(cause)
        await this.call('watch_stop', {}, 3_000).catch(() => undefined)
      }
    }
    await this.finishWatch(error)
  }

  private async stopReplay(watch: WatchState): Promise<void> {
    const replay = watch.replay
    if (!replay || replay.stopping) return
    replay.stopping = true
    if (this.connected) {
      try {
        const result = await this.call('session_record_stop', {}, 15_000) as { complete?: boolean } | undefined
        if (result?.complete === false) watch.replayError = joined(watch.replayError, 'The last moments of the page replay may be missing.')
      } catch (error) {
        watch.replayError = joined(watch.replayError, messageOf(error))
      }
    }
    await new Promise<void>((resolve) => replay.stream.end(() => resolve()))
    watch.replayEvents = replay.events
    watch.replay = null
  }

  private async finishWatch(error: string | null): Promise<void> {
    const watch = this.watch
    if (!watch) return
    const endedAt = new Date().toISOString()
    this.watch = null
    try {
      watch.stream.write(JSON.stringify({
        kind: 'browser-watch-stop',
        endedAt,
        events: watch.events,
        error
      }) + '\n')
    } catch {
      // The stream may already be closed after a disk error.
    }
    await new Promise<void>((resolve) => watch.stream.end(() => resolve()))
    if (watch.replayEvents > 0 && watch.replayFile) {
      await this.writeReplayHtml(watch).catch((cause) => {
        watch.replayError = joined(watch.replayError, messageOf(cause))
      })
    }
    if (watch.chat.length) {
      await fs.writeFile(join(watch.directory, 'ai-transcript.md'), chatTranscript(watch), { mode: 0o600 })
        .catch((cause) => { watch.error ??= `Could not save the AI transcript: ${messageOf(cause)}` })
    }
    const { prompts, responses } = chatCounts(watch.chat)
    if (watch.disconnectedAt !== null) {
      watch.error ??= `Chrome disconnected at ${new Date(watch.disconnectedAt).toLocaleTimeString('en-GB')} and did not reconnect. Browser evidence stops there.`
    }
    if (!watch.events && !watch.error) watch.error = 'No browser events were received.'
    const summary = {
      startedAt: watch.startedAt,
      endedAt,
      events: watch.events,
      replayEvents: watch.replayEvents,
      replayDropped: watch.replayDropped,
      prompts,
      responses,
      chatWarning: chatWarning(watch.chatUnrecognized) ?? transcriptWarning(watch.chat),
      readyAt: watch.readyAt,
      stopRequestedAt: watch.stopRequestedAt,
      watchId: watch.watchId || null,
      clockOffsetMs: watch.clockOffsetMs,
      clockSync: watch.clockSync,
      error: error ?? watch.error,
      disconnects: watch.disconnects,
      disconnectedMs: watch.disconnectedMs,
      replayError: joined(watch.replayError, replayLoss(watch)),
      allowlist: this.allowlist,
      extensionVersion: this.extensionVersion
    }
    await fs.writeFile(join(watch.directory, 'session.json'), JSON.stringify(summary, null, 2), { mode: 0o600 })
      .catch((cause) => { this.error = `Could not save browser capture summary: ${messageOf(cause)}` })
    await fs.writeFile(join(watch.directory, 'recorder.json'), JSON.stringify(await this.manifest(watch), null, 2) + '\n', { mode: 0o600 })
      .catch((cause) => { this.error = `Could not describe the browser folder: ${messageOf(cause)}` })
    if (error) this.error = error
    this.scheduleNotify()
  }

  /** StudyBrowser's recorder.json. Its events keep their own format, so the manifest lists files, not events. */
  private async manifest(watch: WatchState): Promise<Record<string, unknown>> {
    const listed = this.allowlist.length > 4 ? `${this.allowlist.slice(0, 4).join(', ')} and ${this.allowlist.length - 4} more`
      : this.allowlist.join(', ')
    const sites = listed.length <= 100 ? listed : `${this.allowlist.length} sites`
    const captures = [
      `Clicks, scrolling, typing and page text on the allowed sites in Chrome (${sites}). Password fields and known secrets are masked.`,
      'Prompts and answers on recognised AI chat pages, as a readable transcript.'
    ]
    if (watch.replayFile) captures.push('A replay of the page, with form inputs masked.')
    // A long replay's later parts are linked from replay.html, not listed: a manifest lists at most 16 files.
    const parts = (await fs.readdir(watch.directory).catch(() => [] as string[])).filter((file) => /^replay-\d+\.html$/.test(file))
    const labels: Record<string, string> = {
      'ai-transcript.md': 'AI chat transcript',
      'replay.html': parts.length ? `Page replay (${parts.length + 1} parts)` : 'Page replay',
      'session.json': 'Capture summary'
    }
    const files: Record<string, string> = {}
    for (const [name, label] of Object.entries(labels)) {
      if ((await fs.stat(join(watch.directory, name)).catch(() => null))?.isFile()) files[name] = label
    }
    return {
      contract: 1, recorder: 'studybrowser', title: 'StudyBrowser',
      version: this.extensionVersion && this.extensionVersion.length <= 40 ? this.extensionVersion : 'unknown',
      captures, content: 'redacted', files
    }
  }

  /**
   * replay.html from rrweb.jsonl, written as it is read. One page's events must fit in one script, which V8 caps at
   * 536,870,888 characters, and its renderer needs about nine times their size (2.3 GB for 250 MB, measured), so an
   * hours-long replay is split: after `replayPartBytes`, the next full snapshot (rrweb's Meta event, taken at the
   * first activity 5 minutes after the last) starts a new page that replays on its own. replay.html is the first; replay-2.html and on
   * link to their neighbours.
   */
  private async writeReplayHtml(watch: WatchState): Promise<void> {
    if (!watch.replayFile) throw new Error('No DOM replay data was saved.')
    const [script, style] = await Promise.all([
      fs.readFile(join(this.options.extensionPath, 'vendor', 'rrweb-player.js'), 'utf8'),
      fs.readFile(join(this.options.extensionPath, 'vendor', 'rrweb-player.css'), 'utf8')
    ])
    const safeScript = script.replace(/<\/script/gi, '<\\/script')
    // The player's own purple becomes the blue of the apps.
    const safeStyle = style.replace(/<\/style/gi, '<\\/style').replaceAll('#4950f6', '#0071e3').replaceAll('#e0e1fe', '#d3e5fa')
    const title = escapeHtml(`Browser replay of ${watch.ids.participant}, ${watch.ids.session}`)
    const name = (part: number): string => part === 1 ? 'replay.html' : `replay-${part}.html`
    const limit = this.options.replayPartBytes ?? REPLAY_PART_BYTES
    const partials: string[] = []
    let out: WriteStream | null = null
    let failed: Promise<never> = new Promise<never>(() => undefined)
    const write = async (text: string): Promise<void> => {
      const stream = out as WriteStream
      if (!stream.write(text)) await Promise.race([new Promise((resolve) => stream.once('drain', resolve)), failed])
    }
    const open = async (part: number, at: unknown): Promise<void> => {
      const path = join(watch.directory, name(part)) + '.part'
      partials.push(path)
      const stream = createWriteStream(path, { mode: 0o600 })
      out = stream
      failed = new Promise<never>((_, reject) => stream.once('error', reject))
      failed.catch(() => undefined) // observed by the races in write and close; never an unhandled rejection
      const from = typeof at === 'number' && Number.isFinite(at) ? `, from ${new Date(at).toLocaleTimeString('en-GB')}` : ''
      await write(`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; frame-src 'self' data: blob:; connect-src 'none'">
<title>${title}${part > 1 ? `, part ${part}` : ''}</title>
<style>
${safeStyle}
html, body { margin: 0; background: #f5f5f7; color: #1d1d1f; font-family: -apple-system, BlinkMacSystemFont, 'Helvetica Neue', Arial, sans-serif; }
body { padding: 24px; }
.replay-head { max-width: 1200px; margin: 0 auto 16px; }
.replay-head h1 { margin: 0; font-size: 24px; font-weight: 600; letter-spacing: -0.01em; }
.replay-head p { margin: 6px 0 0; color: #6e6e73; font-size: 13px; }
.replay-head nav { display: flex; gap: 16px; margin-top: 8px; font-size: 13px; }
.replay-head nav:empty { display: none; }
.replay-head a { color: #0066cc; }
#app { max-width: 1200px; margin: 0 auto; }
.rr-player { border-radius: 12px; box-shadow: none; }
</style>
</head>
<body>
<div class="replay-head">
  <h1>${title}</h1>
  <p>${part > 1 ? `Part ${part}${from}. ` : ''}What was typed into fields is hidden.</p>
  <nav id="replay-parts">${part > 1 ? `<a href="${name(part - 1)}">← Part ${part - 1}</a>` : ''}</nav>
</div>
<div id="app"></div>
<script>${safeScript}</script>
<script>
const events = [\n`)
    }
    const close = async (next: number | null): Promise<void> => {
      await write(`];
const target = document.getElementById('app');
if (!events.length) {
  target.textContent = 'No page was recorded.';
} else {
  try {
    const Player = (window.rrwebPlayer && (window.rrwebPlayer.default || window.rrwebPlayer.Player)) || window.rrwebPlayer;
    new Player({
      target,
      props: {
        events,
        autoPlay: false,
        showController: true,
        speedOption: [1, 2, 4, 8],
        width: Math.max(480, Math.min(1200, window.innerWidth - 48)),
        height: Math.max(360, Math.min(760, window.innerHeight - 180))
      }
    });
  } catch (error) {
    target.textContent = 'The replay could not be opened: ' + (error && error.message ? error.message : String(error));
  }
}
</script>
${next ? `<script>document.getElementById('replay-parts').insertAdjacentHTML('beforeend', '<a href="${name(next)}">Part ${next} →</a>');</script>\n` : ''}</body>
</html>
`)
      const stream = out as WriteStream
      await Promise.race([new Promise<void>((resolve) => stream.end(resolve)), failed])
      out = null
    }
    let part = 0
    let partBytes = 0
    let partEvents = 0
    try {
      const lines = createInterface({ input: createReadStream(watch.replayFile, 'utf8'), crlfDelay: Infinity })
      for await (const line of lines) {
        if (!line.trim()) continue
        let event: unknown
        try {
          event = (JSON.parse(line) as Record<string, unknown>).event
        } catch {
          continue
        }
        if (!event || typeof event !== 'object') continue
        const fields = event as { type?: unknown, timestamp?: unknown }
        if (!part || (partBytes >= limit && fields.type === 4)) {
          if (part) await close(part + 1)
          part++
          partBytes = 0
          partEvents = 0
          await open(part, fields.timestamp)
        }
        const data = JSON.stringify(event).replace(/</g, '\\u003c').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')
        await write((partEvents++ ? ',\n' : '') + data)
        partBytes += data.length
      }
      if (part) await close(null)
    } catch (error) {
      ;(out as WriteStream | null)?.destroy()
      await Promise.all(partials.map((path) => fs.rm(path, { force: true })))
      throw error
    }
    if (!part) throw new Error('The DOM replay file contains no usable events.')
    for (const path of partials) await fs.rename(path, path.slice(0, -'.part'.length))
  }

  /** The open study's websites. A recording keeps those it began with. */
  setAllowlist(sites: string[]): void {
    if (this.watch || sites.join() === this.allowlist.join()) return
    this.allowlist = sites
    if (this.connected) this.socket?.send(JSON.stringify({ type: 'domains', domains: sites }))
  }

  async dispose(): Promise<void> {
    if (this.disposed) return
    this.disposed = true
    await this.stopWatch().catch(() => undefined)
    await this.recorders.stop()
    if (this.notifyTimer) clearTimeout(this.notifyTimer)
    if (this.otherExtensionTimer) clearTimeout(this.otherExtensionTimer)
    for (const peer of this.peers.values()) clearTimeout(peer.timer)
    this.recorders.closeAll()
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer)
      pending.reject(new Error('Browser capture stopped.'))
    }
    this.pending.clear()
    this.socket?.close(1001, 'StudyGaze closing')
    this.socket = null
    await new Promise<void>((resolve) => {
      if (!this.server) return resolve()
      this.server.close(() => resolve())
      setTimeout(resolve, 1_000)
    })
    this.server = null
  }

  snapshot(): BrowserCaptureStatus {
    return {
      connected: this.connected,
      watching: this.watch !== null,
      port: this.options.port,
      token: this.token,
      extensionPath: this.options.extensionPath,
      extensionVersion: this.extensionVersion,
      outdated: this.connected && this.outdated,
      siteAccess: this.siteAccess,
      watchId: this.watch?.watchId || null,
      events: this.watch?.events ?? 0,
      replay: this.watch?.replay !== null && this.watch?.replay !== undefined,
      replayEvents: this.watch?.replayEvents ?? 0,
      ...chatCounts(this.watch?.chat ?? []),
      chatWarning: chatWarning(this.watch?.chatUnrecognized),
      lastEventAt: this.lastEventAt,
      error: this.error ?? (this.watch && joined(this.watch.replayError, replayLoss(this.watch))) ?? this.otherExtension(),
      allowlist: this.allowlist,
      recorders: this.recorders.list()
    }
  }

  private get connected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  /** Sample the watched page's wall clock and performance origin over three local WebSocket
   *  round-trips, then map its monotonic event clock onto the app clock. The lowest-RTT sample is
   *  used; a failure leaves the watch on the per-event fallback rather than blocking capture. */
  private async alignClock(): Promise<ClockSync | null> {
    if (!this.connected) return null
    const samples: { rttMs: number; appMinusPage: number; pageMonoDelta: number }[] = []
    for (let index = 0; index < 3; index++) {
      const sentAt = Date.now()
      try {
        const result = await this.call('clock_sync', { allowlist: this.allowlist }, 750) as Record<string, unknown>
        const receivedAt = Date.now()
        const page = result.page as Record<string, unknown> | null | undefined
        const pageNow = Number(page?.now)
        const pageOrigin = Number(page?.origin)
        const pagePerf = Number(page?.perf)
        if (!page || !Number.isFinite(pageNow) || !Number.isFinite(pageOrigin) || !Number.isFinite(pagePerf)) continue
        samples.push({
          rttMs: receivedAt - sentAt,
          appMinusPage: (sentAt + receivedAt) / 2 - pageNow,
          pageMonoDelta: pageOrigin + pagePerf - pageNow
        })
      } catch {
        break
      }
    }
    if (!samples.length) return null
    const best = samples.reduce((left, right) => left.rttMs <= right.rttMs ? left : right)
    return {
      offsetMs: Math.round(best.appMinusPage - best.pageMonoDelta),
      rttMs: Math.round(best.rttMs),
      samples: samples.length,
      at: new Date().toISOString(),
      source: 'page'
    }
  }

  private async waitConnected(): Promise<void> {
    if (this.connected) return
    const deadline = Date.now() + CONNECT_WAIT_MS
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 100))
      if (this.connected) return
    }
    throw new Error('Browser extension is not connected. Load browser-extension in Chrome and paste the StudyGaze token in its options.')
  }

  private async call(method: string, params: Record<string, unknown>, timeoutMs = CALL_TIMEOUT_MS): Promise<unknown> {
    await this.waitConnected()
    const socket = this.socket
    if (!socket) throw new Error('Browser extension is not connected.')
    const id = randomBytes(8).toString('hex')
    return await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(`Browser extension did not answer ${method}.`))
      }, timeoutMs)
      this.pending.set(id, { resolve, reject, timer })
      try {
        socket.send(JSON.stringify({ id, method, params }))
      } catch (error) {
        clearTimeout(timer)
        this.pending.delete(id)
        reject(error instanceof Error ? error : new Error(String(error)))
      }
    })
  }

  private scheduleNotify(): void {
    if (this.notifyTimer || this.disposed) return
    this.notifyTimer = setTimeout(() => {
      this.notifyTimer = null
      this.options.onStatus(this.snapshot())
    }, 150)
  }
}
