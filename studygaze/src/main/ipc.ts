import { app, type BrowserWindow } from 'electron'
import { join } from 'node:path'
import { StudyController, type AppParts } from './study'
import { BrowserBridge } from './browser-bridge'
import { Recorder } from './recorder'
import { broadcast } from './windows'

export interface IpcContext {
  study: StudyController
  dispose: () => Promise<void>
}

/** A build carries its own, in recorder/ (scripts/build_recorder.py). In development it is studytrace/ beside this folder. */
function recorder(): Recorder {
  const own = join(process.resourcesPath, 'recorder')
  const checkout = join(app.getAppPath(), '..', 'studytrace')
  return app.isPackaged
    ? new Recorder(join(own, 'studytrace'), app.getPath('userData'), join(own, 'python', 'bin', 'python3.10'),
      { list: join(own, 'eye-tracking.txt'), wheels: join(own, 'wheels') })
    : new Recorder(checkout, checkout, join(checkout, '.venv', 'bin', 'python'))
}

export async function setupIpc(win: BrowserWindow, parts: AppParts): Promise<IpcContext> {
  const browser = new BrowserBridge({
    port: 8765,
    tokenFile: join(app.getPath('userData'), 'browser-bridge-token'),
    extensionPath: app.isPackaged
      ? join(process.resourcesPath, 'browser-extension')
      : join(app.getAppPath(), 'browser-extension'),
    onStatus: (status) => broadcast('study:browser-status', status)
  })
  await browser.initialize().catch((error) => console.error('Browser capture unavailable', error))
  const study = new StudyController(
    win,
    join(app.getPath('userData'), 'studytrace.json'),
    join(
      app.isPackaged
        ? join(process.resourcesPath, 'bridge')
        : join(app.getAppPath(), 'src', 'main', 'bridge'),
      'studygaze_bridge.py'
    ),
    browser,
    recorder(),
    { example: join(app.isPackaged ? process.resourcesPath : app.getAppPath(), 'example'), badge: (text) => app.dock?.setBadge(text), ...parts }
  )
  await study.initialize().catch(console.error)
  const unregisterStudy = study.register()
  return {
    study,
    dispose: async () => {
      unregisterStudy()
      await study.dispose()
    }
  }
}
