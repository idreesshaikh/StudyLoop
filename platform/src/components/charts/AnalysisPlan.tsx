import { useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Button } from "@/components/ui/button";
import { StableLabel } from "@/components/ui/stable-label";
import { TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { announce } from "@/lib/announce";
import { cn } from "@/lib/cn";
import { timeLabel } from "@/lib/dates";
import { studyApi, type PlannedTest, type TestResult } from "@/lib/studyApi";
import { measureLabel, plainErrorMessage, upperFirst } from "@/lib/uiText";
import { Scroller } from "./Scroller";

const two = (value: number) => (Number.isFinite(value) ? value.toFixed(2).replace("-", "−") : "∞");
/* Its spaces don't break, so "p =" never ends a line. */
const pValue = (value: string) => (value === "" ? "p undefined" : Number(value) < 0.001 ? "p\u00a0<\u00a00.001" : `p\u00a0=\u00a0${Number(value).toFixed(3)}`);

/** The analysis writes McNemar's test as code does. */
const curly = (text: string) => text.replaceAll("'", "’");

/** How strong an effect is, unless there is none to tell or the finding gives the same number. It says which way it goes, so no sign does. */
function strength({ finding, effect_name: name, effect }: TestResult): string {
  if (!effect || /^(mean difference|difference in shares|ratio)/.test(name) || (name === "rho" && finding)) return "";
  const value = Number(effect.replace("inf", "Infinity"));
  const shown = !finding ? value : name === "odds ratio" ? Math.max(value, 1 / value) : Math.abs(value);
  return `${curly(upperFirst(name))} ${two(shown)}`;
}

/** What one test found. Who it is about stands once, with the first of the tests that share it. */
function Result({ row, named, people }: { row: TestResult; named: boolean; people: boolean }) {
  const { finding, note, order_adjusted_p_value: adjusted } = row;
  const name = named && `${measureLabel(row.measure)}: `.replace("?:", "?");
  if (!row.test) return <p className="text-text-muted">{name}{note}</p>;
  const details = [strength(row), people && row.people, row.p_unadjusted && `${pValue(row.p_unadjusted)} uncorrected`].filter(Boolean).join(", ");
  return (
    <div className="flex flex-col gap-1">
      <p>{name}{finding && `${finding}, `}{pValue(row.p_value)}</p>
      <p className="text-text-muted">{note && `${curly(upperFirst(note))}. `}{details && `${details}.`}{adjusted && ` As a check, adjusted for session order: ${pValue(adjusted)}.`}</p>
    </div>
  );
}

/* How the protocol plans to answer each question and, when asked, what the tests found. The
 * results never come by themselves: watching them while people take part invites stopping early. */
export function AnalysisPlan({ studyId, state, rows, counted, planned }: {
  studyId: string;
  /** Changes with the sessions, the decisions about them and the protocol. */
  state: string;
  rows: PlannedTest[];
  /** Sessions in the analysis, and how many the protocol plans. */
  counted: number;
  planned: number;
}) {
  const [found, setFound] = useState<{ results: TestResult[]; at: Date; state: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const section = useRef<HTMLElement>(null);
  const show = async () => {
    setBusy(true);
    try {
      const results = await studyApi.results(studyId);
      flushSync(() => {
        setFound({ results, at: new Date(), state });
        setProblem("");
      });
      announce("Results shown");
      // The button is above the results, which can lie below the window.
      const first = section.current?.querySelector("tbody td:last-child")?.getBoundingClientRect();
      if (first && first.top > window.innerHeight - 160) section.current?.scrollIntoView({ block: "start" });
    } catch (error) {
      setProblem(`The analysis didn’t run. ${plainErrorMessage(error, "Try again.")}`);
    } finally {
      setBusy(false);
    }
  };
  const outdated = found !== null && found.state !== state;
  /* One line per measure. A question stands once above all of its own, and a test beside them. */
  const lines = rows.flatMap((row) => row.outcomes.map((outcome) => ({ row, outcome })));
  const sameTest = (a: (typeof lines)[number], b: (typeof lines)[number]) => a.row.test === b.row.test && a.row.correction === b.row.correction;
  /** What the tests of a measure found; an outcome under a name of its own goes to the measure that has none. */
  const foundFor = ({ row, outcome }: (typeof lines)[number]) => {
    const ofRow = (other: { rq: string; recipe: string }) => other.rq === row.rq && other.recipe === row.recipe;
    const all = found?.results.filter(ofRow) ?? [];
    const names = rows.filter(ofRow).flatMap(({ outcomes }) => outcomes);
    const rest = names.find((name) => !all.some((result) => result.measure === name)) ?? names[0];
    return all.filter(({ measure }) => (names.includes(measure) ? measure : rest) === outcome);
  };
  return (
    <section ref={section} aria-labelledby="analysis-plan" className="flex flex-col gap-4">
      <header className="flex items-start justify-between gap-6">
        <div className="flex min-w-0 max-w-reading flex-col gap-1">
          <h2 id="analysis-plan" className="type-section text-text">Analysis plan</h2>
          <p className="type-body text-text-muted">
            {rows.length === 0 ? "No analysis plan yet. Add one under Protocol." : problem ? (
              <span role="alert" className="text-critical">{problem}</span>
            ) : outdated ? (
              <span className="text-text"><span className="font-medium">Out of date.</span> The study’s data changed after these results.</span>
            ) : (
              <>
                {counted} of {planned} planned sessions.
                {counted < planned && " Adding participants because of a result makes a false finding more likely."}
              </>
            )}
          </p>
        </div>
        {rows.length > 0 && (
          <Button variant="secondary" disabled={counted === 0} busy={busy} onClick={() => void show()}>
            <StableLabel widest="Update results">{found ? "Update results" : "Show results"}</StableLabel>
          </Button>
        )}
      </header>
      {rows.length > 0 && (
        <div className="sheet px-5 py-2">
          <Scroller label="Analysis plan">
            <table className="w-full table-fixed type-body">
              <THead>
                <TR>{["Measure", "Test", found ? `Result at ${timeLabel(found.at)}` : "Result"].map((name, i) => <TH key={name} scope="col" className={["w-1/4", "w-1/5"][i]}>{name}</TH>)}</TR>
              </THead>
              {[...new Set(rows.map(({ rq }) => rq))].map((rq) => (
                <TBody key={rq} className="border-t border-border">
                  <tr><TH scope="rowgroup" colSpan={3} className="pt-4 font-medium">{rows.find((row) => row.rq === rq)!.question}</TH></tr>
                  {lines.filter(({ row }) => row.rq === rq).map((line, i, all) => {
                    const { row, outcome } = line;
                    const next = all.findIndex((other, k) => k > i && !sameTest(other, line));
                    const results = foundFor(line);
                    return (
                      <TR key={`${row.recipe} ${outcome}`}>
                        <TD className="align-top">{measureLabel(outcome)}{outcome === row.main && <p className="text-text-muted">Main measure</p>}</TD>
                        {(i === 0 || !sameTest(all[i - 1], line)) && <TD className="align-top" rowSpan={(next < 0 ? all.length : next) - i}>{curly(row.test)}{row.correction !== "None" && <p className="text-text-muted">Correction: {row.correction}</p>}</TD>}
                        <TD className="align-top">
                          <div className={cn("flex flex-col gap-3", outdated && "text-text-muted")}>
                            {results.map((result, k) => (
                              <Result key={k} row={result} named={![outcome, results[k - 1]?.measure].includes(result.measure)} people={result.people !== results[k - 1]?.people} />
                            ))}
                          </div>
                        </TD>
                      </TR>
                    );
                  })}
                </TBody>
              ))}
            </table>
            {found?.results.some(({ effect_name: name, finding }) => finding && /rank-biserial|Cliff/.test(name)) && (
              <p className="border-t border-border py-3 type-note text-text-muted">
                Each difference is the typical one between people, so it can be a little off that between the medians in the chart.
              </p>
            )}
          </Scroller>
        </div>
      )}
    </section>
  );
}
