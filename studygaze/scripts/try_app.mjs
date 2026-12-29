/**
 * Opens a built StudyGaze and records a pilot session with it, as a researcher would:
 *
 *     node scripts/try_app.mjs PROGRAM [PICTURES]      (needs playwright-core)
 */
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { _electron } from 'playwright-core'

const [program, pictures = mkdtempSync(join(tmpdir(), 'studygaze-pictures-'))] = process.argv.slice(2)
const home = mkdtempSync(join(tmpdir(), 'studygaze-try-'))
const study = join(home, 'Try')
mkdirSync(study)
mkdirSync(pictures, { recursive: true })
writeFileSync(join(study, 'study.json'), JSON.stringify({ format: 'studygaze-study', version: 1, name: 'Try' }))
writeFileSync(join(home, 'studytrace.json'), JSON.stringify({ studies: [{ folder: study }] }))

const app = await _electron.launch({ executablePath: program, env: { ...process.env, STUDYGAZE_USER_DATA: home } })
const page = await app.firstWindow()
page.setDefaultTimeout(60_000)
const picture = (name) => page.screenshot({ path: join(pictures, `${name}.png`) })
try {
  await page.locator('.toolbar').getByRole('button', { name: 'New Session' }).click()
  for (const name of [/Pilot/, /Consent/]) await page.getByRole('switch', { name }).click()
  await picture('new-session')
  await page.getByRole('button', { name: 'Start Recording' }).click()
  const stop = page.getByRole('button', { name: 'Stop Recording' })
  await stop.waitFor()
  await page.waitForTimeout(10_000)
  await picture('recording')
  await stop.click()
  await page.locator('video').waitFor()
  await page.waitForTimeout(1500)
  await picture('session')
} catch (error) {
  await picture('failed')
  console.log(await page.locator('body').innerText())
  throw error
} finally {
  await app.close()
}

const folders = (path) => readdirSync(path, { withFileTypes: true }).filter((item) => item.isDirectory()).map((item) => join(path, item.name))
const session = folders(study).flatMap(folders)[0]
const metadata = JSON.parse(readFileSync(join(session, 'metadata.json'), 'utf8'))
const lines = (file) => readFileSync(join(session, file), 'utf8').trim().split('\n').length
console.log(readdirSync(session).join(' '))
console.log(readFileSync(join(session, 'foreground.jsonl'), 'utf8'), readFileSync(join(session, 'windows.jsonl'), 'utf8'))
console.log({ warnings: metadata.warnings, video: statSync(join(session, 'screen.mov')).size, apps: lines('foreground.jsonl'), windows: lines('windows.jsonl') })
