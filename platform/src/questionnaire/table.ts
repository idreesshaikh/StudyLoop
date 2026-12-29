/* A table as spreadsheets, R and Python save it, and a page of a questionnaire for each of its rows. */
import { LIMITS, countAs, duplicated, endOf, fits, labelAt, points, questionsOf, type Item, type Question, type Survey, type Value } from "./model";

/** Text in UTF-8, in UTF-16 with its mark, or in the older Western European letters. */
export function decoded(bytes: Uint8Array): string {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder("utf-16le").decode(bytes);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

/** The cells of a table with commas, semicolons or tabs, and quotes around a cell that holds one of them or several lines. */
export function cellsOf(file: string): string[][] {
  const text = file.replace(/\r\n?/g, "\n");
  const header = text.trimStart().split("\n", 1)[0];
  const separator = [",", ";", "\t"].reduce((best, mark) => (header.split(mark).length > header.split(best).length ? mark : best));
  const rows = [[""]];
  let quoted = false;
  for (let at = 0; at < text.length; at++) {
    const row = rows.at(-1)!;
    const last = row.length - 1;
    if (quoted && text[at] === '"' && text[at + 1] === '"') row[last] += text[at++];
    else if (text[at] === '"' && (quoted || !row[last])) quoted = !quoted;
    else if (!quoted && text[at] === separator) row.push("");
    else if (!quoted && text[at] === "\n") rows.push([""]);
    else row[last] += text[at];
  }
  return rows.map((row) => row.map((cell) => cell.trim()));
}

/** What a column is called, however it is typed. */
const key = (name: string) => name.replace(/\s+/g, " ").trim().toLowerCase();
const PLACE = /\{([^{}]+)\}/g;
const textsIn = ({ text, help = "", options = [], rows = [] }: Item): string[] => [text, help, ...[...options, ...rows].map((one) => one.text)];
/** The columns that set what has no text to write them in. */
const RIGHT = "right answer";
const COUNTED = "also counted as";

/** The answer that a cell names, by its words or its number. */
function answerIn(cell: string, question: Question): Value | undefined {
  const { options, scale, several } = question;
  const named = (text: string) => options?.find((option) => key(option.text) === key(text))?.id;
  const number = Number(cell.replace(",", "."));
  const value = several ? cell.split(/[;|]/).map((part) => named(part) ?? "") : options ? named(cell) : (scale && points(scale).find((point) => key(labelAt(scale, point)) === key(cell))) ?? number;
  return value !== undefined && fits(question, value) ? value : undefined;
}

/** The questionnaire with a page for each row, in place of the one at `index`: `{name}` in its texts becomes what the row
 * has in the column of that name. Or why that can't be. */
export function withRows(survey: Survey, index: number, table: string[][]): Survey | string {
  const [[, header] = [0, []], ...rows] = table.map((row, i) => [i + 1, row] as const).filter(([, row]) => row.some(Boolean));
  const names = header.map(key);
  const size = endOf(survey.items, index) - index;
  const page = survey.items.slice(index, index + size);
  const places = page.flatMap(textsIn).flatMap((text) => [...text.matchAll(PLACE)].map(([, name]) => name));
  if (!rows.length) return "The table needs a row with the columns’ names and one for each page.";
  if (!places.some((name) => names.includes(key(name)))) return `Write {${header.find(Boolean)}} on this page where the text of that column belongs, then choose the table again.`;
  const unknown = places.find((name) => !names.includes(key(name)));
  if (unknown) return `The table has no column “${unknown}”. It has ${header.filter(Boolean).join(", ")}.`;
  if (survey.items.length + (rows.length - 1) * size > LIMITS.items) return `A questionnaire has up to ${LIMITS.items} questions and pages. These would be ${survey.items.length + (rows.length - 1) * size}.`;
  let made = survey;
  for (let i = 1; i < rows.length; i++) made = duplicated(made, index + (i - 1) * size);
  const own = made.items.slice(index, index + rows.length * size);
  const filled: Item[] = [];
  const counted: [string, string][] = [];
  for (const [i, [number, row]] of rows.entries()) {
    const cell = (name: string) => row[names.indexOf(name)] ?? "";
    const fill = (text: string) => text.replace(PLACE, (_, name: string) => cell(key(name)));
    const items = own.slice(i * size, (i + 1) * size).map(({ help, ...item }): Item => ({
      ...item, text: fill(item.text).trim(), ...(help && fill(help).trim() ? { help: fill(help).trim() } : {}),
      ...(item.options ? { options: item.options.map((option) => ({ ...option, text: fill(option.text) })) } : {}),
      ...(item.rows ? { rows: item.rows.map((one) => ({ ...one, text: fill(one.text) })) } : {}),
    }));
    const tested = items.filter(({ correct, attention }) => correct !== undefined && !attention);
    if (!tested.length && [RIGHT, COUNTED].some((name) => names.includes(name))) return "No question on this page has a right answer yet. Give it one, so that the table can change it.";
    if (names.includes(RIGHT)) {
      if (!cell(RIGHT)) return `Row ${number} has no right answer.`;
      for (const item of tested) {
        const right = answerIn(cell(RIGHT), questionsOf({ items: [item] })[0]);
        if (right === undefined) return `Row ${number}: “${cell(RIGHT)}” is no answer to “${item.text}”.`;
        item.correct = right;
      }
    }
    if (names.includes(COUNTED)) counted.push([tested.at(-1)!.id, cell(COUNTED)]);
    // A text that a row has no words for is left out.
    filled.push(...items.filter(({ passage, text }) => !passage || text));
  }
  made = { ...made, items: [...made.items.slice(0, index), ...filled, ...made.items.slice(index + rows.length * size)] };
  for (const [id, name] of counted) made = countAs(made, made.items.find((item) => item.id === id)!, name);
  return made;
}
