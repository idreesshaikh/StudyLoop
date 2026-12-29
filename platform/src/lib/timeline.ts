/* One session's events: lanes by source, one clock (elapsed time since the
 * session started), and the words for event types and capture checks. */
import { dateTimeLabel } from "./dates";
import { extent } from "./extent";
import { captureTokenLabel, eventTypeLabel } from "./uiText";

/** One event row from the middleware (GET /sessions/{id}/events). */
export interface EventRow {
  v: number;
  ts: string;
  /** Milliseconds since the session started, on a clock that never jumps.
   * Missing when the recorder has none. */
  mono?: number | null;
  sessionId: string;
  source: string;
  participantId: string;
  condition: string;
  seq: number;
  type: string;
  payload: Record<string, unknown>;
  flags: string[];
}

/** One lane of the timeline: what a source recorded, or every sign of AI use. */
export interface Lane {
  /** Human-readable label for this lane (e.g. "VS Code"). */
  label: string;
  /** The source identifier (e.g. "studycode"), or `AI_USE`. */
  source: string;
  /** Events belonging to this lane, in the order the source recorded them. */
  events: EventRow[];
  /** Number of flagged events in this lane. */
  flagged: number;
}

/** The lane of AI use, whichever source recorded it. */
export const AI_USE = "ai-use";

/** What only an AI does: an agent's message or tool use, and a suggestion the participant accepted. */
const isAiUse = (ev: EventRow) =>
  ev.type === "agent_turn" || ev.type === "tool_call" || (ev.type === "ai_suggestion" && ev.payload.action === "accepted");

/** Parse an ISO-8601 timestamp to epoch ms, or 0 if invalid. */
function parseTs(ts: string): number {
  const d = new Date(ts);
  return Number.isFinite(d.getTime()) ? d.getTime() : 0;
}

/** What each source is called, in the order of the lanes. */
const LANE_LABELS: Record<string, string> = {
  studycode: "VS Code",
  // Rows written before the stream was renamed. New events are normalised at
  // ingest, but a database that predates the rename still holds the old value.
  "cognitive-overlay": "StudyCode",
  "studytrace-ide": "JetBrains IDE",
  "agent-capture": "Coding agents",
  "studytrace-agent": "Coding agents",
  "studytrace-agent-transcript": "Agent transcripts",
  "agent-derived": "Agent summary",
  "workspace-snapshot": "Code snapshots",
  "task-harness": "Test runs",
  metrics: "Code metrics",
  "studytrace-questionnaires": "Questionnaires",
  activitywatch: "ActivityWatch",
};
const LANE_ORDER = Object.keys(LANE_LABELS);

/** What happened, in words; a test run says how it went. */
export function eventLabel(ev: EventRow): string {
  const { passed, total, failed } = ev.payload;
  if (ev.type !== "task_outcome" || typeof passed !== "boolean" || !total) return eventTypeLabel(ev.type);
  return passed ? "Test run, all passed" : typeof failed === "number" ? `Test run, ${failed} of ${Number(total)} failed` : "Test run, not all passed";
}

/** Any other recorder's name is spelled out; its id is never shown as it is. */
export const laneLabel = (source: string) => (source === AI_USE ? "AI use" : LANE_LABELS[source] ?? captureTokenLabel(source));

/** Other recorders come after the ones named here, and AI use is last, as in StudyGaze. */
function laneRank(source: string): number {
  const place = LANE_ORDER.indexOf(source);
  return source === AI_USE ? LANE_ORDER.length + 1 : place < 0 ? LANE_ORDER.length : place;
}

/** `seq` counts each source's events in a session without gaps, so it is
 * the order the source recorded them in, whatever its clock said. */
const bySeq = (a: EventRow, b: EventRow) => a.seq - b.seq || parseTs(a.ts) - parseTs(b.ts);

/** What records an AI's messages, tool uses or suggestions. Where one of them ran, no AI use is an answer and has its lane. */
const SEES_AI = ["studycode", "agent-capture", "studytrace-agent", "studytrace-agent-transcript"];

/** One lane per source and one for AI use, known sources first. Deterministic: same input, same output. */
export function assembleLanes(events: EventRow[]): Lane[] {
  const grouped = new Map<string, EventRow[]>();
  for (const ev of events) {
    const key = isAiUse(ev) ? AI_USE : ev.source;
    const list = grouped.get(key);
    if (list) list.push(ev);
    else grouped.set(key, [ev]);
  }
  if (!grouped.has(AI_USE) && SEES_AI.some((source) => grouped.has(source))) grouped.set(AI_USE, []);
  return [...grouped]
    .map(([source, list]) => ({
      label: laneLabel(source),
      source,
      events: list.sort(bySeq),
      flagged: list.filter((ev) => ev.flags.length > 0).length,
    }))
    .sort((a, b) => laneRank(a.source) - laneRank(b.source) || a.source.localeCompare(b.source));
}

const hasMono = (ev: EventRow) => typeof ev.mono === "number" && Number.isFinite(ev.mono);

/** A clock change shows as a jump between a source's own wall clock and its
 * steady clock (or, without one, as time running backwards between events
 * recorded in order). A minute absorbs ordinary drift. */
const CLOCK_JUMP_MS = 60_000;

export interface SessionClock {
  /** Every event carries `mono`, so times come from the steady clock. */
  steady: boolean;
  /** When the session started, on the computer's clock (epoch ms). */
  start: number;
  /** Milliseconds from the start of the session to the last event. */
  span: number;
  /** The computer's clock was changed during the session. */
  clockChanged: boolean;
  /** Milliseconds VS Code was closed before the session was resumed. */
  closed: number;
  /** Milliseconds nothing accounts for, such as a computer that slept. */
  unexplained: number;
  /** Milliseconds from the start of the session to this event. */
  elapsed: (ev: EventRow) => number;
}

/** Whether the session was resumed after VS Code closed, at or right after
 * event `i`. A break the participant took does not stop the steady clock. */
function reopened(ordered: EventRow[], i: number): boolean {
  const from = parseTs(ordered[i].ts);
  for (let j = i; j < ordered.length && parseTs(ordered[j].ts) - from < CLOCK_JUMP_MS; j++)
    if (ordered[j].type === "session_resumed" && ordered[j].payload.cause !== "manual") return true;
  return false;
}

/** The session's one clock. With `mono` on every event it is the steady
 * clock; otherwise wall time since the first event, or since the session began where that is known. */
export function sessionClock(events: EventRow[], began?: { at: string | null; minutes: number | null }): SessionClock {
  const steady = events.length > 0 && events.every(hasMono);
  let clockChanged = false;
  let closed = 0;
  let unexplained = 0;
  const bySource = new Map<string, EventRow[]>();
  for (const ev of events) {
    const list = bySource.get(ev.source);
    if (list) list.push(ev);
    else bySource.set(ev.source, [ev]);
  }
  for (const list of bySource.values()) {
    const ordered = [...list].sort(bySeq);
    if (steady) {
      // ts and mono come from the same computer within one source. The steady
      // clock stops while VS Code is closed or the computer sleeps, so a jump
      // forward is time away; anything else is a clock that was changed.
      let shut = 0;
      let away = 0;
      const offsets = ordered.map((ev, i) => {
        const offset = (e: EventRow) => parseTs(e.ts) - (e.mono as number);
        const jump = i ? offset(ev) - offset(ordered[i - 1]) : 0;
        if (jump > CLOCK_JUMP_MS) {
          if (reopened(ordered, i)) shut += jump;
          else away += jump;
        }
        return offset(ev) - shut - away;
      });
      closed = Math.max(closed, shut);
      unexplained = Math.max(unexplained, away);
      const range = extent(offsets);
      if (range && range[1] - range[0] > CLOCK_JUMP_MS) clockChanged = true;
    } else {
      for (let i = 1; i < ordered.length; i++)
        if (parseTs(ordered[i - 1].ts) - parseTs(ordered[i].ts) > CLOCK_JUMP_MS) clockChanged = true;
    }
  }
  if (steady) {
    const first = events.reduce((a, b) => ((b.mono as number) < (a.mono as number) ? b : a));
    const elapsed = (ev: EventRow) => ev.mono as number;
    const span = extent(events.map(elapsed))?.[1] ?? 0;
    return { steady, start: parseTs(first.ts) - (first.mono as number), span, clockChanged, closed, unexplained, elapsed };
  }
  const start = began?.at ? parseTs(began.at) : NaN;
  const known = Number.isFinite(start) ? [start, start + (began?.minutes ?? 0) * 60_000] : [];
  const [low, high] = extent([...events.map((ev) => parseTs(ev.ts)), ...known]) ?? [0, 0];
  return { steady, start: low, span: high - low, clockChanged, closed, unexplained, elapsed: (ev) => parseTs(ev.ts) - low };
}

/** Events in the order they happened: by elapsed time, then lane, then the
 * source's own order. Chart and table use the same order. */
export function compareEvents(clock: SessionClock): (a: EventRow, b: EventRow) => number {
  return (a, b) =>
    clock.elapsed(a) - clock.elapsed(b) ||
    laneRank(a.source) - laneRank(b.source) ||
    a.source.localeCompare(b.source) ||
    a.seq - b.seq;
}

/** Elapsed time as "2:38" or "1:02:05". `sign` adds the leading "+". */
export function elapsedLabel(ms: number, sign = true): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  const text = h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
  return sign ? `+${text}` : text;
}

/** A duration in words for a screen reader: "24 minutes", "1 hour 5 minutes". */
export function durationWords(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  if (minutes < 1) {
    const seconds = Math.max(1, Math.round(ms / 1000));
    return `${seconds} ${seconds === 1 ? "second" : "seconds"}`;
  }
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  const part = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"}`;
  return h ? [part(h, "hour"), m ? part(m, "minute") : ""].filter(Boolean).join(" ") : part(m, "minute");
}

/** The local date and time a session started: "7 Oct 2026 at 14:30". */
export function startedLabel(epochMs: number): string {
  return dateTimeLabel(new Date(epochMs));
}

const CHECKS: Record<string, { label: string; advice: string }> = {
  "task-mismatch": {
    label: "Different task",
    advice: "Check which task the participant worked on before including this session.",
  },
  "credential-mismatch": {
    label: "Another participant’s link",
    advice: "Check who took part before including this session.",
  },
  unauthenticated: {
    label: "No valid link",
    advice: "Check where these events came from before including this session.",
  },
};

/** A capture check in a few words, for a list or a table cell. */
export function checkLabel(flag: string): string {
  return CHECKS[flag]?.label ?? eventTypeLabel(flag);
}

/** What to do about it. */
export function checkAdvice(flag: string): string {
  return CHECKS[flag]?.advice ?? "Review these events before including this session.";
}
