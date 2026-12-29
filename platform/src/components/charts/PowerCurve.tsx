import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { SameSpace } from "./SameSpace";
import { TBody, TD, TH, THead, TR } from "@/components/ui/table";
import type { PlanResult } from "@/lib/plannerApi";
import { falsePositiveReason, percentText, plannedPowerOf } from "./powerPlan";

/* Estimated power against the number of complete participants. The chart is
 * drawn at the width it is given, one unit per pixel, so its text stays at
 * the reading size on a phone and at 400% zoom; narrow widths get fewer
 * ticks instead of smaller type. The same numbers are a captioned table and
 * a sentence, so nothing depends on seeing the line. */

/* The chart takes the height its card has, and never less than this. */
const MIN_HEIGHT = 224;
/** A ring of surface colour behind a label, so a line crossing it never cuts through. */
const HALO = { paintOrder: "stroke", stroke: "var(--surface)", strokeWidth: 4, strokeLinejoin: "round" } as const;
const PAD = { top: 28, right: 12, bottom: 44, left: 48 };

/** The next round number at or above `n`: 1, 2, 2.5 or 5 times a power of ten. */
function niceCeil(n: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(1, n)));
  return ([1, 2, 2.5, 5, 10].map((f) => f * magnitude).find((v) => v >= n) ?? n);
}

function niceTicks(max: number, count: number): number[] {
  const raw = max / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * magnitude).find((s) => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let t = 0; t <= max + 1e-9; t += step) ticks.push(Math.round(t));
  return ticks;
}

/** The sentence a screen reader, or a reader in a hurry, gets for the curve. */
function curveSummary(result: PlanResult): string {
  const maxN = curveRange(result);
  const curve = result.curve.filter((p) => p.totalN <= maxN);
  if (!curve.length) return "No power estimates were returned.";
  const first = curve[0];
  const last = curve[curve.length - 1];
  const target = percentText(result.inputs.target_power);
  const parts = [`Power rises from ${percentText(first.power)} with ${first.totalN} complete participants to ${percentText(last.power)} with ${last.totalN}.`];
  parts.push(
    result.required
      ? `It reaches the ${target} target at ${result.required.totalN}.`
      : `It doesn’t reach the ${target} target within ${result.inputs.max_n.toLocaleString()}.`,
  );
  const planned = plannedPowerOf(result);
  if (planned) parts.push(`The ${planned.totalN} expected to complete give ${percentText(planned.power)}.`);
  return parts.join(" ");
}

/** A table that may be wider than a phone: its scroller is a named, focusable
 * region, so the keyboard can scroll it too. */
export function ScrollTable({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="region" aria-label={label} tabIndex={0} className="w-full overflow-x-auto rounded-control">
      <table className="w-full type-body">
        <caption className="sr-only">{label}</caption>
        {children}
      </table>
    </div>
  );
}

export function PowerCurve({ result }: { result: PlanResult }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const headingId = useId();
  const summaryId = useId();
  if (falsePositiveReason(result))
    return (
      <section aria-labelledby={headingId} className="flex flex-col gap-3">
        <h3 id={headingId} className="type-subhead text-text">
          Power by number of participants
        </h3>
        <p className="max-w-reading type-body text-text-muted">
          Not shown. Under these assumptions the curve would count false positives as power.
        </p>
      </section>
    );
  return (
    <section aria-labelledby={headingId} className="flex h-full min-w-0 flex-col gap-4">
      <div className="flex items-center justify-between gap-x-4">
        <h3 id={headingId} className="type-subhead text-text">
          Power by number of participants
        </h3>
        <SegmentedControl
          aria-label="Show power as"
          value={view}
          onChange={setView}
          options={[
            { value: "chart", label: "Chart" },
            { value: "table", label: "Table" },
          ]}
        />
      </div>
      {/* The chart's description for screen readers; the Table view is the visible alternative. */}
      <p id={summaryId} className="sr-only">
        {curveSummary(result)}
      </p>
      <SameSpace className="flex-1" showTable={view === "table"} chart={<Chart result={result} describedBy={summaryId} />} table={<CurveTable result={result} />} />
    </section>
  );
}

/* The largest number of complete participants worth showing: a quarter past
 * the one that matters, or all of a curve that never reaches the target. */
function curveRange(result: PlanResult): number {
  const last = result.curve.at(-1)?.totalN ?? 1;
  const matters = Math.max(plannedPowerOf(result)?.totalN ?? 0, result.required?.totalN ?? last);
  return Math.min(last, niceCeil(matters * 1.25));
}

function CurveTable({ result }: { result: PlanResult }) {
  const planned = plannedPowerOf(result);
  const needed = result.required?.totalN;
  const maxN = curveRange(result);
  const points = result.curve.filter((p) => p.totalN <= maxN);
  const anyCi = points.some((p) => p.ci);
  return (
    <ScrollTable label="Estimated power by number of complete participants">
      <THead>
        <TR>
          <TH scope="col">Complete participants</TH>
          <TH scope="col" className="text-right">Power</TH>
          {anyCi && <TH scope="col" className="text-right">95% interval</TH>}
        </TR>
      </THead>
      <TBody>
        {points.map((p) => (
          <TR key={p.totalN}>
            <TH scope="row">
              <span className="tabular">{p.totalN}</span>
              {rowTags(p.totalN, planned?.totalN, needed)}
            </TH>
            <TD className="tabular text-right">{percentText(p.power, 1)}</TD>
            {anyCi && (
              <TD className="tabular whitespace-nowrap text-right text-text-muted">
                {p.ci ? `${percentText(p.ci[0], 1)} to ${percentText(p.ci[1], 1)}` : "—"}
              </TD>
            )}
          </TR>
        ))}
      </TBody>
    </ScrollTable>
  );
}

function rowTags(n: number, planned: number | undefined, needed: number | undefined) {
  const tags = [n === planned && "expected to complete", n === needed && "needed"].filter(Boolean);
  return tags.length > 0 ? <span className="text-text-muted"> ({tags.join(", ")})</span> : null;
}

function Chart({ result, describedBy }: { result: PlanResult; describedBy: string }) {
  const frame = useRef<HTMLDivElement>(null);
  const [{ width, height }, setSize] = useState({ width: 0, height: MIN_HEIGHT });
  const [hover, setHover] = useState<number | null>(null);

  useLayoutEffect(() => {
    const el = frame.current;
    if (!el) return;
    const measure = () => {
      const box = el.getBoundingClientRect();
      setSize({ width: Math.floor(box.width), height: Math.max(MIN_HEIGHT, Math.floor(box.height)) });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const narrow = width < 400;
  const planned = plannedPowerOf(result);
  const plannedN = planned?.totalN ?? 0;
  const maxN = curveRange(result);
  const plotW = Math.max(1, width - PAD.left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (n: number) => PAD.left + (plotW * n) / maxN;
  const y = (p: number) => PAD.top + plotH * (1 - p);
  const target = result.inputs.target_power;
  const showPlanned = planned && plannedN <= maxN;
  const crowded = showPlanned && x(plannedN) < PAD.left + 90;
  const curve = result.curve.filter((p) => p.totalN <= maxN);
  const band = curve.filter((p) => p.ci);
  const xTicks = niceTicks(maxN, narrow ? 3 : 5);
  const yTicks = narrow ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1];
  const point = hover === null ? null : curve[hover];

  const onPointer = (event: React.PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const n = ((event.clientX - box.left - PAD.left) / plotW) * maxN;
    let best = 0;
    curve.forEach((p, i) => {
      if (Math.abs(p.totalN - n) < Math.abs(curve[best].totalN - n)) best = i;
    });
    setHover(curve.length ? best : null);
  };

  return (
    <div ref={frame} className="relative min-h-56 w-full flex-1">
      {width > 0 && (
        <svg
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`Power curve: target ${percentText(target)}${planned ? `, ${plannedN} expected to complete` : ""}`}
          aria-describedby={describedBy}
          className="absolute inset-0 block touch-pan-y overflow-visible"
          onPointerMove={onPointer}
          onPointerDown={onPointer}
          /* A tap keeps its readout until the next tap; a mouse clears it on leaving. */
          onPointerLeave={(event) => event.pointerType === "mouse" && setHover(null)}
        >
          {yTicks.map((p) => (
            <g key={p}>
              <line x1={PAD.left} x2={PAD.left + plotW} y1={y(p)} y2={y(p)} stroke="var(--viz-grid)" strokeWidth={1} />
              <text x={PAD.left - 8} y={y(p)} dy="0.32em" textAnchor="end" className="fill-text-muted type-caption tabular">
                {percentText(p)}
              </text>
            </g>
          ))}
          {xTicks.map((n) => (
            <text key={n} x={x(n)} y={PAD.top + plotH + 18} textAnchor="middle" className="fill-text-muted type-caption tabular">
              {n}
            </text>
          ))}
          <text x={PAD.left + plotW / 2} y={height - 4} textAnchor="middle" className="fill-text-muted type-caption">
            Complete participants
          </text>
          {band.length > 1 && (
            <path
              d={`M${band.map((p) => `${x(p.totalN)},${y(p.ci![1])}`).join("L")}L${[...band].reverse().map((p) => `${x(p.totalN)},${y(p.ci![0])}`).join("L")}Z`}
              fill="var(--series)"
              fillOpacity={0.12}
            />
          )}
          {/* Target: a reference, so dashed and in the secondary ink. */}
          <line x1={PAD.left} x2={PAD.left + plotW} y1={y(target)} y2={y(target)} stroke="var(--text-muted)" strokeWidth={1.5} strokeDasharray="6 4" />
          {showPlanned && (
            <>
              <line x1={x(plannedN)} x2={x(plannedN)} y1={PAD.top} y2={PAD.top + plotH} stroke="var(--text-muted)" strokeWidth={1.5} strokeDasharray="6 4" />
              <text
                x={x(plannedN)}
                y={PAD.top - 10}
                textAnchor={x(plannedN) > PAD.left + plotW * 0.7 ? "end" : "start"}
                className="fill-text type-caption"
              >
                {plannedN} complete: {percentText(planned.power)}
              </text>
            </>
          )}
          <polyline
            points={curve.map((p) => `${x(p.totalN)},${y(p.power)}`).join(" ")}
            fill="none"
            stroke="var(--series)"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
          />
          {/* Named at the left, where a rising curve is still below it, unless
            * the other dashed line passes there. */}
          <text
            x={crowded ? PAD.left + plotW : PAD.left + 6}
            y={y(target) - 6}
            textAnchor={crowded ? "end" : "start"}
            className="fill-text-muted type-caption"
            {...HALO}
          >
            Target {percentText(target)}
          </text>
          {showPlanned && (
            <circle cx={x(planned.totalN)} cy={y(planned.power)} r={4.5} fill="var(--series)" stroke="var(--surface)" strokeWidth={2} />
          )}
          {point && (
            <g aria-hidden>
              <line x1={x(point.totalN)} x2={x(point.totalN)} y1={PAD.top} y2={PAD.top + plotH} stroke="var(--viz-axis)" strokeWidth={1} />
              <circle cx={x(point.totalN)} cy={y(point.power)} r={4} fill="var(--series)" stroke="var(--surface)" strokeWidth={2} />
            </g>
          )}
        </svg>
      )}
      {point && (
        <div
          aria-hidden
          className="popup-panel pointer-events-none absolute top-0 z-10 flex max-w-64 flex-col px-3 py-2"
          style={{
            left: Math.min(Math.max(0, x(point.totalN) - 80), Math.max(0, width - 168)),
          }}
        >
          <span className="type-label tabular text-text">{percentText(point.power, 1)} power</span>
          <span className="type-caption tabular text-text-muted">
            {point.totalN} complete participants
            {point.ci ? `, 95% interval ${percentText(point.ci[0])} to ${percentText(point.ci[1])}` : ""}
          </span>
        </div>
      )}
    </div>
  );
}
