// The built page script (browser-extension/vendor/bb-watch.js) on a minimal fake chat page: which turns it records as
// new. A conversation reopened from the sidebar must not count as prompts the participant made now.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createContext, runInContext } from 'node:vm'
import { describe, expect, it } from 'vitest'

const SCRIPT = readFileSync(join(__dirname, '../browser-extension/vendor/bb-watch.js'), 'utf8')

class Node {
  nodeType = 1
  parentElement: Node | null = null
  constructor(public attrs: Record<string, string> = {}, public text = '', public children: Node[] = []) {
    for (const kid of children) kid.parentElement = this
  }
  getAttribute(name: string): string | null { return name in this.attrs ? this.attrs[name] : null }
  hasAttribute(name: string): boolean { return name in this.attrs }
  get innerText(): string { return this.children.length ? this.children.map((kid) => kid.innerText).join('\n') : this.text }
  matches(selector: string): boolean { return selector.split(',').some((one) => matchOne(this, one.trim())) }
  closest(selector: string): Node | null {
    for (let node: Node | null = this; node; node = node.parentElement) if (node.matches(selector)) return node
    return null
  }
  querySelector(selector: string): Node | null { return this.querySelectorAll(selector)[0] ?? null }
  querySelectorAll(selector: string): Node[] {
    const out: Node[] = []
    const walk = (node: Node): void => { for (const kid of node.children) { if (kid.matches(selector)) out.push(kid); walk(kid) } }
    walk(this)
    return out
  }
}

function matchOne(node: Node, selector: string): boolean {
  const match = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(selector)
  if (!match) return false
  return match[2] === undefined ? match[1] in node.attrs : node.attrs[match[1]] === match[2]
}

/** Holds what the page's MutationObserver is shown; the test reports each change as it makes it. */
class FakeMutationObserver {
  static all: FakeMutationObserver[] = []
  on = false
  constructor(public callback: (records: object[]) => void) { FakeMutationObserver.all.push(this) }
  observe(): void { this.on = true }
  disconnect(): void { this.on = false }
  takeRecords(): object[] { return [] }
}

type Sent = { k: string; site?: string; messageId?: string; revision?: number; role?: string; text?: string; conversation?: string; initial?: boolean; t?: number; mono?: number; seenAt?: number }

/** On another host than ChatGPT's the messages are marked as a study's own prototype marks them. */
function page(host = 'chatgpt.com') {
  const start = 1_800_000_000_000 // a whole minute, as Chrome's once-a-minute timer runs are
  let now = start
  const RealDate = Date
  class FakeDate extends RealDate {
    constructor(...args: []) { super(...((args.length ? args : [now]) as [])) }
    static now(): number { return now }
  }
  const intervals: (() => void)[] = []
  let timeouts: { run: () => void; at: number }[] = []
  const body = new Node()
  const listeners: Record<string, ((event: unknown) => void)[]> = {}
  const document = {
    body, title: 'ChatGPT', hidden: false, visibilityState: 'visible',
    addEventListener: (type: string, listener: (event: unknown) => void) => { (listeners[type] ??= []).push(listener) },
    removeEventListener() {}, dispatchEvent: () => true, getElementById: () => null,
    querySelectorAll: (selector: string) => body.querySelectorAll(selector),
    querySelector: (selector: string) => body.querySelectorAll(selector)[0] ?? null,
  }
  const sent: Sent[] = []
  FakeMutationObserver.all = []
  const location = { href: `https://${host}/`, pathname: '/', host, hostname: host }
  const context: Record<string, unknown> = {
    document, location, Date: FakeDate, Math, JSON, crypto: globalThis.crypto, CSS: { escape: (text: string) => text },
    performance: { timeOrigin: start, now: () => now - start }, MutationObserver: FakeMutationObserver,
    CustomEvent: class { constructor(public type: string, public init?: { detail?: unknown }) {} },
    setTimeout: (run: () => void, ms?: number) => { timeouts.push({ run, at: now + (ms ?? 0) }); return timeouts.length },
    clearTimeout() {},
    setInterval: (run: () => void, ms: number) => { if (ms === 1000) intervals.push(run); return intervals.length },
    chrome: { runtime: { lastError: undefined, sendMessage(message: { cmd: string; events?: typeof sent }, reply: (answer: object) => void) {
      if (message.cmd === 'bb-watch-hello') return reply({ armed: true })
      if (message.cmd === 'bb-watch') { sent.push(...(message.events ?? [])); return reply({ shipped: true, armed: true }) }
    } } },
  }
  context.window = context
  context.addEventListener = () => {}
  context.removeEventListener = () => {}
  createContext(context)
  runInContext(SCRIPT, context)
  const changed = (record: object): void => {
    for (const observer of FakeMutationObserver.all) if (observer.on) observer.callback([record])
  }
  return {
    start,
    get now() { return now },
    /** `throttled`: the page's repeating timers run once a minute, as Chrome runs them in a tab hidden for 5 minutes. */
    wait(ms: number, { throttled = false } = {}): void {
      for (const end = now + ms; now < end;) {
        now += 250
        const due = timeouts.filter((timeout) => timeout.at <= now)
        timeouts = timeouts.filter((timeout) => timeout.at > now)
        for (const timeout of due) timeout.run()
        if (now % (throttled ? 60_000 : 1000) === 0) for (const run of intervals) run()
      }
    },
    show(path: string, turns: [string, string, string][], { streaming = false } = {}): void {
      location.pathname = path
      location.href = `https://${host}${path}`
      body.children = turns.map(([role, id, text]) => new Node(
        host === 'chatgpt.com' ? { 'data-message-author-role': role, 'data-message-id': id } : { 'data-chat-role': role }, text))
      if (streaming) body.children.push(new Node({ 'data-testid': 'stop-button' }))
      for (const node of body.children) node.parentElement = body
      changed({ type: 'childList', target: body, addedNodes: body.children })
    },
    /** The site changed its markup, so its messages are not known as such. */
    unmarked(path: string, text: string): void {
      location.pathname = path
      body.children = [new Node({}, text)]
    },
    /** The last message's text changes in place and the site stops streaming. */
    finish(text: string): void {
      body.children = body.children.filter((node) => !node.hasAttribute('data-testid'))
      const last = body.children[body.children.length - 1]
      last.text = text
      changed({ type: 'characterData', target: { nodeType: 3, parentElement: last }, addedNodes: [] })
    },
    hide(hidden = true): void {
      document.hidden = hidden
      document.visibilityState = hidden ? 'hidden' : 'visible'
      for (const listener of listeners.visibilitychange ?? []) listener({})
    },
    chat: () => sent.filter((event) => event.k === 'chat'),
    pages: () => sent.filter((event) => event.k === 'page').map((event) => event.text),
    kinds: () => sent.map((event) => event.k),
    type(): void {
      for (const listener of listeners.keydown ?? []) listener({ isTrusted: true, key: 'Enter', code: 'Enter', composedPath: () => [], target: null })
    },
    recorded: () => sent.filter((event) => event.k === 'chat')
      .map((event) => `${event.conversation} ${event.role}: ${event.text}${event.initial ? ' (history)' : ''}`),
  }
}

describe('recorded AI conversation turns', () => {
  it('keeps the page’s text only of a chat whose messages it does not recognise, when it changed', () => {
    const known = page()
    known.show('/c/one', [['user', 'u1', 'Why does it fail?'], ['assistant', 'a1', 'The loop ends early.']])
    known.wait(20_000)
    expect(known.pages()).toEqual([])

    const changed = page()
    changed.unmarked('/c/two', 'Why does it fail?')
    changed.wait(9_000)
    expect(changed.pages()).toEqual([])
    changed.wait(9_000)
    changed.unmarked('/c/two', 'Why does it fail? The loop ends early.')
    changed.wait(9_000)
    expect(changed.pages()).toEqual(['Why does it fail?', 'Why does it fail? The loop ends early.'])
    expect(changed.kinds().filter((kind) => kind === 'chat-unrecognized')).toHaveLength(1)
  })

  it('counts only the turns the participant made now, however conversations are opened', () => {
    const tab = page()
    tab.show('/c/A', [['user', 'a1', 'old question'], ['assistant', 'a2', 'old answer']])
    tab.wait(3000)
    tab.show('/c/A', [['user', 'a1', 'old question'], ['assistant', 'a2', 'old answer'],
      ['user', 'a3', 'asked now'], ['assistant', 'a4', 'answered now']])
    tab.type()
    tab.wait(4000)
    // Within seconds of typing, an older conversation from the sidebar: no page load.
    tab.show('/c/B', [['user', 'b1', 'asked last week'], ['assistant', 'b2', 'answered last week']])
    tab.wait(4000)
    // The empty new-chat page, the first prompt typed there, and the chat moving to its own URL.
    tab.show('/', [])
    tab.wait(2000)
    tab.type()
    tab.show('/c/N', [['user', 'n1', 'first prompt of a new chat'], ['assistant', 'n2', 'its answer']])
    tab.wait(4000)
    // Later, from the home page, another older conversation, without typing.
    tab.wait(40_000)
    tab.show('/', [])
    tab.wait(2000)
    tab.show('/c/C', [['user', 'c1', 'older still'], ['assistant', 'c2', 'older answer']])
    tab.wait(4000)
    expect(tab.recorded()).toEqual([
      '/c/A user: old question (history)', '/c/A assistant: old answer (history)',
      '/c/A user: asked now', '/c/A assistant: answered now',
      '/c/B user: asked last week (history)', '/c/B assistant: answered last week (history)',
      '/c/N user: first prompt of a new chat', '/c/N assistant: its answer',
      '/c/C user: older still (history)', '/c/C assistant: older answer (history)',
    ])
  })

  it('dates a reply that finished in a background tab by when its text last changed', () => {
    const tab = page()
    const at = (ms: number) => tab.start + ms
    tab.show('/c/A', [['user', 'a1', 'old question'], ['assistant', 'a2', 'old answer']])
    tab.wait(3000)
    const asked: [string, string, string][] = [['user', 'a1', 'old question'], ['assistant', 'a2', 'old answer'], ['user', 'a3', 'asked now']]
    tab.show('/c/A', asked)
    tab.type()
    tab.wait(2000)
    // The participant works in the IDE. After 5 minutes Chrome runs this tab's repeating timers once a minute.
    tab.hide()
    tab.wait(5 * 60_000)
    tab.wait(45_000, { throttled: true })
    expect(tab.now).toBe(at(350_000))
    tab.show('/c/A', [...asked, ['assistant', 'a4', 'The first part']], { streaming: true })
    tab.wait(20_000, { throttled: true }) // the once-a-minute run at 6:00 sees it streaming
    tab.finish('The first part, and the rest.') // done at 6:10
    tab.wait(150_000, { throttled: true }) // runs at 7:00 and 8:00
    tab.hide(false)
    tab.wait(3000)
    tab.show('/c/A', [...asked, ['assistant', 'a4', 'The first part, and the rest.'], ['user', 'a5', 'thanks']])
    tab.type()
    tab.wait(3000)

    expect(tab.recorded()).toEqual([
      '/c/A user: old question (history)', '/c/A assistant: old answer (history)',
      '/c/A user: asked now', '/c/A assistant: The first part, and the rest.', '/c/A user: thanks',
    ])
    const [, , prompt, reply, thanks] = tab.chat()
    // Scanned once a minute, the reply was seen at 7:00 (it would have been recorded at 8:00 before), and is dated 6:10.
    expect(reply).toMatchObject({ t: at(370_000), mono: at(370_000), seenAt: at(420_000) })
    // Turns seen by the scan every second are dated as before: by that scan.
    expect(prompt).toMatchObject({ t: at(4000), mono: at(4000) })
    expect(thanks).toMatchObject({ t: at(524_000), mono: at(524_000) })
    expect('seenAt' in prompt || 'seenAt' in thanks).toBe(false)
  })
})

describe('the chat of a study’s own prototype', () => {
  it('counts each prompt once, also after the chat was cleared for the next task', () => {
    const tab = page('study.example.org')
    tab.wait(3000)
    tab.show('/task', [['assistant', '', 'How can I help?']])
    tab.wait(3000)
    tab.type()
    tab.show('/task', [['assistant', '', 'How can I help?'], ['user', '', 'Shorten it'], ['assistant', '', 'Dear']])
    tab.wait(1000)
    tab.finish('Dear landlord')
    tab.wait(3000)
    tab.show('/task', [['assistant', '', 'How can I help?']])
    tab.wait(3000)
    tab.type()
    tab.show('/task', [['user', '', 'Shorten it'], ['assistant', '', 'Hi']]) // the greeting goes with the first prompt
    tab.wait(3000)
    expect(tab.recorded()).toEqual([
      '/task assistant: How can I help?',
      '/task user: Shorten it', '/task assistant: Dear landlord',
      '/task user: Shorten it', '/task assistant: Hi',
    ])
    expect(tab.chat().every(({ site, revision }) => site === 'study.example.org' && !revision)).toBe(true)
    expect(new Set(tab.chat().map(({ messageId }) => messageId)).size).toBe(5)
  })

  it('takes what comes before the participant did anything, or all at once, for history', () => {
    const tab = page('study.example.org')
    tab.wait(3000)
    tab.show('/', [['user', '', 'asked before the page was loaded again'], ['assistant', '', 'answered']])
    tab.wait(3000)
    tab.show('/', [])
    tab.type()
    tab.wait(3000)
    tab.show('/', [['user', '', 'one'], ['assistant', '', 'two'], ['user', '', 'three']])
    tab.wait(3000)
    expect(tab.recorded()).toEqual([
      '/ user: asked before the page was loaded again (history)', '/ assistant: answered (history)',
      '/ user: one (history)', '/ assistant: two (history)', '/ user: three (history)',
    ])
  })

  it('leaves a page without marks alone', () => {
    const tab = page('example.org')
    tab.wait(20_000)
    expect(tab.chat()).toEqual([])
  })
})
