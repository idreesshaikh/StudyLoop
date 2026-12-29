// Recorders that cannot write files, such as browser extensions, join StudyGaze over the browser bridge's
// authenticated local socket. Each sends its recorder.json once and then Study Event bodies; StudyGaze fills in
// the session's identifiers and writes <session>/<recorder>/recorder.json and events.jsonl. It never runs their code.
import { createWriteStream, promises as fs, type WriteStream } from 'node:fs'
import { join } from 'node:path'
import { performance } from 'node:perf_hooks'
import { isDeepStrictEqual } from 'node:util'
import type { WebSocket } from 'ws'
import { contractErrors, readManifest, reservedName, SCHEMAS, STUDYTRACE_FOLDERS, type RecorderManifest } from '@shared/contract'
import type { ConnectedRecorder } from '@shared/study'

const MAX_BATCH = 1_000
const MAX_EVENT_BYTES = 100_000
const MAX_DEPTH = 32
// Keep this in step with StudyTrace's _WORD: a non-empty ASCII word of at most 40 characters.
const WORD = /^[A-Za-z0-9_.:-]{1,40}$/u
// Under metadata-only a payload may hold a few words, such as a state and a language, but never enough for text.
const MAX_WORDS = 16
const TS = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(?:Z|[+-](\d{2}):(\d{2}))$/
// A recorder's clock is this machine's; allow for events it queued just before the start and a little skew.
const CLOCK_SLACK_MS = 60_000

class Refused extends Error {}

/** "45 s", "3 min", "1 h 05 min". */
function duration(ms: number): string {
  const seconds = Math.round(ms / 1000)
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.round(seconds / 60)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')} min`
}

interface RecorderSession {
  root: string
  participant: string
  session: string
  condition: string
  taskId: string
}

interface Writer {
  stream: WriteStream
  sessionId: string
  started: number
  startedAt: number
  seq: number
  written: number
  rejected: number
  error: string | null
  /** Disconnections during the recording that the recorder came back from, and their total length. */
  gaps: number
  gapMs: number
  leftAt: number | null
}

interface Peer {
  socket: WebSocket
  manifest: RecorderManifest
  writer: Writer | null
  lastEventAt: number | null
}

function secrets(value: string): string {
  return value
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g, '[redacted private key]')
    .replace(/\b(?:sk|rk)-[A-Za-z0-9_-]{20,}\b/g, '[redacted secret]')
    .replace(/\b(?:gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b/g, '[redacted secret]')
}

/** The payload as the recorder's content policy allows it, or null when it breaks a metadata-only promise.
 * Keys are checked like values: a sentence used as a key is still text. Throws Refused for a payload nested too deep. */
export function policyPayload(value: unknown, content: RecorderManifest['content']): unknown {
  let words = 0
  const word = (text: string): string | null => {
    if (content !== 'metadata-only') return content === 'redacted' ? secrets(text) : text
    return WORD.test(text) && ++words <= MAX_WORDS ? text : null
  }
  const walk = (item: unknown, depth: number): unknown => {
    if (depth > MAX_DEPTH) throw new Refused(`An event payload nests deeper than ${MAX_DEPTH} levels.`)
    if (typeof item === 'string') return word(item)
    if (Array.isArray(item)) {
      const items = item.map((entry) => walk(entry, depth + 1))
      return items.includes(null) ? null : items
    }
    if (item && typeof item === 'object') {
      const entries = Object.entries(item)
      if (content === 'metadata-only' && entries.some(([key]) => !WORD.test(key))) return null
      const kept = entries.map(([key, entry]) => [content === 'redacted' ? secrets(key) : key, walk(entry, depth + 1)] as const)
      return kept.some(([, entry]) => entry === null) ? null : Object.fromEntries(kept)
    }
    return item
  }
  return walk(value, 0)
}

/** Whether ts is a real time: the schema's pattern would let 1999-02-31T99:99:99Z through. */
function realTime(ts: string): number | null {
  const parts = TS.exec(ts)
  if (!parts) return null
  const [year, month, day, hour, minute, second, offsetHour, offsetMinute] = parts.slice(1).map((part) => Number(part ?? 0))
  const date = new Date(Date.UTC(year, month - 1, day, hour, minute, second))
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day ||
    hour > 23 || minute > 59 || second > 59 || offsetHour > 23 || offsetMinute > 59) return null
  return Date.parse(ts)
}

export class RecorderHost {
  private peers = new Map<WebSocket, Peer>()
  /** Recorders that disconnected during the recording, by name: their writer waits for them to come back. */
  private away = new Map<string, Omit<Peer, 'socket'> & { writer: Writer }>()
  private current: RecorderSession | null = null
  private problems: string[] = []

  constructor(private readonly notify: () => void) {}

  has(socket: WebSocket): boolean {
    return this.peers.has(socket)
  }

  /** A socket that has passed the handshake and introduced itself with a recorder.json. */
  join(socket: WebSocket, raw: unknown): void {
    const read = readManifest(raw)
    const refuse = (reason: string): void => {
      socket.send(JSON.stringify({ type: 'error', message: reason }))
      socket.close(4003, reason.slice(0, 120))
    }
    if ('problem' in read) return refuse(read.problem)
    const { manifest } = read
    if (reservedName(manifest.recorder) || (STUDYTRACE_FOLDERS as readonly string[]).includes(manifest.recorder)) {
      return refuse(`${manifest.recorder} is a name StudyGaze or StudyTrace uses`)
    }
    if ([...this.peers.values()].some((peer) => peer.manifest.recorder === manifest.recorder)) {
      return refuse(`${manifest.recorder} is already connected`)
    }
    // A socket recorder cannot write other files, so only its events file is listed.
    const listed = { ...manifest, events: ['events.jsonl'], files: undefined }
    // A recorder that comes back during the recording (a restarted extension worker, a dropped connection)
    // goes on writing the same file: an hours-long session must not lose it for good to one blip.
    const away = this.current ? this.away.get(manifest.recorder) : undefined
    if (away && !isDeepStrictEqual(away.manifest, listed)) {
      return refuse(`${manifest.recorder} changed its recorder.json during the recording. Reconnect it with the one it started with.`)
    }
    if (away) {
      this.away.delete(manifest.recorder)
      away.writer.gaps++
      away.writer.gapMs += Date.now() - (away.writer.leftAt ?? Date.now())
      away.writer.leftAt = null
    }
    this.peers.set(socket, { socket, manifest: listed, writer: away?.writer ?? null, lastEventAt: away?.lastEventAt ?? null })
    socket.send(JSON.stringify({ type: 'joined', recorder: manifest.recorder }))
    this.announce(socket)
    this.notify()
  }

  receive(socket: WebSocket, message: Record<string, unknown>): void {
    const peer = this.peers.get(socket)
    if (!peer) return
    if (message.type === 'ping') {
      socket.send(JSON.stringify({ type: 'pong' }))
      return
    }
    if (message.type !== 'events') return
    const sent: unknown[] = Array.isArray(message.events) ? message.events : []
    const batch = sent.slice(0, MAX_BATCH)
    const writer = peer.writer
    if (!writer) {
      socket.send(JSON.stringify({ type: 'rejected', count: sent.length, reason: 'No session is recording with this recorder.' }))
      return
    }
    // Never cut a batch silently: what is over the limit is rejected, counted and reported.
    let rejected = sent.length - batch.length
    let reason = rejected ? `Send at most ${MAX_BATCH.toLocaleString('en')} events per message.` : ''
    for (const body of batch) {
      let event: Record<string, unknown> | string
      try {
        event = this.event(peer, writer, body)
      } catch (error) {
        event = error instanceof Refused ? error.message : 'An event could not be read.'
      }
      if (typeof event === 'string') {
        rejected++
        reason ||= event
        continue
      }
      writer.stream.write(JSON.stringify(event) + '\n')
      writer.seq++
      writer.written++
      peer.lastEventAt = Date.now()
    }
    writer.rejected += rejected
    if (rejected) socket.send(JSON.stringify({ type: 'rejected', count: rejected, reason }))
    this.notify()
  }

  private event(peer: Peer, writer: Writer, body: unknown): Record<string, unknown> | string {
    if (!body || typeof body !== 'object' || Array.isArray(body)) return 'Each event must be an object.'
    const input = body as Record<string, unknown>
    const payload = policyPayload(input.payload ?? {}, peer.manifest.content)
    if (payload === null) return `A metadata-only recorder sent text. Send counts, flags and up to ${MAX_WORDS} single words.`
    const ts = typeof input.ts === 'string' ? input.ts : new Date().toISOString()
    // StudyTrace leaves out events from outside the session; say so now rather than lose them later without a word.
    const at = realTime(ts)
    if (at === null) return 'An event time is not a real date and time.'
    if (at < writer.startedAt - CLOCK_SLACK_MS || at > Date.now() + CLOCK_SLACK_MS) return 'An event time is outside the session.'
    const mono = typeof input.mono === 'number' ? input.mono : Math.round(performance.now() - writer.started)
    const session = this.current as RecorderSession
    const event: Record<string, unknown> = {
      v: 6, ts, mono, sessionId: writer.sessionId, participantId: session.participant, condition: session.condition,
      ...(session.taskId ? { taskId: session.taskId } : {}),
      seq: writer.seq, type: input.type, payload, source: peer.manifest.recorder
    }
    const problems = contractErrors(event, SCHEMAS['study-event'], 'event')
    if (problems.length) return problems[0]
    if (Buffer.byteLength(JSON.stringify(event)) > MAX_EVENT_BYTES) return 'An event is larger than 100 kB.'
    return event
  }

  leave(socket: WebSocket): void {
    const peer = this.peers.get(socket)
    if (!peer) return
    this.peers.delete(socket)
    if (peer.writer) {
      peer.writer.leftAt = Date.now()
      this.away.set(peer.manifest.recorder, { manifest: peer.manifest, writer: peer.writer, lastEventAt: peer.lastEventAt })
    }
    this.notify()
  }

  /** Start the recorders the researcher ticked. A recorder that is not connected is a problem, not a silent gap. */
  async start(session: RecorderSession, names: string[]): Promise<string[]> {
    await this.stop()
    this.current = session
    this.problems = []
    const missing = names.filter((name) => ![...this.peers.values()].some((peer) => peer.manifest.recorder === name))
    for (const peer of this.peers.values()) {
      if (!names.includes(peer.manifest.recorder)) continue
      const directory = join(session.root, session.participant, session.session, peer.manifest.recorder)
      try {
        await fs.mkdir(directory, { mode: 0o700 })
        await fs.writeFile(join(directory, 'recorder.json'), JSON.stringify(peer.manifest, null, 2) + '\n', { mode: 0o600, flag: 'wx' })
        const stream = createWriteStream(join(directory, 'events.jsonl'), { flags: 'wx', mode: 0o600 })
        const writer: Writer = {
          stream, sessionId: `${session.participant}-${session.session}`, started: performance.now(), startedAt: Date.now(),
          seq: 0, written: 0, rejected: 0, error: null, gaps: 0, gapMs: 0, leftAt: null
        }
        stream.on('error', (error) => {
          writer.error = `${peer.manifest.title}: the events file could not be written (${error.message}).`
          this.notify()
        })
        peer.writer = writer
        this.announce(peer.socket)
      } catch (error) {
        this.problems.push(`${peer.manifest.title} could not start: ${error instanceof Error ? error.message : String(error)}`)
      }
    }
    this.problems.push(...missing.map((name) => `${name} is not connected, so it did not record.`))
    this.notify()
    return [...this.problems]
  }

  /** Stop every recording recorder; returns what went wrong during the session. */
  async stop(): Promise<string[]> {
    if (!this.current) return []
    const problems = [...this.problems]
    const finish = async (peer: Omit<Peer, 'socket'>, writer: Writer): Promise<void> => {
      await new Promise<void>((resolve) => writer.stream.end(() => resolve()))
      const { title } = peer.manifest
      if (writer.leftAt !== null) {
        problems.push(`${title} disconnected at ${new Date(writer.leftAt).toLocaleTimeString('en-GB')} and did not come back. Its events stop there.`)
      }
      if (writer.gaps) {
        problems.push(`${title} was disconnected ${writer.gaps === 1 ? 'once' : `${writer.gaps} times`} for ${duration(writer.gapMs)} in all. Its events have gaps there.`)
      }
      problems.push(...this.writerProblems(peer, writer))
      if (!writer.written) problems.push(`${title} sent no events.`)
    }
    for (const peer of this.peers.values()) {
      const writer = peer.writer
      if (!writer) continue
      peer.writer = null
      await finish(peer, writer)
      this.announce(peer.socket, false)
    }
    for (const away of this.away.values()) await finish(away, away.writer)
    this.away.clear()
    this.current = null
    this.problems = []
    this.notify()
    return problems
  }

  private writerProblems(peer: Omit<Peer, 'socket'>, writer: Writer): string[] {
    const { title } = peer.manifest
    const left = writer.rejected === 1 ? '1 event did not follow the contract and was'
      : `${writer.rejected.toLocaleString('en')} events did not follow the contract and were`
    return [...(writer.error ? [writer.error] : []), ...(writer.rejected ? [`${title}: ${left} left out.`] : [])]
  }

  get recording(): boolean {
    return this.current !== null
  }

  private announce(socket: WebSocket, recording = this.peers.get(socket)?.writer !== null && this.current !== null): void {
    const session = this.current
    socket.send(JSON.stringify(recording && session ? {
      type: 'session', recording: true, participantId: session.participant,
      sessionId: `${session.participant}-${session.session}`, condition: session.condition, taskId: session.taskId
    } : { type: 'session', recording: false }))
  }

  list(): ConnectedRecorder[] {
    return [...this.peers.values(), ...this.away.values()].map((peer) => ({
      recorder: peer.manifest.recorder,
      title: peer.manifest.title,
      version: peer.manifest.version,
      captures: peer.manifest.captures,
      content: peer.manifest.content,
      recording: peer.writer !== null,
      events: peer.writer?.written ?? 0,
      lastEventAt: peer.lastEventAt,
      ...(peer.writer?.leftAt != null ? { away: true } : {})
    }))
  }

  closeAll(): void {
    for (const socket of this.peers.keys()) socket.close(1001, 'StudyGaze closing')
  }
}
