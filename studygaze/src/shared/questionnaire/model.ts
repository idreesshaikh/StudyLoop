/* A questionnaire as StudyLoop's protocol states it (instruments.surveys) and StudyGaze asks it: its questions, its
 * languages, what is shown to whom, which answers fit, and its scores. protocol/questionnaires.py computes the same
 * from the same cases (cases.json). This folder is the same in StudyLoop and StudyGaze: change it in
 * StudyLoop's platform/src/questionnaire, then copy it. */

export type Value = number | string | string[];
export type Responses = Record<string, Value>;

export interface Scale {
  min: number;
  max: number;
  step?: number;
  lowLabel: string;
  highLabel: string;
  /** What answers between the ends mean, by their number. */
  labels?: Record<string, string>;
}

export interface Option {
  id: string;
  text: string;
  /** Rules out the others, such as "None of these". */
  alone?: true;
}

/** One statement of several that are answered in the same way. */
export interface Row {
  id: string;
  text: string;
  reverse?: boolean;
  correct?: Value;
}

/** A question, with `page` the start of a page, or with `passage` a text to read. How a question is answered is what it
 * has: a scale, options, number or write. */
export interface Item extends Row {
  /** Said below the question. */
  help?: string;
  scale?: Scale;
  options?: Option[];
  /** Any number of the options can be chosen. */
  several?: true;
  /** A last option that asks for its own words. */
  other?: true;
  number?: { min?: number; max?: number; unit?: string };
  write?: "line" | "lines";
  page?: true;
  /** On a page: nobody can go back from it to change an answer. With `shown` the page before stays above it. */
  before?: "closed" | "shown";
  /** On a page: it changes places by chance with the other pages that say so. On a question: its statements do, or its answers. */
  random?: true;
  passage?: true;
  /** A text to read can stand only in some conditions. The questions are the same in all of them, so that their answers
   * can be compared. */
  conditions?: string[];
  rows?: Row[];
  /** Its right answer shows that people read the questions; it is no part of a score. Of several statements, those with
   * a right answer do. */
  attention?: true;
  /** What happens without an answer: nothing, or people can't go on. Otherwise they are reminded once. */
  blank?: "free" | "never";
  /** Shown only after one of these answers to an earlier question. A page takes its questions with it. */
  showIf?: { item: string; is: (number | string)[] };
}

export interface Score {
  id: string;
  label: string;
  items: string[];
  /** Otherwise the mean. `right` counts the right answers. */
  rule?: "sum" | "right";
}

export type Timing = "before-study" | "pre-task" | "during-task" | "post-task" | "after-study" | "each-picture";
/** Whether a participant is asked only once, whatever their sessions are about. */
export const isOnce = (timing: Timing): boolean => timing === "before-study" || timing === "after-study";

export interface Survey {
  id: string;
  version: string;
  title: string;
  instructions?: string;
  timing: Timing;
  /** How long after the start it opens during a session, 0 for at once. Without them the researcher opens it. */
  minutes?: number;
  answeredBy?: "researcher" | "gaze";
  conditions?: string[];
  /** The tasks it is asked with, by their ID. Without them it is asked with every one. */
  tasks?: string[];
  /** The language its texts are in. Without one it was never said. */
  language?: string;
  items: Item[];
  scales?: Score[];
  scoring: "mean" | "sum" | "sus" | "none" | "scales";
  source?: string;
  licence?: string;
  validation?: string;
  /** The texts in other languages, by language and by what they translate (`textsOf`). They are no part of its hash. */
  translations?: Record<string, Record<string, string>>;
}

/** A question someone answers: an item, or one statement of it. */
export type Question = Omit<Item, "rows" | "page"> & { item: Item };

/** Whether an item is a question, not a page or a text to read. */
export const asks = ({ page, passage }: Item): boolean => !page && !passage;

export const OTHER = "other";
export const otherOf = (id: string) => `${id}_other`;
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

export const LIMITS = { items: 300, rows: 100, options: 60, points: 101, text: 4000, answer: 10_000, minutes: 600 };

/* ---------- what it asks ---------- */

export function questionsOf({ items }: Pick<Survey, "items">): Question[] {
  return items.filter(asks).flatMap(({ rows, ...item }) => {
    const whole = { ...item, ...(rows ? { rows } : {}) } as Item;
    const { attention, ...plain } = item;
    return rows ? rows.map((row) => ({ ...plain, ...(attention && row.correct !== undefined ? { attention } : {}), ...row, item: whole })) : [{ ...item, item: whole }];
  });
}

/** A scale, or as much of one as is known. */
export type Ends = Pick<Scale, "min" | "max" | "step"> & Partial<Scale>;

/** The numbers a scale can be answered with, lowest first. */
export const points = ({ min, max, step = 1 }: Ends): number[] =>
  Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => Number((min + index * step).toFixed(6)));

export function onScale({ min, max, step = 1 }: Scale, value: unknown): boolean {
  if (typeof value !== "number" || !(value >= min && value <= max)) return false;
  const at = (value - min) / step;
  return Math.abs(at - Math.round(at)) < 1e-6;
}

/** What a point of a scale means, if it says so. */
export const labelAt = ({ min, max, lowLabel, highLabel, labels }: Scale, point: number): string =>
  point === min ? lowLabel : point === max ? highLabel : (labels?.[String(point)] ?? "");

const optionIds = ({ options, other }: Item) => [...(options ?? []).map(({ id }) => id), ...(other ? [OTHER] : [])];

/** Whether every answer has a key of its own, by which pictures are rated: a digit, or one of two arrows. */
export const hasKeys = (scale: Scale): boolean => points(scale).length === 2 || points(scale).every((point) => Number.isInteger(point) && point >= 0 && point <= 9);

/** Whether an answer fits its question. */
export function fits(question: Question, value: unknown): boolean {
  const { scale, options, several, number, write } = question;
  if (scale) return onScale(scale, value);
  if (options) {
    const ids = optionIds(question);
    if (!several) return typeof value === "string" && ids.includes(value);
    return Array.isArray(value) && value.length > 0 && new Set(value).size === value.length && value.every((id) => ids.includes(id)) &&
      (value.length === 1 || !options.some(({ id, alone }) => alone && value.includes(id)));
  }
  if (number)
    return typeof value === "number" && Number.isFinite(value) && value >= (number.min ?? -Infinity) && value <= (number.max ?? Infinity);
  return Boolean(write) && typeof value === "string" && value.trim() !== "" && value.length <= LIMITS.answer;
}

const given = (value: Value | undefined): (number | string)[] => (value === undefined ? [] : Array.isArray(value) ? value : [value]);

/** The items people see after these answers, pages included. */
export function shownItems({ items }: Pick<Survey, "items">, responses: Responses): Item[] {
  const hidden = new Set<string>();
  let pageHidden = false;
  return items.filter((item) => {
    const { showIf } = item;
    const met = !showIf || (!hidden.has(showIf.item) && given(responses[showIf.item]).some((value) => showIf.is.includes(value)));
    if (item.page) pageHidden = !met;
    const shown = met && !pageHidden;
    if (!shown) for (const { id } of [item, ...(item.rows ?? [])]) hidden.add(id);
    return shown;
  });
}

/** Whether people read something else in one condition than in another. */
export const differs = ({ items }: Pick<Survey, "items">): boolean => items.some(({ conditions }) => conditions);
/** The questionnaire as people see it in a condition. */
export const inCondition = (survey: Survey, condition: string | null | undefined): Survey =>
  ({ ...survey, items: survey.items.filter(({ conditions }) => !conditions || conditions.includes(condition ?? "")) });
/** The questionnaire in a study with these conditions: a text for others only is read by nobody. */
export const withConditions = (survey: Survey, all: string[]): Survey => ({
  ...survey,
  items: survey.items.flatMap(({ conditions, ...item }) => {
    const left = conditions?.filter((name) => all.includes(name));
    return left && !left.length ? [] : [left && left.length < all.length ? { ...item, conditions: left } : item];
  }),
});

/** Its pages: what stands at the top of each, and its questions. */
export function pagesOf(items: Item[]): { head: Item | null; items: Item[] }[] {
  const pages: { head: Item | null; items: Item[] }[] = [];
  for (const item of items) {
    if (item.page) pages.push({ head: item, items: [] });
    else if (pages.length) pages.at(-1)!.items.push(item);
    else pages.push({ head: null, items: [item] });
  }
  return pages;
}

/** Where what belongs to an item ends: to a page all that is on it and on those that close it, to anything else itself. */
export function endOf(items: Item[], index: number): number {
  const next = items[index].page ? items.findIndex(({ page, before }, i) => i > index && page && !before) : index + 1;
  return next < 0 ? items.length : next;
}

/** What keeps its place or changes it as one: what stands before the first page, and each page with what belongs to it. */
function partsOf(items: Item[]): Item[][] {
  const parts: Item[][] = [[]];
  for (const item of items) {
    if (item.page && !item.before) parts.push([]);
    parts.at(-1)!.push(item);
  }
  return parts;
}
const moves = ([head]: Item[]): boolean => Boolean(head?.page && head.random);

/** Numbers from 0 to 1 by chance, the same ones for the same seed (FNV-1a, then mulberry32). */
function chance(seed: string): () => number {
  let state = 2166136261;
  for (const letter of seed) state = Math.imul(state ^ letter.codePointAt(0)!, 16777619);
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), state | 1);
    mixed ^= mixed + Math.imul(mixed ^ (mixed >>> 7), mixed | 61);
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
}

/** The questionnaire in the order that this seed draws. Titles that only count, such as "Case 1", count in the new order. */
export function shuffled(survey: Survey, seed: string): Survey {
  const next = chance(seed);
  const drawn = <T,>(list: T[]): T[] => {
    const all = [...list];
    for (let i = all.length - 1; i > 0; i--) {
      const j = Math.floor(next() * (i + 1));
      [all[i], all[j]] = [all[j], all[i]];
    }
    return all;
  };
  const parts = partsOf(survey.items);
  const titles = parts.filter(moves).map(([head]) => head.text);
  const [words, ...others] = titles.map((title) => /^(.*\D)\d+$/.exec(title)?.[1]);
  const count = words !== undefined && others.every((other) => other === words);
  const places = drawn(parts.filter(moves)).map(([head, ...rest], i) => [count ? { ...head, text: titles[i] } : head, ...rest]);
  const items = parts.flatMap((part) => (moves(part) ? places.shift()! : part)).map((item) => {
    if (!item.random || item.page) return item;
    if (item.rows) return { ...item, rows: drawn(item.rows) };
    const { options = [] } = item;
    // "None of these" stays last.
    return { ...item, options: [...drawn(options.filter(({ alone }) => !alone)), ...options.filter(({ alone }) => alone)] };
  });
  return { ...survey, items };
}
/** Whether something in it comes in a random order. */
export const isRandom = ({ items }: Pick<Survey, "items">): boolean => items.some(({ random }) => random);

/** The answers that count: those to questions that were shown, and what "other" means where it was chosen. Null when
 * one doesn't fit its question. */
export function checkedResponses(survey: Survey, raw: unknown): Responses | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const answers = raw as Responses;
  const checked: Responses = {};
  for (const question of questionsOf({ items: shownItems(survey, answers) })) {
    const value = answers[question.id];
    if (value === undefined) continue;
    if (!fits(question, value)) return null;
    checked[question.id] = typeof value === "string" && question.write ? value.trim() : value;
    const words = answers[otherOf(question.id)];
    if (question.other && given(value).includes(OTHER) && typeof words === "string" && words.trim())
      checked[otherOf(question.id)] = words.trim().slice(0, LIMITS.answer);
  }
  return checked;
}

/* ---------- its scores ---------- */

const same = (a: Value | undefined, b: Value | undefined) => JSON.stringify([...given(a)].sort()) === JSON.stringify([...given(b)].sort());
/** Whether an answer is the right one. Of several answers all right ones and no other. */
export const isRight = ({ correct }: Pick<Row, "correct">, value: Value | undefined) => value !== undefined && same(correct, value);

/** Mean and sum need every answer, turned round where the question is reversed. Right answers count what was left out as not right. */
function total(questions: Question[], responses: Responses, rule: "mean" | Score["rule"]): number | null {
  if (rule === "right") return questions.filter((question) => isRight(question, responses[question.id])).length;
  const values = questions.map(({ id, scale, reverse }) => {
    const value = responses[id];
    return typeof value === "number" ? (reverse && scale ? scale.min + scale.max - value : value) : NaN;
  });
  const sum = values.reduce((all, value) => all + value, 0);
  return !values.length || Number.isNaN(sum) ? null : rule === "sum" ? sum : sum / values.length;
}

/** The one score of a questionnaire that has one. */
export function score(survey: Survey, responses: Responses): number | null {
  const { scoring } = survey;
  const rated = questionsOf(survey).filter(({ scale, attention }) => scale && !attention);
  if (scoring === "none" || scoring === "scales") return null;
  if (scoring !== "sus") return total(rated, responses, scoring);
  const sum = total(rated, responses, "sum");
  return sum === null ? null : (sum - rated.reduce((all, { scale }) => all + scale!.min, 0)) * 2.5;
}

/** Its named scores, without those that miss an answer. */
export function scores(survey: Survey, responses: Responses): Record<string, number> {
  const asked = new Map(questionsOf(survey).map((question) => [question.id, question]));
  return Object.fromEntries((survey.scoring === "scales" ? (survey.scales ?? []) : []).flatMap(({ id, items, rule }) => {
    const value = total(items.flatMap((item) => asked.get(item) ?? []), responses, rule ?? "mean");
    return value === null ? [] : [[id, value]];
  }));
}

/** A question as a measure's name: without the explanation that follows it, unless another question begins the same way. */
function questionName({ text }: Question, asked: Question[]): string {
  const question = /^(.+?[?？؟])\s/.exec(text)?.[1];
  return question && asked.filter((other) => other.text.startsWith(question)).length === 1 ? question : text.replace(/\.$/, "");
}

/** What can be measured: each score and each number in none of them, and without scores also all its numbers as one
 * measure, under the questionnaire's own ID. The IDs are those of protocol/measures.py `questionnaire_measures`. */
export function measuresOf(survey: Survey): { id: string; name: string }[] {
  const { id, title, scoring, scales = [] } = survey;
  const numbers = questionsOf(survey).filter(({ scale, number, attention }) => (scale || number) && !attention);
  const whole = { id, name: title };
  if (scoring !== "scales" && scoring !== "none") return [whole];
  if (scoring === "none" && numbers.length < 2) return numbers.map(() => whole);
  const scored = new Set(scales.flatMap(({ items }) => items));
  return [
    ...(scoring === "none" ? [whole] : []),
    ...scales.map((group) => ({ id: `${id}-${group.id}`, name: group.label === title ? title : `${title}: ${group.label}` })),
    ...numbers.filter((question) => !scored.has(question.id)).map((question) => ({ id: `${id}_${question.id}`, name: `${title}: ${questionName(question, numbers)}` })),
  ];
}

/** The attention checks answered wrongly or left out. */
export const missedChecks = (survey: Survey, responses: Responses): Question[] =>
  questionsOf({ items: shownItems(survey, responses) }).filter((question) => question.attention && !isRight(question, responses[question.id]));

/* ---------- its languages ---------- */

/** The points of a scale that can have words, lowest first. */
const worded = ({ min, max, labels }: Scale): number[] => [min, ...Object.keys(labels ?? {}).map(Number).filter((point) => point > min && point < max).sort((a, b) => a - b), max];

/** Every text people read, by its key: "/title", an item's ID, "ID/help", "ID/unit" or "ID/answer". */
export function textsOf(survey: Pick<Survey, "title" | "instructions" | "items">): { key: string; text: string }[] {
  const texts = [{ key: "/title", text: survey.title }, { key: "/instructions", text: survey.instructions ?? "" }];
  for (const { id, text, help, scale, options, number, rows } of survey.items) {
    texts.push({ key: id, text }, { key: `${id}/help`, text: help ?? "" }, { key: `${id}/unit`, text: number?.unit ?? "" });
    for (const row of rows ?? []) texts.push({ key: row.id, text: row.text });
    if (scale) for (const point of worded(scale)) texts.push({ key: `${id}/${point}`, text: labelAt(scale, point) });
    for (const option of options ?? []) texts.push({ key: `${id}/${option.id}`, text: option.text });
  }
  return texts.filter(({ text }) => text);
}

/** The texts that have words, which another language needs. */
export const wordsIn = (survey: Parameters<typeof textsOf>[0]) => textsOf(survey).filter(({ text }) => /\p{L}/u.test(text));

/** What a text is in another language, or "". The same words, such as the answers of two questions, are translated once. */
export function translator(survey: Survey, language: string): (key: string, text: string) => string {
  const words = survey.translations?.[language] ?? {};
  const alike = new Map(textsOf(survey).filter(({ key }) => words[key]?.trim()).reverse().map(({ key, text }) => [text, words[key].trim()]));
  return (key, text) => words[key]?.trim() || (alike.get(text) ?? "");
}

/** The texts a language doesn't have yet. */
export function untranslated(survey: Survey, language: string) {
  const said = translator(survey, language);
  return wordsIn(survey).filter(({ key, text }) => !said(key, text));
}

export const languagesOf = (survey: Pick<Survey, "language" | "translations">): string[] =>
  [survey.language ?? "en", ...Object.keys(survey.translations ?? {})];

/** The questionnaire as someone who reads this language sees it. A text without a translation stays as it is. */
export function inLanguage(survey: Survey, language: string): Survey {
  if (!survey.translations?.[language]) return survey;
  const said = translator(survey, language);
  const of = (key: string, text: string) => said(key, text) || text;
  return {
    ...survey,
    title: of("/title", survey.title),
    ...(survey.instructions ? { instructions: of("/instructions", survey.instructions) } : {}),
    items: survey.items.map((item) => ({
      ...item,
      text: of(item.id, item.text),
      ...(item.help ? { help: of(`${item.id}/help`, item.help) } : {}),
      ...(item.rows ? { rows: item.rows.map((row) => ({ ...row, text: of(row.id, row.text) })) } : {}),
      ...(item.options ? { options: item.options.map((option) => ({ ...option, text: of(`${item.id}/${option.id}`, option.text) })) } : {}),
      ...(item.number?.unit ? { number: { ...item.number, unit: of(`${item.id}/unit`, item.number.unit) } } : {}),
      ...(item.scale ? { scale: {
        ...item.scale,
        lowLabel: of(`${item.id}/${item.scale.min}`, item.scale.lowLabel),
        highLabel: of(`${item.id}/${item.scale.max}`, item.scale.highLabel),
        ...(item.scale.labels ? { labels: Object.fromEntries(Object.entries(item.scale.labels).map(([point, text]) => [point, of(`${item.id}/${point}`, text)])) } : {}),
      } } : {}),
    })),
  };
}

/** Without translations of texts that are gone. */
export function trimmed(survey: Survey): Survey {
  const keys = new Set(textsOf(survey).map(({ key }) => key));
  const { translations, ...rest } = survey;
  const kept = Object.entries(translations ?? {}).map(([language, words]) =>
    [language, Object.fromEntries(Object.entries(words).filter(([key, text]) => keys.has(key) && text.trim()))] as const);
  return kept.length ? { ...rest, translations: Object.fromEntries(kept) } : rest;
}

/* ---------- making one ---------- */

/** The name of a question or an answer in the data: its words in small letters, once each. */
export function idFrom(text: string, taken: Iterable<string>, nameless = "question"): string {
  const used = new Set(taken);
  const words = text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().match(/[a-z0-9]+/g) ?? [nameless];
  const slug = words.join("_").slice(0, 40).replace(/_+$/, "");
  let id = slug;
  for (let n = 2; used.has(id); n++) id = `${slug}_${n}`;
  return id;
}

/** With another name for a question in the data, also for its statements and wherever it is named. */
export function renamed(survey: Survey, from: string, to: string): Survey {
  const item = survey.items.find(({ id }) => id === from);
  if (!item || from === to) return survey;
  const names = new Map([[from, to], ...(item.rows ?? []).filter(({ id }) => id.startsWith(`${from}_`)).map(({ id }) => [id, to + id.slice(from.length)] as [string, string])]);
  const of = (id: string) => names.get(id) ?? id;
  const key = (text: string) => { const [id, ...rest] = text.split("/"); return [of(id), ...rest].join("/"); };
  return {
    ...survey,
    items: survey.items.map((entry) => ({
      ...entry,
      id: of(entry.id),
      ...(entry.rows ? { rows: entry.rows.map((row) => ({ ...row, id: of(row.id) })) } : {}),
      ...(entry.showIf ? { showIf: { ...entry.showIf, item: of(entry.showIf.item) } } : {}),
    })),
    ...(survey.scales ? { scales: survey.scales.map((score) => ({ ...score, items: score.items.map(of) })) } : {}),
    ...(survey.translations ? { translations: Object.fromEntries(Object.entries(survey.translations).map(([language, words]) =>
      [language, Object.fromEntries(Object.entries(words).map(([name, text]) => [name.startsWith("/") ? name : key(name), text]))])) } : {}),
  };
}

/** What a study's lines of statements on one scale make (protocol/measures.py `own_statements`). */
export const STATEMENTS = "statements";
/** A questionnaire after it was edited, under the name its data has. A new one is named by its title, and so are a
 * study's lines of statements once they are a questionnaire of their own; any other keeps its name. */
export function settled(survey: Survey, before: Survey | null, taken: string[]): Survey {
  const content = (one: Survey) => JSON.stringify({ ...one, translations: undefined });
  if (before && (before.id !== STATEMENTS || content(before) === content(survey))) return survey;
  return { ...survey, id: idFrom(survey.title, [STATEMENTS, "results", "areas", ...taken], "questionnaire").replaceAll("_", "-") };
}

/** Every name that is taken in a questionnaire's data. */
export const idsOf = ({ items }: Pick<Survey, "items">): string[] =>
  items.flatMap(({ id, rows, other }) => [id, ...(other ? [otherOf(id)] : []), ...(rows ?? []).map((row) => row.id)]);

/** A question that was just added has a number for a name until the questionnaire is done, when its words name it. */
export const isNew = (id: string) => /^new-\d+$/.test(id);
export const newId = (survey: Pick<Survey, "items">): string => nextOf(idsOf(survey), "new-");
export const nameOf = (survey: Survey, { id, text, page, passage }: Item): string => idFrom(text, idsOf(survey).filter((name) => name !== id), page ? "page" : passage ? "text" : "question");
export const withNames = (survey: Survey): Survey =>
  survey.items.filter(({ id }) => isNew(id)).reduce((done, item) => renamed(done, item.id, nameOf(done, item)), survey);

export const linesOf = (text: string): string[] => text.split("\n").map((line) => line.replace(/\s+/g, " ").trim()).filter(Boolean);

const BOXES = /[\s_□☐○◯▢❏❑]+$/;
/** The lines of a list. One with numbers, as a printed form has it, loses them and the boxes for the answers. A statement
 * that goes on in the next line stays one, and what stands after its boxes, such as the head of the next page, is left out. */
export function listed(text: string): string[] {
  const lines = linesOf(text);
  const numbered = lines.map((line) => /^_*\s*(\d+)\s*[.):]?[\s_]+(.+)$/.exec(line));
  const first = Number(numbered[0]?.[1]);
  const found: string[] = [];
  let open = false;
  lines.forEach((line, i) => {
    const starts = Number(numbered[i]?.[1]) === first + found.length;
    if (starts) found.push(numbered[i]![2]);
    else if (open) found.push(`${found.pop()} ${line}`);
    open = (starts || open) && !BOXES.test(line);
  });
  return found.length > 1 ? found.map((line) => line.replace(BOXES, "")) : lines;
}

/** The first number that no answer or statement has, after what they all start with. */
function nextOf(taken: string[], start: string): string {
  let n = 1;
  while (taken.includes(`${start}${n}`)) n += 1;
  return `${start}${n}`;
}

/** Lines again as statements or answers. One that was there keeps its ID and all else, also where only its words changed. */
export function relined<T extends { id: string; text: string }>(lines: string[], before: T[], start = ""): T[] {
  const left = new Set(before);
  const take = (row: T | undefined) => (row && left.delete(row) ? row : undefined);
  const kept = lines.map((text) => take(before.find((row) => left.has(row) && row.text === text)));
  // A line that changed where the one before it stood is the same line, reworded.
  if (lines.length === before.length) lines.forEach((_, i) => { kept[i] ??= take(before[i]); });
  const taken = before.map(({ id }) => id);
  return lines.map((text, i) => {
    const id = kept[i]?.id ?? nextOf(taken, start);
    taken.push(id);
    return { ...(kept[i] ?? {}), id, text } as T;
  });
}

/** A scale as it is typed: "1 = Not at all" on a line, the numbers between only where they mean something. */
export const scaleText = (scale: Scale): string =>
  points(scale).flatMap((point) => (labelAt(scale, point) || point === scale.min || point === scale.max ? [`${point} = ${labelAt(scale, point)}`.trim()] : [])).join("\n");

/** The scale that typed lines make, or what is wrong with them. Lines without a number count from 1. */
export function scaleFrom(text: string): Scale | string {
  const lines = linesOf(text);
  const read = lines.map((line) => /^(-?\d+(?:[.,]\d+)?)(?:\s*[=:.)–-]\s*|\s+|$)(.*)$/.exec(line));
  const numbered = read.every(Boolean);
  if (!numbered && read.some(Boolean)) return "Start every line with its number, or none.";
  const said = numbered ? read.map((found) => [Number(found![1].replace(",", ".")), found![2].replace(/^\((.*)\)$/, "$1")] as const) : lines.map((line, i) => [i + 1, line] as const);
  if (said.length < 2) return "Write the lowest and the highest answer, each on its line.";
  const sorted = [...said].sort(([a], [b]) => a - b);
  const [min, low] = sorted[0];
  const [max, high] = sorted.at(-1)!;
  if (new Set(sorted.map(([point]) => point)).size !== sorted.length) return "Two answers have the same number.";
  if (!low || !high) return "Say what the lowest and the highest answer mean.";
  const step = sorted.every(([point]) => Number.isInteger(point)) ? 1 : 0.5;
  if (sorted.some(([point]) => !onScale({ min, max, step, lowLabel: "", highLabel: "" }, point))) return "Use whole or half numbers.";
  if ((max - min) / step >= LIMITS.points) return `A scale has up to ${LIMITS.points} answers. Ask for a number instead.`;
  const between = sorted.slice(1, -1).filter(([, words]) => words);
  return { min, max, step, lowLabel: low, highLabel: high, ...(between.length ? { labels: Object.fromEntries(between.map(([point, words]) => [String(point), words])) } : {}) };
}

/** The statements that share a question's scale, in their order: their scores name them by their number, as papers print a key. */
export function seriesOf(survey: Survey, item: Item): Question[] {
  const answers = (scale?: Scale) => JSON.stringify(scale && points(scale).map((point) => [point, labelAt(scale, point)]));
  const own = answers(item.scale);
  return item.scale ? questionsOf(survey).filter(({ scale, attention }) => scale && !attention && answers(scale) === own) : [];
}

const isOf = (series: Question[]) => (score: Score) => score.rule !== "right" && score.items.some((id) => series.some((question) => question.id === id));
/** The scores that these statements make. */
export const scoresOf = (survey: Survey, series: Question[]): Score[] => (survey.scales ?? []).filter(isOf(series));

/** Scores as papers print them: "Extraversion: 1, 6, 11R". */
export const keyText = (survey: Survey, series: Question[]): string =>
  scoresOf(survey, series).map(({ label, items }) =>
    `${label}: ${items.map((id) => { const at = series.findIndex((question) => question.id === id); return `${at + 1}${series[at]?.reverse ? "R" : ""}`; }).join(", ")}`).join("\n");

/** The questionnaire with the scores that such lines describe, or what is wrong with them. */
export function withKey(survey: Survey, series: Question[], text: string, rule?: "sum"): Survey | string {
  const before = scoresOf(survey, series);
  const others = (survey.scales ?? []).filter((score) => !before.includes(score));
  const turned = new Map<string, boolean>();
  const taken = others.map(({ id }) => id);
  const made: Score[] = [];
  for (const line of linesOf(text)) {
    const [, label, list] = /^(.+?)\s*[:=]\s*(.*)$/.exec(line) ?? [];
    if (!label) return `Write “${line.slice(0, 40)}” as a name, a colon and the statements’ numbers.`;
    const items: string[] = [];
    for (const part of list.split(/[\s,;]+/).filter(Boolean)) {
      const [, from, to, r] = /^(\d+)(?:[-–](\d+))?(R?)$/i.exec(part) ?? [];
      if (!from) return `“${part}” in ${label} isn’t a statement’s number.`;
      for (let n = Number(from); n <= Number(to ?? from); n++) {
        const question = series[n - 1];
        if (!question) return `${label} names statement ${n}, but there ${series.length === 1 ? "is 1" : `are ${series.length}`}.`;
        if (items.includes(question.id)) return `${label} names statement ${n} twice.`;
        if (turned.has(question.id) && turned.get(question.id) !== Boolean(r)) return `Statement ${n} is reversed in one score and not in another.`;
        turned.set(question.id, Boolean(r));
        items.push(question.id);
      }
    }
    if (!items.length) return `${label} names no statement yet.`;
    if (made.some((score) => score.label === label)) return `Two scores are called ${label}.`;
    const id = before.find((score) => score.label === label && !taken.includes(score.id))?.id ?? idFrom(label, [...taken, ...before.map((score) => score.id)], "score");
    taken.push(id);
    made.push({ id, label, items, ...(rule ? { rule } : {}) });
  }
  const own = new Set(series.map(({ id }) => id));
  const turn = <T extends Row>(row: T): T => {
    if (!own.has(row.id)) return row;
    const rest = { ...row };
    delete rest.reverse;
    return turned.get(row.id) ? { ...rest, reverse: true } : rest;
  };
  return withRight({ ...survey, items: survey.items.map((item) => (item.rows ? { ...item, rows: item.rows.map(turn) } : turn(item))), scales: [...others, ...made] });
}

export const RIGHT = "right";
/** The scores that count only some of the right answers, such as those of the hard questions. */
const isPart = ({ id, rule }: Score) => rule === "right" && id !== RIGHT;
/** The name under which a question's right answers are counted once more. */
export const countedAs = (survey: Survey, item: Item): string =>
  survey.scales?.find((score) => isPart(score) && questionsOf({ items: [item] }).some(({ id }) => score.items.includes(id)))?.label ?? "";
/** The questionnaire with a question's right answers also counted under this name, together with others of that name. */
export function countAs(survey: Survey, item: Item, name: string): Survey {
  const mine = questionsOf({ items: [item] }).map(({ id }) => id);
  const left = (survey.scales ?? []).map((score) => (isPart(score) ? { ...score, items: score.items.filter((id) => !mine.includes(id)) } : score));
  const same = left.find((score) => isPart(score) && score.label === name);
  if (same) same.items = [...same.items, ...mine];
  else if (name) left.push({ id: idFrom(name, [RIGHT, ...left.filter(({ items }) => items.length).map(({ id }) => id)], "score"), label: name, items: mine, rule: "right" });
  return withRight({ ...survey, scales: left });
}
/** With the number of right answers as a score where questions have one, and without scores that lost their questions. */
export function withRight(survey: Survey): Survey {
  const asked = questionsOf(survey);
  const known = new Set(asked.map(({ id }) => id));
  const right = asked.filter(({ correct, attention }) => correct !== undefined && !attention).map(({ id }) => id);
  if (!["none", "scales"].includes(survey.scoring)) return survey;
  const rest = { ...survey };
  delete rest.scales;
  const kept = (survey.scales ?? []).filter(({ rule }) => rule !== "right").map((score) => ({ ...score, items: score.items.filter((id) => known.has(id)) })).filter(({ items }) => items.length);
  // A question counts with all its statements, also those that got their right answer later.
  const parts = (survey.scales ?? []).filter(isPart).map((score) => ({ ...score, items: survey.items.map((item) => questionsOf({ items: [item] }).map(({ id }) => id)).filter((ids) => ids.some((id) => score.items.includes(id))).flat().filter((id) => right.includes(id)) })).filter(({ items }) => items.length);
  const scales = [...kept, ...(right.length ? [{ id: RIGHT, label: "Right answers", items: right, rule: "right" as const }] : []), ...parts];
  return scales.length ? { ...rest, scales, scoring: "scales" } : { ...rest, scoring: "none" };
}

/** The next name of its kind that is free: "Case 3" after "Case 2". */
function following(name: string, taken: string[]): string {
  const [, words, number] = /^(.*\D)(\d+)$/.exec(name) ?? [];
  if (!number) return name;
  let next = Number(number) + 1;
  while (taken.includes(`${words}${next}`)) next += 1;
  return `${words}${next}`;
}

/** The questionnaire with an item once more, right behind itself: a question, or a page with all that belongs to it. Its right
 * answers count under the same names. */
export function duplicated(survey: Survey, index: number): Survey {
  const end = endOf(survey.items, index);
  const names = new Map<string, string>();
  const twins = survey.items.slice(index, end).reduce<Item[]>((made, item) => {
    const all = { items: [...survey.items, ...made] };
    const to = isNew(item.id) ? newId(all) : idFrom(following(item.id, idsOf(all)), idsOf(all));
    names.set(item.id, to);
    const { showIf, rows, ...twin } = renamed({ ...survey, items: [item] }, item.id, to).items[0];
    return [...made, {
      ...twin,
      ...(item.page ? { text: following(item.text, survey.items.map(({ text }) => text)) } : {}),
      ...(rows ? { rows: rows.map((row, i) => ({ ...row, id: `${to}_${i + 1}` })) } : {}),
      ...(showIf ? { showIf: { ...showIf, item: names.get(showIf.item) ?? showIf.item } } : {}),
    }];
  }, []);
  const whole = { ...survey, items: [...survey.items.slice(0, end), ...twins, ...survey.items.slice(end)] };
  return twins.reduce((made, twin, i) => { const name = countedAs(survey, survey.items[index + i]); return name ? countAs(made, twin, name) : made; }, whole);
}

type Check = (value: unknown) => boolean;
const isText: Check = (value) => typeof value === "string" && value.length <= LIMITS.text;
const isNumber: Check = (value) => typeof value === "number" && Number.isFinite(value);
const isFlag: Check = (value) => typeof value === "boolean";
const oneOf = (...values: unknown[]): Check => (value) => values.includes(value);
const isMap = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const mapOf = (check: Check): Check => (value) => isMap(value) && Object.values(value).every(check);
const listOf = (check: Check, most = 1000): Check => (value) => Array.isArray(value) && value.length <= most && value.every(check);
/** An object with these fields. A name that ends in ? can be missing. */
const shaped = (fields: Record<string, Check>): Check => (value) =>
  isMap(value) && Object.entries(fields).every(([name, check]) => (name.endsWith("?") ? value[name.slice(0, -1)] === undefined || check(value[name.slice(0, -1)]) : check(value[name])));
const isId: Check = (value) => typeof value === "string" && value.length <= 80 && ID.test(value);
const isValue: Check = (value) => isNumber(value) || isText(value) || listOf(isText)(value);
const isRow = { id: isId, text: isText, "reverse?": isFlag, "correct?": isValue };
const isItem = shaped({
  ...isRow, "help?": isText, "several?": isFlag, "other?": isFlag, "write?": oneOf("line", "lines"), "attention?": isFlag, "blank?": oneOf("free", "never"),
  "page?": oneOf(true), "random?": oneOf(true), "before?": oneOf("closed", "shown"), "passage?": oneOf(true), "conditions?": listOf(isText),
  "scale?": shaped({ min: isNumber, max: isNumber, "step?": isNumber, lowLabel: isText, highLabel: isText, "labels?": mapOf(isText) }),
  "options?": listOf(shaped({ id: isText, text: isText, "alone?": isFlag })), "rows?": listOf(shaped(isRow)),
  "number?": shaped({ "min?": isNumber, "max?": isNumber, "unit?": isText }),
  "showIf?": shaped({ item: isId, is: listOf((value) => isNumber(value) || isText(value)) }),
});
const isWhole = shaped({
  id: isId, version: isText, title: isText, "instructions?": isText, "language?": isText, items: listOf(isItem),
  timing: oneOf("before-study", "pre-task", "during-task", "post-task", "after-study", "each-picture"), "minutes?": isNumber, "answeredBy?": oneOf("researcher", "gaze"), "conditions?": listOf(isText), "tasks?": listOf(isText),
  scoring: oneOf("mean", "sum", "sus", "none", "scales"), "scales?": listOf(shaped({ id: isId, label: isText, items: listOf(isId), "rule?": oneOf("sum", "right") })),
  "source?": isText, "licence?": isText, "validation?": isText, "translations?": mapOf(mapOf(isText)),
});
/** Whether what a file holds is a questionnaire, so that it can be shown. `problemsOf` says whether it can be asked. */
export const isSurvey = (value: unknown): value is Survey => isWhole(value) && (value as Survey).items.every(({ scale, options, number, write, page, passage, before, random, conditions, rows }) =>
  [scale, options, number, write, page, passage].filter((kind) => kind !== undefined).length === 1 && (!rows || Boolean(scale ?? options)) && (!conditions || passage) && (!before || page) && (!random || (page ? !before : Boolean(rows ?? options))) &&
  // A number that the researcher enters has no such limit.
  (!scale || (scale.max > scale.min && (scale.step ?? 1) > 0 && ((scale.max - scale.min) / (scale.step ?? 1) < LIMITS.points || (value as Survey).answeredBy !== undefined) && onScale(scale, scale.max))));

/** What keeps a questionnaire from being asked, and in which item. */
export function problemsOf(survey: Survey): { item: string | null; text: string }[] {
  const problems: { item: string | null; text: string }[] = [];
  const add = (item: string | null, text: string) => problems.push({ item, text });
  const ids = idsOf(survey);
  if (!survey.title.trim()) add(null, "Give the questionnaire a name.");
  if (!questionsOf(survey).length) add(null, "Add a question.");
  const { timing, minutes } = survey;
  if (minutes !== undefined && (timing !== "during-task" || !Number.isInteger(minutes) || minutes < 0 || minutes > LIMITS.minutes)) add(null, `During a session it comes 0 to ${LIMITS.minutes} whole minutes after the start.`);
  if (survey.items.length > LIMITS.items) add(null, `A questionnaire has up to ${LIMITS.items} questions and pages.`);
  const earlier = new Map<string, Item>();
  const parts = partsOf(survey.items);
  const places = parts.flatMap((part, i) => (moves(part) ? [i] : []));
  /** Whether one item always comes after another, also where pages change places. */
  const follows = (id: string, other: string): boolean => {
    const [own, its] = [id, other].map((one) => parts.findIndex((part) => part.some((item) => item.id === one)));
    return own === its || (moves(parts[its]) ? places.at(-1)! : its) < (moves(parts[own]) ? places[0] : own);
  };
  for (const item of survey.items) {
    const { id, text, rows, options, scale, number, showIf, page, passage, other, conditions } = item;
    const say = (problem: string) => add(id, problem);
    if ([id, ...(rows ?? []).map((row) => row.id)].some((name) => !ID.test(name) || name.length > 80 || ids.indexOf(name) !== ids.lastIndexOf(name))) say("Its name in the data must be new, with letters, digits, - and _ only.");
    if (!text.trim() && !page && !rows?.length) say(passage ? "Write the text." : "Write the question.");
    if (conditions && !conditions.length) say("Choose the conditions it stands in.");
    if (options && options.length + (other ? 1 : 0) < 2) say("Write at least two answers, each on its line.");
    if (options && (options.length > LIMITS.options || new Set(options.map((option) => option.id)).size !== options.length)) say(`Write up to ${LIMITS.options} different answers.`);
    if (rows && rows.length > LIMITS.rows) say(`Write up to ${LIMITS.rows} statements.`);
    if (scale && !(scale.lowLabel && scale.highLabel)) say("Say what the lowest and the highest answer mean.");
    if (number && (number.min ?? -Infinity) >= (number.max ?? Infinity)) say("The highest number must be above the lowest.");
    if (showIf) {
      const asked = earlier.get(showIf.item);
      if (!asked) say("It depends on a question that no longer comes before it.");
      else if (!follows(id, showIf.item)) say("In a random order, the question it depends on can come after it.");
      else if (!showIf.is.length || !showIf.is.every((value) => (asked.scale ? onScale(asked.scale, value) : optionIds(asked).includes(String(value))))) say("Choose the answers after which it is shown.");
    }
    for (const question of questionsOf({ items: [item] }))
      if (question.correct !== undefined && !fits(question, question.correct)) say("Choose the right answer again.");
    if (item.attention && questionsOf({ items: [item] }).every(({ correct }) => correct === undefined)) say("Choose the answer that shows they read it.");
    if (survey.timing === "each-picture" && (!scale || showIf)) say("After each picture, people only rate. Give it a scale, or ask it at another time.");
    else if (survey.timing === "each-picture" && !hasKeys(scale!)) say("After each picture, people press a key. Use whole numbers from 0 to 9.");
    if (asks(item) && !rows) earlier.set(id, item);
  }
  return problems;
}
