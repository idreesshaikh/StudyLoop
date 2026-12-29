import { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, nativeTheme, protocol, screen, shell, type BrowserWindowConstructorOptions } from 'electron'
import { promises as fs, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { setupIpc, type IpcContext } from './ipc'
import { videoResponse } from './media'
import { studyActions, studyList } from './menu'
import { linkIn } from './studyloop'
import { hide, toFront, toResearcher } from './windows'
import type { MenuCommand } from '@shared/study'
import { MAC } from '@shared/system'

// On Wayland no app may place its own windows, which StudyGaze does as soon as there is a second display. An older one may.
const X11 = '--ozone-platform=x11'
if (process.env.WAYLAND_DISPLAY && !process.argv.includes(X11)) process.execve?.(process.execPath, [process.execPath, X11, ...process.argv.slice(1)], process.env)

app.setName('StudyGaze')

const userDataOverride = process.env.STUDYGAZE_USER_DATA
if (userDataOverride) app.setPath('userData', userDataOverride)

protocol.registerSchemesAsPrivileged([
  {
    scheme: 'gaze-media',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      stream: true,
      corsEnabled: true
    }
  }
])

let mainWindow: BrowserWindow | null = null
let settingsWindow: BrowserWindow | null = null
let ipcContext: IpcContext | null = null
let cleanupStarted = false
let confirmedQuit = false
let quitConfirmationOpen = false

// Light unless the researcher chooses Dark or Automatic (View > Appearance). The renderer's
// prefers-color-scheme and native dialogs all follow nativeTheme.themeSource.
type Appearance = 'light' | 'dark' | 'system'
const APPEARANCES: Array<[Appearance, string]> = [['light', 'Light'], ['dark', 'Dark'], ['system', 'Automatic']]
const appearanceFile = (): string => join(app.getPath('userData'), 'appearance.json')

function savedAppearance(): Appearance {
  try {
    const value: unknown = JSON.parse(readFileSync(appearanceFile(), 'utf8'))?.appearance
    return value === 'dark' || value === 'system' ? value : 'light'
  } catch {
    return 'light'
  }
}

function chooseAppearance(appearance: Appearance): void {
  nativeTheme.themeSource = appearance
  try {
    const temporary = appearanceFile() + '.tmp'
    writeFileSync(temporary, JSON.stringify({ appearance }), { mode: 0o600 })
    renameSync(temporary, appearanceFile())
  } catch {
    // Not saved: the choice still holds until the app quits.
  }
  buildMenu()
}

const send = (command: MenuCommand, about?: string): void => mainWindow?.webContents.send('study:command', command, about)

/** The study StudyLoop hands over, until the window can take it. */
let link = linkIn(process.argv)
let listening = false
function receive(next = link): void {
  link = next
  if (!link || !listening) return
  send('receive-study', link)
  link = undefined
}
ipcMain.on('study:listening', () => { listening = true; receive() })

const guide = (page: string): string => app.isPackaged ? join(process.resourcesPath, `help/${page}.html`) : join(app.getAppPath(), `docs/${page}.md`)
const acknowledgements = (): string => join(app.isPackaged ? join(process.resourcesPath, 'licences') : app.getAppPath(), 'THIRD-PARTY-NOTICES.md')

function buildMenu(): void {
  const state = ipcContext?.study.menu ?? { studies: [], open: null, linked: false }
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {
      role: 'appMenu',
      submenu: [
        { role: 'about' }, { type: 'separator' },
        { label: 'Settings…', accelerator: 'CmdOrCtrl+,', click: openSettings }, { type: 'separator' },
        ...(MAC ? [{ role: 'services' as const }, { type: 'separator' as const },
          { role: 'hide' as const }, { role: 'hideOthers' as const }, { role: 'unhide' as const }, { type: 'separator' as const }] : []),
        { role: 'quit' }
      ]
    },
    {
      label: 'File',
      submenu: [
        { label: 'New Session', accelerator: 'CmdOrCtrl+N', enabled: state.open !== null, click: () => send('new-session') },
        { type: 'separator' },
        ...studyActions(state, send),
        { type: 'separator' },
        { role: 'close' }
      ]
    },
    { role: 'editMenu' },
    {
      label: 'View',
      submenu: [
        { label: 'Study', enabled: state.studies.length > 0, submenu: studyList(state, send) },
        { label: 'Find Session', accelerator: 'CmdOrCtrl+F', enabled: state.open !== null, click: () => send('find') },
        { type: 'separator' },
        // Reloading would clear what the researcher has typed; only the developer build offers it.
        ...(process.env.ELECTRON_RENDERER_URL
          ? [{ role: 'reload' as const }, { role: 'toggleDevTools' as const }, { type: 'separator' as const }] : []),
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' },
        {
          label: 'Appearance',
          submenu: APPEARANCES.map(([appearance, label]) => ({
            label, type: 'radio' as const, checked: nativeTheme.themeSource === appearance, click: () => chooseAppearance(appearance)
          }))
        },
        { type: 'separator' },
        { role: 'togglefullscreen' }
      ]
    },
    { role: 'windowMenu' },
    {
      role: 'help',
      submenu: [
        { label: 'StudyGaze Help', accelerator: MAC ? 'Cmd+?' : 'F1', click: () => void shell.openPath(guide('running-a-study')) },
        { label: 'Your First Session', click: () => void shell.openPath(guide('first-session')) },
        { label: 'Open Example Study', click: () => send('open-example') },
        { type: 'separator' },
        { label: 'Acknowledgements', click: () => void shell.openPath(acknowledgements()) }
      ]
    }
  ]))
}

function registerMediaProtocol(): void {
  protocol.handle('gaze-media', async (request) => {
    try {
      const url = new URL(request.url)
      if (url.hostname === 'study' && ipcContext) {
        const [participant, session, item, ...rest] = url.pathname.split('/').filter(Boolean).map(decodeURIComponent)
        if (participant === 'pictures' && !rest.length) return new Response(new Uint8Array(await fs.readFile(ipcContext.study.picturePath(session, item))), { headers: { 'access-control-allow-origin': '*' } })
        if (!rest.length && (item === 'screen' || item === 'replay')) {
          const path = await ipcContext.study.mediaPath({ participant, session }, item)
          if (path) return await videoResponse(path, request.headers.get('range'))
        }
      }
      return new Response('Not found', { status: 404 })
    } catch {
      return new Response('Not found', { status: 404 })
    }
  })
}

/** What every window has: the bridge to this process and nothing else of it, and links that open in the browser. */
function newWindow(options: BrowserWindowConstructorOptions): BrowserWindow {
  const window = new BrowserWindow({
    show: false,
    // The page's own colour, so the window never flashes before the page is drawn.
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#1c1c1e' : '#ffffff',
    webPreferences: { preload: join(__dirname, '../preload/index.js'), contextIsolation: true, nodeIntegration: false, sandbox: true },
    ...options
  })
  window.once('ready-to-show', () => window.show())
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) void shell.openExternal(url)
    return { action: 'deny' }
  })
  return window
}

function openSettings(): void {
  if (settingsWindow) return settingsWindow.show()
  const window = newWindow({ title: 'Settings', width: 600, height: 620, useContentSize: true, resizable: false, minimizable: false, maximizable: false, fullscreenable: false })
  settingsWindow = window
  if (!MAC) window.removeMenu()
  toResearcher(window)
  window.on('closed', () => { settingsWindow = null })
  void loadRenderer(window, 'settings')
}

/** The participant's whole screen, above the menu bar, the Dock and notifications. Esc closes it, also when its page hangs. */
function openPictures(): BrowserWindow {
  const window = newWindow({ ...screen.getPrimaryDisplay().bounds, title: 'Pictures', frame: false, backgroundColor: '#808080' })
  window.setAlwaysOnTop(true, 'screen-saver')
  if (MAC) window.setSimpleFullScreen(true)
  else window.setFullScreen(true)
  window.webContents.on('before-input-event', (event, key) => {
    if (key.key === 'Escape') window.destroy()
    else if (key.meta) event.preventDefault()
  })
  window.webContents.on('render-process-gone', () => window.destroy())
  window.once('show', () => app.focus({ steal: true }))
  void loadRenderer(window, 'pictures')
  return window
}

function createWindow(): BrowserWindow {
  const window = newWindow({
    title: 'StudyGaze', width: 1280, height: 840, minWidth: 1080, minHeight: 640,
    ...(MAC && { titleBarStyle: 'hiddenInset' as const, trafficLightPosition: { x: 20, y: 18 } })
  })

  toResearcher(window)
  // While it records, the window is away, and its questions come at their minute all the same.
  window.webContents.setBackgroundThrottling(false)
  window.on('close', (event) => {
    if (cleanupStarted || confirmedQuit) return
    if (ipcContext?.study.busy) {
      event.preventDefault()
      void dialog.showMessageBox(window, {
        type: 'warning',
        message: 'Study action in progress',
        detail: 'Finish or cancel the current study action before closing.',
        buttons: ['OK']
      })
    } else if (ipcContext?.study.hasOpenRecording) {
      event.preventDefault()
      hide(window)
    }
  })

  window.on('closed', () => {
    if (mainWindow === window) mainWindow = null
    settingsWindow?.close()
  })

  return window
}

async function loadRenderer(window: BrowserWindow, page = ''): Promise<void> {
  if (process.env.ELECTRON_RENDERER_URL) await window.loadURL(`${process.env.ELECTRON_RENDERER_URL}#${page}`)
  else await window.loadFile(join(__dirname, '../renderer/index.html'), { hash: page })
}

const hasLock = app.requestSingleInstanceLock()
if (!hasLock) {
  app.quit()
} else {
  app.on('second-instance', (_, args) => {
    if (mainWindow) toFront(mainWindow)
    receive(linkIn(args))
  })
  app.on('open-url', (event, url) => {
    event.preventDefault()
    if (mainWindow) toFront(mainWindow)
    receive(url)
  })

  process.env.STUDYGAZE_VERSION = app.getVersion() // StudyTrace, which it runs, writes it into each session
  app.whenReady().then(async () => {
    nativeTheme.themeSource = savedAppearance()
    registerMediaProtocol()
    buildMenu()
    if (!app.isPackaged) app.dock?.setIcon(await nativeImage.createThumbnailFromPath(join(app.getAppPath(), 'build/icon.icns'), { width: 512, height: 512 }))
    app.setAboutPanelOptions({
      applicationName: 'StudyGaze',
      applicationVersion: app.getVersion(),
      credits: 'Records study sessions with StudyTrace.\nEye tracking by Tobii.'
    })
    mainWindow = createWindow()
    try {
      ipcContext = await setupIpc(mainWindow, { changed: buildMenu, settings: openSettings, pictures: openPictures })
      buildMenu()
    } catch (error) {
      console.error('Failed to set up IPC', error)
    }
    await loadRenderer(mainWindow)
  })
}

app.on('window-all-closed', () => {
  app.quit()
})

app.on('before-quit', (event) => {
  if (cleanupStarted) return
  if (ipcContext?.study.busy) {
    event.preventDefault()
    if (mainWindow && !mainWindow.isDestroyed()) {
      toFront(mainWindow)
      void dialog.showMessageBox(mainWindow, {
        type: 'warning',
        message: 'Study action in progress',
        detail: 'Finish or cancel the current study action before quitting.',
        buttons: ['OK']
      })
    }
    return
  }
  if (ipcContext?.study.hasOpenRecording && !confirmedQuit && mainWindow && !mainWindow.isDestroyed()) {
    event.preventDefault()
    if (quitConfirmationOpen) return
    quitConfirmationOpen = true
    toFront(mainWindow)
    void dialog.showMessageBox(mainWindow, {
      type: 'warning',
      message: 'A study capture is still open.',
      detail: 'StudyTrace may keep recording in the background. Reopen StudyGaze to stop or recover the session.',
      buttons: ['Keep StudyGaze open', 'Quit StudyGaze'],
      defaultId: 0,
      cancelId: 0
    }).then(({ response }) => {
      quitConfirmationOpen = false
      if (response === 1) {
        confirmedQuit = true
        app.quit()
      }
    }).catch(() => { quitConfirmationOpen = false })
    return
  }
  cleanupStarted = true
  event.preventDefault()
  const context = ipcContext
  ipcContext = null
  void (context?.dispose() ?? Promise.resolve())
    .catch((error) => console.error('Cleanup failed', error))
    .finally(() => {
      app.exit(0)
    })
})
