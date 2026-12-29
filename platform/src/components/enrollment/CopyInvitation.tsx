import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { StableLabel } from "@/components/ui/stable-label";
import type { EnrollmentTokenView } from "@/lib/api";
import { announce } from "@/lib/announce";
import { invitationText } from "@/lib/extension";
import { copyText } from "./clipboard";

/** Copies a participant's invitation, and says so in the button itself. */
export function CopyInvitation({ link }: { link: EnrollmentTokenView }) {
  const [result, setResult] = useState<"Copied" | "Couldn’t copy" | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = async () => {
    const copied = await copyText(invitationText(link.connectionString ?? "", link.grain === "session")).then(() => true, () => false);
    setResult(copied ? "Copied" : "Couldn’t copy");
    announce(copied ? `Invitation for ${link.participantId} copied` : "Your browser didn’t allow copying. Download the links instead.");
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setResult(null), 2000);
  };
  return (
    <Button size="sm" variant="secondary" aria-label={`Copy invitation for ${link.participantId}`} onClick={() => void copy()}>
      <StableLabel widest="Copy invitation">{result ?? "Copy invitation"}</StableLabel>
    </Button>
  );
}
