import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { count } from "@/lib/sessionReview";
import { studyApi, type ImportedRecording, type SessionStatus } from "@/lib/studyApi";
import { inWords, plainErrorMessage } from "@/lib/uiText";

type ImportResult = { file: string; ok: boolean; changed: boolean; text: string };

/** What importing one file did, in a few sentences. */
function importedText(done: ImportedRecording): string {
  if (done.kind === "studygaze")
    return [
      done.added.length > 0 && `${count(done.added.length, "StudyGaze session")} added.`,
      done.updated.length > 0 && `${count(done.updated.length, "session")} updated from a newer export.`,
      done.alreadyHere.length > 0 && `${count(done.alreadyHere.length, "session")} already here.`,
      ...[...new Set(done.leftOut.map(({ reason }) => reason))].map((reason) => {
        const out = done.leftOut.filter((one) => one.reason === reason).map(({ session }) => session);
        return `${inWords(out)} ${out.length === 1 ? "was" : "were"} left out. ${reason}`;
      }),
    ]
      .filter(Boolean)
      .join(" ");
  const unreadable = done.unreadableLines > 0 && `${count(done.unreadableLines, "line")} couldn’t be read.`;
  return [
    done.added > 0
      ? `${count(done.added, "event")} added to ${done.participantId}’s session.`
      : "Nothing new: every event in this file was already here.",
    done.added > 0 && done.alreadyHere > 0 && `${done.alreadyHere.toLocaleString()} were already here.`,
    unreadable,
  ]
    .filter(Boolean)
    .join(" ");
}

/* Recordings added by hand: a participant's own StudyCode file, which fills in events that never arrived, or the
 * sessions StudyGaze exported, which only arrive this way. Importing twice is safe; the server keeps what it has.
 * What came of it opens over the page, so the page itself stays where it was. */
export function ImportRecordings({
  studyId,
  onImported,
  label = "Import recordings…",
  inputLabel = "Recording files",
  disabled,
  primary,
}: {
  studyId: string;
  onImported: () => void;
  label?: string;
  inputLabel?: string;
  disabled?: boolean;
  /** Importing is the page's next step. */
  primary?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const done = useRef<HTMLButtonElement>(null);
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<ImportResult[] | null>(null);

  const upload = async (files: File[]) => {
    setBusy(true);
    const finished: ImportResult[] = [];
    for (const file of files) {
      try {
        const answer = await studyApi.importRecording(studyId, file);
        const changed = answer.kind === "studygaze" ? answer.added.length + answer.updated.length > 0 : answer.added > 0;
        finished.push({ file: file.name, ok: true, changed, text: importedText(answer) });
      } catch (e) {
        finished.push({ file: file.name, ok: false, changed: false, text: plainErrorMessage(e, "The recording couldn’t be imported. Try again.") });
      }
    }
    setBusy(false);
    setResults(finished);
    if (input.current) input.current.value = "";
    if (finished.some((result) => result.changed)) onImported();
  };
  const failed = results?.filter((result) => !result.ok).length ?? 0;
  const title = !results ? "" : failed === results.length ? "Nothing imported" : failed ? `${results.length - failed} of ${count(results.length, "file")} imported` : `${count(results.length, "file")} imported`;

  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        accept=".jsonl,.json,application/x-ndjson,application/jsonl,application/json"
        className="sr-only"
        tabIndex={-1}
        aria-label={inputLabel}
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          if (files.length) void upload(files);
        }}
      />
      <Button
        variant={primary ? "default" : "secondary"}
        busy={busy}
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        {label}
      </Button>
      <Dialog open={results !== null} onOpenChange={(open) => !open && setResults(null)}>
        <DialogContent initialFocus={done}>
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <ul className="flex flex-col gap-3 type-body">
              {results?.map((result, index) => (
                <li key={index} className={result.ok ? "text-text" : "text-critical"}>
                  {results.length > 1 && <span className="block type-caption text-text-muted [overflow-wrap:anywhere]">{result.file}</span>}
                  {result.text}
                </li>
              ))}
            </ul>
          </DialogBody>
          <DialogFooter>
            <Button ref={done} onClick={() => setResults(null)}>Done</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/* Where a paired participant's own copy is. StudyCode keeps it in VS Code's storage for the extension
 * (extension.ts, dataDirectory) and its "Open Study Data Folder" command refuses while paired, so the
 * folder is named here. The file is named after the participant and the UTC time the session started. */
const STUDYCODE_STORAGE = "globalStorage/idreesrazak.studycode/study-data";
export function RecordingWhere({ session }: { session: SessionStatus }) {
  const day = session.startedAt?.slice(0, 10);
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="plain" size="sm">Where is it?</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{session.participantId}’s own recording</DialogTitle>
          <DialogDescription>
            On the participant’s computer, a file whose name starts with{" "}
            <code className="font-mono text-text">{session.participantId}_{day ?? ""}</code>
            {day ? "" : " and the day of the session"} and ends in <code className="font-mono text-text">.jsonl</code>, in:
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <dl className="flex flex-col gap-3 type-note">
            {[
              ["macOS", `~/Library/Application Support/Code/User/${STUDYCODE_STORAGE}`],
              ["Windows", `%APPDATA%\\Code\\User\\${STUDYCODE_STORAGE.replaceAll("/", "\\")}`],
              ["Linux", `~/.config/Code/User/${STUDYCODE_STORAGE}`],
            ].map(([system, path]) => (
              <div key={system} className="flex flex-col gap-0.5">
                <dt className="text-text-muted">{system}</dt>
                <dd className="font-mono text-text [overflow-wrap:anywhere]">{path}</dd>
              </div>
            ))}
          </dl>
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}
