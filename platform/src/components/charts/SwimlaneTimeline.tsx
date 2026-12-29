import { useMemo, useState, type PointerEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/notice";
import { Pagination, paginate } from "@/components/ui/pagination";
import { cn } from "@/lib/cn";
import { studyApi } from "@/lib/studyApi";
import { plainErrorMessage } from "@/lib/uiText";
import { useAsync } from "@/lib/useAsync";
import {
  AI_USE,
  assembleLanes,
  checkLabel,
  checkAdvice,
  compareEvents,
  durationWords,
  elapsedLabel,
  eventLabel,
  laneLabel,
  sessionClock,
  startedLabel,
  type EventRow,
  type Lane,
  type SessionClock,
} from "@/lib/timeline";
import { NARROW_CHART, useChartWidth } from "./useChartWidth";
import { Scroller } from "./Scroller";

/* One session on one clock: time since it started. Each source has a lane of
 * bars, as high as it recorded much, and AI use has a lane of dots; the table
 * lists every event. StudyGaze draws its timeline the same way. */

const LANE_H = 16;
const LANE_GAP = 10;
/* Narrow charts put each lane's name on its own line above the lane. */
const LABEL_H = 20;
const AXIS_H = 24;
/** From one bar to the next. */
const PITCH = 3;
/** How far from an event the pointer still reads it. */
const REACH = 8;
const EVENTS_PER_PAGE = 50;

/* The axis counts whole minutes, as StudyGaze's does. */
const MINUTE = 60_000;
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120];

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

export function SwimlaneTimeline({
  sessionId,
  studyId,
  sources,
  began,
}: {
  sessionId: string;
  studyId: string;
  /** How many sources recorded something: the timeline's place is kept while it loads. */
  sources: number;
  /** When the session began and how long it took, for a recorder that says so. */
  began?: { at: string | null; minutes: number | null };
}) {
  const { data: events, error, reload } = useAsync(() => studyApi.sessionEvents(studyId, sessionId), [studyId, sessionId]);
  /** What is under the pointer, in words. */
  const [read, setRead] = useState("");
  const lanes = useMemo(() => assembleLanes(events ?? []), [events]);
  const clock = useMemo(() => sessionClock(events ?? [], began), [events, began?.at, began?.minutes]);
  const checks = useMemo(() => [...new Set((events ?? []).flatMap((ev) => ev.flags))].sort(), [events]);

  if (error)
    return (
      <Notice kind="problem" onRetry={reload}>
        The timeline couldn’t be loaded. {plainErrorMessage(error, "Check your connection and try again.")}
      </Notice>
    );
  return (
    <div className="flex min-w-0 shrink-0 flex-col gap-3">
      <div className="flex items-center justify-between gap-x-4">
        <h4 className="flex min-w-0 items-baseline gap-2 type-subhead text-text">
          Timeline{" "}
          <span role={events ? undefined : "status"} className={cn("truncate type-caption font-normal tabular text-text-muted", !events && "loading")}>
            {!events ? "Loading…" : read || (clock.span ? durationWords(clock.span) : "")}
          </span>
        </h4>
        {events && events.length > 0 && <AllEvents events={events} clock={clock} />}
      </div>
      {/* Room for every source, AI use and the times, so what follows stays where it is as events arrive. */}
      <div className="grid" style={{ minHeight: (sources + 1) * (LANE_H + LANE_GAP) + AXIS_H }}>
        {events?.length === 0 && <p className="type-note text-text-muted">No events were recorded in this session.</p>}
        {events && events.length > 0 && (
          <ChartTimeline lanes={lanes} clock={clock} onRead={setRead} />
        )}
      </div>
      {checks.length > 0 && (
        <ul className="flex flex-col gap-1 type-note text-text">
          {checks.map((flag) => (
            <li key={flag} className="flex items-start gap-2">
              {/* The same bar as in the chart. */}
              <svg viewBox="0 0 12 16" className="mt-0.5 h-4 w-3 shrink-0" aria-hidden><path d="M6 0V16" stroke="var(--critical)" strokeWidth={2} /></svg>
              <span>
                <span className="font-medium">{checkLabel(flag)}:</span> {checkAdvice(flag)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {clock.closed > 0 && (
        <p className="type-note text-text">
          VS Code was closed for {durationWords(clock.closed)} during this session, then the participant resumed it. That
          time isn’t part of the times shown.
        </p>
      )}
      {clock.unexplained > 0 && !clock.clockChanged && (
        <p className="type-note text-text">
          About {durationWords(clock.unexplained)} of this session passed without being timed. The computer probably slept, or its
          clock was changed. That time isn’t part of the times shown.
        </p>
      )}
      {clock.clockChanged && (
        <p className="type-note text-text">
          The computer’s clock changed during this session.{" "}
          {clock.steady
            ? "Times and order come from the session’s own steady clock, so they are unaffected."
            : "This recorder has no steady clock, so some times may be out of place. Each source’s own order is kept."}
        </p>
      )}
    </div>
  );
}

function ChartTimeline({ lanes, clock, onRead }: { lanes: Lane[]; clock: SessionClock; onRead: (words: string) => void }) {
  const { ref, width } = useChartWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const narrow = width < NARROW_CHART;

  // Beside the lanes, their names start on the page's own edge; about 7px a letter at this size.
  const left = narrow ? 0 : Math.max(...lanes.map((lane) => lane.label.length)) * 7 + 20;
  const right = narrow ? 0 : 56;
  const plotW = Math.max(40, width - left - right);
  const rowH = (narrow ? LABEL_H : 0) + LANE_H + LANE_GAP;
  const axisY = lanes.length * rowH;

  const target = narrow ? 3 : 6;
  const minutes = clock.span / MINUTE;
  const step = STEPS.find((s) => s >= minutes / target) ?? Math.ceil(minutes / target / 60) * 60;
  const span = Math.max(clock.span, 1000);
  const ticks = Array.from({ length: Math.floor(minutes / step) + 1 }, (_, i) => i * step);
  const x = (ms: number) => left + (Math.min(Math.max(ms, 0), span) / span) * plotW;

  /** One path of bars: how much was recorded then, against the lane's busiest moment. */
  const bars = (events: EventRow[], top: number) => {
    const bins = new Map<number, number>();
    for (const ev of events) {
      const bin = Math.min(Math.floor((x(clock.elapsed(ev)) - left) / PITCH), Math.floor(plotW / PITCH) - 1);
      bins.set(bin, (bins.get(bin) ?? 0) + 1);
    }
    const peak = Math.max(...bins.values());
    return [...bins].map(([bin, n]) => `M${left + (bin + 0.5) * PITCH} ${top + LANE_H}v${-LANE_H * (0.25 + (0.75 * n) / peak)}`).join("");
  };
  const checks = (events: EventRow[], top: number) => events.map((ev) => `M${Math.min(Math.max(x(clock.elapsed(ev)), left + 1), left + plotW - 1)} ${top}v${LANE_H}`).join("");

  const point = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const px = Math.min(Math.max(event.clientX - box.left, left), left + plotW);
    const lane = lanes[Math.floor((event.clientY - box.top) / rowH)];
    let nearest: EventRow | undefined;
    let away = REACH;
    for (const ev of lane?.events ?? []) {
      const distance = Math.abs(x(clock.elapsed(ev)) - px);
      if (distance < away) [nearest, away] = [ev, distance];
    }
    const ms = nearest ? clock.elapsed(nearest) : ((px - left) / plotW) * span;
    setHover(x(ms));
    onRead([elapsedLabel(ms, false), nearest && eventLabel(nearest), nearest?.flags.map(checkLabel).join(", ")].filter(Boolean).join(", "));
  };
  const leave = () => {
    setHover(null);
    onRead("");
  };

  const summary = lanes
    .map((lane) => `${lane.label}, ${plural(lane.events.length, "event")}${lane.flagged ? `, ${lane.flagged} with a problem` : ""}`)
    .join("; ");

  return (
    <div ref={ref} className="min-w-0">
      <svg
        width={width}
        height={axisY + AXIS_H}
        viewBox={`0 0 ${width} ${axisY + AXIS_H}`}
        className="block max-w-full overflow-visible type-caption"
        role="img"
        aria-label={`Timeline: ${summary}. ${durationWords(clock.span)} in all. All events lists each one.`}
        onPointerMove={point}
        onPointerDown={point}
        onPointerLeave={leave}
      >
        <rect width={width} height={axisY} fill="transparent" />
        {lanes.map((lane, index) => {
          const top = index * rowH + (narrow ? LABEL_H : 0);
          const mid = top + LANE_H / 2;
          const words = narrow ? { y: top - 6 } : { y: mid, dominantBaseline: "central" as const };
          const ai = lane.source === AI_USE;
          return (
            <g key={lane.source}>
              <text x={0} {...words} className="fill-text">{lane.label}</text>
              <text x={width} {...words} textAnchor="end" className="tabular fill-text-muted">{lane.events.length.toLocaleString()}</text>
              {!ai && <rect x={left} y={top} width={plotW} height={LANE_H} rx={2} fill="var(--fill)" />}
              {ai ? lane.events.map((ev) => {
                const cx = x(clock.elapsed(ev));
                const wrong = ev.flags.length > 0 && "var(--critical)";
                return ev.type === "tool_call"
                  ? <path key={`${ev.seq}-${ev.ts}`} d={`M${cx} ${top + 2}v${LANE_H - 4}`} stroke={wrong || "var(--mark)"} />
                  : <circle key={`${ev.seq}-${ev.ts}`} cx={cx} cy={mid} r={4} fill={wrong || "var(--accent)"} />;
              }) : (
                <>
                  <path d={bars(lane.events.filter((ev) => !ev.flags.length), top)} stroke="var(--mark)" strokeWidth={PITCH - 1} />
                  <path d={checks(lane.events.filter((ev) => ev.flags.length > 0), top)} stroke="var(--critical)" strokeWidth={PITCH - 1} />
                </>
              )}
            </g>
          );
        })}
        {ticks.map((t) => (
          <text key={t} x={x(t * MINUTE)} y={axisY + 12} textAnchor={t === 0 ? "start" : x(t * MINUTE) > left + plotW - 16 ? "end" : "middle"} className="tabular fill-text-muted">
            {t === 0 ? "0 min" : t}
          </text>
        ))}
        {hover !== null && <path d={`M${hover} 0V${axisY - LANE_GAP}`} stroke="var(--text-muted)" />}
      </svg>
    </div>
  );
}

/** Every event as a row, in the order they happened. */
function AllEvents({ events, clock }: { events: EventRow[]; clock: SessionClock }) {
  return (
    <Dialog>
      <DialogTrigger asChild><Button variant="plain" size="sm" className="-my-1 -mr-2 px-2">All events</Button></DialogTrigger>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{plural(events.length, "event")}</DialogTitle>
          <DialogDescription>Times are from the start of the session, {startedLabel(clock.start)}.</DialogDescription>
        </DialogHeader>
        <DialogBody><EventTable events={events} clock={clock} /></DialogBody>
      </DialogContent>
    </Dialog>
  );
}

function EventTable({ events, clock }: { events: EventRow[]; clock: SessionClock }) {
  const [page, setPage] = useState(0);
  const ordered = useMemo(() => [...events].sort(compareEvents(clock)), [events, clock]);
  const slice = paginate(ordered, page, EVENTS_PER_PAGE);
  const anyChecks = events.some((ev) => ev.flags.length > 0);
  return (
    <div className="flex min-w-0 flex-col">
      <Scroller label="Events in this session">
        <table className="w-full type-body">
          <caption className="sr-only">Events in this session, in order</caption>
          <thead>
            <tr className="border-b border-border text-left">
              <th scope="col" className="py-2 pr-4 type-caption font-medium text-text-muted">Time</th>
              <th scope="col" className="py-2 pr-4 type-caption font-medium text-text-muted">Event</th>
              <th scope="col" className="py-2 pr-4 type-caption font-medium text-text-muted">Source</th>
              {anyChecks && <th scope="col" className="py-2 type-caption font-medium text-text-muted">Check</th>}
            </tr>
          </thead>
          <tbody>
            {slice.rows.map((ev) => (
              <tr key={`${ev.source}-${ev.seq}-${ev.ts}`} className="border-b border-border align-baseline last:border-b-0">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-text">
                  <time dateTime={ev.ts} className="tabular">{elapsedLabel(clock.elapsed(ev))}</time>
                </th>
                <td className="py-2 pr-4 text-text">
                  {eventLabel(ev)}
                </td>
                <td className="py-2 pr-4 text-text-muted">{laneLabel(ev.source)}</td>
                {anyChecks && (
                  <td className="py-2 text-text">{ev.flags.map(checkLabel).join(", ")}</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </Scroller>
      <Pagination {...slice} label="Events" onChange={setPage} />
    </div>
  );
}
