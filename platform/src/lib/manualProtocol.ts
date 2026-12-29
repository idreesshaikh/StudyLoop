/* The protocol form ("Enter protocol details"): its state, how it is read from
 * a compiled protocol, how it is checked, and how unsaved work is kept across a
 * reload or a closed tab. Pure apart from the storage helpers at the end, which never
 * throw. Every problem names the field id the error summary links to, in the
 * order the form shows them. */
import type { ManualProtocolFields } from "./conversationApi.ts";
import { isOnce, measuresOf, type Survey } from "../questionnaire/model.ts";
import { NAME_MAX_LENGTH } from "./uiText.ts";

export type Design = "within-subjects" | "between-subjects";
export type ConditionOrder = "balanced" | "fixed";

/** How a condition's AI rule is kept, in the protocol's words and in plain ones. */
export const AI_ENFORCEMENT: Record<string, string> = {
  instruction: "Participants are told the rule",
  "locked-environment": "The computer blocks other tools",
  "screen-recording": "The screen is recorded",
  proctor: "Someone is in the room or on the call",
};
/** How it is checked afterwards. No check proves that nobody used AI. */
export const AI_CHECKS: Record<string, string> = {
  "self-report": "Participants are asked",
  "ide-telemetry": "StudyCode’s recording is looked at",
  "agent-hooks": "Coding agents’ logs are looked at",
  "screen-recording": "The screen recording is watched",
  proctor: "Someone watches the session",
};
/** What happens to the data of someone who breaks a rule. */
export const AI_DEVIATIONS = [
  { value: "itt", label: "Keep their data in the condition they were given", hint: "The usual choice: it keeps the conditions comparable." },
  { value: "exclusion", label: "Leave their data out", hint: "The people left in each condition may no longer be comparable." },
  { value: "per-protocol", label: "Analyse only participants who followed every rule", hint: "The people left in each condition may no longer be comparable." },
  { value: "as-treated", label: "Analyse them by the AI tools they actually used", hint: "People chose this themselves, so the groups may differ in more than AI use." },
];

/** The checks that read what StudyCode and its runners record. */
export const STUDYCODE_CHECKS = ["ide-telemetry", "agent-hooks"];
const STUDYCODE_INSTRUMENTS = ["tern", "kite", "metrics", "agentCapture", "taskHarness"];
/** As protocol/capture.py `uses_studycode`: questionnaires alone need StudyCode only where StudyGaze records nothing. */
const usesStudyCode = (instruments: Record<string, unknown>) =>
  STUDYCODE_INSTRUMENTS.some((name) => name in instruments) || (list(instruments.surveys).length > 0 && !list(instruments.recorders).length);
/** What StudyGaze records: what was chosen, or before that the screen, unless StudyCode runs the sessions. */
export const recordersOf = (form: ManualFormState, studyCode: boolean) => form.recorders ?? (studyCode ? [] : ["screen"]);
/** Whether a measure is computed from a questionnaire's answers, by the fields it reads. */
export const isAsked = (fields: unknown) => list(fields).some((field) => /^(survey_response|pre_task_covariate)\./.test(String(field)));

export interface AiRule {
  /** The AI tools participants may use, one per line. */
  tools: string;
  enforcement: string[];
  verification: string[];
}

export interface ConditionDraft {
  key: string;
  name: string;
  /** The name this field held when the form opened; null for a new condition.
   * Sent as `conditionsFrom`, so a rename or a swap keeps what belongs to it. */
  from: string | null;
  /** Participants work without AI in this condition (`controlConditions`). */
  control: boolean;
  ai: AiRule;
}

export interface TaskDraft {
  key: string;
  id?: string;
  title: string;
  description: string;
  minutes: string;
  materials: string;
  version: string;
  /** The conditions this task runs in, by the names they had when the form
   * opened. Empty: every condition. */
  conditions: string[];
}

export interface QuestionDraft {
  key: string;
  text: string;
  /** The saved question's id; null for a new one. Sent as `questionsFrom`, so a
   * reworded question keeps its analysis. */
  from: string | null;
}

export interface ManualFormState {
  title: string;
  questions: QuestionDraft[];
  design: Design;
  /** The conditions, or the levels people have one of, are groups they belong to already. Optional, like
   * `sensitivity`. */
  groups?: boolean;
  /** Within-subjects only: whether everyone meets the conditions in the same order. */
  order: ConditionOrder;
  /** Where each person has one condition: whether everyone does the tasks in the same order. Missing: they do.
   * Optional, like `sensitivity`. */
  taskOrder?: ConditionOrder;
  /** Tasks each person does under each condition; "" is the design's default: one per condition within subjects,
   * every task between. Optional, like `sensitivity`. */
  each?: string;
  /** The draft uses the older schedule (protocol 6 and before), which pairs tasks and conditions differently. */
  olderSchedule?: boolean;
  /** What StudyGaze records in the study, by the protocol's names. Missing: not chosen yet, so `recordersOf` decides. */
  recorders?: string[];
  /** Whether participants work with StudyCode. Missing: only if a measure or an AI rule needs it. */
  studyCode?: boolean;
  conditions: ConditionDraft[];
  /** Two factors: the two levels of the first, then those of the second. The conditions are then their four
   * combinations (`combined`). Optional, like `sensitivity`. */
  levels?: string[];
  /** Two factors: each person has only one level of the second. Optional, like `sensitivity`. */
  split?: boolean;
  /** What isn't the same in the conditions. Optional, like `sensitivity`. */
  differ?: string;
  /** Two factors: the answer the conclusion rests on, by its name in the protocol. Without one, `mainAnswerOf`. */
  mainAnswer?: string;
  /** One condition: each other measure is related to the main one. Optional, like `sensitivity`. */
  relate?: boolean;
  /** The study has rules for AI use. Without it, what `conditions` hold about AI isn't saved. */
  aiRules: boolean;
  /** What happens to the data of someone who breaks an AI rule. */
  deviation: string;
  /** With a deviation other than keeping the data in its condition: the researcher also plans the analysis that
   * keeps it there, to show how much the result depends on the choice. StudyLoop records it, never runs it.
   * Optional, so a form saved before it existed still restores. */
  sensitivity?: boolean;
  participantDescription: string;
  plannedParticipants: string;
  /** The ethics approval's number, or where it stands. Optional, like `sensitivity`. */
  ethics?: string;
  /** Where it runs, one place per line. Optional, like `sensitivity`. */
  places?: string;
  sessionMinutes: string;
  measures: string[];
  /** The question each measure answers, by its key; without one, the first. What the researcher enters is under
   * RESULTS, and the areas are under AREAS. Optional, like `sensitivity`. */
  answers?: Record<string, string>;
  /** The measure the conclusion rests on, one of `outcomesOf`; without one, the first. */
  main?: string;
  /** Everything participants are asked. */
  questionnaires: Survey[];
  /** What the researcher enters about each session in StudyGaze, one result per line. Optional, like `sensitivity`. */
  results?: string;
  /** The parts of pictures or videos that the eye tracker is to measure, one name per line. Optional, like `sensitivity`. */
  areas?: string;
  tasks: TaskDraft[];
  /** Text typed in Other measures that has not been added yet. */
  other: string;
}

export interface ManualProblem {
  id: string;
  label: string;
  message: string;
}

export const LIMITS = {
  questions: 6,
  conditions: { min: 2, max: 12 },
  level: 38,
  tasks: 12,
  measures: 30,
  questionnaires: 20,
  results: { count: 20, length: 80 },
  places: { count: 12, length: 80 },
  title: { min: 3, max: NAME_MAX_LENGTH },
} as const;

let counter = 0;
/** A key that survives reordering, for React and for focus after a change. */
const newKey = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${(counter++).toString(36)}`;

const record = (v: unknown): Record<string, unknown> =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const text = (v: unknown): string => (typeof v === "string" || typeof v === "number" ? String(v) : "");
/** What the researcher said about the ethics approval. A template fills in "pending: not yet obtained" by itself. */
export function ethicsStated(protocol: Record<string, unknown>): string {
  const stated = text(record(protocol.study).ethicsRef).trim();
  return stated === "pending: not yet obtained" ? "" : stated;
}
/** Everything participants are asked: the study's own questionnaires and those of the library. */
export const questionnairesOf = (protocol: Record<string, unknown>): Survey[] =>
  list(record(protocol.instruments).surveys).filter((survey) => !record(survey).answeredBy) as Survey[];
/** A measure of a study's own questionnaire in the form, where others are under their names: its name can change. */
export const ownKey = (id: string) => `own:${id}`;
export const isOwn = (measure: string) => measure.startsWith("own:");
export const ownId = (measure: string) => measure.slice(4);
/** Why a questionnaire's answers can't be compared between the conditions (`not_compared` in protocol/measures.py). */
export const notCompared = ({ design, conditions, tasks }: Pick<ManualFormState, "design" | "conditions" | "tasks">, survey: Survey): string | null => {
  const within = design === "within-subjects";
  if (conditions.length < 2) return null;
  if (within && isOnce(survey.timing)) return "Asked once per person, so it can’t differ between the conditions.";
  if (survey.conditions && conditions.some(({ name }) => !survey.conditions!.includes(name))) return "Not asked in every condition, so it can’t be compared between them.";
  if (within && survey.tasks && survey.tasks.length < conditions.length && conditions.length <= tasks.length) return "Asked with fewer tasks than there are conditions, so nobody answers it in all of them.";
  return null;
};
/** Who can be asked something only once, by the conditions they work under: nobody apart where everyone does all of them. */
export const peopleIn = ({ design, split, levels, conditions }: ManualFormState): { name: string; conditions: string[] }[] => {
  const names = conditions.map(({ name }) => name.trim()).filter(Boolean);
  if (design === "between-subjects") return names.map((name) => ({ name, conditions: [name] }));
  return split && levels ? levels.slice(2).map((name, i) => ({ name, conditions: names.filter((_, at) => at % 2 === i) })) : [];
};
/** Whether a questionnaire has more than StudyCode can ask (`_beyond_ratings` in protocol/loader.py). */
export const beyondStudyCode = ({ timing, translations, items }: Survey) =>
  !["pre-task", "post-task"].includes(timing) || Boolean(translations) ||
  items.some(({ scale, ...item }) => !scale || scale.labels || Object.keys(item).some((key) => !["id", "text", "reverse"].includes(key)));
/** The questionnaires that no participant answers, and their measures (`own_results` and `own_areas` there): what the
 * researcher enters, and what the eye tracker says about each area. */
export const RESULTS = "results";
export const AREAS = "areas";
/** Which of the two a measure belongs to. */
export const typedList = (measure: unknown) => [RESULTS, AREAS].find((id) => record(measure).instrument === id);
const itemsOf = (protocol: Record<string, unknown>, id: string) =>
  list(record(list(record(protocol.instruments).surveys).find((survey) => record(survey).id === id)).items).map(record);
export const areasOf = (protocol: Record<string, unknown>): string[] => itemsOf(protocol, AREAS).map((item) => text(item.text));
const QUESTION = /\s*[?？؟]$/;
/** What is measured on an area: how much of the looking went there or, asked with a question mark, whether any did (`area_measure` there). */
export const areaMeasure = (name: string) => (QUESTION.test(name) ? `${name.replace(QUESTION, "")} looked at?` : `Share of gaze on ${name}`);
export interface EnteredResult {
  name: string;
  /** The highest number that can be entered; 1 for yes or no, and HIGHEST for what its name states, if it states one. */
  highest: number;
}
const HIGHEST = 100_000;
export const resultsOf = (protocol: Record<string, unknown>): EnteredResult[] =>
  itemsOf(protocol, RESULTS).map((item) => ({ name: text(item.text), highest: Number(record(item.scale).max) }));
/** What the lines of the form ask for. A question is answered with yes or no; what the protocol has keeps its range.
 * The server reads "(out of 20)" from a name (`_highest_in` in protocol/measures.py). */
export function resultsFrom(typed: string, protocol: Record<string, unknown>): EnteredResult[] {
  const known = new Map(resultsOf(protocol).map(({ name, highest }) => [name, highest]));
  return lines(typed).map((name) => ({ name, highest: known.get(name) ?? (QUESTION.test(name) ? 1 : HIGHEST) }));
}
/** Everything the form measures, by what it is under in `answers`. */
const measured = ({ measures, results, areas }: ManualFormState) => [...measures, ...(results?.trim() ? [RESULTS] : []), ...(areas?.trim() ? [AREAS] : [])];
/** What is typed line by line: the results by their own names, and the areas by what is measured on them. */
const typedOf = ({ results, areas }: Pick<ManualFormState, "results" | "areas">) => [...lines(results ?? ""), ...lines(areas ?? "").map(areaMeasure)];
/** Each thing the form measures. */
export const outcomesOf = (form: Pick<ManualFormState, "measures" | "results" | "areas">) => [...form.measures, ...typedOf(form)];
/** Whether a protocol's analysis relates the other measures to the main one (`relates` in protocol/measures.py). */
export const relates = (protocol: unknown) => list(record(protocol).analysisPlan).some((entry) => list(record(entry).recipes).includes("correlation"));
/** The one the conclusion rests on. Only a study that compares or relates several has to say which. */
export function mainOf(form: ManualFormState): string {
  const outcomes = outcomesOf(form);
  if ((form.conditions.length < 2 && !form.relate) || outcomes.length < 2) return "";
  return form.main !== undefined && outcomes.includes(form.main) ? form.main : outcomes[0];
}
/** With two factors, the answer the conclusion rests on. Whoever compares groups that all do both asks which one changes
 * more; otherwise the three count alike until one is chosen (compiler.py does the same). */
export const mainAnswerOf = ({ levels, split, mainAnswer }: ManualFormState): string | null =>
  levels ? (mainAnswer ?? (split ? "interaction" : "all")) : null;
/** The main measure stays the one it was when others are chosen beside it, and follows a result or an area that is renamed. */
export function withMainKept(before: ManualFormState, after: ManualFormState): ManualFormState {
  const were = outcomesOf(before);
  const main = before.main !== undefined && were.includes(before.main) ? before.main : were[0];
  if (main === undefined || after.main !== before.main || outcomesOf(after).join("\n") === were.join("\n")) return after;
  if (outcomesOf(after).includes(main)) return { ...after, main };
  const [old, now] = [before, after].map(typedOf);
  return { ...after, main: old.length === now.length ? now[old.indexOf(main)] : undefined };
}
const measureName = (v: unknown): string => (v && typeof v === "object" ? text(record(v).construct) : text(v));
/** The id of the question a measure answers: the one it names, or else the first whose analysis covers it. */
export const questionAnswered = (protocol: Record<string, unknown>, measure: unknown): string =>
  text(record(measure).rq) || text(record(list(protocol.analysisPlan).find((entry) => list(record(entry).recipes).includes(record(measure).analysisRecipe))).rq);
/** The question a measure answers in the form, as its place in the list. */
export const answeredPlace = ({ questions, answers }: Pick<ManualFormState, "questions" | "answers">, measure: string): number =>
  Math.max(0, questions.findIndex((question) => question.key === answers?.[measure]));
/** The question a measure ticked now most likely answers: the first without one. */
export function openQuestion(form: ManualFormState): string {
  const answered = measured(form).map((measure) => answeredPlace(form, measure));
  return (form.questions.find((_, place) => !answered.includes(place)) ?? form.questions[0]).key;
}

export const emptyTask = (): TaskDraft => ({
  key: newKey("task"),
  title: "",
  description: "",
  minutes: "",
  materials: "",
  version: "",
  conditions: [],
});

/** A new condition, whose AI rule is kept and checked as in the others. */
export const emptyCondition = ([first]: ConditionDraft[] = []): ConditionDraft => ({
  key: newKey("condition"),
  name: "",
  from: null,
  control: false,
  ai: { tools: "", enforcement: first?.ai.enforcement ?? [], verification: first?.ai.verification ?? [] },
});
/** The conditions two factors make, named as in protocol/assignment.py `combined`. Each keeps its place, so its tasks
 * and AI rule stay with it. */
export const combined = (levels: string[], conditions: ConditionDraft[]): ConditionDraft[] =>
  [[0, 2], [0, 3], [1, 2], [1, 3]].map((pair, i) => ({
    ...(conditions[i] ?? emptyCondition(conditions)),
    name: pair.map((level) => levels[level].trim()).filter(Boolean).join(" + "),
  }));
export const emptyQuestion = (): QuestionDraft => ({ key: newKey("question"), text: "", from: null });

/** `chosen` with `value` in or out of it, in the order of `options`. */
export const withMeans = (chosen: string[], value: string, on: boolean, options: Record<string, string>): string[] =>
  Object.keys(options).filter((id) => (id === value ? on : chosen.includes(id)));

/** The lines of a field that takes one thing per line. */
export const lines = (typed: string) => [...new Set(typed.split("\n").map((line) => line.trim()).filter(Boolean))];

/** The AI rules as the server takes them, or null when none are set beyond which conditions work without AI. */
export function aiRulesToSave(v: Pick<ManualFormState, "aiRules" | "conditions" | "deviation" | "sensitivity">): NonNullable<ManualProtocolFields["aiAccess"]> | null {
  const stated =
    v.deviation !== "itt" ||
    v.conditions.some(({ control, ai }) => ai.enforcement.length > 0 || ai.verification.length > 0 || (!control && lines(ai.tools).length > 0));
  if (!v.aiRules || !stated) return null;
  const orNone = (means: string[]) => (means.length ? means : ["none"]);
  return {
    conditions: Object.fromEntries(
      v.conditions.map(({ name, control, ai }) => [
        name.trim(),
        { allowedTools: control ? [] : lines(ai.tools), enforcement: orNone(ai.enforcement), verification: orNone(ai.verification) },
      ]),
    ),
    deviationStrategy: v.deviation,
    // Only beside a deviation that needs it; keeping data in its condition is itself that analysis. Sent as false
    // too: the server keeps a saved value the request leaves out, so an unticked box has to say so.
    ...(v.deviation !== "itt" ? { sensitivityAnalysis: Boolean(v.sensitivity) } : {}),
  };
}

/** The form as it opens on a compiled protocol (or on nothing, for a new
 * study). `studyName` is the study's own name, which the form edits. */
export function formFromProtocol(
  protocol: Record<string, unknown> | undefined,
  { studyName = "" }: { studyName?: string } = {},
): ManualFormState {
  const p = protocol ?? {};
  const participants = record(p.participants);
  const session = record(p.session);
  const names = list(p.conditions).map(text).filter((name) => name.trim());
  const controls = new Set(list(p.controlConditions).map(text));
  const access = record(p.aiAccess);
  const policies = record(access.conditions);
  const conditions: ConditionDraft[] = names.map((name, index) => {
    const policy = record(policies[name]);
    return {
      key: `condition-${index}`,
      name,
      from: name,
      control: controls.has(name) || policy.aiAllowed === false,
      ai: {
        tools: list(policy.allowedTools).map(text).filter(Boolean).join("\n"),
        enforcement: list(policy.enforcement).map(text),
        verification: list(policy.verification).map(text),
      },
    };
  });
  // A study with one condition keeps it; a new one starts with two to compare.
  while (names.length !== 1 && conditions.length < LIMITS.conditions.min) conditions.push({ ...emptyCondition(), key: `condition-${conditions.length}` });
  const questions = list(p.researchQuestions)
    .map(record)
    .filter((rq) => text(rq.text))
    .map((rq, index) => ({ key: `question-${index}`, text: text(rq.text), from: text(rq.id) || null }));
  const tasks: TaskDraft[] = list(p.tasks).map((entry, index) => {
    const task = record(entry);
    return {
      key: text(task.id) || `task-${index}`,
      id: text(task.id) || undefined,
      title: text(task.title),
      description: text(task.description),
      minutes: typeof task.minutes === "number" ? String(task.minutes) : "",
      materials: text(task.materials),
      version: text(task.version),
      conditions: list(task.conditions).map(text).filter(Boolean),
    };
  });
  const questionnaires = questionnairesOf(p);
  const given = new Set(questionnaires.flatMap(measuresOf).map(({ id }) => id));
  /** What a measure is under in the form. */
  const keyOf = (measure: unknown) => typedList(measure) ?? (given.has(text(record(measure).id)) ? ownKey(text(record(measure).id)) : measureName(measure));
  // A task that names every condition runs in every condition, including one added here.
  for (const task of tasks) if (names.length && names.every((name) => task.conditions.includes(name))) task.conditions = [];
  return {
    title: studyName.trim() || text(record(p.study).title),
    questions: questions.length ? questions : [{ ...emptyQuestion(), key: "question-0" }],
    design: participants.design === "between-subjects" ? "between-subjects" : "within-subjects",
    groups: participants.groups === true,
    order: participants.design === "within-subjects" && participants.counterbalanced === false ? "fixed" : "balanced",
    ...(participants.design === "between-subjects" && participants.counterbalanced === true ? { taskOrder: "balanced" as const } : {}),
    each: text(participants.tasksPerCondition),
    olderSchedule: typeof p.protocolVersion === "number" && p.protocolVersion < 7,
    // A study with nothing chosen yet follows its measures, as in the chat.
    ...(Object.keys(record(p.instruments)).length
      ? { recorders: list(record(p.instruments).recorders).map(text).filter(Boolean), studyCode: usesStudyCode(record(p.instruments)) }
      : {}),
    conditions,
    levels: list(p.factors).length ? list(p.factors).flatMap(list).map(text) : undefined,
    split: participants.secondFactor === "between-subjects",
    mainAnswer: list(p.factors).length ? text(p.mainAnswer) || "all" : undefined,
    differ: text(p.conditionsDiffer),
    relate: relates(p),
    aiRules: controls.size > 0 || Object.keys(access).length > 0,
    deviation: text(access.deviationStrategy) || "itt",
    sensitivity: access.sensitivityAnalysis === true,
    participantDescription: text(participants.description),
    plannedParticipants: text(participants.planned),
    ethics: ethicsStated(p),
    places: list(participants.places).map(text).join("\n"),
    sessionMinutes: text(session.durationMinutes),
    // A compiled protocol already reflects later replacements and removals.
    measures: Array.isArray(p.measures)
      ? [...new Set(p.measures.filter((m) => !typedList(m)).map(keyOf).filter(Boolean))]
      : [],
    answers: Object.fromEntries(
      list(p.measures).flatMap((measure) => {
        const question = questions.find(({ from }) => from !== null && from === questionAnswered(p, measure));
        return question ? [[keyOf(measure), question.key]] : [];
      }),
    ),
    main: list(p.measures).filter((measure) => p.mainMeasure && record(measure).id === p.mainMeasure).map((measure) => (typedList(measure) ? measureName(measure) : keyOf(measure)))[0],
    questionnaires,
    results: resultsOf(p).map(({ name }) => name).join("\n"),
    areas: areasOf(p).join("\n"),
    tasks: tasks.length
      ? tasks
      : [{ ...emptyTask(), key: "task-0", description: text(session.taskDescription) }],
    other: "",
  };
}

/** The form's work laid over a draft someone else saved meanwhile, so saving
 * replaces it. What the newer draft no longer has becomes new: a condition
 * renamed there is matched to its new name, so its tasks stay with it.
 * `opened` holds the conditions of the draft the form was opened on. */
export function rebaseForm(form: ManualFormState, opened: string[], newer: Record<string, unknown>): ManualFormState {
  const latest = formFromProtocol(newer);
  const names = latest.conditions.map((c) => c.from);
  // Names that went and names that came, in order, are taken as renames.
  const gone = opened.filter((name) => !names.includes(name));
  const came = names.filter((name) => name !== null && !opened.includes(name));
  return {
    ...form,
    questions: form.questions.map((q) => (latest.questions.some((l) => l.from === q.from) ? q : { ...q, from: null })),
    conditions: form.conditions.map((c) => (c.from === null || names.includes(c.from) ? c : { ...c, from: came[gone.indexOf(c.from)] ?? null })),
    tasks: form.tasks.map((task) => {
      const same = latest.tasks.find((l) => l.id && l.id === task.id);
      return { ...task, id: same?.id, conditions: same?.conditions ?? [] };
    }),
  };
}

/** The current name of the condition a saved task named when the form opened,
 * or null when that condition was removed. */
export function currentConditionName(conditions: ConditionDraft[], origin: string): string | null {
  const match = conditions.find((c) => c.from === origin);
  return match ? match.name.trim() || null : null;
}

/** Tasks a condition can run: unrestricted ones, and those that named the
 * condition's original name. A new condition runs only unrestricted tasks. */
function eligibleTasks(tasks: TaskDraft[], condition: ConditionDraft): TaskDraft[] {
  return tasks.filter((task) => !task.conditions.length || (condition.from !== null && task.conditions.includes(condition.from)));
}

const gcd = (a: number, b: number): number => (b ? gcd(b, a % b) : a);

type Schedule = Pick<ManualFormState, "tasks" | "conditions" | "design" | "each" | "olderSchedule" | "split">;

/** How many conditions each person works under. */
export const conditionsEach = ({ design, conditions, split }: Pick<Schedule, "design" | "conditions" | "split">) =>
  design === "between-subjects" ? 1 : conditions.length / (split ? 2 : 1);

/** How many tasks a person can be given under each condition without repeating one. */
export const mostEach = (form: Pick<Schedule, "design" | "tasks" | "conditions" | "split">) =>
  Math.floor(form.tasks.length / Math.max(1, conditionsEach(form)));

/** The orders the server deals tasks in (protocol/assignment.py, `_balanced_orders`). A reversed row holds the same
 * tasks at its start only when all are used, so odd numbers need both directions. */
function taskOrders(n: number): number[][] {
  const first = Array.from({ length: n }, (_, step) => (step % 2 ? (step + 1) / 2 : (n - step / 2) % n));
  const rows = first.map((_, row) => first.map((item) => (item + row) % n));
  return n % 2 ? [...rows, ...rows.map((row) => [...row].reverse())] : rows;
}

/** The most task minutes any one participant is assigned, or null when some
 * condition has no task it can run. */
export function longestSchedule(state: Schedule): number | null {
  if (state.split) {
    const each = [0, 1].map((level) => longestSchedule({ ...state, split: false, olderSchedule: false, conditions: state.conditions.filter((_, i) => i % 2 === level) }));
    return each.some((minutes) => minutes === null) ? null : Math.max(...each.map(Number));
  }
  const named = state.conditions.filter((c) => c.name.trim());
  if (!named.length || !state.tasks.length) return 0;
  const minutes = (task: TaskDraft) => {
    const value = Number(task.minutes);
    return Number.isInteger(value) && value > 0 ? value : 0;
  };
  const eligible = named.map((condition) => eligibleTasks(state.tasks, condition));
  if (eligible.some((options) => !options.length)) return null;
  const each = Number(state.each) || 0;
  const sum = (tasks: TaskDraft[]) => tasks.reduce((total, task) => total + minutes(task), 0);
  const longest = (tasks: TaskDraft[], count: number) => sum([...tasks].sort((a, b) => minutes(b) - minutes(a)).slice(0, count));
  if (state.design === "between-subjects" && each) {
    return Math.max(...eligible.map((options) => Math.max(...taskOrders(options.length).map((row) => sum(row.slice(0, each).map((i) => options[i]))))));
  }
  if (state.design === "within-subjects" && (each || !state.olderSchedule)) {
    const count = named.length * (each || 1);
    if (state.tasks.length < count || eligible.some((options) => options.length < state.tasks.length))
      return eligible.reduce((total, options) => total + longest(options, each || 1), 0);
    return Math.max(...taskOrders(state.tasks.length).map((row) => sum(row.slice(0, count).map((i) => state.tasks[i]))));
  }
  if (state.design === "between-subjects") {
    return Math.max(...eligible.map((options) => options.reduce((sum, task) => sum + minutes(task), 0)));
  }
  let maximum = 0;
  // Assignments repeat after this many participants; the product of the list
  // lengths would be millions of rounds with six conditions.
  const cycle = eligible.reduce((lcm, { length }) => (lcm * length) / gcd(lcm, length), 1);
  for (let participant = 0; participant < cycle; participant++) {
    const total = eligible.reduce((sum, options, index) => sum + minutes(options[(participant + index) % options.length]), 0);
    maximum = Math.max(maximum, total);
  }
  return maximum;
}

const inRange = (raw: string, min: number, max: number) => {
  const n = Number(raw);
  return raw.trim() !== "" && Number.isInteger(n) && n >= min && n <= max;
};

export const minParticipants = ({ design, conditions }: Pick<ManualFormState, "design" | "conditions">) =>
  design === "between-subjects" && conditions.length > 1 ? Math.max(6, conditions.length) : 4;

/** Field ids, shared by the form and its error summary. Kept stable: the
 * regression scripts address fields by them. */
export const fieldId = {
  title: "manual-title",
  question: (i: number) => `manual-rq-${i}`,
  design: "manual-design",
  order: "manual-order",
  taskOrder: "manual-task-order",
  each: "manual-each",
  from: (questionnaire: string) => `manual-from-${questionnaire}`,
  condition: (i: number) => `manual-condition-${i}`,
  level: (i: number) => `manual-level-${i}`,
  second: "manual-second-factor",
  aiRules: "manual-h-rules",
  ruleDetails: "manual-rule-details",
  aiTools: (i: number) => `manual-ai-tools-${i}`,
  deviation: "manual-ai-deviation",
  participants: "manual-participants",
  planned: "manual-planned",
  ethics: "manual-ethics",
  places: "manual-places",
  minutes: "manual-minutes",
  taskDescription: (i: number) => (i === 0 ? "manual-task" : `manual-task-desc-${i}`),
  taskTitle: (i: number) => `manual-task-title-${i}`,
  taskMinutes: (i: number) => `manual-task-minutes-${i}`,
  taskMaterials: (i: number) => `manual-task-materials-${i}`,
  taskVersion: (i: number) => `manual-task-version-${i}`,
  schedule: "manual-task-minutes-summary",
  measures: "manual-outcomes",
  measure: (construct: string) => `manual-measure-${construct.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")}`,
  other: "manual-other-outcomes",
  questionnaires: "manual-h-questionnaires",
  questionnaire: (i: number) => `manual-questionnaire-${i}`,
  results: "manual-results",
  resultsAnswer: "manual-results-answer",
  areas: "manual-areas",
  areasAnswer: "manual-areas-answer",
  main: "manual-main-measure",
  mainAnswer: "manual-main-question",
  differ: "manual-differ",
  recorders: "manual-recorders",
} as const;

export const levelLabel = (i: number) => `${i < 2 ? "First" : "Second"} factor, level ${(i % 2) + 1}`;

/** Every problem the form can find without the measure catalogue, in form order. */
export function validateManualProtocol(v: ManualFormState): ManualProblem[] {
  const out: ManualProblem[] = [];
  const add = (id: string, label: string, message: string) => out.push({ id, label, message });

  const title = v.title.trim();
  if (title.length < LIMITS.title.min || title.length > LIMITS.title.max)
    add(fieldId.title, "Study name", `Enter a study name of ${LIMITS.title.min} to ${LIMITS.title.max} characters.`);
  const questions = new Set<string>();
  v.questions.forEach((q, i) => {
    const value = q.text.trim();
    const label = v.questions.length > 1 ? `Research question ${i + 1}` : "Research question";
    if (value.length < 10 || value.length > 500) add(fieldId.question(i), label, "Write the question in 10 to 500 characters.");
    else if (questions.has(value.toLowerCase())) add(fieldId.question(i), label, "Each research question must be different.");
    questions.add(value.toLowerCase());
  });

  const names = new Set<string>();
  const [fields, what, most] = v.levels ? [v.levels, "level", LIMITS.level] as const : [v.conditions.map((c) => c.name), "condition", 80] as const;
  fields.forEach((name, i) => {
    const value = name.trim();
    const label = v.levels ? levelLabel(i) : `Condition ${i + 1}`;
    if (!value) add(fieldId[what](i), label, `Name this ${what}.`);
    else if (value.length > most) add(fieldId[what](i), label, `Use ${most} characters or fewer.`);
    else if (names.has(value.toLowerCase())) add(fieldId[what](i), label, `Each ${what} needs a different name.`);
    names.add(value.toLowerCase());
  });

  const who = v.participantDescription.trim();
  if (who.length < 2 || who.length > 240) add(fieldId.participants, "Who takes part", "Describe who takes part, for example their role and experience.");
  const min = minParticipants(v);
  if (!inRange(v.plannedParticipants, min, 1000))
    add(
      fieldId.planned,
      "Planned participants",
      v.design === "between-subjects" && v.conditions.length > 1
        ? `Enter a whole number from ${min} to 1000. This between-subjects study needs at least ${min}.`
        : `Enter a whole number from ${min} to 1000.`,
    );

  const places = lines(v.places ?? "");
  if (places.length > LIMITS.places.count) add(fieldId.places, "Places", `Name up to ${LIMITS.places.count} places.`);
  else if (places.some((name) => name.length > LIMITS.places.length)) add(fieldId.places, "Places", `Use ${LIMITS.places.length} characters or fewer for each place.`);

  if (!inRange(v.sessionMinutes, 15, 1440)) add(fieldId.minutes, "Visit length", "Enter minutes from 15 to 1440.");
  if (!v.tasks.length) add(fieldId.schedule, "Tasks", "Keep at least one task in the study.");
  v.tasks.forEach((task, i) => {
    const label = v.tasks.length > 1 ? `Task ${i + 1}` : "Task";
    const description = task.description.trim();
    if (description.length < 8 || description.length > 5000)
      add(fieldId.taskDescription(i), `${label}: what participants do`, "Describe what participants do in 8 to 5,000 characters.");
    if (task.title.trim().length > 80) add(fieldId.taskTitle(i), `${label}: name`, "Use 80 characters or fewer.");
    if (task.minutes && !inRange(task.minutes, 1, 1440))
      add(fieldId.taskMinutes(i), `${label}: expected time`, "Enter a whole number of minutes from 1 to 1440.");
    if (task.conditions.length && task.conditions.every((origin) => currentConditionName(v.conditions, origin) === null))
      add(fieldId.taskDescription(i), label, "This task ran only in a condition you removed. Remove the task, or undo removing the condition.");
  });

  const schedule = longestSchedule(v);
  const session = Number(v.sessionMinutes);
  if (schedule === null) {
    const without = v.conditions.filter((c) => c.name.trim() && !eligibleTasks(v.tasks, c).length).map((c) => `“${c.name.trim()}”`);
    add(fieldId.schedule, "Tasks", `${without.join(" and ")} ${without.length === 1 ? "has" : "have"} no task. Add a task that runs in every condition.`);
  } else if (Number.isInteger(session) && session >= 15 && schedule > session) {
    add(
      fieldId.schedule,
      "Task time",
      `The tasks take up to ${schedule} minutes, longer than the ${session}-minute visit. Shorten a task or lengthen the visit.`,
    );
  }

  const results = lines(v.results ?? "");
  const areas = lines(v.areas ?? "");
  if (!outcomesOf(v).length) add(fieldId.measures, "Measures", "Choose at least one measure, or write a result that you enter.");
  else if (v.relate && outcomesOf(v).length < 2) add(fieldId.measures, "Measures", "Choose a second measure, to relate to the first.");
  v.questionnaires.forEach((survey, i) => {
    if (v.questionnaires.findIndex(({ title }) => title === survey.title) < i) add(fieldId.questionnaire(i), "Questionnaires", `Two questionnaires are called “${survey.title}”. Rename one.`);
  });
  if (results.length > LIMITS.results.count || results.some((result) => result.length > LIMITS.results.length))
    add(fieldId.results, "Results you enter", `Write up to ${LIMITS.results.count} results of up to ${LIMITS.results.length} characters.`);
  if (areas.length > LIMITS.results.count || areas.some((area) => area.length > LIMITS.results.length))
    add(fieldId.areas, "Areas you draw", `Write up to ${LIMITS.results.count} areas of up to ${LIMITS.results.length} characters.`);
  return out;
}

/* ---- Unsaved work, kept per study in this browser ---- */

interface SavedForm {
  state: ManualFormState;
  baseCompilationId: string | null;
  /** The study name and conditions the form was opened on. */
  opened: { title: string; conditions: string[] };
}

const storageKey = (studyId: string) => `studyloop:protocol-form:${studyId}`;

function isState(value: unknown): value is ManualFormState {
  const v = record(value);
  return (
    typeof v.title === "string" &&
    Array.isArray(v.questions) &&
    Array.isArray(v.conditions) &&
    Array.isArray(v.tasks) &&
    Array.isArray(v.measures) &&
    Array.isArray(v.questionnaires) &&
    (v.order === "balanced" || v.order === "fixed") &&
    (v.design === "within-subjects" || v.design === "between-subjects")
  );
}

export function readSavedForm(studyId: string): SavedForm | null {
  try {
    const raw = localStorage.getItem(storageKey(studyId));
    if (!raw) return null;
    const parsed = record(JSON.parse(raw));
    if (!isState(parsed.state)) return null;
    const opened = record(parsed.opened);
    return {
      // What an earlier version of the form didn't have yet.
      state: { ...formFromProtocol(undefined), ...parsed.state },
      baseCompilationId: typeof parsed.baseCompilationId === "string" ? parsed.baseCompilationId : null,
      opened: { title: text(opened.title), conditions: list(opened.conditions).map(text) },
    };
  } catch {
    return null;
  }
}

export function writeSavedForm(studyId: string, saved: SavedForm): void {
  try {
    localStorage.setItem(storageKey(studyId), JSON.stringify(saved));
  } catch {
    // Private windows and full storage: the form still works, it just isn't kept.
  }
}

export function clearSavedForm(studyId: string): void {
  try {
    localStorage.removeItem(storageKey(studyId));
  } catch {
    // Nothing to clear.
  }
}

/** Two forms say the same thing (keys and whitespace-only differences aside). */
export function sameForm(a: ManualFormState, b: ManualFormState): boolean {
  const plain = (s: ManualFormState) =>
    JSON.stringify({
      ...s,
      other: s.other.trim(),
      results: s.results?.trim() ?? "",
      areas: s.areas?.trim() ?? "",
      answers: measured(s).map((measure) => answeredPlace(s, measure)),
      main: mainOf(s),
      mainAnswer: mainAnswerOf(s),
      relate: s.relate === true,
      taskOrder: s.taskOrder ?? "fixed",
      questions: s.questions.map(({ text, from }) => ({ text, from })),
      conditions: s.conditions.map(({ name, from, control, ai }) => ({ name, from, control, ai })),
      tasks: s.tasks.map((task) => ({ ...task, key: undefined })),
    });
  return plain(a) === plain(b);
}
