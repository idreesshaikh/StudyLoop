/* What a recorded session asks of the researcher: what went wrong with the
 * recording, and what it shows of AI use where AI wasn't allowed. Nothing
 * recorded is never proof that nobody used AI, and nothing here says so.
 * Pure, no React. */
import type { AuditResult, CaptureGap, SessionDecision } from "./plannerApi";
import type { SessionStatus, StudyStatusDoc } from "./studyApi";
import { laneLabel } from "./timeline";
import { inWords, measureLabel, upperFirst } from "./uiText.ts";

type Assessment = AuditResult["sessions"][number];

export const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Beyond this without data, a session with no end has probably stopped. */
const RUNNING_MS = 5 * 60_000;

/** Signals that say nothing for certain, each as one and several. */
const AMBIGUOUS: Record<string, [string, string]> = {
  inline_completion_query: ["suggestion request", "suggestion requests"],
  dismissed_inline_suggestion: ["dismissed suggestion", "dismissed suggestions"],
  possible_bulk_edit: ["possible bulk edit", "possible bulk edits"],
};

/** The settings an incomplete review names, as Run calls them. */
const SETTINGS: Record<string, string> = {
  aiLifecycle: "Inline suggestions",
  editBursts: "Edit sizes",
  clipboard: "Pastes",
};

/** Whether data for a session that hasn't ended is still arriving. */
export const isRunning = (session: SessionStatus, status: StudyStatusDoc | null) =>
  !session.ended &&
  Boolean(session.lastReceivedAt && status) &&
  Date.parse(status!.generatedAt) - Date.parse(session.lastReceivedAt!) < RUNNING_MS;

/** The recorders this study needs that sent nothing for this session. */
function missingSources(s: SessionStatus, status: StudyStatusDoc | null): string[] {
  // StudyGaze keeps its own session beside StudyCode’s, so nothing of StudyCode’s is missing from it.
  if (!status || s.recorder) return [];
  return status.requiredProducers
    .filter((id) => (s.sourceCounts?.[status.producers[id]?.source ?? id] ?? 0) === 0)
    .map((id) => laneLabel(status.producers[id]?.source ?? id));
}

const over = (value: number | null | undefined, limit: number | null | undefined) => value != null && limit != null && value > limit;

/** Problems in one line. Some have commas in them. */
export const inOneLine = (problems: string[]) => upperFirst(problems.join("; "));

/** What is wrong with the recording itself, in a few plain words each. */
export function recordingProblems(s: SessionStatus, status: StudyStatusDoc | null): string[] {
  const problems: string[] = [];
  if (s.flaggedEvents > 0 || s.flagKinds.length > 0) {
    const n = Math.max(s.flaggedEvents, 1);
    const kind = s.flagKinds.length === 1 ? s.flagKinds[0] : "";
    problems.push(
      kind === "task-mismatch" ? `${count(n, "event")} from another task`
      : kind === "credential-mismatch" ? `${count(n, "event")} from another participant’s link`
      : kind === "unauthenticated" ? `${count(n, "event")} without a valid link`
      : `${count(n, "event")} to check`,
    );
  }
  if (s.missingEvents > 0) problems.push(`${count(s.missingEvents, "event")} missing`);
  if (!s.ended && !isRunning(s, status)) problems.push("no end recorded");
  for (const source of missingSources(s, status)) problems.push(`no data from ${source}`);
  const { gazeLossPct: loss, maxDataLossPct, validationAccuracyDeg: off, maxAccuracyDeg } = s.recorded ?? {};
  if (over(loss, maxDataLossPct)) problems.push(`${loss!.toFixed(1)}% of gaze lost, over the ${maxDataLossPct}% limit`);
  if (over(off, maxAccuracyDeg)) problems.push(`gaze ${off!.toFixed(2)}° off, over the ${maxAccuracyDeg}° limit`);
  if (s.withoutValue?.length) problems.push(`nothing recorded for ${inWords(s.withoutValue.map(measureLabel))}`);
  if (s.checksMissed) problems.push(`${count(s.checksMissed, "attention check")} missed`);
  const lasted = s.recorded?.durationMinutes;
  if (lasted != null && s.taskMinutes && lasted < s.taskMinutes / 4) problems.push(`${Math.round(lasted)} of ${s.taskMinutes} planned minutes`);
  return problems;
}

/** What the check for AI use says in a few words, and whether that is worth a look. */
function assessmentWords(assessment: Assessment, running: boolean): { words: string; look: boolean } {
  if (assessment.status === "evidence-of-ai-use") return { words: "AI-use signal recorded", look: true };
  if (assessment.status === "no-evidence") return { words: "No AI-use signal recorded", look: false };
  const has = (code: CaptureGap["code"]) => assessment.captureGaps?.some((gap) => gap.code === code);
  /* By its most telling cause: data that went missing first, then a session not over yet, then a setting that was off. */
  if (has("events-missing") || has("no-editor-data")) return { words: "Recording incomplete", look: true };
  if (has("not-ended")) return running ? { words: "Still running", look: false } : { words: "No end recorded", look: true };
  if (has("capture-off")) return { words: "Some capture was off", look: true };
  return { words: "Recording incomplete", look: true };
}

/** Why a session can't be checked in full, one sentence per cause. */
function gapText(gap: CaptureGap, running: boolean): string {
  switch (gap.code) {
    case "not-ended":
      return running
        ? "This session is still running. Look again once it has ended."
        : "This session has no recorded end. The participant may be on a break, VS Code may have been closed, or its last events never arrived.";
    case "events-missing":
      return gap.events
        ? `${gap.events.toLocaleString()} ${gap.events === 1 ? "event" : "events"} never arrived, so signals may be missing too.`
        : "The start of this session never arrived.";
    case "capture-off": {
      const off = gap.settings ?? [];
      const names = off.length === Object.keys(SETTINGS).length ? ["Editing activity"] : off.map((s) => SETTINGS[s] ?? s);
      return `Switched off for this link: ${inWords(names)}. The check for AI use can’t cover ${names.length === 1 ? "it" : "them"}.`;
    }
    case "no-editor-data":
      return "Nothing arrived from VS Code for this session.";
    default:
      return "This session didn’t report which capture settings were on.";
  }
}

/** A server reason in plain words. Unknown ones are shown as written. */
function reasonText(reason: string, counts: Assessment["counts"]): string {
  const accepted = /^Captured (\d+) accepted inline suggestion\(s\)\./.exec(reason);
  if (accepted)
    return `${accepted[1]} accepted inline ${accepted[1] === "1" ? "suggestion was" : "suggestions were"} recorded. This shows the suggestion feature was used, not how much of the work used AI.`;
  const agent = /^Captured (\d+) (agent_turn|tool_call) event\(s\)\.$/.exec(reason);
  if (agent) return `${agent[1]} ${agent[2] === "agent_turn" ? "agent messages" : "agent tool uses"} recorded.`;
  if (/^Paste signals are present/.test(reason)) {
    const pastes = counts.clipboard_paste ?? counts.paste_edit ?? 1;
    return `${count(pastes, "paste was", "pastes were")} recorded. A paste does not show where the text came from.`;
  }
  if (/^No captured AI signals/.test(reason)) return "No AI use was recorded. That does not show the participant worked without AI.";
  return reason;
}

/** The audit's own sentence for every kind of gap at once; `gapText` tells them apart. */
const isGapReason = (reason: string) => /^Capture coverage or complete session/.test(reason);

export interface SessionReview {
  /** What is worth a look, in one line; empty when nothing is. */
  look: string;
  /** The line under the session's name when nothing needs a look; empty when there is nothing to say. */
  quiet: string;
  /** The same in full sentences. */
  reasons: string[];
  /** Whether this session was checked for AI use. */
  checked: boolean;
}

export function reviewSession(
  session: SessionStatus,
  {
    status,
    assessment,
    controlConditions,
    checked,
  }: {
    status: StudyStatusDoc | null;
    assessment?: Assessment;
    /** The protocol's conditions without AI. */
    controlConditions: string[];
    /** Whether the check for AI use was read at all. */
    checked: boolean;
  },
): SessionReview {
  const running = isRunning(session, status);
  const problems = recordingProblems(session, status);
  const sources = missingSources(session, status);
  const reasons = sources.map((source) => `No data arrived from ${source}. Check that it was running for this session.`);
  const conditions = status?.conditions ?? [];
  /* Only the protocol's own conditions say whether AI was allowed: a session keeps the name its condition had then.
   * StudyGaze's sessions hold none of the editor events the check reads, but it counts the prompts it saw. */
  const prompts = session.recorder && controlConditions.includes(session.condition) ? session.recorded?.aiPrompts : 0;
  if (prompts) problems.unshift(`${count(prompts, "prompt")} to an AI in a condition without AI`);
  if (session.recorder || !controlConditions.length) return { look: inOneLine(problems), quiet: "", reasons, checked: false };
  if (!assessment) {
    const known = conditions.includes(session.condition);
    if (!known)
      reasons.push(
        "The protocol no longer has a condition with this name, so StudyLoop can’t tell whether AI was allowed and doesn’t check this session for AI use.",
      );
    else if (checked && controlConditions.includes(session.condition)) reasons.push("This session hasn’t been checked for AI use yet.");
    return { look: inOneLine(problems), quiet: known ? "" : "Not checked for AI use: old condition", reasons, checked: false };
  }
  const { words, look } = assessmentWords(assessment, running);
  // "2 events missing" already says that the recording is incomplete, and an end is only missing once.
  const said = (words === "Recording incomplete" && problems.length > 0) || (words === "No end recorded" && problems.includes("no end recorded"));
  if (look && !said) problems.unshift(words.replace(/^(No|Some|Recording)/, (word) => word.toLowerCase()));
  reasons.unshift(
    ...assessment.reasons.filter((reason) => !isGapReason(reason)).map((reason) => reasonText(reason, assessment.counts)),
    ...(assessment.captureGaps ?? []).map((gap) => gapText(gap, running)),
  );
  const ambiguous = Object.entries(AMBIGUOUS).filter(([name]) => assessment.counts[name] > 0).map(([name, words]) => count(assessment.counts[name], ...words));
  if (ambiguous.length) reasons.push(`Also recorded, and no proof of AI use: ${inWords(ambiguous)}.`);
  return { look: inOneLine(problems), quiet: look ? "" : words, reasons, checked: true };
}

/** What happens with a session in the analysis. An excluded pilot is excluded: it isn't even used to plan. */
export type Inclusion = SessionDecision["decision"] | "pilot";
export const inclusionOf = (decision: SessionDecision | undefined): Inclusion =>
  !decision ? "undecided" : decision.pilot && decision.decision !== "exclude" ? "pilot" : decision.decision;

/** A pilot link marks its session by itself, and an export from StudyGaze brings what was decided there. */
export const isAutomatic = (decision: SessionDecision) => decision.decidedBy === "StudyLoop" || decision.decidedBy === "StudyGaze";

/** Whether the researcher has said what happens with a session, so nothing is left to look at.
 * What goes wrong in a pilot is what pilots are for: its own mark doesn't settle that. An exclusion in StudyGaze does. */
export const isDecided = (decision: SessionDecision | undefined) =>
  Boolean(decision && (decision.decision === "exclude" || inclusionOf(decision) !== "undecided" && !isAutomatic(decision)));
