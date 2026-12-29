/**
 * Opens the installed StudyLoop and StudyGaze beside each other and takes a study through both, as a researcher would:
 *
 *     node try_together.mjs STUDYLOOP STUDYGAZE PICTURES [record]      (needs playwright-core)
 *
 * With "record" it also records a session in StudyGaze and sends it back, which a Mac only allows once somebody has clicked.
 */
import { mkdirSync, mkdtempSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { _electron } from 'playwright-core'

const [studyloop, studygaze, pictures, record] = process.argv.slice(2)
const home = mkdtempSync(join(tmpdir(), 'together-'))
// Studies of this test's own, but the apps that are installed: on Linux they are listed in these two folders.
const env = {
  ...process.env, HOME: home, STUDYGAZE_USER_DATA: join(home, 'studygaze'),
  XDG_DATA_HOME: process.env.XDG_DATA_HOME ?? join(homedir(), '.local/share'), XDG_CONFIG_HOME: process.env.XDG_CONFIG_HOME ?? join(homedir(), '.config')
}
mkdirSync(pictures, { recursive: true })
const until = async (what, ask) => {
  for (let i = 0; i < 60; i++) {
    const found = await ask()
    if (found) return found
    await new Promise((next) => setTimeout(next, 500))
  }
  throw new Error(`Waited in vain: ${what}`)
}

const pages = {}
const open = async (name, executablePath, args = []) => {
  const app = await _electron.launch({ executablePath, args, env })
  pages[name] = await app.firstWindow()
  pages[name].setDefaultTimeout(60_000)
  return app
}
const gaze = await open('studygaze', studygaze, process.platform === 'linux' ? ['--ozone-platform=x11'] : []) // as it starts itself
const loop = await open('studyloop', studyloop, [`--user-data-dir=${join(home, 'studyloop')}`])
try {
  const page = pages.studyloop
  await page.waitForURL('http://127.0.0.1:*/**')
  const base = new URL(page.url()).origin
  const api = async (path, data) => {
    const answer = await fetch(base + path, data && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
    if (!answer.ok) throw new Error(`${path}: ${answer.status} ${await answer.text()}`)
    return answer.json()
  }
  const [example] = await Promise.all([loop.waitForEvent('window'), page.getByRole('link', { name: 'Look at an example first' }).click()])
  await example.waitForURL(/^http:\/\/127\.0\.0\.1:(?!8460)/, { timeout: 120_000 })
  await example.getByRole('list', { name: 'Study results' }).getByRole('link').first().waitFor()
  await example.close()
  console.log('StudyLoop has its example.')

  const { id } = await api('/studies', { name: 'Together' })
  await api(`/studies/${id}/quick-protocol`, {
    title: 'Together', researchQuestions: ['Does a chat change how long a task takes?'], design: 'within-subjects', conditions: ['Alone', 'With a chat'],
    participantDescription: 'Anyone', plannedParticipants: 4, taskDescription: 'Sort the notes.', sessionMinutes: 30, counterbalanced: true,
    taskEdits: ['first', 'second'].map((one) => ({ description: `Sort the ${one} notes.`, minutes: 5 })),
    measures: ['Session duration'], measureIds: ['E14'], typedMeasures: true, recorders: ['screen'], studyCode: false
  })
  const { compilationId } = await api(`/studies/${id}/conversation/compile`, {})
  await api(`/studies/${id}/conversation/approve`, { compilationId })

  // Where StudyGaze asks for a place to keep the study, a person would choose one.
  await gaze.evaluate(({ dialog }, filePath) => { dialog.showSaveDialog = async () => ({ canceled: false, filePath }) }, join(home, 'Together'))
  await page.goto(`${base}/studies/${id}?tab=run`)
  await page.getByRole('button', { name: 'Record in StudyGaze' }).click({ noWaitAfter: true }) // the page stays where it is
  const there = pages.studygaze
  await there.getByText('Session 1 of 2').waitFor() // its first session, ready to start
  await there.screenshot({ path: join(pictures, 'handed-over.png') })
  console.log('StudyGaze has the study.')

  if (record) {
    await there.getByRole('switch', { name: /Consent/ }).click()
    await there.getByRole('button', { name: 'Start Recording' }).click()
    const stop = there.getByRole('button', { name: 'Stop Recording' })
    await stop.waitFor()
    await there.waitForTimeout(5000)
    await stop.click()
    await there.locator('video').waitFor()
    await gaze.evaluate(({ Menu }) => {
      const find = (menu) => menu.items.flatMap((item) => item.submenu ? find(item.submenu) : item.label === 'Send to StudyLoop' ? [item] : [])
      find(Menu.getApplicationMenu())[0].click()
    })
    await there.getByText('1 session is in StudyLoop').waitFor()
    await there.screenshot({ path: join(pictures, 'sent.png') })
    await until('the session in StudyLoop', async () => (await api(`/studies/${id}/status`)).sessions.length === 1)
    // Asked with evaluate: since the link, Playwright waits for a page that never comes.
    await page.evaluate(() => dispatchEvent(new Event('focus')))
    await until('the session on the page', () => page.evaluate(() => document.body.innerText.includes('1 of 8 sessions recorded')))
    console.log('StudyLoop has the session.')
  }
  await page.screenshot({ path: join(pictures, 'studyloop.png') })
} catch (error) {
  for (const [name, page] of Object.entries(pages)) {
    await page.screenshot({ path: join(pictures, `${name}-failed.png`) }).catch(() => {})
    console.log(name, page.url(), await page.locator('body').innerText().catch(() => ''))
  }
  throw error
} finally {
  await gaze.close()
  await loop.close()
}
