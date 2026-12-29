import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { announce } from "@/lib/announce";
import { api } from "@/lib/api";
import { browserNameStore, rememberStudyName } from "@/lib/studyNames";
import { NAME_MAX_LENGTH, plainErrorMessage } from "@/lib/uiText";

/* Give a study another name, from the studies list or the study itself. */
export function RenameStudy({
  study,
  onClose,
  onRenamed,
}: {
  study: { id: string; name: string } | null;
  onClose: () => void;
  onRenamed: () => void;
}) {
  const field = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const current = study?.name ?? "";
  /* The name is there before the field takes focus, which selects it: typing replaces it. */
  const opened = study && `${study.id} ${current}`;
  const [shown, setShown] = useState<string | null>(null);
  if (opened !== shown) {
    setShown(opened);
    setName(current);
    setError("");
  }

  const save = async () => {
    const next = name.trim();
    if (!study || !next || saving) return;
    if (next === current) return onClose();
    setSaving(true);
    setError("");
    try {
      await api.renameStudy(study.id, next);
      rememberStudyName(browserNameStore(), study.id, next);
      announce(`Study renamed to ${next}`);
      onRenamed();
      onClose();
    } catch (e) {
      setError(plainErrorMessage(e, "The study couldn’t be renamed. Try again."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={Boolean(study)} onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent initialFocus={field}>
        <DialogHeader>
          <DialogTitle>Rename study</DialogTitle>
        </DialogHeader>
        <DialogBody>
          <form
            id="rename-study"
            className="form-stack"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <Field label="Study name" required>
              <Input
                ref={field}
                dir="auto"
                autoComplete="off"
                value={name}
                onChange={(event) => setName(event.target.value)}
                onFocus={(event) => event.target.select()}
                maxLength={NAME_MAX_LENGTH}
                readOnly={saving}
              />
            </Field>
          </form>
        </DialogBody>
        <DialogFooter error={error}>
          <Button type="button" variant="secondary" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="rename-study" disabled={!name.trim()} busy={saving}>
            Rename
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
