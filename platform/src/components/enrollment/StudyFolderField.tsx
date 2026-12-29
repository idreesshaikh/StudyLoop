import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { flushSync } from "react-dom";
import { Field } from "@/components/ui/field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { announce } from "@/lib/announce";
import { plainErrorMessage } from "@/lib/uiText";
import {
  formatBytes,
  workspaceFileProblem,
  workspacePathProblem,
  type StudyWorkspace,
} from "@/lib/workspaceSetting";

export interface StudyFolderHandle {
  /** Saves a typed change. False, with the problem beside the field and focus
   * in it, when it can't be saved. */
  commit: () => Promise<boolean>;
  /** Back to what is saved. */
  reset: () => void;
}

/** What the saved folder means for a link, as a sentence. */
export function folderSentence(workspace: StudyWorkspace | null): string {
  if (!workspace || workspace.kind === null) return "Links open VS Code without a folder.";
  if (workspace.kind === "path") return `Links open ${workspace.path}`;
  return `Links download ${workspace.filename} (${formatBytes(workspace.size)}) and open it.`;
}

/* The folder a link opens on the participant's computer: a path they already
 * have, or a zip the extension downloads. One setting for the whole study. A
 * typed path is saved by the dialog's Create, never silently dropped. */
export function StudyFolderField({
  studyId,
  readOnly,
  onSaved,
  ref,
}: {
  studyId: string;
  readOnly?: boolean;
  /** The folder as saved, on load and after every change. */
  onSaved?: (workspace: StudyWorkspace) => void;
  ref?: Ref<StudyFolderHandle>;
}) {
  const [workspace, setWorkspace] = useState<StudyWorkspace | null>(null);
  /* Editable once the saved folder is known, so typing can't race it. */
  const [loaded, setLoaded] = useState(false);
  const [pathText, setPathText] = useState("");
  const [busy, setBusy] = useState<"upload" | "remove" | null>(null);
  const [error, setError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const uploadButton = useRef<HTMLButtonElement>(null);

  /** Saved here since it loaded: a late first answer must not undo it. */
  const changed = useRef(false);
  const show = (next: StudyWorkspace) => {
    changed.current = true;
    setWorkspace(next);
    setPathText(next.kind === "path" ? next.path : "");
  };

  useEffect(() => {
    let current = true;
    void api
      .getWorkspace(studyId)
      .then((next) => {
        if (!current) return;
        setLoaded(true);
        if (changed.current) return;
        setWorkspace(next);
        setPathText(next.kind === "path" ? next.path : "");
        onSaved?.(next);
      })
      .catch(() => {
        if (!current) return;
        setWorkspace(null);
        setLoaded(true);
      });
    return () => {
      current = false;
    };
    // `onSaved` is a callback prop; a new one must not refetch.
  }, [studyId]);

  const saved = workspace?.kind === "path" ? workspace.path : "";

  useImperativeHandle(ref, () => ({
    commit: async () => {
      const typed = pathText.trim();
      if (typed === saved) return true;
      // An emptied field over a saved archive leaves the archive alone.
      if (!typed && workspace?.kind !== "path") return true;
      const problem = typed ? workspacePathProblem(typed) : null;
      if (problem) {
        setError(problem);
        field.current?.focus();
        return false;
      }
      try {
        const next = typed ? await api.setWorkspacePath(studyId, typed) : await api.clearWorkspace(studyId);
        show(next);
        onSaved?.(next);
        return true;
      } catch (e) {
        setError(plainErrorMessage(e, "The study folder couldn’t be saved. Check your connection and try again."));
        field.current?.focus();
        return false;
      }
    },
    reset: () => {
      setPathText(saved);
      setError("");
    },
  }));

  const upload = async (file: File | undefined) => {
    if (!file) return;
    const problem = workspaceFileProblem(file);
    if (problem) return setError(problem);
    setBusy("upload");
    setError("");
    try {
      const next = await api.uploadWorkspaceZip(studyId, file);
      show(next);
      onSaved?.(next);
      announce(`${file.name} uploaded`);
    } catch (e) {
      setError(plainErrorMessage(e, "The zip couldn’t be uploaded. Check your connection and try again."));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("remove");
    setError("");
    try {
      const next = await api.clearWorkspace(studyId);
      flushSync(() => show(next));
      onSaved?.(next);
      announce("Study folder removed");
      // The Remove button goes with the folder; carry on from the field.
      field.current?.focus();
    } catch (e) {
      setError(plainErrorMessage(e, "The study folder couldn’t be removed. Try again."));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Field
        label="Study folder"
        hint="Where the task folder is on participants’ computers."
        error={error || undefined}
      >
        <Input
          ref={field}
          dir="auto"
          autoComplete="off"
          spellCheck={false}
          placeholder="/home/participant/study-task"
          value={pathText}
          readOnly={readOnly || busy !== null || !loaded}
          onChange={(e) => {
            setPathText(e.target.value);
            setError("");
          }}
        />
      </Field>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <input
          ref={fileInput}
          type="file"
          accept=".zip,application/zip"
          className="sr-only"
          tabIndex={-1}
          aria-hidden
          onChange={(e) => {
            void upload(e.target.files?.[0]);
            e.target.value = "";
            uploadButton.current?.focus();
          }}
        />
        <Button
          ref={uploadButton}
          type="button"
          size="sm"
          variant="secondary"
          busy={busy === "upload"}
          aria-disabled={readOnly || undefined}
          onClick={() => fileInput.current?.click()}
        >
          Upload zip…
        </Button>
        {workspace && workspace.kind !== null && (
          <>
            <p className="min-w-0 flex-1 basis-48 type-note text-text-muted [overflow-wrap:anywhere]">
              {folderSentence(workspace)}
            </p>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              busy={busy === "remove"}
              aria-disabled={readOnly || undefined}
              aria-label="Remove the study folder"
              onClick={() => void remove()}
            >
              Remove
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
