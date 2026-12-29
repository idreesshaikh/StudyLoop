import { useCallback, useEffect, useId, useRef, useState, type ReactNode, type Ref } from "react";
import { Link } from "react-router-dom";
import { Surface } from "@/components/shell/Surface";
import { EmptyState } from "@/components/shell/EmptyState";
import { NoProtocol } from "@/components/shell/NoProtocol";
import { PageHeader } from "@/components/shell/PageHeader";
import { GUIDE } from "@/lib/guide";
import {
  answerLabel,
  conditionLabel,
  isMissingProtocolError,
  plainErrorMessage,
} from "@/lib/uiText";
import { ApiError } from "@/lib/http";
import { cn } from "@/lib/cn";
import { announce } from "@/lib/announce";
import { timeLabel, whenLabel } from "@/lib/dates";
import { ActionError, Loading, Notice } from "@/components/ui/notice";
import { Button } from "@/components/ui/button";
import { NumberInput } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Field } from "@/components/ui/field";
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { fieldId as protocolField } from "@/lib/manualProtocol";
import { editProtocol } from "@/lib/studyTabs";
import { AiAccessWarnings } from "@/components/charts/AiAccessWarnings";
import { NonCompliancePanel } from "@/components/charts/NonCompliancePanel";
import { PowerCurve, ScrollTable } from "@/components/charts/PowerCurve";
import { plannerApi, type AiAccessWarning, type Lineage, type PlanResult, type PlannerProtocol, type RelationPlan, type TypedMeasure } from "@/lib/plannerApi";
import {
  DISTRIBUTION_LABELS,
  SPECS,
  TEST_LABELS,
  assumptionSentence,
  balancedRecruits,
  changeSentence,
  distributionsFor,
  draftFor,
  comparisonsOf,
  draftOf,
  effectUnit,
  expectedOf,
  falsePositiveReason,
  fieldProblem,
  formatValue,
  inputsFrom,
  measureName,
  percentText,
  plainField,
  plainValue,
  halfShareInterval,
  inSentence,
  levelOf,
  plannedPowerOf,
  preferredDistribution,
  sameDraft,
  testOf,
  testsFor,
  typedMeasures,
  blankFor,
  type Draft,
  type Expected,
  type NumericKey,
} from "./powerPlan";

/* Plan: how many participants to recruit. The answer leads; the assumptions it
 * rests on sit beside it on a wide window and below it on a narrow one, and
 * the evidence (power curve, caveats) follows. The form keeps what was typed
 * across section switches and background refreshes. */

type LoadState =
  | { state: "loading" }
  | { state: "missing" }
  | { state: "failed"; error: string }
  | { state: "ready"; at: Date };

export function PowerPanel({
  studyId,
  active = true,
  hasProtocol,
}: {
  studyId: string;
  active?: boolean;
  hasProtocol: boolean;
}) {
  const uid = useId();
  const fieldId = (key: string) => `${uid}-${key}`;
  const answerId = `${uid}-answer`;

  const [load, setLoad] = useState<LoadState>({ state: "loading" });
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [protocol, setProtocol] = useState<PlannerProtocol | null>(null);
  /** The newest plan of each measure, newest first. */
  const [plans, setPlans] = useState<PlanResult[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [warnings, setWarnings] = useState<AiAccessWarning[]>([]);
  const [pilotSessions, setPilotSessions] = useState(0);
  const [cycle, setCycle] = useState(1);
  const [relations, setRelations] = useState<RelationPlan | null>(null);
  const [busy, setBusy] = useState<null | "plan" | "pilot">(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [touched, setTouched] = useState<ReadonlySet<string>>(new Set());
  const [moreOpen, setMoreOpen] = useState(false);
  /** The field More opens at: its first, or the one to correct. */
  const moreField = useRef("");
  const [pendingFocus, setPendingFocus] = useState<string | null>(null);
  const [calculated, setCalculated] = useState(0);

  const requests = useRef(0);
  /** Counts saved calculations, so a read that started before one can't undo it. */
  const saves = useRef(0);
  const mounted = useRef(true);
  const loaded = useRef(false);
  /** The draft that matches what the server last sent: anything else is the researcher's. */
  const baseline = useRef<Draft | null>(null);
  const draftNow = useRef<Draft | null>(null);
  draftNow.current = draft;
  /** The effect and SD typed for each measure and distribution. */
  const numbers = useRef(new Map<string, Expected>());
  const answerRef = useRef<HTMLHeadingElement>(null);

  const reload = useCallback(async () => {
    const version = ++requests.current;
    const savesBefore = saves.current;
    if (!loaded.current) setLoad({ state: "loading" });
    try {
      const doc = await plannerApi.load(studyId);
      if (version !== requests.current) return;
      const superseded = saves.current !== savesBefore;
      const counted = doc.countedAnswers ?? {};
      doc.protocol.measures = doc.protocol.measures?.map((m) => (typeof m === "object" ? { ...m, counted: counted[m.id] } : m));
      setProtocol(doc.protocol);
      setWarnings(doc.aiAccessWarnings ?? []);
      setPilotSessions(Object.values(doc.decisions ?? {}).filter((d) => d.pilot).length);
      setCycle(doc.cycle ?? 1);
      setRelations(doc.relations ?? null);
      if (!superseded) setPlans(doc.plans);
      const next = superseded && baseline.current ? baseline.current : draftFor(doc.protocol, doc.plans[0] ?? null);
      const current = draftNow.current;
      const measures = typedMeasures(doc.protocol);
      const edited =
        current &&
        baseline.current &&
        !sameDraft(current, baseline.current) &&
        current.design === next.design &&
        (!current.measure_id || measures.some((m) => m.id === current.measure_id));
      if (!edited) setDraft(next);
      baseline.current = next;
      loaded.current = true;
      setLoad({ state: "ready", at: new Date() });
      setRefreshError(null);
    } catch (e) {
      if (version !== requests.current) return;
      if (isMissingProtocolError(e) || (e instanceof ApiError && e.status === 409)) {
        loaded.current = false;
        setLoad({ state: "missing" });
        return;
      }
      const message = plainErrorMessage(e, "Try again.");
      if (loaded.current) setRefreshError(message);
      else setLoad({ state: "failed", error: message });
    }
  }, [studyId]);

  /* First opening loads; coming back refreshes quietly; hidden never polls. */
  useEffect(() => {
    if (active && hasProtocol) void reload();
  }, [active, hasProtocol, reload]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      requests.current++;
    };
  }, []);

  useEffect(() => {
    if (!pendingFocus) return;
    document.getElementById(pendingFocus)?.focus();
    setPendingFocus(null);
  }, [pendingFocus]);

  const planOf = (measureId: string | null | undefined) => plans.find((p) => (p.measureId ?? null) === (measureId ?? null));
  const result = planOf(draft?.measure_id);

  /* A new answer is said once: by moving focus to it when it is out of view
   * (a phone, or a scrolled window), else by announcing it beside the form. */
  useEffect(() => {
    if (!calculated || !result) return;
    const heading = answerRef.current;
    if (!heading) return;
    const frame = (heading.closest('[role="region"]') ?? document.documentElement).getBoundingClientRect();
    const box = heading.getBoundingClientRect();
    if (box.top >= frame.top && box.bottom <= Math.min(frame.bottom, window.innerHeight)) announce(`Plan saved. ${heading.textContent ?? ""}.`);
    else heading.focus();
    /* Once per calculation, not when a refresh replaces the result. */
  }, [calculated]);

  if (!hasProtocol || load.state === "missing")
    return (
      <NoProtocol page="Plan" line="Apply a protocol to work out how many participants you need." />
    );

  const measures = typedMeasures(protocol);
  const measure = measures.find((m) => m.id === draft?.measure_id);
  const tests = protocol ? testsFor(protocol, measure) : [];
  const count = protocol?.conditions.length ?? 0;
  const estimates = count > 1 && tests.length > 0;
  const paired = protocol?.participants.design === "within-subjects";
  const comparesGroups = protocol?.participants.design === "between-subjects" && protocol.conditions.length > 1;
  const distributions = draft ? distributionsFor(draft.test, measure) : [];
  const unit = draft ? effectUnit(measure, draft.distribution) : undefined;
  const simulation = draft?.test === "wilcoxon" || draft?.test === "mann-whitney";
  const shares = draft?.distribution === "binary";
  const hasCovariate = Boolean(protocol?.covariate);

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => (d ? { ...d, [key]: value } : d));
  const touch = (key: string) => setTouched((t) => (t.has(key) ? t : new Set(t).add(key)));

  /* Which numbers this design asks for: the essentials, then the rarely changed. */
  const essential: NumericKey[] = [...(shares ? (["share_a", "share_b"] as const) : (["effect", "sd"] as const)), "target_power", "dropout"];
  const rare: NumericKey[] = [
    "alpha",
    ...(draft?.test === "two-sample-t" && hasCovariate ? (["covariate_correlation"] as const) : []),
    ...(paired && !shares && count === 2 ? (["period_effect", "order_effect"] as const) : []),
    ...(simulation ? (["simulations", "seed"] as const) : []),
    ...(draft?.distribution === "ordinal" ? (["ordinal_levels"] as const) : []),
  ];
  const crossProblem = (key: NumericKey): string | null => {
    if (!draft || !draft.test.endsWith("-t")) return null;
    if (key === "period_effect" && draft.period_effect) return "The t-test assumes no period effect. Set this to 0.";
    if (key === "order_effect" && draft.order_effect) return "The t-test assumes no order effect. Set this to 0.";
    return null;
  };
  const sameShares = shares && draft.share_a !== null && draft.share_a === draft.share_b;
  const problemOf = (key: NumericKey) =>
    draft ? (fieldProblem(key, draft[key]) ?? crossProblem(key) ?? (key === "share_b" && sameShares ? "Enter another share." : null)) : null;
  const distributionProblem =
    draft && !distributions.includes(draft.distribution)
      ? "No distribution fits this measure and test. Change the analysis in the protocol."
      : null;
  const problems = [
    ...essential.filter((k) => problemOf(k)).map((k) => ({ id: fieldId(k), more: false })),
    ...(distributionProblem ? [{ id: fieldId("distribution"), more: true }] : []),
    ...rare.filter((k) => problemOf(k)).map((k) => ({ id: fieldId(k), more: true })),
  ];

  const openMore = (field: string) => {
    moreField.current = field;
    setMoreOpen(true);
  };
  const calculate = async (pilot: boolean) => {
    if (!draft || busy) return;
    // The pilot sessions are asked for the SD, so it may still be empty.
    const unknownSd = pilot && draft.sd === null;
    const inputs = inputsFrom(unknownSd ? { ...draft, sd: 1 } : draft);
    const open = unknownSd ? problems.filter((p) => p.id !== fieldId("sd")) : problems;
    if (open.length || !inputs) {
      setShowErrors(true);
      const [first] = open;
      if (first?.more) openMore(first.id);
      else setPendingFocus(first?.id ?? null);
      return;
    }
    setBusy(pilot ? "pilot" : "plan");
    setActionError(null);
    try {
      const doc = await (pilot ? plannerApi.pilot(studyId, unknownSd ? { ...inputs, sd: undefined } : inputs) : plannerApi.calculate(studyId, inputs));
      if (!mounted.current) return;
      saves.current++;
      setPlans((all) => [doc, ...all.filter((p) => (p.measureId ?? null) !== (doc.measureId ?? null))]);
      if (pilot) setDraft((d) => (d ? { ...d, sd: doc.inputs.sd } : d));
      baseline.current = draftOf(doc);
      setShowErrors(false);
      setCalculated((n) => n + 1);
    } catch (e) {
      if (mounted.current)
        setActionError(
          plainErrorMessage(
            e,
            pilot ? "The pilot sessions couldn’t be used. Try again." : "The plan couldn’t be calculated. Try again.",
          ),
        );
    } finally {
      if (mounted.current) setBusy(null);
    }
  };

  const numberField = (key: NumericKey, label: string, hint?: string, className?: string) => {
    if (!draft) return null;
    const spec = SPECS[key];
    const problem = problemOf(key);
    const shown = problem && (showErrors || touched.has(key) || crossProblem(key));
    const ownUnit = key === "effect" || key === "sd" || key === "period_effect" || key === "order_effect" ? unit : undefined;
    return (
      <Field key={key} id={fieldId(key)} label={label} hint={hint} error={shown ? problem : undefined} required className={className}>
        <NumberInput
          quantity
          value={draft[key]}
          onValueChange={(value) => set(key, value)}
          onBlur={() => touch(key)}
          min={spec.min}
          max={spec.max}
          step={spec.step ?? (ownUnit === "min" || ownUnit === "ms" ? 1 : 0.1)}
          integer={spec.integer}
          scale={spec.percent ? 100 : 1}
          unit={spec.percent ? "%" : ownUnit}
        />
      </Field>
    );
  };

  const scaleHint = (raw: string, ordinal: string) =>
    draft?.distribution === "log-normal" ? "On the log scale." : draft?.distribution === "ordinal" ? ordinal : raw;
  /** Another measure or scale has numbers of its own: those typed or saved for it before, or none yet. */
  const change = (measureId: string | null, test: string, options: string[]) =>
    setDraft((d) => {
      if (!d || !protocol) return d;
      numbers.current.set(`${d.measure_id} ${d.distribution}`, expectedOf(d));
      setTouched(new Set());
      const plan = planOf(measureId);
      const next =
        plan && measureId !== d.measure_id
          ? draftFor(protocol, plan)
          : {
              ...d,
              measure_id: measureId,
              test,
              distribution: options.includes(d.distribution) ? d.distribution : preferredDistribution(options, measures.find((m) => m.id === measureId)),
            };
      const saved = plan?.inputs.distribution === next.distribution ? expectedOf(draftOf(plan)) : null;
      return { ...next, interaction: next.interaction && next.distribution !== "binary", ...(numbers.current.get(`${measureId} ${next.distribution}`) ?? saved ?? blankFor(next.distribution)) };
    });

  return (
    <Surface label="Plan">
      {/* The answer below is what the page is for; the tab already says "Plan". */}
      <h2 className="sr-only">Plan participant recruitment</h2>

      {refreshError && load.state === "ready" && (
        <Notice kind="problem" onRetry={() => void reload()}>
          Couldn’t refresh the plan. Showing what was loaded at {timeLabel(load.at)}. {refreshError}
        </Notice>
      )}

      {load.state === "loading" && (
        <Loading>Loading the plan…</Loading>
      )}

      {load.state === "failed" && (
        <Notice kind="problem" onRetry={() => void reload()}>
          The plan couldn’t be loaded. {load.error}
        </Notice>
      )}

      {load.state === "ready" && protocol && draft && (
        <>
          {!estimates && protocol.conditions.length > 1 && <DesignLine protocol={protocol} />}
          {!estimates && <AiAccessWarnings warnings={warnings} />}
          {protocol.conditions.length === 1 ? (
            relations ? <Relations planned={protocol.participants.planned} relations={relations} /> : <OneCondition planned={protocol.participants.planned} />
          ) : !tests.length ? (
            <Notice
              kind="note"
              action={
                <Button variant="secondary" size="sm" asChild>
                  <Link to={editProtocol(protocolField.measures)}>Change the measures</Link>
                </Button>
              }
            >
              The planner can’t estimate a sample size for this analysis plan. It covers measures compared with a rank
              test, questions with two answers and, for two conditions, the t-test.
            </Notice>
          ) : (
            <div className="@container">
              <div className="grid gap-x-5 gap-y-section @min-[52rem]:grid-cols-[minmax(0,1fr)_22rem]">
                {/* The answer spans both cards: the curve shows it, the assumptions make it. */}
                <section aria-labelledby={answerId} className="flex flex-col gap-1 @min-[52rem]:col-span-2">
                  {result ? (
                    <Answer
                      result={result}
                      protocolPlans={protocol.participants.planned}
                      draft={draft}
                      headingId={answerId}
                      headingRef={answerRef}
                      measure={measures.length > 1 ? measure : undefined}
                      others={plans.flatMap((p) => {
                        const other = p !== result && measures.find((m) => m.id === p.measureId);
                        return other && p.required ? `${measureName(other)} needs ${p.required.recruitTotal}.` : [];
                      })}
                      cycle={cycle}
                      unitNow={unit}
                      unitThen={effectUnit(measure, result.inputs.distribution)}
                    />
                  ) : (
                    <>
                      <PageHeader
                        level={3}
                        id={answerId}
                        headingRef={answerRef}
                        title={`No plan yet${measure && measures.length > 1 ? ` for ${inSentence(measureName(measure))}` : ""}`}
                      />
                      <p className="min-h-[2lh] type-body text-text-muted">
                        Your protocol plans to recruit {protocol.participants.planned.toLocaleString()} participants.
                      </p>
                    </>
                  )}
                  {/* Before the curve: how AI use is allowed and checked decides what the comparison means. */}
                  {warnings.length > 0 && <div className="mt-2"><AiAccessWarnings warnings={warnings} /></div>}
                </section>

                {/* The curve's place is there before the curve, so calculating leaves the form where it is. */}
                <div className={cn("sheet min-w-0 flex-col p-5 @min-[52rem]:flex", result ? "flex" : "hidden")}>
                  {result ? <PowerCurve result={result} /> : (
                    <EmptyState
                      className="flex-1 justify-center"
                      line="Enter the smallest difference that would matter and how much people vary, then calculate. How many participants to recruit appears here."
                    />
                  )}
                </div>

                <form
                  noValidate
                  aria-label="Assumptions"
                  className="@container sheet flex flex-col gap-5 p-5"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void calculate(false);
                  }}
                >
                  <div className="flex items-center justify-between gap-4">
                    <h3 className="type-subhead text-text">Assumptions</h3>
                    <Button type="button" variant="secondary" size="sm" onClick={() => openMore(fieldId(shares ? "alpha" : "distribution"))}>More…</Button>
                  </div>
                  {measures.length > 0 && (
                    <Field id={fieldId("measure")} label="Measure">
                      <Select
                        value={draft.measure_id ?? ""}
                        options={measures.map((m) => ({ value: m.id, label: measureName(m) }))}
                        onValueChange={(id) => {
                          const m = measures.find((v) => v.id === id);
                          const test = testsFor(protocol, m)[0] ?? "";
                          change(id, test, distributionsFor(test, m));
                        }}
                      />
                    </Field>
                  )}
                  {protocol.factors && !shares && (
                    <Field id={fieldId("question")} label="What to show">
                      <Select
                        value={draft.interaction ? "interaction" : "factor"}
                        options={[
                          { value: "factor", label: protocol.participants.secondFactor ? answerLabel("first", protocol.factors, true) : "The difference one factor makes" },
                          { value: "interaction", label: answerLabel("interaction", protocol.factors, Boolean(protocol.participants.secondFactor)) },
                        ]}
                        onValueChange={(value) => set("interaction", value === "interaction")}
                      />
                    </Field>
                  )}
                  <div className="grid grid-cols-1 items-start gap-4 @min-[17rem]:grid-cols-2 @min-[36rem]:grid-cols-4">
                    {shares ? (["share_a", "share_b"] as const).map((key, i) =>
                      numberField(key, count > 2 ? ["One condition", "Another condition"][i] : conditionLabel(protocol.conditions[i]), `Share of “${measure?.counted}”.`)) : (
                      <>
                        {numberField("effect", "Effect to detect", scaleHint(draft.interaction ? (protocol.participants.secondFactor ? "How much more one group changes." : "How much the other’s effect changes.") : count > 2 && !protocol.factors ? "Between any two of them." : "Smallest that matters.", "In SD units."))}
                        {numberField("sd", paired ? "SD of differences" : "Standard deviation", scaleHint(paired ? "How much that varies by person." : "From a pilot or a paper.", "Keep at 1."))}
                      </>
                    )}
                    {numberField("target_power", "Target power")}
                    {numberField("dropout", "Expected dropout")}
                  </div>
                  <div className="mt-auto flex flex-col gap-2">
                    {/* One line kept free, so a message never moves the page. */}
                    <div className="min-h-[1lh] type-note"><ActionError>{actionError}</ActionError></div>
                    <Button type="submit" busy={busy === "plan"} aria-disabled={busy === "pilot" || undefined}>
                      Calculate and save plan
                    </Button>
                    {pilotSessions >= 2 && !shares && draft.distribution !== "ordinal" && (measure?.fields.length ?? 1) === 1 && (
                      <Button
                        type="button"
                        variant="secondary"
                        busy={busy === "pilot"}
                        aria-disabled={busy === "plan" || undefined}
                        onClick={() => void calculate(true)}
                      >
                        Estimate SD from {pilotSessions} pilot sessions
                      </Button>
                    )}
                  </div>
                </form>

                <Dialog open={moreOpen} onOpenChange={setMoreOpen}>
                  <DialogContent wide initialFocus={{ get current() { return document.getElementById(moreField.current); } }}>
                    <DialogHeader>
                      <DialogTitle>More assumptions</DialogTitle>
                    </DialogHeader>
                    <DialogBody className="@container flex flex-col gap-4">
                      <div className="grid grid-cols-1 items-start gap-4 @min-[26rem]:grid-cols-2">
                        {tests.length > 1 && (
                          <Field id={fieldId("test")} label="Test">
                            <Select
                              value={draft.test}
                              options={tests.map((t) => ({ value: t, label: TEST_LABELS[t] ?? t }))}
                              onValueChange={(t) => change(draft.measure_id ?? null, t, distributionsFor(t, measure))}
                            />
                          </Field>
                        )}
                        {!shares && <Field
                          id={fieldId("distribution")}
                          label="Distribution"
                          hint={
                            distributionProblem
                              ? undefined
                              : measure?.analysisScale === "log"
                                ? "The measure is analysed on the log scale."
                                : draft.test === "wilcoxon"
                                  ? `${TEST_LABELS[testOf({ ...draft, split: Boolean(protocol.participants.secondFactor) })]} can’t assume log-normal here.`
                                  : undefined
                          }
                          error={distributionProblem ?? undefined}
                        >
                          <Select
                            value={distributions.includes(draft.distribution) ? draft.distribution : ""}
                            disabled={!distributions.length}
                            placeholder="None available"
                            options={distributions.map((d) => ({ value: d, label: DISTRIBUTION_LABELS[d] ?? d }))}
                            onValueChange={(v) => change(draft.measure_id ?? null, draft.test, [v])}
                          />
                        </Field>}
                        {numberField("alpha", "Significance level", "Two-sided.")}
                        {rare.includes("covariate_correlation") &&
                          numberField("covariate_correlation", "Covariate correlation", "With the pre-task covariate.")}
                        {rare.includes("period_effect") && numberField("period_effect", "Period effect", "Shift in the second session.")}
                        {rare.includes("order_effect") && numberField("order_effect", "Order effect", "Extra shift for one order.")}
                        {simulation && numberField("simulations", "Simulation runs")}
                        {simulation && numberField("seed", "Seed", "The same seed gives the same result.")}
                        {draft.distribution === "ordinal" && numberField("ordinal_levels", "Scale points", "Points on the rating scale.")}
                      </div>
                      {pilotSessions < 2 && !shares && (
                        <p className="type-note text-text-muted">
                          To estimate the SD from your own data, mark pilot sessions in{" "}
                          <Link className="link" to={{ search: "?tab=run" }}>Run</Link>. Below 8 participants the estimate is rough.
                        </p>
                      )}
                    </DialogBody>
                    <DialogFooter>
                      <Button onClick={() => setMoreOpen(false)}>Done</Button>
                    </DialogFooter>
                  </DialogContent>
                </Dialog>
              </div>
            </div>
          )}

          {(result || comparesGroups || protocol.rerunOf) && (
            <div className="flex flex-wrap gap-2">
              {result && estimates && (
                <Tool title="How this was calculated">
                  <Details result={result} unit={effectUnit(measures.find((m) => m.id === result.measureId), result.inputs.distribution)} />
                </Tool>
              )}
              {comparesGroups && (
                <Tool title="Non-compliance sensitivity" className="dialog--form">
                  <NonCompliancePanel
                    studyId={studyId}
                    plannedPerCondition={Math.max(4, Math.ceil(protocol.participants.planned / protocol.conditions.length))}
                  />
                </Tool>
              )}
              {protocol.rerunOf && (
                <Tool title="Compare with the original study">
                  <LineageTable studyId={studyId} />
                </Tool>
              )}
            </div>
          )}
        </>
      )}
    </Surface>
  );
}

/** What Plan says about a study with one condition, under a heading like any other plan's. */
function Uncompared({ title, planned, children }: { title: string; planned: number; children: ReactNode }) {
  const headingId = useId();
  return (
    <section className="flex flex-col gap-section" aria-labelledby={headingId}>
      <PageHeader
        level={3}
        id={headingId}
        title={title}
        note={<>
          Your protocol plans to recruit {planned.toLocaleString()} participants.
          <Link className="link" to={editProtocol(protocolField.design)}>Change the design</Link>
        </>}
      />
      <div className="flex max-w-reading flex-col gap-2 type-body text-text">{children}</div>
    </section>
  );
}

/** A correlational study: how strong a relation its number of participants can show, and how precisely. */
function Relations({ planned, relations: { tested, weakest, medium, needed, interval } }: { planned: number; relations: RelationPlan }) {
  const said = (value: number) => value.toFixed(2).replace("-", "−");
  return (
    <Uncompared title="Relations between measures" planned={planned}>
      <p>
        {weakest === null
          ? `${planned.toLocaleString()} participants are too few to find a relation reliably.`
          : `With ${planned.toLocaleString()} participants, a relation of ${said(weakest)} or stronger is found four times in five (Spearman’s rho, from 0 for none to 1).`}
        {needed > planned && ` A medium one, ${said(medium)}, takes ${needed.toLocaleString()}.`}
      </p>
      {interval && (
        <p>
          If you find {said(medium)}, its 95% interval is {said(interval[0])} to {said(interval[1])}.
        </p>
      )}
      {tested > 1 && (
        <p className="text-text-muted">
          This is corrected for the {tested} relations your measures make. Each is easier to find with fewer of them.
        </p>
      )}
    </Uncompared>
  );
}

/** A study that compares nothing: how precisely its number of participants describes them. */
function OneCondition({ planned }: { planned: number }) {
  const even = Math.max(2, planned - (planned % 2));
  const range = (people: number) => halfShareInterval(people).map((share) => percentText(share)).join(" to ");
  return (
    <Uncompared title="Nothing to compare" planned={planned}>
      <p>
        This protocol has one condition, so no test is run and no power is needed. The number of participants decides
        how precisely the study describes them.
      </p>
      <p>
        If half of {even} participants finish a task, the 95% interval for that share is {range(even)}. With{" "}
        {(even * 4).toLocaleString()} participants it is {range(even * 4)}.
      </p>
      <p className="text-text-muted">A median has a 95% interval from six participants on.</p>
    </Uncompared>
  );
}

function DesignLine({ protocol }: { protocol: PlannerProtocol }) {
  const names = protocol.conditions.map((c, i) => (
    <span key={i}>
      {i > 0 && (i === protocol.conditions.length - 1 ? (protocol.participants.design === "between-subjects" ? " or " : " and ") : ", ")}
      <bdi>{conditionLabel(c)}</bdi>
    </span>
  ));
  const between = protocol.participants.design === "between-subjects";
  const [first, second] = protocol.factors ?? [];
  const order = protocol.participants.counterbalanced ? "counterbalanced" : "a fixed";
  return (
    <p className="max-w-reading type-body text-text-muted [overflow-wrap:anywhere]">
      Design: {between ? "between-subjects" : protocol.participants.secondFactor ? "two factors" : protocol.factors ? "two factors, within-subjects" : "within-subjects"}.{" "}
      {between ? (
        <>Each participant {protocol.participants.groups ? "belongs to one group" : "works under one condition"}: {names}.</>
      ) : protocol.participants.secondFactor ? (
        <>
          Each participant works with <bdi>{first.join(" and ")}</bdi>, in {order} order, and {protocol.participants.groups ? "belongs to" : "is in"} one
          group: <bdi>{second.join(" or ")}</bdi>.
        </>
      ) : (
        <>
          Each participant works under {protocol.conditions.length === 2 ? "both conditions" : "every condition"}, {names}, in {order} order.
        </>
      )}{" "}
      You plan to recruit {protocol.participants.planned.toLocaleString()} participants.{" "}
      <Link className="link" to={editProtocol(protocolField.design)}>
        Change the design
      </Link>
    </p>
  );
}

function Answer({
  result,
  protocolPlans,
  draft,
  headingId,
  headingRef,
  measure,
  others,
  cycle,
  unitNow,
  unitThen,
}: {
  result: PlanResult;
  /** How many participants the protocol plans to recruit now. */
  protocolPlans: number;
  draft: Draft;
  headingId: string;
  headingRef: Ref<HTMLHeadingElement>;
  /** What the plan is for, when the study has several measures. */
  measure: TypedMeasure | undefined;
  /** What the study's other planned measures need. */
  others: string[];
  /** Participants until the schedule of conditions and tasks repeats. */
  cycle: number;
  unitNow: string | undefined;
  unitThen: string | undefined;
}) {
  const inputs = result.inputs;
  const required = result.required;
  const paired = inputs.design === "within-subjects";
  const changed = changeSentence(inputs, draft, unitNow);
  const planned = plannedPowerOf(result);
  const recruited = planned?.recruited;
  const moved = recruited !== undefined && recruited !== protocolPlans;
  const stale = [
    moved
      ? `Your protocol now plans to recruit ${protocolPlans}, not ${recruited}.`
      : result.stale ? "The protocol changed after this plan was calculated." : null,
    changed,
  ].filter(Boolean).join(" ");
  const falsePositives = falsePositiveReason(result);
  const withheld = Boolean(result.requiredWithheld);
  const enough = Boolean(planned && planned.power >= inputs.target_power);
  const target = percentText(inputs.target_power);
  /* A decimal where rounding would read "80% power, below the 80% target". */
  const plannedPower = planned && percentText(planned.power, !enough && percentText(planned.power) === target ? 1 : 0);
  const balanced = required && balancedRecruits(required.recruitTotal, cycle);
  const evenly = paired ? (inputs.split ? "group and order" : "order") : inputs.counterbalanced ? "group and order" : "group";
  const about = required
    ? [
        !paired && `${required.recruitPerArm} per condition.`,
        inputs.factors
          ? inputs.interaction
            ? `Enough to show whether ${inputs.split ? "one group changes more" : "one factor changes the other’s effect"}.`
            : `Enough to show the difference ${inputs.split ? "the first factor makes, not whether one group changes more" : "one factor makes, not whether it changes the other’s effect"}.`
          : comparisonsOf(inputs) > 1 && `Enough for each of the ${comparisonsOf(inputs)} pairs of conditions.`,
      ].filter(Boolean).join(" ")
    : withheld
      ? `${falsePositives} ${
          inputs.period_effect || inputs.order_effect
            ? "Change those effects under More, or change the design in the protocol."
            : "This can be chance. Use more simulation runs under More."
        }`
      : `Even ${inputs.max_n.toLocaleString()} complete participants stay below ${target} power. Assume a larger effect.`;

  return (
    <>
      <PageHeader
        level={3}
        id={headingId}
        headingRef={headingRef}
        title={
          <span className={stale ? "text-text-muted" : undefined}>
            {required
              ? `Recruit ${required.recruitTotal} participants${measure ? ` for ${inSentence(measureName(measure))}` : ""}`
              : withheld
                ? "No sample size can be reported"
                : `No sample size up to ${inputs.max_n.toLocaleString()} reaches the target`}
          </span>
        }
      />
      {/* An answer that no longer fits the assumptions says so in the place of its explanation, and two lines are kept
        * for either, so neither typing nor calculating moves the form. */}
      <div className="grid type-body">
      {stale && (
        <p className="text-text [grid-area:1/1]">
          <span className="font-medium">Out of date.</span> <span>{stale}</span> Calculate again to update it.
        </p>
      )}
      <div className={cn("flex flex-col gap-1 [grid-area:1/1]", stale && "invisible")}>
      <p className="min-h-[2lh] text-text-muted">
        {about && <span>{about}</span>}{" "}
        {planned && (
          /* Enough is the expected state: only a shortfall is red. */
          <span className={falsePositives || !enough ? "text-critical" : undefined}>
              {recruited === undefined
                ? falsePositives
                  ? `Too many false positives to say whether ${planned.totalN} participants who complete are enough.`
                  : `${planned.totalN} participants who complete give`
                : `Your protocol plans to recruit ${recruited}${falsePositives ? ". Too many false positives to say whether that is enough." : ", which gives"}`}
              {!falsePositives && ` ${plannedPower} power, ${enough ? "meeting" : "below"} the ${target} target.`}
              {falsePositives && !withheld && ` ${falsePositives}`}
          </span>
        )}{" "}
        {planned && recruited !== undefined && !falsePositives && !enough && (
          <span>
            <Link className="link" to={editProtocol(protocolField.planned)}>Change this number</Link> or see{" "}
            <a className="link" href={`${GUIDE}platform/planning/#if-that-is-too-many`} target="_blank" rel="noreferrer">what else helps</a>.
          </span>
        )}{" "}
        {balanced && <span>With {balanced}, every {evenly} has equally many people.</span>}{" "}
        {others.length > 0 && <span>{others.join(" ")}</span>}
      </p>
      {result.pilot && <PilotSummary result={result} unit={unitThen} />}
      </div>
      </div>
    </>
  );
}

function PilotSummary({ result, unit }: { result: PlanResult; unit: string | undefined }) {
  const pilot = result.pilot!;
  const u = unit ? ` ${unit}` : "";
  const before = result.before?.required?.recruitTotal;
  const range = (result.pilotSensitivity ?? []).map((p) => p.required?.recruitTotal ?? null);
  return (
    <div className="flex flex-col gap-1 type-body text-text">
      <p>
        Pilot SD {formatValue(pilot.sd)}
        {u} from {pilot.participants} participants (95% interval {formatValue(pilot.sdCI[0])} to {formatValue(pilot.sdCI[1])}
        {u}).{result.before && ` Before the pilot sessions the plan was ${before ? `to recruit ${before}` : "out of reach"}.`}
      </p>
      {range.length === 2 && (
        <p className="text-text-muted">
          Across that interval you’d recruit {range[0] ?? "more than the range explored"} to{" "}
          {range[1] ?? "more than the range explored"}.
        </p>
      )}
      {!pilot.actionable && (
        <p>
          <span className="font-medium">Too few pilots.</span>{" "}
          <span>With fewer than 8 pilot participants this interval is too wide to rely on.</span>
        </p>
      )}
    </div>
  );
}

function Details({ result, unit }: { result: PlanResult; unit: string | undefined }) {
  const inputs = result.inputs;
  const required = result.required;
  const falsePositives = falsePositiveReason(result);
  const saved = result.createdAt ? whenLabel(result.createdAt) : "";
  const savedText = saved ? `Saved ${saved}. ` : "";
  const test = testOf(inputs);
  const method = `${TEST_LABELS[test] ?? test}, calculated ${
    result.method === "simulation" ? `by simulation (${inputs.simulations.toLocaleString()} runs, seed ${inputs.seed})` : "analytically"
  }.`;
  const notes = [
    required?.ci
      ? `At ${required.totalN} participants the simulation’s 95% interval for power is ${percentText(required.ci[0])} to ${percentText(required.ci[1])}.`
      : null,
    result.nullPower && !falsePositives
      ? `With no real difference, the simulation still finds one in ${percentText(result.nullPower.power, 1)} of runs with ${inputs.planned_n} complete participants (95% interval ${percentText(result.nullPower.ci[0], 1)} to ${percentText(result.nullPower.ci[1], 1)}), against a ${percentText(levelOf(inputs), 1)} significance level.`
      : null,
    // Plans saved before 12-24 carry a slogan the planner no longer writes.
    ...result.warnings.filter((w) => w !== "A plan based on assumptions is a hypothesis, not evidence."),
  ].filter((n): n is string => Boolean(n));
  return (
    <div className="flex flex-col gap-6">
      <div className="flex max-w-reading flex-col gap-3 type-body text-text">
        <p>{assumptionSentence(inputs, unit)}</p>
        {notes.map((n) => <p key={n} className="text-text-muted">{n}</p>)}
        <p className="type-caption text-text-muted">
          {savedText}
          {method}
        </p>
      </div>
      {result.sensitivity.length > 0 && !falsePositives && (
        <div className="flex min-w-0 flex-col gap-2">
          <h4 className="type-label text-text">Smallest effect you could detect with {percentText(inputs.target_power, 1)} power</h4>
            <ScrollTable label="Smallest effect you could detect at each number of participants">
              <THead>
                <TR>
                  <TH scope="col">Complete participants</TH>
                  <TH scope="col" className="text-right">Smallest effect{unit ? ` (${unit})` : ""}</TH>
                </TR>
              </THead>
              <TBody>
                {result.sensitivity.map((s) => (
                  <TR key={s.totalN}>
                    <TH scope="row" className="tabular">
                      {s.totalN}
                    </TH>
                    <TD className="tabular text-right">
                      {s.smallestDetectableEffect === null ? "Not reached" : formatValue(Number(s.smallestDetectableEffect.toPrecision(3)))}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </ScrollTable>
        </div>
      )}
    </div>
  );
}

/* A rarely used part of the plan opens over the page, which stays where it was. */
function Tool({ title, className, children }: { title: string; className?: string; children: ReactNode }) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="secondary">{title}</Button>
      </DialogTrigger>
      <DialogContent wide={!className} className={className}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <DialogBody>{children}</DialogBody>
      </DialogContent>
    </Dialog>
  );
}

function LineageTable({ studyId }: { studyId: string }) {
  const [lineage, setLineage] = useState<Lineage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    setBusy(true);
    setError(null);
    plannerApi
      .lineage(studyId)
      .then(setLineage)
      .catch((e) => setError(plainErrorMessage(e, "The original study couldn’t be loaded. Try again.")))
      .finally(() => setBusy(false));
  }, [studyId]);
  useEffect(load, [load]);
  if (error)
    return (
      <Notice kind="problem" onRetry={load} retrying={busy}>
        {error}
      </Notice>
    );
  if (!lineage)
    return (
      <Loading>Loading the original study…</Loading>
    );
  return (
    <div className="flex flex-col gap-3">
      <p className="type-note text-text-muted">The two designs are kept separately. Their data are never pooled.</p>
      <ScrollTable label="Design of the original study and this study">
        <THead>
          <TR>
            <TH scope="col">Setting</TH>
            <TH scope="col">Original</TH>
            <TH scope="col">This study</TH>
          </TR>
        </THead>
        <TBody>
          {lineage.fields.map((f) => (
            <TR key={f.field}>
              <TH scope="row" className="align-top">
                {plainField(f.field)}
                {f.changed && <span className="block type-caption text-text-muted">Changed</span>}
              </TH>
              <TD className="max-w-64 align-top [overflow-wrap:anywhere]" dir="auto">
                {plainValue(f.original)}
              </TD>
              <TD className="max-w-64 align-top [overflow-wrap:anywhere]" dir="auto">
                {plainValue(f.rerun)}
              </TD>
            </TR>
          ))}
        </TBody>
      </ScrollTable>
    </div>
  );
}
