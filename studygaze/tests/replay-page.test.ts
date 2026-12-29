// The page half of DOM replay (browser-extension/src/rrweb-record-entry.ts), bundled from source with rrweb replaced by
// a stub that hands the test rrweb's emit callback: which batches the page hands to the extension.
import { join } from 'node:path'
import { createContext, runInContext } from 'node:vm'
import { beforeAll, describe, expect, it } from 'vitest'

const EXTENSION = join(__dirname, '../browser-extension')
let SCRIPT = ''

beforeAll(async () => {
  const { build } = await import(join(EXTENSION, 'node_modules/esbuild/lib/main.js'))
  const bundle = await build({
    entryPoints: [join(EXTENSION, 'src/rrweb-record-entry.ts')], bundle: true, format: 'iife', write: false,
    target: 'chrome116', logLevel: 'warning',
    plugins: [{
      name: 'rrweb-stub',
      setup(build: { onResolve: Function; onLoad: Function }) {
        build.onResolve({ filter: /^rrweb$/ }, () => ({ path: 'rrweb', namespace: 'stub' }))
        build.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({
          loader: 'js',
          contents: `
            export function record(options) { globalThis.rrweb.emit = options.emit; return () => { globalThis.rrweb.emit = null } }
            record.takeFullSnapshot = (isCheckout) => { globalThis.rrweb.snapshots.push(isCheckout) }
            record.addCustomEvent = () => {}
            record.mirror = { getId: () => 1 }`
        }))
      }
    }]
  })
  SCRIPT = bundle.outputFiles[0].text
}, 60_000)

function page() {
  const rrweb = { emit: null as ((event: object) => void) | null, snapshots: [] as unknown[] }
  const batches: Record<string, unknown>[][] = []
  const context: Record<string, unknown> = {
    rrweb, crypto: globalThis.crypto, TextEncoder, addEventListener() {},
    document: { addEventListener() {}, removeEventListener() {} },
    setTimeout: () => 0, clearTimeout() {}, // batches go out when full or at stop
    chrome: { runtime: { sendMessage: async (message: { events: Record<string, unknown>[] }) => {
      batches.push(message.events)
      return { accepted: true }
    } } }
  }
  context.window = context
  context.top = context
  createContext(context)
  runInContext(SCRIPT, context)
  const rec = context.__bbRec as { start(id: string): boolean; stop(id: string): Promise<boolean>; snapshot(id: string): void }
  expect(rec.start('r1')).toBe(true)
  return { rec, rrweb, batches, emit: (event: object) => rrweb.emit?.(event) }
}

describe('DOM replay in the page', () => {
  it('puts a marker where an event is too large to send, and sends what comes after it', async () => {
    const { rec, batches, emit } = page()
    emit({ type: 3, timestamp: 10, data: { n: 1 } })
    emit({ type: 3, timestamp: 11, data: { text: 'x'.repeat(24 * 1024 * 1024) } })
    // Under 24 MB in characters, over it in UTF-8.
    emit({ type: 2, timestamp: 12, data: { text: 'é'.repeat(13 * 1024 * 1024) } })
    emit({ type: 3, timestamp: 13, data: { n: 2 } })
    expect(await rec.stop('r1')).toBe(true)
    const lost = (at: number) => ({ type: 5, timestamp: at, data: { tag: 'bb-dropped', payload: { reason: 'too-large', events: 1, from: at, to: at } } })
    expect(batches).toEqual([[{ type: 3, timestamp: 10, data: { n: 1 } }, lost(11), lost(12), { type: 3, timestamp: 13, data: { n: 2 } }]])
  })

  it('sends a batch once its events add up to 512 kB, so large events go out in several batches', async () => {
    const { rec, batches, emit } = page()
    for (let n = 1; n <= 3; n++) emit({ type: 3, timestamp: n, data: { n, text: 'x'.repeat(300_000) } })
    await rec.stop('r1')
    expect(batches.map((batch) => batch.map((event) => (event.data as { n: number }).n))).toEqual([[1, 2], [3]])
  })

  it('takes a full snapshot when the extension asks, for its own recording only', async () => {
    const { rec, rrweb } = page()
    rec.snapshot('another recording')
    expect(rrweb.snapshots).toEqual([])
    rec.snapshot('r1')
    expect(rrweb.snapshots).toEqual([true])
    await rec.stop('r1')
    rec.snapshot('r1')
    expect(rrweb.snapshots).toEqual([true])
  })
})
