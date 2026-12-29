import type { Turn } from "./types.ts";

/* Plain words for what the assistant said, for a screen reader to speak.
 * Replies are written in a small Markdown subset (StreamingTurn renders it);
 * read aloud, the asterisks, backticks and list marks are noise. */

const FENCE = /^\s*```[^`]*$/;

/** The reply as plain sentences: no Markdown marks, list items and headings
 * read as their own sentences. */
function plainReplyText(text: string): string {
  const out: string[] = [];
  let inCode = false;
  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    if (FENCE.test(raw)) {
      inCode = !inCode;
      continue;
    }
    let line = raw.trim();
    if (!line) continue;
    if (!inCode) {
      line = line
        .replace(/^#{1,6}\s+/, "")
        .replace(/^[-*•]\s+/, "")
        .replace(/^\d+[.)]\s+/, "")
        .replace(/\*\*([^*\n]+)\*\*/g, "$1")
        .replace(/\*([^*\n]+)\*/g, "$1")
        .replace(/`([^`\n]+)`/g, "$1");
    }
    /* A heading or list item without its own stop would run into the next line. */
    out.push(/[.!?:…”’)]$/.test(line) ? line : `${line}.`);
  }
  return out.join(" ");
}

/** Keep a long reply to its opening: the reader can go on in the thread. */
function opening(text: string, limit = 320): string {
  if (text.length <= limit) return text;
  const sentences = text.match(/[^.!?…]+[.!?…]+["”’)]*\s*/g) ?? [text];
  let kept = "";
  for (const sentence of sentences) {
    if (kept && (kept + sentence).length > limit) break;
    kept += sentence;
  }
  return `${kept.trim() || text.slice(0, limit).trim()} The full reply is in the conversation.`;
}

/** One announcement for a finished reply: what it says, what it asks, and what
 * it changed beside the chat. */
export function replyAnnouncement({ text, questions, change }: Turn): string {
  const parts = [text && `Assistant: ${opening(plainReplyText(text))}`];
  for (const { ask, options } of questions) {
    if (ask) parts.push(`Question: ${/[.?!]$/.test(ask.trim()) ? ask.trim() : `${ask.trim()}.`}`);
    if (options.length) parts.push(`${options.length} ${options.length === 1 ? "answer" : "answers"} to choose from.`);
  }
  if (change) parts.push("The protocol changed.");
  return parts.filter(Boolean).join(" ");
}
