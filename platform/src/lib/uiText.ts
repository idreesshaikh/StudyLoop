/* Small pure helpers for wording and behaviour that several screens share.
 * Kept free of React; scripts/ui-regression.mjs checks the rendered states. */
/** Longest study name a researcher can enter. */
export const NAME_MAX_LENGTH = 80;

/* The conditions StudyLoop's own templates start with. */
const TEMPLATE_CONDITIONS: Record<string, string> = {
  "ai-assisted": "AI-assisted",
  unassisted: "Unassisted",
  "in-context": "In context",
  benchmark: "Benchmark",
  "pre-intervention": "Before the intervention",
  "post-intervention": "After the intervention",
  "time-point-1": "Time point 1",
  "time-point-2": "Time point 2",
  "time-point-3": "Time point 3",
};

/** A condition exactly as the researcher wrote it. Only a template's own
 * starting names are spelled out. */
export function conditionLabel(value: string): string {
  const text = value.trim();
  return TEMPLATE_CONDITIONS[text] ?? (text || "No condition");
}

/** For words that stand alone or open a line. */
export const upperFirst = (text: string) => text.replace(/^(ai\b|.)/, (start) => start.toUpperCase());

/** A condition's name where it stands alone or opens a line. */
export const conditionName = (value: string) => upperFirst(conditionLabel(value));

const conjunction = new Intl.ListFormat("en", { type: "conjunction" });
/** "A, B, and C". */
export const inWords = (items: string[]) => conjunction.format(items);

/** Cuts between characters, never through an emoji. */
export function clampName(name: string, limit = NAME_MAX_LENGTH): string {
  let cut = "";
  for (const character of name) {
    if (cut.length + character.length > limit) break;
    cut += character;
  }
  return cut;
}

/** What an error should say to a person. A server sentence is kept; a
 * transport string (`GET https://… HTTP 404`) or a bare `Error:` prefix is
 * never shown. */
export function plainErrorMessage(e: unknown, fallback: string): string {
  const message = (e as { message?: unknown } | null | undefined)?.message;
  const text =
    typeof message === "string" ? message : typeof e === "string" ? e : "";
  const clean = text.replace(/^\s*(?:[A-Za-z]*Error):\s*/, "").trim();
  if (!clean) return fallback;
  if (/\bhttps?:\/\//i.test(clean) || /\bHTTP \d{3}\b/.test(clean)) return fallback;
  return clean;
}

/** A study with no applied protocol answers its protocol-dependent reads with
 * a 404 or a "no protocol" sentence. */
export function isMissingProtocolError(e: unknown): boolean {
  if (e && typeof e === "object") {
    const { status, message } = e as { status?: unknown; message?: unknown };
    if (status === 404) return true;
    if (typeof message === "string" && /no protocol/i.test(message)) return true;
  }
  return false;
}

const APPLY_PROTOCOL_FIRST = "Apply the protocol first.";

export function describeMintError(e: unknown): string {
  if (isMissingProtocolError(e)) return APPLY_PROTOCOL_FIRST;
  return plainErrorMessage(e, "The links couldn’t be created. Try again.");
}

const MINT_COUNT_HINT = "Enter a whole number from 1 to 100.";

/** null when the text is a valid link count, otherwise the hint to show. */
export function mintCountProblem(text: string): string | null {
  const t = text.trim();
  if (!/^\d+$/.test(t)) return MINT_COUNT_HINT;
  const n = Number(t);
  return n >= 1 && n <= 100 ? null : MINT_COUNT_HINT;
}

export const GRAIN_OPTIONS = [
  { value: "participant", label: "Per participant" },
  { value: "session", label: "Per session" },
] as const;

const TOKEN_LABELS: Record<string, string> = {
  stuck: "Stuck prompts",
  fatigue: "Fatigue probes",
  ideHealth: "IDE health",
  session: "Session",
  output: "Output",
  metrics: "Code metrics",
  studycode: "StudyCode",
  "agent-capture": "Coding agents",
  "workspace-snapshot": "Workspace snapshots",
  "participant-git": "Git history",
  "task-harness": "Test runs",
  "agent-derived": "Derived AI measures",
};

/* Recorded event types, named for a researcher (docs/extension/captured-data.md). */
const EVENT_LABELS: Record<string, string> = {
  session_start: "Session started",
  session_end: "Session ended",
  session_paused: "Break started",
  session_resumed: "Break ended",
  session_timer_ended: "Session time ended",
  pre_task_covariate: "Question before the task",
  fatigue_prompt_shown: "Fatigue question shown",
  fatigue_prompt_interrupted: "Fatigue question closed",
  fatigue_response: "Fatigue rating",
  stuck_detected: "Stuck prompt shown",
  stuck_response: "Stuck prompt answered",
  hint_requested: "Hint requested",
  window_blur: "Left VS Code",
  window_focus: "Returned to VS Code",
  post_prompt_resumption: "First edit after a prompt",
  settings_override_attempt: "Locked setting changed",
  survey_response: "Survey answer",
  survey_skipped: "Survey skipped",
  end_survey_response: "Closing questions answered",
  end_survey_skipped: "Closing questions skipped",
  editor_focus: "Switched file",
  visible_range: "Scrolled",
  edit_burst: "Edits",
  clipboard_paste: "Paste",
  ai_suggestion: "Inline suggestion",
  file_save: "File saved",
  heartbeat: "Active or idle",
  attention: "Attention on lines",
  environment_snapshot: "Setup recorded",
  ide_health: "Errors and warnings",
  behavior_sensor_error: "Recording problem",
  comprehension_probe_response: "Comprehension answer",
  task_outcome: "Test run",
  agent_turn: "Agent message",
  tool_call: "Agent tool use",
  code_evolution: "Code change summary",
  paste_edit: "Paste",
};

/** A raw event type (edit_burst, agent.prompt_sent) as words. */
export function eventTypeLabel(type: string): string {
  return EVENT_LABELS[type] ?? captureTokenLabel(type.replace(/\./g, " "));
}

/** A capture instrument or producer id as words. */
export function captureTokenLabel(token: string): string {
  const known = TOKEN_LABELS[token];
  if (known) return known;
  const words = token
    .replace(/[-_]+/g, " ")
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .trim()
    .toLowerCase();
  return upperFirst(words);
}

const MEASURE_LABELS: Record<string, string> = {
  "time to first green": "Time to first passing test",
  "test success": "Tests pass (yes/no)",
  "overall workload": "Workload (raw NASA-TLX)",
  "overall workload (adapted tlx)": "Workload (5-item adapted TLX)",
  "self-rated comprehension": "Self-rated code understanding",
};

/** A measure's name for people. The stored construct never changes. */
export function measureLabel(construct: string): string {
  const text = construct.trim();
  return MEASURE_LABELS[text.toLowerCase()] ?? upperFirst(text);
}

/** What a study with one condition is called, whichever design its protocol states. */
export const NO_COMPARISON = "No comparison";
/** One condition too, but its other measures are related to the main one. */
export const CORRELATIONAL = "Correlational";
/** The design whose conditions are the combinations of two things that vary. */
export const TWO_FACTORS = "Two factors";
/** What two factors can tell, by its name in the protocol. `split`: the levels of the second are groups of people. */
export function answerLabel(answer: string, [first, second]: string[][], split: boolean): string {
  if (answer === "interaction") return split ? "Whether one group changes more" : "Whether one factor changes the other’s effect";
  if (answer === "all") return "All three alike";
  const levels = (answer === "first" ? first : second).map((level) => conditionName(level.trim()));
  return levels.every(Boolean) ? levels.join(" against ") : `The difference the ${answer} factor makes`;
}
/** The design whose conditions are groups people belong to already. */
export const EXISTING_GROUPS = "Existing groups";
/** Its explanation, beside every choice of a design. */
export const EXISTING_GROUPS_HINT = "Such as novices and experts. Nobody is assigned.";
