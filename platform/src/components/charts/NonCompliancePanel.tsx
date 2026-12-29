import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { NumberInput } from "@/components/ui/input";
import { ActionError } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { ScrollTable } from "@/components/charts/PowerCurve";
import { announce } from "@/lib/announce";
import { sameNumber } from "@/lib/numberText";
import { plainErrorMessage } from "@/lib/uiText";
import {
  plannerApi,
  type NonComplianceEstimator,
  type NonComplianceInputs,
  type NonComplianceMechanism,
  type NonComplianceResult,
} from "@/lib/plannerApi";

/* What breaking an assigned condition does to a study with separate groups:
 * the bias of three analyses against the true effect of using AI, and the
 * sample each needs. Everything is simulated from rates the researcher enters;
 * nothing is read from study data. No check is perfect, so the rates at which
 * checks miss AI use or mark non-users are part of the input. */

/** Matches the server's search limit for the required sample size. */
const REQUIRED_N_LIMIT = 2000;

type Key = "effect_d" | "n_per_arm" | "control_violation" | "treatment_nonuse" | "sensitivity" | "specificity";
interface Draft extends Record<Key, number | null> {
  mechanism: NonComplianceMechanism;
}

interface Spec {
  label: string;
  min: number;
  max: number;
  percent?: boolean;
  integer?: boolean;
  unit?: string;
  hint?: string;
}
const SPECS: Record<Key, Spec> = {
  effect_d: { label: "Effect of using AI", min: -10, max: 10, unit: "SD", hint: "In standard deviations." },
  n_per_arm: { label: "Participants per condition", min: 4, max: 1000, integer: true, hint: "Starts at your protocol’s number." },
  control_violation: { label: "Controls who use AI", min: 0, max: 50, percent: true, hint: "Assigned no AI, but use it." },
  treatment_nonuse: { label: "AI-condition non-users", min: 0, max: 100, percent: true, hint: "Assigned AI, but don’t use it." },
  sensitivity: { label: "Sensitivity", min: 0, max: 100, percent: true, hint: "AI users the checks mark." },
  specificity: { label: "Specificity", min: 0, max: 100, percent: true, hint: "Others the checks leave unmarked." },
};

/* The check rates have no default: any starting value would read as a claim
 * about how well AI use is caught. */
const start = (perCondition: number): Draft => ({
  effect_d: 0.5,
  n_per_arm: perCondition,
  control_violation: 0.2,
  treatment_nonuse: 0.1,
  mechanism: "random",
  sensitivity: null,
  specificity: null,
});
const MECHANISMS = [
  { value: "random", label: "Anyone, at random" },
  { value: "skill-linked", label: "By skill", hint: "The weakest controls use AI; the strongest in the AI condition skip it." },
];
const ESTIMATORS: { id: NonComplianceEstimator; label: string; note: string }[] = [
  { id: "itt", label: "As assigned", note: "Compare the conditions as assigned." },
  {
    id: "exclude-detected",
    label: "Without marked controls",
    note: "Leave out controls a check marked as using AI, then compare.",
  },
  {
    id: "as-detected",
    label: "By check result",
    note: "Compare everyone a check marked as using AI with everyone else.",
  },
];
const NOT_COMPUTED = "Not computable";
const pct = (n: number | null, digits = 1) =>
  n === null ? NOT_COMPUTED : `${(n * 100).toLocaleString(undefined, { maximumFractionDigits: digits })}%`;
const bias = (n: number | null) =>
  n === null ? NOT_COMPUTED : n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function problemOf(key: Key, value: number | null): string | null {
  const s = SPECS[key];
  const ask = `Enter ${s.percent ? "a percentage" : s.integer ? "a whole number" : "a number"} from ${s.min.toLocaleString()} to ${s.max.toLocaleString()}.`;
  if (value === null) return ask;
  const shown = s.percent ? value * 100 : value;
  if ((s.integer && !Number.isInteger(shown)) || shown < s.min - 1e-9 || shown > s.max + 1e-9) return ask;
  return null;
}

const KEYS = Object.keys(SPECS) as Key[];

export function NonCompliancePanel({ studyId, plannedPerCondition }: { studyId: string; plannedPerCondition: number }) {
  const [draft, setDraft] = useState<Draft>(() => start(plannedPerCondition));
  const [ran, setRan] = useState<{ draft: Draft; result: NonComplianceResult } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showErrors, setShowErrors] = useState(false);
  const [touched, setTouched] = useState<ReadonlySet<Key>>(new Set());
  const uid = useId();
  const resultRef = useRef<HTMLHeadingElement>(null);
  const [finished, setFinished] = useState(0);

  /* Each run is said once: focus moves to the table's heading when it is out
   * of view, else the new table is announced. */
  useEffect(() => {
    const heading = resultRef.current;
    if (!finished || !heading) return;
    const frame = (heading.closest('[role="region"]') ?? document.documentElement).getBoundingClientRect();
    const box = heading.getBoundingClientRect();
    if (box.top >= frame.top && box.bottom <= Math.min(frame.bottom, window.innerHeight)) announce("Simulation finished. The table is updated.");
    else heading.focus();
  }, [finished]);

  const problems = KEYS.filter((k) => problemOf(k, draft[k]));
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const changed = ran && (ran.draft.mechanism !== draft.mechanism || KEYS.some((k) => !sameNumber(ran.draft[k], draft[k])));

  const run = async () => {
    if (busy) return;
    if (problems.length) {
      setShowErrors(true);
      document.getElementById(`${uid}-${problems[0]}`)?.focus();
      return;
    }
    const sent = draft;
    setBusy(true);
    setError(null);
    try {
      const result = await plannerApi.noncompliance(studyId, sent as NonComplianceInputs);
      setRan({ draft: sent, result });
      setShowErrors(false);
      setFinished((n) => n + 1);
    } catch (e) {
      setError(plainErrorMessage(e, "The simulation couldn’t be run. Try again."));
    } finally {
      setBusy(false);
    }
  };

  const number = (key: Key) => {
    const s = SPECS[key];
    const problem = problemOf(key, draft[key]);
    return (
      <Field
        key={key}
        id={`${uid}-${key}`}
        label={s.label}
        hint={s.hint}
        required
        error={problem && (showErrors || touched.has(key)) ? problem : undefined}
      >
        <NumberInput
          quantity
          value={draft[key]}
          onValueChange={(v) => set(key, v)}
          onBlur={() => setTouched((t) => (t.has(key) ? t : new Set(t).add(key)))}
          min={s.min}
          max={s.max}
          step={s.percent ? 1 : s.integer ? 1 : 0.1}
          integer={s.integer}
          scale={s.percent ? 100 : 1}
          unit={s.percent ? "%" : s.unit}
        />
      </Field>
    );
  };

  const skipped = ran ? ESTIMATORS.filter((e) => ran.result.estimators[e.id].refused > 0) : [];

  return (
    <div className="flex flex-col gap-8">
      <p className="max-w-reading type-body text-text-muted">
        How far each analysis moves from the true effect when people don’t follow their condition. It is simulated from
        the rates you enter, not from your study’s data.
      </p>
      <form
        noValidate
        className="@container flex flex-col gap-6"
        onSubmit={(e) => {
          e.preventDefault();
          void run();
        }}
      >
        <div className="grid grid-cols-1 items-start gap-x-6 gap-y-8 @min-[40rem]:grid-cols-3">
          <Group title="Study">
            {number("effect_d")}
            {number("n_per_arm")}
          </Group>
          <Group title="Non-compliance">
            {number("control_violation")}
            {number("treatment_nonuse")}
            <Field label="Who they are">
              <Select
                value={draft.mechanism}
                options={MECHANISMS}
                onValueChange={(v) => set("mechanism", v as NonComplianceMechanism)}
              />
            </Field>
          </Group>
          <Group title="How well checks catch AI use">
            {number("sensitivity")}
            {number("specificity")}
          </Group>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-3">
          <ActionError className="sm:text-right">{error}</ActionError>
          {changed && !error && <p className="type-note text-text-muted">The table doesn’t include your changes yet.</p>}
          <Button type="submit" busy={busy}>
            Run simulation
          </Button>
        </div>
      </form>
      {ran && (
        <section aria-labelledby={`${uid}-result`} className="flex flex-col gap-3">
          <h4 id={`${uid}-result`} ref={resultRef} tabIndex={-1} className="type-subhead text-text outline-none">
            Simulated estimates by analysis
          </h4>
          <ScrollTable label="Simulated estimates by analysis">
            <THead>
              <TR>
                <TH scope="col">Analysis</TH>
                <TH scope="col" className="whitespace-nowrap text-right">Bias (SD)</TH>
                <TH scope="col" className="whitespace-nowrap text-right">Coverage</TH>
                <TH scope="col" className="whitespace-nowrap text-right">Finds a difference</TH>
                <TH scope="col" className="whitespace-nowrap text-right">Needed per condition</TH>
              </TR>
            </THead>
            <TBody>
              {ESTIMATORS.map((e) => {
                const m = ran.result.estimators[e.id];
                const needed =
                  e.id === "as-detected"
                    ? "Not estimated"
                    : (ran.result.requiredN[e.id]?.toLocaleString() ?? `More than ${REQUIRED_N_LIMIT.toLocaleString()}`);
                return (
                  <TR key={e.id}>
                    <TH scope="row" className="min-w-48 align-top">
                      <span className="block type-body text-text">{e.label}</span>
                      <span className="block type-caption font-normal text-text-muted">{e.note}</span>
                    </TH>
                    <TD className="tabular text-right align-top">{bias(m.bias)}</TD>
                    <TD className="tabular text-right align-top">{pct(m.coverage)}</TD>
                    <TD className="tabular text-right align-top">{pct(m.power)}</TD>
                    <TD className="tabular text-right align-top">{needed}</TD>
                  </TR>
                );
              })}
            </TBody>
          </ScrollTable>
          <ul className="flex list-disc flex-col gap-1 pl-5 type-note text-text-muted">
            <li>Bias is the average estimate minus the true effect. Coverage is how often the 95% interval holds the true effect.</li>
            <li>
              Finds a difference is the share of simulated studies whose test finds one at a 5% significance level. For a
              biased analysis this is not the power to find the true effect.
            </li>
            <li>Needed per condition is the smallest number at which an analysis finds a difference in 80% of simulated studies.</li>
            {skipped.map((e) => (
              <li key={e.id}>
                {e.label}: {ran.result.estimators[e.id].refused.toLocaleString()} simulated studies couldn’t be compared
                because a group had fewer than two people.
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="form-section">
      <legend className="mb-3 type-subhead text-text">{title}</legend>
      {children}
    </fieldset>
  );
}
