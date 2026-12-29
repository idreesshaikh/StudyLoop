// Where a chat's parts are in the viewport, so StudyTrace can tell which one each fixation fell on: the prompts and
// answers in view, the code blocks in answers, and the composer, as [x, y, width, height] in CSS pixels from the
// viewport's top left. A message is cut to what the conversation's scrolling area shows, so the part scrolled under
// a header above that area does not count; a header floating inside it (position: sticky) still covers what is under
// it, unseen here. Kept apart from watch-entry so it can be tried on a page in a headless browser.

export type ChatArea = "prompt" | "answer" | "code" | "composer";
export interface ChatBox { area: ChatArea; index?: number; id?: string; box: number[] }
/** A message as watch-entry finds it: an answer can be several nodes (a search step, then the reply). */
export interface ChatTurn { role: "user" | "assistant"; id: string | null; nodes: HTMLElement[] }

export interface Edges { left: number; top: number; right: number; bottom: number }

/** What `rects` cover inside `clip`, rounded to whole pixels, or null when none of it is inside. */
export function clipped(rects: Edges[], clip: Edges): number[] | null {
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const r of rects) {
    if (!(r.right > r.left && r.bottom > r.top)) continue;
    left = Math.min(left, r.left);
    top = Math.min(top, r.top);
    right = Math.max(right, r.right);
    bottom = Math.max(bottom, r.bottom);
  }
  const x = Math.round(Math.max(left, clip.left));
  const y = Math.round(Math.max(top, clip.top));
  const w = Math.round(Math.min(right, clip.right)) - x;
  const h = Math.round(Math.min(bottom, clip.bottom)) - y;
  return w > 0 && h > 0 ? [x, y, w, h] : null;
}

export const viewport = (): Edges => ({ left: 0, top: 0, right: innerWidth, bottom: innerHeight });

/** The viewport, narrowed to the nearest scrolling area around `node`: the conversation's. */
function shown(node: HTMLElement | undefined): Edges {
  const clip = viewport();
  for (let up = node?.parentElement; up && up !== document.body && up !== document.documentElement; up = up.parentElement) {
    if (!/(auto|scroll)/.test(getComputedStyle(up).overflowY) || up.scrollHeight <= up.clientHeight) continue;
    const r = up.getBoundingClientRect();
    return {
      left: Math.max(clip.left, r.left), top: Math.max(clip.top, r.top),
      right: Math.min(clip.right, r.right), bottom: Math.min(clip.bottom, r.bottom),
    };
  }
  return clip;
}

const FIELDS = 'textarea, [contenteditable="true"], [contenteditable="plaintext-only"]';

/** Of the editable fields outside the messages, the lowest inside `around`. */
function lowest(around: ParentNode, fields: string, inMessage: string): HTMLElement | null {
  let field: HTMLElement | null = null;
  let bottom = -Infinity;
  for (const node of Array.from(around.querySelectorAll<HTMLElement>(fields))) {
    if (inMessage && node.closest(inMessage)) continue; // a prompt being edited in place
    const r = node.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && r.bottom > bottom) {
      field = node;
      bottom = r.bottom;
    }
  }
  return field;
}

/** The composer: the lowest field on the page, with the form or fieldset around it (its buttons and attachments) when that
 *  is no more than half the viewport high. A page with other fields, such as the text a participant writes, has it beside
 *  the messages: in the smallest part of the page around `message` with a field in it. */
function composer(inMessage: string, message?: HTMLElement): number[] | null {
  let field = message ? null : lowest(document, FIELDS, inMessage);
  for (let up = message?.parentElement; up && !field; up = up.parentElement) {
    field = lowest(up, `${FIELDS}, input:not([type]), input[type="text"]`, inMessage);
  }
  if (!field) return null;
  const around = field.closest<HTMLElement>("form, fieldset");
  const frame = around && around.getBoundingClientRect().height <= innerHeight / 2 ? around : field;
  return clipped([frame.getBoundingClientRect()], viewport());
}

/** The boxes of the messages in view (`index` is the message's place in `turns`, as in the chat rows), of the code
 *  blocks in the answers among them, and of the composer. `inMessage` matches the messages' nodes; `beside` says that the
 *  chat is only a part of the page. */
export function chatBoxes(turns: ChatTurn[], inMessage: string, beside = false): ChatBox[] {
  const boxes: ChatBox[] = [];
  const message = turns.flatMap((turn) => turn.nodes).find((node) => node.isConnected);
  const clip = shown(message);
  turns.forEach((turn, index) => {
    const nodes = turn.nodes.filter((node) => node.isConnected);
    const box = clipped(nodes.map((node) => node.getBoundingClientRect()), clip);
    if (!box) return;
    const at = turn.id ? { index, id: turn.id } : { index };
    boxes.push({ area: turn.role === "user" ? "prompt" : "answer", ...at, box });
    if (turn.role !== "assistant") return;
    for (const node of nodes) {
      for (const pre of Array.from(node.querySelectorAll("pre"))) {
        const code = clipped([pre.getBoundingClientRect()], clip);
        if (code) boxes.push({ area: "code", ...at, box: code });
      }
    }
  });
  const field = composer(inMessage, beside ? message : undefined);
  if (field) boxes.push({ area: "composer", box: field });
  return boxes;
}
