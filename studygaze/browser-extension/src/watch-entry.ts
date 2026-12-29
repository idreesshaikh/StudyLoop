/// <reference types="chrome" />
// The page's half of the trace. Chrome puts it into every page of the study's sites before the page itself runs, for
// tabs opened later too, and it asks the service worker whether the page is recorded: until the answer it keeps what
// happens, and after a no it sleeps. Labels, selectors and messages are read here, where they are exact.

import { chatBoxes, type ChatBox } from "./chat-layout";
import { PageParts, type PartBox } from "./page-parts";

(() => {
  const w = window as any;
  if (w.__bbWatch) return; // put in a second time

  // ---- rows on their way --------------------------------------------------
  // Rows stay here until the service worker says that they were sent, so its restarts cost nothing.
  // Large enough for a long AI conversation that is already on screen when capture starts.
  const MAX_BUFFER = 2000;
  const MAX_BUFFER_BYTES = 4 * 1024 * 1024;

  let armed: boolean | null = null; // null = still asking
  let dormant = false;
  let buf: any[] = [];
  let bufBytes = 0;
  let dropped = 0;
  let sending = false;
  let inFlight = 0; // how many rows at the head of `buf` the send in flight carries
  let retryTimer: any = null;
  let retryDelay = 500;

  // Each row has an id, as one can be sent twice (as the page goes away, and by a retry): StudyGaze keeps the first.
  const pageNonce = Math.random().toString(36).slice(2, 8);
  let eventSeq = 0;
  const eid = () => `${pageNonce}.${++eventSeq}`;

  const nav = () => location.href;
  // Sent with each batch: Chrome numbers a dying page's top frame like a subframe (frameId 1, not 0) once the next page
  // has started, so the service worker marks the top frame itself.
  const isTop = window === window.top;

  const sizeOf = (e: any) =>
    120 + (e.value ? String(e.value).length : 0) + (e.text ? String(e.text).length : 0) + (e.boxes ? e.boxes.length * 60 : 0) + (e.parts ? e.parts.length * 300 : 0);
  // Set on pagehide: what is pushed after it (the hidden row comes after pagehide) is shipped at once with the rest.
  let unloading = false;

  function push(ev: any): void {
    if (dormant) return;
    ev.i = eid();
    // A chat message dated by when it last changed brings the monotonic time of that change.
    if (typeof ev.mono !== "number") ev.mono = Math.round(performance.timeOrigin + performance.now());
    buf.push(ev);
    bufBytes += sizeOf(ev);
    while (buf.length > MAX_BUFFER || bufBytes > MAX_BUFFER_BYTES) {
      // A layout is replaced by the next, so the oldest goes before any other row: through a long outage of
      // scrolling, layouts would otherwise push the transcript out.
      const layout = buf.findIndex((e, i) => i < buf.length - 1 && e.k === "layout");
      const at = layout >= 0 ? layout : 0;
      const [old] = buf.splice(at, 1);
      if (!old) break;
      if (at < inFlight) inFlight--; // so the reply drops only the rows the send carried
      bufBytes -= sizeOf(old);
      dropped++;
    }
    if (armed) flush(unloading);
  }

  // Sent row by row: there are a couple a second at most, and a batch that waits loses the click that leaves the page.
  // `force` is for a page that goes away: everything is sent, even with a send in flight, and `final` tells the worker
  // to keep it, as nobody here can try again.
  function flush(force = false): void {
    if (!armed || !buf.length) return;
    if (force) {
      try {
        chrome.runtime.sendMessage({ cmd: "bb-watch", top: isTop, events: buf.slice(), dropped, final: true });
      } catch {
        /* extension context gone as the page unloads - nothing more we can do */
      }
      return;
    }
    if (sending) return;
    sending = true;
    // A COPY, and a count captured now: `buf` keeps growing while this call is in flight, so holding
    // a reference to it and slicing by its later length would discard events that were never sent.
    const events = buf.slice();
    inFlight = events.length;
    const hadDropped = dropped;
    // Do NOT clear the buffer yet: it is only safe to drop once the SW confirms it shipped.
    try {
      chrome.runtime.sendMessage({ cmd: "bb-watch", top: isTop, events, dropped: hadDropped }, (res?: any) => {
        sending = false;
        const n = inFlight;
        inFlight = 0;
        // Reading lastError suppresses the "unchecked runtime.lastError" noise on a sleeping SW.
        if (chrome.runtime.lastError || !res) return void scheduleRetry();
        if (res.shipped) {
          buf = buf.slice(n);
          bufBytes = buf.reduce((a, e) => a + sizeOf(e), 0);
          dropped -= hadDropped;
          retryDelay = 500;
          if (buf.length) flush();
        } else if (res.armed === false) {
          disarm();
        } else {
          scheduleRetry(); // SW is up but the socket is not — keep custody and try again
        }
      });
    } catch {
      sending = false;
      inFlight = 0;
      scheduleRetry(); // "Extension context invalidated" while the SW respawns
    }
  }

  function scheduleRetry(): void {
    if (retryTimer || dormant) return;
    retryTimer = setTimeout(() => {
      retryTimer = null;
      flush();
    }, retryDelay);
    retryDelay = Math.min(retryDelay * 2, 10_000);
  }

  function disarm(): void {
    armed = false;
    dormant = true;
    buf = [];
    bufBytes = 0;
    inFlight = 0;
    dropped = 0;
    observeChat();
  }

  // ---- labeling (ported from bbSnapshot so watch labels read like snapshot labels) ----

  const clean = (s: string, n = 80) =>
    (s || "")
      .trim()
      .replace(/\s+/g, " ")
      .slice(0, n);

  /** aria-labelledby, then a <label for=id> or an ancestor <label>. This is where a checkbox/radio's
   *  visible text lives - it has no placeholder, aria-label or useful name - so without it those come
   *  out unlabeled. */
  function associatedLabel(h: HTMLElement): string {
    const doc = h.ownerDocument || document;
    const lb = h.getAttribute("aria-labelledby");
    if (lb) {
      const t = lb
        .split(/\s+/)
        .map((id) => (doc.getElementById(id)?.innerText || "").trim())
        .filter(Boolean)
        .join(" ");
      if (t) return t;
    }
    const id = h.getAttribute("id");
    if (id) {
      try {
        const lab = doc.querySelector(`label[for="${CSS.escape ? CSS.escape(id) : id}"]`) as HTMLElement | null;
        if (lab?.innerText) return lab.innerText;
      } catch {
        /* unescapable id */
      }
    }
    const wrap = (h.closest && h.closest("label")) as HTMLElement | null;
    if (wrap?.innerText) return wrap.innerText;
    return "";
  }

  function labelOf(h: HTMLElement): string {
    const i = h as HTMLInputElement;
    // For a form field the label must NOT fall back to `value`: the action already carries the value,
    // so using it here renders `<input#q> "hello" = "hello"` - and mid-burst it renders the label as
    // whatever the first character was. bbSnapshot prefers value because it is describing current
    // state; here the state is reported separately.
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(h.tagName)) {
      return clean(
        (i.placeholder || h.getAttribute("aria-label") || associatedLabel(h) || h.getAttribute("title") || i.name || "") as string
      );
    }
    return clean(
      (h.innerText || h.getAttribute("aria-label") || h.getAttribute("title") || h.getAttribute("alt") || "") as string
    );
  }

  /** A CSS-ish path. Shadow boundaries are joined with " >> " so the locator stays legible even
   *  where it is not directly re-queryable. */
  function selectorOf(h: Element): string {
    const seg = (el: Element): string => {
      const tag = el.tagName.toLowerCase();
      const id = el.getAttribute("id");
      if (id && !/^[0-9]/.test(id) && !/[:.\[\]]/.test(id)) return `${tag}#${id}`;
      const name = el.getAttribute("name");
      if (name) return `${tag}[name="${name}"]`;
      const cls = (el.getAttribute("class") || "").trim().split(/\s+/).filter(Boolean)[0];
      let s = cls ? `${tag}.${CSS.escape ? CSS.escape(cls) : cls}` : tag;
      const parent = el.parentElement;
      if (parent) {
        const sibs = Array.from(parent.children).filter((c) => c.tagName === el.tagName);
        if (sibs.length > 1) s += `:nth-of-type(${sibs.indexOf(el) + 1})`;
      }
      return s;
    };
    const parts: string[] = [];
    let cur: Element | null = h;
    let hops = 0;
    while (cur && hops < 5) {
      parts.unshift(seg(cur));
      if (cur.getAttribute("id")) break; // an id anchors the path; nothing above it adds precision
      const parent: Element | null = cur.parentElement;
      if (!parent) {
        const root = cur.getRootNode() as any;
        if (root && root.host) {
          // Crossed a shadow boundary — record it explicitly rather than silently flattening.
          parts.unshift(">>");
          cur = root.host as Element;
          hops++;
          continue;
        }
        break;
      }
      cur = parent;
      hops++;
    }
    // Assemble by dropping WHOLE leading segments if too long - a blind slice(0,200) can cut mid-token
    // ("div.foo" → "div.fo") and yield an invalid selector. The leaf (most specific) is always kept.
    const join = () => parts.join(" > ").replace(/ > >> > /g, " >> ");
    let out = join();
    while (out.length > 200 && parts.length > 1) {
      parts.shift();
      out = join();
    }
    // Prefer the SHORTEST suffix of the path that already uniquely identifies this element: start at
    // the leaf and extend leftward until querySelectorAll returns exactly it. A more specific (longer)
    // prefix can disambiguate where the leaf alone cannot, so keep extending rather than giving up.
    try {
      const doc = h.ownerDocument || document;
      const segs = out.split(" > ");
      for (let i = segs.length - 1; i >= 0; i--) {
        const cand = segs.slice(i).join(" > ");
        if (cand.includes(">>")) break; // shadow-boundary paths are not re-queryable; keep the full form
        const m = doc.querySelectorAll(cand);
        if (m.length === 1 && m[0] === h) return cand;
      }
    } catch {
      /* invalid selector under querySelectorAll - fall through to the assembled (still valid) form */
    }
    return out;
  }

  const SECRET_AC = /(current|new)-password|one-time-code|cc-(number|csc)/i;

  function isSecretField(h: HTMLElement): boolean {
    const i = h as HTMLInputElement;
    if ((i.type || "").toLowerCase() === "password") return true;
    return SECRET_AC.test(i.autocomplete || "");
  }

  function ref(h: HTMLElement | null | undefined): any {
    if (!h || !h.tagName) return undefined;
    const i = h as HTMLInputElement;
    const e: any = { tag: h.tagName.toLowerCase(), selector: selectorOf(h) };
    const label = labelOf(h);
    if (label) e.label = label;
    const id = h.getAttribute("id");
    if (id) e.id = id;
    if (i.name) e.name = i.name;
    if (h.tagName === "INPUT" && i.type) e.type = i.type;
    const role = h.getAttribute("role");
    if (role) e.role = role;
    if (h.tagName === "A") e.href = ((h as unknown as HTMLAnchorElement).href || "").slice(0, 200);
    if (isSecretField(h)) e.secret = true;
    return e;
  }

  /** The element the human actually interacted with. `event.target` is retargeted to the shadow HOST,
   *  so using it would label every click inside any web component as the component itself. */
  function actual(e: Event): HTMLElement | null {
    const path = typeof (e as any).composedPath === "function" ? (e as any).composedPath() : null;
    const node = (path && path[0]) || e.target;
    return node && (node as HTMLElement).tagName ? (node as HTMLElement) : null;
  }

  /** Walk up to the nearest thing a human would say they clicked. */
  function interactive(h: HTMLElement | null): HTMLElement | null {
    const SEL = 'a[href],button,input,select,textarea,summary,label,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[contenteditable="true"]';
    let cur: HTMLElement | null = h;
    let hops = 0;
    while (cur && hops < 6) {
      try {
        if (cur.matches(SEL)) return cur;
      } catch {
        /* matches() can throw on exotic nodes */
      }
      cur = cur.parentElement;
      hops++;
    }
    return h;
  }

  const now = () => Date.now();

  // ---- listeners ----------------------------------------------------------
  // All capture-phase, so a page that stops propagation on its own handlers cannot blind us.

  document.addEventListener(
    "click",
    (e) => {
      if (dormant) return; // BEFORE ref(): selector+label work is the expensive part
      if (e.isTrusted) touched = true;
      const hit = actual(e);
      const el = ref(interactive(hit));
      if (!el) return;
      push({ t: now(), k: "click", tr: e.isTrusted, el, button: (e as MouseEvent).button, x: Math.round((e as MouseEvent).clientX), y: Math.round((e as MouseEvent).clientY) });
    },
    true
  );

  document.addEventListener(
    "input",
    (e) => {
      if (dormant) return;
      const h = actual(e);
      if (!h) return;
      const i = h as HTMLInputElement;
      if (e.isTrusted) chatTypedAt = Date.now();
      const value = i.isContentEditable ? clean(h.innerText, 500) : String(i.value ?? "").slice(0, 500);
      push({ t: now(), k: "input", tr: e.isTrusted, el: ref(h), value, checked: i.type === "checkbox" || i.type === "radio" ? i.checked : undefined });
    },
    true
  );

  document.addEventListener(
    "change",
    (e) => {
      if (dormant) return;
      const h = actual(e);
      if (!h) return;
      const i = h as HTMLInputElement;
      push({ t: now(), k: "change", tr: e.isTrusted, el: ref(h), value: String(i.value ?? "").slice(0, 500), checked: i.type === "checkbox" || i.type === "radio" ? i.checked : undefined });
    },
    true
  );

  document.addEventListener(
    "submit",
    (e) => {
      if (dormant) return; // skip FormData + ref() entirely on an unwatched tab
      const form = actual(e) as HTMLFormElement | null;
      if (!form) return;
      const fields: any[] = [];
      try {
        // FormData is exactly what the browser will submit: unchecked checkboxes and unselected radios
        // are omitted, the chosen radio's value appears once, disabled fields are excluded. Iterating
        // form.elements instead reported every option and every unchecked box - not what was sent.
        const secretNames = new Set<string>();
        for (const el of Array.from(form.elements ?? []) as HTMLInputElement[]) {
          if (el.name && isSecretField(el)) secretNames.add(el.name);
        }
        for (const [name, value] of new FormData(form).entries()) {
          if (typeof value !== "string") continue; // a File entry - the name/size, not contents
          fields.push({ name, value: value.slice(0, 200), secret: secretNames.has(name) });
          if (fields.length >= 25) break;
        }
      } catch {
        /* exotic form */
      }
      push({ t: now(), k: "submit", tr: e.isTrusted, el: ref(form), fields });
    },
    true
  );

  document.addEventListener(
    "keydown",
    (e) => {
      if (dormant) return;
      const ke = e as KeyboardEvent;
      // Printable, unmodified keys are deliberately not reported: the coalesced input action already
      // carries the typed text, and a per-character stream is both noisy and the password-leak path.
      const printable = ke.key && ke.key.length === 1 && !ke.ctrlKey && !ke.metaKey && !ke.altKey;
      if (ke.isTrusted) { chatTypedAt = Date.now(); touched = true; }
      if (printable) return;
      push({ t: now(), k: "key", tr: e.isTrusted, key: ke.key, code: ke.code, ctrl: ke.ctrlKey, meta: ke.metaKey, alt: ke.altKey, shift: ke.shiftKey, el: ref(actual(e)) });
    },
    true
  );

  document.addEventListener("focusin", (e) => { if (dormant) return; push({ t: now(), k: "focus", el: ref(actual(e)) }); }, true);
  document.addEventListener("focusout", () => { if (dormant) return; push({ t: now(), k: "blur" }); }, true);

  // Text selected while reading shows what the participant picked out. Capture the selected
  // text itself, not just the clipboard action, and debounce so dragging a selection emits one event.
  let selectionTimer: any = null;
  let lastSelection = "";
  document.addEventListener("selectionchange", () => {
    if (dormant || selectionTimer) return;
    selectionTimer = setTimeout(() => {
      selectionTimer = null;
      if (dormant) return;
      let text = "";
      try { text = (window.getSelection()?.toString() ?? "").trim(); } catch { /* selection unavailable */ }
      if (text.length < 3 || text === lastSelection) return;
      lastSelection = text;
      push({ t: now(), k: "selection", text: text.slice(0, 2000), url: nav(), title: document.title });
    }, 250);
  }, true);

  // ---- AI chat transcripts ----
  // Each prompt and each finished answer is recorded whole, once, with its position in the conversation. An answer is final
  // when the site no longer marks it as streaming and its text has been stable for a moment.
  // Sites change their markup often, so each lists the layouts it is known to use; the one that finds the
  // most messages is used. A conversation page where none matches is reported once, so a missing
  // transcript is visible in the session rather than silent.
  // `id` is the site's own message id where it has one: sites unload and reload older turns, so a position
  // on the page is not a stable identity. `text` narrows an answer to its reply, leaving out headings and UI.
  interface ChatMessage { role: "user" | "assistant"; text: string; id: string | null; nodes: HTMLElement[] }
  interface ChatLayout {
    messages: string;
    role: (node: Element) => "user" | "assistant" | null;
    id?: (node: Element) => string | null;
    text?: string;
  }
  interface ChatSite { site: string; conversation: RegExp; layouts: ChatLayout[]; streaming: string | null }
  const CHAT_SITES: { host: RegExp; adapter: ChatSite }[] = [
    {
      host: /(^|\.)chatgpt\.com$|(^|\.)chat\.openai\.com$/,
      adapter: {
        site: "chatgpt",
        conversation: /^\/(g\/[^/]+\/)?c\/[^/]+/,
        layouts: [
          { messages: "[data-message-author-role]", role: (node) => {
            const role = node.getAttribute("data-message-author-role");
            return role === "user" || role === "assistant" ? role : null;
          }, id: (node) => node.getAttribute("data-message-id") },
          // 2026: a finished answer is a [data-response-body]; while it streams the composer shows Stop.
          { messages: '[data-user-message-bubble="true"], [data-response-body]',
            role: (node) => (node.hasAttribute("data-user-message-bubble") ? "user" : "assistant"),
            id: (node) => node.getAttribute("data-response-body")
              || node.closest("[data-accepted-prompt-id]")?.getAttribute("data-accepted-prompt-id")
              || node.closest("[data-message-id]")?.getAttribute("data-message-id") || null },
        ],
        streaming: '[data-testid="stop-button"], button[aria-label="Stop"], button[aria-label="Stop streaming"], button[aria-label="Stop generating"], .result-streaming',
      },
    },
    {
      host: /(^|\.)claude\.ai$/,
      adapter: {
        site: "claude",
        conversation: /^\/chat\/[^/]+/,
        layouts: [
          { messages: '[data-testid="user-message"], [data-testid="assistant-message"]',
            role: (node) => (node.matches('[data-testid="user-message"]') ? "user" : "assistant"),
            id: (node) => {
              const row = node.closest('[data-testid="transcript-row"][data-index]')?.getAttribute("data-index");
              return node.getAttribute("data-turn-key") || (row ? `${location.pathname}@${row}` : null);
            },
            text: "[data-reply-words]" },
          { messages: '[data-testid="user-message"], .font-claude-response',
            role: (node) => (node.matches('[data-testid="user-message"]') ? "user" : "assistant") },
        ],
        streaming: '[data-is-streaming="true"]',
      },
    },
  ];
  // Any other page can be a study's own prototype. It marks the element of each message with data-chat-role, "user" or
  // "assistant"; chats made with Streamlit or Gradio, whose elements nobody can mark, are known by their own.
  const PROTOTYPE: ChatSite = {
    site: location.host,
    conversation: /^$/, // no address says that a conversation is open
    layouts: [
      { messages: '[data-chat-role="user"], [data-chat-role="assistant"]',
        role: (node) => (node.getAttribute("data-chat-role") === "user" ? "user" : "assistant") },
      // Streamlit 1.69: the label ends in the name the program gave, where "user" and "human" are the participant.
      { messages: '[data-testid="stChatMessageContent"]',
        role: (node) => (/ (user|human)$/.test(node.getAttribute("aria-label") ?? "") ? "user" : "assistant") },
      // Gradio 6.34
      { messages: '.message-row [data-testid="user"], .message-row [data-testid="bot"]',
        role: (node) => (node.getAttribute("data-testid") === "user" ? "user" : "assistant") },
    ],
    streaming: null,
  };
  const knownChat = CHAT_SITES.find(({ host }) => host.test(location.hostname))?.adapter;
  const chatSite = knownChat ?? PROTOTYPE;

  /** The conversation in page order. Consecutive answer parts (a search step, then the reply) are one answer. */
  function chatMessages(site: ChatSite): ChatMessage[] | null {
    let layout: ChatLayout | null = null;
    let nodes: HTMLElement[] = [];
    for (const candidate of site.layouts) {
      const found = Array.from(document.querySelectorAll<HTMLElement>(candidate.messages))
        .filter((node) => !node.parentElement?.closest(candidate.messages)); // outermost match only
      if (found.length > nodes.length) { layout = candidate; nodes = found; }
    }
    if (!layout) return null;
    const out: ChatMessage[] = [];
    for (const node of nodes) {
      const role = layout.role(node);
      const parts = layout.text ? Array.from(node.querySelectorAll<HTMLElement>(layout.text)) : [];
      let text = "";
      try {
        text = (parts.length ? parts : [node]).map((part) => part.innerText ?? "").join("\n\n")
          .replace(/[ \t]+\n/g, "\n").trim().replace(/^(You said|ChatGPT said|Claude responded):\s*/, "");
      } catch { /* detached */ }
      if (!role || !text) continue;
      const last = out[out.length - 1];
      if (role === "assistant" && last?.role === "assistant") {
        last.text += "\n\n" + text;
        last.nodes.push(node);
      } else out.push({ role, text, id: layout.id?.(node) ?? null, nodes: [node] });
    }
    return out;
  }
  const MAX_CHAT_CHARS = 100_000;
  const chatSent = new Map<string, { text: string; revision: number }>();
  let chatLast: ChatMessage[] | null = null; // the last scan's messages, for the layout
  // `mono` is set when `at` is the time the observer saw the text change rather than the time a scan first saw it.
  const chatSeen = new Map<string, { text: string; at: number; mono?: number }>();
  // The last message emitted at each position. A new chat moves from "/" to "/c/<id>" after the first
  // prompt; the same message at the same position must not be recorded twice.
  const chatByIndex = new Map<number, { role: string; text: string }>();
  let chatPrimed = false;
  // Conversations this document has shown, and whether each is an older one: picked from the sidebar (no page load),
  // it shows its whole history at once. Only a new chat, moving from the empty chat page to its own URL right after
  // the participant typed its first prompt, starts with turns that are new.
  const chatOpened = new Map<string, boolean>();
  let chatOpenedAt = 0;
  let chatTypedAt = 0;
  let chatLastPath = "";
  const CHAT_TYPED_MS = 30_000;
  // A prototype gives its messages no ID, so they get one by their place. A chat is often cleared for the next task: what
  // comes to a place that was empty, or held one from the other side (a greeting that goes), is another message.
  let prototypeIds: Pick<ChatMessage, "id" | "role">[] = [];
  let prototypeCount = 0;
  let touched = false; // whether the participant clicked or typed on this page
  const CHAT_LOADING_MS = 5_000;

  let chatStreamingAt = 0;
  let chatEmptySince = 0;
  let chatEmptyPath = "";
  let chatUnrecognizedSent = false;
  let pageText = "";
  let pageTextAt = 0;
  /** What such a page shows, every 3 s at most and when it changed, so that what was said is not lost. */
  function keepPageText(): void {
    if (Date.now() - pageTextAt < 3_000) return;
    const text = (document.body?.innerText ?? "").replace(/[ \t]+\n/g, "\n").trim().slice(-12_000);
    if (!text || text === pageText) return;
    pageText = text;
    pageTextAt = Date.now();
    push({ t: now(), k: "page", text, url: nav(), title: document.title });
  }

  // Chrome runs the timers of a tab hidden for 5 minutes once a minute, so a reply that finished there was recorded up
  // to two scans (about 2 minutes) late. While the tab is hidden, a MutationObserver (not throttled) notes when the
  // chat messages last changed, and a late scan dates new text by that time instead of its own. A visible tab is
  // scanned every second, as before.
  const CHAT_LATE_MS = 5_000;
  let chatScanAt = 0;
  let chatChangedAt = 0;
  let chatChangedMono = 0;
  const chatSelector = chatSite.layouts.map(({ messages }) => messages).join(", ");
  function chatChanged(records: MutationRecord[]): void {
    try {
      for (const record of records) {
        const target = record.target.nodeType === 1 ? (record.target as Element) : record.target.parentElement;
        const inside = !!target?.closest(chatSelector);
        const added = record.type === "childList" && Array.from(record.addedNodes).some((node) =>
          node.nodeType === 1 && ((node as Element).matches(chatSelector) || !!(node as Element).querySelector(chatSelector)));
        if (inside || added) {
          chatChangedAt = Date.now();
          chatChangedMono = Math.round(performance.timeOrigin + performance.now());
          return;
        }
      }
    } catch { /* a detached node */ }
  }
  const chatObserver = typeof MutationObserver === "function" ? new MutationObserver(chatChanged) : null;
  let chatObserving = false;
  function observeChat(): void {
    const on = !!chatObserver && armed === true && !dormant && document.hidden && !!(knownChat || chatLast?.length);
    if (!chatObserver || on === chatObserving) return;
    chatObserving = on;
    if (on) {
      chatObserver.observe(document, { subtree: true, childList: true, characterData: true });
    } else {
      chatChanged(chatObserver.takeRecords()); // what changed just before the tab came back
      chatObserver.disconnect();
    }
  }

  function scanChat(final = false): void {
    if (!armed || dormant) return;
    const scanAt = Date.now();
    const changed = chatScanAt > 0 && scanAt - chatScanAt > CHAT_LATE_MS && chatChangedAt > chatScanAt
      ? { at: chatChangedAt, mono: chatChangedMono } : null;
    chatScanAt = scanAt;
    let messages: ChatMessage[] | null;
    try {
      messages = chatMessages(chatSite);
    } catch {
      messages = null;
    }
    chatLast = messages;
    if (!knownChat) {
      prototypeIds.length = Math.min(prototypeIds.length, messages?.length ?? 0);
      messages?.forEach((message, index) => {
        const { role } = message;
        if (prototypeIds[index]?.role !== role) prototypeIds.splice(index, Infinity, { role, id: `${pageNonce}-${++prototypeCount}` });
        message.id = prototypeIds[index].id;
      });
    }
    const conversation = location.pathname;
    const cameFrom = chatLastPath;
    chatLastPath = conversation;
    if (!messages?.length) {
      // A new chat starts empty: what appears next is the participant's. A conversation page is still loading,
      // or its layout is unknown if nothing appears for 10 s.
      if (!chatSite.conversation.test(conversation)) chatPrimed = true;
      if (chatEmptyPath !== conversation) { chatEmptyPath = conversation; chatEmptySince = Date.now(); }
      if (!chatUnrecognizedSent && chatSite.conversation.test(conversation) && Date.now() - chatEmptySince >= 10_000) {
        chatUnrecognizedSent = true;
        push({ t: now(), k: "chat-unrecognized", site: chatSite.site, url: nav() });
      }
      if (chatUnrecognizedSent) keepPageText();
      return;
    }
    chatEmptyPath = "";
    let streaming = false;
    try { streaming = !!chatSite.streaming && !!document.querySelector(chatSite.streaming); } catch { /* invalid selector */ }
    if (streaming) chatStreamingAt = Date.now();
    if (!chatOpened.has(conversation)) {
      const newChat = cameFrom !== "" && !chatSite.conversation.test(cameFrom) && Date.now() - chatTypedAt <= CHAT_TYPED_MS;
      chatOpened.set(conversation, chatPrimed && chatSite.conversation.test(conversation) && !newChat);
      chatOpenedAt = Date.now();
    }
    const keys = messages.map(({ id }, index) => (id ? `id:${id}` : `${conversation}#${index}`));
    // More prompts at once than a participant can have sent since the last look were there before.
    const came = knownChat ? 0 : messages.filter(({ role }, index) => role === "user" && !chatSent.has(keys[index])).length;
    const initial = knownChat
      ? !chatPrimed || (chatOpened.get(conversation) === true && Date.now() - chatOpenedAt < CHAT_LOADING_MS)
      : came > (touched ? 1 : 0);
    chatPrimed = true;
    // Messages above one already recorded are older turns the site loaded later, not new ones.
    let lastRecorded = -1;
    keys.forEach((key, index) => { if (chatSent.has(key)) lastRecorded = index; });
    messages.forEach(({ role, text, id }, index) => {
      const key = keys[index];
      const sent = chatSent.get(key);
      if (!sent && knownChat) {
        const previous = chatByIndex.get(index);
        if (previous?.role === role && previous.text === text) {
          chatSent.set(key, { text, revision: 0 });
          return;
        }
      }
      if (sent?.text === text) return;
      let seen = chatSeen.get(key);
      if (seen?.text !== text) {
        seen = changed ? { text, at: changed.at, mono: changed.mono } : { text, at: Date.now() };
        chatSeen.set(key, seen);
      }
      const since = seen.at;
      const live = streaming && index === messages.length - 1;
      const history = initial || (!sent && index < lastRecorded);
      const settled = final || role === "user" || (!live && (history || Date.now() - Math.max(since, chatStreamingAt) >= 1500));
      if (!settled) return;
      const revision = sent ? sent.revision + 1 : 0;
      chatSent.set(key, { text, revision });
      chatByIndex.set(index, { role, text });
      // Dated by its last change, `t` is when the text was final and `seenAt` when this scan recorded it.
      const dated = seen.mono === undefined ? { t: now() } : { t: seen.at, mono: seen.mono, seenAt: now() };
      push({
        ...dated, k: "chat", site: chatSite.site, role, index, ...(id ? { messageId: id } : {}), conversation, url: nav(), title: document.title,
        text: text.length > MAX_CHAT_CHARS ? text.slice(0, MAX_CHAT_CHARS) + "\n[…]" : text, chars: text.length,
        ...(history ? { initial: true } : {}), ...(revision ? { revision } : {}), ...(final && live ? { partial: true } : {}),
      });
    });
  }

  // ---- where the chat, or any other page's parts, are on screen ----
  // StudyTrace tells which part of a chat a fixation fell on (an answer, the code in it, a prompt, the composer) from
  // the boxes chat-layout finds, and of any other page which paragraph, heading, code block or picture, from those
  // page-parts finds: in CSS pixels, with the window's place on screen and the viewport's size. What a page's parts are
  // comes before, in `parts` rows, each part once; `doc` ties the two together. The service
  // worker adds the tab's zoom, and with it the viewport's place on screen follows: from the last pointer position,
  // which Chrome gives on screen in points and in the page in CSS pixels (screen = origin + page x zoom), when the
  // pointer moved after the window, the viewport or the zoom last changed; else from the window, whose viewport fills
  // its width and bottom on macOS. A row is sent when any of it changes, looked at every second and at once in a scroll
  // or resize (a look is dated by the layout before it), and again every 10 s while the page is shown, since StudyTrace lets a layout lapse after
  // 25 s (a page that crashed or was left sends no row to end it); it holds no text. A pinch on the trackpad zooms the
  // page without the window or the viewport changing (`pinch`, its scale): StudyTrace cannot place the page then.
  const LAYOUT_RESEND_MS = 10_000;
  let layoutKey = "";
  let layoutAt = 0;
  let layoutPointer = false;
  let layoutTimer: any = null;
  let layoutFrame = "";
  let frameChangedAt = 0;
  let pointer: number[] | null = null;
  let pointerAt = -1;
  let pageParts = new PageParts();
  let pageNumber = 0;
  let pagePath = "";
  let pageChanged = true;
  let pageScanAt = -Infinity;
  /** The boxes of a page that is no chat, or of all but the chat on it. Its parts are looked for again after it changed,
   *  once a second at most. */
  function partBoxes(): { doc: string; conversation: string; boxes: PartBox[] } {
    const path = location.pathname + (/^#!?\//.test(location.hash) ? location.hash : "");
    if (path !== pagePath) { // another page, also in an app that never loads one
      pageParts = new PageParts(pagePath ? pageParts : undefined);
      pagePath = path;
      pageNumber++;
      pageChanged = true;
      pageScanAt = -Infinity;
    }
    const doc = `${pageNonce}.${pageNumber}`;
    if (pageChanged && performance.now() - pageScanAt >= 900) {
      pageScanAt = performance.now();
      const parts = pageParts.find(chatSelector);
      pageChanged = pageParts.waiting;
      if (parts.length) push({ t: now(), k: "parts", doc, conversation: pagePath, title: document.title, parts });
    }
    return { doc, conversation: pagePath, boxes: pageParts.boxes() };
  }
  function measureLayout(): void {
    if (layoutTimer) { clearTimeout(layoutTimer); layoutTimer = null; }
    if (!armed || dormant || document.hidden || !isTop || !document.body) return; // a frame's boxes are its own
    const pinch = Math.round((window.visualViewport?.scale ?? 1) * 1000) / 1000;
    const frame = [screenX, screenY, outerWidth, outerHeight, innerWidth, innerHeight, devicePixelRatio, pinch].join();
    if (frame !== layoutFrame) { layoutFrame = frame; frameChangedAt = performance.now(); pageChanged = true; }
    const chat = (): ChatBox[] => { try { return chatBoxes(chatLast ?? [], chatSelector, !knownChat); } catch { return []; /* a detached node */ } };
    const what: { site: string; boxes: ChatBox[] } | { doc: string; conversation: string; boxes: PartBox[]; chat?: ChatBox[] } =
      knownChat ? { site: knownChat.site, boxes: chat() } : { ...partBoxes(), ...(chatLast?.length ? { chat: chat() } : {}) };
    const row = {
      conversation: location.pathname, win: [screenX, screenY, outerWidth, outerHeight],
      view: [innerWidth, innerHeight], dpr: devicePixelRatio, ...(pinch !== 1 ? { pinch } : {}), ...what,
    };
    // The pointer moving is no change: it is sent with the next row, or in one of its own when the last had none.
    const usable = pointer && pointerAt > frameChangedAt ? pointer : null;
    const key = JSON.stringify(row);
    if (key === layoutKey && (layoutPointer || !usable) && performance.now() - layoutAt < LAYOUT_RESEND_MS) return;
    layoutKey = key;
    layoutAt = performance.now();
    layoutPointer = !!usable;
    push({ t: now(), k: "layout", ...row, ...(usable ? { pointer: usable } : {}) });
  }
  const measureSoon = () => { if (!layoutTimer) layoutTimer = setTimeout(measureLayout, 50); };
  // Not limited to the visible tab: an answer often finishes while the participant is in the IDE. A chat can be in a
  // frame, such as one in a survey.
  setInterval(() => { scanChat(); measureLayout(); }, 1000);
  window.addEventListener("pagehide", () => scanChat(true), true);
  document.addEventListener("visibilitychange", observeChat);
  if (isTop || knownChat) {
    if (!knownChat) {
      new MutationObserver(() => { pageChanged = true; }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
      // What changes a page without changing its elements: a picture that arrives, a tab made of styles alone, a fold that opens slowly.
      window.addEventListener("load", () => { pageChanged = true; });
      for (const kind of ["load", "click", "change", "transitionend", "animationend"]) document.addEventListener(kind, () => { pageChanged = true; }, true);
    }
    document.addEventListener("pointermove", (e) => {
      if (!e.isTrusted) return; // one the page made up need not be where the pointer is
      pointer = [e.screenX, e.screenY, e.clientX, e.clientY];
      pointerAt = performance.now();
    }, { capture: true, passive: true });
    window.addEventListener("resize", measureSoon);
    window.visualViewport?.addEventListener("resize", measureSoon);
    // StudyTrace lets a layout lapse when the page is hidden: the first one after it is sent even if nothing moved.
    document.addEventListener("visibilitychange", () => { layoutKey = ""; measureSoon(); });
  }

  for (const k of ["copy", "paste"] as const) {
    document.addEventListener(
      k,
      (e) => {
        if (dormant) return;
        let text = "";
        try {
          text = (e as ClipboardEvent).clipboardData?.getData("text") ?? "";
        } catch {
          /* clipboard access denied */
        }
        push({ t: now(), k, el: ref(actual(e)), text: text.slice(0, 200) });
      },
      true
    );
  }

  let scrollTimer: any = null;
  document.addEventListener(
    "scroll",
    () => {
      if (isTop) measureSoon();
      if (dormant || scrollTimer) return; // throttle at the source; the server coalesces runs on top of this
      scrollTimer = setTimeout(() => {
        scrollTimer = null;
        push({ t: now(), k: "scroll", y: Math.round(window.scrollY) });
      }, 200);
    },
    true
  );

  // A frame is hidden on its own when it is removed or navigated: only the top frame's say the tab was.
  document.addEventListener("visibilitychange", () => {
    if (isTop) push({ t: now(), k: document.visibilityState === "hidden" ? "hidden" : "visible", url: nav(), title: document.title });
  });

  // The document is about to die; get whatever is buffered onto the wire even if a send is in flight.
  window.addEventListener("pagehide", () => { unloading = true; flush(true); }, true);
  window.addEventListener("pageshow", () => { unloading = false; }, true); // back from the back/forward cache

  // ---- whether this page is recorded --------------------------------------

  w.__bbWatch = {
    arm: (on: boolean) => {
      if (on) {
        if (!armed) {
          pageText = "";
          pageTextAt = 0;
          chatPrimed = false;
          prototypeIds = [];
          touched = false;
          chatOpened.clear();
          chatLastPath = "";
          chatStreamingAt = 0;
          chatSent.clear();
          chatSeen.clear();
          chatByIndex.clear();
          chatEmptyPath = "";
          chatUnrecognizedSent = false;
          chatScanAt = 0;
          chatChangedAt = 0;
          chatLast = null;
          layoutKey = "";
          pagePath = "";
          armed = true;
          dormant = false;
          push({ t: now(), k: "nav", url: nav(), via: "load", title: document.title });
        }
        observeChat();
        flush();
      } else {
        disarm();
      }
    },
  };

  try {
    chrome.runtime.sendMessage({ cmd: "bb-watch-hello" }, (res?: any) => {
      void chrome.runtime.lastError; // read, so Chrome does not report it
      w.__bbWatch.arm(!!res?.armed);
    });
  } catch {
    disarm(); // the extension was reloaded: nobody would take what is kept here
  }
})();
