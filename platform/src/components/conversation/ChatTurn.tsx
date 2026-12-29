import { Button } from "@/components/ui/button";
import { StableLabel } from "@/components/ui/stable-label";
import { paperSourceHref } from "@/lib/paperReference";
import type { PlanChange, Turn } from "@/lib/types";
import { ReplyText } from "./ReplyText";

/* One turn of the conversation. A researcher's words sit in a bubble on the right; the
 * assistant's read as prose on the left, ending with its question and the likely answers. */
export function ChatTurn({ turn, onAnswer, onUndo }: {
  turn: Turn;
  /** Sends one of the answers; only for the latest reply. */
  onAnswer?: (text: string) => void;
  /** Undoes what this reply changed in the plan, or does it again; only for the latest change. */
  onUndo?: (change: PlanChange) => void;
}) {
  if (turn.role === "researcher") {
    return (
      <div className="flex min-w-0 justify-end">
        <p dir="auto" className="type-body-lg max-w-bubble whitespace-pre-wrap rounded-card bg-fill px-4 py-3 text-text [overflow-wrap:anywhere]">
          <span className="sr-only">You: </span>
          {turn.text}
        </p>
      </div>
    );
  }
  const citations = Object.fromEntries(turn.similar.flatMap((paper) => (paper.cited ? [[paper.cited, paperSourceHref({ paperRef: paper.identifier ?? "" })]] : [])));
  return (
    <div className="type-body-lg flex w-full min-w-0 flex-col items-start gap-3 py-1 text-text">
      <span className="sr-only">Assistant: </span>
      {turn.text && <ReplyText text={turn.text} citations={citations} />}
      {turn.questions.map(({ ask, options }) => (
        <div key={ask} className="flex max-w-full flex-col items-start gap-3">
          {ask && <p className="[overflow-wrap:anywhere]">{ask}</p>}
          {onAnswer && options.length > 0 && (
            <div className="flex max-w-full flex-wrap gap-2" role="group" aria-label={ask ? `Answers to: ${ask}` : "Replies"}>
              {options.map((option) => (
                <Button key={option} variant="secondary" size="sm" className="h-auto max-w-full whitespace-normal py-1.5 text-left" onClick={() => onAnswer(option)}>
                  <span dir="auto" className="min-w-0 [overflow-wrap:anywhere]">{option}</span>
                </Button>
              ))}
            </div>
          )}
        </div>
      ))}
      {turn.change && onUndo && (
        <p className="type-note text-text-muted">
          {turn.change.undone ? "Change undone." : "Protocol changed."}{" "}
          <button type="button" className="link" title={turn.change.text} onClick={() => onUndo(turn.change!)}>
            <StableLabel widest="Undo">{turn.change.undone ? "Redo" : "Undo"}</StableLabel>
          </button>
        </p>
      )}
    </div>
  );
}
