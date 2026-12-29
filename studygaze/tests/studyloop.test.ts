import { promises as fs } from 'node:fs'
import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { dialog } from 'electron'
import type { BrowserBridge } from '../src/main/browser-bridge'
import { Recorder } from '../src/main/recorder'
import { StudyController } from '../src/main/study'
import { addressIn, linkIn } from '../src/main/studyloop'

vi.mock('electron', () => ({
  app: { show: vi.fn(), hide: vi.fn(), focus: vi.fn() },
  dialog: { showSaveDialog: vi.fn(), showOpenDialog: vi.fn(), showMessageBox: vi.fn() },
  shell: {}, screen: {}, powerSaveBlocker: {}, BrowserWindow: { getAllWindows: () => [] }
}))

let root: string
let server: Server
let sent: string[]
let leftOut: object[]
let studyFile: string
let link: string

beforeEach(async () => {
  root = await fs.mkdtemp(join(tmpdir(), 'studygaze-studyloop-'))
  studyFile = await fs.readFile(join(process.cwd(), 'demo/agent-debugging/protocol.yaml'), 'utf8')
  ;[sent, leftOut] = [[], []]
  server = createServer((request, answer) => {
    if (request.url === '/studies/s1/study-file') return answer.end(studyFile)
    if (request.url !== '/studies/s1/recordings') return answer.end('{}')
    let body = ''
    request.setEncoding('utf8').on('data', (text) => { body += text }).on('end', () => {
      sent.push(body)
      answer.end(JSON.stringify({ kind: 'studygaze', added: ['P01-S01'], updated: [], alreadyHere: [], leftOut }))
    })
  })
  await new Promise<void>((ready) => server.listen(0, '127.0.0.1', ready))
  link = `studygaze://study?from=${encodeURIComponent(`http://127.0.0.1:${(server.address() as AddressInfo).port}/studies/s1`)}`
})
afterEach(async () => {
  server.close()
  await fs.rm(root, { recursive: true, force: true })
})

const save = vi.mocked(dialog.showSaveDialog)
const create = (source = root): StudyController => new StudyController({} as never, join(root, 'preferences.json'), '',
  { snapshot: () => ({ allowlist: [] }), setAllowlist: () => {} } as unknown as BrowserBridge, new Recorder(source, root, process.env.STUDYTRACE_PYTHON ?? ''))

it('takes a study only from StudyLoop on this computer', () => {
  expect(linkIn(['StudyGaze', '--flag', link])).toBe(link)
  expect(addressIn(link)).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/studies\/s1$/)
  for (const from of ['https://example.org/studies/s1', 'http://127.0.0.1:80/studies/s1/../../other', 'http://127.0.0.1:80@example.org/studies/s1', 'file:///etc/passwd', '']) {
    expect(() => addressIn(`studygaze://study?from=${encodeURIComponent(from)}`)).toThrow('doesn’t come from StudyLoop')
  }
})

it('makes a study of what StudyLoop hands over, and brings the same one up to date the next time', async () => {
  const controller = create()
  await controller.initialize()
  save.mockResolvedValueOnce({ canceled: true, filePath: '' })
  expect(await controller.receiveStudy(link)).toBeNull()
  save.mockResolvedValueOnce({ canceled: false, filePath: join(root, 'Debugging') })
  const first = (await controller.receiveStudy(link))!.study!
  expect(first.plan!.tasks.length).toBeGreaterThan(0)
  expect(controller.menu.linked).toBe(true)
  save.mockClear()
  studyFile = studyFile.replace(first.plan!.title, 'Another title')
  const again = (await controller.receiveStudy(link))!.study!
  expect([again.folder, again.plan!.title]).toEqual([first.folder, 'Another title'])
  expect(save).not.toHaveBeenCalled()
  // The next time StudyGaze starts, it still knows where the study came from.
  const later = create()
  await later.initialize()
  expect(later.menu.linked).toBe(true)
  server.closeAllConnections()
  await new Promise((closed) => server.close(closed))
  await expect(later.receiveStudy(link)).rejects.toThrow('StudyLoop didn’t hand the study over')
})

if (process.env.STUDYTRACE_PYTHON) it('sends sessions back to StudyLoop, or saves a file while it isn’t open', async () => {
  const controller = create(join(process.cwd(), '..', 'studytrace'))
  await controller.initialize()
  save.mockResolvedValueOnce({ canceled: false, filePath: join(root, 'Debugging') })
  const { folder, plan } = (await controller.receiveStudy(link))!.study!
  save.mockClear()
  const put = async (path: string, value: object): Promise<void> => {
    await fs.mkdir(dirname(join(folder, path)), { recursive: true })
    await fs.writeFile(join(folder, path), JSON.stringify(value))
  }
  await put('P01/S01/metadata.json', { created_unix_ms: 1000, ended_unix_ms: 3900 })
  await put('P01/S01/studygaze-study.json', { studyId: plan!.studyId, studyName: plan!.title, taskId: plan!.tasks[0].id, condition: plan!.conditions[0], role: 'participant', plan })
  leftOut = [{ session: 'P02-S01', reason: 'Its condition isn’t in the protocol.' }]
  const said = await controller.exportForStudyLoop()
  expect(said).toMatch(/^1 session is in StudyLoop\n/)
  expect(said).toContain('note: P02-S01 was left out. Its condition isn’t in the protocol.')
  expect(sent).toHaveLength(1)
  expect(sent[0]).toContain('"sessionId": "P01-S01"')
  expect(save).not.toHaveBeenCalled()
  server.closeAllConnections()
  await new Promise((closed) => server.close(closed))
  save.mockResolvedValueOnce({ canceled: false, filePath: join(root, 'sessions.json') })
  expect(await controller.exportForStudyLoop()).toContain('1 session saved to “sessions.json”')
  expect(save.mock.lastCall!.at(-1)).toMatchObject({ message: expect.stringMatching(/^StudyLoop isn’t open, so this goes into a file\. Every finished session/) })
})
