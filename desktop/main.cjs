// StudyLoop as an app: a window for the server that the command `studyloop` starts. It answers this computer only.
const { app, BrowserWindow, Menu, dialog, session, shell } = require('electron')
const { spawn } = require('node:child_process')
const { join } = require('node:path')

const PYTHON = app.isPackaged ? join(process.resourcesPath, 'server', 'python', 'bin', 'python3') : join(__dirname, '..', '.venv', 'bin', 'python')
const SITE = 'https://idreesshaikh.github.io/StudyLoop/'
const running = new Set()
let main

/** Opens the researcher's own studies, or with 'example' the example study, which is deleted with its window. */
function open(...what) {
  const window = new BrowserWindow({ width: 1280, height: 860, minWidth: 720, minHeight: 540, title: 'StudyLoop' })
  // The page offers to record in StudyGaze where that is installed.
  if (app.getApplicationNameForProtocol('studygaze://')) window.webContents.userAgent += ' StudyGaze'
  // -I and -B: nothing from the researcher's own Python, and nothing written into the app. A port of its own, since a page
  // keeps its settings by address.
  const server = spawn(PYTHON, ['-I', '-B', '-u', '-m', 'middleware.launch', '--no-browser', '--port', '8460', ...what], { stdio: ['ignore', 'pipe', 'pipe'] })
  running.add(server)
  let base = '', said = '', closed = false
  window.loadFile(join(__dirname, 'opening.html'))

  const failed = () => {
    running.delete(server)
    // Once it named an address it isn't needed: if the studies are open already, it gives that address and ends.
    if (closed || base) return
    dialog.showErrorBox('StudyLoop couldn’t start', said.trim().slice(-600) || 'Its server stopped without a message.')
    window.destroy()
  }
  server.on('error', (error) => { said += error.message; failed() })
  server.on('close', failed)
  for (const stream of [server.stdout, server.stderr]) stream.setEncoding('utf8').on('data', (text) => {
    said = (said + text).slice(-4000)
    const found = !base && /open at (http:\/\/127\.0\.0\.1:\d+)/.exec(said)
    if (!found) return
    base = found[1]
    if (!closed) window.loadURL(base)
  })

  const own = (url) => base && new URL(url).origin === base
  const outside = (url) => {
    if (url === `${SITE}demo/`) open('example')
    else if (/^(https?|mailto|studygaze):/.test(url)) void shell.openExternal(url)
  }
  window.webContents.setWindowOpenHandler(({ url }) => { outside(url); return { action: 'deny' } })
  window.webContents.on('will-navigate', (event) => { if (!own(event.url)) { event.preventDefault(); outside(event.url) } })
  window.on('closed', () => { closed = true; if (main === window) main = undefined; server.kill('SIGINT') })
  return Object.assign(window, { go: (path) => base && window.loadURL(base + path) })
}

function menu() {
  const go = (label, path, accelerator) => ({ label, accelerator, click: () => { if (main) main.go(path); else main = open() } })
  const move = (label, accelerator, way) => ({ label, accelerator, click: (_, window) => window?.webContents.navigationHistory[way]() })
  const mac = process.platform === 'darwin'
  const settings = go('Settings…', '/settings', 'CmdOrCtrl+,')
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...mac ? [{ role: 'appMenu', submenu: [{ role: 'about' }, { type: 'separator' }, settings, { type: 'separator' }, { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' }, { role: 'quit' }] }] : [],
    { label: 'File', submenu: [go('Studies', '/', 'Shift+CmdOrCtrl+S'), { label: 'Open Example Study', click: () => open('example') }, { type: 'separator' }, ...mac ? [] : [settings], { role: mac ? 'close' : 'quit' }] },
    { role: 'editMenu' },
    { label: 'View', submenu: [move('Back', 'CmdOrCtrl+[', 'goBack'), move('Forward', 'CmdOrCtrl+]', 'goForward'), { role: 'reload' }, { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    { role: 'windowMenu' },
    { role: 'help', submenu: [{ label: 'StudyLoop Guide', click: () => void shell.openExternal(SITE) }] }
  ]))
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', () => { if (main?.isMinimized()) main.restore(); main?.focus() })
  app.on('window-all-closed', () => app.quit())
  app.on('will-quit', () => { for (const server of running) server.kill('SIGINT') })
  void app.whenReady().then(() => {
    // A page may copy text, which "Copy link" needs, and nothing else.
    session.defaultSession.setPermissionRequestHandler((_, permission, reply) => reply(permission === 'clipboard-sanitized-write'))
    menu()
    main = open()
  })
}
