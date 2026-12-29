import { useId } from "react";
import { Link } from "react-router-dom";
import { cn } from "@/lib/cn";
import { inOneLine, recordingProblems } from "@/lib/sessionReview";
import type { MeasureCheck, SessionStatus, StudyStatusDoc } from "@/lib/studyApi";

/** What the check of a measure came to, and a line about it. */
function verdict(check: MeasureCheck | undefined, pilots: boolean): [string, string?] {
  if (!check) return ["Not a planned measure", "Report what you find here as exploratory."];
  const { status, checkedUnits: all, observedUnits: n, pairedParticipants: both } = check;
  if (status === "unverified") return ["Not checked", "StudyLoop can’t tell which recordings this measure needs. Check its data yourself."];
  if (status === "configuration") return ["Recording isn’t set up"];
  if (status === "not-observed")
    return check.producer === "studygaze"
      ? ["No StudyGaze sessions yet", "StudyGaze records this measure. Import its sessions in Run."]
      : ["No StudyCode sessions yet", "StudyCode records this measure in VS Code."];
  const note = [
    both !== null && `${both} ${both === 1 ? "participant is" : "participants are"} complete in all their conditions.`,
    pilots && "Pilots are checked too.",
  ].filter(Boolean).join(" ");
  return [`Recorded in ${!n ? "no session" : n < all ? `${n} of ${all} sessions` : "every session"}`, note];
}

/* Beside a measure's chart: which sessions recorded all it needs, and what to do about the others. */
export function MeasureSessions({
  check,
  sessions,
  status,
  pilots,
}: {
  /** Absent for a measure the protocol doesn't have. */
  check: MeasureCheck | undefined;
  /** In the order they started, each participant's together. */
  sessions: SessionStatus[];
  status: StudyStatusDoc;
  pilots: boolean;
}) {
  const headingId = useId();
  const [title, note] = verdict(check, pilots);
  /* All is well: said quietly. */
  const complete = Boolean(check?.observedUnits) && check?.observedUnits === check?.checkedUnits;
  /* "P13, session 1", numbered as in Run. */
  const nameOf = (id: string) => {
    const session = sessions.find((s) => s.sessionId === id);
    if (!session) return id;
    const own = sessions.filter((s) => s.participantId === session.participantId);
    return Math.max(own.length, status.plannedSessionsPerParticipant) > 1 ? `${session.participantId}, session ${own.indexOf(session) + 1}` : session.participantId;
  };
  /* A session whose events have a problem says which, as in Run; the others share what is missing. */
  const issues = (check && check.status !== "unverified" ? check.issues : []).flatMap((issue) =>
    issue.code !== "integrity" ? [{ ...issue, text: `${issue.message} ${issue.action}` }] : issue.sessionIds.map((id, i) => {
      const session = sessions.find((s) => s.sessionId === id);
      const problems = session ? recordingProblems(session, status) : [];
      const last = i === issue.sessionIds.length - 1;
      return { code: id, units: last ? issue.units - i : 1, sessionIds: [id], text: problems.length ? `${inOneLine(problems)}.` : issue.message };
    }));
  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-5 self-start pt-5 [overflow-wrap:anywhere]">
      <div className="flex flex-col gap-1">
        <h3 id={headingId} className={complete ? "type-note text-text-muted" : cn("type-subhead", check?.status === "missing" || check?.status === "configuration" ? "text-critical" : "text-text")}>
          {title}
        </h3>
        {note && <p className="type-note text-text-muted">{note}</p>}
      </div>
      {issues.map((issue) => (
        <div key={issue.code} className="flex flex-col gap-1 type-note">
          {issue.sessionIds.length > 0 && (
            <p className="flex flex-wrap gap-x-4 gap-y-1">
              {issue.sessionIds.map((id) => (
                <Link key={id} to={{ search: `?tab=run&session=${encodeURIComponent(id)}` }} className="link">
                  {nameOf(id)}
                </Link>
              ))}
              {issue.units > issue.sessionIds.length && <span className="text-text-muted">and {issue.units - issue.sessionIds.length} more</span>}
            </p>
          )}
          <p className="text-text">{issue.text}</p>
        </div>
      ))}
    </section>
  );
}
