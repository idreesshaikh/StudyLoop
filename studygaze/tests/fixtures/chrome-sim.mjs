// A small Chrome simulation that runs the REAL StudyBrowser service-worker bundle (built from
// browser-extension/src/background.ts by the test, see extension-long-session.test.ts) inside a node:vm context, so
// service-worker restarts, tab closes, Chrome restarts and two profiles can be driven against the REAL BrowserBridge.
// Content scripts are modelled after watch-entry.ts (buffer until acked, per-event ids) and
// rrweb-record-entry.ts (bb-rec batches with documentId/seq).
import vm from 'node:vm'

let BG = ''
/** The service-worker bundle every simulated browser runs. */
export function useWorker(code) { BG = code }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function globToRe(pattern) {
  // https://*.chatgpt.com/*  ->  ^https://([^/]+\.)?chatgpt\.com/.*$  (Chrome: *. matches the host and subdomains)
  const [, scheme, host, path] = /^(\*|https?):\/\/([^/]+)(\/.*)$/.exec(pattern)
  const hostRe = host === '*' ? '[^/]+' : host.startsWith('*.') ? `([^/]+\\.)?${host.slice(2).replace(/\./g, '\\.')}` : host.replace(/\./g, '\\.')
  return new RegExp(`^${scheme === '*' ? 'https?' : scheme}://${hostRe}${path.replace(/[.?+]/g, '\\$&').replace(/\*/g, '.*')}$`)
}

class Event {
  constructor() { this.fns = [] }
  addListener(fn) { this.fns.push(fn) }
  removeListener(fn) { this.fns = this.fns.filter((f) => f !== fn) }
  hasListener(fn) { return this.fns.includes(fn) }
}

/** The page half of watch mode, same buffer/ack logic as watch-entry.ts. */
class WatchScript {
  constructor(browser, page) {
    this.browser = browser; this.page = page
    this.armed = null; this.dormant = false; this.buf = []; this.dropped = 0; this.sending = false
    this.retry = null; this.retryDelay = 500
    this.nonce = Math.random().toString(36).slice(2, 8); this.seq = 0
    this.acked = 0; this.pushed = 0
    page.window.__bbWatch = {
      v: 1, mainNonce: 'n', mainPaired: true,
      arm: (on) => { if (on) { this.armed = true; this.dormant = false; this.push({ t: Date.now(), k: 'nav', via: 'load', url: page.url }); this.flush() } else this.disarm(); return { ok: true, armed: this.armed } },
      status: () => ({ armed: this.armed, dormant: this.dormant, buffered: this.buf.length, dropped: this.dropped }),
    }
    this.hello()
  }
  hello() {
    this.browser.sendFromPage(this.page.tabId, 0, { cmd: 'bb-watch-hello', v: 1, url: this.page.url, mainNonce: 'n', mainPaired: true })
      .then((res) => { if (res && res.armed) this.page.window.__bbWatch.arm(true); else this.disarm() })
      .catch(() => this.disarm())
  }
  disarm() { this.armed = false; this.dormant = true; this.buf = []; this.dropped = 0 }
  push(ev) {
    if (this.dormant || this.page.closed) return
    ev.i = `${this.nonce}.${++this.seq}`
    ev.mono = Math.round(performance.timeOrigin + performance.now())
    this.buf.push(ev); this.pushed++
    while (this.buf.length > 2000) { this.buf.shift(); this.dropped++ }
    if (this.armed) this.flush()
  }
  flush() {
    if (!this.armed || !this.buf.length || this.sending || this.page.closed) return
    this.sending = true
    const events = this.buf.slice(); const n = events.length; const hadDropped = this.dropped
    this.browser.sendFromPage(this.page.tabId, 0, { cmd: 'bb-watch', top: true, events, dropped: hadDropped }).then((res) => {
      this.sending = false
      if (!res) return this.scheduleRetry()
      if (res.shipped) { this.buf = this.buf.slice(n); this.acked += n; this.dropped -= hadDropped; this.retryDelay = 500; if (this.buf.length) this.flush() }
      else if (res.armed === false) this.disarm()
      else this.scheduleRetry()
    }, () => { this.sending = false; this.scheduleRetry() })
  }
  scheduleRetry() {
    if (this.retry || this.dormant || this.page.closed) return
    this.retry = this.browser.hostTimer(() => { this.retry = null; this.flush() }, this.retryDelay)
    this.retryDelay = Math.min(this.retryDelay * 2, 10_000)
  }
}

/** rrweb page recorder: ordered, acked bb-rec batches like rrweb-record-entry.ts. */
class RecScript {
  constructor(browser, page) {
    this.browser = browser; this.page = page; this.recording = false; this.recordingId = ''; this.documentId = ''; this.seq = 0
    this.snapshots = 0
    page.window.__bbRec = {
      recording: false,
      start: (id) => { if (!this.recording || this.recordingId !== id) { this.recording = true; this.recordingId = id; this.documentId = crypto.randomUUID() } return true },
      stop: async () => { this.recording = false; return true },
      // rrweb's takeFullSnapshot: a Meta and a FullSnapshot, as the next batch.
      snapshot: (id) => {
        if (!this.recording || id !== this.recordingId) return
        this.snapshots++
        void this.send([{ type: 4, timestamp: Date.now(), data: { href: page.url, width: 1280, height: 800 } },
          { type: 2, timestamp: Date.now(), data: { node: { type: 0, childNodes: [] }, initialOffset: { left: 0, top: 0 } } }])
      },
    }
  }
  async send(events) {
    return this.browser.sendFromPage(this.page.tabId, 0, { cmd: 'bb-rec', recordingId: this.recordingId, documentId: this.documentId, seq: ++this.seq, events })
  }
}

class Page {
  constructor(browser, tabId, url) { this.browser = browser; this.tabId = tabId; this.url = url; this.window = {}; this.watch = null; this.rec = null; this.closed = false }
  injectWatch() { if (!this.window.__bbWatch) this.watch = new WatchScript(this.browser, this) }
  injectRec() { if (!this.window.__bbRec) this.rec = new RecScript(this.browser, this) }
}

class ServiceWorker {
  constructor(browser) {
    this.browser = browser; this.dead = false; this.timers = new Set(); this.sockets = new Set()
    this.ev = {}
    const sw = this
    const ev = (name) => (this.ev[name] ??= new Event())
    const timer = (kind) => (fn, ms, ...args) => {
      const handle = (kind === 'interval' ? setInterval : setTimeout)(() => { if (!sw.dead) { if (kind !== 'interval') sw.timers.delete(handle); fn(...args) } }, ms)
      sw.timers.add(handle); return handle
    }
    const Base = globalThis.WebSocket
    class TrackedWebSocket extends Base {
      constructor(url) { super(url); sw.sockets.add(this); this.addEventListener('close', (e) => { sw.browser.log.push(['ws-close', e.code, e.reason]) }) }
    }
    const storageArea = (area) => ({
      get: async (keys) => {
        const store = browser[area]
        if (keys == null) return structuredClone(store)
        if (typeof keys === 'string') return keys in store ? { [keys]: structuredClone(store[keys]) } : {}
        if (Array.isArray(keys)) return Object.fromEntries(keys.filter((k) => k in store).map((k) => [k, structuredClone(store[k])]))
        return Object.fromEntries(Object.entries(keys).map(([k, d]) => [k, k in store ? structuredClone(store[k]) : d]))
      },
      set: async (items) => {
        const next = { ...browser[area], ...structuredClone(items) }
        const bytes = Object.entries(next).reduce((a, [k, v]) => a + k.length + JSON.stringify(v).length, 0)
        if (bytes > 10 * 1024 * 1024) { browser.log.push(['quota', area, bytes]); throw new Error(`QUOTA_BYTES quota exceeded (${area})`) }
        const changes = Object.fromEntries(Object.keys(items).map((k) => [k, { oldValue: browser[area][k], newValue: items[k] }]))
        browser[area] = next
        browser.maxBytes[area] = Math.max(browser.maxBytes[area] ?? 0, bytes)
        queueMicrotask(() => { if (!sw.dead) for (const fn of ev('storage.onChanged').fns) fn(changes, area) })
      },
      remove: async (keys) => { for (const k of [].concat(keys)) delete browser[area][k] },
    })
    const tabInfo = (t) => ({ id: t.id, url: t.url, active: t.active, openerTabId: t.openerTabId, title: 'T', status: 'complete', windowId: 1, autoDiscardable: t.autoDiscardable ?? true })
    const chrome = {
      runtime: { onMessage: ev('runtime.onMessage'), onInstalled: ev('runtime.onInstalled'), onStartup: ev('runtime.onStartup'), lastError: undefined, id: 'ext' },
      alarms: { onAlarm: ev('alarms.onAlarm'), create: (name, info) => { browser.alarms[name] = info }, clear: async () => true },
      storage: { local: storageArea('local'), session: storageArea('session'), onChanged: ev('storage.onChanged') },
      tabs: {
        onRemoved: ev('tabs.onRemoved'), onCreated: ev('tabs.onCreated'), onUpdated: ev('tabs.onUpdated'), onActivated: ev('tabs.onActivated'), onReplaced: ev('tabs.onReplaced'),
        get: async (id) => { const t = browser.tabs.get(id); if (!t) throw new Error(`No tab with id: ${id}.`); return tabInfo(t) },
        query: async (q = {}) => [...browser.tabs.values()].filter((t) => !q.active || t.active).map(tabInfo),
        update: async (id, props) => {
          const t = browser.tabs.get(id)
          if (!t) throw new Error(`No tab with id: ${id}.`)
          if ('autoDiscardable' in props) t.autoDiscardable = props.autoDiscardable
          return tabInfo(t)
        },
      },
      webNavigation: {
        onCommitted: ev('wn.onCommitted'), onCreatedNavigationTarget: ev('wn.onCreatedNavigationTarget'), onHistoryStateUpdated: ev('wn.onHistoryStateUpdated'),
        onBeforeNavigate: ev('wn.onBeforeNavigate'), onDOMContentLoaded: ev('wn.onDOMContentLoaded'), onCompleted: ev('wn.onCompleted'), onErrorOccurred: ev('wn.onErrorOccurred'), onReferenceFragmentUpdated: ev('wn.onReferenceFragmentUpdated'),
        getAllFrames: async ({ tabId }) => { const t = browser.tabs.get(tabId); return t ? [{ frameId: 0, url: t.url }] : null },
      },
      permissions: { onAdded: ev('permissions.onAdded'), onRemoved: ev('permissions.onRemoved'), contains: async () => browser.granted },
      scripting: {
        executeScript: async ({ target, files, func, args = [] }) => {
          const t = browser.tabs.get(target.tabId)
          if (!t) throw new Error(`No tab with id: ${target.tabId}`)
          if (files?.includes('vendor/bb-watch.js')) { t.page.injectWatch(); return [{ frameId: 0, result: undefined }] }
          if (files?.includes('vendor/rrweb-record.js')) { t.page.injectRec(); return [{ frameId: 0, result: undefined }] }
          if (files) return [{ frameId: 0, result: undefined }]
          const prev = sw.ctx.window; sw.ctx.window = t.page.window
          let result
          try { result = func(...args) } catch { result = null } finally { sw.ctx.window = prev }
          return [{ frameId: 0, result: await result }]
        },
        registerContentScripts: async (list) => { for (const s of list) browser.registered.set(s.id, structuredClone(s)) },
        updateContentScripts: async (list) => { for (const s of list) browser.registered.set(s.id, structuredClone(s)) },
        getRegisteredContentScripts: async () => [...browser.registered.values()].map((s) => structuredClone(s)),
        unregisterContentScripts: async () => { browser.registered.clear() },
      },
      action: { setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {}, setTitle: async () => {} },
    }
    const quiet = { log: () => {}, warn: (...a) => browser.log.push(['warn', a.join(' ')]), error: () => {}, info: () => {}, debug: () => {} }
    this.ctx = {
      chrome, console: quiet, WebSocket: TrackedWebSocket, setTimeout: timer('timeout'), setInterval: timer('interval'),
      clearTimeout: (h) => { clearTimeout(h); sw.timers.delete(h) }, clearInterval: (h) => { clearInterval(h); sw.timers.delete(h) },
      queueMicrotask, URL, URLSearchParams, TextEncoder, TextDecoder, crypto: globalThis.crypto, AbortSignal, AbortController,
      fetch: async () => { throw new Error('no network in sim') }, performance, structuredClone, atob, btoa, window: undefined, navigator: { userAgent: 'sim' },
    }
    this.ctx.self = this.ctx
    vm.createContext(this.ctx)
    vm.runInContext(BG, this.ctx, { filename: 'bg.js' })
  }
  fire(name, ...args) { const out = []; for (const fn of this.ev[name]?.fns ?? []) out.push(fn(...args)); return out }
  kill() {
    this.dead = true
    for (const h of this.timers) { clearTimeout(h); clearInterval(h) }
    this.timers.clear()
    for (const s of this.sockets) { s.onmessage = null; s.onclose = null; s.onopen = null; s.onerror = null; try { s.close() } catch {} }
  }
}

export class Browser {
  constructor({ name, token, port, domains = ['claude.ai', 'chatgpt.com'] }) {
    this.name = name; this.local = { token, port }; this.session = {}; this.registered = new Map(); this.tabs = new Map()
    this.alarms = {}; this.granted = true; this.nextTabId = 100; this.sw = null; this.log = []; this.maxBytes = {}; this.hostTimers = new Set()
    this.domains = domains
  }
  hostTimer(fn, ms) { const h = setTimeout(() => { this.hostTimers.delete(h); fn() }, ms); this.hostTimers.add(h); return h }
  ensureSW() { if (!this.sw || this.sw.dead) { this.sw = new ServiceWorker(this); this.log.push(['sw-start']) } return this.sw }
  startup() { const sw = this.ensureSW(); sw.fire('runtime.onStartup') ; return sw }
  killSW() { if (this.sw) { this.sw.kill(); this.log.push(['sw-killed']) } this.sw = null }
  /** Chrome quits and relaunches with session restore: SW gone, storage.session wiped, tabs reopen with new ids. */
  restartChrome() {
    const urls = [...this.tabs.values()].map((t) => t.url)
    this.killSW()
    for (const t of this.tabs.values()) t.page.closed = true
    this.tabs.clear(); this.session = {}; this.nextTabId += 1000
    const sw = this.startup()
    return urls.map((u, i) => this.openTab(u, { active: i === 0, silentCreate: true }))
  }
  async sendFromPage(tabId, frameId, msg) {
    const t = this.tabs.get(tabId)
    if (!t) throw new Error('tab gone')
    const sw = this.ensureSW()
    const sender = { tab: { id: tabId, url: t.url, openerTabId: t.openerTabId }, frameId, url: t.url }
    return await new Promise((resolve) => {
      let async = false
      for (const fn of sw.ev['runtime.onMessage']?.fns ?? []) if (fn(msg, sender, resolve) === true) async = true
      if (!async) resolve(undefined)
    })
  }
  matchesRegistered(url) {
    for (const s of this.registered.values()) if (!s.world && s.matches.some((m) => globToRe(m).test(url))) return true
    return false
  }
  openTab(url, { openerTabId, active = true, silentCreate = false } = {}) {
    const id = this.nextTabId++
    if (active) for (const t of this.tabs.values()) t.active = false
    const tab = { id, url, active, openerTabId }
    tab.page = new Page(this, id, url)
    this.tabs.set(id, tab)
    if (!silentCreate) this.ensureSW().fire('tabs.onCreated', { id, url, openerTabId })
    // document_start: registered content scripts run in the new document.
    if (this.matchesRegistered(url)) tab.page.injectWatch()
    this.ensureSW().fire('tabs.onUpdated', id, { status: 'complete' }, { id, url })
    if (active) this.ensureSW().fire('tabs.onActivated', { tabId: id, windowId: 1 })
    return tab
  }
  closeTab(id) {
    const t = this.tabs.get(id)
    if (!t) return
    t.page.closed = true
    this.tabs.delete(id)
    this.ensureSW().fire('tabs.onRemoved', id, { windowId: 1, isWindowClosing: false })
  }
  dispose() { this.killSW(); for (const h of this.hostTimers) clearTimeout(h); for (const t of this.tabs.values()) t.page.closed = true }
}

export { sleep }
