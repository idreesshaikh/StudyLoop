import { TriangleAlert } from "lucide-react";
import { ItemList } from "@/components/shell/ItemList";
import { whenLabel } from "@/lib/dates";
import { STATE_WORDS, conditionWords, line, matchesSearch, type StudySession } from "@/lib/studySessions";

/** Below this many sessions a search only gets in the way. */
const SEARCH_FROM = 9;

/* The study's sessions, as StudyGaze lists them in its sidebar. */
export function SessionList({
  rows,
  compared,
  selected,
  onSelect,
  onFound,
}: {
  rows: StudySession[];
  /** The study has several conditions, so a session's own says something. */
  compared: boolean;
  selected?: string;
  onSelect: (row: StudySession) => void;
  onFound: (row: StudySession) => void;
}) {
  return (
    <ItemList
      groups={[{ label: "Sessions", items: rows }]}
      noun="session"
      keyOf={(row) => row.key}
      matches={matchesSearch}
      searchable={rows.length >= SEARCH_FROM}
      selected={selected}
      onSelect={onSelect}
      onFound={onFound}
    >
      {(row) => (
        <span className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2">
          <span className="truncate type-body text-text">
            <span className="font-medium">{row.participantId}</span>
            {row.several && <span className="text-text-muted"> Session {row.position}</span>}
          </span>
          {row.problem && <TriangleAlert role="img" aria-label="Needs a look" className="size-3.5 text-text-muted" />}
          <span className="col-span-2 truncate type-caption text-text-muted">
            {line(row.pilot && "pilot", row.excluded && "excluded", compared && conditionWords(row), STATE_WORDS[row.state] || whenLabel(row.session?.startedAt))}
          </span>
        </span>
      )}
    </ItemList>
  );
}
