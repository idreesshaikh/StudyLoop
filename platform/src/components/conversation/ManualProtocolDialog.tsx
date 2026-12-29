import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDown, ArrowUp, CircleAlert } from "lucide-react";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { asArray, asRecord, STUDYGAZE_RECORDERS } from "@/lib/protocolFormat";
import { Checkbox } from "@/components/ui/checkbox";
import { Field } from "@/components/ui/field";
import { Loading, Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { announce } from "@/lib/announce";
import {
  conversationApi,
  type CompileResult,
  type ManualProtocolFields,
  type MeasureChoice,
} from "@/lib/conversationApi";
import { ApiError } from "@/lib/http";
import { SectionIndex } from "./SectionIndex";
import { api } from "@/lib/api";
import {
  AI_CHECKS,
  AI_DEVIATIONS,
  AI_ENFORCEMENT,
  LIMITS,
  STUDYCODE_CHECKS,
  aiRulesToSave,
  beyondStudyCode,
  clearSavedForm,
  currentConditionName,
  combined,
  emptyCondition,
  emptyQuestion,
  emptyTask,
  ethicsStated,
  fieldId,
  formFromProtocol,
  isAsked,
  isOwn,
  conditionsEach,
  longestSchedule,
  mostEach,
  minParticipants,
  notCompared,
  ownId,
  ownKey,
  recordersOf,
  readSavedForm,
  rebaseForm,
  resultsFrom,
  areaMeasure,
  sameForm,
  validateManualProtocol,
  withMeans,
  writeSavedForm,
  type ConditionDraft,
  type ConditionOrder,
  answeredPlace,
  mainAnswerOf,
  lines,
  mainOf,
  peopleIn,
  outcomesOf,
  withMainKept,
  openQuestion,
  AREAS,
  RESULTS,
  type Design,
  type ManualFormState,
  type ManualProblem,
  type QuestionDraft,
  type TaskDraft,
  levelLabel,
} from "@/lib/manualProtocol";
import { canonical, questionnaireText } from "@/lib/protocolFormat";
import { newSurvey, QuestionnaireEditor } from "@/questionnaire/Editor";
import LIBRARY from "@/questionnaire/library.json";
import { fromFile } from "@/questionnaire/limesurvey";
import { differs, isOnce, measuresOf, settled as settledQuestionnaire, withConditions, type Survey } from "@/questionnaire/model";
import { answerLabel, CORRELATIONAL, conditionName, EXISTING_GROUPS, EXISTING_GROUPS_HINT, measureLabel, NO_COMPARISON, plainErrorMessage, TWO_FACTORS, upperFirst } from "@/lib/uiText";

/* The measures the form offers, by their stored construct, and what each one is. */
const MEASURES: Record<"Any study" | "With an AI" | "With an eye tracker" | "Programming", Record<string, string>> = {
  "Any study": {
    "time on task": "From the start to the stop of the recording.",
    "usability": "The System Usability Scale, 10 questions.",
    "overall workload": "Its 6 questions, weighted equally.",
  },
  "With an AI": {
    "prompts to the AI": "To ChatGPT, Claude, a chat of yours or a coding agent.",
    "time with the AI": "How long the chat is on the screen.",
    "trust in the AI": "The S-TIAS, 3 questions.",
  },
  "With an eye tracker": {
    "fixation duration": "How long the eyes rest on one point.",
    "time on web pages": "How long the eyes are on the study’s pages.",
    "page parts looked at": "How much of the study’s pages is looked at.",
    "gaze on code": "How much of the looking is at code.",
    "suggestions looked at": "How many of the AI’s suggestions are seen.",
  },
  Programming: {
    "time to first green": "From the start until the code passes its tests.",
    "test success": "Whether the code passed its tests at the end.",
    "self-rated comprehension": "One question, not a quiz.",
  },
};
type MeasureGroup = keyof typeof MEASURES;
const MEASURE_GROUPS = Object.keys(MEASURES) as MeasureGroup[];
const MEASURE_HINTS = Object.assign({}, ...Object.values(MEASURES)) as Record<string, string>;

/* Older drafts named the same measures differently. */
const LEGACY_MEASURES: Record<string, string> = {
  "task completion time": "time to first green",
  "solution correctness": "test success",
  "cognitive load": "overall workload",
  "code comprehension": "self-rated comprehension",
};

/* One condition: the design an observation study has, stated in the protocol as a study with a single condition. */
const NOTHING_COMPARED = "Everyone works the same way. StudyLoop describes the measures and compares nothing.";

const designOptions = (every: string) => [
  { value: "within-subjects", label: "Within-subjects", hint: `Each participant does ${every}.` },
  { value: "between-subjects", label: "Between-subjects", hint: "Each participant gets one condition, drawn at random." },
  { value: "factors", label: TWO_FACTORS, hint: "Such as two versions and two groups. Everyone does both levels of the first." },
  { value: "groups", label: EXISTING_GROUPS, hint: `Such as novices and experts. If they also try two versions, choose ${TWO_FACTORS}.` },
  { value: "related", label: CORRELATIONAL, hint: "Everyone works the same way. StudyLoop relates each other measure to the main one, such as experience to errors." },
  { value: "one", label: NO_COMPARISON, hint: NOTHING_COMPARED },
];

/** Who meets the second of two factors, in the words of the design. */
const SECOND_OPTIONS = [
  { value: "within-subjects", label: "Within-subjects", hint: "Each participant does both of its levels." },
  { value: "between-subjects", label: "Between-subjects", hint: "Each participant gets one of its levels, drawn at random." },
  { value: "groups", label: EXISTING_GROUPS, hint: EXISTING_GROUPS_HINT },
];
const SECOND_EXAMPLES: Record<string, string[]> = {
  "within-subjects": ["e.g. Short page", "e.g. Long page"],
  "between-subjects": ["e.g. Training", "e.g. No training"],
  groups: ["e.g. Novices", "e.g. Experts"],
};

const ORDER_OPTIONS = [
  { value: "balanced", label: "Balanced", hint: "Participants start with different conditions, so practice evens out." },
  { value: "fixed", label: "Same for everyone", hint: "Everyone does the conditions in the order they are listed." },
];
const TASK_ORDER_OPTIONS = [
  { value: "balanced", label: "Balanced", hint: "Participants start with different tasks, so practice evens out." },
  { value: "fixed", label: "Same for everyone", hint: "Everyone does the tasks in the order they are listed." },
];

/** How many tasks a person may do under each condition. One choice is no choice, so the field then stays away. */
function eachOptions(form: ManualFormState): { value: string; label: string }[] {
  const within = form.design === "within-subjects";
  const most = mostEach(form);
  const counts = Array.from({ length: Math.max(0, within ? most : most - 1) }, (_, i) => String(i + 1));
  const options = counts.map((count) => ({ value: within && count === "1" ? "default" : count, label: count === "1" ? "1 task" : `${count} tasks` }));
  return within ? options : [{ value: "default", label: "Every task" }, ...options];
}

/** The name a study's one condition starts with. */
const EVERYONE = "Everyone";

const designWord = (design: Design) => (design === "between-subjects" ? "between-subjects" : "within-subjects");

/** The questionnaires that StudyLoop's measures come from. */
const fromLibrary = (id: string | undefined) => (LIBRARY as unknown as Survey[]).find((survey) => survey.id === id);

/** Whether all of a questionnaire's scores are chosen as measures, where they could be. */
const scoresLeft = (form: ManualFormState, survey: Survey): string => {
  const scores = fromLibrary(survey.id) || notCompared(form, survey) ? [] : (survey.scales ?? []);
  const chosen = scores.filter(({ id }) => form.measures.includes(ownKey(`${survey.id}-${id}`))).length;
  if (chosen === scores.length) return "";
  return scores.length === 1 ? "Its score isn’t chosen as a measure" : `${chosen || "None"} of its ${scores.length} scores ${chosen > 1 ? "are chosen as measures" : "is chosen as a measure"}`;
};

/** The form's tasks as a questionnaire knows them. One without a title goes by its description. */
const tasksIn = (form: ManualFormState) =>
  form.tasks.map(({ key, title, description }, i) => ({ id: key, name: title.trim() || description.trim().split(". ")[0] || `Task ${i + 1}` }));

/** Questionnaires asked in some conditions follow these when they are renamed or removed. */
function followed(before: ManualFormState, after: ManualFormState): ManualFormState {
  if (!after.questionnaires.some((survey) => survey.conditions || differs(survey))) return after;
  if (!peopleIn(after).length && peopleIn(before).length)
    after = { ...after, questionnaires: after.questionnaires.map((survey) => (isOnce(survey.timing) ? { ...survey, conditions: undefined } : survey)) };
  if (before.conditions === after.conditions) return after;
  const now = new Map(after.conditions.map(({ key, name }) => [key, name]));
  const names = new Map(before.conditions.map(({ key, name }) => [name, now.get(key)]));
  return {
    ...after,
    questionnaires: after.questionnaires.map(({ conditions, ...survey }) => {
      const left = conditions?.map((name) => names.get(name)).filter((name) => name !== undefined);
      // A text keeps the name of a condition that was removed, for when Undo brings it back.
      const items = survey.items.map((item) => (item.conditions ? { ...item, conditions: item.conditions.map((name) => names.get(name) ?? name) } : item));
      return { ...survey, items, ...(left?.length ? { conditions: left } : {}) };
    }),
  };
}

type Removed =
  | { kind: "questionnaire"; index: number; item: Survey; measures: string[] }
  | { kind: "question"; index: number; item: QuestionDraft }
  | { kind: "condition"; index: number; item: ConditionDraft }
  | { kind: "task"; index: number; item: TaskDraft };

type Load = { status: "loading" } | { status: "failed" } | { status: "ready" };
type Catalog = { status: "loading" | "ready" | "failed"; choices: MeasureChoice[] };
type Draft = { id: string | null; protocol?: Record<string, unknown> };
type SaveProblem =
  | { kind: "error"; message: string }
  /** `newer` is the draft now saved: undefined while it is being fetched, null when that failed. */
  | { kind: "conflict"; message: string; newer: Draft | null | undefined };

const unique = (values: string[]) => [...new Set(values)];

/** A measure as the catalogue names it. Only ever renames, never unticks. */
function canonicalMeasure(protocol: Draft["protocol"], choices: MeasureChoice[], text: string): string {
  const declared = asArray(protocol?.measures).map(asRecord).find((row) => row.construct === text);
  if (declared) {
    const matches = choices.filter(
      (choice) => choice.instrument === declared.instrument && JSON.stringify(choice.fields) === JSON.stringify(declared.fields),
    );
    return matches.length === 1 ? matches[0].construct : text;
  }
  return LEGACY_MEASURES[text.toLowerCase()] ?? text;
}

/** The form with its measures under the catalogue's names; the same object when they already are. */
function withCatalogNames(state: ManualFormState, protocol: Draft["protocol"], choices: MeasureChoice[]): ManualFormState {
  const named = (text: string) => canonicalMeasure(protocol, choices, text);
  const measures = unique(state.measures.map(named));
  if (measures.join("\n") === state.measures.join("\n")) return state;
  const main = state.main !== undefined && state.measures.includes(state.main) ? named(state.main) : state.main;
  return { ...state, measures, main, answers: Object.fromEntries(Object.entries(state.answers ?? {}).map(([text, question]) => [named(text), question])) };
}

/** Measures already in a saved draft, by their construct: kept by id. */
const savedMeasures = (protocol: Draft["protocol"], choices: MeasureChoice[]): Record<string, string> =>
  Object.fromEntries(
    asArray(protocol?.measures)
      .map(asRecord)
      .filter((row) => typeof row.id === "string" && typeof row.construct === "string")
      .map((row) => [canonicalMeasure(protocol, choices, String(row.construct)), String(row.id)]),
  );

/** The form's first field for an item, used to put focus back after a change. */
const firstFieldOf = (kind: Removed["kind"], index: number) =>
  kind === "question" ? fieldId.question(index) : kind === "condition" ? fieldId.condition(index) : kind === "task" ? fieldId.taskDescription(index) : fieldId.questionnaire(index);

/* The form's sections, named as their headings are. */
const SECTIONS = [
  { id: "manual-h-study", label: "Study" },
  { id: "manual-h-design", label: "Design and conditions" },
  { id: "manual-h-people", label: "Participants" },
  { id: "manual-h-task", label: "Tasks" },
  { id: "manual-h-recorded", label: "What is recorded" },
  { id: "manual-h-measures", label: "Measures" },
  { id: fieldId.questionnaires, label: "Questionnaires" },
  { id: fieldId.aiRules, label: "AI rules" },
];

/** A questionnaire with more measures than this has them in a menu, and only the added ones in the list. */
const LISTED = 6;

export function ManualProtocolDialog({
  studyId,
  protocol,
  onClose,
  onEntered,
  studyName,
  baseCompilationId,
  focusField,
  onDraftChanged,
}: {
  studyId: string;
  /** The compiled draft. Leave it undefined while the draft is unknown: the
   * form then loads the draft itself and never opens blank over one. */
  protocol?: Record<string, unknown>;
  onClose: () => void;
  onEntered: (result: CompileResult) => Promise<void>;
  /** The study's current name. "Study name" edits it; saving renames the study. */
  studyName?: string;
  /** The compilation `protocol` came from. Sent with the save, so a draft
   * replaced in the meantime (another tab, a colleague) is never overwritten. */
  baseCompilationId?: string | null;
  /** A field to open on, such as the task the review says to fix. */
  focusField?: string;
  /** The draft changed elsewhere: a save was refused, or a newer one was loaded. */
  onDraftChanged?: () => void;
}) {
  /* The study name and conditions the form's work started from. */
  const opened = useRef({ title: studyName ?? "", conditions: [] as string[] });
  const [load, setLoad] = useState<Load>(protocol ? { status: "ready" } : { status: "loading" });
  /* What the form opened on: the comparison for "unsaved changes". */
  const [base, setBase] = useState<(Draft & { state: ManualFormState }) | null>(null);
  const [form, setForm] = useState<ManualFormState | null>(null);
  const [compilationId, setCompilationId] = useState<string | null>(baseCompilationId ?? null);
  const [restored, setRestored] = useState(false);
  /** Measures found with the search field; unticking one leaves it in the list. */
  const [added, setAdded] = useState<string[]>([]);
  const [catalog, setCatalog] = useState<Catalog>(() => {
    const choices = conversationApi.measuresKnown();
    return { status: choices.length ? "ready" : "loading", choices };
  });
  /** How often Save was refused for something in the form; 0 shows no problems yet. */
  const [refusals, setRefusals] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saveProblem, setSaveProblem] = useState<SaveProblem | null>(null);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [removed, setRemoved] = useState<Removed | null>(null);
  /** The questionnaire that is open, and its place; `left` is what the file it came from had besides. */
  const [editing, setEditing] = useState<{ survey: Survey; index: number | null; left?: string[] } | null>(null);
  const [fileProblem, setFileProblem] = useState("");
  const [suggestions, setSuggestions] = useState<MeasureChoice[]>([]);
  const [lookup, setLookup] = useState<"idle" | "loading" | "ready" | "unavailable">("idle");

  const titleRef = useRef<HTMLInputElement>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const undoRef = useRef<HTMLButtonElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const focusBeforeConfirm = useRef<HTMLElement | null>(null);
  const pendingFocus = useRef<string | null>(null);
  /** The parts of the form in use since it opened (`uses`). */
  const inUse = useRef(new Set<string>());
  const savingRef = useRef(false);
  /** The conditions, and the two factors, as they were before another design was chosen, for choosing it again. */
  const comparedBefore = useRef<ConditionDraft[] | null>(null);
  const factorsBefore = useRef<Pick<ManualFormState, "levels" | "split" | "groups"> | undefined>(undefined);
  const catalogRequest = useRef<Promise<MeasureChoice[] | null> | null>(null);

  /* ---- The draft: from the caller, or loaded here ---- */

  const open = useCallback(
    (draft: Record<string, unknown> | undefined, id: string | null, { restore }: { restore: boolean }) => {
      const state = formFromProtocol(draft, { studyName: opened.current.title });
      const saved = restore ? readSavedForm(studyId) : null;
      // A study renamed since keeps its new name, unless the form changed it.
      const kept = saved && (saved.state.title === saved.opened.title ? { ...saved.state, title: state.title } : saved.state);
      let shown = state;
      setBase({ state, id, protocol: draft });
      opened.current = { title: state.title, conditions: asArray(draft?.conditions).map(String) };
      if (saved && kept && !sameForm(kept, state)) {
        opened.current.conditions = saved.opened.conditions;
        shown = kept;
        setCompilationId(saved.baseCompilationId ?? id);
        setRestored(true);
      } else {
        if (!restore) clearSavedForm(studyId);
        setCompilationId(id);
        setRestored(false);
      }
      setForm(shown);
      pendingFocus.current = focusField ?? fieldId.title;
      // What a questionnaire lacks is put right in its own editor.
      const index = shown.questionnaires.findIndex((_, i) => fieldId.questionnaire(i) === focusField);
      if (index >= 0) setEditing({ survey: shown.questionnaires[index], index });
      setLoad({ status: "ready" });
    },
    // The caller's props are read once, when the form opens.
    [studyId],
  );

  const loadDraft = useCallback(
    async ({ restore }: { restore: boolean }) => {
      setLoad({ status: "loading" });
      try {
        const [result, summary] = await Promise.all([conversationApi.compile(studyId), api.studySummary(studyId).catch(() => null)]);
        opened.current.title = summary?.name?.trim() || opened.current.title;
        open(result.protocol, result.compilationId, { restore });
        return result;
      } catch {
        setLoad({ status: "failed" });
        return null;
      }
    },
    [open, studyId],
  );

  /* Follows a rename made elsewhere, unless the name was changed here. */
  const followName = (name: string | undefined) => {
    const previous = opened.current.title;
    const next = name?.trim();
    if (!next || next === previous) return;
    opened.current.title = next;
    setBase((b) => b && { ...b, state: { ...b.state, title: next } });
    setForm((f) => (f && f.title === previous ? { ...f, title: next } : f));
  };

  useEffect(() => {
    if (!protocol) {
      void loadDraft({ restore: true });
      return;
    }
    open(protocol, baseCompilationId ?? null, { restore: true });
    let current = true;
    api
      .studySummary(studyId)
      .then((summary) => current && followName(summary.name))
      .catch(() => {});
    return () => {
      current = false;
    };
    // Opened once; a later prop change never replaces what is being typed.
  }, []);

  /* ---- The measure catalogue ---- */

  const fetchCatalog = useCallback(() => {
    setCatalog((current) => ({ ...current, status: "loading" }));
    const request = conversationApi
      .measureCatalog()
      .then((choices) => {
        setCatalog({ status: "ready", choices });
        return choices;
      })
      .catch(() => {
        setCatalog((current) => ({ ...current, status: "failed" }));
        return null;
      });
    catalogRequest.current = request;
    return request;
  }, []);
  useEffect(() => {
    if (!conversationApi.measuresKnown().length) void fetchCatalog();
  }, [fetchCatalog]);

  useEffect(() => {
    if (catalog.status !== "ready" || !base) return;
    const tidy = (state: ManualFormState) => withCatalogNames(state, base.protocol, catalog.choices);
    setForm((current) => (current ? tidy(current) : current));
    setBase((current) => (current ? { ...current, state: tidy(current.state) } : current));
  }, [catalog, base?.protocol]);

  const choiceFor = useCallback(
    (text: string) =>
      catalog.choices.find((choice) => [choice.construct, ...choice.aliases].some((alias) => alias.toLowerCase() === text.toLowerCase())),
    [catalog.choices],
  );

  /* ---- Unsaved work survives a reload ---- */

  const dirty = Boolean(form && base && !sameForm(form, base.state));
  /** Saved or discarded: an effect still waiting to run must not bring the work back. */
  const settled = useRef(false);
  const settle = () => {
    settled.current = true;
    clearSavedForm(studyId);
  };
  useEffect(() => {
    if (!form || !base || settled.current) return;
    if (dirty) writeSavedForm(studyId, { state: form, baseCompilationId: compilationId, opened: opened.current });
    else clearSavedForm(studyId);
  }, [form, base, dirty, compilationId, studyId]);

  /* ---- Focus that follows the change ---- */

  // In the update that shows the field: any later, it would take the focus from someone already typing elsewhere.
  useLayoutEffect(() => {
    const id = pendingFocus.current;
    if (!id || !form) return;
    pendingFocus.current = null;
    const el = id === "undo" ? undoRef.current : document.getElementById(id);
    // Opened on one field, the form shows its section from the top.
    if (id === focusField) el?.closest(".form-section")?.querySelector("h3")?.scrollIntoView({ block: "start" });
    el?.scrollIntoView({ block: "nearest" });
    el?.focus({ preventScroll: true });
  });

  // The list of problems takes focus once it is on screen, however long that takes.
  useEffect(() => {
    if (!refusals) return;
    summaryRef.current?.scrollIntoView({ block: "nearest" });
    summaryRef.current?.focus({ preventScroll: true });
  }, [refusals]);

  /* ---- Editing ---- */

  const update = (change: (state: ManualFormState) => ManualFormState) => {
    if (savingRef.current) return;
    setForm((current) => (current ? withMainKept(current, followed(current, change(current))) : current));
  };
  const set = (patch: Partial<ManualFormState>) => update((current) => ({ ...current, ...patch }));
  const setQuestion = (index: number, text: string) =>
    update((s) => ({ ...s, questions: s.questions.map((q, i) => (i === index ? { ...q, text } : q)) }));
  const setCondition = (index: number, patch: Partial<ConditionDraft>) =>
    update((s) => ({ ...s, conditions: s.conditions.map((c, i) => (i === index ? { ...c, ...patch } : c)) }));
  const setTask = (index: number, patch: Partial<TaskDraft>) =>
    update((s) => ({ ...s, tasks: s.tasks.map((t, i) => (i === index ? { ...t, ...patch } : t)) }));

  const add = (kind: Exclude<Removed["kind"], "questionnaire">) => {
    if (savingRef.current || !form) return;
    setRemoved(null);
    const index = kind === "question" ? form.questions.length : kind === "condition" ? form.conditions.length : form.tasks.length;
    update((s) =>
      kind === "question"
        ? { ...s, questions: [...s.questions, emptyQuestion()] }
        : kind === "condition"
          ? { ...s, conditions: [...s.conditions, emptyCondition(s.conditions)] }
          : { ...s, tasks: [...s.tasks, emptyTask()] },
    );
    pendingFocus.current = firstFieldOf(kind, index);
  };

  const remove = (kind: Removed["kind"], index: number) => {
    if (savingRef.current || !form) return;
    if (kind === "questionnaire") {
      const item = form.questionnaires[index];
      const given = measuresOf(item).map(({ id }) => ownKey(id));
      const measures = form.measures.filter((measure) => given.includes(measure) || choiceFor(measure)?.instrument === item.id);
      update((s) => ({ ...s, questionnaires: s.questionnaires.filter((_, i) => i !== index), measures: s.measures.filter((measure) => !measures.includes(measure)) }));
      setRemoved({ kind, index, item, measures });
      pendingFocus.current = "undo";
      return;
    }
    const items = kind === "question" ? form.questions : kind === "condition" ? form.conditions : form.tasks;
    const item = items[index];
    const written =
      kind === "question"
        ? (item as QuestionDraft).text.trim()
        : kind === "condition"
          ? (item as ConditionDraft).name.trim() || (item as ConditionDraft).from
          : [(item as TaskDraft).title, (item as TaskDraft).description, (item as TaskDraft).minutes].join("").trim() || (item as TaskDraft).id;
    update((s) =>
      kind === "question"
        ? { ...s, questions: s.questions.filter((_, i) => i !== index) }
        : kind === "condition"
          ? { ...s, conditions: s.conditions.filter((_, i) => i !== index) }
          : { ...s, tasks: s.tasks.filter((_, i) => i !== index) },
    );
    if (written) {
      setRemoved({ kind, index, item } as Removed);
      pendingFocus.current = "undo";
    } else {
      setRemoved(null);
      const left = items.length - 1;
      pendingFocus.current = index < left ? firstFieldOf(kind, index) : `manual-add-${kind}`;
    }
  };

  const undo = () => {
    if (!removed || savingRef.current) return;
    const { kind, index, item } = removed;
    update((s) => {
      const put = <T,>(list: T[], value: T) => [...list.slice(0, index), value, ...list.slice(index)];
      if (kind === "questionnaire") return { ...s, questionnaires: put(s.questionnaires, item), measures: unique([...s.measures, ...removed.measures]).slice(0, LIMITS.measures) };
      return kind === "question"
        ? { ...s, questions: put(s.questions, item as QuestionDraft) }
        : kind === "condition"
          ? { ...s, conditions: put(s.conditions, item as ConditionDraft) }
          : { ...s, tasks: put(s.tasks, item as TaskDraft) };
    });
    setRemoved(null);
    pendingFocus.current = firstFieldOf(kind, index);
    announce(`${kind === "question" ? "Research question" : kind === "condition" ? "Condition" : kind === "task" ? "Task" : "Questionnaire"} restored`);
  };

  /* ---- Questionnaires ---- */

  /** Chooses a measure or takes it out, with the questionnaire of the library that it comes from: one nobody changed
   * goes with its last measure. */
  const choose = (measure: string, on: boolean) => {
    const from = fromLibrary(choiceFor(measure)?.instrument);
    // A questionnaire's questions are measured all together or one by one.
    const mine = own.find(({ key }) => key === measure);
    const instead = own.filter(({ survey, all }) => survey === mine?.survey && all !== mine.all).map(({ key }) => key);
    update((s) => {
      const measures = on ? unique([...s.measures.filter((one) => !instead.includes(one)), measure]) : s.measures.filter((one) => one !== measure);
      const had = s.questionnaires.some(({ id }) => id === from?.id);
      const last = !measures.some((one) => choiceFor(one)?.instrument === from?.id);
      return {
        ...s,
        measures,
        ...(on ? { answers: { ...s.answers, [measure]: openQuestion(s) } } : {}),
        ...(from && on && !had ? { questionnaires: [...s.questionnaires, from] } : {}),
        ...(from && !on && last ? { questionnaires: s.questionnaires.filter((survey) => canonical(survey) !== canonical(from)) } : {}),
      };
    });
  };
  /** The study's own questionnaires name their measures themselves. */
  const own = (form?.questionnaires ?? [])
    .filter(({ id }) => !fromLibrary(id))
    .flatMap((survey) =>
      measuresOf(survey).map(({ id, name }, _, { length }) => {
        const all = length > 1 && id === survey.id;
        // Several are listed under the questionnaire's name, so theirs doesn't repeat it.
        return { key: ownKey(id), name, survey, all, several: length > 1, long: length > LISTED, label: all ? "Every question, each by itself" : name.replace(`${survey.title}: `, "") };
      }),
    );
  const labelOf = (measure: string) => own.find(({ key }) => key === measure)?.name ?? (isOwn(measure) ? "A measure of a questionnaire" : measureLabel(measure));

  const openFile = async (file: File | undefined) => {
    if (!file || !form) return;
    try {
      const { survey, left } = fromFile(await file.text());
      setFileProblem("");
      setEditing({ survey, index: null, left });
    } catch (e) {
      setFileProblem(e instanceof Error ? e.message : "The file couldn’t be read.");
    }
  };
  const keep = (survey: Survey) => {
    if (!editing) return;
    const { index, survey: before } = editing;
    update((s) => {
      const taken = s.questionnaires.filter((_, i) => i !== index).map(({ id }) => id);
      const kept = settledQuestionnaire(survey, index === null ? null : before, [...taken, ...(LIBRARY as unknown as Survey[]).map(({ id }) => id)]);
      const gone = index === null ? [] : measuresOf(before).map(({ id }) => ownKey(id));
      const measured = fromLibrary(kept.id) ? [] : measuresOf(kept);
      const given = measured.map(({ id }) => ownKey(id));
      const left = s.measures.filter((measure) => !gone.includes(measure) || given.includes(measure));
      // A new questionnaire's only measure, or all the numbers of a short one, are what it is asked for. Of several scores and of a long one's, the researcher chooses.
      const chosen = (given.length === 1 || (given.length <= LISTED && measured[0]?.id === kept.id)) && !notCompared(s, kept) && (index === null || left.length < s.measures.length) && left.length < LIMITS.measures ? given.slice(0, 1) : [];
      return {
        ...s,
        questionnaires: index === null ? [...s.questionnaires, kept] : s.questionnaires.map((one, i) => (i === index ? kept : one)),
        measures: unique([...left, ...chosen]),
        ...(chosen.length ? { answers: { ...s.answers, [chosen[0]]: s.answers?.[chosen[0]] ?? openQuestion(s) } } : {}),
      };
    });
    pendingFocus.current = fieldId.questionnaire(index ?? form!.questionnaires.length);
    setRemoved(null);
    setEditing(null);
  };

  const moveTask = (index: number, offset: -1 | 1) => {
    if (savingRef.current || !form) return;
    const target = index + offset;
    if (target < 0 || target >= form.tasks.length) return;
    const key = form.tasks[index].key;
    setRemoved(null);
    update((s) => {
      const tasks = [...s.tasks];
      [tasks[index], tasks[target]] = [tasks[target], tasks[index]];
      return { ...s, tasks };
    });
    const atEdge = target === 0 || target === form.tasks.length - 1;
    pendingFocus.current = `manual-move-${key}-${atEdge ? (offset < 0 ? "down" : "up") : offset < 0 ? "up" : "down"}`;
    announce(`Task moved to position ${target + 1} of ${form.tasks.length}`);
  };

  /* ---- Other measures: suggestions for what is being typed ---- */

  const otherParts = (form?.other ?? "").split(",").map((part) => part.trim()).filter(Boolean);
  const activeQuery = otherParts.at(-1) ?? "";
  const design = form?.design ?? "within-subjects";
  useEffect(() => {
    setSuggestions([]);
    if (activeQuery.length < 2) {
      setLookup("idle");
      return;
    }
    setLookup("loading");
    const controller = new AbortController();
    const timer = setTimeout(() => {
      conversationApi
        .measureSuggestions(studyId, activeQuery, design, controller.signal)
        .then((result) => {
          if (controller.signal.aborted) return;
          setSuggestions(result.suggestions);
          setLookup("ready");
        })
        .catch(() => {
          if (!controller.signal.aborted) setLookup("unavailable");
        });
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [activeQuery, design, studyId]);

  const addSuggestion = (choice: MeasureChoice) => {
    setAdded((before) => unique([...before, choice.construct]));
    choose(choice.construct, true);
    update((s) => ({
      ...s,
      other: s.other.split(",").map((p) => p.trim()).filter(Boolean).slice(0, -1).join(", "),
    }));
    document.getElementById(fieldId.other)?.focus();
    announce(`${measureLabel(choice.construct)} added`);
  };

  /* ---- Checking ---- */

  const findIn = (choices: MeasureChoice[], text: string) =>
    choices.find((choice) => [choice.construct, ...choice.aliases].some((alias) => alias.toLowerCase() === text.toLowerCase()));
  /** Whether StudyGaze records something, so that it also asks the questionnaires. */
  const studyGazeRecords = (state: ManualFormState, choices: MeasureChoice[]) =>
    !state.recorders || state.recorders.length > 0 || state.measures.some((text) => findIn(choices, text)?.recorders?.length);
  /** What keeps StudyCode in the study: a measure it records, or an AI rule checked with it. */
  const studyCodeNeed = (state: ManualFormState, protocol: Draft["protocol"], choices: MeasureChoice[]): string | null => {
    const saved = asArray(protocol?.measures).map(asRecord);
    const measure = state.measures.find((text) => {
      const choice = findIn(choices, text);
      const row = saved.find((entry) => entry.construct === text);
      if (!choice && !row) return false; // the list of measures is still loading
      if (isAsked(choice?.fields ?? row?.fields) && studyGazeRecords(state, choices)) return false;
      if (choice) return !choice.recorders?.length;
      const instrument = String(row?.instrument ?? "");
      return !(instrument in STUDYGAZE_RECORDERS) && !state.recorders?.includes(instrument);
    });
    if (measure) return `Needed to measure “${measureLabel(measure)}”.`;
    if (state.questionnaires.length && !studyGazeRecords(state, choices)) return "Needed to ask the questionnaires.";
    return state.aiRules && state.conditions.some((c) => c.ai.verification.some((check) => STUDYCODE_CHECKS.includes(check))) ? "Needed to check the AI rules." : null;
  };
  const measureProblems = (state: ManualFormState, protocol: Draft["protocol"], choices: MeasureChoice[], catalogMissing: boolean): ManualProblem[] => {
    const existing = savedMeasures(protocol, choices);
    const out: ManualProblem[] = [];
    let reportedCatalog = false;
    for (const text of state.measures) {
      const choice = findIn(choices, text);
      const asked = own.find(({ key }) => key === text);
      const why = asked && notCompared(state, asked.survey);
      if (why) out.push({ id: fieldId.measure(text), label: asked.name, message: `${why} Untick it.` });
      if (isOwn(text)) continue;
      if (choice && !choice.recipeByDesign[state.design]) {
        out.push({
          id: fieldId.measure(text),
          label: measureLabel(text),
          message: `This measure can’t be analysed in a ${designWord(state.design)} study. Untick it or change the design.`,
        });
      } else if (!choice && !existing[text]) {
        if (catalogMissing) {
          if (!reportedCatalog)
            out.push({
              id: fieldId.measures,
              label: "Measures",
              message: "The list of measures didn’t load, so new measures can’t be checked. Choose Try again in Measures.",
            });
          reportedCatalog = true;
        } else {
          out.push({ id: fieldId.measure(text), label: measureLabel(text), message: "StudyLoop can’t record this measure. Untick it." });
        }
      }
    }
    const coding = state.studyCode === true || studyCodeNeed(state, protocol, choices) !== null;
    state.questionnaires.forEach((survey, i) => {
      if (coding && beyondStudyCode(survey))
        out.push({
          id: fieldId.questionnaire(i),
          label: survey.title,
          message: "StudyCode asks only ratings, in one language, before or after each session. Change it, or let StudyGaze record the study without StudyCode.",
        });
    });
    if (state.results?.trim() && (coding || !recordersOf(state, false).length))
      out.push({
        id: fieldId.results,
        label: "Results you enter",
        message: "StudyGaze has the boxes for them, so it has to record the study, without StudyCode.",
      });
    if (state.areas?.trim() && coding)
      out.push({ id: fieldId.areas, label: "Areas you draw", message: "They are drawn and measured in StudyGaze, so the study can’t use StudyCode." });
    for (const part of state.other.split(",").map((p) => p.trim()).filter(Boolean)) {
      out.push({ id: fieldId.other, label: "Other measures", message: `“${part}” isn’t added yet. Choose a matching measure below, or clear the field.` });
    }
    return out;
  };
  const problems: ManualProblem[] =
    refusals && form ? [...validateManualProtocol(form), ...measureProblems(form, base?.protocol, catalog.choices, catalog.status !== "ready")] : [];
  const errorFor = (id: string) => problems.find((p) => p.id === id)?.message;

  function focusProblem(id: string) {
    const el = document.getElementById(id);
    el?.scrollIntoView({ block: "center" });
    el?.focus();
  }

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (form) void save(form, { id: compilationId, protocol: base?.protocol });
  };

  /** Saves `form` over `draft`, the one its ids and names refer to. */
  async function save(form: ManualFormState, draft: Draft) {
    if (savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setSaveProblem(null);
    setRemoved(null);
    try {
      // A catalogue still loading is waited for; a failed one is asked for again.
      let choices = catalog.choices;
      if (catalog.status !== "ready") choices = (await (catalog.status === "loading" && catalogRequest.current ? catalogRequest.current : fetchCatalog())) ?? [];
      // It may have arrived after Save was pressed; `form` still has the draft's own names.
      form = withCatalogNames(form, draft.protocol, choices);
      const found = [...validateManualProtocol(form), ...measureProblems(form, draft.protocol, choices, choices.length === 0)];
      if (found.length) {
        setRefusals((count) => count + 1);
        return;
      }
      await send(form, draft, choices);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  async function send(form: ManualFormState, draft: Draft, choices: MeasureChoice[]) {
    const lookupIn = (text: string) => findIn(choices, text);
    const existing = savedMeasures(draft.protocol, choices);
    const measures = form.measures;
    const saved = (text: string): string | undefined => (isOwn(text) ? ownId(text) : existing[text]);
    const idOf = (text: string) => saved(text) ?? lookupIn(text)!.id;
    const studyCode = form.studyCode === true || studyCodeNeed(form, draft.protocol, choices) !== null;
    const conditions = form.conditions.map((c) => c.name.trim());
    const fields: ManualProtocolFields = {
      title: form.title.trim(),
      researchQuestions: form.questions.map((q) => q.text.trim()),
      questionsFrom: form.questions.map((q) => q.from),
      design: form.design,
      factors: form.levels ? [form.levels.slice(0, 2), form.levels.slice(2)].map((factor) => factor.map((level) => level.trim())) : [],
      secondFactor: form.levels && form.split ? "between-subjects" : null,
      mainAnswer: mainAnswerOf(form),
      groups: chosenDesign === "groups" || (Boolean(form.levels) && secondFactor === "groups"),
      conditions,
      conditionsFrom: form.conditions.map((c) => c.from),
      controlConditions: form.conditions.filter((c) => form.aiRules && c.control).map((c) => c.name.trim()),
      aiAccess: aiRulesToSave(form),
      participantDescription: form.participantDescription.trim(),
      plannedParticipants: Number(form.plannedParticipants),
      ...(form.differ !== undefined ? { conditionsDiffer: form.differ.trim() } : {}),
      ...(form.ethics !== undefined && form.ethics.trim() !== ethicsStated(draft.protocol ?? {}) ? { ethicsRef: form.ethics.trim() } : {}),
      ...(form.places !== undefined ? { places: lines(form.places) } : {}),
      taskDescription: form.tasks[0].description.trim(),
      taskEdits: form.tasks.map((task) => ({
        id: task.id,
        title: task.title.trim(),
        description: task.description.trim(),
        minutes: task.minutes ? Number(task.minutes) : null,
        materials: task.materials.trim(),
        version: task.version.trim(),
        questionnaires: form.questionnaires.filter((survey) => survey.tasks?.includes(task.key)).map(({ id }) => id),
      })),
      sessionMinutes: Number(form.sessionMinutes),
      measures: measures.map((text) => labelOf(text).slice(0, 100)),
      measureIds: measures.filter((text) => !saved(text)).map((text) => lookupIn(text)!.id),
      existingMeasureIds: measures.map(saved).filter((id) => id !== undefined),
      typedMeasures: true,
      measureQuestions: Object.fromEntries([...measures.map((text) => [idOf(text), answeredPlace(form, text)]), ...[RESULTS, AREAS].map((list) => [list, answeredPlace(form, list)])]),
      mainMeasure: measures.includes(mainOf(form)) ? idOf(mainOf(form)) : mainOf(form),
      relate: form.relate === true,
      questionnaires: form.questionnaires.map((survey) => (differs(survey) ? withConditions(survey, form.conditions.map(({ name }) => name.trim())) : survey)),
      results: resultsFrom(form.results ?? "", draft.protocol ?? {}),
      areas: lines(form.areas ?? ""),
      // The order of the conditions or, where each person has one, of the tasks.
      counterbalanced: (form.design === "within-subjects" ? form.order : form.taskOrder) === "balanced",
      tasksPerCondition: eachOptions(form).some((option) => option.value === form.each) ? Number(form.each) || null : null,
      recorders: recordersOf(form, studyCode),
      studyCode,
      ...(draft.id ? { baseCompilationId: draft.id } : {}),
    };
    try {
      const result = await conversationApi.enterProtocol(studyId, fields);
      settle();
      announce("Draft saved");
      await onEntered(result);
      onClose();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setSaveProblem({
          kind: "conflict",
          message: plainErrorMessage(e, "This draft was changed somewhere else after you opened the form."),
          newer: undefined,
        });
        onDraftChanged?.();
        // Learn which draft is current, so "Save and replace" replaces that one on purpose.
        void findNewer();
      } else {
        setSaveProblem({
          kind: "error",
          message:
            e instanceof ApiError && e.status === 404
              ? plainErrorMessage(e, "This study no longer exists, so the draft can’t be saved.")
              : plainErrorMessage(e, "The draft couldn’t be saved. Check your connection, then try again."),
        });
      }
    }
  }

  const findNewer = async () => {
    const [newer, summary] = await Promise.all([
      conversationApi.compile(studyId).then(
        (latest) => ({ id: latest.compilationId, protocol: latest.protocol }),
        () => null,
      ),
      api.studySummary(studyId).catch(() => null),
    ]);
    followName(summary?.name);
    setSaveProblem((p) => (p?.kind === "conflict" ? { ...p, newer } : p));
    return newer;
  };
  /* Keep editing, then save over the newer draft on purpose. */
  const replaceNewer = async () => {
    if (saveProblem?.kind !== "conflict" || !form) return;
    const newer = saveProblem.newer ?? (await findNewer());
    if (!newer?.protocol) {
      setSaveProblem({ ...saveProblem, message: "The newer draft couldn’t be loaded, so nothing was replaced. Check your connection, then try again.", newer: null });
      return;
    }
    // Names and ids the newer draft no longer has would be refused.
    const rebased = rebaseForm(form, opened.current.conditions, newer.protocol);
    setBase({ ...newer, state: formFromProtocol(newer.protocol, { studyName: opened.current.title }) });
    setForm(rebased);
    setCompilationId(newer.id);
    opened.current.conditions = asArray(newer.protocol.conditions).map(String);
    void save(rebased, newer);
  };

  const loadNewer = async () => {
    setSaveProblem(null);
    setRefusals(0);
    setRemoved(null);
    clearSavedForm(studyId);
    const result = await loadDraft({ restore: false });
    if (result) announce("Loaded the newer draft");
  };

  /* ---- Closing ---- */

  const requestClose = () => {
    if (savingRef.current) return;
    if (dirty) {
      focusBeforeConfirm.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setConfirmDiscard(true);
      return;
    }
    onClose();
  };
  const keepEditing = () => {
    setConfirmDiscard(false);
    const back = focusBeforeConfirm.current;
    // After the question closes, focus returns to where the researcher was.
    setTimeout(() => (back?.isConnected ? back : titleRef.current)?.focus(), 0);
  };
  const discard = () => {
    settle();
    setConfirmDiscard(false);
    onClose();
  };

  const startOver = () => {
    if (!base || savingRef.current) return;
    setForm(base.state);
    setCompilationId(base.id);
    opened.current = { title: base.state.title, conditions: asArray(base.protocol?.conditions).map(String) };
    setRestored(false);
    setRefusals(0);
    setRemoved(null);
    clearSavedForm(studyId);
    pendingFocus.current = fieldId.title;
    announce("Your earlier changes were cleared");
  };

  /* ---- Rendering ---- */

  const formId = "manual-protocol-form";
  const locked = saving;
  const schedule = form ? longestSchedule(form) : 0;
  const session = Number(form?.sessionMinutes);
  const every = !form || form.conditions.length === 2 ? "both conditions" : form.conditions.length > 2 ? "every condition" : "the one condition";
  const single = form?.conditions.length === 1;
  const chooseDesign = (value: string) => {
    if (!form || savingRef.current) return;
    setRemoved(null);
    if (form.levels) factorsBefore.current = { levels: form.levels, split: form.split, groups: form.groups };
    const relate = value === "related";
    if (value !== "one" && !relate) {
      const [only] = form.conditions;
      const before = comparedBefore.current;
      const conditions = form.levels ? before ?? form.conditions : !single ? form.conditions : before ? [{ ...before[0], control: only.control, ai: only.ai }, ...before.slice(1)] : [{ ...only, name: only.name === EVERYONE ? "" : only.name }, emptyCondition(form.conditions)];
      if (value === "factors") {
        comparedBefore.current = conditions;
        const { levels = [conditions[0].name, conditions[1].name, "", ""], split = false, groups = false } = factorsBefore.current ?? {};
        set({ design: "within-subjects", groups, levels, split, relate, conditions: combined(levels, conditions) });
      } else set({ design: value === "groups" ? "between-subjects" : (value as Design), groups: value === "groups", levels: undefined, split: false, relate, conditions });
    } else if (single) set({ relate });
    else {
      if (!form.levels) comparedBefore.current = form.conditions;
      // Each participant then does every task, as in a between-subjects study.
      set({ design: "between-subjects", each: "", levels: undefined, split: false, relate, conditions: [{ ...form.conditions[0], name: form.conditions[0].name.trim() || EVERYONE }] });
    }
  };
  const setLevel = (index: number, name: string) =>
    update((s) => {
      const levels = s.levels!.map((level, i) => (i === index ? name : level));
      return { ...s, levels, conditions: combined(levels, s.conditions) };
    });
  const chosenDesign = form && single && form.relate ? "related" : !form || single ? "one" : form.levels ? "factors" : form.design === "between-subjects" && form.groups ? "groups" : form.design;
  const secondFactor = !form?.split ? "within-subjects" : form.groups ? "groups" : "between-subjects";
  const minimum = form ? minParticipants(form) : 4;
  const studyCodeNeeded = form ? studyCodeNeed(form, base?.protocol, catalog.choices) : null;
  const usesStudyCode = studyCodeNeeded !== null || form?.studyCode === true;
  /* Choosing a measure brings the recorder it needs. */
  const offered = unique([
    ...Object.keys(MEASURE_HINTS),
    ...catalog.choices.filter((choice) => choice.recorders?.length).map((choice) => choice.construct),
    ...(base?.state.measures ?? []),
    ...added,
    ...(form?.measures ?? []),
  ]);
  const options = offered.filter((measure) => !isOwn(measure)).concat(own.filter(({ several }) => !several).map(({ key }) => key));
  const groupOf = (measure: string): MeasureGroup => {
    const choice = choiceFor(measure);
    return (
      MEASURE_GROUPS.find((group) => measure in MEASURES[group]) ??
      (choice?.recorders?.includes("gaze") ? "With an eye tracker" : choice && !choice.recorders?.length && !isAsked(choice.fields) ? "Programming" : "Any study")
    );
  };
  /* Which question a measure answers: asked once there are several. */
  const answer = (measure: string) => ({
    value: form ? String(answeredPlace(form, measure)) : undefined,
    onValueChange: (place: string) => update((s) => ({ ...s, answers: { ...s.answers, [measure]: s.questions[Number(place)].key } })),
    options: (form?.questions ?? []).map(({ text }, place) => ({ value: String(place), label: text.trim() ? `${place + 1}. ${text.trim()}` : `Research question ${place + 1}` })),
  });
  const measureGrid = form && form.questions.length > 1 ? "flex flex-col gap-1" : "form-grid gap-y-2";
  const measureBox = (measure: string): ReactNode => {
    if (!form) return null;
    const choice = choiceFor(measure);
    const asked = own.find(({ key }) => key === measure);
    const never = asked && notCompared(form, asked.survey);
    const compatible = !never && (!choice || Boolean(choice.recipeByDesign[form.design]));
    const checked = form.measures.includes(measure);
    const problem = errorFor(fieldId.measure(measure));
    const box = (
      <Checkbox
        key={measure}
        id={fieldId.measure(measure)}
        label={asked?.label ?? labelOf(measure)}
        aria-invalid={problem ? true : undefined}
        description={
          problem ? (
            <span className="text-critical">{problem}</span>
          ) : never ? (
            !asked.several && never
          ) : !compatible ? (
            `Can’t be analysed in a ${designWord(form.design)} study.`
          ) : MEASURE_HINTS[measure]
        }
        disabled={!checked && (selected >= LIMITS.measures || !compatible)}
        aria-disabled={locked || undefined}
        checked={checked}
        onChange={() => choose(measure, !checked)}
      />
    );
    if (form.questions.length < 2) return box;
    return (
      <div key={measure} className="grid min-h-[var(--control-height)] grid-cols-2 items-center gap-x-4">
        {box}
        {checked && <Select aria-label={`Question answered by ${labelOf(measure)}`} {...answer(measure)} />}
      </div>
    );
  };
  /* The recorders the chosen measures are computed from, each with the measure that needs it. */
  const neededRecorders = new Map([
    ...lines(form?.areas ?? "").map((name) => ["gaze", areaMeasure(name)] as const),
    ...(form?.measures ?? []).flatMap((text) => {
      const { recorders = [], orRecorders = [] } = choiceFor(text) ?? {};
      return orRecorders.some((name) => form?.recorders?.includes(name)) ? [] : recorders.map((name) => [name, measureLabel(text)] as const);
    }),
  ]);

  /* A part of the form that only some studies use is there once the study uses it, and then stays while the form is
   * open, so that nothing goes away under the pointer. Other measures finds those of every group. */
  const uses = (part: string, now: boolean) => {
    if (now) inUse.current.add(part);
    return inUse.current.has(part);
  };
  const recorded = new Set([...(form ? recordersOf(form, usesStudyCode) : []), ...neededRecorders.keys()]);
  const groupShown = (group: MeasureGroup) => {
    const chosen = uses(group, options.some((measure) => groupOf(measure) === group && Boolean(form?.measures.includes(measure))));
    if (chosen || group === "Any study") return true;
    if (group === "With an eye tracker") return recorded.has("gaze") || recorded.has("intellij");
    return usesStudyCode || recorded.has("agents") || recorded.has(group === "With an AI" ? "browser" : "intellij");
  };
  const areasShown = uses("areas", Boolean(form?.areas?.trim())) || recorded.has("gaze");
  const versionShown = uses("version", Boolean(form?.tasks.some(({ version }) => version))) || usesStudyCode;
  const ruleDetailsShown = uses("rules", Boolean(form && (form.deviation !== "itt" || form.conditions.some(({ ai }) => ai.enforcement.length + ai.verification.length))));

  const removedRow = (kind: Removed["kind"], index: number): ReactNode => {
    if (!removed || removed.kind !== kind || removed.index !== index) return null;
    const what = kind === "question" ? "Research question" : kind === "condition" ? "Condition" : kind === "task" ? "Task" : "Questionnaire";
    const name =
      kind === "condition" ? (removed.item as ConditionDraft).name.trim() : kind === "task" || kind === "questionnaire" ? (removed.item as TaskDraft | Survey).title.trim() : "";
    return (
      <div key={`removed-${kind}`} className="flex min-h-[var(--control-height)] flex-wrap items-center gap-x-3 gap-y-1">
        <p className="type-body text-text-muted">
          {what} {index + 1}
          {name ? (
            <>
              {" "}
              (<bdi>{name}</bdi>)
            </>
          ) : null}{" "}
          removed.
        </p>
        <Button ref={undoRef} type="button" variant="plain" size="sm" aria-label={`Undo removing ${what.toLowerCase()} ${index + 1}`} onClick={undo}>
          Undo
        </Button>
      </div>
    );
  };

  const addButton = (kind: Exclude<Removed["kind"], "questionnaire">, label: string, count: number, max: number, limitText: string) =>
    count < max ? (
      <Button
        id={`manual-add-${kind}`}
        type="button"
        variant="plain"
        size="sm"
        className="-ml-3 self-start"
        aria-disabled={locked || undefined}
        onClick={() => add(kind)}
      >
        {label}
      </Button>
    ) : (
      <p id={`manual-add-${kind}`} tabIndex={-1} className="type-note text-text-muted">
        {limitText}
      </p>
    );

  const header = (
    <DialogHeader>
      <DialogTitle>Protocol details</DialogTitle>
      <DialogDescription>Saving replaces the draft. Then review it and apply it.</DialogDescription>
    </DialogHeader>
  );

  if (load.status !== "ready" || !form) {
    return (
      <Dialog open onOpenChange={(next) => !next && onClose()}>
        <DialogContent className="dialog--form">
          {header}
          <DialogBody>
            {load.status === "failed" ? (
              <Notice kind="problem" onRetry={() => void loadDraft({ restore: true })}>
                Your saved draft couldn’t be loaded. Check your connection, then try again.
              </Notice>
            ) : (
              <Loading>Loading your draft…</Loading>
            )}
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  const selected = form.measures.length;
  const scheduleProblem = schedule === null || (schedule === 0 ? Boolean(errorFor(fieldId.schedule)) : Number.isInteger(session) && session >= 15 && schedule > session);

  return (
    <Dialog open onOpenChange={(next) => !next && requestClose()}>
      <DialogContent className="dialog--form" initialFocus={{ get current() { return document.getElementById(focusField ?? fieldId.title); } }}>
        {header}
        <DialogBody className="form-body">
          <SectionIndex sections={SECTIONS} />
          <form id={formId} noValidate onSubmit={submit} className="relative flex min-w-0 flex-col gap-section" aria-busy={saving || undefined}>
            {restored && (
              <Notice
                action={
                  <Button type="button" variant="secondary" size="sm" aria-disabled={locked || undefined} onClick={startOver}>
                    Start over
                  </Button>
                }
              >
                Restored the changes you hadn’t saved.
              </Notice>
            )}

            {problems.length > 0 && (
              <div
                ref={summaryRef}
                tabIndex={-1}
                role="group"
                aria-labelledby="manual-problems-title"
                className="rounded-plate bg-critical-wash px-4 py-3"
              >
                <p id="manual-problems-title" className="flex items-center gap-2 type-label text-critical">
                  <CircleAlert className="size-4 shrink-0" aria-hidden />
                  {problems.length === 1 ? "1 thing to fix before saving" : `${problems.length} things to fix before saving`}
                </p>
                <ul className="mt-2 flex flex-col gap-1 pl-6 type-body text-text">
                  {problems.map((p, i) => (
                    <li key={`${p.id}-${i}`} className="list-disc">
                      <a
                        href={`#${p.id}`}
                        className="text-accent underline underline-offset-2"
                        onClick={(e) => {
                          e.preventDefault();
                          focusProblem(p.id);
                        }}
                      >
                        {p.label}
                      </a>
                      : {p.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <section className="form-section" aria-labelledby="manual-h-study">
              <h3 id="manual-h-study" tabIndex={-1} className="type-subhead text-text outline-none">
                Study
              </h3>
              <Field id={fieldId.title} label="Study name" required hint="Saving also renames the study." error={errorFor(fieldId.title)}>
                <Input
                  ref={titleRef}
                  dir="auto"
                  maxLength={LIMITS.title.max}
                  autoComplete="off"
                  readOnly={locked}
                  value={form.title}
                  onChange={(e) => set({ title: e.target.value })}
                />
              </Field>
              {form.questions.map((question, i) => (
                <div key={question.key} className="contents">
                  {removedRow("question", i)}
                  <Field
                    id={fieldId.question(i)}
                    label={form.questions.length > 1 ? `Research question ${i + 1}` : "Research question"}
                    required
                    error={errorFor(fieldId.question(i))}
                    action={
                      form.questions.length > 1 ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="-my-1.5 -mr-3"
                          aria-label={`Remove research question ${i + 1}`}
                          aria-disabled={locked || undefined}
                          onClick={() => remove("question", i)}
                        >
                          Remove
                        </Button>
                      ) : undefined
                    }
                  >
                    <Textarea
                      autoGrow
                      rows={2}
                      maxLength={500}
                      dir="auto"
                      readOnly={locked}
                      value={question.text}
                      onChange={(e) => setQuestion(i, e.target.value)}
                    />
                  </Field>
                </div>
              ))}
              {removedRow("question", form.questions.length)}
              {addButton("question", "Add research question", form.questions.length, LIMITS.questions, `Up to ${LIMITS.questions} research questions.`)}
            </section>

            <section className="form-section" aria-labelledby="manual-h-design">
              <h3 id="manual-h-design" tabIndex={-1} className="type-subhead text-text outline-none">
                Design and conditions
              </h3>
              <div className="form-grid">
                <Field
                  id={fieldId.design}
                  label="Study design"
                  hint={designOptions(every).find((option) => option.value === chosenDesign)?.hint}
                >
                  <Select value={chosenDesign} onValueChange={chooseDesign} options={designOptions(every)} />
                </Field>
                {form.design === "within-subjects" && form.conditions.length > 1 && (
                  <Field id={fieldId.order} label="Order of conditions" hint={ORDER_OPTIONS.find((option) => option.value === form.order)?.hint}>
                    <Select value={form.order} onValueChange={(v) => set({ order: v as ConditionOrder })} options={ORDER_OPTIONS} />
                  </Field>
                )}
              </div>
              <div className="form-grid">
                {form.levels?.map((level, i) => (
                  <Field key={i} id={fieldId.level(i)} label={levelLabel(i)} required error={errorFor(fieldId.level(i))}>
                    <Input
                      dir="auto"
                      maxLength={LIMITS.level}
                      autoComplete="off"
                      placeholder={["e.g. Old layout", "e.g. New layout", ...SECOND_EXAMPLES[secondFactor]][i]}
                      readOnly={locked}
                      value={level}
                      onChange={(e) => setLevel(i, e.target.value)}
                    />
                  </Field>
                ))}
                {form.levels && (
                  <Field id={fieldId.second} label="Design of the second factor" hint={SECOND_OPTIONS.find((option) => option.value === secondFactor)?.hint}>
                    <Select
                      value={secondFactor}
                      onValueChange={(value) => set({ split: value !== "within-subjects", groups: value === "groups", mainAnswer: undefined })}
                      options={SECOND_OPTIONS}
                    />
                  </Field>
                )}
                {form.levels && (
                  <Field id={fieldId.mainAnswer} label="Main question" hint={mainAnswerOf(form) === "all" ? "Each is corrected for the other two." : "It needs no correction for the other two."}>
                    <Select
                      value={mainAnswerOf(form)!}
                      onValueChange={(mainAnswer) => set({ mainAnswer })}
                      options={["interaction", "first", ...(form.split && form.mainAnswer !== "second" ? [] : ["second"]), "all"].map((value) => ({
                        value,
                        label: answerLabel(value, [form.levels!.slice(0, 2), form.levels!.slice(2)], Boolean(form.split)),
                      }))}
                    />
                  </Field>
                )}
                {!form.levels && form.conditions.map((condition, i) => (
                  <div key={condition.key} className="contents">
                    {removedRow("condition", i)}
                    <Field
                      id={fieldId.condition(i)}
                      label={single ? "Condition" : `Condition ${i + 1}`}
                      hint={single ? "The name it has in the data and the exports." : undefined}
                      required
                      error={errorFor(fieldId.condition(i))}
                      action={
                        form.conditions.length > LIMITS.conditions.min ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="-my-1.5 -mr-3"
                            aria-label={`Remove condition ${i + 1}`}
                            aria-disabled={locked || undefined}
                            onClick={() => remove("condition", i)}
                          >
                            Remove
                          </Button>
                        ) : undefined
                      }
                    >
                      <Input
                        dir="auto"
                        maxLength={80}
                        autoComplete="off"
                        placeholder={(chosenDesign === "groups" ? ["e.g. Novices", "e.g. Experts"] : ["e.g. Old design", "e.g. New design"])[i]}
                        readOnly={locked}
                        value={condition.name}
                        onChange={(e) => setCondition(i, { name: e.target.value })}
                      />
                    </Field>
                  </div>
                ))}
                {removedRow("condition", form.conditions.length)}
              </div>
              {!single && !form.levels && addButton("condition", "Add condition", form.conditions.length, LIMITS.conditions.max, `Up to ${LIMITS.conditions.max} conditions.`)}
              {!single && (
                <Field
                  id={fieldId.differ}
                  label="How they differ (optional)"
                  hint={
                    chosenDesign === "groups" || (form.levels && secondFactor === "groups")
                      ? "Such as how many years of experience make someone an expert."
                      : form.design === "within-subjects" && form.order === "fixed"
                        ? "What happens between them, such as a training, how long it takes and when."
                        : "What one has that another doesn’t."
                  }
                >
                  <Textarea
                    autoGrow
                    rows={2}
                    maxLength={2000}
                    dir="auto"
                    readOnly={locked}
                    value={form.differ ?? ""}
                    onChange={(e) => set({ differ: e.target.value })}
                  />
                </Field>
              )}
            </section>

            <section className="form-section" aria-labelledby="manual-h-people">
              <h3 id="manual-h-people" tabIndex={-1} className="type-subhead text-text outline-none">
                Participants
              </h3>
              <div className="form-grid">
                <Field
                  id={fieldId.participants}
                  label="Who takes part"
                  required
                  className="span-2"
                  error={errorFor(fieldId.participants)}
                >
                  <Input
                    dir="auto"
                    maxLength={240}
                    placeholder="e.g. University students"
                    readOnly={locked}
                    value={form.participantDescription}
                    onChange={(e) => set({ participantDescription: e.target.value })}
                  />
                </Field>
                <Field id={fieldId.planned} label="Planned participants" required hint="Plan works out how many you need." error={errorFor(fieldId.planned)}>
                  <Input
                    type="number"
                    inputMode="numeric"
                    min={minimum}
                    max={1000}
                    stepper
                    quantity
                    readOnly={locked}
                    value={form.plannedParticipants}
                    onChange={(e) => set({ plannedParticipants: e.target.value })}
                  />
                </Field>
                <Field id={fieldId.ethics} label="Ethics approval" hint="Its number, or where it stands.">
                  <Input
                    dir="auto"
                    maxLength={200}
                    readOnly={locked}
                    value={form.ethics ?? ""}
                    onChange={(e) => set({ ethics: e.target.value })}
                  />
                </Field>
                <Field
                  id={fieldId.places}
                  label="Places"
                  className="span-2"
                  hint="Only if there are several, such as two labs. One per line."
                  error={errorFor(fieldId.places)}
                >
                  <Textarea autoGrow rows={1} dir="auto" readOnly={locked} value={form.places ?? ""} onChange={(e) => set({ places: e.target.value })} />
                </Field>
              </div>
            </section>

            <section className="form-section" aria-labelledby="manual-h-task">
              <h3 id="manual-h-task" tabIndex={-1} className="type-subhead text-text outline-none">
                Tasks
              </h3>
              <p className="max-w-reading type-body text-text-muted">
                {single
                  ? form.design === "between-subjects" && !(form.each && Number(form.each) < mostEach(form))
                    ? "Each participant does every task."
                    : `Each participant does ${Number(form.each) > 1 ? `${form.each} tasks` : "one task"}. StudyLoop balances which.`
                  : form.design === "within-subjects"
                  ? `Each participant does ${Number(form.each) > 1 && Number(form.each) <= mostEach(form) ? `${form.each} tasks` : "one task"} per condition. ${
                      form.olderSchedule
                        ? "Tasks rotate across participants."
                        : form.order === "fixed" && form.tasks.length > 1
                          ? "StudyLoop balances which task runs in which condition, so none always has the same one."
                          : "StudyLoop balances which task comes first and which condition it runs in."
                    }`
                  : form.each && Number(form.each) < mostEach(form)
                    ? "Each participant does some of the tasks in their condition. StudyLoop balances which ones."
                    : "Each participant does every task in their condition."}
              </p>
              <div className="form-grid">
                <Field id={fieldId.minutes} label="Visit length" hint="All of a participant’s sessions together, even on different days." required error={errorFor(fieldId.minutes)}>
                  <Input
                    type="number"
                    inputMode="numeric"
                    min={15}
                    max={1440}
                    step={5}
                    stepper
                    unit="min"
                    quantity
                    readOnly={locked}
                    value={form.sessionMinutes}
                    onChange={(e) => set({ sessionMinutes: e.target.value })}
                  />
                </Field>
                {eachOptions(form).length > 1 && (
                  <Field id={fieldId.each} label={form.design === "within-subjects" && !single ? "Tasks per condition" : "Tasks per participant"}>
                    <Select
                      value={eachOptions(form).some((option) => option.value === form.each) ? form.each : "default"}
                      onValueChange={(v) => set({ each: v })}
                      options={eachOptions(form)}
                    />
                  </Field>
                )}
                {form.design === "between-subjects" && form.tasks.length > 1 && !(form.each && Number(form.each) < mostEach(form)) && (
                  <Field id={fieldId.taskOrder} label="Order of tasks" hint={TASK_ORDER_OPTIONS.find((option) => option.value === (form.taskOrder ?? "fixed"))?.hint}>
                    <Select value={form.taskOrder ?? "fixed"} onValueChange={(v) => set({ taskOrder: v as ConditionOrder })} options={TASK_ORDER_OPTIONS} />
                  </Field>
                )}
              </div>
              <div className="flex flex-col">
                {form.tasks.map((task, index) => {
                  const runsIn = task.conditions.length
                    ? task.conditions.map((origin) => currentConditionName(form.conditions, origin)).filter((name): name is string => Boolean(name))
                    : [];
                  const everyCondition = !task.conditions.length || (runsIn.length === form.conditions.length && form.conditions.every((c) => c.from && task.conditions.includes(c.from)));
                  return (
                    <div key={task.key} className="contents">
                      {removedRow("task", index)}
                      <div
                        role="group"
                        aria-labelledby={`manual-task-h-${task.key}`}
                        className={index > 0 || (removed?.kind === "task" && removed.index === 0) ? "flex flex-col gap-4 border-t border-border pt-5 mt-5" : "flex flex-col gap-4"}
                      >
                        <div className="flex min-h-[var(--control-height)] items-center justify-between gap-2">
                          <h4 id={`manual-task-h-${task.key}`} className="type-label text-text">
                            Task {index + 1}
                          </h4>
                          {form.tasks.length > 1 && (
                            <div className="-mr-3 flex items-center gap-1">
                              <Button
                                id={`manual-move-${task.key}-up`}
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={`Move task ${index + 1} up`}
                                aria-disabled={index === 0 || locked || undefined}
                                onClick={() => moveTask(index, -1)}
                              >
                                <ArrowUp aria-hidden />
                              </Button>
                              <Button
                                id={`manual-move-${task.key}-down`}
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={`Move task ${index + 1} down`}
                                aria-disabled={index === form.tasks.length - 1 || locked || undefined}
                                onClick={() => moveTask(index, 1)}
                              >
                                <ArrowDown aria-hidden />
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                aria-label={`Remove task ${index + 1}`}
                                aria-disabled={locked || undefined}
                                onClick={() => remove("task", index)}
                              >
                                Remove
                              </Button>
                            </div>
                          )}
                        </div>
                        <Field
                          id={fieldId.taskDescription(index)}
                          label="What participants do"
                          required
                          error={errorFor(fieldId.taskDescription(index))}
                        >
                          <Textarea
                            autoGrow
                            rows={2}
                            maxLength={5000}
                            dir="auto"
                            readOnly={locked}
                            value={task.description}
                            onChange={(e) => setTask(index, { description: e.target.value })}
                          />
                        </Field>
                        <div className="form-grid">
                          <Field
                            id={fieldId.taskTitle(index)}
                            label="Name (optional)"
                            error={errorFor(fieldId.taskTitle(index))}
                          >
                            <Input dir="auto" maxLength={80} readOnly={locked} value={task.title} onChange={(e) => setTask(index, { title: e.target.value })} />
                          </Field>
                          <Field id={fieldId.taskMinutes(index)} label="Expected time (optional)" error={errorFor(fieldId.taskMinutes(index))}>
                            <Input
                              type="number"
                              inputMode="numeric"
                              min={1}
                              max={1440}
                              step={1}
                              unit="min"
                              quantity
                              readOnly={locked}
                              value={task.minutes}
                              onChange={(e) => setTask(index, { minutes: e.target.value })}
                            />
                          </Field>
                        </div>
                        {!everyCondition && (
                          <p className="type-note text-text-muted">
                            {runsIn.length ? (
                              <>
                                Runs only in{" "}
                                {runsIn.map((name, i) => (
                                  <span key={i}>
                                    {i > 0 && (i === runsIn.length - 1 ? " and " : ", ")}
                                    <bdi>{name}</bdi>
                                  </span>
                                ))}
                                .
                              </>
                            ) : (
                              "Runs in no condition: its condition was removed."
                            )}
                          </p>
                        )}
                        <div className="form-grid">
                          <Field id={fieldId.taskMaterials(index)} label="Materials (optional)">
                            <Input dir="auto" maxLength={600} placeholder="e.g. a document, folder or repository" readOnly={locked} value={task.materials} onChange={(e) => setTask(index, { materials: e.target.value })} />
                          </Field>
                          {versionShown && (
                            <Field id={fieldId.taskVersion(index)} label="Version (optional)">
                              <Input dir="auto" maxLength={120} placeholder="e.g. a date, release or commit" readOnly={locked} value={task.version} onChange={(e) => setTask(index, { version: e.target.value })} />
                            </Field>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
                {removedRow("task", form.tasks.length)}
              </div>
              {addButton("task", "Add task", form.tasks.length, LIMITS.tasks, `Up to ${LIMITS.tasks} tasks.`)}
              <p
                id={fieldId.schedule}
                tabIndex={-1}
                className={scheduleProblem ? "flex items-start gap-1 type-note text-critical" : "type-note text-text-muted"}
              >
                {scheduleProblem && <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />}
                <span>
                  {schedule === null
                    ? `${form.conditions.length > 2 ? "At least one condition" : "A condition"} has no task. Add a task that runs in every condition.`
                    : schedule === 0
                      ? (errorFor(fieldId.schedule) ?? "The tasks have no expected time yet.")
                      : scheduleProblem
                        ? `The tasks take up to ${schedule} minutes, longer than the ${session}-minute visit. Shorten a task or lengthen the visit.`
                        : `Each participant’s tasks take up to ${schedule} of ${form.sessionMinutes ? `the ${form.sessionMinutes}` : "the visit’s"} minutes.`}
                </span>
              </p>
              {form.design === "within-subjects" && form.tasks.length < conditionsEach(form) && (
                <Notice kind="note">Participants repeat a task across conditions, so practice may affect the comparison.</Notice>
              )}
            </section>

            <fieldset className="form-section" id={fieldId.recorders} tabIndex={-1} aria-describedby={`${fieldId.recorders}-hint`}>
              <legend className="mb-[var(--field-gap)]">
                <h3 id="manual-h-recorded" tabIndex={-1} className="type-subhead text-text outline-none">What is recorded</h3>
              </legend>
              <p id={`${fieldId.recorders}-hint`} className="max-w-reading type-body text-text-muted">
                StudyGaze records on the study’s own Mac, always with the screen, and asks the questionnaires. StudyCode
                runs in VS Code on each participant’s computer.
              </p>
              <div className="form-grid gap-y-2">
                {Object.entries(STUDYGAZE_RECORDERS).map(([name, { label, records }]) => {
                  const chosen = unique([...recordersOf(form, usesStudyCode), ...neededRecorders.keys()]);
                  const needed = neededRecorders.get(name);
                  const implied = Boolean(needed) || (name === "screen" && chosen.some((other) => other !== "screen" && other in STUDYGAZE_RECORDERS));
                  return (
                    <Checkbox
                      key={name}
                      label={label}
                      description={needed ? `Needed to measure “${needed}”.` : records}
                      disabled={implied}
                      aria-disabled={locked || undefined}
                      checked={implied || chosen.includes(name)}
                      onChange={() => set({ recorders: chosen.includes(name) ? chosen.filter((other) => other !== name) : [...chosen, name] })}
                    />
                  );
                })}
                <Checkbox
                  label="StudyCode in VS Code"
                  description={studyCodeNeeded ?? "Edits, test runs and the questionnaires."}
                  disabled={studyCodeNeeded !== null}
                  aria-disabled={locked || undefined}
                  checked={usesStudyCode}
                  onChange={() => set({ studyCode: !usesStudyCode })}
                />
              </div>
            </fieldset>

            {/* Before the questionnaires: ticking a measure can add one, and nothing above the tick may move. */}
            <fieldset
              className="form-section"
              id={fieldId.measures}
              tabIndex={-1}
              aria-describedby={errorFor(fieldId.measures) ? `${fieldId.measures}-error` : undefined}
            >
              <legend className="mb-[var(--field-gap)] flex w-full items-baseline justify-between gap-2">
                <h3 id="manual-h-measures" tabIndex={-1} className="type-subhead text-text outline-none">Measures</h3>
                {selected >= LIMITS.measures && <span className="type-caption text-text-muted">Up to {LIMITS.measures} measures.</span>}
              </legend>
              {catalog.status === "failed" && (
                <Notice kind="problem" onRetry={() => void fetchCatalog()}>
                  The list of measures couldn’t be loaded. Your choices are kept.
                </Notice>
              )}
              {errorFor(fieldId.measures) && (
                <p id={`${fieldId.measures}-error`} className="flex items-start gap-1 type-note text-critical">
                  <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
                  {errorFor(fieldId.measures)}
                </p>
              )}
              {MEASURE_GROUPS.filter(groupShown).map((group) => (
                <div key={group} role="group" aria-label={group} className="flex flex-col gap-2">
                  <p className="type-label text-text">{group}</p>
                  <div className={measureGrid}>{options.filter((measure) => groupOf(measure) === group).map(measureBox)}</div>
                </div>
              ))}
              {form.questionnaires.map((survey) => {
                const mine = own.filter(({ several, survey: from }) => several && from === survey);
                const more = mine.filter(({ key, long }) => long && !offered.includes(key));
                const listed = mine.filter((one) => !more.includes(one));
                const never = notCompared(form, survey);
                if (!mine.length) return null;
                return (
                  <div key={survey.id} role="group" aria-labelledby={fieldId.from(survey.id)} className="flex flex-col gap-2">
                    <div>
                      <p id={fieldId.from(survey.id)} className="type-label text-text">From “{survey.title}”</p>
                      {never && !mine.some(({ key }) => errorFor(fieldId.measure(key))) && <p className="type-note text-text-muted">{never}</p>}
                    </div>
                    {listed.length > 0 && <div className={measureGrid}>{listed.map(({ key }) => measureBox(key))}</div>}
                    {more.length > 0 && (
                      <Select
                        aria-label={`More from “${survey.title}”`}
                        disabled={locked || selected >= LIMITS.measures || Boolean(never)}
                        placeholder={survey.scales?.length ? "Add a score or a question…" : "Add a question…"}
                        onValueChange={(measure) => {
                          setAdded((before) => unique([...before, measure]));
                          choose(measure, true);
                          announce(`${labelOf(measure)} added`);
                        }}
                        options={more.map(({ key, label }) => ({ value: key, label }))}
                      />
                    )}
                  </div>
                );
              })}
              <Field
                id={fieldId.results}
                label="Results you enter"
                hint="One per line, for each session. A question is answered with yes or no, and “out of 20” sets the highest number."
                error={errorFor(fieldId.results)}
              >
                <Textarea
                  autoGrow
                  rows={2}
                  dir="auto"
                  placeholder={"Errors\nScore (out of 20)\nFinished the task?"}
                  readOnly={locked}
                  value={form.results ?? ""}
                  onChange={(e) => set({ results: e.target.value })}
                />
              </Field>
              {form.questions.length > 1 && (
                <Field id={fieldId.resultsAnswer} label="They answer">
                  <Select {...answer(RESULTS)} disabled={!form.results?.trim()} />
                </Field>
              )}
              {areasShown && <Field
                id={fieldId.areas}
                label="Areas you draw"
                hint="One per line. You draw them in StudyGaze on your pictures or a session’s video. It measures how much of the looking went there or, with a question mark, whether any did."
                error={errorFor(fieldId.areas)}
              >
                <Textarea
                  autoGrow
                  rows={2}
                  dir="auto"
                  placeholder={"Price tag\nWarning sign?"}
                  readOnly={locked}
                  value={form.areas ?? ""}
                  onChange={(e) => set({ areas: e.target.value })}
                />
              </Field>}
              {areasShown && form.questions.length > 1 && (
                <Field id={fieldId.areasAnswer} label="Areas answer">
                  <Select {...answer(AREAS)} disabled={!form.areas?.trim()} />
                </Field>
              )}
              <Field id={fieldId.other} label="Other measures" hint="Type what you want to measure, then choose a match." error={errorFor(fieldId.other)}>
                <Input
                  placeholder="e.g. mental demand"
                  value={form.other}
                  maxLength={600}
                  autoComplete="off"
                  readOnly={locked}
                  onChange={(e) => set({ other: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter") return;
                    // Enter adds the best match; it never submits the whole form from here.
                    e.preventDefault();
                    const top = suggestions.find((choice) => choice.designCompatible !== false && !form.measures.includes(choice.construct));
                    if (top && selected < LIMITS.measures) addSuggestion(top);
                  }}
                />
              </Field>
              <div className="flex flex-col gap-2 empty:hidden" aria-busy={lookup === "loading" || undefined}>
                {lookup === "loading" && <p className="type-note text-text-muted">Looking for matching measures…</p>}
                {suggestions.map((choice) => {
                  const taken = form.measures.includes(choice.construct);
                  const full = selected >= LIMITS.measures;
                  return (
                    <div key={choice.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                      <p className="min-w-0 flex-1 basis-60 type-note text-text-muted">
                        {choice.description}
                        {choice.designCompatible === false && ` Can’t be analysed in a ${designWord(form.design)} study.`}
                        {full && !taken && " You’ve chosen the most measures a study can have."}
                      </p>
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        aria-label={`Add ${choice.construct}`}
                        disabled={choice.designCompatible === false || taken || full}
                        aria-disabled={locked || undefined}
                        onClick={() => addSuggestion(choice)}
                      >
                        Add {measureLabel(choice.construct)}
                      </Button>
                    </div>
                  );
                })}
                {(lookup === "ready" && suggestions.length === 0) || lookup === "unavailable" ? (
                  <p className="type-note text-text-muted">
                    {lookup === "unavailable" ? "Matching measures couldn’t be looked up. Try typing again." : "No measure StudyLoop can record matches that."}
                  </p>
                ) : null}
              </div>
              {(!single || form.relate) && (
                <Field id={fieldId.main} label="Main measure" hint={single ? "Each of the others is related to it." : "Your conclusion rests on it. The others add detail."}>
                  <Select
                    disabled={!mainOf(form)}
                    value={mainOf(form) || outcomesOf(form)[0]}
                    placeholder="Choose measures first"
                    onValueChange={(main) => set({ main })}
                    options={outcomesOf(form).map((name) => ({ value: name, label: form.measures.includes(name) ? labelOf(name) : name }))}
                  />
                </Field>
              )}
            </fieldset>

            <section className="form-section" aria-labelledby={fieldId.questionnaires}>
              <div>
                <h3 id={fieldId.questionnaires} tabIndex={-1} className="type-subhead text-text outline-none">
                  Questionnaires
                </h3>
                <p className="mt-1 max-w-reading type-body text-text-muted">
                  Ask anything, in any language. What it counts or scores can be chosen as a measure above.
                </p>
              </div>
              <div className="flex flex-col empty:hidden">
                {form.questionnaires.map((survey, index) => (
                  <div key={survey.id} className="contents">
                    {removedRow("questionnaire", index)}
                    <div className="flex items-center justify-between gap-3 py-2">
                      <div className="min-w-0">
                        <p className="type-label text-text">
                          <bdi>{survey.title}</bdi>
                        </p>
                        <p className="type-note text-text-muted">{[upperFirst(questionnaireText(survey, tasksIn(form))), scoresLeft(form, survey)].filter(Boolean).join(". ")}</p>
                        {errorFor(fieldId.questionnaire(index)) && <p className="type-note text-critical">{errorFor(fieldId.questionnaire(index))}</p>}
                      </div>
                      <div className="-mr-3 flex shrink-0 items-center gap-1">
                        <Button
                          id={fieldId.questionnaire(index)}
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`Edit ${survey.title}`}
                          aria-disabled={locked || undefined}
                          onClick={() => setEditing({ survey, index })}
                        >
                          Edit…
                        </Button>
                        <Button type="button" variant="ghost" size="sm" aria-label={`Remove ${survey.title}`} aria-disabled={locked || undefined} onClick={() => remove("questionnaire", index)}>
                          Remove
                        </Button>
                      </div>
                    </div>
                  </div>
                ))}
                {removedRow("questionnaire", form.questionnaires.length)}
              </div>
              {form.questionnaires.length < LIMITS.questionnaires && (
                <div className="-ml-3 flex flex-wrap gap-1">
                  <Button
                    type="button"
                    variant="plain"
                    size="sm"
                    aria-disabled={locked || undefined}
                    onClick={() => setEditing({ survey: newSurvey(form.questionnaires.map(({ id }) => id), "post-task"), index: null })}
                  >
                    New questionnaire…
                  </Button>
                  <Button type="button" variant="plain" size="sm" aria-disabled={locked || undefined} onClick={() => fileRef.current?.click()}>
                    From a file…
                  </Button>
                  <input
                    ref={fileRef}
                    type="file"
                    accept=".lss,.json"
                    hidden
                    aria-label="Questionnaire file"
                    onChange={(e) => {
                      void openFile(e.target.files?.[0]);
                      e.target.value = "";
                    }}
                  />
                </div>
              )}
              {fileProblem && (
                <p role="alert" className="type-note text-critical">
                  {fileProblem}
                </p>
              )}
            </section>

            {/* Last, so that its fields appear below everything else. */}
            <section className="form-section" aria-labelledby={fieldId.aiRules}>
              <h3 id={fieldId.aiRules} tabIndex={-1} className="type-subhead text-text outline-none">
                AI rules
              </h3>
              <Checkbox
                label="This study has rules for AI use"
                description="Who works without AI, which tools the others may use, and how that is checked."
                checked={form.aiRules}
                aria-disabled={locked || undefined}
                onChange={(e) => set({ aiRules: e.target.checked })}
              />
              {form.aiRules && (
                <>
                  <div className="form-grid">
                    {form.conditions.map((condition, i) => (
                      <div key={condition.key} role="group" aria-labelledby={`manual-ai-h-${condition.key}`} className="flex min-w-0 flex-col gap-3">
                        <h4 id={`manual-ai-h-${condition.key}`} className="type-label text-text">
                          <bdi>{condition.name.trim() ? conditionName(condition.name) : `Condition ${i + 1}`}</bdi>
                        </h4>
                        <Checkbox
                          label="Participants work without AI"
                          checked={condition.control}
                          aria-disabled={locked || undefined}
                          onChange={(e) => setCondition(i, { control: e.target.checked })}
                        />
                        {/* Always there, so the tick above moves nothing. */}
                        <Field
                          id={fieldId.aiTools(i)}
                          label="AI tools they may use"
                          hint={condition.control ? "None in this condition." : "One per line. Empty if any is allowed."}
                        >
                          <Textarea
                            autoGrow
                            rows={2}
                            maxLength={600}
                            dir="auto"
                            disabled={condition.control}
                            readOnly={locked}
                            value={condition.ai.tools}
                            onChange={(e) => setCondition(i, { ai: { ...condition.ai, tools: e.target.value } })}
                          />
                        </Field>
                      </div>
                    ))}
                  </div>
                  {!ruleDetailsShown && (
                    <Button
                      type="button"
                      variant="plain"
                      className="-ml-3 self-start"
                      aria-disabled={locked || undefined}
                      onClick={() => {
                        inUse.current.add("rules");
                        pendingFocus.current = fieldId.ruleDetails;
                        update((s) => ({ ...s }));
                      }}
                    >
                      Say how they are kept and checked…
                    </Button>
                  )}
                  {ruleDetailsShown && <>
                  <div id={fieldId.ruleDetails} tabIndex={-1} className="form-grid outline-none">
                    {(
                      [
                        ["How the rules are kept", AI_ENFORCEMENT, "enforcement"],
                        ["How they are checked", AI_CHECKS, "verification"],
                      ] as const
                    ).map(([legend, options, part]) => (
                      <fieldset key={part} className="flex min-w-0 flex-col gap-2">
                        <legend className="mb-3 type-label text-text">{legend}</legend>
                        {Object.entries(options).map(([value, label]) => {
                          // The same for every condition; a protocol from elsewhere can differ between them.
                          const having = form.conditions.filter((c) => c.ai[part].includes(value)).length;
                          const all = having === form.conditions.length;
                          return (
                            <Checkbox
                              key={value}
                              label={label}
                              checked={all}
                              indeterminate={having > 0 && !all}
                              aria-disabled={locked || undefined}
                              onChange={() =>
                                set({ conditions: form.conditions.map((c) => ({ ...c, ai: { ...c.ai, [part]: withMeans(c.ai[part], value, !all, options) } })) })
                              }
                            />
                          );
                        })}
                      </fieldset>
                    ))}
                  </div>
                  <p className="max-w-reading type-body text-text-muted">A check can miss AI use, so none proves that nobody used it.</p>
                  <Field
                    id={fieldId.deviation}
                    label="If someone breaks the rules"
                    hint={AI_DEVIATIONS.find((option) => option.value === form.deviation)?.hint}
                  >
                    <Select value={form.deviation} onValueChange={(deviation) => set({ deviation })} options={AI_DEVIATIONS} />
                  </Field>
                  <Checkbox
                    label="Also analyse everyone in the condition they were given"
                    description="Shows how much the result depends on this choice. StudyLoop records the plan; it doesn’t run this analysis."
                    checked={form.deviation !== "itt" && Boolean(form.sensitivity)}
                    disabled={form.deviation === "itt"}
                    aria-disabled={locked || undefined}
                    onChange={(e) => set({ sensitivity: e.target.checked })}
                  />
                  </>}
                </>
              )}
            </section>
          </form>
        </DialogBody>
        <DialogFooter
          error={saveProblem && (
            <>
              {saveProblem.message}
              {saveProblem.kind === "conflict" && saveProblem.newer !== null && " Load the newer draft, or keep editing and save to replace it."}
            </>
          )}
        >
          {saveProblem?.kind === "conflict" && (
            <Button type="button" variant="plain" onClick={() => void loadNewer()}>
              Load newer draft
            </Button>
          )}
          <Button type="button" variant="secondary" aria-disabled={locked || undefined} onClick={requestClose}>
            Cancel
          </Button>
          {saveProblem?.kind === "conflict" ? (
            <Button type="button" busy={saving || saveProblem.newer === undefined} onClick={() => void replaceNewer()}>
              Save and replace
            </Button>
          ) : (
            <Button type="submit" form={formId} busy={saving}>
              Save draft
            </Button>
          )}
        </DialogFooter>
        {/* Inside, so that a press in it is no press beside the form. */}
        {editing && (
          <QuestionnaireEditor
            survey={editing.survey}
            study={studyId}
            notes={editing.left}
            conditions={form.conditions.map(({ name }) => name.trim()).filter(Boolean)}
            people={peopleIn(form)}
            tasks={tasksIn(form)}
            onDone={keep}
            onClose={() => {
              pendingFocus.current = editing.index === null ? fieldId.questionnaires : fieldId.questionnaire(editing.index);
              setEditing(null);
            }}
          />
        )}
      </DialogContent>
      <Dialog open={confirmDiscard} onOpenChange={(next) => !next && keepEditing()}>
        <DialogContent initialFocus={keepRef}>
          <DialogHeader>
            <DialogTitle>Discard changes?</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <DialogDescription>What you changed in this form since it opened will be lost.</DialogDescription>
          </DialogBody>
          <DialogFooter>
            <Button ref={keepRef} type="button" variant="secondary" onClick={keepEditing}>
              Keep editing
            </Button>
            <Button type="button" variant="danger" onClick={discard}>
              Discard changes
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Dialog>
  );
}
