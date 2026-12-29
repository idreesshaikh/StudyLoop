import { useEffect, useMemo, useState, type DOMAttributes, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { useUrlState } from "@/lib/useUrlState";
import type { Survey } from "@/questionnaire/model";
import { Select } from "@/components/ui/select";
import { Pagination, paginate } from "@/components/ui/pagination";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { measureLabel, conditionLabel, conditionName, upperFirst } from "@/lib/uiText";
import type { DatasetRow } from "@/lib/studyApi";
import { extent } from "@/lib/extent";
import { count } from "@/lib/sessionReview";
import { checkLabel, checkAdvice } from "@/lib/timeline";
import {
  byPerson,
  categoryLabel,
  categoryOrder,
  categoryShares,
  divisionsOf,
  formatTick,
  columnFormat,
  formatValue,
  niceTicks,
  ordinalCounts,
  populatedMetrics,
  studyMetrics,
  summarize,
  type MetricEntry,
  type MetricObservation,
  type ProtocolMeasure,
} from "@/lib/metricRegistry";
import { NARROW_CHART, useChartWidth } from "./useChartWidth";
import { SameSpace } from "./SameSpace";
import { Scroller } from "./Scroller";

/* Measurements, by condition. Every observation of a numeric measure is drawn
 * (or an even sample of a very large set, said so), ordinal ratings as counts
 * per level, categories as shares. The table view lists every value. */

/* Beyond this many points in one condition the chart draws an even sample;
 * the summary and the table still use every point. */
const MAX_POINTS = 2000;
const OBSERVATIONS_PER_PAGE = 25;
const PLOT_H = 240;
const PLOT_TOP = 10;

const byParticipant = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

export function MetricStrip({
  rows,
  conditions,
  groups,
  twoFactors,
  main,
  measures,
  surveys,
  beside,
}: {
  rows: DatasetRow[];
  conditions: string[];
  /** Where people work under several conditions: the groups they are in, one for everybody or the two of a second
   * factor that divides them. */
  groups?: string[];
  /** The four conditions combine two factors: those that share a level of the second belong together. */
  twoFactors?: boolean;
  /** The measure that the study relates the others to, by its name in the protocol. */
  main?: string;
  /** The protocol's measures, offered first. */
  measures?: ProtocolMeasure[];
  /** Its questionnaires, which name the outcomes of a measure that has several. */
  surveys?: Survey[];
  /** What stands beside the chart, given the protocol's name for the measure on screen, if it has one.
   * Without it the chart has the whole width. */
  beside?: (construct: string | undefined) => ReactNode;
}) {
  // `null` means "nobody has chosen yet". An explicit choice always wins;
  // until there is one, the panel opens on the protocol's first measure
  // with data.
  // Both live in the address (?measure=…&measureView=table), so a reload or a shared link shows the same chart.
  const [chosenKey, setChosen] = useUrlState<string>("measure", "");
  const chosen = chosenKey || null;
  const [view, setView] = useUrlState("measureView", "chart", ["chart", "table"] as const);
  const asTable = view === "table";
  const [chosenWay, setWay] = useUrlState<string>("measureBy", "");

  const { entries, inProtocol } = useMemo(() => studyMetrics(measures, rows, measureLabel, surveys), [measures, rows, surveys]);
  const populated = useMemo(() => populatedMetrics(rows, entries), [rows, entries]);

  const ordered = [
    ...entries.filter((m) => inProtocol.has(m.key)),
    ...entries.filter((m) => !inProtocol.has(m.key) && populated.has(m.key)),
  ];
  // A study that relates its measures opens on a relation, not on the main measure by itself.
  const metric =
    ordered.find((m) => m.key === chosen) ??
    ordered.find((m) => populated.has(m.key) && (!main || inProtocol.get(m.key) !== main)) ??
    ordered[0] ??
    entries[0];

  // With one condition, people are told apart by something else, or not at all.
  const divisions = useMemo(() => (conditions.length === 1 && !groups ? divisionsOf(entries, rows) : []), [conditions, groups, entries, rows]);
  const drawn = ({ measurementType, share }: MetricEntry) => !share && !["categorical", "words"].includes(measurementType);
  const target = main ? ordered.find((m) => inProtocol.get(m.key) === main) : undefined;
  const related = target && target.key !== metric.key && drawn(target) && drawn(metric) ? target : undefined;
  const ways = [
    ...(related ? [{ value: "main", label: `With ${related.label}` }] : []),
    { value: "all", label: "Everyone together" },
    ...divisions.filter(({ key }) => key !== metric.key).map(({ key, by }) => ({ value: key, label: `By ${by}` })),
  ];
  const way = (ways.find(({ value }) => value === chosenWay) ?? ways[0]).value;
  const division = divisions.find(({ key }) => key === way);

  // What is asked once says nothing about the condition it happened to be asked in.
  const people = metric.once ? groups : undefined;
  const obs = useMemo(() => {
    const found = metric.extract(rows);
    if (division) return found.flatMap((o) => { const group = division.of(o); return group ? [{ ...o, condition: group }] : []; });
    if (!people) return found;
    return found.map((o) => {
      const at = conditions.indexOf(o.condition);
      return at < 0 && people.length > 1 ? o : { ...o, condition: people[Math.max(0, at) % people.length] };
    });
  }, [metric, rows, people, conditions, division]);

  // Conditions in protocol order, then any recorded under a name the protocol
  // no longer has (a rename after the pilot): their data is never dropped.
  const renamed = useMemo(
    () => [...new Set(rows.map((row) => row.condition))].filter((c) => c && !conditions.includes(c)).sort(byParticipant.compare),
    [rows, conditions],
  );
  const seen = (c: string) => obs.some((o) => o.condition === c);
  const extra = renamed.filter(seen);
  // Where a questionnaire is never asked, there is nothing to miss.
  const asked = (c: string) => !metric.only?.length || metric.only.includes(c) || seen(c);
  // The conditions that are compared with each other stand side by side, and only between them a line joins a person's values.
  const sets = division ? [division.groups]
    : people ? [[...people, ...extra]]
    : twoFactors && conditions.length === 4 && extra.length === 0
    ? [0, 1].map((level) => [conditions[level], conditions[level + 2]].filter(asked)).filter((set) => set.length)
    : [[...conditions, ...extra].filter(asked)];
  const Drawing = { ordinal: Ratings, categorical: Shares, words: Words, continuous: Values, count: Values }[metric.measurementType];
  const draw = (table: boolean) => way === "main" && related
    ? <Relation metric={metric} main={related} own={byPerson(obs)} others={byPerson(related.extract(rows))} asTable={table} />
    : <Drawing metric={metric} obs={obs} conds={sets.flat()} sets={sets} by={division?.by ?? "condition"} asTable={table} />;
  const definition = metric.definition && <p className="max-w-reading type-note text-text-muted">{metric.definition}</p>;

  return (
    <div className="flex flex-col gap-4">
      {conditions.length > 0 && renamed.length > 0 && (
        <p className="max-w-reading type-note text-text">
          Some sessions were recorded under {renamed.length === 1 ? "a condition name" : "condition names"} no longer in the
          protocol: {renamed.map((c, i) => (
            <span key={c}>{i > 0 && ", "}“<bdi>{conditionLabel(c)}</bdi>”</span>
          ))}. {renamed.length === 1 ? "It is" : "They are"} shown as recorded.
        </p>
      )}
      <div className={cn("grid gap-5", beside && "@min-[52rem]:grid-cols-[minmax(0,1fr)_22rem]")}>
        {/* One size for every measure, and the plot always in the same place: choosing another moves nothing. What is longer scrolls. */}
        <div className="sheet flex min-w-0 flex-col gap-4 p-5 @min-[52rem]:min-h-[33rem]">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
            <Select
              aria-label="Measure"
              className="w-full sm:w-96"
              value={metric.key}
              onValueChange={setChosen}
              options={ordered.map((m) => ({
                value: m.key,
                label: m.label,
                hint: !inProtocol.has(m.key) && !m.key.startsWith("protocol:") ? "Not in your protocol" : populated.has(m.key) ? undefined : "No data yet",
              }))}
            />
            {metric.measurementType !== "words" && (
              <SegmentedControl
                aria-label="Show measurements as"
                value={asTable ? "table" : "chart"}
                onChange={(next) => setView(next === "table" ? "table" : "chart")}
                options={[
                  { value: "chart", label: "Chart" },
                  { value: "table", label: "Table" },
                ]}
              />
            )}
            {(divisions.length > 0 || main) && (
              <Select aria-label="Shown" className="w-full sm:w-96" value={way} onValueChange={setWay} options={ways} />
            )}
          </div>
          {obs.length === 0 ? (
            <div className="flex flex-col gap-2 py-6">
              <p className="type-body text-text-muted">No data for <span className="font-medium text-text">{metric.label}</span> yet.</p>
              {definition}
            </div>
          ) : (
            <div className="relative flex min-w-0 flex-1 flex-col">
              <div className="flex min-w-0 flex-col gap-2 @min-[52rem]:absolute @min-[52rem]:inset-0 @min-[52rem]:overflow-y-auto print:static">
                <SameSpace key={metric.key} showTable={asTable} chart={draw(false)} table={draw(true)} />
                {definition}
              </div>
            </div>
          )}
        </div>
        {beside?.(inProtocol.get(metric.key))}
      </div>
    </div>
  );
}

interface DrawingProps {
  metric: MetricEntry;
  obs: MetricObservation[];
  conds: string[];
  /** The same conditions, by the people who work under them. */
  sets: string[][];
  /** What they are, in one word or as the question that divides people. */
  by: string;
  asTable: boolean;
}

/** Pointing at a mark says its value. A tip belongs to the chart it was opened on, not to the next measure drawn in its place. */
function useTip(label: string) {
  const [tip, setTip] = useState<{ x: number; y: number; lines: ReactNode; of: string } | null>(null);
  useEffect(() => {
    if (!tip) return;
    const close = (event: KeyboardEvent) => event.key === "Escape" && setTip(null);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [tip]);
  const hint = (lines: ReactNode): DOMAttributes<SVGElement> => {
    const show = (event: { clientX: number; clientY: number }) =>
      setTip({ x: Math.min(event.clientX + 12, window.innerWidth - 280), y: event.clientY + 14, lines, of: label });
    return { onPointerEnter: show, onPointerMove: show, onClick: show };
  };
  const shown = tip?.of === label && (
    <div className="popup-panel pointer-events-none fixed z-50 flex max-w-xs flex-col px-3 py-2 type-caption text-text-muted" style={{ left: tip.x, top: tip.y }}>
      {tip.lines}
    </div>
  );
  return { hint, shown, hide: () => setTip(null) };
}

// ------------------------------------------------------ what they share

/* The frame of a chart by condition: one scale, a band for each condition and
 * its name under it. Pointing at a mark says its value, which the table has too. */
function Plot({
  title,
  label,
  range: [low, high],
  format,
  whole,
  levels,
  foot = 0,
  bands,
  note,
  children,
}: {
  title?: string;
  /** The chart in words, for whoever can't see it. */
  label: string;
  range: [number, number];
  format: (tick: number, step: number) => string;
  /** Only whole numbers stand on the scale. */
  whole?: boolean;
  /** The scale itself, where the measure has one, such as 1 to 7. */
  levels?: number[];
  /** Room under the baseline, for labels of the marks. */
  foot?: number;
  bands: { condition: string; n: number }[];
  note?: ReactNode;
  children: (band: { index: number; x: number; width: number; y: (value: number) => number }, hint: (lines: ReactNode) => DOMAttributes<SVGElement>) => ReactNode;
}) {
  const { ref, width } = useChartWidth<HTMLDivElement>();
  const { hint, shown, hide } = useTip(label);

  const nice = levels ? { ticks: levels, step: 1 } : niceTicks(low, high, width < NARROW_CHART ? 3 : 5);
  const ticks = whole ? nice.ticks.filter(Number.isInteger) : nice.ticks;
  const labels = ticks.map((tick) => format(tick, nice.step));
  const [bottom, top] = [ticks[0], ticks.at(-1)!];
  // Room for the longest tick label at the caption size (about 0.6em a digit).
  const left = Math.ceil(Math.max(...labels.map((text) => text.length)) * 8 + 14);
  const right = 8;
  const plotW = Math.max(40, width - left - right);
  const bandW = plotW / Math.max(bands.length, 1);
  const height = PLOT_TOP + PLOT_H + 6 + foot;
  const y = (value: number) => PLOT_TOP + PLOT_H - ((value - bottom) / (top - bottom || 1)) * PLOT_H;

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="min-h-[1lh] type-caption text-text-muted">{title}</p>
      <div ref={ref} className="min-w-0" onPointerLeave={hide}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="block max-w-full overflow-visible" role="img" aria-label={label}>
          {ticks.map((tick, i) => (
            <g key={tick}>
              <line x1={left} x2={left + plotW} y1={y(tick)} y2={y(tick)} stroke={i === 0 ? "var(--viz-axis)" : "var(--viz-grid)"} strokeWidth={1} />
              <text x={left - 8} y={y(tick)} dy="0.32em" textAnchor="end" className="tabular fill-text-muted type-caption">{labels[i]}</text>
            </g>
          ))}
          {bands.map(({ condition }, index) => <g key={condition}>{children({ index, x: left + index * bandW, width: bandW, y }, hint)}</g>)}
        </svg>
        {/* Condition names as text under their bands: they wrap instead of
          * running into each other, whatever their length. */}
        <div className="grid gap-2 pt-2" style={{ marginLeft: left, marginRight: right, gridTemplateColumns: `repeat(${bands.length}, minmax(0, 1fr))` }}>
          {bands.map(({ condition, n }) => (
            <div key={condition} className="flex min-w-0 flex-col items-center text-center">
              <span dir="auto" className="line-clamp-3 type-caption font-semibold text-text [overflow-wrap:anywhere]" title={conditionName(condition)}>
                {conditionName(condition)}
              </span>
              <span className="tabular type-caption text-text-muted">n = {n.toLocaleString()}</span>
            </div>
          ))}
        </div>
      </div>
      {note && <p className="type-note text-text-muted">{note}</p>}
      {shown}
    </div>
  );
}

/* Numbers end on one line, under their heading. */
const NUMBER = "py-2 pl-4 text-right whitespace-nowrap";
const WORDS = "py-2 pr-4 text-left [overflow-wrap:anywhere]";
const ROW = "border-b border-border align-baseline last:border-b-0";

/** A table of values: its rows are its own, its caption and headings are drawn alike. */
function ValueTable({ caption, columns, children }: {
  caption: string;
  /** A heading, and whether numbers stand under it. */
  columns: [heading: string, number?: boolean][];
  children: ReactNode;
}) {
  return (
    <Scroller label={caption}>
      <table className="w-full type-body">
        <caption className="pb-1 text-left type-label text-text">{caption}</caption>
        <thead>
          <tr className="border-b border-border">
            {columns.map(([heading, number]) => (
              <th key={heading} scope="col" dir="auto" className={cn(number ? NUMBER : WORDS, "type-caption font-medium text-text-muted")}>{heading}</th>
            ))}
          </tr>
        </thead>
        <tbody className="tabular">{children}</tbody>
      </table>
    </Scroller>
  );
}

const RowName = ({ children }: { children: ReactNode }) => (
  <th scope="row" dir="auto" className={cn(WORDS, "font-normal text-text")}>{children}</th>
);

// ----------------------------------------------------- continuous & count

/** Deterministic jitter — stable across renders, no Math.random. */
function jitter(i: number): number {
  const f = Math.sin((i + 1) * 12.9898) * 43758.5453;
  return (f - Math.floor(f) - 0.5) * 0.55;
}

function evenSample<T>(items: T[], limit: number): T[] {
  if (items.length <= limit) return items;
  const stride = items.length / limit;
  return Array.from({ length: limit }, (_, i) => items[Math.floor(i * stride)]);
}

type ConditionPoints = {
  condition: string;
  points: { value: number; obs: MetricObservation }[];
  stats: ReturnType<typeof summarize>;
};

/* Someone measured once in each of several conditions is compared with themself, so a line joins
 * their values: without it the conditions would look like different people. Null where nobody is,
 * or where one person has several values in a condition, which no single line could join. */
function joined(byCondition: ConditionPoints[]): Map<string, ConditionPoints["points"][number]>[] | null {
  const own = byCondition.map(({ points }) => new Map(points.map((p) => [p.obs.participantId, p])));
  if (own.some((values, i) => values.size < byCondition[i].points.length)) return null;
  return own.some((values, i) => [...values.keys()].some((id) => own[i + 1]?.has(id))) ? own : null;
}

function Values({ metric, obs, conds, sets, by, asTable }: DrawingProps) {
  const byCondition = useMemo(() => {
    const groups = new Map<string, ConditionPoints["points"]>(conds.map((c) => [c, []]));
    for (const o of obs) if (o.value !== undefined) groups.get(o.condition)?.push({ value: o.value, obs: o });
    return conds.map((c) => {
      const points = groups.get(c) ?? [];
      return { condition: c, points, stats: summarize(points.map((p) => p.value)) };
    });
  }, [obs, conds]);

  const pairs = joined(byCondition);
  const lasts = sets.map((set) => set.at(-1));
  if (asTable)
    return pairs && !obs.some((o) => o.detail || o.flags?.length)
      ? <PairTables metric={metric} sets={sets.map((set) => set.map((c) => conds.indexOf(c)).map((i) => ({ ...byCondition[i], own: pairs[i] })))} />
      : <PointTables metric={metric} byCondition={byCondition} by={by} />;

  const range = extent(byCondition.flatMap((c) => (c.stats ? [c.stats.min, c.stats.max] : [])));
  const sampled = byCondition.some((c) => c.points.length > MAX_POINTS);
  const flagged = byCondition.reduce((n, c) => n + c.points.filter((p) => p.obs.flags?.length).length, 0);
  const summary = byCondition.map(({ condition, stats }) =>
    `${conditionName(condition)}: ${stats ? `${count(stats.n, "value")}, median ${formatValue(metric, stats.median, false)}` : "no data"}`);

  return (
    <Plot
      title={metric.axisTitle}
      label={`${metric.label} by ${by}. ${summary.join("; ")}. Choose Table for every value.`}
      levels={metric.levels}
      range={[Math.min(0, range?.[0] ?? 0), metric.share ? Math.max(range?.[1] ?? 1, 0.0001) : (range?.[1] ?? 1)]}
      format={(tick, step) => formatTick(metric, tick, step)}
      bands={byCondition.map(({ condition, stats }) => ({ condition, n: stats?.n ?? 0 }))}
      note={
        <>
          {pairs ? "Each thin line is one participant. Thick lines" : "Lines"} mark medians{byCondition.some(({ stats }) => stats && stats.n >= 5) ? ", boxes the middle half of the values" : ""}.
          {flagged > 0 && ` Red rings are events with a problem (${flagged}).`}
          {sampled && ` Each condition shows at most ${MAX_POINTS.toLocaleString()} points, evenly sampled; medians, boxes and the table use every value.`}
        </>
      }
    >
      {({ index, x, width, y }, hint) => {
        const { stats, points } = byCondition[index];
        const cx = x + width / 2;
        const half = Math.min(width * 0.2, 64);
        // Between two conditions the lines have the middle to themselves; median and box stand outside.
        const middle = pairs && sets.every((set) => set.length === 2) ? cx + (index % 2 ? 1 : -1) * (half + 12) : cx;
        return (
          <>
            {stats && stats.n >= 5 && (
              <rect
                x={middle - half * 0.8}
                y={y(stats.q3)}
                width={half * 1.6}
                height={Math.max(y(stats.q1) - y(stats.q3), 1)}
                fill="var(--series)"
                opacity={0.14}
              />
            )}
            {pairs?.[index + 1] && !lasts.includes(conds[index]) && [...pairs[index]].map(([id, from]) => {
              const to = pairs[index + 1].get(id);
              if (!to) return null;
              const ends = { x1: cx, y1: y(from.value), x2: cx + width, y2: y(to.value) };
              return (
                <g key={id} className="pair">
                  <line {...ends} />
                  <line
                    {...ends}
                    {...hint(
                      <>
                        <span className="font-semibold text-text">{id}</span>
                        {[from, to].map((p) => (
                          <span key={p.obs.condition}><bdi>{conditionName(p.obs.condition)}</bdi>: <span className="tabular text-text">{formatValue(metric, p.value)}</span></span>
                        ))}
                      </>,
                    )}
                  />
                </g>
              );
            })}
            {stats && <line x1={middle - half} x2={middle + half} y1={y(stats.median)} y2={y(stats.median)} stroke="var(--series)" strokeWidth={2} />}
            {evenSample(points, MAX_POINTS).map(({ value, obs: o }, i) => {
              const at = { cx: pairs ? cx : cx + jitter(i) * Math.min(width * 0.5, 160), cy: y(value) };
              const checked = Boolean(o.flags?.length);
              return (
                <g key={i}>
                  {/* The conditions are named under their points, so colour is left for what is wrong. */}
                  <circle {...at} r={4.5} fill={checked ? "var(--surface)" : "var(--series)"} stroke={checked ? "var(--critical)" : "var(--surface)"} strokeWidth={2} />
                  <circle
                    {...at}
                    r={12}
                    fill="transparent"
                    className="cursor-pointer"
                    {...hint(
                      <>
                        <span className="tabular font-semibold text-text">{formatValue(metric, value)}</span>
                        <span className="text-text">{o.participantId}</span>
                        <bdi>{conditionName(o.condition)}</bdi>
                        {o.detail && <span className="[overflow-wrap:anywhere]">{o.detail}</span>}
                        {checked && <span className="text-text">Check: {o.flags!.map(checkLabel).join(", ")}</span>}
                      </>,
                    )}
                  />
                </g>
              );
            })}
          </>
        );
      }}
    </Plot>
  );
}

type OwnValues = ConditionPoints & { own: Map<string, ConditionPoints["points"][number]> };

/** The names of conditions compared with each other, and what all of them end in: the level of a second factor, or "". */
const namesOf = (set: OwnValues[]): [string[], string] => {
  const names = set.map(({ condition }) => conditionName(condition));
  const group = names[0].slice(names[0].lastIndexOf(" + "));
  const shared = names.length > 1 && names.every((name) => name.includes(" + ") && name.endsWith(group));
  return shared ? [names.map((name) => name.slice(0, -group.length)), group.slice(3)] : [names, ""];
};
/** The second of two conditions minus the first, without the level they share: it stands in the rows above. */
const minus = (set: OwnValues[]) => `Difference, ${namesOf(set)[0].reverse().join(" minus ")}`;

/** The same people's values under each of their conditions, with the second minus the first, so a gain is above zero. */
const ownValues = (set: OwnValues[]) =>
  [...new Set(set.flatMap(({ own }) => [...own.keys()]))].sort(byParticipant.compare).map((id) => {
    const values = set.map(({ own }) => own.get(id)?.value);
    const [first, second] = values;
    return { id, values, change: values.length === 2 && first !== undefined && second !== undefined ? second - first : undefined };
  });

/* Each participant's values side by side and, between two conditions, their difference: what a
 * study that compares people with themselves is about. */
function PairTables({ metric, sets }: { metric: MetricEntry; sets: OwnValues[][] }) {
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <Summary metric={metric} by="condition" rows={sets.flatMap((set) => [
        ...set.map(({ condition, stats }) => ({ name: conditionName(condition), stats })),
        ...(set.length === 2 ? [{ name: minus(set), stats: summarize(ownValues(set).flatMap(({ change }) => change ?? [])) }] : []),
      ])} />
      {sets.map((set) => <PeopleTable key={set[0].condition} metric={metric} set={set} />)}
    </div>
  );
}

function PeopleTable({ metric, set }: { metric: MetricEntry; set: OwnValues[] }) {
  const [page, setPage] = useState(0);
  const slice = paginate(ownValues(set), page, OBSERVATIONS_PER_PAGE);
  const format = columnFormat(metric, set.flatMap(({ points }) => points.map((p) => p.value)));
  const compared = set.length === 2;
  const [names, level] = namesOf(set);
  return (
    <div className="flex min-w-0 flex-col">
      <ValueTable
        caption={`${metric.axisTitle ?? "Value"} by participant${level && `, ${level}`}`}
        columns={[["Participant"], ...names.map((name): [string, boolean] => [name, true]), ...(compared ? [["Difference", true] as [string, boolean]] : [])]}
      >
        {slice.rows.map(({ id, values, change }) => (
          <tr key={id} className={ROW}>
            <RowName>{id}</RowName>
            {values.map((value, i) => <td key={i} className={cn(NUMBER, "text-text")}>{value === undefined ? "—" : format(value)}</td>)}
            {compared && <td className={cn(NUMBER, "text-text")}>{change === undefined ? "—" : format(change)}</td>}
          </tr>
        ))}
      </ValueTable>
      <Pagination {...slice} label="Participants" onChange={setPage} />
    </div>
  );
}

/** Where the values of each row lie. */
function Summary({ metric, by, rows }: { metric: MetricEntry; by: string; rows: { name: string; stats: ConditionPoints["stats"] }[] }) {
  const spread = ({ min, q1, median, q3, max }: NonNullable<ConditionPoints["stats"]>) => [min, q1, median, q3, max];
  const format = columnFormat(metric, rows.flatMap(({ stats }) => (stats ? spread(stats) : [])));
  return (
    <ValueTable
      caption={`${metric.axisTitle ?? "Value"} by ${by}`}
      columns={[[upperFirst(by)], ["n", true], ["Lowest", true], ["Lower quartile", true], ["Median", true], ["Upper quartile", true], ["Highest", true]]}
    >
      {rows.map(({ name, stats }) => (
        <tr key={name} className={ROW}>
          <RowName>{name}</RowName>
          <td className={NUMBER}>{(stats?.n ?? 0).toLocaleString()}</td>
          {stats
            ? spread(stats).map((value, i) => <td key={i} className={NUMBER}>{format(value)}</td>)
            : <td className={cn(NUMBER, "text-text-muted")} colSpan={5}>No data</td>}
        </tr>
      ))}
    </ValueTable>
  );
}

function PointTables({ metric, byCondition, by }: { metric: MetricEntry; byCondition: ConditionPoints[]; by: string }) {
  const [page, setPage] = useState(0);
  const all = useMemo(
    () =>
      byCondition.flatMap((c) =>
        [...c.points].sort((a, b) => a.value - b.value),
      ).sort((a, b) => byParticipant.compare(a.obs.participantId, b.obs.participantId)),
    [byCondition],
  );
  const slice = paginate(all, page, OBSERVATIONS_PER_PAGE);
  const hasDetail = all.some((p) => p.obs.detail);
  const checks = [...new Set(all.flatMap((p) => p.obs.flags ?? []))].sort();
  const exact = columnFormat(metric, all.map((p) => p.value));
  const unit = metric.axisTitle ?? "Value";
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <Summary metric={metric} by={by} rows={byCondition.map(({ condition, stats }) => ({ name: conditionName(condition), stats }))} />
      <div className="flex min-w-0 flex-col">
        <ValueTable
          caption="Every value"
          columns={[["Participant"], [upperFirst(by)], [unit, true], ...(hasDetail ? [["Where"] as [string]] : []), ...(checks.length ? [["Check"] as [string]] : [])]}
        >
          {slice.rows.map((p, i) => (
            <tr key={i} className={ROW}>
              <RowName>{p.obs.participantId}</RowName>
              <td dir="auto" className={cn(WORDS, "text-text")}>{conditionName(p.obs.condition)}</td>
              <td className={cn(NUMBER, "text-text")}>{exact(p.value)}</td>
              {hasDetail && <td className={cn(WORDS, "pl-6 text-text-muted")}>{p.obs.detail}</td>}
              {checks.length > 0 && <td className={cn(WORDS, "pl-6 text-text")}>{p.obs.flags?.map(checkLabel).join(", ")}</td>}
            </tr>
          ))}
        </ValueTable>
        <Pagination {...slice} label="Values" onChange={setPage} />
        {checks.length > 0 && (
          <ul className="flex flex-col gap-1 pt-3 type-note text-text">
            {checks.map((flag) => (
              <li key={flag}>
                <span className="font-medium">{checkLabel(flag)}:</span> {checkAdvice(flag)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------- ordinal

function Ratings({ metric, obs, conds, by, asTable }: DrawingProps) {
  const levels =
    metric.levels ??
    [...new Set(obs.map((o) => o.value).filter((v): v is number => v !== undefined))].sort((a, b) => a - b);
  const byCondition = conds.map((c) => {
    const counts = ordinalCounts(obs.filter((o) => o.condition === c), levels);
    return { condition: c, counts, n: counts.reduce((a, b) => a + b, 0) };
  });

  if (asTable) {
    return (
      <ValueTable caption={`${metric.label}: answers per rating`} columns={[["Rating"], ...conds.map((c): [string, boolean] => [conditionName(c), true])]}>
        {levels.map((level, i) => (
          <tr key={level} className={ROW}>
            <RowName>{level}</RowName>
            {byCondition.map(({ condition, counts }) => <td key={condition} className={NUMBER}>{counts[i]}</td>)}
          </tr>
        ))}
        <tr className="font-medium">
          <RowName>All ratings</RowName>
          {byCondition.map(({ condition, n }) => <td key={condition} className={NUMBER}>{n}</td>)}
        </tr>
      </ValueTable>
    );
  }

  return (
    <Plot
      title="Answers per rating"
      label={`${metric.label}: answers per rating, by ${by}. ${byCondition
        .map((c) => `${conditionName(c.condition)}: ${levels.map((level, i) => `${c.counts[i]} rated ${level}`).join(", ")}`)
        .join("; ")}.`}
      range={[0, Math.max(1, ...byCondition.flatMap((c) => c.counts))]}
      format={String}
      whole
      foot={18}
      bands={byCondition}
    >
      {({ index, x, width, y }, hint) => {
        const slot = Math.min((width - 16) / levels.length, 48);
        const start = x + (width - slot * levels.length) / 2;
        const bar = Math.max(slot * 0.72, 2);
        // Labels that would run into each other are left out, evenly.
        const every = Math.ceil(16 / slot);
        return levels.map((level, i) => {
          const answers = byCondition[index].counts[i];
          const middle = start + slot * (i + 0.5);
          return (
            <g key={level}>
              {/* A zero is a short mark on the baseline, so each rating has its place. */}
              <rect
                x={middle - bar / 2}
                y={answers ? y(answers) : y(0) - 2}
                width={bar}
                height={answers ? y(0) - y(answers) : 2}
                fill="var(--series)"
                {...hint(
                  <>
                    <span className="tabular font-semibold text-text">{count(answers, "answer")}</span>
                    <span className="text-text">Rated {level}</span>
                    <bdi>{conditionName(conds[index])}</bdi>
                  </>,
                )}
              />
              {i % every === 0 && <text x={middle} y={y(0) + 18} textAnchor="middle" className="tabular fill-text type-caption">{level}</text>}
            </g>
          );
        });
      }}
    </Plot>
  );
}

// ---------------------------------------------------------- categorical

/* Shares as bars from one line, the conditions under each other: what is compared stands together. */
function Shares({ metric, obs, conds, by, asTable }: DrawingProps) {
  // Of two results, one says it all: the other is the rest.
  const either = metric.categories?.length === 2 && !metric.several;
  const order = either ? metric.categories! : categoryOrder(obs, metric.categories);
  const weighted = obs.some((o) => (o.weight ?? 1) !== 1);
  const byCondition = conds.map((c) => {
    const own = obs.filter((o) => o.condition === c);
    const { total, shares } = categoryShares(own, order);
    // n is the observation count; the total is the weighted denominator (e.g.
    // characters), which is not the same thing for a volume-weighted share.
    // Where people choose several, each share is of all who answered.
    if (!metric.several) return { condition: c, n: own.length, total, shares };
    const n = new Set(own.map((o) => o.sessionId)).size;
    return { condition: c, n, total: n, shares: shares.map((one) => ({ ...one, share: n ? one.weight / n : 0 })) };
  });
  const percent = (share: number) => formatValue({ ...metric, share: true, unit: undefined }, share);
  // Each answer is headed by its name, unless there is only one condition to say it of.
  const alone = conds.length === 1;
  const amount = (weight: number) => `${weight.toLocaleString()}${weighted && metric.unit ? ` ${metric.unit}` : ""}`;

  if (asTable) {
    return (
      <ValueTable
        caption={`${metric.label} by ${by}`}
        columns={[[upperFirst(by)], ...order.map((category): [string, boolean] => [categoryLabel(metric, category), true]), ["Records", true]]}
      >
        {byCondition.map(({ condition, n, shares }) => (
          <tr key={condition} className={ROW}>
            <RowName>{conditionName(condition)}</RowName>
            {shares.map(({ category, share, weight }) => (
              <td key={category} className={NUMBER}>
                {n ? <>{percent(share)} <span className="text-text-muted">({amount(weight)})</span></> : "—"}
              </td>
            ))}
            <td className={cn(NUMBER, "text-text-muted")}>{n.toLocaleString()}</td>
          </tr>
        ))}
      </ValueTable>
    );
  }

  return (
    <div className={cn("flex min-w-0 flex-col", alone ? "gap-2" : "gap-5")}>
      {alone && <p className="type-caption text-text-muted">{conditionName(conds[0])}</p>}
      {(either ? order.slice(0, 1) : order).map((category) => (
        <div key={category} className="flex flex-col gap-2">
          {!alone && <p className="type-caption text-text-muted">{categoryLabel(metric, category)}</p>}
          <ul className="flex flex-col gap-2">
            {byCondition.map(({ condition, n, total, shares }) => {
              const { share, weight } = shares[order.indexOf(category)];
              return (
                <li key={condition} className="flex flex-col gap-1">
                  <span className="flex flex-wrap items-baseline justify-between gap-x-4 type-body text-text">
                    <span dir="auto" className="min-w-0 [overflow-wrap:anywhere]">{alone ? categoryLabel(metric, category) : conditionName(condition)}</span>
                    {n ? (
                      <span className="tabular">
                        <span className="mr-3 text-text-muted">{weighted ? amount(weight) : `${amount(weight)} of ${total.toLocaleString()}`}</span>{percent(share)}
                      </span>
                    ) : <span className="text-text-muted">No data</span>}
                  </span>
                  <span aria-hidden className="h-2 bg-fill">
                    <span className="block h-full" style={{ width: `${share * 100}%`, background: "var(--series)" }} />
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}

// --------------------------------------------------------------- words

/* What people wrote, each with who wrote it. */
function Words({ metric, obs, conds, by }: DrawingProps) {
  const [page, setPage] = useState(0);
  const all = useMemo(() => [...obs].sort((a, b) => byParticipant.compare(a.participantId, b.participantId)), [obs]);
  const slice = paginate(all, page, OBSERVATIONS_PER_PAGE);
  const divided = conds.length > 1;
  return (
    <div className="flex min-w-0 flex-col">
      <ValueTable caption={count(all.length, "answer")} columns={[["Participant"], ...(divided ? [[upperFirst(by)] as [string]] : []), [metric.label]]}>
        {slice.rows.map((o, i) => (
          <tr key={i} className={ROW}>
            <RowName>{o.participantId}</RowName>
            {divided && <td dir="auto" className={cn(WORDS, "text-text")}>{conditionName(o.condition)}</td>}
            <td dir="auto" className={cn(WORDS, "whitespace-pre-line text-text")}>{o.detail}</td>
          </tr>
        ))}
      </ValueTable>
      <Pagination {...slice} label="Answers" onChange={setPage} />
    </div>
  );
}

// ------------------------------------------------------------ relations

/* Two measures of the same people, the main one upwards: what a study that relates its measures is about. */
function Relation({ metric, main, own, others, asTable }: {
  metric: MetricEntry;
  main: MetricEntry;
  /** Each person's value of the measure, and of the main one. */
  own: Map<string, number>;
  others: Map<string, number>;
  asTable: boolean;
}) {
  const [page, setPage] = useState(0);
  const { ref, width } = useChartWidth<HTMLDivElement>();
  const people = [...own].filter(([id]) => others.has(id)).map(([id, x]) => ({ id, x, y: others.get(id)! })).sort((a, b) => byParticipant.compare(a.id, b.id));
  const label = `${metric.label} and ${main.label} of ${count(people.length, "person", "people")}. Choose Table for every value.`;
  const { hint, shown, hide } = useTip(label);
  if (asTable) {
    const slice = paginate(people, page, OBSERVATIONS_PER_PAGE);
    const [along, up] = [columnFormat(metric, people.map(({ x }) => x)), columnFormat(main, people.map(({ y }) => y))];
    return (
      <div className="flex min-w-0 flex-col">
        <ValueTable caption="Both values of each participant" columns={[["Participant"], [metric.label, true], [main.label, true]]}>
          {slice.rows.map(({ id, x, y }) => (
            <tr key={id} className={ROW}>
              <RowName>{id}</RowName>
              <td className={cn(NUMBER, "text-text")}>{along(x)}</td>
              <td className={cn(NUMBER, "text-text")}>{up(y)}</td>
            </tr>
          ))}
        </ValueTable>
        <Pagination {...slice} label="Participants" onChange={setPage} />
      </div>
    );
  }
  const axis = (of: MetricEntry, values: number[], most: number) => {
    const [low, high] = extent(values) ?? [0, 1];
    const { ticks, step } = of.levels ? { ticks: of.levels, step: 1 } : niceTicks(low, high, most);
    return ticks.map((tick) => ({ tick, text: formatTick(of, tick, step) }));
  };
  const up = axis(main, people.map(({ y }) => y), 5);
  const along = axis(metric, people.map(({ x }) => x), width < NARROW_CHART ? 4 : 8);
  const left = Math.ceil(Math.max(...up.map(({ text }) => text.length)) * 8 + 14);
  const [right, inset] = [8, 12];
  const place = (ticks: typeof up, value: number) => (value - ticks[0].tick) / (ticks.at(-1)!.tick - ticks[0].tick || 1);
  const y = (value: number) => PLOT_TOP + PLOT_H - place(up, value) * PLOT_H;
  const x = (value: number) => left + inset + place(along, value) * Math.max(40, width - left - right - 2 * inset);
  // People with the same two values share one mark, as large as they are many.
  const marks = [...new Set(people.map((one) => `${one.x} ${one.y}`))].map((at) => people.filter((one) => `${one.x} ${one.y}` === at));
  const height = PLOT_TOP + PLOT_H + 24;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="type-caption text-text-muted">{main.label}</p>
      <div ref={ref} className="min-w-0" onPointerLeave={hide}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="block max-w-full overflow-visible" role="img" aria-label={label}>
          {up.map(({ tick, text }, i) => (
            <g key={tick}>
              <line x1={left} x2={width - right} y1={y(tick)} y2={y(tick)} stroke={i === 0 ? "var(--viz-axis)" : "var(--viz-grid)"} strokeWidth={1} />
              <text x={left - 8} y={y(tick)} dy="0.32em" textAnchor="end" className="tabular fill-text-muted type-caption">{text}</text>
            </g>
          ))}
          {along.map(({ tick, text }) => <text key={tick} x={x(tick)} y={PLOT_TOP + PLOT_H + 20} textAnchor="middle" className="tabular fill-text-muted type-caption">{text}</text>)}
          {marks.map((same) => {
            const at = { cx: x(same[0].x), cy: y(same[0].y) };
            return (
              <g key={same[0].id}>
                <circle {...at} r={4.5 * Math.sqrt(same.length)} fill="var(--series)" stroke="var(--surface)" strokeWidth={2} />
                <circle {...at} r={Math.max(12, 4.5 * Math.sqrt(same.length))} fill="transparent" className="cursor-pointer" {...hint(
                  <>
                    <span className="font-semibold text-text">{same.slice(0, 8).map(({ id }) => id).join(", ")}{same.length > 8 && ` and ${same.length - 8} more`}</span>
                    <span>{metric.label}: <span className="tabular text-text">{formatValue(metric, same[0].x)}</span></span>
                    <span>{main.label}: <span className="tabular text-text">{formatValue(main, same[0].y)}</span></span>
                  </>,
                )} />
              </g>
            );
          })}
        </svg>
        <p className="pt-1 text-center type-caption font-semibold text-text [overflow-wrap:anywhere]" style={{ marginLeft: left, marginRight: right }}>{metric.label}</p>
      </div>
      <p className="type-note text-text-muted">Each point is one participant{marks.length < people.length && ", a larger one several with the same values"}. {count(people.length, "person has", "people have")} both values.</p>
      {shown}
    </div>
  );
}
