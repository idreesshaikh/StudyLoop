/* A LimeSurvey file (.lss, "Export › Survey structure") as a questionnaire, in all its languages. What has no place
 * in one is named, so that whoever imports it knows what to look at. */
import { idFrom, idsOf, isSurvey, labelAt, points, scaleFrom, trimmed, type Item, type Option, type Row, type Scale, type Survey } from "./model";
import { wordsOf } from "./words";

type Fields = Record<string, string>;

/** LimeSurvey's own arrays, which name no answers. */
const FIXED: Record<string, string[]> = { A: ["1", "2", "3", "4", "5"], B: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"], "5": ["1", "2", "3", "4", "5"], C: ["Yes", "Uncertain", "No"], E: ["Increase", "Same", "Decrease"], G: ["Female", "Male"] };
const LEFT: Record<string, string> = { R: "a ranking", "|": "a file upload", "*": "an equation", I: "a language switch", ":": "a table of numbers", ";": "a table of texts", "1": "a table with two scales", D: "a date" };
/** Answers that are no point on a scale. */
const NO_POINT = /don.?t (know|remember)|not sure|^no (answer|opinion)$|not applicable|^n\/?a$|^none|weiß (ich )?nicht|keine (angabe|antwort)|ne sais? pas|no (lo )?sé/i;
const ALONE = /^(none|keine?r?s?|nichts|aucune?|ningun[oa]|nessun[oa]?|geen|inget|ingen)\b/i;

/** The answer an attention check asks for in quotation marks, as in: Please select “Agree strongly”. */
function askedFor(words: string, { scale, options = [] }: Pick<Item, "scale" | "options">): { is: number | string; says: string } | undefined {
  const quoted = (text: string) => `"${text}"`.replace(/\s*["“”„«»‘’']+\s*/g, '"').toLowerCase();
  const all = scale ? points(scale).map((point) => ({ is: point as number | string, says: labelAt(scale, point) })) : options.map(({ id, text }) => ({ is: id, says: text }));
  const named = all.filter(({ says }) => /\p{L}/u.test(says) && quoted(words).includes(quoted(says)));
  return all.length > 2 && named.length === 1 ? named[0] : undefined;
}

/** HTML as people read it: a line for each paragraph. */
function plain(html: string): string {
  const page = new DOMParser().parseFromString(html.replace(/<br\s*\/?>/gi, "\n").replace(/<\/(p|div|li|h\d)>/gi, "\n$&"), "text/html");
  return (page.body.textContent ?? "").replace(/ /g, " ").split("\n").map((line) => line.replace(/\s+/g, " ").trim()).join("\n").replace(/\n{3,}/g, "\n\n").trim();
}

export function fromLimeSurvey(xml: string): { survey: Survey; left: string[] } {
  const file = new DOMParser().parseFromString(xml, "text/xml");
  if (file.querySelector("parsererror") || file.querySelector("LimeSurveyDocType")?.textContent !== "Survey")
    throw new Error("This isn’t a LimeSurvey survey structure (.lss).");
  const table = (name: string): Fields[] =>
    [...(file.documentElement.querySelector(`:scope > ${name} > rows`)?.children ?? [])].map((row) =>
      Object.fromEntries([...row.children].map((field) => [field.tagName, field.textContent ?? ""])));
  const about = table("surveys")[0] ?? {};
  const base = about.language || "en";
  const languages = [base, ...(about.additional_languages ?? "").split(" ").filter(Boolean)];
  const translations: Record<string, Record<string, string>> = Object.fromEntries(languages.slice(1).map((language) => [language, {}]));
  const left: string[] = [];

  /** Rows with their texts by language: in tables of their own, or before LimeSurvey 4 a row per language. */
  const worded = (name: string, texts: string, id: string) => {
    const said = table(texts);
    const by = new Map<string, Fields>();
    for (const row of said.length ? said : table(name)) by.set(`${row[id]} ${row.language}`, row);
    const rows = [...new Map(table(name).map((row) => [row[id] ?? `${row.qid} ${row.code}`, row])).values()];
    return { rows, word: (row: Fields, field: string, language: string) => plain(by.get(`${row[id]} ${language}`)?.[field] ?? "") };
  };
  const order = (field: string) => (a: Fields, b: Fields) => Number(a[field]) - Number(b[field]);
  const groups = worded("groups", "group_l10ns", "gid");
  const questions = worded("questions", "question_l10ns", "qid");
  const parts = worded("subquestions", table("question_l10ns").length ? "question_l10ns" : "", "qid");
  const answers = worded("answers", "answer_l10ns", "aid");
  const attributes = new Map(table("question_attributes").map(({ qid, attribute, value }) => [`${qid} ${attribute}`, value]));
  const items: Item[] = [];
  /** What a condition calls an answer, and what it is called here. */
  const values = new Map<string, { item: string; is: number | string }>();

  /** Its text, and the same in every other language. */
  const text = (key: string, word: (language: string) => string): string => {
    for (const language of languages.slice(1)) if (word(language)) translations[language][key] = word(language);
    return word(base);
  };
  const shownIf = (relevance: string, name: string): Item["showIf"] | undefined => {
    if (!relevance || relevance === "1") return undefined;
    const found = relevance.replace(/[()]/g, " ").split(/\s+or\s+|\|\|/i).map((part) => {
      const [, code, value] = /^\s*(\w+?)(?:\.\w+)?\s*==?\s*["']?([^"'&]*?)["']?\s*$/.exec(part) ?? [];
      return values.get(`${code} ${value}`);
    });
    if (found.every((value) => value !== undefined) && new Set(found.map((value) => value!.item)).size === 1)
      return { item: found[0]!.item, is: found.map((value) => value!.is) };
    left.push(`“${name}” is always shown: its condition couldn’t be read.`);
    return undefined;
  };

  /** A question's answers as a scale, or as options where they have no order. */
  const answered = (question: Fields, id: string): Pick<Item, "scale" | "options"> => {
    const own = answers.rows.filter(({ qid, scale_id: scale }) => qid === question.qid && Number(scale ?? 0) === 0).sort(order("sortorder"));
    const words = (language: string) => (own.length ? own.map((row) => answers.word(row, "answer", language)) : (FIXED[question.type] ?? []));
    const texts = words(base);
    const list = ["L", "!", "O", "G"].includes(question.type);
    const scale: Scale | string = list && !texts.every((line) => /^\d/.test(line)) || texts.some((line) => NO_POINT.test(line)) ? "options" : scaleFrom(texts.join("\n"));
    const known = (code: string, is: number | string) => values.set(`${question.title} ${code}`, { item: id, is });
    if (typeof scale !== "string" && points(scale).length === texts.length) {
      points(scale).forEach((point, i) => {
        known(own[i]?.code ?? texts[i], point);
        text(`${id}/${point}`, (language) => /^\d*\s*[(=:.–-]*\s*(.*?)\)?$/.exec(words(language)[i] ?? "")?.[1] ?? "");
      });
      return { scale };
    }
    if (FIXED[question.type]?.[0] === "1") return { scale: { min: 1, max: texts.length, step: 1, lowLabel: "", highLabel: "" } };
    return { options: texts.map((_, i) => {
      known(own[i]?.code ?? texts[i], String(i + 1));
      return { id: String(i + 1), text: text(`${id}/${i + 1}`, (language) => words(language)[i] ?? "") };
    }) };
  };

  const pages = groups.rows.sort(order("group_order"));
  for (const group of pages) {
    const page: Item = { id: idFrom(groups.word(group, "group_name", base), idsOf({ items }), "page"), text: "", page: true, ...(group.randomization_group ? { random: true } : {}) };
    page.text = text(page.id, (language) => groups.word(group, "group_name", language));
    const help = text(`${page.id}/help`, (language) => groups.word(group, "description", language));
    const when = shownIf(group.grelevance, page.text);
    const made: Item[] = [];
    for (const question of questions.rows.filter(({ gid, parent_qid: parent }) => gid === group.gid && !Number(parent)).sort(order("question_order"))) {
      const { qid, type, title: id } = question;
      const name = questions.word(question, "question", base).split("\n")[0] || id;
      const attribute = (what: string) => attributes.get(`${qid} ${what}`) ?? "";
      if (type === "S" && /^(id|pid|participant(id)?|code|token)$/i.test(id)) {
        left.push(`“${id}” was left out: every session already has the participant’s ID.`);
        continue;
      }
      if (LEFT[type]) {
        left.push(`“${name}” was left out: it is ${LEFT[type]}.`);
        continue;
      }
      const item: Item = { id, text: text(id, (language) => questions.word(question, "question", language)) };
      const more = text(`${id}/help`, (language) => questions.word(question, "help", language));
      if (more) item.help = more;
      if (question.mandatory === "Y") item.blank = "never";
      else if (question.mandatory === "N") item.blank = "free";
      const rule = shownIf(question.relevance, name);
      if (rule) item.showIf = rule;
      const rows = parts.rows.filter(({ parent_qid: parent }) => parent === qid).sort(order("question_order"));
      const worded = (row: Fields, key: string) => text(key, (language) => parts.word(row, "question", language));
      const drawn = attribute("random_order") === "1" || [attribute("answer_order"), attribute("subquestion_order")].includes("random") ? { random: true as const } : {};
      if (attribute("random_group")) left.push(`“${name}” keeps its place on the page: only pages, statements and answers change places.`);
      if (type === "X") made.push({ id, text: item.text, passage: true, ...(rule ? { showIf: rule } : {}) });
      else if ("MP".includes(type)) {
        const none = attribute("exclude_all_others").split(";");
        const options = rows.map((row, i): Option => {
          values.set(`${id}_${row.title} Y`, { item: id, is: String(i + 1) });
          const words = worded(row, `${id}/${i + 1}`);
          return { id: String(i + 1), text: words, ...(none.includes(row.title) || ALONE.test(words) ? { alone: true as const } : {}) };
        });
        if (type === "P") left.push(`“${name}” asks for no comments.`);
        made.push({ ...item, options, several: true, ...drawn, ...(question.other === "Y" ? { other: true } : {}) });
      } else if ("KQ".includes(type)) {
        for (const row of rows) made.push({ ...item, id: `${id}_${row.title}`, text: `${item.text}\n${worded(row, `${id}_${row.title}`)}`.trim(), ...(type === "K" ? { number: {} } : { write: "line" }) });
      } else if (type === "N") {
        const [min, max] = ["min_num_value_n", "max_num_value_n"].map((what) => (attribute(what).trim() ? Number(attribute(what)) : NaN));
        made.push({ ...item, number: { ...(Number.isFinite(min) ? { min } : {}), ...(Number.isFinite(max) ? { max } : {}), ...(attribute("suffix") ? { unit: plain(attribute("suffix")) } : {}) } });
      } else if ("STU".includes(type)) made.push({ ...item, write: type === "S" ? "line" : "lines" });
      else if (type === "Y") {
        [["Y", 1], ["N", 0]].forEach(([code, is]) => values.set(`${id} ${code}`, { item: id, is }));
        for (const language of languages.slice(1)) Object.assign(translations[language], { [`${id}/0`]: wordsOf(language).no, [`${id}/1`]: wordsOf(language).yes });
        made.push({ ...item, scale: { min: 0, max: 1, step: 1, lowLabel: wordsOf(base).no, highLabel: wordsOf(base).yes } });
      } else {
        const how = answered(question, id);
        const checked = <T extends { text: string }>(asked: T, words = asked.text): T & Pick<Item, "correct"> => {
          const right = askedFor(words, how);
          if (!right) return asked;
          left.push(`An attention check was recognised. Its right answer is “${right.says}”.`);
          return { ...asked, correct: right.is };
        };
        const stated = rows.map((row): Row => ({ id: `${id}_${row.title}`, text: worded(row, `${id}_${row.title}`) }));
        // An array with one row without words is one question.
        const several = stated.some((row) => row.text) ? stated.map((row) => checked(row, rows.length > 1 ? row.text : `${item.text}\n${row.text}`)) : undefined;
        const asked = several ? { ...item, rows: several } : checked(item);
        const attention = [asked, ...(several ?? [])].some(({ correct }) => correct !== undefined);
        made.push({ ...asked, ...how, ...(several || how.options ? drawn : {}), ...(attention ? { attention } : {}), ...(question.other === "Y" && how.options ? { other: true } : {}) });
        if (type === "O") left.push(`“${name}” asks for no comment.`);
      }
    }
    if (made.length) items.push(...(pages.length > 1 || page.text ? [{ ...page, ...(help ? { help } : {}), ...(when ? { showIf: when } : {}) }] : []), ...made);
  }
  if (new Set(pages.map((group) => group.randomization_group).filter(Boolean)).size > 1) left.push("All pages in a random order change places with each other, not only those of one group.");
  const titles = table("surveys_languagesettings");
  const said = (field: string) => (language: string) => plain(titles.find((row) => row.surveyls_language === language)?.[field] ?? "");
  const title = text("/title", said("surveyls_title")) || "Questionnaire";
  const instructions = text("/instructions", (language) => [said("surveyls_welcometext")(language), said("surveyls_description")(language)].filter(Boolean).join("\n\n"));
  if (said("surveyls_endtext")(base)) left.push("The end message was left out: the window thanks people itself.");
  return {
    survey: trimmed({
      id: idFrom(title, []).replaceAll("_", "-"), version: "1.0", title, ...(instructions ? { instructions } : {}),
      timing: /\b(pre|before|vor)\b/i.test(title) ? "before-study" : "after-study", language: base, items, scoring: "none",
      ...(languages.length > 1 ? { translations } : {}),
    }),
    left,
  };
}

/** A questionnaire as text to write in a file. Another study has other tasks and conditions, so it is asked in all of
 * them there; only a text that differs between the conditions keeps their names, which that study then needs too. */
export function toFile(survey: Survey): string {
  const whole = { format: "studyloop-questionnaire", ...trimmed(survey) };
  delete whole.conditions;
  delete whole.tasks;
  return `${JSON.stringify(whole, null, 2)}\n`;
}

/** The questionnaire in a file: one that was saved here, or a LimeSurvey structure. */
export function fromFile(content: string): { survey: Survey; left: string[] } {
  if (content.trimStart().startsWith("<")) return fromLimeSurvey(content);
  let found: (Survey & { format?: string }) | null;
  try {
    found = JSON.parse(content);
  } catch {
    found = null;
  }
  if (found?.format !== "studyloop-questionnaire" || !isSurvey(found)) throw new Error("Choose a LimeSurvey file (.lss) or a questionnaire saved here (.json).");
  const survey: Survey & { format?: string } = { ...found };
  delete survey.format;
  return { survey, left: [] };
}
