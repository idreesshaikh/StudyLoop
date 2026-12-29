"use strict";
(() => {
  // src/chat-layout.ts
  function clipped(rects, clip) {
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
  var viewport = () => ({ left: 0, top: 0, right: innerWidth, bottom: innerHeight });
  function shown(node) {
    const clip = viewport();
    for (let up = node?.parentElement; up && up !== document.body && up !== document.documentElement; up = up.parentElement) {
      if (!/(auto|scroll)/.test(getComputedStyle(up).overflowY) || up.scrollHeight <= up.clientHeight) continue;
      const r = up.getBoundingClientRect();
      return {
        left: Math.max(clip.left, r.left),
        top: Math.max(clip.top, r.top),
        right: Math.min(clip.right, r.right),
        bottom: Math.min(clip.bottom, r.bottom)
      };
    }
    return clip;
  }
  var FIELDS = 'textarea, [contenteditable="true"], [contenteditable="plaintext-only"]';
  function lowest(around, fields, inMessage) {
    let field = null;
    let bottom = -Infinity;
    for (const node of Array.from(around.querySelectorAll(fields))) {
      if (inMessage && node.closest(inMessage)) continue;
      const r = node.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && r.bottom > bottom) {
        field = node;
        bottom = r.bottom;
      }
    }
    return field;
  }
  function composer(inMessage, message) {
    let field = message ? null : lowest(document, FIELDS, inMessage);
    for (let up = message?.parentElement; up && !field; up = up.parentElement) {
      field = lowest(up, `${FIELDS}, input:not([type]), input[type="text"]`, inMessage);
    }
    if (!field) return null;
    const around = field.closest("form, fieldset");
    const frame = around && around.getBoundingClientRect().height <= innerHeight / 2 ? around : field;
    return clipped([frame.getBoundingClientRect()], viewport());
  }
  function chatBoxes(turns, inMessage, beside = false) {
    const boxes = [];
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
    const field = composer(inMessage, beside ? message : void 0);
    if (field) boxes.push({ area: "composer", box: field });
    return boxes;
  }

  // src/page-parts.ts
  var HEADING = "h1, h2, h3, h4, h5, h6";
  var WHOLE = `pre, ${HEADING}, tr:not(:has(p, pre, li, ${HEADING}, table))`;
  var AROUND = "nav, footer, aside:has(nav), [role=navigation], [role=banner], [role=contentinfo], [role=complementary]";
  var NO_TEXT = `script, style, noscript, template, select, textarea, button:not(:is(${HEADING}) button), [aria-hidden=true], [contenteditable]:not([contenteditable=false])`;
  var PICTURE = "img, video, canvas, svg, iframe";
  var ANCHOR = /^\s*[#¶§]\s*$/;
  var PICTURE_PX = 40;
  var MAX_PARTS = 5e3;
  var TEXT_CHARS = 120;
  var SECTION_CHARS = 200;
  var STALE_MS = 4e3;
  var SWAP_MS = 1e3;
  var tidy = (text) => text.trim().replace(/\s+/g, " ");
  var still = (text) => text.replace(/\d+/g, "0");
  var kindOf = (node) => node.matches(HEADING) ? "heading" : node.matches("pre") ? "code" : node.matches("tr") ? "table" : node.matches(PICTURE) ? "picture" : node.closest("li, dt, dd") ? "list" : "text";
  var flat = ({ width, height }) => width <= 1 || height <= 1;
  function captionOf(node) {
    const said = node.getAttribute("alt") || node.getAttribute("title") || node.getAttribute("aria-label");
    if (said?.trim()) return said;
    const file = node instanceof HTMLImageElement || node instanceof HTMLVideoElement ? node.currentSrc || node.src : node.getAttribute("src") ?? "";
    return /^(data|blob):/.test(file) ? "" : file.split(/[?#]/)[0].split("/").pop() ?? "";
  }
  function content() {
    const main = document.querySelector("main, [role=main]");
    const articles = (main ?? document).querySelectorAll("article");
    return (articles.length === 1 ? articles[0] : main) ?? document.body;
  }
  var PageParts = class {
    /** `before`: the page this one took the place of without loading. */
    constructor(before) {
      this.before = before;
    }
    before;
    numbers = /* @__PURE__ */ new Map();
    // by what a part is and where it stands
    known = /* @__PURE__ */ new WeakMap();
    there = /* @__PURE__ */ new Map();
    count = 0;
    since = performance.now();
    swapped = 0;
    /** Whether the page before may still be on the screen: look again. */
    get waiting() {
      const now = performance.now();
      if (this.before && (now - this.since >= STALE_MS || this.swapped && now - this.swapped >= SWAP_MS)) this.before = void 0;
      return !!this.before;
    }
    /** Looks through the page again, but not in what `except` matches. The parts that were not there before. */
    find(except) {
      const root = content();
      const around = root === document.body ? `${AROUND}, header, aside` : AROUND;
      const blocks = /* @__PURE__ */ new Map();
      const scrollers = /* @__PURE__ */ new Map();
      const blockOf = (node) => {
        let block = blocks.get(node);
        if (!block) {
          const inline = node !== root && node.parentElement && /^(inline|contents|ruby)/.test(getComputedStyle(node).display);
          block = inline ? blockOf(node.parentElement) : node;
          blocks.set(node, block);
        }
        return block;
      };
      const scrollerOf = (node) => {
        if (!node || node === document.body || node === document.documentElement) return null;
        let found2 = scrollers.get(node);
        if (found2 === void 0) {
          const { overflowX, overflowY } = getComputedStyle(node);
          found2 = /(auto|scroll|hidden|clip)/.test(overflowX + overflowY) ? node : scrollerOf(node.parentElement);
          scrollers.set(node, found2);
        }
        return found2;
      };
      const found = /* @__PURE__ */ new Map();
      let last;
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) => {
        if (!(node instanceof Element)) return NodeFilter.FILTER_ACCEPT;
        if (node.matches(`${NO_TEXT}, ${except}`) || node !== root && node.matches(around) || node.matches("a") && ANCHOR.test(node.textContent ?? "")) return NodeFilter.FILTER_REJECT;
        return node.matches(`br, ${PICTURE}`) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
      });
      while (walker.nextNode() && found.size < MAX_PARTS) {
        const node = walker.currentNode;
        if (node instanceof Element) {
          if (node.matches("br")) {
            if (last) last.said += " ";
            continue;
          }
          const { width, height } = node.getBoundingClientRect();
          if (width >= PICTURE_PX && height >= PICTURE_PX && !node.parentElement?.closest(PICTURE)) found.set(node, { node, texts: [], said: captionOf(node), line: null });
          continue;
        }
        const parent = node.parentElement;
        if (!parent || parent.closest("svg")) continue;
        const whole = parent.closest(WHOLE);
        const line = blockOf(parent);
        const block = whole && root.contains(whole) ? whole : line;
        const said = node.nodeValue ?? "";
        const before = found.get(block);
        if (said.trim() ? !parent.checkVisibility({ visibilityProperty: true }) || flat(parent.getBoundingClientRect()) : !before) continue;
        last = before ?? { node: block, texts: [], said: "", line };
        if (!before) found.set(block, last);
        last.said += last.line === line ? said : ` ${said}`;
        last.line = line;
        if (said.trim()) last.texts.push(node);
      }
      const aroundOthers = /* @__PURE__ */ new Set();
      for (const node of found.keys()) {
        let up = node.parentElement;
        while (up && !found.has(up)) up = up.parentElement;
        if (up) aroundOthers.add(up);
      }
      let parts = Array.from(found.values(), (one) => ({ ...one, kind: kindOf(one.node), all: tidy(one.said), within: scrollerOf(one.node.parentElement) })).filter(({ within }) => !within || !flat(within.getBoundingClientRect()));
      if (this.waiting) {
        const fresh = parts.filter(({ node, kind, all }) => !this.before.is(node, kind, all));
        if (fresh.length && !this.swapped) this.swapped = performance.now();
        parts = fresh;
      }
      const above = [];
      const told = [];
      const taken = new Set(parts.filter(({ node, kind, all }) => this.is(node, kind, all)).map(({ node }) => this.known.get(node).part));
      this.there.clear();
      let after = 0;
      for (const { node, texts, kind, all, within } of parts) {
        const text = all.slice(0, TEXT_CHARS);
        if (kind === "heading") {
          const level = Number(node.tagName[1]) - 1;
          above.length = level;
          above[level] = text;
        }
        let part = this.is(node, kind, all) ? this.known.get(node).part : 0;
        if (!part) {
          const section = above.filter(Boolean).join(" \u203A ").slice(0, SECTION_CHARS);
          const what = JSON.stringify([kind, section, text]);
          const same = this.numbers.get(what) ?? [];
          part = same.find((number) => !taken.has(number)) ?? 0;
          if (!part) {
            if (this.count >= MAX_PARTS) continue;
            part = ++this.count;
            this.numbers.set(what, [...same, part]);
            told.push({ part, after, kind, section, text, words: all ? all.split(" ").length : 0 });
          }
          taken.add(part);
        }
        this.known.set(node, { part, kind, text: still(text) });
        after = part;
        this.there.set(part, { node, texts: aroundOthers.has(node) && texts.length ? texts : null, within });
      }
      return told;
    }
    /** Whether the element is still the part it was, a clock or counter in it aside. */
    is(node, kind, all) {
      const known = this.known.get(node);
      return known?.kind === kind && known.text === still(all.slice(0, TEXT_CHARS));
    }
    /** The boxes of the parts in view, in CSS pixels from the viewport's top left. */
    boxes() {
      const boxes = [];
      const clips = /* @__PURE__ */ new Map([[null, viewport()]]);
      for (const [part, { node, texts, within }] of this.there) {
        if (!node.isConnected) continue;
        let clip = clips.get(within);
        if (!clip) {
          const r = within.getBoundingClientRect();
          const v = viewport();
          clip = { left: Math.max(v.left, r.left), top: Math.max(v.top, r.top), right: Math.min(v.right, r.right), bottom: Math.min(v.bottom, r.bottom) };
          clips.set(within, clip);
        }
        const whole = node.getBoundingClientRect();
        if (whole.bottom <= clip.top || whole.top >= clip.bottom) continue;
        const box = clipped(texts ? texts.flatMap((text) => {
          const range = document.createRange();
          range.selectNodeContents(text);
          return [...range.getClientRects()];
        }) : [whole], clip);
        if (!box) continue;
        const [x, y, width, height] = box;
        const drawn = (down) => {
          const top = document.elementFromPoint(x + width / 2, down);
          return !!top && (node.contains(top) || top.contains(node));
        };
        if (![0.5, 0.1, 0.9].some((share) => drawn(y + height * share))) continue;
        let [from, to] = [y, y + height];
        while (to - from > 8 && !drawn(from + 1)) from += 8;
        while (to - from > 8 && !drawn(to - 1)) to -= 8;
        boxes.push({ part, box: [x, from, width, to - from] });
      }
      return boxes;
    }
  };

  // src/watch-entry.ts
  (() => {
    const w = window;
    if (w.__bbWatch) return;
    const MAX_BUFFER = 2e3;
    const MAX_BUFFER_BYTES = 4 * 1024 * 1024;
    let armed = null;
    let dormant = false;
    let buf = [];
    let bufBytes = 0;
    let dropped = 0;
    let sending = false;
    let inFlight = 0;
    let retryTimer = null;
    let retryDelay = 500;
    const pageNonce = Math.random().toString(36).slice(2, 8);
    let eventSeq = 0;
    const eid = () => `${pageNonce}.${++eventSeq}`;
    const nav = () => location.href;
    const isTop = window === window.top;
    const sizeOf = (e) => 120 + (e.value ? String(e.value).length : 0) + (e.text ? String(e.text).length : 0) + (e.boxes ? e.boxes.length * 60 : 0) + (e.parts ? e.parts.length * 300 : 0);
    let unloading = false;
    function push(ev) {
      if (dormant) return;
      ev.i = eid();
      if (typeof ev.mono !== "number") ev.mono = Math.round(performance.timeOrigin + performance.now());
      buf.push(ev);
      bufBytes += sizeOf(ev);
      while (buf.length > MAX_BUFFER || bufBytes > MAX_BUFFER_BYTES) {
        const layout = buf.findIndex((e, i) => i < buf.length - 1 && e.k === "layout");
        const at = layout >= 0 ? layout : 0;
        const [old] = buf.splice(at, 1);
        if (!old) break;
        if (at < inFlight) inFlight--;
        bufBytes -= sizeOf(old);
        dropped++;
      }
      if (armed) flush(unloading);
    }
    function flush(force = false) {
      if (!armed || !buf.length) return;
      if (force) {
        try {
          chrome.runtime.sendMessage({ cmd: "bb-watch", top: isTop, events: buf.slice(), dropped, final: true });
        } catch {
        }
        return;
      }
      if (sending) return;
      sending = true;
      const events = buf.slice();
      inFlight = events.length;
      const hadDropped = dropped;
      try {
        chrome.runtime.sendMessage({ cmd: "bb-watch", top: isTop, events, dropped: hadDropped }, (res) => {
          sending = false;
          const n = inFlight;
          inFlight = 0;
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
            scheduleRetry();
          }
        });
      } catch {
        sending = false;
        inFlight = 0;
        scheduleRetry();
      }
    }
    function scheduleRetry() {
      if (retryTimer || dormant) return;
      retryTimer = setTimeout(() => {
        retryTimer = null;
        flush();
      }, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 1e4);
    }
    function disarm() {
      armed = false;
      dormant = true;
      buf = [];
      bufBytes = 0;
      inFlight = 0;
      dropped = 0;
      observeChat();
    }
    const clean = (s, n = 80) => (s || "").trim().replace(/\s+/g, " ").slice(0, n);
    function associatedLabel(h) {
      const doc = h.ownerDocument || document;
      const lb = h.getAttribute("aria-labelledby");
      if (lb) {
        const t = lb.split(/\s+/).map((id2) => (doc.getElementById(id2)?.innerText || "").trim()).filter(Boolean).join(" ");
        if (t) return t;
      }
      const id = h.getAttribute("id");
      if (id) {
        try {
          const lab = doc.querySelector(`label[for="${CSS.escape ? CSS.escape(id) : id}"]`);
          if (lab?.innerText) return lab.innerText;
        } catch {
        }
      }
      const wrap = h.closest && h.closest("label");
      if (wrap?.innerText) return wrap.innerText;
      return "";
    }
    function labelOf(h) {
      const i = h;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(h.tagName)) {
        return clean(
          i.placeholder || h.getAttribute("aria-label") || associatedLabel(h) || h.getAttribute("title") || i.name || ""
        );
      }
      return clean(
        h.innerText || h.getAttribute("aria-label") || h.getAttribute("title") || h.getAttribute("alt") || ""
      );
    }
    function selectorOf(h) {
      const seg = (el) => {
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
      const parts = [];
      let cur = h;
      let hops = 0;
      while (cur && hops < 5) {
        parts.unshift(seg(cur));
        if (cur.getAttribute("id")) break;
        const parent = cur.parentElement;
        if (!parent) {
          const root = cur.getRootNode();
          if (root && root.host) {
            parts.unshift(">>");
            cur = root.host;
            hops++;
            continue;
          }
          break;
        }
        cur = parent;
        hops++;
      }
      const join = () => parts.join(" > ").replace(/ > >> > /g, " >> ");
      let out = join();
      while (out.length > 200 && parts.length > 1) {
        parts.shift();
        out = join();
      }
      try {
        const doc = h.ownerDocument || document;
        const segs = out.split(" > ");
        for (let i = segs.length - 1; i >= 0; i--) {
          const cand = segs.slice(i).join(" > ");
          if (cand.includes(">>")) break;
          const m = doc.querySelectorAll(cand);
          if (m.length === 1 && m[0] === h) return cand;
        }
      } catch {
      }
      return out;
    }
    const SECRET_AC = /(current|new)-password|one-time-code|cc-(number|csc)/i;
    function isSecretField(h) {
      const i = h;
      if ((i.type || "").toLowerCase() === "password") return true;
      return SECRET_AC.test(i.autocomplete || "");
    }
    function ref(h) {
      if (!h || !h.tagName) return void 0;
      const i = h;
      const e = { tag: h.tagName.toLowerCase(), selector: selectorOf(h) };
      const label = labelOf(h);
      if (label) e.label = label;
      const id = h.getAttribute("id");
      if (id) e.id = id;
      if (i.name) e.name = i.name;
      if (h.tagName === "INPUT" && i.type) e.type = i.type;
      const role = h.getAttribute("role");
      if (role) e.role = role;
      if (h.tagName === "A") e.href = (h.href || "").slice(0, 200);
      if (isSecretField(h)) e.secret = true;
      return e;
    }
    function actual(e) {
      const path = typeof e.composedPath === "function" ? e.composedPath() : null;
      const node = path && path[0] || e.target;
      return node && node.tagName ? node : null;
    }
    function interactive(h) {
      const SEL = 'a[href],button,input,select,textarea,summary,label,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[contenteditable="true"]';
      let cur = h;
      let hops = 0;
      while (cur && hops < 6) {
        try {
          if (cur.matches(SEL)) return cur;
        } catch {
        }
        cur = cur.parentElement;
        hops++;
      }
      return h;
    }
    const now = () => Date.now();
    document.addEventListener(
      "click",
      (e) => {
        if (dormant) return;
        if (e.isTrusted) touched = true;
        const hit = actual(e);
        const el = ref(interactive(hit));
        if (!el) return;
        push({ t: now(), k: "click", tr: e.isTrusted, el, button: e.button, x: Math.round(e.clientX), y: Math.round(e.clientY) });
      },
      true
    );
    document.addEventListener(
      "input",
      (e) => {
        if (dormant) return;
        const h = actual(e);
        if (!h) return;
        const i = h;
        if (e.isTrusted) chatTypedAt = Date.now();
        const value = i.isContentEditable ? clean(h.innerText, 500) : String(i.value ?? "").slice(0, 500);
        push({ t: now(), k: "input", tr: e.isTrusted, el: ref(h), value, checked: i.type === "checkbox" || i.type === "radio" ? i.checked : void 0 });
      },
      true
    );
    document.addEventListener(
      "change",
      (e) => {
        if (dormant) return;
        const h = actual(e);
        if (!h) return;
        const i = h;
        push({ t: now(), k: "change", tr: e.isTrusted, el: ref(h), value: String(i.value ?? "").slice(0, 500), checked: i.type === "checkbox" || i.type === "radio" ? i.checked : void 0 });
      },
      true
    );
    document.addEventListener(
      "submit",
      (e) => {
        if (dormant) return;
        const form = actual(e);
        if (!form) return;
        const fields = [];
        try {
          const secretNames = /* @__PURE__ */ new Set();
          for (const el of Array.from(form.elements ?? [])) {
            if (el.name && isSecretField(el)) secretNames.add(el.name);
          }
          for (const [name, value] of new FormData(form).entries()) {
            if (typeof value !== "string") continue;
            fields.push({ name, value: value.slice(0, 200), secret: secretNames.has(name) });
            if (fields.length >= 25) break;
          }
        } catch {
        }
        push({ t: now(), k: "submit", tr: e.isTrusted, el: ref(form), fields });
      },
      true
    );
    document.addEventListener(
      "keydown",
      (e) => {
        if (dormant) return;
        const ke = e;
        const printable = ke.key && ke.key.length === 1 && !ke.ctrlKey && !ke.metaKey && !ke.altKey;
        if (ke.isTrusted) {
          chatTypedAt = Date.now();
          touched = true;
        }
        if (printable) return;
        push({ t: now(), k: "key", tr: e.isTrusted, key: ke.key, code: ke.code, ctrl: ke.ctrlKey, meta: ke.metaKey, alt: ke.altKey, shift: ke.shiftKey, el: ref(actual(e)) });
      },
      true
    );
    document.addEventListener("focusin", (e) => {
      if (dormant) return;
      push({ t: now(), k: "focus", el: ref(actual(e)) });
    }, true);
    document.addEventListener("focusout", () => {
      if (dormant) return;
      push({ t: now(), k: "blur" });
    }, true);
    let selectionTimer = null;
    let lastSelection = "";
    document.addEventListener("selectionchange", () => {
      if (dormant || selectionTimer) return;
      selectionTimer = setTimeout(() => {
        selectionTimer = null;
        if (dormant) return;
        let text = "";
        try {
          text = (window.getSelection()?.toString() ?? "").trim();
        } catch {
        }
        if (text.length < 3 || text === lastSelection) return;
        lastSelection = text;
        push({ t: now(), k: "selection", text: text.slice(0, 2e3), url: nav(), title: document.title });
      }, 250);
    }, true);
    const CHAT_SITES = [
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
            {
              messages: '[data-user-message-bubble="true"], [data-response-body]',
              role: (node) => node.hasAttribute("data-user-message-bubble") ? "user" : "assistant",
              id: (node) => node.getAttribute("data-response-body") || node.closest("[data-accepted-prompt-id]")?.getAttribute("data-accepted-prompt-id") || node.closest("[data-message-id]")?.getAttribute("data-message-id") || null
            }
          ],
          streaming: '[data-testid="stop-button"], button[aria-label="Stop"], button[aria-label="Stop streaming"], button[aria-label="Stop generating"], .result-streaming'
        }
      },
      {
        host: /(^|\.)claude\.ai$/,
        adapter: {
          site: "claude",
          conversation: /^\/chat\/[^/]+/,
          layouts: [
            {
              messages: '[data-testid="user-message"], [data-testid="assistant-message"]',
              role: (node) => node.matches('[data-testid="user-message"]') ? "user" : "assistant",
              id: (node) => {
                const row = node.closest('[data-testid="transcript-row"][data-index]')?.getAttribute("data-index");
                return node.getAttribute("data-turn-key") || (row ? `${location.pathname}@${row}` : null);
              },
              text: "[data-reply-words]"
            },
            {
              messages: '[data-testid="user-message"], .font-claude-response',
              role: (node) => node.matches('[data-testid="user-message"]') ? "user" : "assistant"
            }
          ],
          streaming: '[data-is-streaming="true"]'
        }
      }
    ];
    const PROTOTYPE = {
      site: location.host,
      conversation: /^$/,
      // no address says that a conversation is open
      layouts: [
        {
          messages: '[data-chat-role="user"], [data-chat-role="assistant"]',
          role: (node) => node.getAttribute("data-chat-role") === "user" ? "user" : "assistant"
        },
        // Streamlit 1.69: the label ends in the name the program gave, where "user" and "human" are the participant.
        {
          messages: '[data-testid="stChatMessageContent"]',
          role: (node) => / (user|human)$/.test(node.getAttribute("aria-label") ?? "") ? "user" : "assistant"
        },
        // Gradio 6.34
        {
          messages: '.message-row [data-testid="user"], .message-row [data-testid="bot"]',
          role: (node) => node.getAttribute("data-testid") === "user" ? "user" : "assistant"
        }
      ],
      streaming: null
    };
    const knownChat = CHAT_SITES.find(({ host }) => host.test(location.hostname))?.adapter;
    const chatSite = knownChat ?? PROTOTYPE;
    function chatMessages(site) {
      let layout = null;
      let nodes = [];
      for (const candidate of site.layouts) {
        const found = Array.from(document.querySelectorAll(candidate.messages)).filter((node) => !node.parentElement?.closest(candidate.messages));
        if (found.length > nodes.length) {
          layout = candidate;
          nodes = found;
        }
      }
      if (!layout) return null;
      const out = [];
      for (const node of nodes) {
        const role = layout.role(node);
        const parts = layout.text ? Array.from(node.querySelectorAll(layout.text)) : [];
        let text = "";
        try {
          text = (parts.length ? parts : [node]).map((part) => part.innerText ?? "").join("\n\n").replace(/[ \t]+\n/g, "\n").trim().replace(/^(You said|ChatGPT said|Claude responded):\s*/, "");
        } catch {
        }
        if (!role || !text) continue;
        const last = out[out.length - 1];
        if (role === "assistant" && last?.role === "assistant") {
          last.text += "\n\n" + text;
          last.nodes.push(node);
        } else out.push({ role, text, id: layout.id?.(node) ?? null, nodes: [node] });
      }
      return out;
    }
    const MAX_CHAT_CHARS = 1e5;
    const chatSent = /* @__PURE__ */ new Map();
    let chatLast = null;
    const chatSeen = /* @__PURE__ */ new Map();
    const chatByIndex = /* @__PURE__ */ new Map();
    let chatPrimed = false;
    const chatOpened = /* @__PURE__ */ new Map();
    let chatOpenedAt = 0;
    let chatTypedAt = 0;
    let chatLastPath = "";
    const CHAT_TYPED_MS = 3e4;
    let prototypeIds = [];
    let prototypeCount = 0;
    let touched = false;
    const CHAT_LOADING_MS = 5e3;
    let chatStreamingAt = 0;
    let chatEmptySince = 0;
    let chatEmptyPath = "";
    let chatUnrecognizedSent = false;
    let pageText = "";
    let pageTextAt = 0;
    function keepPageText() {
      if (Date.now() - pageTextAt < 3e3) return;
      const text = (document.body?.innerText ?? "").replace(/[ \t]+\n/g, "\n").trim().slice(-12e3);
      if (!text || text === pageText) return;
      pageText = text;
      pageTextAt = Date.now();
      push({ t: now(), k: "page", text, url: nav(), title: document.title });
    }
    const CHAT_LATE_MS = 5e3;
    let chatScanAt = 0;
    let chatChangedAt = 0;
    let chatChangedMono = 0;
    const chatSelector = chatSite.layouts.map(({ messages }) => messages).join(", ");
    function chatChanged(records) {
      try {
        for (const record of records) {
          const target = record.target.nodeType === 1 ? record.target : record.target.parentElement;
          const inside = !!target?.closest(chatSelector);
          const added = record.type === "childList" && Array.from(record.addedNodes).some((node) => node.nodeType === 1 && (node.matches(chatSelector) || !!node.querySelector(chatSelector)));
          if (inside || added) {
            chatChangedAt = Date.now();
            chatChangedMono = Math.round(performance.timeOrigin + performance.now());
            return;
          }
        }
      } catch {
      }
    }
    const chatObserver = typeof MutationObserver === "function" ? new MutationObserver(chatChanged) : null;
    let chatObserving = false;
    function observeChat() {
      const on = !!chatObserver && armed === true && !dormant && document.hidden && !!(knownChat || chatLast?.length);
      if (!chatObserver || on === chatObserving) return;
      chatObserving = on;
      if (on) {
        chatObserver.observe(document, { subtree: true, childList: true, characterData: true });
      } else {
        chatChanged(chatObserver.takeRecords());
        chatObserver.disconnect();
      }
    }
    function scanChat(final = false) {
      if (!armed || dormant) return;
      const scanAt = Date.now();
      const changed = chatScanAt > 0 && scanAt - chatScanAt > CHAT_LATE_MS && chatChangedAt > chatScanAt ? { at: chatChangedAt, mono: chatChangedMono } : null;
      chatScanAt = scanAt;
      let messages;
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
        if (!chatSite.conversation.test(conversation)) chatPrimed = true;
        if (chatEmptyPath !== conversation) {
          chatEmptyPath = conversation;
          chatEmptySince = Date.now();
        }
        if (!chatUnrecognizedSent && chatSite.conversation.test(conversation) && Date.now() - chatEmptySince >= 1e4) {
          chatUnrecognizedSent = true;
          push({ t: now(), k: "chat-unrecognized", site: chatSite.site, url: nav() });
        }
        if (chatUnrecognizedSent) keepPageText();
        return;
      }
      chatEmptyPath = "";
      let streaming = false;
      try {
        streaming = !!chatSite.streaming && !!document.querySelector(chatSite.streaming);
      } catch {
      }
      if (streaming) chatStreamingAt = Date.now();
      if (!chatOpened.has(conversation)) {
        const newChat = cameFrom !== "" && !chatSite.conversation.test(cameFrom) && Date.now() - chatTypedAt <= CHAT_TYPED_MS;
        chatOpened.set(conversation, chatPrimed && chatSite.conversation.test(conversation) && !newChat);
        chatOpenedAt = Date.now();
      }
      const keys = messages.map(({ id }, index) => id ? `id:${id}` : `${conversation}#${index}`);
      const came = knownChat ? 0 : messages.filter(({ role }, index) => role === "user" && !chatSent.has(keys[index])).length;
      const initial = knownChat ? !chatPrimed || chatOpened.get(conversation) === true && Date.now() - chatOpenedAt < CHAT_LOADING_MS : came > (touched ? 1 : 0);
      chatPrimed = true;
      let lastRecorded = -1;
      keys.forEach((key, index) => {
        if (chatSent.has(key)) lastRecorded = index;
      });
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
        const history = initial || !sent && index < lastRecorded;
        const settled = final || role === "user" || !live && (history || Date.now() - Math.max(since, chatStreamingAt) >= 1500);
        if (!settled) return;
        const revision = sent ? sent.revision + 1 : 0;
        chatSent.set(key, { text, revision });
        chatByIndex.set(index, { role, text });
        const dated = seen.mono === void 0 ? { t: now() } : { t: seen.at, mono: seen.mono, seenAt: now() };
        push({
          ...dated,
          k: "chat",
          site: chatSite.site,
          role,
          index,
          ...id ? { messageId: id } : {},
          conversation,
          url: nav(),
          title: document.title,
          text: text.length > MAX_CHAT_CHARS ? text.slice(0, MAX_CHAT_CHARS) + "\n[\u2026]" : text,
          chars: text.length,
          ...history ? { initial: true } : {},
          ...revision ? { revision } : {},
          ...final && live ? { partial: true } : {}
        });
      });
    }
    const LAYOUT_RESEND_MS = 1e4;
    let layoutKey = "";
    let layoutAt = 0;
    let layoutPointer = false;
    let layoutTimer = null;
    let layoutFrame = "";
    let frameChangedAt = 0;
    let pointer = null;
    let pointerAt = -1;
    let pageParts = new PageParts();
    let pageNumber = 0;
    let pagePath = "";
    let pageChanged = true;
    let pageScanAt = -Infinity;
    function partBoxes() {
      const path = location.pathname + (/^#!?\//.test(location.hash) ? location.hash : "");
      if (path !== pagePath) {
        pageParts = new PageParts(pagePath ? pageParts : void 0);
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
    function measureLayout() {
      if (layoutTimer) {
        clearTimeout(layoutTimer);
        layoutTimer = null;
      }
      if (!armed || dormant || document.hidden || !isTop || !document.body) return;
      const pinch = Math.round((window.visualViewport?.scale ?? 1) * 1e3) / 1e3;
      const frame = [screenX, screenY, outerWidth, outerHeight, innerWidth, innerHeight, devicePixelRatio, pinch].join();
      if (frame !== layoutFrame) {
        layoutFrame = frame;
        frameChangedAt = performance.now();
        pageChanged = true;
      }
      const chat = () => {
        try {
          return chatBoxes(chatLast ?? [], chatSelector, !knownChat);
        } catch {
          return [];
        }
      };
      const what = knownChat ? { site: knownChat.site, boxes: chat() } : { ...partBoxes(), ...chatLast?.length ? { chat: chat() } : {} };
      const row = {
        conversation: location.pathname,
        win: [screenX, screenY, outerWidth, outerHeight],
        view: [innerWidth, innerHeight],
        dpr: devicePixelRatio,
        ...pinch !== 1 ? { pinch } : {},
        ...what
      };
      const usable = pointer && pointerAt > frameChangedAt ? pointer : null;
      const key = JSON.stringify(row);
      if (key === layoutKey && (layoutPointer || !usable) && performance.now() - layoutAt < LAYOUT_RESEND_MS) return;
      layoutKey = key;
      layoutAt = performance.now();
      layoutPointer = !!usable;
      push({ t: now(), k: "layout", ...row, ...usable ? { pointer: usable } : {} });
    }
    const measureSoon = () => {
      if (!layoutTimer) layoutTimer = setTimeout(measureLayout, 50);
    };
    setInterval(() => {
      scanChat();
      measureLayout();
    }, 1e3);
    window.addEventListener("pagehide", () => scanChat(true), true);
    document.addEventListener("visibilitychange", observeChat);
    if (isTop || knownChat) {
      if (!knownChat) {
        new MutationObserver(() => {
          pageChanged = true;
        }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
        window.addEventListener("load", () => {
          pageChanged = true;
        });
        for (const kind of ["load", "click", "change", "transitionend", "animationend"]) document.addEventListener(kind, () => {
          pageChanged = true;
        }, true);
      }
      document.addEventListener("pointermove", (e) => {
        if (!e.isTrusted) return;
        pointer = [e.screenX, e.screenY, e.clientX, e.clientY];
        pointerAt = performance.now();
      }, { capture: true, passive: true });
      window.addEventListener("resize", measureSoon);
      window.visualViewport?.addEventListener("resize", measureSoon);
      document.addEventListener("visibilitychange", () => {
        layoutKey = "";
        measureSoon();
      });
    }
    for (const k of ["copy", "paste"]) {
      document.addEventListener(
        k,
        (e) => {
          if (dormant) return;
          let text = "";
          try {
            text = e.clipboardData?.getData("text") ?? "";
          } catch {
          }
          push({ t: now(), k, el: ref(actual(e)), text: text.slice(0, 200) });
        },
        true
      );
    }
    let scrollTimer = null;
    document.addEventListener(
      "scroll",
      () => {
        if (isTop) measureSoon();
        if (dormant || scrollTimer) return;
        scrollTimer = setTimeout(() => {
          scrollTimer = null;
          push({ t: now(), k: "scroll", y: Math.round(window.scrollY) });
        }, 200);
      },
      true
    );
    document.addEventListener("visibilitychange", () => {
      if (isTop) push({ t: now(), k: document.visibilityState === "hidden" ? "hidden" : "visible", url: nav(), title: document.title });
    });
    window.addEventListener("pagehide", () => {
      unloading = true;
      flush(true);
    }, true);
    window.addEventListener("pageshow", () => {
      unloading = false;
    }, true);
    w.__bbWatch = {
      arm: (on) => {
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
      }
    };
    try {
      chrome.runtime.sendMessage({ cmd: "bb-watch-hello" }, (res) => {
        void chrome.runtime.lastError;
        w.__bbWatch.arm(!!res?.armed);
      });
    } catch {
      disarm();
    }
  })();
})();
