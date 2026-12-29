// Runs the page half of StudyBrowser on a page in Electron's own Chromium, without a window, and prints what it sends.
const { app, BrowserWindow } = require('electron')
const [script, page, steps] = process.argv.slice(-3)
app.dock?.hide()
// A Mac with a mouse shows scroll bars, which take width from the page.
app.commandLine.appendSwitch('hide-scrollbars')
app.whenReady().then(async () => {
  const window = new BrowserWindow({ show: false, width: 1000, height: 700, useContentSize: true, webPreferences: { offscreen: true, contextIsolation: false } })
  await window.loadFile(page)
  const { webContents } = window
  await webContents.executeJavaScript(`
    window.rows = []
    window.chrome = { runtime: { sendMessage: (message, done) => {
      if (message.cmd === 'bb-watch-hello') return done({ armed: true })
      rows.push(...message.events); setTimeout(() => done?.({ ok: true, shipped: true, armed: true }))
    } } }; 0`)
  await webContents.executeJavaScript(require('node:fs').readFileSync(script, 'utf8') + ';0')
  for (const step of JSON.parse(steps)) {
    await webContents.executeJavaScript(step + ';0')
    await new Promise((resolve) => setTimeout(resolve, 1600))
  }
  process.stdout.write(JSON.stringify(await webContents.executeJavaScript('rows')), () => app.exit(0))
}).catch((error) => { console.error(error); app.exit(1) })
