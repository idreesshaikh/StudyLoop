/* Extract typed observations from the joined study dataset so charts preserve each measure’s scale. */

import { isOnce, OTHER, otherOf, points, questionsOf, scores, type Ends, type Question, type Responses, type Survey } from "@/questionnaire/model";
import { languageName } from "@/questionnaire/words";
import type { DatasetRow } from "./studyApi";
import { upperFirst } from "./uiText";

/** How a measure is distributed, which decides the mark that tells the truth. */
type MeasurementType = "continuous" | "count" | "ordinal" | "categorical" | "words";

/** Which leg a measure comes from — shown as provenance, never color-coded. */
type MetricOrigin =
  | "static-metrics"
  | "behavioral"
  | "cognitive"
  | "agent"
  | "task";

/** One observation of a metric, already attributed to a participant/condition.
 *  Numeric measures carry `value`; categorical measures carry `category` and an
 *  optional `weight` (e.g. characters) so shares reflect volume, not row count. */
export interface MetricObservation {
  condition: string;
  participantId: string;
  sessionId?: string;
  value?: number;
  category?: string;
  weight?: number;
  /** Where in the code or session it comes from (a file, a function), if any. */
  detail: string;
  /** Capture checks on the events it was read from, e.g. task-mismatch. */
  flags?: string[];
}

/** A measure the Data surface can plot, and how to read it from dataset rows. */
export interface MetricEntry {
  key: string;
  label: string;
  definition: string;
  measurementType: MeasurementType;
  origin: MetricOrigin;
  /** Research question this previews, when the protocol's plan maps one
   *  (FR-DASH-6: a chart names what it answers). */
  rqId?: string;
  /** The levels of a rating, e.g. 1 to 7. A mean of ratings is a continuous measure on the same scale. */
  levels?: number[];
  /** Ordered category set for a categorical measure — fixes stack and color
   *  order so a filter never repaints the survivors. Data may add categories
   *  beyond this list; they sort after the declared ones. */
  categories?: string[];
  /** Words for stored category ids, e.g. `ai`. The ids themselves never change. */
  categoryLabels?: Record<string, string>;
  /** One session can have several of its categories. */
  several?: true;
  /** A share from 0 to 1, written as a percentage. */
  share?: boolean;
  /** Written after a value: "20.7 min", "4 lines". */
  unit?: string;
  /** The value axis and the column heading: "Minutes". */
  axisTitle?: string;
  /** Protocol fields this plots (`task_outcome.firstGreenMs`), so a typed
   *  measure in the protocol finds its chart. */
  fields?: string[];
  /** Protocol measure names this plots, lower case. */
  constructs?: string[];
  /** Asked once, so nobody has it in each condition. */
  once?: boolean;
  /** The conditions it is asked in, if not in all. */
  only?: string[];
  /** The one type of event it reads. */
  type: string;
  extract(rows: DatasetRow[]): MetricObservation[];
}

// --------------------------------------------------------------- readers

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function str(v: unknown): string | null {
  return typeof v === "string" && v.length > 0 ? v : null;
}

/** The base of every observation: who, where, and any capture checks. */
function from(r: DatasetRow, detail = ""): MetricObservation {
  return {
    condition: r.condition,
    participantId: r.participantId,
    sessionId: r.sessionId,
    detail,
    ...(r.flags?.length ? { flags: r.flags } : {}),
  };
}

/** Reads every event of one type: `read` gives what it says, or null for nothing. */
function each(
  type: string,
  read: (payload: DatasetRow["payload"]) => Partial<MetricObservation> | null,
): Pick<MetricEntry, "type" | "extract"> {
  return {
    type,
    extract: (rows) =>
      rows.flatMap((r) => {
        const found = r.type === type ? read(r.payload) : null;
        return found ? [{ ...from(r), ...found }] : [];
      }),
  };
}

/** What `each` returns for a number: the observation, or nothing without one. */
const valued = (value: number | null, detail = "") => (value === null ? null : { value, detail });

type Look = Pick<MetricEntry, "share" | "unit" | "axisTitle">;

/** A static-code metric: one numeric field read from every `metrics` row that
 *  carries it. */
function staticMetric(
  key: string,
  label: string,
  definition: string,
  measurementType: "continuous" | "count",
  look: Look = {},
): MetricEntry {
  return {
    key,
    label,
    definition,
    measurementType,
    origin: "static-metrics",
    rqId: "RQ-P2",
    ...look,
    // Metric rows are read whatever their type; older simulated ones are events of this one.
    type: "metric",
    extract(rows) {
      const out: MetricObservation[] = [];
      for (const r of rows) {
        // Historical synthetic metric rows retain the same payload shape.
        if (r.source !== "metrics" && !(r.source === "synthetic" && r.type === "metric"))
          continue;
        const v = num(r.payload[key]);
        if (v === null) continue;
        const fn = str(r.payload.function);
        const file = str(r.payload.file);
        out.push({ ...from(r, [file, fn && `${fn}()`].filter(Boolean).join(", ")), value: v });
      }
      return out;
    },
  };
}

/** A StudyGaze measure: one number from the row that sums up each session. */
function sessionMetric(field: string, label: string, construct: string, definition: string, look: Look): MetricEntry {
  return {
    key: field,
    label,
    definition,
    measurementType: "continuous",
    origin: "behavioral",
    ...look,
    fields: [`session.${field}`],
    constructs: [construct],
    ...each("session", (payload) => valued(num(payload[field]))),
  };
}

/** What every edit-pattern measure says about itself. A StudyCode
 *  signal is never described as showing AI use without its error rates. */
const EDIT_RULE_CAVEAT =
  "An AI suggestion, a formatter, a snippet or a rename can all set off the rule. Its error rates have not been measured, so this does not show who wrote the code.";

// --------------------------------------------------------------- the registry

/** The measures the Data surface can show. A study's own protocol measures
 *  are put first by `studyMetrics`. */
const METRIC_REGISTRY: MetricEntry[] = [
  staticMetric(
    "cognitive_complexity",
    "Cognitive complexity",
    "A code-structure score: higher values mean more branches, jumps, or nesting to keep track of.",
    "continuous",
    { axisTitle: "Score" },
  ),
  staticMetric(
    "parameter_count",
    "Function inputs",
    "How many arguments each function accepts.",
    "count",
    { axisTitle: "Arguments" },
  ),
  staticMetric(
    "nesting_penalty",
    "Nesting depth",
    "How many layers of ifs and loops sit inside one another.",
    "count",
    { unit: "levels", axisTitle: "Levels" },
  ),
  staticMetric(
    "avg_identifier_length",
    "Identifier length",
    "Average length of the names a function introduces, a rough sign of readability.",
    "continuous",
    { unit: "characters", axisTitle: "Characters" },
  ),
  staticMetric(
    "mean_scope_distance",
    "Scope distance (mean)",
    "On average, how far in lines a variable’s uses sit from where it is declared.",
    "continuous",
    { unit: "lines", axisTitle: "Lines" },
  ),
  staticMetric(
    "max_scope_distance",
    "Scope distance (max)",
    "The widest gap, in lines, between a variable’s declaration and a use.",
    "continuous",
    { unit: "lines", axisTitle: "Lines" },
  ),
  staticMetric(
    "halstead_effort",
    "Halstead effort",
    "An estimate of the effort to read a function, from how many operators and operands it uses.",
    "continuous",
    { axisTitle: "Effort" },
  ),
  staticMetric(
    "halstead_effort_total",
    "Halstead effort (file)",
    "The same effort estimate totalled across a whole file.",
    "continuous",
    { axisTitle: "Effort" },
  ),
  staticMetric(
    "comment_ratio",
    "Comment ratio",
    "Share of a file’s lines that are comments.",
    "continuous",
    { share: true, axisTitle: "Share of lines" },
  ),
  staticMetric(
    "indentation_variance",
    "Indentation variance",
    "How uneven a file’s indentation is, a rough sign of structural noise.",
    "continuous",
    { axisTitle: "Variance" },
  ),
  staticMetric(
    "mean_line_width",
    "Mean line width",
    "Average characters per line across a file.",
    "continuous",
    { unit: "characters", axisTitle: "Characters" },
  ),
  staticMetric(
    "max_line_width",
    "Max line width",
    "The widest line in a file, in characters.",
    "count",
    { unit: "characters", axisTitle: "Characters" },
  ),
  {
    key: "first_green_minutes",
    label: "Time to first passing test",
    definition:
      "Minutes from the start of the session until the task’s tests first all passed. One point per session that reached a passing run.",
    measurementType: "continuous",
    origin: "task",
    rqId: "RQ-P2",
    unit: "min",
    axisTitle: "Minutes",
    fields: ["task_outcome.firstGreenMs"],
    constructs: ["time to first green", "time to first passing test"],
    type: "task_outcome",
    extract(rows) {
      // The harness repeats firstGreenMs on every later run; keep one per session.
      const seen = new Set<string>();
      const out: MetricObservation[] = [];
      for (const r of rows) {
        if (r.type !== "task_outcome" || seen.has(r.sessionId)) continue;
        const ms = num(r.payload.firstGreenMs);
        if (ms === null) continue;
        seen.add(r.sessionId);
        out.push({ ...from(r), value: ms / 60_000 });
      }
      return out;
    },
  },
  sessionMetric(
    "durationMinutes",
    "Time on task",
    "time on task",
    "Minutes from the start to the end of the recording. It is only right when the recording was started and stopped with the task.",
    { unit: "min", axisTitle: "Minutes" },
  ),
  sessionMetric(
    "fixationMedianMs",
    "Fixation duration",
    "fixation duration",
    "Median length of a session’s fixations. What a longer fixation means depends on the task; it isn’t a measure of workload.",
    { unit: "ms", axisTitle: "Milliseconds" },
  ),
  sessionMetric(
    "codeLineFixationPct",
    "Gaze on code",
    "gaze on code",
    "Share of a session’s fixations that landed on a line of code.",
    { unit: "%", axisTitle: "Percent of fixations" },
  ),
  sessionMetric(
    "suggestionsLookedAtPct",
    "Suggestions looked at",
    "suggestions looked at",
    "Share of the inline suggestions shown in a session that the participant looked at. A session without suggestions has no value.",
    { unit: "%", axisTitle: "Percent of suggestions" },
  ),
  sessionMetric(
    "pagePartsLookedAtPct",
    "Page parts looked at",
    "page parts looked at",
    "Share of the headings, paragraphs, code blocks and pictures on the web pages a participant opened that they looked at. The rest was missed: shown but not looked at, or never scrolled to.",
    { unit: "%", axisTitle: "Percent of parts" },
  ),
  sessionMetric(
    "pageMinutes",
    "Time on web pages",
    "time on web pages",
    "Minutes a participant’s eyes rested on the study’s web pages. An open page nobody looks at doesn’t count.",
    { unit: "min", axisTitle: "Minutes" },
  ),
  sessionMetric(
    "aiPrompts",
    "Prompts to the AI",
    "prompts to the AI",
    "Prompts a participant sent in an AI chat in the browser or to coding agents, each counted once.",
    { unit: "prompts", axisTitle: "Prompts" },
  ),
  sessionMetric(
    "aiMinutes",
    "Time with the AI",
    "time with the AI",
    "Minutes with a page with an AI chat on the screen while its browser was in front. It says how long the AI was there, not how much of it was read.",
    { unit: "min", axisTitle: "Minutes" },
  ),
  {
    key: "code_authorship",
    label: "Added characters by edit pattern",
    definition: `Share of added characters in each edit pattern, per condition, counted from the size and speed of each edit. ${EDIT_RULE_CAVEAT}`,
    measurementType: "categorical",
    origin: "behavioral",
    rqId: "RQ-P3",
    // Stored ids from StudyCode's `edit_burst.origin`; only their words change.
    categories: ["ai", "human", "paste", "undo-redo"],
    categoryLabels: {
      ai: "Marked by the size-and-speed rule",
      human: "Other edits",
      paste: "Pastes",
      "undo-redo": "Undo and redo",
    },
    unit: "characters",
    ...each("edit_burst", (payload) => {
      const origin = str(payload.origin);
      const chars = num(payload.charsAdded);
      return origin && chars !== null && chars > 0 ? { category: origin, weight: chars, detail: str(payload.file) ?? "" } : null;
    }),
  },
  {
    key: "edit_lines",
    label: "Lines per edit",
    definition:
      "Lines touched in each burst of editing. Every burst is one point.",
    measurementType: "count",
    origin: "behavioral",
    rqId: "RQ-P3",
    unit: "lines",
    axisTitle: "Lines",
    ...each("edit_burst", (payload) => valued(num(payload.linesTouched), str(payload.file) ?? "")),
  },
  {
    key: "fatigue",
    label: "Self-reported fatigue",
    definition:
      "Fatigue rated during the session. Shown as a count per rating; a rating scale is never averaged.",
    measurementType: "ordinal",
    origin: "cognitive",
    rqId: "RQ-P1",
    levels: [1, 2, 3, 4, 5, 6, 7],
    constructs: ["fatigue", "self-reported fatigue"],
    fields: ["fatigue_response.value", "fatigue_response.score"],
    // StudyCode writes `value`; the simulator and the analysis recipe use `score`.
    ...each("fatigue_response", (payload) => valued(num(payload.value) ?? num(payload.score))),
  },
  {
    key: "comprehension_correct",
    label: "Comprehension questions answered correctly",
    definition:
      "Share of comprehension questions during the session answered correctly, per condition. Questions with no gradable answer are left out.",
    measurementType: "categorical",
    origin: "cognitive",
    rqId: "RQ-P1",
    categories: ["correct", "incorrect"],
    categoryLabels: { correct: "Correct", incorrect: "Incorrect" },
    // `correct` is null for an answer that can’t be graded or came too late: no result, not a wrong one.
    ...each("comprehension_probe_response", ({ correct }) =>
      typeof correct === "boolean" ? { category: correct ? "correct" : "incorrect", weight: 1 } : null,
    ),
  },
  {
    key: "ai_char_share",
    label: "Share marked by the size-and-speed rule",
    definition: `For each participant and condition, the share of added characters in edits the size-and-speed rule marked as fast or large. ${EDIT_RULE_CAVEAT}`,
    measurementType: "continuous",
    origin: "behavioral",
    rqId: "RQ-P3",
    share: true,
    axisTitle: "Share of added characters",
    type: "edit_burst",
    extract(rows) {
      // Grouped per participant+condition so each point is one developer's
      // session mix, not one edit — the honest unit for a within-subjects share.
      const acc = new Map<
        string,
        { condition: string; participantId: string; ai: number; total: number; flags: Set<string> }
      >();
      for (const r of rows) {
        if (r.type !== "edit_burst") continue;
        const origin = str(r.payload.origin);
        const chars = num(r.payload.charsAdded);
        if (!origin || chars === null || chars <= 0) continue;
        const key = `${r.condition}\u0000${r.participantId}`;
        const e =
          acc.get(key) ??
          { condition: r.condition, participantId: r.participantId, ai: 0, total: 0, flags: new Set<string>() };
        e.total += chars;
        if (origin === "ai") e.ai += chars;
        for (const flag of r.flags ?? []) e.flags.add(flag);
        acc.set(key, e);
      }
      const out: MetricObservation[] = [];
      for (const e of acc.values()) {
        if (e.total <= 0) continue;
        out.push({
          condition: e.condition,
          participantId: e.participantId,
          value: e.ai / e.total,
          detail: "",
          ...(e.flags.size ? { flags: [...e.flags].sort() } : {}),
        });
      }
      return out;
    },
  },
  {
    key: "ai_insertion_share",
    label: "Share marked by the size-and-speed rule, per session",
    definition: `For each session, characters in edits the size-and-speed rule marked as fast or large, divided by all added characters. ${EDIT_RULE_CAVEAT}`,
    measurementType: "continuous",
    origin: "agent",
    rqId: "RQ-P3",
    share: true,
    axisTitle: "Share of added characters",
    ...each("code_evolution", (payload) => valued(num(payload.aiInsertionShare))),
  },
  {
    key: "agent_latency",
    label: "Agent response time",
    definition:
      "Time between a developer’s message and the agent’s reply. One point per agent reply.",
    measurementType: "continuous",
    origin: "agent",
    rqId: "RQ-P4",
    unit: "ms",
    axisTitle: "Milliseconds",
    // A user turn has a latencyMs too: the developer's delay, not the agent's.
    ...each("agent_turn", (payload) => (payload.role === "assistant" ? valued(num(payload.latencyMs)) : null)),
  },
  {
    key: "task_pass_rate",
    label: "Sessions that passed",
    definition:
      "Share of sessions whose last test run passed, per condition. One observation per session; a run that ran no tests has no result.",
    measurementType: "categorical",
    origin: "task",
    rqId: "RQ-P2",
    categories: ["passed", "failed"],
    categoryLabels: { passed: "Passed", failed: "Failed" },
    fields: ["task_outcome.passed"],
    constructs: ["test success", "tests pass"],
    /* One result per session, as the analysis counts it (recipes/_common.py, test_runs and
     * compare_pass_rates): the session's last run with a verdict that ran at least one test.
     * total === 0 means no tests ran; the harness still stamps passed:false, which is no result. */
    type: "task_outcome",
    extract(rows) {
      const last = new Map<string, { row: DatasetRow; at: number; order: number }>();
      rows.forEach((r, order) => {
        if (r.type !== "task_outcome") return;
        const passed = r.payload.passed;
        if (passed !== true && passed !== false) return;
        if (num(r.payload.total) === 0) return;
        const at = Date.parse(r.ts);
        const seen = last.get(r.sessionId);
        // Later in time wins; equal times keep the order received, as a stable sort would.
        if (!seen || (Number.isFinite(at) && (!Number.isFinite(seen.at) || at >= seen.at))) last.set(r.sessionId, { row: r, at, order });
      });
      return [...last.values()]
        .sort((a, b) => a.order - b.order)
        .map(({ row }) => ({ ...from(row), category: row.payload.passed ? "passed" : "failed", weight: 1 }));
    },
  },
];

// ------------------------------------------------------- the study's own

/** A protocol measure as the plan reports it: a name, or a typed measure. */
export type ProtocolMeasure = string | Typed;
type Typed = { id: string; construct: string; instrument?: string; fields?: string[] };

const lower = (text: string) => text.trim().toLowerCase();

/** The value at `path` (`responses.ai_use`) inside a payload. */
function at(payload: Record<string, unknown>, path: string[]): unknown {
  let value: unknown = payload;
  for (const key of path) {
    if (!value || typeof value !== "object") return undefined;
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}

type Score = { items: string[]; rule?: "sum" | "right" };

/** The scale of a questionnaire's answers behind one of its named scores. */
const scaleBehind = (survey: Survey, { items }: Score) => questionsOf(survey).find(({ id }) => items.includes(id))?.scale;

/** How a questionnaire's named score is made. */
function scoreText(survey: Survey, score: Score): string {
  const { items, rule } = score;
  if (rule === "right") return `Out of ${items.length}.`;
  const scale = scaleBehind(survey, score);
  const from = scale ? ` from ${scale.min} to ${scale.max}` : "";
  return items.length === 1 ? `One answer${from}.` : `The ${rule ?? "mean"} of ${items.length} answers${from}.`;
}

/** The ends of the small whole numbers that were answered. */
function answered(values: (number | undefined)[]): Ends {
  const small = values.length > 0 && values.every((value) => Number.isInteger(value) && value! >= 0 && value! <= 10);
  return small ? { min: Math.min(...(values as number[])), max: Math.max(...(values as number[])) } : { min: 0, max: -1 };
}

/** A chart for a typed measure no built-in entry covers, such as a survey
 *  score, read from the field the protocol names. */
function declaredMetric(
  measure: Typed,
  label: string,
  rows: DatasetRow[],
  survey?: Survey,
  question?: Question,
): MetricEntry {
  // Without a field nothing is ever read, and the measure says it has no data.
  const [type, ...path] = (measure.fields?.find((f) => f.includes(".")) ?? "").split(".");
  const { number, options, several, write } = question ?? {};
  const score = path[0] === "scoreGroups" ? survey?.scales?.find(({ id }) => id === path[1]) : undefined;
  // A mean lies on the scale of its answers.
  const scale: Ends | undefined = score?.rule === "right" ? { min: 0, max: score.items.length } : score && !score.rule ? scaleBehind(survey!, score) : question?.scale;
  // After each picture, a session's answer is the mean of its ratings.
  const averaged = Boolean(score ?? number) || survey?.timing === "each-picture";
  const read = each(type, (payload) => {
    const answer = score ? payload.responses && scores(survey!, payload.responses as Responses)[score.id] : at(payload, path);
    if (write) return typeof answer === "string" ? { detail: answer } : null;
    const chosen = several && Array.isArray(answer) ? answer.join("\n") : answer;
    return options ? (typeof chosen === "string" ? { category: chosen, weight: 1 } : null) : valued(num(answer));
  });
  // Of a questionnaire that a session answered several times, the last answer counts, as in the analysis.
  const last = (seen: DatasetRow[]) =>
    new Map(seen.filter((row) => row.type === type && row.payload.instrumentId === measure.instrument).map((row) => [row.sessionId, row])).values();
  const observed: typeof read =
    measure.instrument && /^(survey_response|pre_task_covariate)$/.test(type) ? { type, extract: (seen) => read.extract([...last(seen)]) } : read;
  // A short whole-number scale (a 1–5 rating, a 0/1 answer) is shown as
  // counts per level, never averaged. It is shown whole: from what was answered only where its ends aren't known.
  const levels = points(scale ?? answered(number ? [] : observed.extract(rows).map(({ value }) => value)));
  const ordinal =
    levels.length > 0 && levels.length <= 11 && levels.every((v) => Number.isInteger(v) && v >= 0 && v <= 10);
  const chart = {
    key: `protocol:${measure.id}`,
    label,
    definition: score ? scoreText(survey!, score)
      : survey?.answeredBy === "gaze" ? `${scale?.max === 1 ? "Whether the eyes rested there" : "How much of the looking went there"} while it was on the screen. The area is drawn in StudyGaze.` : "",
    origin: type === "survey_response" ? ("cognitive" as const) : ("task" as const),
    fields: measure.fields,
    ...(survey && isOnce(survey.timing) ? { once: true } : { only: survey?.conditions }),
    ...observed,
  };
  if (write) return { ...chart, measurementType: "words" };
  if (options) {
    const words = [...options.map(({ id, text }) => [id, text]), ...(question!.other ? [[OTHER, "Other"]] : [])];
    return {
      ...chart, measurementType: "categorical", categories: words.map(([id]) => id), categoryLabels: Object.fromEntries(words),
      ...(several ? { several, extract: (seen) => observed.extract(seen).flatMap((all) => all.category!.split("\n").map((category) => ({ ...all, category }))) } : {}),
    };
  }
  // Of two answers, the share of the second is what the analysis compares.
  if (scale?.min === 0 && scale.max === 1) {
    const [no, yes] = [scale.lowLabel ?? "0", scale.highLabel ?? "1"];
    if (averaged) return { ...chart, measurementType: "continuous", share: true, axisTitle: `Share of “${yes}”` };
    return {
      ...chart,
      measurementType: "categorical",
      categories: ["1", "0"],
      categoryLabels: { 1: yes, 0: no },
      extract: (seen) => observed.extract(seen).map(({ value, ...rest }) => ({ ...rest, category: String(value), weight: 1 })),
    };
  }
  return {
    ...chart,
    measurementType: ordinal && !averaged ? "ordinal" : "continuous",
    ...(ordinal ? { levels } : {}),
    ...(score || path.at(-1) === "score" ? { axisTitle: score?.rule === "right" ? "Right answers" : "Score" } : {}),
    ...(survey?.answeredBy === "gaze" ? { unit: "%", axisTitle: "Percent of the looking" } : {}),
    ...(number?.unit ? { unit: number.unit, axisTitle: upperFirst(number.unit) } : {}),
  };
}

/** The charts of a typed measure: one, or one for each outcome of a measure with several, such as a
 *  study's own statements or a personality profile, by the name the results use. */
function eachOutcome(measure: Typed, label: string, surveys: Survey[], rows: DatasetRow[]): MetricEntry[] {
  const survey = surveys.find((s) => s.id === measure.instrument);
  const fields = measure.fields ?? [];
  return (fields.length ? fields : [""]).map((field) => {
    const part = field.split(".").at(-1)!;
    const question = field.includes(".responses.") && survey ? questionsOf(survey).find(({ id }) => id === part) : undefined;
    const chart = (id: string, name: string) => declaredMetric({ ...measure, id, fields: [field] }, name, rows, survey, question);
    return fields.length > 1
      ? chart(`${measure.id}.${part}`, question ? `“${question.text}”` : survey?.scales?.find((s) => s.id === part)?.label ?? part)
      : chart(measure.id, label);
  });
}

/** The event that has a questionnaire's answers, as in protocol/measures.py `questionnaire_measures`. */
const answeredIn = ({ timing }: Survey) => (timing === "before-study" || timing === "pre-task" ? "pre_task_covariate" : "survey_response");

/** What a questionnaire asks and no measure reads, such as people's age or what they wrote. */
function otherAnswers(survey: Survey, measures: Typed[], rows: DatasetRow[]): MetricEntry[] {
  const { id, title, scoring, scales = [] } = survey;
  const own = measures.filter(({ instrument }) => instrument === id);
  const read = new Set(own.flatMap(({ fields = [] }) => fields));
  const scored = new Set(scoring === "scales" ? scales.flatMap(({ items }) => items) : []);
  const totalled = scoring !== "scales" && scoring !== "none";
  const parts: [part: string, label: string, question?: Question][] = [
    ...(totalled && !own.length ? [["score", title] as [string, string]] : []),
    ...(scoring === "scales" ? scales : []).map(({ id, label }): [string, string] => [`scoreGroups.${id}`, label === title ? title : `${title}: ${label}`]),
    ...questionsOf(survey)
      .filter((question) => !question.attention && !scored.has(question.id) && !(totalled && question.scale))
      .flatMap((question): [string, string, Question][] => [
        [`responses.${question.id}`, `“${question.text}”`, question],
        ...(question.other ? [[`responses.${otherOf(question.id)}`, `“${question.text}”: Other`, { id: otherOf(question.id), text: "", write: "line", item: question.item }] as [string, string, Question]] : []),
      ]),
  ];
  return parts.flatMap(([part, label, question]) => {
    const field = `${answeredIn(survey)}.${part}`;
    return read.has(field) ? [] : [declaredMetric({ id: `${id}.${part}`, construct: label, instrument: id, fields: [field] }, label, rows, survey, question)];
  });
}

/** Every type of event the study's measures and questionnaires are read from. */
export function eventTypes(measures: ProtocolMeasure[] = [], surveys: Survey[] = []): string[] {
  const own = measures.flatMap((m) => (typeof m === "string" ? [] : (m.fields ?? []).map((field) => field.split(".")[0])));
  return [...new Set([...own, ...surveys.map(answeredIn), ...METRIC_REGISTRY.map((m) => m.type)])];
}

/** The measures this study's Data view offers: the protocol's own first, in
 *  its order, then what else its questionnaires ask and everything else the app can read. `inProtocol` has the
 *  protocol's name for each chart of its own measures, by key. */
export function studyMetrics(
  measures: ProtocolMeasure[] | undefined,
  rows: DatasetRow[],
  labelFor: (construct: string) => string = (c) => c,
  surveys: Survey[] = [],
): { entries: MetricEntry[]; inProtocol: Map<string, string> } {
  const first: MetricEntry[] = [];
  const inProtocol = new Map<string, string>();
  for (const named of measures ?? []) {
    const measure = typeof named === "string" ? { id: named, construct: named } : named;
    const { construct, fields = [] } = measure;
    const label = labelFor(construct);
    const known = METRIC_REGISTRY.find(
      (m) =>
        m.fields?.some((f) => fields.includes(f)) ||
        m.constructs?.includes(lower(construct)) ||
        m.constructs?.includes(lower(label)),
    );
    for (const entry of known ? [known] : eachOutcome(measure, label, surveys, rows)) {
      if (inProtocol.has(entry.key)) continue;
      inProtocol.set(entry.key, construct);
      first.push(entry);
    }
  }
  const typed = (measures ?? []).filter((measure) => typeof measure !== "string");
  const others = surveys.flatMap((survey) => otherAnswers(survey, typed, rows));
  return { entries: [...first, ...others, ...METRIC_REGISTRY.filter((m) => !inProtocol.has(m.key))], inProtocol };
}

/** What tells people apart where conditions don't: where they took part, their language, or an answer they chose. */
export interface Division {
  key: string;
  /** "place", or the question. */
  by: string;
  groups: string[];
  of(seen: MetricObservation): string | undefined;
}

/** More groups than this say nothing side by side. */
const MOST_GROUPS = 8;

export function divisionsOf(entries: MetricEntry[], rows: DatasetRow[]): Division[] {
  const told = (field: string, name = (said: string) => said) =>
    new Map(rows.flatMap((row): [string, string][] => { const said = str(row.payload[field]); return said ? [[row.sessionId, name(said)]] : []; }));
  const recorded = ([["place", told("place")], ["language", told("language", languageName)]] as const).map(([by, own]): Division =>
    ({ key: by, by, groups: [...new Set(own.values())].sort(), of: ({ sessionId }) => own.get(sessionId ?? "") }));
  const answered = entries.filter((m) => m.key.startsWith("protocol:") && m.measurementType === "categorical" && !m.several).map((metric): Division => {
    const seen = metric.extract(rows);
    // What was asked once holds for all of somebody's sessions.
    const whose = (o: MetricObservation) => (metric.once ? o.participantId : o.sessionId ?? "");
    const own = new Map(seen.map((o) => [whose(o), categoryLabel(metric, o.category!)]));
    return { key: metric.key, by: metric.label, groups: categoryOrder(seen, metric.categories).map((category) => categoryLabel(metric, category)), of: (o) => own.get(whose(o)) };
  });
  return [...recorded, ...answered].filter(({ groups }) => groups.length > 1 && groups.length <= MOST_GROUPS);
}

/** Each person's value, their sessions averaged, as the analysis relates them. */
export function byPerson(observations: MetricObservation[]): Map<string, number> {
  const all = new Map<string, number[]>();
  for (const { participantId, value } of observations) if (value !== undefined) all.set(participantId, [...(all.get(participantId) ?? []), value]);
  return new Map([...all].map(([id, values]) => [id, values.reduce((a, b) => a + b, 0) / values.length]));
}

// ------------------------------------------------------------- formatting

const formatters = new Map<string, Intl.NumberFormat>();
function numberFormat(options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = JSON.stringify(options);
  let format = formatters.get(key);
  if (!format) {
    format = new Intl.NumberFormat(undefined, options);
    formatters.set(key, format);
  }
  return format;
}

/** A value as a reader should see it, with its unit. `exact` keeps four
 *  significant digits (tables, tooltips); otherwise three. Large values are
 *  never cut to significant digits: 12,345 stays 12,345. */
export function formatValue(metric: MetricEntry, value: number, exact = true): string {
  if (metric.share) {
    return numberFormat({ style: "percent", maximumFractionDigits: exact ? 1 : 0 }).format(value);
  }
  const digits = exact ? 4 : 3;
  const text =
    Math.abs(value) >= 10 ** digits || Number.isInteger(value)
      ? numberFormat({ maximumFractionDigits: 0 }).format(value)
      : numberFormat({ maximumSignificantDigits: digits }).format(value);
  return metric.unit ? `${text} ${metric.unit}` : text;
}

/** Writes one column of a table: the unit stands in its heading, and every value has the same decimals,
 *  as few as the values have and no more than three significant digits. */
export function columnFormat(metric: MetricEntry, values: number[]): (value: number) => string {
  const scale = metric.share ? 100 : 1;
  const largest = Math.max(...values.map((value) => Math.abs(value * scale))) || 1;
  const most = metric.share ? 1 : Math.max(0, 2 - Math.floor(Math.log10(largest)));
  const exact = (digits: number) => values.every((value) => Math.abs(value * scale - Number((value * scale).toFixed(digits))) < 1e-9);
  let digits = 0;
  while (digits < most && !exact(digits)) digits++;
  const format = numberFormat({ style: metric.share ? "percent" : "decimal", minimumFractionDigits: digits, maximumFractionDigits: digits, signDisplay: "negative" });
  return (value) => format.format(value).replace("-", "\u2212");
}

/** An axis label: as few decimals as the step between ticks needs, no unit
 *  (the axis title carries it). */
export function formatTick(metric: MetricEntry, value: number, step: number): string {
  if (metric.share) {
    const decimals = step >= 0.01 ? 0 : 1;
    return numberFormat({ style: "percent", maximumFractionDigits: decimals, minimumFractionDigits: decimals }).format(value);
  }
  const decimals = step >= 1 ? 0 : Math.min(4, Math.ceil(-Math.log10(step)));
  return numberFormat({ maximumFractionDigits: decimals, minimumFractionDigits: decimals }).format(value);
}

/** A category in words: `ai` reads "Marked by the size-and-speed rule". */
export function categoryLabel(metric: MetricEntry, category: string): string {
  return metric.categoryLabels?.[category] ?? category;
}

/** Evenly spaced, round tick values covering [low, high]: steps of 1, 2 or 5
 *  times a power of ten, about `count` of them. */
export function niceTicks(low: number, high: number, count: number): { ticks: number[]; step: number } {
  if (!(high > low)) high = low + 1;
  const raw = (high - low) / Math.max(1, count);
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? 10 * power;
  const start = Math.floor(low / step) * step;
  const ticks: number[] = [];
  for (let t = start; t < high + step * 0.999; t += step) ticks.push(Number(t.toPrecision(12)));
  return { ticks, step };
}

/** The set of metric keys that actually have at least one observation in these
 *  rows — so the panel can open on a populated measure rather than an empty one. */
export function populatedMetrics(rows: DatasetRow[], entries: MetricEntry[] = METRIC_REGISTRY): Set<string> {
  const keys = new Set<string>();
  for (const m of entries) {
    if (m.extract(rows).length > 0) keys.add(m.key);
  }
  return keys;
}

// --------------------------------------------------------- aggregation (pure)

interface Stats {
  n: number;
  min: number;
  q1: number;
  median: number;
  q3: number;
  max: number;
}

/** Five-number summary for a numeric measure. Null for an empty cell so the
 *  caller shows "no data" rather than a fabricated zero. */
export function summarize(values: number[]): Stats | null {
  if (values.length === 0) return null;
  const v = [...values].sort((a, b) => a - b);
  const q = (p: number) => {
    const idx = (v.length - 1) * p;
    const lo = Math.floor(idx);
    return v[lo] + (v[Math.min(lo + 1, v.length - 1)] - v[lo]) * (idx - lo);
  };
  return {
    n: v.length,
    min: v[0],
    q1: q(0.25),
    median: q(0.5),
    q3: q(0.75),
    max: v[v.length - 1],
  };
}

/** Counts per ordinal level for one condition's observations, in `levels` order. */
export function ordinalCounts(
  obs: MetricObservation[],
  levels: number[],
): number[] {
  const counts = levels.map(() => 0);
  for (const o of obs) {
    if (o.value === undefined) continue;
    const i = levels.indexOf(o.value);
    if (i >= 0) counts[i] += 1;
  }
  return counts;
}

interface CategoryShare {
  category: string;
  weight: number;
  share: number;
}

/** The full, ordered category list present in the data, declared categories
 *  first (in their given order), then any others alphabetically. Keeps color
 *  and stack order stable as conditions are filtered. */
export function categoryOrder(
  obs: MetricObservation[],
  declared: string[] = [],
): string[] {
  const seen = new Set<string>();
  for (const o of obs) if (o.category) seen.add(o.category);
  const order: string[] = [];
  for (const c of declared) if (seen.has(c)) order.push(c);
  const rest = [...seen].filter((c) => !declared.includes(c)).sort();
  return [...order, ...rest];
}

/** Weighted shares per category for one condition's observations, summing to 1
 *  (unless the cell is empty). Weight defaults to 1 per observation. */
export function categoryShares(
  obs: MetricObservation[],
  order: string[],
): { total: number; shares: CategoryShare[] } {
  const weight = new Map<string, number>();
  let total = 0;
  for (const o of obs) {
    if (!o.category) continue;
    const w = o.weight ?? 1;
    weight.set(o.category, (weight.get(o.category) ?? 0) + w);
    total += w;
  }
  const shares = order.map((category) => {
    const w = weight.get(category) ?? 0;
    return { category, weight: w, share: total > 0 ? w / total : 0 };
  });
  return { total, shares };
}
