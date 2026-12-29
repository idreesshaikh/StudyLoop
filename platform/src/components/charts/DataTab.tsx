import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link } from "react-router-dom";
import { MetricStrip } from "./MetricStrip";
import { AnalysisPlan } from "./AnalysisPlan";
import { MeasureSessions } from "./MeasureSessions";
import { Surface } from "@/components/shell/Surface";
import { EmptyState } from "@/components/shell/EmptyState";
import { NoProtocol } from "@/components/shell/NoProtocol";
import { PageHeader } from "@/components/shell/PageHeader";
import { Button } from "@/components/ui/button";
import { Loading, Notice } from "@/components/ui/notice";
import { relates } from "@/lib/manualProtocol";
import { eventTypes } from "@/lib/metricRegistry";
import { studyApi, type DatasetRow, type MeasureCheck, type PlannedTest, type SessionStatus, type StudyStatusDoc } from "@/lib/studyApi";
import { plannerApi, type PlannerProtocol, type SessionDecision } from "@/lib/plannerApi";
import { announce } from "@/lib/announce";
import { timeLabel } from "@/lib/dates";
import { count } from "@/lib/sessionReview";
import { plainErrorMessage } from "@/lib/uiText";

/* Data: what the recorded sessions show, compared by condition, and how the
 * protocol plans to test it. The sessions themselves are on Run. */

const EVERYONE = ["All participants"];
/** The groups of people who work under several conditions (`MetricStrip`). */
const groupsIn = ({ participants, conditions, factors }: PlannerProtocol) =>
  participants.secondFactor === "between-subjects" ? factors?.[1] : participants.design === "within-subjects" && conditions.length > 1 ? EVERYONE : undefined;

/** The measure that the study relates the others to. */
const relatedTo = (protocol: PlannerProtocol) =>
  relates(protocol) ? protocol.measures?.flatMap((m) => (typeof m !== "string" && m.id === protocol.mainMeasure ? m.construct : []))[0] : undefined;

/* While Data is on screen and the window is visible it refreshes quietly
 * this often, and again whenever it comes back. */
const REFRESH_EVERY = 25_000;
const OFFLINE = "Check your connection and try again.";

interface DataSnapshot {
  status: StudyStatusDoc;
  rows: DatasetRow[];
  /** Which sessions recorded each measure of the protocol. */
  checks: MeasureCheck[];
  tests: PlannedTest[];
  protocol: PlannerProtocol | null;
  decisions: Record<string, SessionDecision>;
  /** What the sessions, decisions and protocol looked like; everything else
   * is fetched again only when it changes. */
  signature: string;
}

const natural = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

function signatureOf(status: StudyStatusDoc, decisions: Record<string, SessionDecision>, protocol: PlannerProtocol | null): string {
  return JSON.stringify([
    protocol,
    status.conditions,
    status.sessions.map((s) => [s.sessionId, s.events, s.metricRows, s.lastReceivedAt, s.flaggedEvents, s.missingEvents]),
    Object.entries(decisions).map(([id, d]) => [id, d.updatedAt]),
  ]);
}

const startOf = (s: SessionStatus) => (s.startedAt && Date.parse(s.startedAt)) || Infinity;

/** Participants in natural order, each one's sessions in the order they
 * started. A session id says nothing about when. */
const byStart = (a: SessionStatus, b: SessionStatus) => {
  const [x, y] = [startOf(a), startOf(b)];
  return natural.compare(a.participantId, b.participantId) || (x === y ? natural.compare(a.sessionId, b.sessionId) : x - y);
};

export function DataTab({
  studyId,
  active = true,
  hasProtocol,
}: {
  studyId: string;
  /** Whether this section is on screen; it stays mounted while it is not. */
  active?: boolean;
  hasProtocol: boolean;
}) {
  const [snapshot, setSnapshot] = useState<DataSnapshot | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const generation = useRef(0);
  const current = useRef<DataSnapshot | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  const load = useCallback(
    async (mode: "quiet" | "retry") => {
      const version = ++generation.current;
      if (mode === "retry") setRetrying(true);
      try {
        const [status, plan] = await Promise.all([studyApi.status(studyId), plannerApi.load(studyId)]);
        const signature = signatureOf(status, plan.decisions, plan.protocol);
        const prior = current.current;
        const { rows, checks, tests } =
          prior?.signature === signature
            ? prior
            : await Promise.all([
                studyApi.dataset(studyId, eventTypes(plan.protocol?.measures, plan.protocol?.instruments?.surveys)),
                studyApi.outcomeChecks(studyId),
                studyApi.analysisPlan(studyId),
              ]).then(([data, report, tests]) => ({ rows: data.rows, checks: report.outcomes, tests }));
        if (generation.current !== version) return;
        const next: DataSnapshot = { status, rows, checks, tests, protocol: plan.protocol, decisions: plan.decisions, signature };
        current.current = next;
        flushSync(() => {
          setSnapshot(next);
          setUpdatedAt(new Date());
          setLoadError(null);
          setRefreshError(null);
        });
        if (mode === "retry") {
          announce("Data updated");
          // The notice and its button are gone; carry on from the heading.
          headingRef.current?.focus();
        }
      } catch (e) {
        if (generation.current !== version) return;
        const message = plainErrorMessage(e, OFFLINE);
        // A failed refresh never removes what is already on screen.
        if (current.current) setRefreshError(message);
        else setLoadError(message);
      } finally {
        if (generation.current === version) setRetrying(false);
      }
    },
    [studyId],
  );

  useEffect(() => {
    if (!hasProtocol || !active) return;
    void load("quiet");
    const refresh = () => {
      if (document.visibilityState === "visible") void load("quiet");
    };
    const timer = setInterval(refresh, REFRESH_EVERY);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [active, hasProtocol, load]);
  useEffect(() => () => void generation.current++, []);

  const status = snapshot?.status ?? null;

  const sessions = useMemo(() => [...(status?.sessions ?? [])].sort(byStart), [status]);
  const measurementRows = useMemo(
    () => (snapshot?.rows ?? []).filter((r) => !r.pilot && r.inclusionDecision !== "exclude"),
    [snapshot],
  );

  if (!hasProtocol)
    return (
      <NoProtocol page="Data" line="Apply a protocol to measure what participants do." />
    );

  const decisions = Object.values(snapshot?.decisions ?? {});
  const pilots = decisions.filter((d) => d.pilot).length;
  const excluded = decisions.filter((d) => !d.pilot && d.decision === "exclude").length;
  const left = pilots + excluded;
  /* Every measure was recorded in every session, so there is nothing to say beside any of them. */
  const complete = Boolean(snapshot?.checks.length) && snapshot!.checks.every((check) => check.observedUnits && check.observedUnits === check.checkedUnits && !check.issues.length);
  const leftOut = [pilots && count(pilots, "pilot"), excluded && count(excluded, "excluded session")].filter(Boolean).join(" and ");

  return (
    <Surface label="Data">
      <PageHeader
        headingRef={headingRef}
        title="Measurements"
        note={
          sessions.length > 0 && left > 0 ? (
            <span>
              {leftOut} {left === 1 ? "is" : "are"} left out. <Link to={{ search: "?tab=run" }} className="link">Change this in Run</Link>
            </span>
          ) : undefined
        }
      />
      {refreshError && snapshot && (
        <Notice kind="offline" onRetry={() => void load("retry")} retrying={retrying}>
          Couldn’t refresh{updatedAt ? `. Showing data from ${timeLabel(updatedAt)}` : ""}. {refreshError}
        </Notice>
      )}
      {!snapshot && loadError && (
        <Notice kind="problem" onRetry={() => void load("retry")} retrying={retrying}>
          This study’s data couldn’t be loaded. {loadError}
        </Notice>
      )}
      {!snapshot && !loadError && <Loading>Loading the study’s data…</Loading>}
      {snapshot && (sessions.length === 0 ? (
        <EmptyState
          className="sheet"
          line="No sessions yet. Measurements appear here once a participant’s session is recorded."
          action={
            <Button asChild variant="secondary">
              <Link to={{ search: "?tab=run" }}>Open Run</Link>
            </Button>
          }
        />
      ) : (
        <section aria-label="Measurements" className="@container">
          <MetricStrip
            rows={measurementRows}
            conditions={status?.conditions ?? []}
            groups={snapshot.protocol ? groupsIn(snapshot.protocol) : undefined}
            twoFactors={Boolean(snapshot.protocol?.factors)}
            main={snapshot.protocol ? relatedTo(snapshot.protocol) : undefined}
            measures={snapshot.protocol?.measures}
            surveys={snapshot.protocol?.instruments?.surveys}
            beside={complete ? undefined : (construct) => (
              <MeasureSessions
                check={snapshot.checks.find((check) => check.outcome === construct)}
                sessions={sessions}
                status={snapshot.status}
                pilots={pilots > 0}
              />
            )}
          />
        </section>
      ))}
      {snapshot && (
        <AnalysisPlan
          studyId={studyId}
          state={snapshot.signature}
          rows={snapshot.tests}
          counted={sessions.length - left}
          planned={snapshot.status.plannedParticipants * snapshot.status.plannedSessionsPerParticipant}
        />
      )}
    </Surface>
  );
}
