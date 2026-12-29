import { promises as fs } from 'node:fs'
import { dirname, join } from 'node:path'

const gigabytes = 2

/** StudyTrace's settings with every value as a comment: a new version's values apply until the researcher sets one. */
export const asComments = (config: string): string => config.replace(/^(?=[a-z_]+ *=)/gm, '# ')
  .replace(/^# StudyTrace configuration\..*$/m, '# StudyTrace’s settings on this computer. Remove the # before a line to change its value.')

/** pip's output as a researcher needs it: how far it is, and what went wrong. */
export function progress(packages: number): (text: string) => string {
  let started = 0
  let unfinished = ''
  return (text) => {
    const lines = (unfinished + text).split('\n')
    unfinished = lines.pop()!
    return lines.map((line) => {
      if (/^(Collecting|Processing) /.test(line)) return `Downloading, ${++started} of ${packages}\n`
      if (line.startsWith('Installing collected packages')) return 'Unpacking\n'
      if (line.startsWith('WARNING: Retrying')) return 'Waiting for PyPI\n'
      if (!line.startsWith('ERROR: ')) return ''
      // Every version in the list exists, so one that isn't found means no connection.
      return /find a version|No matching distribution|Connection|Timeout/.test(line)
        ? 'ERROR: PyPI can’t be reached. Check the internet connection, then add it again.\n' : `${line}\n`
    }).join('')
  }
}

/**
 * What records on this Mac: StudyTrace's source, a Python for it, and the folder with this Mac's settings.
 *
 * A build carries all of it except the eye-tracking part, which the researcher adds once. That part is a Python environment of its
 * own on top of the one in the app, so CodeGRITS can run it too, and an app that moved or was updated keeps it.
 */
export class Recorder {
  /** Whether sessions can record gaze. */
  eyeTracking: boolean
  private readonly part: string

  constructor(
    /** Holds src/studytrace and config.toml. */
    readonly source: string,
    /** config.toml, CodeGRITS's output and the eye-tracking part are here. */
    readonly home: string,
    private readonly ownPython: string,
    /** The exact packages of the eye-tracking part, and the wheels that come with the app. Without it nothing can be added: a checkout has them. */
    private readonly packages?: { list: string; wheels: string }
  ) {
    this.part = join(home, 'eye-tracking')
    this.eyeTracking = !packages
  }

  get python(): string { return this.packages && this.eyeTracking ? join(this.part, 'bin', 'python') : this.ownPython }
  get config(): string { return join(this.home, 'config.toml') }

  async initialize(): Promise<void> {
    if (!this.packages) return
    await fs.mkdir(this.home, { recursive: true })
    const shipped = await fs.readFile(join(this.source, 'config.toml'), 'utf8')
    await fs.writeFile(this.config, asComments(shipped), { flag: 'wx' }).catch((error) => { if (error.code !== 'EEXIST') throw error })
    this.eyeTracking = await fs.readFile(join(this.part, 'added'), 'utf8').catch(() => '') === (await this.versions()).join('\n')
    if (this.eyeTracking) await this.link()
  }

  /** The command that adds eye tracking. Run again after a failure, it goes on from what was already downloaded. */
  async adding(): Promise<{ python: string; args: string[] }> {
    if (!this.packages) throw new Error('Eye tracking is already here.')
    const { bavail, bsize } = await fs.statfs(this.home)
    if (bavail * bsize < gigabytes * 1e9) throw new Error(`Eye tracking needs ${gigabytes} GB of free space on this computer.`)
    await this.link()
    return { python: join(this.part, 'bin', 'python'), args: ['-m', 'pip', 'install', '--disable-pip-version-check', '--no-input',
      '--progress-bar', 'off', '--no-deps', '--require-hashes', '--only-binary', ':all:', '--cache-dir', join(this.part, 'downloads'),
      '--find-links', this.packages.wheels, '--requirement', this.packages.list] }
  }

  async added(): Promise<void> {
    await fs.writeFile(join(this.part, 'added'), (await this.versions()).join('\n'))
    await fs.rm(join(this.part, 'downloads'), { recursive: true, force: true })
    this.eyeTracking = true
  }

  /** How many packages the part has, to say how far it is. */
  async size(): Promise<number> {
    return this.packages ? (await this.versions()).length : 0
  }

  /** What the part must have. The checksums are left out: the wheels built with the app have new ones in every build. */
  private async versions(): Promise<string[]> {
    return (await fs.readFile(this.packages!.list, 'utf8')).match(/^[\w.-]+==\S+/gm)!
  }

  /** Points the part at the app's Python, wherever the app is now. This is all a virtual environment is. */
  private async link(): Promise<void> {
    const bin = join(this.part, 'bin')
    await fs.mkdir(bin, { recursive: true })
    await fs.writeFile(join(this.part, 'pyvenv.cfg'), `home = ${dirname(this.ownPython)}\ninclude-system-site-packages = true\n`)
    for (const name of ['python', 'python3']) {
      await fs.rm(join(bin, name), { force: true })
      await fs.symlink(this.ownPython, join(bin, name))
    }
  }
}
