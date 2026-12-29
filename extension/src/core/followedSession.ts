import * as fs from 'node:fs';
import * as path from 'node:path';
import { EventSink, StudyEvent } from './types';

/**
 * Following a StudyGaze or StudyTrace recording.
 *
 * The recording's session folder (`recordings/P44/S01`) holds `session.json`
 * while it records and `metadata.json` from its start. StudyCode records
 * while `session.json` names this session with VS Code events on, its start
 * is over, its end has not begun and its recorder process is alive, and
 * writes the session's `vscode/events.jsonl`, which StudyTrace reads onto the
 * session's timeline. The file is StudyEvent v6, numbered from 0 without
 * gaps, with each file named only by an anonymous ID (`doc-1`).
 */

export interface FollowedSession {
  root: string;
  participant: string;
  session: string;
  startUnixMs: number;
  condition: string;
  taskId: string;
}

const MARKER_BYTES = 2_000_000;
const PARTICIPANT = /^P[0-9]{2,}$/;
const SESSION = /^S[0-9]{2,}$/;

function readJson(root: string, name: string): Record<string, unknown> {
  const file = path.join(root, name);
  const info = fs.lstatSync(file);
  if (!info.isFile() || info.size > MARKER_BYTES) {
    throw new Error(`${name} is not a session file`);
  }
  const value: unknown = JSON.parse(fs.readFileSync(file, 'utf8'));
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error(`${name} is not a session file`);
  }
  return value as Record<string, unknown>;
}

function processAlive(pid: number): boolean {
  try {
    process.kill(pid, 0); // existence check only
    return true;
  } catch (err) {
    return (err as NodeJS.ErrnoException).code === 'EPERM';
  }
}

/** The running session in `root`, or an error saying why it is not one. */
export function readFollowedSession(
  root: string,
  alive: (pid: number) => boolean = processAlive,
): FollowedSession {
  const state = readJson(root, 'session.json');
  const meta = readJson(root, 'metadata.json');
  const participant = state.participant;
  const session = state.session;
  const start = state.start_unix_ms;
  if (
    typeof participant !== 'string' ||
    typeof session !== 'string' ||
    !PARTICIPANT.test(participant) ||
    !SESSION.test(session) ||
    participant !== meta.participant ||
    session !== meta.session ||
    path.basename(root) !== session ||
    path.basename(path.dirname(root)) !== participant
  ) {
    throw new Error('This is not a session folder such as recordings/P44/S01.');
  }
  if (state.vscode_enabled !== true) {
    throw new Error('This recording was started without VS Code events.');
  }
  if (
    state.startup_in_progress !== false ||
    state.end_flash_attempted ||
    meta.ended_unix_ms ||
    meta.startup_failed ||
    typeof start !== 'number' ||
    !Number.isSafeInteger(start) ||
    meta.created_unix_ms !== start
  ) {
    throw new Error('This recording is not running.');
  }
  const pids = (state.pids ?? {}) as Record<string, unknown>;
  const pid = pids.recorder ?? pids.foreground ?? pids.screen;
  if (typeof pid !== 'number' || !Number.isSafeInteger(pid) || pid <= 1) {
    throw new Error('This recording has no recorder process.');
  }
  if (!alive(pid)) throw new Error('This recording has stopped.');
  let plan: Record<string, unknown> = {};
  try {
    plan = readJson(root, 'studygaze-study.json');
  } catch {
    // StudyTrace alone writes no plan: no condition or task.
  }
  return {
    root,
    participant,
    session,
    startUnixMs: start,
    condition: typeof plan.condition === 'string' ? plan.condition : '',
    taskId: typeof plan.taskId === 'string' ? plan.taskId : '',
  };
}

/** True while `root` is still the recording that started at `startUnixMs`. */
export function stillRecording(
  root: string,
  startUnixMs: number,
  alive: (pid: number) => boolean = processAlive,
): boolean {
  try {
    return readFollowedSession(root, alive).startUnixMs === startUnixMs;
  } catch {
    return false;
  }
}

/** Payload fields that hold a workspace-relative path. */
const PATH_FIELDS = new Set(['file', 'fileKey', 'targetFile']);

/** The payload with every path replaced by the file's anonymous ID. */
export function anonymousPayload(
  payload: Record<string, unknown>,
  ids: Map<string, string>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (PATH_FIELDS.has(key) && typeof value === 'string') {
      if (!ids.has(value)) ids.set(value, `doc-${ids.size + 1}`);
      out[key] = ids.get(value);
    } else {
      out[key] = value;
    }
  }
  return out;
}

/**
 * The folder's `recorder.json` (the recorder contract's manifest), from which
 * StudyTrace and StudyGaze name StudyCode in consent and methods text.
 */
export function followManifest(version: string): Record<string, unknown> {
  return {
    contract: 1,
    recorder: 'vscode',
    title: 'StudyCode',
    version: version || 'not recorded',
    captures: [
      'Which file is in front in VS Code, the cursor and the visible lines, with files numbered, not named.',
      'The size and time of each edit, paste and save, never the text.',
      'When an inline AI suggestion is accepted or dismissed, and its size, never its text.',
      'Whether the participant is active or idle in VS Code.',
    ],
    content: 'metadata-only',
    events: ['events.jsonl'],
  };
}

/** How often a write checks that the recording still runs. */
const RECHECK_MS = 250;

/**
 * Writes `vscode/events.jsonl` in the session folder. Creating the folder
 * fails when it exists, so one session is followed once and a trace is never
 * overwritten. Events written after the recording stopped are dropped.
 */
export class FollowSink implements EventSink {
  readonly file: string;
  private readonly fd: number;
  private readonly ids = new Map<string, string>();
  private checkedAt = 0;
  private running = true;
  private closed = false;
  dropped = 0;

  constructor(
    private readonly followed: FollowedSession,
    private readonly alive: (pid: number) => boolean = processAlive,
    private readonly now: () => number = Date.now,
    version = '',
  ) {
    const directory = path.join(followed.root, 'vscode');
    fs.mkdirSync(directory, { mode: 0o700 });
    fs.writeFileSync(
      path.join(directory, 'recorder.json'),
      JSON.stringify(followManifest(version), null, 2) + '\n',
      { flag: 'wx', mode: 0o600 },
    );
    this.file = path.join(directory, 'events.jsonl');
    this.fd = fs.openSync(this.file, 'wx', 0o600);
  }

  /** Whether the recording still runs, read at most every 250 ms. */
  recording(): boolean {
    const now = this.now();
    if (this.running && now - this.checkedAt >= RECHECK_MS) {
      this.checkedAt = now;
      this.running = stillRecording(
        this.followed.root,
        this.followed.startUnixMs,
        this.alive,
      );
    }
    return this.running && !this.closed;
  }

  write(event: StudyEvent): void {
    if (!this.recording()) {
      this.dropped++;
      return;
    }
    const row = {
      ...event,
      payload: anonymousPayload(event.payload, this.ids),
      source: 'studycode',
    };
    const data = Buffer.from(JSON.stringify(row) + '\n');
    if (fs.writeSync(this.fd, data) !== data.length) {
      throw new Error('Incomplete event write');
    }
  }

  async flush(): Promise<void> {
    if (!this.closed) fs.fsyncSync(this.fd);
  }

  dispose(): void {
    if (this.closed) return;
    this.closed = true;
    try {
      fs.fsyncSync(this.fd);
    } finally {
      fs.closeSync(this.fd);
    }
  }
}
