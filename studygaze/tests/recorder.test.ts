import { promises as fs } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BrowserWindow } from 'electron'
import type { StudyActivity } from '@shared/study'
import type { BrowserBridge } from '../src/main/browser-bridge'
import { asComments, Recorder } from '../src/main/recorder'
import { StudyController } from '../src/main/study'

const { windows } = vi.hoisted(() => ({ windows: [] as object[] }))
vi.mock('electron', () => ({
  powerSaveBlocker: { start: vi.fn(() => 5), stop: vi.fn() },
  BrowserWindow: { getAllWindows: () => windows, getFocusedWindow: () => null }
}))

const LIST = 'numpy==1.26.4 \\\n    --hash=sha256:aa\ntobii-research==2.1.0 ; python_full_version == "3.10.*" \\\n    --hash=sha256:bb\n'
let root: string
let home: string

/** A build as it is installed: the app's own Python, its source, and the list of what eye tracking adds. */
async function installed(at: string, python = '#!/bin/sh\nexit 0\n'): Promise<Recorder> {
  await fs.mkdir(join(at, 'python', 'bin'), { recursive: true })
  await fs.mkdir(join(at, 'studytrace'), { recursive: true })
  await fs.writeFile(join(at, 'python', 'bin', 'python3.10'), python, { mode: 0o755 })
  await fs.writeFile(join(at, 'studytrace', 'config.toml'), '# StudyTrace configuration. Edit it.\n[screen]\nfps = 30  # frames a second\n')
  await fs.writeFile(join(at, 'eye-tracking.txt'), LIST)
  const recorder = new Recorder(join(at, 'studytrace'), home, join(at, 'python', 'bin', 'python3.10'), { list: join(at, 'eye-tracking.txt'), wheels: join(at, 'wheels') })
  await recorder.initialize()
  return recorder
}

beforeEach(async () => {
  // However full the Mac is that runs the tests.
  vi.spyOn(fs, 'statfs').mockResolvedValue({ bavail: 1e6, bsize: 4096 } as never)
  root = await fs.realpath(await fs.mkdtemp(join(tmpdir(), 'studygaze-recorder-')))
  home = join(root, 'Application Support')
})
afterEach(async () => { windows.length = 0; vi.restoreAllMocks(); await fs.rm(root, { recursive: true, force: true }) })

describe('the recorder in the app', () => {
  it('starts with the shipped settings as comments, and keeps what the researcher set', async () => {
    const recorder = await installed(join(root, 'app'))
    const settings = await fs.readFile(recorder.config, 'utf8')
    expect(settings).toContain('[screen]\n# fps = 30  # frames a second')
    expect(settings).not.toContain('StudyTrace configuration')
    await fs.writeFile(recorder.config, '[screen]\nfps = 60\n')
    await recorder.initialize()
    expect(await fs.readFile(recorder.config, 'utf8')).toBe('[screen]\nfps = 60\n')
  })

  it('leaves section names and comments of the settings alone', () => {
    expect(asComments('# a note\n[gaze]\nkind = "tobii"\n  indented = 1\n')).toBe('# a note\n[gaze]\n# kind = "tobii"\n  indented = 1\n')
  })

  it('records with its own Python until eye tracking is added, and finds the part again after the app moved', async () => {
    const recorder = await installed(join(root, 'app'))
    expect(recorder).toMatchObject({ eyeTracking: false, python: join(root, 'app', 'python', 'bin', 'python3.10') })
    expect(await recorder.size()).toBe(2)
    const { python } = await recorder.adding()
    await recorder.added()
    expect(recorder).toMatchObject({ eyeTracking: true, python })

    await fs.rename(join(root, 'app'), join(root, 'Applications'))
    const moved = await installed(join(root, 'Applications'))
    expect(moved.eyeTracking).toBe(true)
    expect(await fs.readlink(moved.python)).toBe(join(root, 'Applications', 'python', 'bin', 'python3.10'))
    expect(await fs.readFile(join(home, 'eye-tracking', 'pyvenv.cfg'), 'utf8')).toContain(join(root, 'Applications', 'python', 'bin'))
  })

  it('asks for eye tracking again only when a new version needs other packages', async () => {
    const recorder = await installed(join(root, 'app'))
    await recorder.adding()
    await recorder.added()
    await fs.writeFile(join(root, 'app', 'eye-tracking.txt'), LIST.replace('sha256:aa', 'sha256:cc'))
    await recorder.initialize()
    expect(recorder.eyeTracking).toBe(true)
    await fs.writeFile(join(root, 'app', 'eye-tracking.txt'), LIST.replace('2.1.0', '2.2.0'))
    await recorder.initialize()
    expect(recorder.eyeTracking).toBe(false)
  })

  it('needs free space before it downloads anything', async () => {
    const recorder = await installed(join(root, 'app'))
    vi.spyOn(fs, 'statfs').mockResolvedValue({ bavail: 1000, bsize: 4096 } as never)
    await expect(recorder.adding()).rejects.toThrow('2 GB of free space')
    await expect(fs.access(join(home, 'eye-tracking'))).rejects.toThrow()
  })

  it('has nothing to add in a checkout', async () => {
    const recorder = new Recorder(root, root, '/python')
    await recorder.initialize()
    expect(recorder).toMatchObject({ eyeTracking: true, python: '/python', config: join(root, 'config.toml') })
    await expect(fs.access(recorder.config)).rejects.toThrow()
    await expect(recorder.adding()).rejects.toThrow('already here')
  })
})

describe('adding eye tracking', () => {
  const browser = { snapshot: () => ({}), setAllowlist: vi.fn(), dispose: vi.fn() } as unknown as BrowserBridge

  async function add(python: string): Promise<{ seen: StudyActivity[]; recorder: Recorder; run: () => Promise<StudyActivity | null>; controller: StudyController }> {
    const seen: StudyActivity[] = []
    const win = { isDestroyed: () => false, webContents: { send: (_: string, value: StudyActivity) => { if (value) seen.push({ ...value }) } } } as unknown as BrowserWindow
    windows.push(win)
    const recorder = await installed(join(root, 'app'), python)
    const controller = new StudyController(win, join(home, 'studytrace.json'), '', browser, recorder)
    await controller.initialize()
    const input = { role: 'pilot', participant: '', session: '', consent: false } as never
    return { seen, recorder, controller, run: async () => (await controller.run('add-eye-tracking', input)).activity }
  }

  it('says how far it is, and sessions can record gaze afterwards', async () => {
    const { seen, recorder, run, controller } = await add(`#!/bin/sh
echo "Looking in links: /Applications/StudyGaze.app/wheels"
echo "Collecting numpy==1.26.4 (from -r list)"
echo "  Downloading numpy-1.26.4.whl (13 MB)"
echo "WARNING: Retrying (Retry(total=4)) after connection broken" >&2
sleep 0.1
printf "Processing /Applications/StudyGaze.app/wheels/tobii"; sleep 0.1; echo "_research.whl"
echo "Installing collected packages: numpy, tobii-research"
echo "  Attempting uninstall: setuptools"
echo "Successfully installed numpy-1.26.4 tobii-research-2.1.0"
`)
    expect((await controller.snapshot()).eyeTracking).toBe(false)
    expect(await run()).toMatchObject({ running: false, exitCode: 0 })
    expect(seen.at(-1)!.output).toBe('Downloading, 1 of 2\nWaiting for PyPI\nDownloading, 2 of 2\nUnpacking\nChecking it\n')
    expect(recorder.eyeTracking).toBe(true)
    expect((await controller.snapshot()).eyeTracking).toBe(true)
  })

  it('stays off after a failure, and says what to do', async () => {
    const { recorder, run } = await add('#!/bin/sh\necho "ERROR: Could not find a version that satisfies the requirement" >&2\nexit 1\n')
    expect(await run()).toMatchObject({ running: false, exitCode: 1, output: expect.stringContaining('Check the internet connection') })
    expect(recorder.eyeTracking).toBe(false)
  })

  it('uses it once, and stays off if it doesn’t start', async () => {
    const { recorder, run } = await add('#!/bin/sh\n[ "$1" = -m ] && exit 0\necho "Traceback" >&2\necho "ImportError: no suitable image" >&2\nexit 1\n')
    expect(await run()).toMatchObject({ exitCode: 1, output: 'Checking it\nERROR: Eye tracking was added but doesn’t start. ImportError: no suitable image\n' })
    expect(recorder.eyeTracking).toBe(false)
  })
})
