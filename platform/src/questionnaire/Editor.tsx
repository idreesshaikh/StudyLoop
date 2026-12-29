/* Where a questionnaire is made: at the left as participants see it, at the right what the chosen question asks. */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { Ask, Asked, Heading } from "./Ask";
import {
  LIMITS, OTHER, asks, countAs, countedAs, differs, duplicated, endOf, idFrom, idsOf, inCondition, inLanguage, isNew, isOnce, keyText, labelAt, languagesOf, linesOf, listed, missedChecks, nameOf, newId, points, problemsOf, questionsOf, relined, renamed, scaleFrom, scaleText, score,
  scores, scoresOf, seriesOf, textsOf, translator, trimmed, untranslated, withKey, withNames, withRight, wordsIn, type Item, type Option, type Question, type Responses, type Row, type Scale, type Score, type Survey, type Timing, type Value,
} from "./model";
import { toFile } from "./limesurvey";
import { cellsOf, decoded, withRows } from "./table";
import { LANGUAGES, directionOf, hasWords, languageName, wordsOf } from "./words";

/** When it is asked, in a list: "30 minutes into each session". */
export const askedAt = ({ timing, minutes }: Survey): string =>
  minutes === undefined ? TIMINGS[timing] : minutes ? `${minutes} ${minutes === 1 ? "minute" : "minutes"} into each session` : "As soon as each session starts";
export const TIMINGS: Record<Timing, string> = {
  "before-study": "Once, before the first session",
  "pre-task": "Before each session",
  "during-task": "During each session",
  "post-task": "After each session",
  "after-study": "Once, after the last session",
  "each-picture": "After each picture",
};

const KINDS = { rating: "Rating", yes: "Yes or no", one: "One answer", several: "Several answers", number: "Number", text: "Written answer", passage: "Text to read", page: "New page" };
type Kind = keyof typeof KINDS;

const kindOf = ({ page, passage, scale, options, several, number }: Item): Kind =>
  page ? "page" : passage ? "passage" : scale ? (scale.min === 0 && scale.max === 1 ? "yes" : "rating") : options ? (several ? "several" : "one") : number ? "number" : "text";
const AGREE: Scale = { min: 1, max: 7, step: 1, lowLabel: "Strongly disagree", highLabel: "Strongly agree" };

/** What the answers to a question are called where they are chosen from. */
const answersOf = ({ scale, options, other }: Pick<Item, "scale" | "options" | "other">): { value: number | string; label: string }[] =>
  scale ? points(scale).map((point) => ({ value: point, label: scale.max - scale.min === 1 ? labelAt(scale, point) : [point, labelAt(scale, point)].filter((part) => part !== "").join(" ") }))
    : [...(options ?? []).map(({ id, text }) => ({ value: id, label: text })), ...(other ? [{ value: OTHER, label: "Other" }] : [])];

/** A question with other answers. What fits both stays: a scale's words become options and the other way round. */
function asKind(survey: Survey, item: Item, kind: Kind): Item {
  const { id, text, help, rows, blank, showIf } = item;
  const base: Item = { id, text, ...(help ? { help } : {}), ...(blank ? { blank } : {}), ...(showIf ? { showIf } : {}) };
  const plainRows = rows?.map((row) => ({ id: row.id, text: row.text }));
  const words = answersOf(item);
  const own = wordsOf(survey.language ?? "en");
  if (kind === "page") return { id, text, page: true, ...(item.page && item.random ? { random: true as const } : {}), ...(help ? { help } : {}), ...(showIf ? { showIf } : {}) };
  if (kind === "passage") return { id, text, passage: true, ...(showIf ? { showIf } : {}) };
  if (kind === "number") return { ...base, number: {} };
  if (kind === "text") return { ...base, write: "line" };
  if (kind === "yes") return { ...base, scale: { min: 0, max: 1, step: 1, lowLabel: own.no, highLabel: own.yes }, ...(plainRows ? { rows: plainRows } : {}) };
  if (kind === "rating") {
    const read = item.options ? scaleFrom(item.options.map((option) => option.text).join("\n")) : "";
    const before = survey.items.filter((one) => one.id !== id && one.scale && kindOf(one) === "rating").at(-1)?.scale;
    return { ...base, scale: typeof read === "string" ? (before ?? AGREE) : read, ...(plainRows ? { rows: plainRows } : {}) };
  }
  const options: Option[] = item.options ?? (item.scale ? words.map(({ value, label }) => label.replace(/^-?\d+(\.\d+)? /, "") || String(value)) : []).map((label, i) => ({ id: String(i + 1), text: label }));
  return { ...base, options, ...(kind === "several" ? { several: true as const } : plainRows ? { rows: plainRows } : {}), ...(item.other ? { other: true as const } : {}), ...(item.options && item.random ? { random: true as const } : {}) };
}

/** A new questionnaire, ready to be written. */
export function newSurvey(taken: string[], timing: Timing, language = "en"): Survey {
  return { id: idFrom("Questionnaire", taken).replaceAll("_", "-"), version: "1.0", title: "", timing, language, items: [], scoring: "none" };
}

/* ---------- its controls ---------- */

function Field({ label, hint, problem, children }: { label: string; hint?: ReactNode; problem?: string; children: (id: string, described: string | undefined) => ReactNode }) {
  const id = useId();
  return (
    <div className="qe-field">
      <label htmlFor={id}>{label}</label>
      {children(id, hint || problem ? `${id}hint` : undefined)}
      {(hint || problem) && <p id={`${id}hint`} className={problem ? "q-wrong" : "qe-hint"}>{problem || hint}</p>}
    </div>
  );
}

function Pick<T extends string>({ label, value, options, hint, onPick }: { label: string; value: T; options: readonly { value: T; label: string }[]; hint?: ReactNode; onPick: (value: T) => void }) {
  return (
    <Field label={label} hint={hint}>
      {(id, described) => (
        <select id={id} className="q-field qe-select" aria-describedby={described} value={value} onChange={(event) => onPick(event.target.value as T)}>
          {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      )}
    </Field>
  );
}

/** Text that is typed here and read as something else: what is typed stays as it is until the box is left. */
function Write({ label, hint, value, rows = 1, onWrite, onLeave, onPaste, language, placeholder, disabled }: {
  label: string;
  hint?: ReactNode;
  value: string;
  rows?: number;
  /** Says what is wrong with it, if anything is. */
  onWrite: (text: string) => string | void;
  onLeave?: (text: string) => void;
  /** Whether what is pasted was put elsewhere, so that this box takes only its own part. */
  onPaste?: (text: string) => boolean;
  language?: string;
  placeholder?: string;
  disabled?: boolean;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const text = typed ?? value;
  const lines = text.split("\n").reduce((all, line) => all + Math.max(1, Math.ceil(line.length / 38)), 0);
  const field = {
    className: "q-field", value: text, placeholder, disabled, dir: "auto" as const, lang: language, spellCheck: true,
    onChange: (event: { target: { value: string } }) => { setTyped(event.target.value); setProblem(onWrite(event.target.value) || ""); },
    onBlur: () => { if (!problem) { setTyped(null); onLeave?.(text); } },
    onPaste: (event: { clipboardData: DataTransfer; preventDefault: () => void }) => { if (onPaste?.(event.clipboardData.getData("text"))) { event.preventDefault(); setTyped(null); } },
  };
  return (
    <Field label={label} hint={hint} problem={problem}>
      {(id, described) => rows ? <textarea id={id} aria-describedby={described} rows={Math.min(14, Math.max(rows, lines))} {...field} /> : <input id={id} aria-describedby={described} {...field} />}
    </Field>
  );
}

function Tick({ label, hint, checked, disabled, onTick }: { label: string; hint?: string; checked: boolean; disabled?: boolean; onTick: (on: boolean) => void }) {
  return (
    <label className="qe-tick" data-disabled={disabled || undefined}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onTick(event.target.checked)} />
      <span>{label}{hint && <small>{hint}</small>}</span>
    </label>
  );
}

/* ---------- what is chosen ---------- */

/** A number that is typed, or nothing. */
const numberFrom = (text: string): number | undefined => (text.trim() ? Number(text.replace(",", ".")) : undefined);

/** The right answer to one question: ticks where several can be right. */
function Right({ question, label, onRight }: { question: Question; label: string; onRight: (correct: Value | undefined) => void }) {
  const answers = answersOf(question);
  if (question.number)
    return <Write label={label} rows={0} value={String(question.correct ?? "")} onWrite={(text) => {
      const value = numberFrom(text);
      if (Number.isNaN(value)) return "Write a number.";
      onRight(value);
    }} />;
  if (!question.several)
    return <Pick label={label} value={question.correct === undefined ? "" : String(question.correct)} options={[{ value: "", label: "None" }, ...answers.map(({ value, label }) => ({ value: String(value), label }))]}
      onPick={(picked) => onRight(answers.find(({ value }) => String(value) === picked)?.value)} />;
  const right = Array.isArray(question.correct) ? question.correct : [];
  return (
    <fieldset className="qe-field">
      <legend>{label}</legend>
      {answers.map(({ value, label }) => (
        <Tick key={value} label={label} checked={right.includes(String(value))} onTick={(on) => {
          const next = answers.map((answer) => String(answer.value)).filter((id) => (id === value ? on : right.includes(id)));
          onRight(next.length ? next : undefined);
        }} />
      ))}
    </fieldset>
  );
}

function QuestionSettings({ survey, item, conditions: all, change, set, rename }: {
  survey: Survey;
  item: Item;
  /** The study's conditions, where people who answer it are in one of them. */
  conditions: string[];
  /** Another questionnaire, in one step that Undo takes back. */
  change: (survey: Survey, what?: string) => void;
  set: (item: Item) => void;
  rename: (to: string) => void;
}) {
  const kind = kindOf(item);
  const { id, scale, options, number, showIf, rows } = item;
  const at = survey.items.findIndex((one) => one.id === id);
  const series = seriesOf(survey, item);
  const own = scoresOf(survey, series);
  const asked = questionsOf({ items: [item] });
  const has = asked.some(({ correct }) => correct !== undefined);
  const [right, setRight] = useState(has);
  const conditions = survey.items.slice(0, at).filter((one) => asks(one) && !one.rows && (one.options || (one.scale && points(one.scale).length <= 11)));
  const before = conditions.find((one) => one.id === showIf?.item);
  /** Without a value where there is none, so that nothing empty is saved. */
  const put = (part: Partial<Item>) => {
    const next = { ...item, ...part };
    for (const key of Object.keys(part) as (keyof Item)[]) if (next[key] === undefined || next[key] === "" && key !== "text") delete next[key];
    set(next);
  };
  const correct = (question: Question, value: Value | undefined) => {
    const put = <T extends Row>(row: T): T => {
      const next = { ...row, correct: value };
      if (value === undefined) delete next.correct;
      return next;
    };
    set(rows ? { ...item, rows: rows.map((row) => (row.id === question.id ? put(row) : row)) } : put(item));
  };
  const limit = (key: "min" | "max", text: string) => {
    const value = numberFrom(text);
    if (Number.isNaN(value)) return "Write a number.";
    put({ number: { ...number, [key]: value } });
  };
  return (
    <>
      <Pick label="Kind" value={kind} options={Object.entries(KINDS).map(([value, label]) => ({ value: value as Kind, label }))} onPick={(to) => set(asKind(survey, item, to))} />
      <Write label={kind === "page" ? "Title" : kind === "passage" ? "Text" : "Question"} rows={kind === "passage" ? 6 : 2} value={item.text} language={survey.language} onWrite={(text) => put({ text: text.trim() })} />
      {kind !== "passage" && <Write label={kind === "page" ? "Text below it" : "Explanation"} value={item.help ?? ""} language={survey.language} onWrite={(text) => put({ help: text.trim() })} />}
      {kind === "page" && at > 0 && (
        <Pick label="The page before" value={item.before ?? ""} options={[{ value: "", label: "People can go back to it" }, { value: "closed", label: "Is closed" }, { value: "shown", label: "Is closed and stays in view" }]}
          hint={item.before && "Nobody can change an answer on it any more."} onPick={(before) => put({ before: before || undefined, ...(before ? { random: undefined } : {}) })} />
      )}
      {kind === "page" && !item.before && (
        <Tick label="Random order" hint="Pages with this tick come in another order for each participant." checked={Boolean(item.random)} onTick={(on) => put({ random: on || undefined })} />
      )}
      {["rating", "yes", "one"].includes(kind) && (
        <Write label="Statements" rows={2} value={(rows ?? []).map((row) => row.text).join("\n")} language={survey.language}
          hint="One per line, if several are answered in the same way."
          onWrite={(text) => { const lines = listed(text); put({ rows: lines.length ? relined(lines, rows ?? [], `${id}_`) : undefined, ...(lines.length ? { reverse: undefined, correct: undefined } : options ? {} : { random: undefined }) }); }} />
      )}
      {scale && kind === "rating" && (
        <Write label="Answers" rows={2} value={scaleText(scale)} language={survey.language} hint="One per line, such as 1 = Not at all. Numbers between can stay without words."
          onWrite={(text) => { const read = scaleFrom(text); if (typeof read === "string") return read; put({ scale: read }); }} />
      )}
      {options && (
        <>
          <Write label="Answers" rows={3} value={options.map((option) => option.text).join("\n")} language={survey.language} hint="One per line." onWrite={(text) => put({ options: relined(linesOf(text), options) })} />
          <Tick label="Other" hint="A last answer that asks for its own words." checked={Boolean(item.other)} disabled={Boolean(rows)} onTick={(on) => put({ other: on || undefined })} />
          {kind === "several" && (
            <Pick label="Rules out the others" value={options.find((option) => option.alone)?.id ?? ""} options={[{ value: "", label: "None of them" }, ...options.map((option) => ({ value: option.id, label: option.text }))]}
              onPick={(alone) => put({ options: options.map(({ id, text }) => ({ id, text, ...(id === alone ? { alone: true as const } : {}) })) })} />
          )}
        </>
      )}
      {(rows || options) && (
        <Tick label="Random order" hint={rows ? "Each participant gets the statements in another order." : "Each participant gets the answers in another order. One that rules out the others stays last."} checked={Boolean(item.random)} onTick={(on) => put({ random: on || undefined })} />
      )}
      {number && (
        <div className="qe-pair">
          <Write label="Lowest" rows={0} value={String(number.min ?? "")} onWrite={(text) => limit("min", text)} />
          <Write label="Highest" rows={0} value={String(number.max ?? "")} onWrite={(text) => limit("max", text)} />
          <Write label="Unit" rows={0} value={number.unit ?? ""} language={survey.language} onWrite={(text) => put({ number: { ...number, unit: text.trim() || undefined } })} />
        </div>
      )}
      {item.write && <Pick label="Room for" value={item.write} options={[{ value: "line", label: "One line" }, { value: "lines", label: "Several lines" }]} onPick={(write) => put({ write })} />}
      {kind === "rating" && asked.some(({ attention }) => !attention) && (
        <>
          <Write label="Scores" rows={2} value={keyText(survey, series)} placeholder={series.length > 1 ? "Trust: 1, 2, 3R" : "Trust: 1"}
            hint={series.length > 1 ? "One per line: a name, then its statements by their blue numbers. 3R counts statement 3 the other way round." : "A name makes it a measure. 1R counts it the other way round."}
            onWrite={(text) => { const next = withKey(survey, series, text, own[0]?.rule === "sum" ? "sum" : undefined); if (typeof next === "string") return next; change(next); }} />
          <Pick label="A score is" value={own[0]?.rule === "sum" ? "sum" : "mean"} options={[{ value: "mean", label: "The mean of its statements" }, { value: "sum", label: "Their sum" }]}
            onPick={(rule) => change({ ...survey, scales: (survey.scales ?? []).map((one) => { if (!own.includes(one)) return one; const next: Score = { ...one }; if (rule === "sum") next.rule = rule; else delete next.rule; return next; }) })} />
        </>
      )}
      {(options || scale || number) && (
        <>
          <Tick label="Has a right answer" hint={item.attention ? undefined : "The right answers are counted as a score."} checked={right || has} onTick={(on) => {
            setRight(on);
            if (on) return;
            const next: Item = { ...item, ...(rows ? { rows: rows.map(({ id, text, reverse }) => ({ id, text, ...(reverse ? { reverse } : {}) })) } : {}) };
            delete next.correct;
            delete next.attention;
            set(next);
          }} />
          {(right || has) && (
            <>
              {asked.map((question) => <Right key={question.id} question={question} label={rows ? question.text : "Right answer"} onRight={(value) => correct(question, value)} />)}
              {!item.attention && (
                <Write label="Also counted as" rows={0} value={countedAs(survey, item)} placeholder="When the AI is wrong" hint="Questions with the same words here make a score of their own."
                  disabled={!has} onWrite={(text) => change(countAs(survey, item, text.trim()))} />
              )}
              <Tick label="Attention check" hint={rows ? "The statement with a right answer shows that they read it. No score has it." : "The right answer shows that they read it. No score has it."} checked={Boolean(item.attention)} onTick={(on) => put({ attention: on || undefined })} />
            </>
          )}
        </>
      )}
      {asks(item) && (
        <Pick label="Without an answer" hint="They can always skip the whole questionnaire." value={item.blank ?? ""} options={[{ value: "", label: "They are reminded once" }, { value: "free", label: "They can go on" }, { value: "never", label: "They can’t go on" }]}
          onPick={(blank) => put({ blank: blank || undefined })} />
      )}
      <Pick label="Shown" value={showIf?.item ?? ""} options={[{ value: "", label: "Always" }, ...(showIf && !before ? [{ value: showIf.item, label: "After a question that is gone" }] : []), ...conditions.map((one) => ({ value: one.id, label: `After an answer to “${one.text}”` }))]}
        onPick={(from) => put({ showIf: from ? { item: from, is: [] } : undefined })} />
      {kind === "page" && !item.before && <FromTable survey={survey} index={at} change={change} />}
      {before && (
        <fieldset className="qe-field">
          <legend>If they answered</legend>
          {answersOf(before).map(({ value, label }) => (
            <Tick key={value} label={label} checked={showIf!.is.includes(value)} onTick={(on) => put({ showIf: { ...showIf!, is: answersOf(before).map((answer) => answer.value).filter((one) => (one === value ? on : showIf!.is.includes(one))) } })} />
          ))}
        </fieldset>
      )}
      {kind === "passage" && all.length > (item.conditions ? 0 : 1) && <Among only legend="In the conditions" all={all.map((name) => ({ id: name, name }))} chosen={item.conditions} onChoose={(chosen) => put({ conditions: chosen })} />}
      {asks(item) && <Write label="Name in the data" rows={0} value={isNew(id) ? "" : id} placeholder={nameOf(survey, item)} onLeave={(to) => { if (to) rename(to); }}
        onWrite={(text) => { if (text && (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(text) || (text !== id && idsOf(survey).includes(text)))) return "Use a new name of letters, digits, - and _."; }} />}
    </>
  );
}

/** A page for each row of a table, such as many cases that are asked in the same way. */
function FromTable({ survey, index, change }: { survey: Survey; index: number; change: (survey: Survey, what: string) => void }) {
  const file = useRef<HTMLInputElement | null>(null);
  const [problem, setProblem] = useState("");
  const read = async (chosen: File) => {
    const next = withRows(survey, index, cellsOf(decoded(new Uint8Array(await chosen.arrayBuffer()))));
    if (typeof next === "string") return setProblem(next);
    setProblem("");
    change(next, `table ${chosen.name}`);
  };
  return (
    <Field label="One page for each row of a table" hint="Write {case} where the text of the column “case” belongs." problem={problem}>
      {(id, described) => (
        <>
          <button type="button" id={id} aria-describedby={described} className="q-button" onClick={() => file.current?.click()}>Choose table…</button>
          <input ref={file} type="file" hidden aria-label="Table" accept=".csv,.tsv,.txt" onChange={(event) => { const [chosen] = event.target.files ?? []; if (chosen) void read(chosen); event.target.value = ""; }} />
        </>
      )}
    </Field>
  );
}

/** The conditions or tasks it is asked in, at least one of them. All of them is the same as saying nothing. */
function Among({ legend, all, chosen, only, onChoose }: { legend: string; all: Named[]; chosen: string[] | undefined; /** None that is known is none, not all. */ only?: boolean; onChoose: (chosen: string[] | undefined) => void }) {
  const known = all.filter(({ id }) => chosen?.includes(id));
  const within = known.length || (only && chosen) ? known : all;
  return (
    <fieldset className="qe-field">
      <legend>{legend}</legend>
      {all.map((one) => (
        <Tick key={one.id} label={one.name} checked={within.includes(one)} disabled={within.length === 1 && within.includes(one)} onTick={(on) => {
          const next = all.filter((other) => (other === one ? on : within.includes(other)));
          onChoose(next.length === all.length ? undefined : next.map(({ id }) => id));
        }} />
      ))}
    </fieldset>
  );
}

function SurveySettings({ survey, change, conditions, people, tasks, timings, add, drop }: {
  survey: Survey;
  change: (survey: Survey) => void;
  conditions: string[];
  people: People[];
  tasks: Named[];
  timings: Timing[];
  add: (language: string) => void;
  drop: (language: string) => void;
}) {
  const put = (part: Partial<Survey>) => {
    const next = { ...survey, ...part };
    for (const key of Object.keys(part) as (keyof Survey)[]) if (next[key] === undefined || (next[key] === "" && key !== "title")) delete next[key];
    change(next);
  };
  const places = isOnce(survey.timing) ? people : conditions.map((name) => ({ name, conditions: [name] }));
  const apart = places.some((place) => place.conditions.length > 1);
  const [first, ...others] = languagesOf(survey);
  const named = (list: string[]) => list.map((value) => ({ value, label: languageName(value) }));
  const save = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([toFile(withNames(survey))], { type: "application/json" }));
    link.download = `${survey.id}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  };
  return (
    <>
      <Write label="Name" rows={0} value={survey.title} language={first} onWrite={(title) => put({ title: title.trim() })} />
      <Write label="Introduction" rows={2} value={survey.instructions ?? ""} language={first} onWrite={(text) => put({ instructions: text.trim() })} />
      <Pick label="Asked" value={survey.timing} options={timings.map((value) => ({ value, label: TIMINGS[value] }))} onPick={(timing) => put({ timing, minutes: undefined, ...(isOnce(timing) ? { tasks: undefined, conditions: people.some((one) => one.conditions.length === 1) ? survey.conditions : undefined } : {}) })} />
      {survey.timing === "during-task" && <Write label="Minutes after the start" rows={0} value={survey.minutes?.toString() ?? ""} hint="0 for at once. Leave it empty to open it yourself while StudyGaze records." onWrite={(text) => {
        const minutes = numberFrom(text);
        if (minutes !== undefined && !(Number.isInteger(minutes) && minutes >= 0 && minutes <= LIMITS.minutes)) return `Write a whole number from 0 to ${LIMITS.minutes}.`;
        put({ minutes });
      }} />}
      {places.length > 1 && (
        <Among legend={apart ? "In the groups" : "In the conditions"} all={places.map(({ name }) => ({ id: name, name }))}
          chosen={places.filter((place) => place.conditions.every((name) => survey.conditions?.includes(name))).map(({ name }) => name)}
          onChoose={(chosen) => put({ conditions: chosen && places.flatMap((place) => (chosen.includes(place.name) ? place.conditions : [])) })} />
      )}
      {tasks.length > 1 && !isOnce(survey.timing) && <Among legend="With the tasks" all={tasks} chosen={survey.tasks} onChoose={(chosen) => put({ tasks: chosen })} />}
      <Pick label="Written in" value={first} options={named(LANGUAGES.filter((language) => !others.includes(language)))} onPick={(language) => put({ language })} />
      <Field label="Also in" hint={others.some((language) => !hasWords(language)) ? "Buttons such as Continue stay in English where StudyGaze doesn’t know the words." : others.length > 0 && "Participants’ language is chosen with each session."}>
        {(id, described) => (
          <select id={id} className="q-field qe-select" aria-describedby={described} value="" onChange={(event) => add(event.target.value)}>
            <option value="" hidden>Add a language…</option>
            {named(LANGUAGES.filter((language) => language !== first && !others.includes(language))).map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
          </select>
        )}
      </Field>
      {others.map((language) => {
        const open = untranslated(survey, language).length;
        const all = wordsIn(survey).length;
        return (
          <div key={language} className="qe-language">
            <span>{languageName(language)}<small>{open ? `${open} of ${all} texts left to translate` : "Complete"}</small></span>
            <button type="button" className="q-button" onClick={() => drop(language)} aria-label={`Remove ${languageName(language)}`}>Remove</button>
          </div>
        );
      })}
      <Field label="Use it in another study">
        {(id) => <button type="button" id={id} className="q-button" disabled={!survey.items.length} onClick={save}>Save file…</button>}
      </Field>
    </>
  );
}

/** The chosen part's texts in another language, each under its original. */
function Translate({ survey, language, item, change }: { survey: Survey; language: string; item: Item | null; change: (survey: Survey) => void }) {
  const all = wordsIn(survey);
  const said = translator(survey, language);
  const own = item ? new Set(textsOf({ title: "", items: [item] }).map(({ key }) => key)) : new Set(["/title", "/instructions"]);
  const words = survey.translations?.[language] ?? {};
  const write = (key: string, text: string, now: string) => {
    // The same words elsewhere, such as the answers of the next question, get the same translation.
    const alike = all.filter((other) => other.key === key || (other.text === text && (words[other.key] ?? "") === (words[key] ?? "")));
    change({ ...survey, translations: { ...survey.translations, [language]: { ...words, ...Object.fromEntries(alike.map((other) => [other.key, now])) } } });
  };
  const statements = survey.items.flatMap(({ rows, attention }) => (rows ?? []).filter(({ correct }) => !attention || correct === undefined).map(({ id }) => id));
  const answers = item ? textsOf({ title: "", items: [{ ...item, rows: undefined }] }).map(({ key }) => key).filter((key) => key.startsWith(`${item.id}/`) && !/\/(help|unit)$/.test(key)) : [];
  /** A list goes line by line into the box and those after it, as published translations are printed: statements also into the next tables. */
  const spread = (key: string, pasted: string): boolean => {
    const lines = listed(pasted);
    const list = [statements, answers].find((keys) => keys.includes(key));
    if (!list || lines.length < 2) return false;
    const filled = list.slice(list.indexOf(key)).slice(0, lines.length).map((next, i) => [next, lines[i]]);
    change({ ...survey, translations: { ...survey.translations, [language]: { ...words, ...Object.fromEntries(filled) } } });
    return true;
  };
  return all.filter(({ key }) => own.has(key)).map(({ key, text }) => (
    <Write key={key} label={text} rows={1} value={words[key] || said(key, text)} language={language} onWrite={(now) => write(key, text, now)} onPaste={(pasted) => spread(key, pasted)}
      hint={key === item?.rows?.[0]?.id && item.rows.length > 1 ? "Paste a list here to fill the statements after it too." : undefined} />
  ));
}

/** What someone's answers give, after trying it. */
function Gives({ survey, responses }: { survey: Survey; responses: Responses | null }) {
  const found = scores(survey, responses ?? {});
  const total = score(survey, responses ?? {});
  const checks = questionsOf(survey).filter((question) => question.attention).length;
  const rows = [
    ...(total === null ? [] : [["Score", total] as const]),
    ...(survey.scales ?? []).map(({ id, label, items, rule }) => [label, id in found ? `${Number(found[id].toFixed(2))}${rule === "right" ? ` of ${items.length}` : ""}` : "Needs every answer"] as const),
    ...(checks ? [["Attention checks missed", `${missedChecks(survey, responses ?? {}).length} of ${checks}`] as const] : []),
  ];
  return (
    <div className="q-sheet">
      <h2>{responses ? "What these answers give" : "Skipped"}</h2>
      {rows.length > 0 && responses && <dl className="qe-gives">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      {responses && <p className="q-help">{Object.keys(responses).length} answers. Nothing was saved.</p>}
    </div>
  );
}

/** Something of the study, by the ID a questionnaire knows it by. */
interface Named { id: string; name: string }
/** People who work under the same conditions. */
interface People { name: string; conditions: string[] }

const DRAFT = "questionnaire-draft-";

export function QuestionnaireEditor({ survey: given, study, notes = [], conditions = [], people = [], tasks = [], timings = Object.keys(TIMINGS) as Timing[], onDone, onClose }: {
  survey: Survey;
  /** Keeps what isn't saved yet apart from that of other studies. */
  study: string;
  /** What the researcher should know about it, such as what a file had besides. */
  notes?: string[];
  /** The study's conditions: it can be asked in some of them only. */
  conditions?: string[];
  /** Who can be asked something only once: nobody apart where everyone works under every condition. */
  people?: People[];
  /** Its tasks, likewise. */
  tasks?: Named[];
  /** When this study can ask it. */
  timings?: Timing[];
  onDone: (survey: Survey) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement | null>(null);
  const paper = useRef<HTMLDivElement | null>(null);
  const side = useRef<HTMLFormElement | null>(null);
  const draft = `${DRAFT}${study}-${given.id}`;
  /** Every step, so that Undo goes back; typing in one place is one step. */
  const [steps, setSteps] = useState<{ survey: Survey; what: string }[]>(() => {
    try {
      const kept = localStorage.getItem(draft);
      if (kept) return [{ survey: given, what: "" }, { survey: JSON.parse(kept) as Survey, what: "draft" }];
    } catch { /* without storage nothing is kept */ }
    return [{ survey: given, what: "" }];
  });
  const { survey } = steps.at(-1)!;
  /** The chosen part. Its settings stay as they are while it only gets another name, so that nobody loses their place. */
  const [{ id: chosen, turn }, select] = useState<{ id: string | null; turn: number }>({ id: null, turn: 0 });
  const setChosen = (id: string | null) => select((before) => ({ id, turn: before.turn + 1 }));
  const [language, setLanguage] = useState(survey.language ?? "en");
  const [trying, setTrying] = useState<{ gives?: Responses | null } | null>(null);
  /** Another order each time it is tried. */
  const [seed, setSeed] = useState("");
  /** Which condition it is tried in, where people read something else in each. */
  const [tried, setTried] = useState(conditions[0]);
  const [told, setTold] = useState(false);
  const base = survey.language ?? "en";
  const translating = language !== base && languagesOf(survey).includes(language);
  const spoken = translating ? language : base;
  const item = survey.items.find(({ id }) => id === chosen) ?? null;
  /** A text for conditions of another study, such as in a file from there, would be read by nobody. */
  const strange = survey.items.filter(({ conditions: some }) => some && !some.some((name) => conditions.includes(name)));
  const problems = [...useMemo(() => problemsOf(survey), [survey]), ...strange.map(({ id, conditions: some }) =>
    ({ item: id, text: `This study has no condition “${some![0]}”. ${conditions.length ? "Choose others for this text, or delete it." : "Delete this text."}` }))];

  const change = (next: Survey, what = `${chosen}`) => {
    const kept = withRight(next);
    setSteps((before) => (before.at(-1)!.what === what && what !== "" && before.length > 1 ? [...before.slice(0, -1), { survey: kept, what }] : [...before.slice(-199), { survey: kept, what }]));
    try { localStorage.setItem(draft, JSON.stringify(kept)); } catch { /* full or forbidden: Done still saves it */ }
  };
  const forget = () => { try { localStorage.removeItem(draft); } catch { /* nothing was kept */ } };
  const undo = () => {
    if (steps.length < 2) return;
    const before = steps.at(-2)!.survey;
    setSteps(steps.slice(0, -1));
    if (chosen && !before.items.some(({ id }) => id === chosen)) setChosen(null);
    try { localStorage.setItem(draft, JSON.stringify(before)); } catch { /* as above */ }
  };
  const set = (next: Item, what?: string) => change({ ...survey, items: survey.items.map((one) => (one.id === next.id ? next : one)) }, what);
  const index = survey.items.findIndex(({ id }) => id === chosen);
  const withItems = (items: Item[], what: string) => change({ ...survey, items }, what);
  const add = (kind: Kind) => {
    const made = asKind(survey, { id: newId(survey), text: "", write: "line" }, kind);
    const place = index < 0 ? survey.items.length : index + 1;
    withItems([...survey.items.slice(0, place), made, ...survey.items.slice(place)], `add ${made.id}`);
    setChosen(made.id);
    setTold(false);
  };
  const move = (by: number) => {
    const items = [...survey.items];
    [items[index], items[index + by]] = [items[index + by], items[index]];
    withItems(items, "move");
  };
  const copy = () => {
    const next = duplicated(survey, index);
    const { id } = next.items[endOf(survey.items, index)];
    change(next, `add ${id}`);
    setChosen(id);
  };
  const remove = () => {
    const end = endOf(survey.items, index);
    withItems(survey.items.filter((_, i) => i < index || i >= end), `remove ${chosen}`);
    setChosen((survey.items[end] ?? survey.items[index - 1])?.id ?? null);
  };
  const rename = (to: string) => {
    if (!item || to === item.id || idsOf(survey).includes(to)) return;
    change(renamed(survey, item.id, to));
    select((before) => ({ ...before, id: to }));
  };

  useEffect(() => {
    if (dialog.current?.open) return;
    dialog.current?.showModal();
    dialog.current?.querySelector<HTMLElement>(given.title ? ".qe-part" : ".qe-side input")?.focus();
  }, [given]);
  useEffect(() => {
    paper.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
  }, [chosen, survey.items.length]);

  const shown = translating ? inLanguage(survey, language) : survey;
  const words = wordsOf(spoken);
  const marks = useMemo(() => {
    const series = item && !translating ? seriesOf(survey, item) : [];
    return new Map(series.length > 1 && item?.scale && item.scale.max - item.scale.min > 1 ? series.map(({ id }, i) => [id, i + 1]) : []);
  }, [survey, item, translating]);
  let number = 0;
  const choose = (id: string | null) => { setChosen(id); setTold(false); };
  /** A part of the page that can be chosen, by pointer or keyboard. */
  const part = (id: string | null, name: string, children: ReactNode) => (
    <div key={id ?? "/"} className="qe-part focus-ring-owned" role="button" tabIndex={0} aria-current={chosen === id} aria-label={name}
      data-problem={told && problems.some((problem) => problem.item === id) ? "" : undefined} onClick={() => choose(id)} onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(id); }
        const by = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
        if (!by) return;
        event.preventDefault();
        const to = event.currentTarget[by > 0 ? "nextElementSibling" : "previousElementSibling"] as HTMLElement | null;
        if (to?.classList.contains("qe-part")) { to.focus(); to.click(); }
      }}>
      <div inert>{children}</div>
    </div>
  );
  /** What a part has besides what participants see. */
  const why = ({ showIf: rule, conditions: some }: Item) => {
    const before = rule && survey.items.find(({ id }) => id === rule.item);
    return [
      some && `Only in ${some.map((name) => `“${name}”`).join(" and ")}`,
      before && `Shown after ${answersOf(before).filter(({ value }) => rule.is.includes(value)).map(({ label }) => `“${label}”`).join(" or ") || "an answer"} to “${before.text}”`,
    ].filter(Boolean).join(". ");
  };
  const left = translating ? untranslated(survey, language) : [];
  /** On to the next part with a text to translate, and round again from the top, with its first empty box ready. */
  const nextLeft = () => {
    const places = left.map(({ key }) => survey.items.findIndex(({ id, rows }) => id === key.split("/")[0] || rows?.some((row) => row.id === key.split("/")[0])));
    const place = places.find((at) => at > index) ?? places[0];
    flushSync(() => choose(survey.items[place]?.id ?? null));
    [...side.current!.querySelectorAll("textarea")].find((box) => !box.value)?.focus();
  };
  const said = problems.find((problem) => problem.item === chosen) ?? problems[0];
  /** Does it, or says what stands in the way and goes there. */
  const once = (ready: () => void) => () => {
    if (!problems.length) return ready();
    setTold(true);
    setChosen(problems[0].item);
  };

  return (
    <dialog ref={dialog} className="qe" aria-label={survey.title || "New questionnaire"} onCancel={(event) => { event.preventDefault(); if (steps.length < 2) { forget(); onClose(); } }}
      onKeyDown={(event) => {
        if (event.key === "Escape") event.preventDefault();
        if (event.key === "z" && (event.metaKey || event.ctrlKey) && !event.shiftKey && !/^(INPUT|TEXTAREA)$/.test((event.target as HTMLElement).tagName)) { event.preventDefault(); undo(); }
      }}>
      <header className="qe-bar">
        {trying ? (
          <>
            <p className="qe-name">As participants see it</p>
            {differs(survey) && (
              <select className="q-field qe-select" aria-label="Condition" value={tried} onChange={(event) => { setTried(event.target.value); setTrying({}); }}>
                {conditions.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            )}
            <button type="button" className="q-button q-button--primary" onClick={() => setTrying(null)}>Edit</button>
          </>
        ) : (
          <>
            <p className="qe-name">{survey.title || "New questionnaire"}</p>
            {told && said && <p className="qe-said q-wrong" role="alert">{said.text}</p>}
            {languagesOf(survey).length > 1 && (
              <select className="q-field qe-select" aria-label="Language" value={spoken} onChange={(event) => setLanguage(event.target.value)}>
                {languagesOf(survey).map((one) => <option key={one} value={one}>{languageName(one)}</option>)}
              </select>
            )}
            <select className="q-field qe-select qe-add" aria-label="Add a question" value="" disabled={translating} onChange={(event) => add(event.target.value as Kind)}>
              <option value="" hidden>Add question</option>
              {Object.entries(KINDS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <button type="button" className="q-button" disabled={steps.length < 2} onClick={undo}>Undo</button>
            <button type="button" className="q-button" onClick={once(() => { setSeed(String(Math.random())); setTrying({}); })}>Try it</button>
            <span className="qe-gap" />
            <button type="button" className="q-button" onClick={() => { forget(); onClose(); }}>Cancel</button>
            <button type="button" className="q-button q-button--primary" onClick={once(() => { forget(); onDone(trimmed(withNames(survey))); })}>Done</button>
          </>
        )}
      </header>
      {trying ? (
        <div className="qe-try">
          {"gives" in trying ? <Gives survey={survey} responses={trying.gives ?? null} /> : <Ask key={tried} survey={inCondition(survey, tried)} language={spoken} seed={seed} onAnswer={(responses) => setTrying({ gives: responses })} />}
        </div>
      ) : (
        <div className="qe-body">
          <div ref={paper} className="qe-paper">
            <div className="q-sheet" lang={spoken} dir={directionOf(spoken)}>
              {part(null, "The questionnaire", (
                <header className="q-head">
                  <h2>{shown.title || <span className="qe-empty">Name</span>}</h2>
                  {shown.instructions && <p>{shown.instructions}</p>}
                </header>
              ))}
              {shown.items.map((one) => {
                const rule = why(one);
                if (asks(one)) number += 1;
                return part(one.id, one.text || "Without words yet", (
                  <>
                    {rule && <p className="q-help">{rule}</p>}
                    {one.page ? <><p className="qe-page">{one.before === "shown" ? "New page, below the one before" : one.before ? "New page, no way back" : one.random ? "New page, in a random order" : "New page"}</p><Heading head={one} /></>
                      : one.passage ? <p className="q-passage">{one.text || "…"}</p>
                      : <Asked item={one.text || one.rows ? one : { ...one, text: "…" }} number={number} words={words} marks={marks} missing={() => ""} of={() => ({ value: undefined, onChange: () => undefined, own: "", onOwn: () => undefined })} />}
                  </>
                ));
              })}
              {!survey.items.length && <p className="q-help">Add its first question above.</p>}
            </div>
          </div>
          <form ref={side} className="qe-side" aria-label="Settings" onSubmit={(event) => event.preventDefault()}>
            {translating ? (
              <>
                <div className="qe-language">
                  <span>{left.length ? `${left.length} of ${wordsIn(survey).length} texts left` : "Complete"}</span>
                  <button type="button" className="q-button" disabled={!left.length} onClick={nextLeft}>Next one</button>
                </div>
                <Translate key={turn} survey={survey} language={language} item={item} change={change} />
              </>
            ) : item ? (
              <>
                <QuestionSettings key={turn} survey={survey} item={item} conditions={isOnce(survey.timing) && !people.some((one) => one.conditions.length === 1) ? [] : conditions} change={change} set={set} rename={rename} />
                <div className="qe-order">
                  <button type="button" className="q-button" disabled={index === 0} onClick={() => move(-1)}>Move up</button>
                  <button type="button" className="q-button" disabled={index === survey.items.length - 1} onClick={() => move(1)}>Move down</button>
                  <button type="button" className="q-button" onClick={copy}>{item.page ? "Duplicate page" : "Duplicate"}</button>
                  <button type="button" className="q-button" onClick={remove}>{item.page ? "Delete page" : "Delete"}</button>
                </div>
              </>
            ) : (
              <>
              {(steps[1]?.what === "draft" ? ["This has the changes you hadn’t saved. Undo takes them out.", ...notes] : notes).map((note) => <p key={note} className="qe-hint">{note}</p>)}
              <SurveySettings survey={survey} change={change} conditions={conditions} people={people} tasks={tasks} timings={timings}
                add={(added) => { change({ ...survey, translations: { ...survey.translations, [added]: {} } }, `language ${added}`); }}
                drop={(gone) => {
                  const translations = { ...survey.translations };
                  delete translations[gone];
                  const next = { ...survey, translations };
                  if (!Object.keys(translations).length) delete (next as Survey).translations;
                  change(next, `language ${gone}`);
                }} />
              </>
            )}
          </form>
        </div>
      )}
    </dialog>
  );
}
