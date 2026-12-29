/* The recruitment plan's form model, kept apart from the screen: what each
 * assumption is called, the unit it is typed in, the range the server takes,
 * and the sentences that describe a result. The server always receives
 * fractions (0.05), never percentages; the form shows percentages. */
import { measureLabel, upperFirst } from "@/lib/uiText";
import { sameNumber } from "@/lib/numberText";
import type { PlanInputs, PlannerProtocol, PlanRequest, PlanResult, TypedMeasure } from "@/lib/plannerApi";

const NUMERIC_KEYS = [
  "effect",
  "sd",
  "target_power",
  "dropout",
  "alpha",
  "covariate_correlation",
  "period_effect",
  "order_effect",
  "simulations",
  "seed",
  "ordinal_levels",
  "share_a",
  "share_b",
] as const;
export type NumericKey = (typeof NUMERIC_KEYS)[number];

/** The form's state: like the request, but a number may be missing while typed. */
export type Draft = Omit<PlanRequest, NumericKey> & { [K in NumericKey]: number | null };

interface FieldSpec {
  /** Inside a sentence: "the target power changed". */
  name: string;
  min: number;
  max: number;
  /** The smallest allowed value is excluded (effect and SD must be above 0). */
  above?: boolean;
  integer?: boolean;
  /** Typed as a percentage, sent as a fraction. */
  percent?: boolean;
  step?: number;
}

export const SPECS: Record<NumericKey, FieldSpec> = {
  effect: { name: "effect to detect", min: 0, max: 100_000_000, above: true },
  sd: { name: "standard deviation", min: 0, max: 100_000_000, above: true },
  target_power: { name: "target power", min: 1, max: 99, percent: true, step: 1 },
  dropout: { name: "expected dropout", min: 0, max: 95, percent: true, step: 1 },
  alpha: { name: "significance level", min: 0.1, max: 50, percent: true, step: 1 },
  covariate_correlation: { name: "covariate correlation", min: -0.95, max: 0.95, step: 0.05 },
  period_effect: { name: "period effect", min: -1000, max: 1000 },
  order_effect: { name: "order effect", min: -1000, max: 1000 },
  simulations: { name: "simulation runs", min: 200, max: 10_000, integer: true, step: 100 },
  seed: { name: "seed", min: 0, max: 4_294_967_295, integer: true },
  ordinal_levels: { name: "rating points", min: 2, max: 11, integer: true },
  share_a: { name: "first share", min: 0, max: 100, percent: true, step: 1 },
  share_b: { name: "second share", min: 0, max: 100, percent: true, step: 1 },
};

export const TEST_LABELS: Record<string, string> = {
  "mann-whitney": "Mann–Whitney U",
  wilcoxon: "Wilcoxon signed-rank",
  "two-sample-t": "Independent t-test / ANCOVA",
  "paired-t": "Paired t-test",
  mcnemar: "McNemar’s exact test",
  fisher: "Fisher’s exact test",
};

export const DISTRIBUTION_LABELS: Record<string, string> = {
  normal: "Normal",
  "log-normal": "Log-normal (completion times)",
  ordinal: "Ordinal (Likert ratings)",
};

/** The measure's name as the rest of the app writes it. */
export function measureName(m: TypedMeasure): string {
  return measureLabel(m.construct);
}

/** The name inside a sentence: "time on task", "NASA-TLX". */
export const inSentence = (name: string) => name.replace(/^\p{Lu}(?=\p{Ll})/u, (c) => c.toLowerCase());

export const typedMeasures = (protocol: PlannerProtocol | null): TypedMeasure[] =>
  protocol?.measures?.filter((m): m is TypedMeasure => typeof m === "object") ?? [];

export function testsFor(protocol: PlannerProtocol, measure?: TypedMeasure): string[] {
  const recipes = measure ? [measure.analysisRecipe] : protocol.analysisPlan.flatMap((p) => p.recipes);
  const paired = protocol.participants.design === "within-subjects";
  if (measure?.counted) return [paired ? "mcnemar" : "fisher"];
  const tests: string[] = [];
  if (recipes.includes("mean-comparison") && protocol.conditions.length === 2) tests.push(paired ? "paired-t" : "two-sample-t");
  if (["typed-measures", "gaze-by-condition", paired ? "paired-nonparametric" : "two-group-nonparametric"].some((id) => recipes.includes(id)))
    tests.push(paired ? "wilcoxon" : "mann-whitney");
  return tests;
}

export function distributionsFor(test: string, measure?: TypedMeasure): string[] {
  const logScale = measure?.analysisScale === "log";
  if (test === "two-sample-t" || test === "paired-t") return logScale ? ["log-normal"] : ["normal"];
  if (test === "mann-whitney") return logScale ? ["log-normal"] : ["normal", "log-normal", "ordinal"];
  if (test === "wilcoxon") return logScale ? [] : ["normal", "ordinal"];
  if (test === "mcnemar" || test === "fisher") return ["binary"];
  return [];
}

export function preferredDistribution(options: string[], measure?: TypedMeasure): string {
  const preferred = measure?.analysisScale === "log" ? "log-normal" : "normal";
  return options.includes(preferred) ? preferred : (options[0] ?? "normal");
}

/** The unit the effect and SD are typed in, as Data shows the measure; the
 * server's `outcome_unit` says the same. Log and latent scales have no unit. */
export function effectUnit(measure: TypedMeasure | undefined, distribution: string): string | undefined {
  if (distribution === "ordinal") return "SD";
  if (distribution === "binary") return "percentage points";
  if (distribution === "log-normal" || !measure?.fields.length) return undefined;
  const [field] = measure.fields;
  if (field === "session.fixationMedianMs") return "ms";
  if (/(Ms|Minutes)$/.test(field)) return "min";
  return /Pct$|^survey_response\./.test(field) ? "points" : undefined;
}

export type Expected = Pick<Draft, "effect" | "sd" | "share_a" | "share_b">;
/** What only the researcher can say is empty; what a distribution doesn't use has a value nobody sees. */
export function blankFor(distribution: string): Expected {
  if (distribution === "binary") return { effect: 1, sd: 1, share_a: null, share_b: null };
  return { effect: null, sd: distribution === "ordinal" ? 1 : null, share_a: 0.5, share_b: 0.5 };
}

export const expectedOf = ({ effect, sd, share_a, share_b }: Draft): Expected => ({ effect, sd, share_a, share_b });

/** A new plan has no effect and no spread: only the researcher can say what would matter. */
const DEFAULT_INPUTS: Draft = {
  design: "between-subjects",
  test: "mann-whitney",
  distribution: "normal",
  ...blankFor("normal"),
  alpha: 0.05,
  target_power: 0.8,
  dropout: 0,
  covariate_correlation: 0,
  period_effect: 0,
  order_effect: 0,
  counterbalanced: true,
  simulations: 1000,
  seed: 20261007,
  ordinal_levels: 7,
};

/** What the form holds of a result: everything but the participants planned,
 * which the protocol decides, and how far the server looked. */
export function draftOf(result: PlanResult): Draft {
  return { ...DEFAULT_INPUTS, ...requestOf(result.inputs), measure_id: result.measureId ?? null };
}

function requestOf(inputs: PlanInputs): PlanRequest {
  const request: PlanRequest & Partial<PlanInputs> = { ...inputs };
  delete request.planned_n;
  delete request.max_n;
  delete request.conditions;
  delete request.factors;
  delete request.split;
  delete request.answers;
  return request;
}

/** The draft a protocol and its saved plan start the form with. */
export function draftFor(protocol: PlannerProtocol, plan: PlanResult | null): Draft {
  const measures = typedMeasures(protocol);
  const first = measures.find((m) => testsFor(protocol, m).length) ?? measures[0];
  const selected = measures.find((m) => m.id === plan?.measureId) ?? first;
  const allowed = testsFor(protocol, selected);
  const prior = plan?.inputs;
  const test = prior && allowed.includes(prior.test) ? prior.test : (allowed[0] ?? "");
  const options = distributionsFor(test, selected);
  const saved = prior && plan?.measureId === selected?.id ? prior.distribution : undefined;
  const distribution = saved && options.includes(saved) ? saved : preferredDistribution(options, selected);
  return {
    ...DEFAULT_INPUTS,
    ...(prior && requestOf(prior)),
    // Numbers stated for one measure, or on another scale, say nothing here.
    ...((plan?.measureId ?? undefined) === selected?.id && prior?.distribution === distribution ? {} : blankFor(distribution)),
    // Whoever compares groups with two versions usually asks whether they differ in it.
    interaction: !!protocol.factors && distribution !== "binary" && (prior?.interaction ?? (protocol.mainAnswer ? protocol.mainAnswer === "interaction" : Boolean(protocol.participants.secondFactor))),
    design: protocol.participants.design,
    counterbalanced: protocol.participants.counterbalanced,
    test,
    measure_id: selected?.id ?? null,
    distribution,
  };
}

export function sameDraft(a: Draft, b: Draft): boolean {
  return (
    (a.measure_id ?? null) === (b.measure_id ?? null) &&
    a.test === b.test &&
    a.distribution === b.distribution &&
    !a.interaction === !b.interaction &&
    NUMERIC_KEYS.every((k) => sameNumber(a[k], b[k]))
  );
}

/** The request for a complete draft; null while a number is missing. */
export function inputsFrom(draft: Draft): PlanRequest | null {
  if (NUMERIC_KEYS.some((k) => draft[k] === null)) return null;
  return draft as PlanRequest;
}

/** The number of participants to recruit instead, so that every order of
 * conditions and tasks is used equally often; null when `recruits` already
 * does, or when that would take over a quarter more people. */
export function balancedRecruits(recruits: number, cycle: number): number | null {
  const balanced = Math.ceil(recruits / cycle) * cycle;
  return balanced > recruits && balanced <= recruits * 1.25 ? balanced : null;
}

const fmt = (n: number, digits = 3) =>
  Number(n.toPrecision(digits)).toLocaleString(undefined, { maximumFractionDigits: 6 });
export const formatValue = (n: number) => fmt(n, 6);
export const percentText = (fraction: number, digits = 0) =>
  `${(fraction * 100).toLocaleString(undefined, { maximumFractionDigits: digits })}%`;
const shown = (k: NumericKey, v: number, unit?: string) =>
  SPECS[k].percent ? percentText(v, 1) : `${formatValue(v)}${(k === "effect" || k === "sd" || k === "period_effect" || k === "order_effect") && unit ? ` ${unit}` : ""}`;

/** What the field asks for when its value can't be used, or null. */
export function fieldProblem(k: NumericKey, value: number | null): string | null {
  const s = SPECS[k];
  const range = `from ${s.min.toLocaleString()} to ${s.max.toLocaleString()}`;
  const ask = s.percent
    ? `Enter a percentage ${range}.`
    : s.integer
      ? `Enter a whole number ${range}.`
      : s.above
        ? value === null ? "Enter a number." : "Must be above 0."
        : `Enter a number ${range}.`;
  if (value === null) return ask;
  const shownValue = s.percent ? value * 100 : value;
  if (s.integer && !Number.isInteger(shownValue)) return ask;
  if (s.above ? shownValue <= s.min : shownValue < s.min - 1e-9) return ask;
  if (shownValue > s.max + 1e-9) return ask;
  return null;
}

/** Why the server's stored plan no longer matches the form, in one sentence. */
export function changeSentence(
  saved: PlanInputs,
  draft: Draft,
  unit: string | undefined,
): string | null {
  const changed: string[] = [];
  if (saved.test !== draft.test) changed.push("test");
  if (saved.distribution !== draft.distribution) changed.push("distribution");
  if (!saved.interaction !== !draft.interaction) changed.push("question");
  const before = { ...DEFAULT_INPUTS, ...saved };
  const numbers = NUMERIC_KEYS.filter((k) => !sameNumber(before[k], draft[k]));
  changed.push(...numbers.map((k) => SPECS[k].name));
  if (!changed.length) return null;
  if (changed.length === 1 && numbers.length === 1) {
    const k = numbers[0];
    const now = draft[k];
    return now === null
      ? `The ${SPECS[k].name} is empty since this plan was calculated.`
      : `The ${SPECS[k].name} changed from ${shown(k, saved[k], unit)} to ${shown(k, now, unit)} since this plan was calculated.`;
  }
  if (changed.length <= 2) return `The ${changed.join(" and the ")} changed since this plan was calculated.`;
  return `${changed.length} assumptions changed since this plan was calculated.`;
}

/** The test a plan is for: a change that differs between two groups compares the groups. */
export const testOf = ({ interaction, split, test }: Pick<PlanInputs, "interaction" | "split" | "test">) => (interaction && split ? "mann-whitney" : test);

/** What the effect of a plan is: whether one factor depends on the other is a change in a difference. */
export const effectNoun = ({ interaction }: PlanInputs) => (interaction ? "change" : "difference");

/** "a difference of 5 min (SD 10 min)", in the units the form uses. */
function effectPhrase(inputs: PlanInputs, unit: string | undefined): string {
  if (inputs.distribution === "binary") return `shares of ${percentText(inputs.share_a, 1)} and ${percentText(inputs.share_b, 1)}`;
  if (inputs.distribution === "ordinal") return `a shift of ${fmt(inputs.effect)} SD`;
  if (inputs.distribution === "log-normal")
    return `a ${effectNoun(inputs)} of ${fmt(inputs.effect)} on the log scale (SD ${fmt(inputs.sd)})`;
  const u = unit ? ` ${unit}` : "";
  return `a ${effectNoun(inputs)} of ${fmt(inputs.effect)}${u} (SD ${fmt(inputs.sd)}${u})`;
}

/** One sentence naming every assumption the answer rests on. */
export function assumptionSentence(inputs: PlanInputs, unit: string | undefined): string {
  const several = comparisonsOf(inputs);
  const shared = several > 1 ? ` shared by ${several} comparisons (${percentText(levelOf(inputs), 1)} each)` : "";
  const dropout = inputs.dropout > 0 ? `${percentText(inputs.dropout, 1)} dropout` : "no dropout";
  return `Assumes ${effectPhrase(inputs, unit)}, ${percentText(inputs.target_power, 1)} power, a ${percentText(inputs.alpha, 1)} two-sided significance level${shared} and ${dropout}.`;
}

/** Power for the people the plan expects to complete: the server's own figure,
 * or the curve's point there. `recruited` is unknown on older plans. */
export function plannedPowerOf(result: PlanResult): { recruited?: number; totalN: number; power: number } | null {
  if (result.plannedPower !== undefined) return result.plannedPower;
  const n = result.inputs.planned_n;
  /* Two separate groups need an even total, so 25 is read as 24. */
  return result.curve.find((p) => p.totalN === n) ?? result.curve.find((p) => p.totalN === n - 1) ?? null;
}

/** How many comparisons are corrected together: every pair of conditions or, for two factors, the answers that share. */
export const comparisonsOf = ({ conditions = 2, factors, answers = 3 }: PlanInputs) => (factors ? answers : (conditions * (conditions - 1)) / 2);
/** The significance level each of them is planned at. */
export const levelOf = (inputs: PlanInputs) => inputs.alpha / comparisonsOf(inputs);

/** Why the rejection rates of this plan are not power, or null when they are.
 * With an unbalanced order, the simulation can find a "difference" in most
 * studies where there is none; a verdict or a curve would read that as power. */
export function falsePositiveReason(result: PlanResult): string | null {
  const { requiredWithheld: withheld, nullPower, inputs } = result;
  /* Without those effects, a rate just above the level is simulation noise. */
  const shifted = inputs.period_effect !== 0 || inputs.order_effect !== 0;
  const atPlanned = shifted && nullPower && nullPower.ci[0] > levelOf(inputs);
  if (!withheld && !atPlanned) return null;
  if (withheld && withheld.code !== "inflated-null-rejection") return withheld.message;
  const rate = atPlanned ? nullPower.power : withheld?.nullRejection?.power;
  return `${shifted ? "With the period and order effects you entered, the test" : "In this simulation, the test"} finds a difference in ${
    rate === undefined ? "too many" : percentText(rate)
  } of studies where there is none. It should be ${percentText(levelOf(inputs), 1)}.`;
}

/** A condition name, or a protocol field, written for reading. */
export function plainValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "Not set";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString();
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(plainValue).join(", ");
  return JSON.stringify(value);
}

/** "participants.plannedCount" -> "Planned count". */
export function plainField(path: string): string {
  const last = path.split(".").pop() ?? path;
  return upperFirst(last.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[-_]+/g, " ").toLowerCase());
}

/** The exact 95% interval for half of an even number of `people` (Clopper-Pearson, as the analysis reports pass rates): how wide a
 * share can be read from a study that compares nothing. */
export function halfShareInterval(people: number): [number, number] {
  const passed = people / 2;
  // P(at least `passed` of `people`) at rate p, which grows with p.
  const atLeast = (p: number) => {
    let term = (1 - p) ** people;
    let below = 0;
    for (let k = 0; k < passed; k += 1) {
      below += term;
      term *= ((people - k) / (k + 1)) * (p / (1 - p));
    }
    return 1 - below;
  };
  let [low, high] = [0, 0.5];
  for (let i = 0; i < 40; i += 1) {
    const middle = (low + high) / 2;
    if (atLeast(middle) < 0.025) low = middle;
    else high = middle;
  }
  return [low, 1 - low];
}
