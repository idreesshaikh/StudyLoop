/* A questionnaire as participants see it: one page after the other, in their language. StudyGaze's window shows it, and
 * so does "Try It" where it is made. */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { OTHER, asks, checkedResponses, fits, inLanguage, labelAt, otherOf, pagesOf, points, questionsOf, shownItems, shuffled, type Item, type Question, type Responses, type Scale, type Survey, type Value } from "./model";
import { directionOf, wordsOf, type Words } from "./words";

/** More answers than this are marks on one line, as the NASA-TLX is printed; more than the second are typed. */
const KEYS = 11;
const LINE = 21;
/** More options than this stand below each other, also for several statements. */
const COLUMNS = 8;

interface Answering {
  value: Value | undefined;
  onChange: (value: Value | undefined) => void;
  /** The words of an "other" answer. */
  own: string;
  onOwn: (text: string) => void;
}

const worded = (scale: Scale) => points(scale).every((point) => labelAt(scale, point));

/** One answer of a row of answers: a key with a number or words, or a mark. */
function Point({ name, checked, label, children, onChoose }: { name: string; checked: boolean; label?: string; children?: ReactNode; onChoose: () => void }) {
  return (
    <label className="q-point">
      <input type="radio" name={name} checked={checked} aria-label={label} onChange={onChoose} />
      <span>{children}</span>
    </label>
  );
}

/** What the numbers mean, below or above them. */
function Ends({ scale }: { scale: Scale }) {
  const all = points(scale);
  if (worded(scale)) return null;
  return (
    <div className="q-ends" style={{ gridTemplateColumns: `repeat(${all.length}, minmax(0, 1fr))` }} aria-hidden="true">
      {all.map((point, i) => {
        const text = labelAt(scale, point);
        return text && <span key={point} style={{ gridColumn: i + 1 }} data-end={i === 0 ? "low" : i === all.length - 1 ? "high" : undefined}><span>{text}</span></span>;
      })}
    </div>
  );
}

function Rating({ question, value, onChange }: { question: Question } & Answering) {
  const scale = question.scale!;
  const all = points(scale);
  if (all.length > LINE)
    return (
      <>
        <input className="q-field q-field--number" type="number" min={scale.min} max={scale.max} step={scale.step ?? 1} aria-label={`${scale.min}, ${scale.lowLabel}, – ${scale.max}, ${scale.highLabel}`}
          value={typeof value === "number" ? value : ""} onChange={(event) => onChange(event.target.value === "" ? undefined : event.target.valueAsNumber)} />
        <p className="q-help">{scale.min} = {scale.lowLabel}, {scale.max} = {scale.highLabel}</p>
      </>
    );
  const words = worded(scale);
  return (
    <>
      <div className={all.length > KEYS ? "q-line" : "q-keys"}>
        {all.map((point) => {
          const label = labelAt(scale, point);
          return (
            <Point key={point} name={question.id} checked={value === point} label={words ? undefined : label ? `${point}, ${label}` : String(point)} onChoose={() => onChange(point)}>
              {words ? label : all.length <= KEYS && point}
            </Point>
          );
        })}
      </div>
      <Ends scale={scale} />
    </>
  );
}

function Choice({ question, words, value, onChange, own, onOwn }: { question: Question; words: Words } & Answering) {
  const { options = [], several, other } = question;
  const chosen = Array.isArray(value) ? value : value === undefined ? [] : [String(value)];
  const alone = new Set(options.filter((option) => option.alone).map((option) => option.id));
  const choose = (id: string) => {
    if (!several) return onChange(id);
    const rest = chosen.includes(id) ? chosen.filter((one) => one !== id) : alone.has(id) ? [id] : [...chosen.filter((one) => !alone.has(one)), id];
    // In the order they are asked, however they were ticked.
    onChange(rest.length ? [...options.map((option) => option.id), OTHER].filter((one) => rest.includes(one)) : undefined);
  };
  const row = (id: string, text: string) => (
    <label key={id} className="q-option">
      <input type={several ? "checkbox" : "radio"} name={question.id} checked={chosen.includes(id)} onChange={() => choose(id)} />
      <span>{text}</span>
    </label>
  );
  return (
    <div className="q-options">
      {options.map(({ id, text }) => row(id, text))}
      {other && (
        <div className="q-other">
          {row(OTHER, words.other)}
          <input className="q-field" aria-label={words.other} value={own} dir="auto" onChange={(event) => { onOwn(event.target.value); if (event.target.value && !chosen.includes(OTHER)) choose(OTHER); }} />
        </div>
      )}
    </div>
  );
}

/** Statements that are answered in the same way: one below the other, their answers in columns. */
function Grid({ item, rows, of, missing, words, marks }: { item: Item; rows: Question[]; of: (question: Question) => Answering; missing: (question: Question) => string; words: Words; marks?: Map<string, number> }) {
  const { scale, options = [] } = item;
  const columns = scale ? points(scale).map((point) => ({ id: point as string | number, text: labelAt(scale, point) })) : options.map(({ id, text }) => ({ id: id as string | number, text }));
  const wide = columns.length <= (scale ? KEYS : COLUMNS);
  const heads = scale ? worded(scale) : true;
  return (
    <div className="q-grid" data-columns={columns.length > 5 ? "many" : undefined} role="group">
      {wide && (
        <div className="q-heads" aria-hidden="true">
          <span />
          {heads ? <div className="q-cells">{columns.map(({ id, text }) => <span key={id}>{text}</span>)}</div> : <Ends scale={scale!} />}
        </div>
      )}
      {rows.map((question) => {
        const answering = of(question);
        const wrong = missing(question);
        return (
          <fieldset key={question.id} className="q-row" data-question={question.id} data-missing={wrong ? "" : undefined}>
            <legend><Mark at={marks?.get(question.id)} />{question.text}{wrong && <small className="q-wrong">{wrong}</small>}</legend>
            {wide ? (
              <div className="q-cells">
                {columns.map(({ id, text }) => (
                  <Point key={id} name={question.id} checked={answering.value === id} label={heads ? text : text ? `${id}, ${text}` : String(id)} onChoose={() => answering.onChange(id)}>
                    {!heads && id}
                    {heads && <em>{text}</em>}
                  </Point>
                ))}
              </div>
            ) : scale ? <Rating question={question} {...answering} /> : <Choice question={question} words={words} {...answering} />}
          </fieldset>
        );
      })}
    </div>
  );
}

const Mark = ({ at }: { at?: number }) => (at ? <span className="q-mark">{at}</span> : null);

/** One question with its answers, or several statements with theirs. */
export function Asked({ item, number, words, of, missing, marks }: {
  item: Item;
  number: number;
  words: Words;
  of: (question: Question) => Answering;
  /** Why a question can't stay as it is; empty when it can. */
  missing: (question: Question) => string;
  /** The numbers that scores name statements by, where the questionnaire is made. */
  marks?: Map<string, number>;
}) {
  const id = useId();
  const [first] = questionsOf({ items: [item] });
  const label = <><Mark at={marks?.get(item.id)} /><span className="q-number">{number}. </span>{item.text}</>;
  if (item.rows)
    return (
      <section className="q-card" aria-labelledby={id}>
        <p id={id} className="q-text">{label}</p>
        {item.help && <p className="q-help">{item.help}</p>}
        <Grid item={item} rows={questionsOf({ items: [item] })} of={of} missing={missing} words={words} marks={marks} />
      </section>
    );
  const answering = of(first);
  const wrong = missing(first);
  const { scale, options, number: limits, write } = item;
  return (
    <fieldset className="q-card" data-question={item.id} data-missing={wrong ? "" : undefined} aria-describedby={wrong ? `${id}wrong` : undefined}>
      <legend className="q-text">{label}</legend>
      {item.help && <p className="q-help">{item.help}</p>}
      {scale ? <Rating question={first} {...answering} />
        : options ? <Choice question={first} words={words} {...answering} />
        : limits ? (
          <span className="q-unit">
            <input className="q-field q-field--number" type="number" step="any" min={limits.min} max={limits.max} aria-label={item.text} value={typeof answering.value === "number" ? answering.value : ""}
              onChange={(event) => answering.onChange(event.target.value === "" ? undefined : event.target.valueAsNumber)} />
            {limits.unit}
          </span>
        ) : write === "lines"
          ? <textarea className="q-field" rows={4} dir="auto" aria-label={item.text} value={String(answering.value ?? "")} onChange={(event) => answering.onChange(event.target.value || undefined)} />
          : <input className="q-field" dir="auto" aria-label={item.text} value={String(answering.value ?? "")} onChange={(event) => answering.onChange(event.target.value || undefined)} />}
      {/* Its line is always there, so that no question moves. */}
      <p id={`${id}wrong`} className="q-wrong">{wrong}</p>
    </fieldset>
  );
}

/** What stands at the top of a page. */
export const Heading = ({ head }: { head: Item }) => (
  <header className="q-page-head">
    {head.text && <h3>{head.text}</h3>}
    {head.help && <p>{head.help}</p>}
  </header>
);

/** A button's words, in a place that fits the longest of them, so that nothing moves when they change. */
const Stable = ({ all, shown }: { all: string[]; shown: string }) => (
  <span className="q-stable">{all.map((text) => <span key={text} aria-hidden={text !== shown} data-shown={text === shown || undefined}>{text}</span>)}</span>
);

export function Ask({ survey: asked, language, seed, step, onAnswer }: {
  survey: Survey;
  language: string;
  /** What a random order is drawn from: another one for each participant and session. */
  seed: string;
  /** Which of several questionnaires this is, such as "1 / 3". */
  step?: string;
  /** Null when they chose not to answer. It resolves once the answers are kept. */
  onAnswer: (responses: Responses | null, msToComplete: number) => Promise<void> | void;
}) {
  const survey = shuffled(inLanguage(asked, language), seed);
  const spoken = asked.translations?.[language] ? language : (asked.language ?? "en");
  const words = wordsOf(spoken);
  const form = useRef<HTMLFormElement | null>(null);
  const below = useRef<HTMLDivElement | null>(null);
  const heading = useRef<HTMLHeadingElement | null>(null);
  const [since] = useState(() => Date.now());
  const [responses, setResponses] = useState<Responses>({});
  const [at, setAt] = useState(0);
  const [reminded, setReminded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const shown = shownItems(survey, responses);
  const pages = pagesOf(shown).filter(({ head, items }) => items.length || head?.help);
  const page = pages[Math.min(at, pages.length - 1)];
  /** Where what is in view begins: with the first of the pages that stay above this one. */
  let top = at;
  while (top > 0 && pages[top]?.head?.before === "shown") top -= 1;
  const last = at >= pages.length - 1;
  const questions = shown.filter(asks);
  const many = pages.length > 1;

  const why = (question: Question): string => {
    const value = responses[question.id];
    if (value === undefined) return question.blank === "free" ? "" : question.blank === "never" ? words.needed : words.missing;
    if (fits(question, value)) return "";
    const { min, max } = question.scale ?? question.number ?? {};
    return `${words.number}${min !== undefined && max !== undefined ? ` (${min}–${max})` : min !== undefined ? ` (≥ ${min})` : max !== undefined ? ` (≤ ${max})` : ""}.`;
  };
  const open = page ? questionsOf(page).filter((question) => why(question)) : [];
  const stuck = open.filter((question) => question.blank === "never" || responses[question.id] !== undefined);

  useEffect(() => {
    // Below a page that stays, the new one comes into view and moves nothing more than it has to.
    if (below.current) below.current.scrollIntoView({ block: "nearest" });
    else form.current?.scrollIntoView({ block: "start" });
    (below.current ?? heading.current)?.focus({ preventScroll: true });
  }, [at]);

  const set = (id: string, value: Value | undefined) => setResponses((previous) => {
    const next = { ...previous };
    if (value === undefined) delete next[id];
    else next[id] = value;
    return next;
  });

  async function finish(given: Responses | null) {
    setSaving(true);
    setError("");
    try {
      await onAnswer(given, Date.now() - since);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setSaving(false);
    }
  }
  function go() {
    if (open.length && (stuck.length || !reminded)) {
      setReminded(true);
      const field = form.current?.querySelector<HTMLElement>(`[data-question="${(stuck[0] ?? open[0]).id}"]`);
      field?.scrollIntoView({ block: "center" });
      field?.querySelector<HTMLElement>("input, textarea")?.focus({ preventScroll: true });
      return;
    }
    if (last) return void finish(checkedResponses(survey, responses));
    setReminded(false);
    setAt(at + 1);
  }

  const next = [words.next, words.submit, words.anyway];
  const seen = ({ head, items }: { head: Item | null; items: Item[] }, now = true) => (
    <>
      {head && (head.text || head.help) && <Heading head={head} />}
      {items.map((item) => item.passage ? <p key={item.id} className="q-passage">{item.text}</p> : (
        <Asked key={item.id} item={item} number={questions.indexOf(item) + 1} words={words} missing={(question) => (reminded && now ? why(question) : "")}
          of={({ id }) => ({ value: responses[id], onChange: (value) => set(id, value), own: String(responses[otherOf(id)] ?? ""), onOwn: (text) => set(otherOf(id), text || undefined) })} />
      ))}
    </>
  );
  return (
    <form ref={form} className="q-sheet" noValidate lang={spoken} dir={directionOf(spoken)} onSubmit={(event) => { event.preventDefault(); if (!saving) go(); }}>
      <p className="q-step">{[step, many && `${at + 1} / ${pages.length}`].filter(Boolean).join(" · ")}</p>
      {top === 0 ? (
        <header className="q-head">
          <h2 ref={heading} tabIndex={-1} id="questionnaire-title">{survey.title}</h2>
          {survey.instructions && <p>{survey.instructions}</p>}
        </header>
      ) : <h2 ref={heading} tabIndex={-1} className="q-title" id="questionnaire-title">{survey.title}</h2>}
      {pages.slice(top, at).map((one, i) => <fieldset key={top + i} className="q-part" disabled>{seen(one, false)}</fieldset>)}
      {page && (top < at ? <div key={at} ref={below} className="q-part" tabIndex={-1}>{seen(page)}</div> : seen(page))}
      <footer className="q-foot">
        <button type="button" className="q-button q-button--plain" disabled={saving} onClick={() => void finish(null)}>{words.skip}</button>
        <p className="q-wrong" role="status">{error}</p>
        {many && <button type="button" className="q-button" disabled={saving || at === 0 || Boolean(page?.head?.before)} onClick={() => { setReminded(false); setAt(at - 1); }}>{words.back}</button>}
        <button type="submit" className="q-button q-button--primary" disabled={saving}>
          <Stable all={next} shown={reminded && open.length && !stuck.length ? words.anyway : last ? words.submit : words.next} />
        </button>
      </footer>
    </form>
  );
}
