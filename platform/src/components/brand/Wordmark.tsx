import { Link } from "react-router-dom";
import { StudyLoopMark } from "@/components/brand/StudyLoopMark";

/* The product name as a way home, identical on every screen that shows it. */
export function Wordmark({ to }: { to: string }) {
  return (
    <Link
      to={to}
      aria-label="StudyLoop, home"
      className="-ml-1.5 flex min-w-0 items-center gap-2 justify-self-start rounded-control py-1 pr-2 text-text"
    >
      <StudyLoopMark size={22} className="shrink-0" />
      {/* On the narrowest phones the mark stands alone, so the places beside it fit. */}
      <span className="type-subhead @max-[24.25rem]/bar:hidden">StudyLoop</span>
    </Link>
  );
}
