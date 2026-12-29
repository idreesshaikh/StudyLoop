import { recipeLabel } from "./recipeLabels.ts";
import { differs, languagesOf, points, questionsOf, STATEMENTS, untranslated, wordsIn, type Survey } from "../questionnaire/model.ts";
import { languageName } from "../questionnaire/words.ts";
import { AI_DEVIATIONS, RESULTS, areaMeasure, areasOf, ethicsStated, questionAnswered, questionnairesOf, relates, resultsOf, typedList } from "./manualProtocol.ts";
import { count } from "./sessionReview.ts";
import { answerLabel, conditionLabel, conditionName, CORRELATIONAL, EXISTING_GROUPS, inWords, measureLabel, NO_COMPARISON, TWO_FACTORS, upperFirst } from "./uiText.ts";

/* The compiled protocol (CompileResult.protocol) as short lines a researcher
 * can read. A key this module doesn't know falls back to its name and value,
 * so a schema addition never silently disappears. */

export function asArray(v: unknown): unknown[] {
  return Array.isArray(v) ? v : [];
}

export function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};
}

function asString(v: unknown): string {
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return "";
}

/* "controlConditions" reads "Control conditions" and "aiAccess" "AI access":
 * sentence case, like every other heading in the review. */
const KEY_ACRONYMS = new Set(["ai", "id", "ids", "rq", "sd", "url", "llm", "ide"]);
function humanizeKey(key: string): string {
  const words = key
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[-_]+/g, " ")
    .trim()
    .split(/\s+/)
    .map((word, i) => {
      const lower = word.toLowerCase();
      if (KEY_ACRONYMS.has(lower)) return lower === "ids" ? "IDs" : lower.toUpperCase();
      return i === 0 ? upperFirst(word) : lower;
    });
  return words.join(" ");
}

/** Recursively renders any JSON value into one readable line  -  used for
 * instrument configs and any section this module doesn't know about yet. */
function describeValue(v: unknown): string {
  if (v == null) return "";
  if (Array.isArray(v)) return v.map(describeValue).filter(Boolean).join(", ");
  if (typeof v === "object") {
    return Object.entries(v as Record<string, unknown>)
      .map(([k, val]) => `${humanizeKey(k)}: ${describeValue(val)}`)
      .filter(Boolean)
      .join(", ");
  }
  return String(v);
}

/* One name per instrument, whatever spelling the id arrives in
 * (agentCapture, agent-capture, agent_capture). */
const INSTRUMENT_LABELS: Record<string, string> = {
  studycode: "StudyCode",
  metrics: "Code metrics",
  agentcapture: "Coding agents",
  taskharness: "Test runs",
};
/** StudyGaze's own recorders (protocol/capture.py RECORDERS). Any other name is a recorder's own. */
export const STUDYGAZE_RECORDERS: Record<string, { label: string; records: string }> = {
  screen: { label: "Screen", records: "A video of the whole screen." },
  gaze: { label: "Eye tracking", records: "Where participants look. Needs a Tobii eye tracker." },
  browser: { label: "Browser", records: "Pages, clicks and typing on the study’s websites." },
  intellij: { label: "JetBrains IDE", records: "Edits, and the code looked at. Needs a Tobii eye tracker." },
  agents: { label: "Coding agents", records: "Prompts and tool use of Claude Code and Codex." },
};
/** What a study records, by name, in the form's order: StudyGaze's recorders, which always bring the screen video, then the rest. */
export function recordedNames(instruments: Record<string, unknown>): string[] {
  const { recorders, surveys, ...own } = instruments;
  const named = asArray(recorders).map(asString).filter(Boolean);
  if (!named.includes("screen") && named.some((name) => name in STUDYGAZE_RECORDERS)) named.push("screen");
  const known = Object.keys(STUDYGAZE_RECORDERS);
  const first = known.filter((name) => named.includes(name)).map((name) => STUDYGAZE_RECORDERS[name].label);
  const asked = asArray(surveys).map(asRecord);
  return [
    ...first,
    ...named.filter((name) => !known.includes(name)),
    ...Object.keys(own).map((name) => instrumentLabel(name) ?? humanizeKey(name)),
    ...(asked.some(({ answeredBy }) => !answeredBy) ? ["Questionnaires"] : []),
    ...(asked.some(({ id }) => id === RESULTS) ? ["Results you enter"] : []),
  ];
}
const ASKED: Record<Survey["timing"], string> = {
  "before-study": "once before the first session",
  "pre-task": "before each session",
  "during-task": "during each session",
  "post-task": "after each session",
  "after-study": "once after the last session",
  "each-picture": "after each picture",
};
/** What a questionnaire asks, and when: "10 questions, after each session". With `words`, a short one is told by its questions. */
export function questionnaireText(survey: Survey, tasks: { id: string; name: string }[], words = false): string {
  const asked = tasks.filter(({ id }) => survey.tasks?.includes(id));
  const questions = questionsOf(survey);
  const languages = languagesOf(survey);
  const scales = new Set(questions.map(({ scale }) => JSON.stringify(scale)));
  const { scale } = questions[0] ?? {};
  return [
    words && questions.length <= 3 ? inWords(questions.map(({ text }) => `“${text}”`)) : count(questions.length, "question"),
    survey.minutes ? `${count(survey.minutes, "minute")} into each session` : survey.minutes === 0 ? "as soon as each session starts" : ASKED[survey.timing],
    ...(words && questions.length <= 3 && scale && scales.size === 1
      ? [points(scale).length === 2 ? `answered with “${scale.lowLabel}” or “${scale.highLabel}”` : `answered from ${scale.min} (${scale.lowLabel}) to ${scale.max} (${scale.highLabel})`]
      : []),
    ...(survey.conditions ? [`in ${inWords(survey.conditions.map(conditionLabel))}`] : []),
    ...(differs(survey) ? ["with texts that differ by condition"] : []),
    ...(asked.length && asked.length < tasks.length ? [`with ${inWords(asked.map(({ name }) => `“${name}”`))}`] : []),
    ...(languages.length > 1 ? [`in ${inWords(languages.map((language, i) => {
      const left = words || !i ? 0 : untranslated(survey, language).length;
      return `${languageName(language)}${left ? ` (${count(left, "text")} left)` : ""}`;
    }))}`] : []),
  ].join(", ");
}

function instrumentLabel(id: string): string | undefined {
  return INSTRUMENT_LABELS[id.toLowerCase().replace(/[-_\s]+/g, "")];
}

const eachText = (count: number) => `${count} task${count === 1 ? "" : "s"} per condition`;

function comparableTaskText(text: string): string {
  return text.trim().replace(/[.!?]+$/, "").toLowerCase();
}

function measureConstruct(entry: unknown): string {
  if (typeof entry === "string") return entry;
  const measure = asRecord(entry);
  return asString(measure.construct) || asString(measure.id);
}

const ENFORCEMENT: Record<string, string> = {
  instruction: "instructions to participants",
  "locked-environment": "a computer that blocks other tools",
  "screen-recording": "screen recording",
  proctor: "someone in the room or on the call",
};
/* What a check can say, never that it confirms AI was not used. */
const VERIFICATION: Record<string, string> = {
  "self-report": "asking participants",
  "ide-telemetry": "StudyCode’s recording (can miss AI use)",
  "agent-hooks": "coding agents’ logs",
  "screen-recording": "screen recording",
  proctor: "someone watching",
};

/** The AI rules: a line per condition, then what happens to the data of
 * someone who breaks them. */
function aiRules(protocol: Record<string, unknown>): ReviewItem[] {
  const access = asRecord(protocol.aiAccess);
  const policies = asRecord(access.conditions);
  const means = (value: unknown, words: Record<string, string>) =>
    inWords(asArray(value).map(asString).filter((id) => id && id !== "none").map((id) => words[id] ?? id));
  const names = Object.keys(policies).length ? asArray(protocol.conditions).map(asString).filter(Boolean) : [];
  const items: ReviewItem[] = names.map((name) => {
    if (!policies[name]) return { label: conditionName(name), text: "No rule set" };
    const policy = asRecord(policies[name]);
    const tools = asArray(policy.allowedTools).map(asString).filter(Boolean).join(", ");
    const enforced = means(policy.enforcement, ENFORCEMENT);
    const checked = means(policy.verification, VERIFICATION);
    return {
      label: conditionName(name),
      text: policy.aiAllowed !== true ? "No AI tools" : tools ? `AI tools allowed: ${tools}` : "Any AI tool allowed",
      written: true,
      detail: `${enforced ? `Enforced by ${enforced}` : "Not enforced"}, ${checked ? `checked by ${checked}` : "not checked"}`,
    };
  });
  const deviation = asString(access.deviationStrategy);
  if (deviation) {
    items.push({
      label: "If someone breaks the rules",
      text: AI_DEVIATIONS.find((option) => option.value === deviation)?.label ?? deviation,
      detail: [
        deviation === "itt" ? "" : "StudyLoop doesn’t do this for you: its analyses go by the condition participants were given.",
        access.sensitivityAnalysis === true ? "A second analysis is planned to show how much this choice matters." : "",
      ].filter(Boolean).join(" ") || undefined,
    });
  }
  return items;
}

/** A design id as a name: "design: within-subjects" -> "Within-subjects". */
export function designLabel(value: string): string {
  const id = value.replace(/^\s*design\s*:\s*/i, "").trim();
  const m = /^(within|between|mixed)-subjects?(?:[-\s](.+))?$/i.exec(id);
  if (m) {
    const head = `${upperFirst(m[1].toLowerCase())}-subjects`;
    return m[2] ? `${head} ${m[2].replace(/[-_]+/g, " ")}` : head;
  }
  return upperFirst(id.replace(/[-_]+/g, " "));
}

/* ---- The review: the protocol in the form's order, what changed, and what
 * a template left to fill in. Everything is computed from the structured
 * protocol, never from its YAML text. ---- */

interface ReviewItem {
  /** What the line is, e.g. "Condition 1"; absent for plain list items. */
  label?: string;
  text: string;
  /** Text the researcher wrote: shown with its own direction. */
  written?: boolean;
  /** Quiet second line: time, conditions, materials. */
  detail?: string;
}

export interface ReviewSection {
  id: string;
  heading: string;
  items: ReviewItem[];
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function sameList(a: string[], b: string[]) {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

const factorsOf = (protocol: Record<string, unknown>) => asArray(protocol.factors).map((levels) => asArray(levels).map(asString));

/** The protocol's facts a researcher chose, in the form's terms. */
function facts(protocol: Record<string, unknown>) {
  const participants = asRecord(protocol.participants);
  const session = asRecord(protocol.session);
  const conditions = asArray(protocol.conditions).map(asString).filter(Boolean);
  return {
    title: asString(asRecord(protocol.study).title).trim(),
    questions: asArray(protocol.researchQuestions).map((rq) => asString(asRecord(rq).text).trim()).filter(Boolean),
    design: participants.groups === true ? EXISTING_GROUPS : asString(participants.design),
    counterbalanced: participants.counterbalanced,
    each: typeof participants.tasksPerCondition === "number" ? participants.tasksPerCondition : null,
    conditions,
    factors: factorsOf(protocol),
    split: asString(participants.secondFactor) !== "",
    // Which of the three answers the conclusion rests on, if one was named.
    asked: factorsOf(protocol).length && asString(protocol.mainAnswer)
      ? answerLabel(asString(protocol.mainAnswer), factorsOf(protocol), asString(participants.secondFactor) !== "")
      : "",
    differ: asString(protocol.conditionsDiffer).trim(),
    controls: asArray(protocol.controlConditions).map(asString).filter((c) => conditions.includes(c)),
    who: asString(participants.description).trim(),
    planned: typeof participants.planned === "number" ? participants.planned : null,
    ethics: ethicsStated(protocol),
    places: inWords(asArray(participants.places).map(asString)),
    minutes: typeof session.durationMinutes === "number" ? session.durationMinutes : null,
    sessionTask: asString(session.taskDescription).trim(),
    tasks: asArray(protocol.tasks).map((entry, index) => {
      const task = asRecord(entry);
      return {
        id: asString(task.id) || `#${index}`,
        title: asString(task.title).trim(),
        description: asString(task.description).trim(),
        minutes: typeof task.minutes === "number" ? task.minutes : null,
        materials: asString(task.materials).trim(),
        version: asString(task.version).trim(),
        conditions: asArray(task.conditions).map(asString).filter(Boolean),
      };
    }),
    measures: asArray(protocol.measures).map(measureConstruct).filter(Boolean),
    answers: Object.fromEntries(asArray(protocol.measures).map((m) => [measureConstruct(m), questionAnswered(protocol, m)])),
    main: measureConstruct(asArray(protocol.measures).find((m) => protocol.mainMeasure && asRecord(m).id === protocol.mainMeasure)),
    questionIds: asArray(protocol.researchQuestions).map((rq) => asString(asRecord(rq).id)),
    relates: relates(protocol),
    questionnaires: questionnairesOf(protocol),
    entered: resultsOf(protocol).map(({ name, highest }) => ({ name, how: highest === 1 ? "yes or no" : highest < 100_000 ? `0 to ${highest.toLocaleString("en")}` : "a number" })),
    areas: areasOf(protocol).map(areaMeasure),
  };
}

type Facts = ReturnType<typeof facts>;
type TaskFacts = Facts["tasks"][number];

/** How many of the tasks somebody with one condition does, or in which order they do all of them. */
function tasksText(f: Facts): string {
  if (f.each && f.each < f.tasks.length) return `, ${f.each} task${f.each === 1 ? "" : "s"} per participant`;
  return f.tasks.length > 1 && typeof f.counterbalanced === "boolean" ? `, tasks in ${f.counterbalanced ? "a balanced" : "the same"} order` : "";
}

function designText(f: Facts): string {
  if (f.conditions.length === 1) return `${f.relates ? CORRELATIONAL : NO_COMPARISON}${tasksText(f)}`;
  if (!f.design) return "";
  if (f.factors.length) {
    const [first, second] = f.factors;
    const does = f.split ? first.join(" and ") : "all four combinations";
    const group = !f.split ? "" : `, and ${f.design === EXISTING_GROUPS ? "belongs to one group already" : "is in one group, drawn at random"}: ${second.join(" or ")}`;
    return `${TWO_FACTORS}: each participant does ${does}, in ${f.counterbalanced ? "a balanced" : "the same"} order${f.each ? `, ${eachText(f.each)}` : ""}${group}`;
  }
  // The method's name, and what it means for a participant.
  const every = f.conditions.length === 2 ? "both conditions" : "every condition";
  const order = typeof f.counterbalanced === "boolean" ? `, in ${f.counterbalanced ? "a balanced" : "the same"} order` : "";
  const does = { "within-subjects": `: each participant does ${every}${order}`, "between-subjects": ": each participant does one condition, drawn at random" }[f.design] ?? "";
  return `${designLabel(f.design)}${does}${f.design === "within-subjects" ? (f.each ? `, ${eachText(f.each)}` : "") : tasksText(f)}`;
}

/** What the analysis compares. An analysis no measure names is said by its own name. */
function analysisTexts(f: Facts, protocol: Record<string, unknown>): string[] {
  const measured = asArray(protocol.measures).map((m) => asString(asRecord(m).analysisRecipe));
  const planned = [...new Set(asArray(protocol.analysisPlan).flatMap((entry) => asArray(asRecord(entry).recipes)).map(asString))].filter(Boolean);
  const own = planned.filter((recipe) => !measured.includes(recipe));
  const names = f.conditions.map(conditionName);
  const pairs = f.factors.map((levels) => levels.map(conditionName).join(" against "));
  const compared = pairs.length
    ? `${pairs.join(", ")}, and whether one difference depends on the other`
    : names.length > 2 ? `all ${names.length} conditions, then each pair` : names.length === 2 ? names.join(" against ") : "described, not compared";
  if (f.relates) return ["Each other measure is related to the main one, over people"];
  return [...(own.length < planned.length && names.length ? [`Each measure: ${compared}`] : []), ...own.map(recipeLabel)];
}

/** The number of the question a measure answers, in a study with several; otherwise 0. */
const answeredBy = (f: Facts, measure: string) => (f.questions.length > 1 ? f.questionIds.indexOf(f.answers[measure]) + 1 : 0);
const measureText = (f: Facts, measure: string) => `${measureLabel(measure)}${f.main === measure ? " (main measure)" : ""}`;
const answersText = (f: Facts, measure: string) => (answeredBy(f, measure) ? `Answers research question ${answeredBy(f, measure)}` : undefined);

const taskName = (task: TaskFacts) => task.title || task.description;

/** The conditions a task runs in, when that is fewer than all of them. */
function runsIn(task: TaskFacts, conditions: string[]): string {
  const limited = task.conditions.filter((c) => conditions.includes(c));
  if (!task.conditions.length || (limited.length === conditions.length && conditions.length > 0)) return "";
  return limited.length ? `Runs in ${limited.map(conditionLabel).join(" and ")}` : "Runs in no condition";
}

/** The protocol in the order of the form: study, design and conditions, participants,
 * tasks, measures, AI rules. Empty sections are left out. */
export function reviewSections(protocol: Record<string, unknown>): ReviewSection[] {
  const f = facts(protocol);
  const sections: ReviewSection[] = [
    {
      id: "study",
      heading: "Study",
      items: [
        ...(f.title ? [{ label: "Study name", text: f.title, written: true }] : []),
        ...f.questions.map((text, i) => ({
          label: f.questions.length > 1 ? `Research question ${i + 1}` : "Research question",
          text,
          written: true,
        })),
      ],
    },
    {
      id: "design",
      heading: "Design and conditions",
      items: [
        ...(designText(f) ? [{ label: "Design", text: designText(f) }] : []),
        ...(f.asked ? [{ label: "Main question", text: f.asked }] : []),
        ...f.conditions.map((name, i) => ({
          label: `Condition ${i + 1}`,
          text: conditionName(name),
          written: true,
          detail: f.controls.includes(name) ? "Participants work without AI" : undefined,
        })),
        ...(f.differ ? [{ label: "How they differ", text: f.differ, written: true }] : []),
      ],
    },
    {
      id: "participants",
      heading: "Participants",
      items: [
        ...(f.who ? [{ label: "Who takes part", text: f.who, written: true }] : []),
        ...(f.planned !== null ? [{ label: "Planned", text: plural(f.planned, "participant") }] : []),
        ...(f.ethics ? [{ label: "Ethics approval", text: f.ethics, written: true }] : []),
        ...(f.places ? [{ label: "Places", text: f.places, written: true }] : []),
      ],
    },
    {
      id: "tasks",
      heading: "Tasks",
      items: [
        ...(f.minutes !== null ? [{ label: "Visit length", text: `${f.minutes} minutes` }] : []),
        ...(f.tasks.length
          ? f.tasks.map((task, i) => {
              const more = task.title && task.description && comparableTaskText(task.description) !== comparableTaskText(task.title) ? task.description.trim() : "";
              const facts = [
                task.minutes !== null ? `${task.minutes} min` : "",
                runsIn(task, f.conditions),
                task.materials ? `Materials: ${task.materials}` : "",
                task.version ? `Version: ${task.version}` : "",
              ].filter(Boolean).join(", ");
              return {
                label: f.tasks.length > 1 ? `Task ${i + 1}` : "Task",
                text: taskName(task),
                written: true,
                detail: [more && facts && !/[.!?]$/.test(more) ? `${more}.` : more, facts].filter(Boolean).join(" ") || undefined,
              };
            })
          : f.sessionTask
            ? [{ label: "Task", text: f.sessionTask, written: true }]
            : []),
      ],
    },
    {
      id: "measures",
      heading: "Measures",
      items: [
        ...f.measures.map((m) => {
          const entered = f.entered.find(({ name }) => name === m);
          return { text: measureText(f, m), detail: [entered && `You enter it for each session, ${entered.how}`, f.areas.includes(m) && "You draw the area in StudyGaze", answersText(f, m)].filter(Boolean).join(". ") || undefined };
        }),
        ...(f.questions.length > 1 && f.questionIds.length === f.questions.length
          ? f.questionIds.flatMap((id, i) => (Object.values(f.answers).includes(id) ? [] : [{ text: `No measure answers research question ${i + 1}` }]))
          : []),
      ],
    },
    { id: "questionnaires", heading: "Questionnaires", items: f.questionnaires.map((survey) => ({ text: survey.title, detail: upperFirst(questionnaireText(survey, f.tasks.map(({ id, title }) => ({ id, name: title })), true)) })) },
    { id: "ai", heading: "AI rules", items: aiRules(protocol) },
  ];
  return sections.filter((section) => section.items.length > 0);
}

/** One part of the plan as it stands beside the chat. */
export interface PlanRow {
  id: string;
  label: string;
  /** What it says. `why` is there when the assistant chose it: its reason, or "". */
  values: { texts: string[]; why?: string }[];
  /** What the part is for, while it is open. */
  open: string;
}

/** The plan in the order a study is read. `suggested` holds the parts the assistant chose. */
export function planRows(protocol: Record<string, unknown>, suggested: Record<string, string> = {}): PlanRow[] {
  const f = facts(protocol);
  const minutes = (task: TaskFacts) => (task.minutes ? `, ${task.minutes} min` : "");
  // The conversation's own questions stand in their words, not under the name of their measure.
  const statements = f.questionnaires.filter(({ id }) => id === STATEMENTS).flatMap(questionsOf);
  const own = asArray(protocol.measures).map(asRecord).filter(typedList).map(measureConstruct);
  const measures = asArray(protocol.measures).map(asRecord).filter(({ id }) => !(statements.length && id === STATEMENTS)).map(measureConstruct).filter(Boolean);
  // The main one has a row of its own, before the others.
  const main = measures.length + statements.length > 1 ? f.main : "";
  const rest = measures.filter((name) => name !== main);
  const row = (id: string, label: string, open: string, ...values: [texts: string[], fields?: string[]][]): PlanRow => ({
    id,
    label,
    open,
    values: values
      .map(([texts, fields = []]) => ({ texts: texts.filter(Boolean), why: fields.map((field) => suggested[field]).find((why) => why !== undefined) }))
      .filter(({ texts }) => texts.length)
      // Values without a reason of their own read as one list.
      .reduce<PlanRow["values"]>((all, value) => {
        const last = all.at(-1);
        return last && last.why === undefined && value.why === undefined
          ? [...all.slice(0, -1), { texts: [...last.texts, ...value.texts] }]
          : [...all, value];
      }, []),
  });
  return [
    row("question", f.questions.length > 1 ? "Research questions" : "Research question", "What the study should find out.", [f.questions, ["researchQuestions"]]),
    row("conditions", f.conditions.length === 1 ? "Condition" : "Conditions", "What you compare, such as two designs.", [f.conditions.map(conditionName), ["conditions"]]),
    row("design", "Design", "Whether each person works in every condition or in one.", [[f.conditions.length ? designText(f) : ""], ["design"]]),
    ...(f.asked ? [row("asked", "Main question", "", [[f.asked]])] : []),
    row("participants", "Participants", "Who takes part, and how many.",
      [[f.planned ? plural(f.planned, "participant") : ""], ["plannedParticipants"]],
      [[upperFirst(f.who)], ["participantDescription"]],
      [[f.places]]),
    row("tasks", f.tasks.length === 1 ? "Task" : "Tasks", "What each person does.",
      [f.tasks.length ? f.tasks.map((task) => taskName(task) + minutes(task)) : [f.sessionTask], ["tasks"]]),
    ...(main ? [row("main", "Main measure", "", [[measureLabel(main)], ["mainMeasure"]])] : []),
    row("measures", main ? "Other measures" : "Measures", "What shows the answer.",
      [rest.filter((name) => !own.includes(name)).map(measureLabel), ["measureIds"]],
      [[...rest.filter((name) => own.includes(name)).map(measureLabel), ...statements.map(({ text }) => `“${text}”`)], ["statements", "results", "areas"]]),
    row("visit", "Visit length", "How long one participant stays.", [[f.minutes ? `${f.minutes} minutes` : ""], ["sessionMinutes"]]),
    row("recorded", "What is recorded", "Follows from the measures.", [recordedNames(asRecord(protocol.instruments))]),
    row("analysis", "Analysis plan", "Follows from the design and the measures.", [analysisTexts(f, protocol)]),
  ];
}

/** Keys the review shows elsewhere or never (ids, versions, lifecycle). */
const REVIEWED_KEYS = new Set([
  "protocolVersion",
  "study",
  "phases",
  "researchQuestions",
  "participants",
  "conditions",
  "conditionsDiffer",
  "factors",
  "controlConditions",
  "session",
  "tasks",
  "measures",
  "mainMeasure",
  "mainAnswer",
  "measureSetVersion",
]);

/** Settings nobody chose in the form: analysis plan, capture, literature and
 * anything else the protocol carries. */
export function otherSettings(protocol: Record<string, unknown>): ReviewItem[] {
  const out: ReviewItem[] = [];
  const plan = analysisTexts(facts(protocol), protocol);
  if (plan.length) out.push({ label: "Analysis plan", text: plan.join("\n") });
  const instruments = recordedNames(asRecord(protocol.instruments));
  if (instruments.length) out.push({ label: "What is recorded", text: instruments.join(", ") });
  const papers = asArray(protocol.literature).length;
  if (papers) out.push({ label: "Literature", text: count(papers, "paper") });
  for (const [key, value] of Object.entries(protocol)) {
    if (REVIEWED_KEYS.has(key) || key === "analysisPlan" || key === "instruments" || key === "literature" || key === "aiAccess") continue;
    const line = describeValue(value);
    if (line.trim()) out.push({ label: humanizeKey(key), text: line.length > 240 ? `${line.slice(0, 239)}…` : line });
  }
  return out;
}

/** JSON with sorted keys, so reordered keys never read as a change. */
export function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value as Record<string, unknown>)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical((value as Record<string, unknown>)[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

const quote = (text: string) => `“${text.length > 80 ? `${text.slice(0, 79)}…` : text}”`;

/** What applying `draft` would change in the applied protocol, in plain
 * words. Only real differences: key order and untouched settings never show. */
export function protocolChanges(applied: Record<string, unknown>, draft: Record<string, unknown>): string[] {
  const a = facts(applied);
  const b = facts(draft);
  const out: string[] = [];
  if (a.title !== b.title && b.title) out.push(`Study name: ${quote(a.title)} → ${quote(b.title)}`);
  const longest = Math.max(a.questions.length, b.questions.length);
  for (let i = 0; i < longest; i++) {
    const label = longest > 1 ? `Research question ${i + 1}` : "Research question";
    if (a.questions[i] === b.questions[i]) continue;
    if (!a.questions[i]) out.push(`${label} added: ${quote(b.questions[i])}`);
    else if (!b.questions[i]) out.push(`${label} removed: ${quote(a.questions[i])}`);
    else out.push(`${label}: ${quote(b.questions[i])}`);
  }
  if (designText(a) !== designText(b)) out.push(`Design: ${designText(a) || "not set"} → ${designText(b) || "not set"}`);
  /* A name that went and a name that came at the same place in an equally long list is a rename, as the
   * form treats it (rebaseForm); otherwise it would read as one condition removed and another added. */
  const renamed = new Map<string, string>();
  if (a.conditions.length === b.conditions.length)
    a.conditions.forEach((old, i) => {
      const now = b.conditions[i];
      if (old !== now && !b.conditions.includes(old) && !a.conditions.includes(now)) renamed.set(old, now);
    });
  const newNames = new Set(renamed.values());
  for (const [old, now] of renamed) out.push(`Condition renamed: ${conditionLabel(old)} → ${conditionLabel(now)}`);
  for (const name of b.conditions.filter((c) => !a.conditions.includes(c) && !newNames.has(c))) out.push(`Condition added: ${conditionLabel(name)}`);
  for (const name of a.conditions.filter((c) => !b.conditions.includes(c) && !renamed.has(c))) out.push(`Condition removed: ${conditionLabel(name)}`);
  const kept = b.conditions.filter((c) => a.conditions.includes(c));
  if (!sameList(kept, a.conditions.filter((c) => b.conditions.includes(c)))) out.push("Conditions reordered");
  for (const [before, name] of [...kept.map((c) => [c, c]), ...renamed]) {
    const was = a.controls.includes(before);
    const now = b.controls.includes(name);
    if (was !== now)
      out.push(now ? `${conditionName(name)}: participants now work without AI` : `${conditionName(name)}: no longer marked as working without AI`);
  }
  for (const name of b.conditions.filter((c) => !a.conditions.includes(c) && !newNames.has(c) && b.controls.includes(c)))
    out.push(`${conditionName(name)}: participants work without AI`);
  if (a.differ !== b.differ) out.push(`How the conditions differ: ${b.differ ? quote(b.differ) : "no longer described"}`);
  if (a.who !== b.who) out.push(b.who ? `Who takes part: ${quote(b.who)}` : "Who takes part: no longer described");
  if (a.planned !== b.planned) out.push(`Participants: ${a.planned ?? "not set"} → ${b.planned ?? "not set"}`);
  if (a.ethics !== b.ethics) out.push(`Ethics approval: ${b.ethics ? quote(b.ethics) : "no longer stated"}`);
  if (a.places !== b.places) out.push(`Places: ${b.places || "no longer stated"}`);
  if (a.minutes !== b.minutes) out.push(`Visit length: ${a.minutes ?? "not set"} → ${b.minutes ?? "not set"} minutes`);
  /* A task is the same task by id; a re-entered one without its id is the
   * same task when its name or instructions match one that is otherwise gone. */
  const byId = new Map(a.tasks.map((t) => [t.id, t]));
  const pairs = new Map<TaskFacts, TaskFacts>();
  for (const task of b.tasks) if (byId.has(task.id)) pairs.set(task, byId.get(task.id)!);
  const unpaired = () => a.tasks.filter((t) => ![...pairs.values()].includes(t));
  for (const task of b.tasks) {
    if (pairs.has(task)) continue;
    const match = unpaired().find((t) => (task.title && t.title === task.title) || (task.description && t.description === task.description));
    if (match) pairs.set(task, match);
  }
  const pairedOld = new Set(pairs.values());
  b.tasks.forEach((task, i) => {
    const label = `Task ${i + 1}`;
    const old = pairs.get(task);
    if (!old) {
      out.push(`Task added: ${quote(taskName(task))}`);
      return;
    }
    const bits: string[] = [];
    if (old.title !== task.title) bits.push("new name");
    if (old.description !== task.description) bits.push("new instructions");
    if (old.minutes !== task.minutes) bits.push(`time ${old.minutes ?? "not set"} → ${task.minutes ?? "not set"} min`);
    if (old.materials !== task.materials) bits.push("new materials");
    if (old.version !== task.version) bits.push("new version");
    if (runsIn(old, a.conditions) !== runsIn(task, b.conditions) && !sameList(old.conditions, task.conditions)) bits.push("runs in other conditions");
    if (bits.length) out.push(`${label} ${quote(taskName(task))}: ${bits.join(", ")}`);
  });
  for (const task of a.tasks.filter((t) => !pairedOld.has(t))) out.push(`Task removed: ${quote(taskName(task))}`);
  const order = b.tasks.filter((t) => pairs.has(t)).map((t) => a.tasks.indexOf(pairs.get(t)!));
  if (order.some((index, i) => i > 0 && index < order[i - 1])) out.push("Tasks reordered");
  if (!a.tasks.length && !b.tasks.length && a.sessionTask !== b.sessionTask && b.sessionTask) out.push(`Task: ${quote(b.sessionTask)}`);
  for (const m of b.measures.filter((x) => !a.measures.includes(x))) out.push(`Measure added: ${measureLabel(m)}`);
  for (const m of a.measures.filter((x) => !b.measures.includes(x))) out.push(`Measure removed: ${measureLabel(m)}`);
  for (const m of Object.keys(b.answers)) {
    const place = answeredBy(b, m);
    if (place && m in a.answers && a.answers[m] !== b.answers[m]) out.push(`${measureLabel(m)} now answers research question ${place}`);
  }
  if (b.asked && a.asked !== b.asked) out.push(`Main question: ${b.asked}`);
  if (b.main && a.main !== b.main) out.push(`Main measure: ${measureLabel(b.main)}`);
  for (const survey of b.questionnaires) {
    const old = a.questionnaires.find(({ id }) => id === survey.id);
    if (!old) out.push(`Questionnaire added: ${survey.title}`);
    else if (canonical(old) !== canonical(survey)) out.push(`Questionnaire changed: ${survey.title}`);
  }
  for (const survey of a.questionnaires.filter(({ id }) => !b.questionnaires.some((x) => x.id === id))) out.push(`Questionnaire removed: ${survey.title}`);
  for (const now of b.entered) if (a.entered.some((x) => x.name === now.name && x.how !== now.how)) out.push(`${now.name} is entered as ${now.how}`);
  const names: Record<string, string> = { analysisPlan: "Analysis plan", instruments: "What is recorded", literature: "Literature", aiAccess: "AI rules" };
  const keys = new Set([...Object.keys(applied), ...Object.keys(draft)]);
  for (const key of keys) {
    if (REVIEWED_KEYS.has(key)) continue;
    // AI rules are kept by condition name: under a renamed condition they are the same rules.
    const before = key === "aiAccess" ? renameRuleKeys(applied[key], renamed) : applied[key];
    // Questionnaires and results are listed one by one above.
    const same = key === "instruments" ? canonical(withoutOwn(before)) === canonical(withoutOwn(draft[key])) : canonical(before) === canonical(draft[key]);
    if (!same) out.push(`${names[key] ?? humanizeKey(key)} changed`);
  }
  return out;
}

function withoutOwn(instruments: unknown): unknown {
  const rest = { ...asRecord(instruments) };
  delete rest.surveys;
  return rest;
}

/** AI rules with each renamed condition's rules under its new name. */
function renameRuleKeys(rules: unknown, renamed: Map<string, string>): unknown {
  const record = rules && typeof rules === "object" && !Array.isArray(rules) ? (rules as Record<string, unknown>) : null;
  const conditions = record?.conditions;
  if (!record || !renamed.size || !conditions || typeof conditions !== "object" || Array.isArray(conditions)) return rules;
  return {
    ...record,
    conditions: Object.fromEntries(Object.entries(conditions).map(([name, rule]) => [renamed.get(name) ?? name, rule])),
  };
}

export interface Placeholder {
  /** The form field that fixes it (lib/manualProtocol fieldId). */
  field: string;
  message: string;
}

/** What still has to be written before the draft can be applied. The server names the
 * texts a template leaves open, so a "TODO app" is never taken for something unfinished. */
export function protocolPlaceholders(protocol: Record<string, unknown>, unwritten: string[] = []): Placeholder[] {
  const f = facts(protocol);
  const out: Placeholder[] = f.who ? [] : [{ field: "manual-participants", message: "Who takes part isn’t described yet." }];
  const tasks = f.tasks.length ? f.tasks.map((task) => task.description) : [f.sessionTask];
  tasks.forEach((text, i) => {
    if (unwritten.includes(text))
      out.push({
        field: i === 0 ? "manual-task" : `manual-task-desc-${i}`,
        message: `${tasks.length > 1 ? `Task ${i + 1} isn’t` : "The task isn’t"} written yet.`,
      });
  });
  questionnairesOf(protocol).forEach((survey, i) => {
    if (survey.items.some(({ text }) => unwritten.includes(text)))
      out.push({ field: `manual-questionnaire-${i}`, message: `“${survey.title}” isn’t written yet.` });
  });
  return out;
}

/** Which questionnaires lack a language that the study asks others in. Their texts are then shown as they were written. */
export function missingTranslations(protocol: Record<string, unknown>): Placeholder[] {
  const surveys = questionnairesOf(protocol);
  const spoken = [...new Set(surveys.flatMap(languagesOf))];
  return surveys.flatMap((survey, i) => {
    const [written] = languagesOf(survey);
    const all = wordsIn(survey).length;
    const parts = spoken.filter((language) => language !== written).flatMap((language) => {
      const left = untranslated(survey, language).length;
      return left ? [`${left === all ? "nothing is" : left === 1 ? "1 text isn’t" : `${left} texts aren’t`} in ${languageName(language)}`] : [];
    });
    return parts.length ? [{ field: `manual-questionnaire-${i}`, message: `“${survey.title}”: ${inWords(parts)}.` }] : [];
  });
}
