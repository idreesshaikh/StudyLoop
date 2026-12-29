import { CircleHelp } from "lucide-react";
import { GUIDE } from "@/lib/guide";

/** The guide's page about what is on screen, as "platform/planning/". The server has the guide, or sends the reader to
 * the same page on GitHub. */
export function GuideLink({ page = "" }: { page?: string }) {
  return (
    <a href={GUIDE + page} target="_blank" rel="noreferrer" className="toolbar-control touch-link" aria-label="Guide" title="Guide">
      <CircleHelp aria-hidden />
    </a>
  );
}
