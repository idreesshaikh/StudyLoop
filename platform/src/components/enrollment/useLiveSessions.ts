import { useEffect, useRef, useState } from "react";
import { announce } from "@/lib/announce";
import { count } from "@/lib/sessionReview";
import { studyApi, type LiveSession } from "@/lib/studyApi";

const POLL_MS = 5_000;

/* The sessions the server hears from at the moment, by id. Receiving data
 * shows activity, not that the editor is healthy. A failed check is said as
 * one; it never reads as "nobody is running". */
export function useLiveSessions(studyId: string, active: boolean, onChange: () => void) {
  const [sessions, setSessions] = useState<ReadonlyMap<string, LiveSession>>(new Map());
  const [failed, setFailed] = useState(false);
  const changed = useRef(onChange);
  changed.current = onChange;

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    /** The last answer, to say what changed once. */
    let before: ReadonlyMap<string, LiveSession> | null = null;
    const poll = () =>
      void studyApi.live(studyId).then(
        (doc) => {
          if (cancelled) return;
          const now = new Map(doc.sessions.map((s) => [s.sessionId, s]));
          if (before) {
            const news = doc.sessions.flatMap((s) => {
              const last = before!.get(s.sessionId);
              return [
                (!last || s.ended !== last.ended) && `${s.participantId} ${s.ended ? "finished a session" : "started sending data"}.`,
                last && s.missingEvents > last.missingEvents && `${s.participantId}: ${count(s.missingEvents, "event")} missing.`,
              ].filter(Boolean);
            });
            if (news.length) announce(news.join(" "));
            // One that went silent leaves the list without a word.
            if (news.length || [...before.keys()].some((id) => !now.has(id))) changed.current();
          } else if (now.size) changed.current(); // one may have ended since the page read the study
          before = now;
          setSessions(now);
          setFailed(false);
        },
        () => !cancelled && setFailed(true),
      );
    poll();
    const timer = setInterval(poll, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [studyId, active]);

  return { sessions, failed };
}
