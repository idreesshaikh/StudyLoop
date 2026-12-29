import { Fragment, useEffect, useId, useState, type ReactNode } from "react";
import { Check, CircleAlert } from "lucide-react";
import { SwimlaneTimeline } from "@/components/charts/SwimlaneTimeline";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { announce } from "@/lib/announce";
import { cn } from "@/lib/cn";
import { timeLabel, whenLabel } from "@/lib/dates";
import { plannerApi, type AuditResult, type SessionDecision } from "@/lib/plannerApi";
import { inclusionOf, isAutomatic, type Inclusion, type SessionReview } from "@/lib/sessionReview";
import type { LiveSession, SessionStatus } from "@/lib/studyApi";
import { STATE_WORDS, conditionWords, line, type StudySession } from "@/lib/studySessions";
import { captureTokenLabel, plainErrorMessage } from "@/lib/uiText";
import { ImportRecordings, RecordingWhere } from "./ImportRecordings";

/** Beyond this a running session has gone quiet: the extension sends every 5 seconds. */
const QUIET_MS = 30_000;

/* The session chosen in the list: who and under what, what is wrong with it if
 * anything, its timeline, and whether it counts. The name, the timeline and the
 * decision stand in the same place for every session. */
export function SessionPane({
  studyId,
  row,
  compared,
  review,
  live,
  audit,
  auditError,
  onRetryAudit,
  decision,
  draft,
  others,
  canImport,
  menu,
  planned,
  onDraft,
  onDecided,
  onImported,
}: {
  studyId: string;
  row: StudySession;
  /** The study has several conditions, so a session's own says something. */
  compared: boolean;
  review?: SessionReview;
  /** What the server hears from it at the moment. */
  live?: LiveSession;
  audit: AuditResult | null;
  /** Why this session couldn't be checked for AI use, if that failed. */
  auditError: string;
  onRetryAudit: () => void;
  decision?: SessionDecision;
  /** What was typed for this session and not saved yet. */
  draft?: DecisionDraft;
  /** This participant's other sessions that are still in the analysis. */
  others: string[];
  /** Whether a participant could still send the events that never arrived. */
  canImport: boolean;
  menu: ReactNode;
  /** What stands here until there is a recording. */
  planned: ReactNode;
  onDraft: (draft: DecisionDraft | undefined) => void;
  onDecided: (sessionId: string, decision: SessionDecision) => void;
  onImported: () => void;
}) {
  const { session } = row;
  /* As in the list, then the task. */
  const about = line(
    (row.pilot || inclusionOf(decision) === "pilot") && "pilot",
    row.excluded && "excluded",
    compared && conditionWords(row),
    session?.recorded?.place,
    row.state === "running" ? STATE_WORDS.running : whenLabel(session?.startedAt),
    row.task || (session?.taskId && taskLabel(session.taskId)),
  );
  const quietFor = live ? Date.now() - Date.parse(live.lastReceivedAt) : 0;
  const words = row.problem || (live && (quietFor > QUIET_MS ? `Nothing received since ${timeLabel(live.lastReceivedAt)}` : "Receiving data")) || review?.quiet;
  return (
    <section aria-labelledby="open-session open-session-about" className="flex min-h-0 min-w-0 flex-1 flex-col">
      <header className="flex shrink-0 items-start justify-between gap-x-4 px-4 pb-4 pt-5 sm:px-6">
        <div className="flex min-w-0 flex-col">
          <h3 id="open-session" tabIndex={-1} className="type-section text-text [overflow-wrap:anywhere]">
            {row.participantId}{row.several && <span className="font-normal text-text-muted"> Session {row.position}</span>}
          </h3>
          <p id="open-session-about" dir="auto" className="type-body text-text-muted">{about}</p>
          {/* Its line is kept when there is nothing to say, so the timeline never moves. */}
          {session && <p className={cn("min-h-[1lh] type-body", row.problem ? "text-critical" : "text-text-muted")}>{words}</p>}
        </div>
        {menu && <div className="-mr-2 shrink-0">{menu}</div>}
      </header>
      {session && review ? (
        <>
          <div role="region" aria-label="About this session" tabIndex={0} className="scroll-region flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-4 pb-5 sm:px-6 short:overflow-visible">
            <SwimlaneTimeline key={session.sessionId} sessionId={session.sessionId} studyId={studyId} sources={Object.keys(session.sourceCounts ?? {}).length} began={session.recorded && { at: session.startedAt, minutes: session.recorded.durationMinutes }} />
            {session.recorded && <Recorded recorded={session.recorded} />}
            {auditError && (
              <Notice kind="offline" className="shrink-0" onRetry={onRetryAudit}>
                {audit ? "The check for AI use couldn’t be updated, so it may be out of date." : "The check for AI use couldn’t be loaded."} {auditError}
              </Notice>
            )}
            {review.reasons.length > 0 && (
              <div className="flex max-w-reading flex-col gap-2 type-note text-text">
                {review.reasons.map((reason) => <p key={reason}>{reason}</p>)}
                {audit && review.checked && <Limits audit={audit} />}
              </div>
            )}
            {canImport && session.missingEvents > 0 && (
              <div className="flex max-w-reading flex-col items-start gap-2 type-note text-text">
                <p>
                  StudyCode keeps its own copy of every event. Ask the participant for this session’s file; importing it
                  adds only the events that never arrived.
                </p>
                <div className="flex flex-wrap items-center gap-x-1">
                  <ImportRecordings studyId={studyId} onImported={onImported} label="Import file…" inputLabel="This session’s file" />
                  <RecordingWhere session={session} />
                </div>
              </div>
            )}
          </div>
          <footer className="shrink-0 border-t border-border px-4 py-4 sm:px-6">
              <DecisionForm
                key={session.sessionId}
                studyId={studyId}
                sessionId={session.sessionId}
                name={row.several ? `${row.participantId}, session ${row.position}` : row.participantId}
                participant={row.participantId}
                others={others}
                decision={decision}
                draft={draft}
                onDraft={onDraft}
                onDecided={onDecided}
              />
          </footer>
        </>
      ) : planned}
    </section>
  );
}

/** What StudyGaze measured, under the names it has there. */
function Recorded({ recorded: r }: { recorded: NonNullable<SessionStatus["recorded"]> }) {
  const degrees = (value: number | null, when: string) => value !== null && `${value.toFixed(2)}° ${when}`;
  const rows = [
    ["Eye tracking", r.gazeLossPct !== null && `${r.gazeLossPct.toFixed(1)}% lost`],
    ["Accuracy", line(degrees(r.calibrationAccuracyDeg, "before"), degrees(r.validationAccuracyDeg, "after"))],
    ["Fixations", r.fixations !== null && line(r.fixations.toLocaleString(), r.fixationMedianMs !== null && `median ${Math.round(r.fixationMedianMs)} ms`)],
  ].filter(([, value]) => value);
  return rows.length > 0 && (
    <dl className="grid shrink-0 grid-cols-[max-content_1fr] gap-x-6 gap-y-1 type-body">
      {rows.map(([name, value]) => (
        <Fragment key={String(name)}><dt className="text-text-muted">{name}</dt><dd className="tabular text-text">{value}</dd></Fragment>
      ))}
    </dl>
  );
}

/** "task-b" reads "Task B". */
function taskLabel(id: string): string {
  return captureTokenLabel(id).replace(/ ([a-z0-9])$/i, (_, letter: string) => ` ${letter.toUpperCase()}`);
}

/** What the check for AI use can't cover, for whoever asks. */
function Limits({ audit }: { audit: AuditResult }) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button type="button" className="link w-fit shrink-0 text-left type-note">
          What the recording can’t see
        </button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>What the recording can’t see</DialogTitle>
          <DialogDescription>
            Accepted inline suggestions and agent activity are reasons to look at a session. Suggestion requests, bulk
            edits and pastes are ambiguous.
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="flex flex-col gap-3 type-body text-text">
            <ul className="flex list-disc flex-col gap-1.5 pl-5">
              {audit.blindSpots.map((spot) => <li key={spot}>{spot}</li>)}
            </ul>
            <p className="text-text-muted">Error rates: {audit.accuracy}</p>
          </div>
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}

function savedBy(decision: SessionDecision): string {
  if (isAutomatic(decision)) return decision.reason;
  const who = !decision.decidedBy || decision.decidedBy === "local" ? "you" : decision.decidedBy;
  const when = whenLabel(decision.updatedAt);
  return `Saved by ${who}${when && `, ${when}`}.`;
}

export type DecisionDraft = { inclusion: Inclusion; reason: string };

function DecisionForm({
  studyId,
  sessionId,
  name,
  participant,
  others,
  decision,
  draft: typed,
  onDraft,
  onDecided,
}: {
  studyId: string;
  sessionId: string;
  name: string;
  participant: string;
  others: string[];
  decision?: SessionDecision;
  draft?: DecisionDraft;
  onDraft: (draft: DecisionDraft | undefined) => void;
  onDecided: (sessionId: string, decision: SessionDecision) => void;
}) {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [problem, setProblem] = useState<{ text: string; reason?: boolean } | null>(null);
  const draft: DecisionDraft = typed ?? { inclusion: inclusionOf(decision), reason: decision && !isAutomatic(decision) ? decision.reason : "" };
  useEffect(() => {
    if (draft.reason.trim()) setProblem((now) => (now?.reason ? null : now));
  }, [draft.reason]);
  const save = async (sessions: string[], { inclusion, reason }: DecisionDraft, said: string) => {
    setBusy(true);
    setProblem(null);
    try {
      const pilot = inclusion === "pilot";
      for (const session of sessions)
        onDecided(session, await plannerApi.annotate(studyId, session, { pilot, decision: pilot ? "undecided" : inclusion, reason: reason.trim() }));
      onDraft(undefined);
      setSaved(true);
      announce(said);
    } catch (err) {
      setProblem({ text: plainErrorMessage(err, "The decision couldn’t be saved. Try again.") });
    } finally {
      setBusy(false);
    }
  };
  const change = (next: Partial<DecisionDraft>) => {
    setSaved(false);
    onDraft({ ...draft, ...next });
  };

  return (
    <form
      noValidate
      className="flex flex-col gap-2"
      aria-label={`Decision for ${name}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (!draft.reason.trim()) {
          setProblem({ text: "Write why, so others can follow it.", reason: true });
          document.getElementById(`${id}-reason`)?.focus();
          return;
        }
        void save([sessionId], draft, `Decision saved for ${name}`);
      }}
    >
      <div className="grid gap-x-3 gap-y-3 sm:grid-cols-[9rem_minmax(0,1fr)_auto] sm:items-end">
        <div className="field">
          <Label htmlFor={`${id}-inclusion`}>In the analysis</Label>
          <Select
            id={`${id}-inclusion`}
            value={draft.inclusion}
            disabled={busy}
            options={[
              { value: "undecided", label: "Undecided" },
              { value: "include", label: "Include" },
              { value: "exclude", label: "Exclude" },
              { value: "pilot", label: "Pilot" },
            ]}
            onValueChange={(value) => change({ inclusion: value as Inclusion })}
          />
        </div>
        <div className="field">
          <Label htmlFor={`${id}-reason`}>Reason</Label>
          <Input
            id={`${id}-reason`}
            dir="auto"
            value={draft.reason}
            maxLength={4000}
            readOnly={busy}
            aria-invalid={problem?.reason || undefined}
            aria-describedby={`${id}-note`}
            onChange={(event) => change({ reason: event.target.value })}
          />
        </div>
        <Button type="submit" variant="secondary" busy={busy}>Save decision</Button>
      </div>
      {/* One line for everything there is to say about the decision, so saving never moves anything. */}
      <p id={`${id}-note`} role={problem ? "alert" : undefined} className={cn("flex min-w-0 items-start gap-1.5 type-caption", problem ? "text-critical" : "text-text-muted")}>
        {problem ? (
          <><CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden /><span>{problem.text}</span></>
        ) : saved ? (
          <><Check className="mt-0.5 size-4 shrink-0 text-positive" aria-hidden /><span className="text-text">Saved</span></>
        ) : typed ? "Not saved yet."
        : decision ? savedBy(decision)
        : "This session counts until you exclude it or mark it as a pilot."}
        {!problem && !typed && decision?.decision === "exclude" && others.length > 0 && (
          <span>
            {others.length === 1 ? `${participant}’s other session still counts.` : `${participant}’s ${others.length} other sessions still count.`}{" "}
            <button type="button" className="link" disabled={busy} onClick={() => void save(others, draft, `All sessions of ${participant} excluded`)}>
              {others.length === 1 ? "Exclude it too" : "Exclude them too"}
            </button>
          </span>
        )}
      </p>
    </form>
  );
}
