import { useImperativeHandle, useState, type Ref } from "react";
import type { Stage } from "@/lib/conversationApi";
import { ReplyText } from "./ReplyText";

const STAGES: Record<Stage, string> = {
  reading: "Reading your message…",
  planning: "Working out the plan…",
  writing: "Writing the reply…",
};

export interface IncomingReply {
  stage: (stage: Stage) => void;
  add: (fragment: string) => void;
}

/** The reply on its way: what the assistant is doing, then its words as they come. Its
 * state is its own, so the saved thread and the plan aren't drawn again for every word. */
export function StreamingReply({ ref }: { ref: Ref<IncomingReply> }) {
  const [stage, setStage] = useState<Stage>("reading");
  const [text, setText] = useState("");
  useImperativeHandle(ref, () => ({ stage: setStage, add: (fragment) => setText((current) => current + fragment) }), []);
  return (
    <div className="type-body-lg flex w-full min-w-0 flex-col items-start gap-3 py-1 text-text">
      {text && <div aria-hidden className="w-full min-w-0"><ReplyText text={text} /></div>}
      {/* The words are announced once, when the reply is complete. */}
      <p role="status" className={text ? "sr-only" : "text-text-muted"}>{STAGES[stage]}</p>
      {text && <span className="typing-dots" aria-hidden><span /><span /><span /></span>}
    </div>
  );
}
