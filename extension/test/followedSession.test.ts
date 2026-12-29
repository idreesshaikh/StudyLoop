import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import {
  anonymousPayload,
  followManifest,
  FollowSink,
  readFollowedSession,
  stillRecording,
} from '../src/core/followedSession';
import { Recorder } from '../src/core/recorder';

const START = 1_797_862_882_000;

/** A session folder as StudyTrace writes it while recording. */
function running(
  state: Record<string, unknown> = {},
  meta: Record<string, unknown> = {},
  plan?: Record<string, unknown>,
): string {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'studycode-follow-'));
  const root = path.join(base, 'P44', 'S01');
  fs.mkdirSync(root, { recursive: true });
  const session = {
    participant: 'P44',
    session: 'S01',
    start_unix_ms: START,
    startup_in_progress: false,
    vscode_enabled: true,
    pids: { recorder: 4242 },
    ...state,
  };
  fs.writeFileSync(path.join(root, 'session.json'), JSON.stringify(session));
  fs.writeFileSync(
    path.join(root, 'metadata.json'),
    JSON.stringify({
      participant: 'P44',
      session: 'S01',
      created_unix_ms: START,
      ...meta,
    }),
  );
  if (plan) {
    fs.writeFileSync(
      path.join(root, 'studygaze-study.json'),
      JSON.stringify(plan),
    );
  }
  return root;
}

const alive = (): boolean => true;

test('a running session gives its IDs, condition and task', () => {
  const root = running({}, {}, { condition: 'ai', taskId: 'T1' });
  assert.deepEqual(readFollowedSession(root, alive), {
    root,
    participant: 'P44',
    session: 'S01',
    startUnixMs: START,
    condition: 'ai',
    taskId: 'T1',
  });
});

test('StudyTrace alone writes no plan: condition and task stay empty', () => {
  const followed = readFollowedSession(running(), alive);
  assert.equal(followed.condition, '');
  assert.equal(followed.taskId, '');
});

test('sessions that are not running with VS Code events are refused', () => {
  const cases: [Record<string, unknown>, Record<string, unknown>, RegExp][] = [
    [{ vscode_enabled: false }, {}, /without VS Code events/],
    [{ startup_in_progress: true }, {}, /not running/],
    [{ end_flash_attempted: true }, {}, /not running/],
    [{}, { ended_unix_ms: START + 1 }, /not running/],
    [{}, { created_unix_ms: START + 1 }, /not running/],
    [{ participant: 'P044' }, {}, /not a session folder/],
    [{ pids: {} }, {}, /no recorder process/],
  ];
  for (const [state, meta, message] of cases) {
    assert.throws(
      () => readFollowedSession(running(state, meta), alive),
      message,
    );
  }
  assert.throws(
    () => readFollowedSession(running(), () => false),
    /has stopped/,
  );
});

test('a linked marker file is refused', () => {
  const root = running();
  const real = path.join(root, '..', 'elsewhere.json');
  fs.renameSync(path.join(root, 'session.json'), real);
  fs.symlinkSync(real, path.join(root, 'session.json'));
  assert.throws(() => readFollowedSession(root, alive), /not a session file/);
});

test('stillRecording ends with the recording, or a new one in the folder', () => {
  const root = running();
  assert.equal(stillRecording(root, START, alive), true);
  assert.equal(stillRecording(root, START - 1, alive), false);
  fs.rmSync(path.join(root, 'session.json'));
  assert.equal(stillRecording(root, START, alive), false);
});

test('paths become anonymous IDs, the same file the same ID', () => {
  const ids = new Map<string, string>();
  assert.deepEqual(anonymousPayload({ file: 'src/a.py', charsAdded: 3 }, ids), {
    file: 'doc-1',
    charsAdded: 3,
  });
  assert.deepEqual(
    anonymousPayload({ targetFile: 'src/b.py', fileKey: 'src/a.py' }, ids),
    { targetFile: 'doc-2', fileKey: 'doc-1' },
  );
});

test('the sink writes numbered StudyEvent rows without paths into vscode/', () => {
  const root = running({}, {}, { condition: 'ai', taskId: 'T1' });
  const followed = readFollowedSession(root, alive);
  const sink = new FollowSink(followed, alive);
  const recorder = new Recorder(sink, {
    sessionId: 'P44-S01',
    participantId: 'P44',
    condition: followed.condition,
    taskId: followed.taskId,
  });
  recorder.record('cursor', { line: 4, column: 2, file: 'src/a.py' });
  recorder.record('edit_burst', { file: 'src/a.py', charsAdded: 10 });
  sink.dispose();
  const rows = fs
    .readFileSync(path.join(root, 'vscode', 'events.jsonl'), 'utf8')
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line) as Record<string, unknown>);
  assert.deepEqual(
    rows.map((r) => [r.seq, r.type, r.source, r.sessionId, r.participantId]),
    [
      [0, 'cursor', 'studycode', 'P44-S01', 'P44'],
      [1, 'edit_burst', 'studycode', 'P44-S01', 'P44'],
    ],
  );
  assert.deepEqual(rows[1].payload, { file: 'doc-1', charsAdded: 10 });
  assert.equal(rows[0].v, 6);
  assert.equal(rows[0].condition, 'ai');
  assert.equal(rows[0].taskId, 'T1');
  assert.ok(!JSON.stringify(rows).includes('src/a.py'));
  const mode = fs.statSync(path.join(root, 'vscode', 'events.jsonl')).mode;
  assert.equal(mode & 0o777, 0o600);
});

test('the folder carries a recorder.json that follows the published schema', () => {
  const root = running();
  new FollowSink(
    readFollowedSession(root, alive),
    alive,
    Date.now,
    '1.0.0',
  ).dispose();
  const manifest = JSON.parse(
    fs.readFileSync(path.join(root, 'vscode', 'recorder.json'), 'utf8'),
  ) as Record<string, unknown>;
  assert.deepEqual(manifest, followManifest('1.0.0'));
  const schema = JSON.parse(
    fs.readFileSync(
      path.resolve(
        __dirname,
        '../../../protocol/src/protocol/schema/recorder.schema.json',
      ),
      'utf8',
    ),
  ) as {
    required: string[];
    properties: Record<
      string,
      {
        pattern?: string;
        enum?: string[];
        maxItems?: number;
        items?: { maxLength?: number };
      }
    >;
  };
  for (const key of schema.required) assert.ok(key in manifest, key);
  for (const key of Object.keys(manifest))
    assert.ok(key in schema.properties, key);
  const props = schema.properties;
  assert.match(
    String(manifest.recorder),
    new RegExp(props.recorder.pattern ?? ''),
  );
  assert.ok(props.content.enum?.includes(String(manifest.content)));
  const captures = manifest.captures as string[];
  assert.ok(captures.length <= (props.captures.maxItems ?? 0));
  for (const line of captures) {
    assert.ok(line.length <= (props.captures.items?.maxLength ?? 0), line);
  }
  assert.equal(followManifest('').version, 'not recorded');
});

test('a session is followed once: an existing trace is never overwritten', () => {
  const followed = readFollowedSession(running(), alive);
  new FollowSink(followed, alive).dispose();
  assert.throws(() => new FollowSink(followed, alive), /EEXIST/);
});

test('events after the recording stopped are dropped, not written', () => {
  const root = running();
  const followed = readFollowedSession(root, alive);
  let now = 0;
  const sink = new FollowSink(followed, alive, () => now);
  const recorder = new Recorder(sink, {
    sessionId: 'P44-S01',
    participantId: 'P44',
    condition: '',
  });
  recorder.record('heartbeat', { state: 'active' });
  fs.rmSync(path.join(root, 'session.json'));
  now = 100; // within 250 ms the last answer stands
  recorder.record('heartbeat', { state: 'idle' });
  now = 400;
  recorder.record('heartbeat', { state: 'active' });
  sink.dispose();
  const lines = fs
    .readFileSync(path.join(root, 'vscode', 'events.jsonl'), 'utf8')
    .trim()
    .split('\n');
  assert.equal(lines.length, 2);
  assert.equal(sink.dropped, 1);
});
