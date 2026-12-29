import { useEffect, useRef } from 'react'
import { labelAt, points } from '@shared/questionnaire/model'
import { keysOf, type Rated } from '@shared/questionnaires'

/** How long the cross stands before each picture. It brings the eyes back to the middle, and the picture is loaded meanwhile. */
const CROSS_MS = 1000

const frame = (): Promise<number> => new Promise(requestAnimationFrame)

/** Waits for two frames before the one that is due then, so that what changes in it is on the screen in time. */
async function until(due: number): Promise<void> {
  let before = await frame()
  for (;;) {
    const now = await frame()
    if (now + 2.5 * Math.min(now - before, 17) >= due) return
    before = now
  }
}

/** Waits for one of these keys, and then for a frame to change something in. */
const press = (...keys: string[]): Promise<string> => new Promise((resolve) => {
  const pressed = (event: KeyboardEvent): void => {
    if (!keys.includes(event.key) || event.repeat) return
    window.removeEventListener('keydown', pressed)
    requestAnimationFrame(() => resolve(event.key))
  }
  window.addEventListener('keydown', pressed)
})

/** A statement over its answers, each with the key for it: the numbers, or two words with an arrow. */
function question({ text, scale, item }: Rated): HTMLElement {
  const [page, lead, said, numbers] = ['div', 'small', 'p', 'ol'].map((tag) => document.createElement(tag))
  page.className = 'rating'
  lead.textContent = item.rows ? item.text : ''
  said.textContent = text
  numbers.append(...points(scale).map((point, index, { length }) => {
    const [number, words] = ['li', 'small'].map((tag) => document.createElement(tag))
    const word = labelAt(scale, point)
    words.textContent = length === 2 ? '←→'[index] : word
    number.append(length === 2 ? word : String(point), words)
    return number
  }))
  page.append(...item.rows && item.text ? [lead] : [], said, numbers)
  return page
}

/** When Chromium has drawn this picture, as it says itself a little later; 0 if it hasn't said so after a second. */
const drawn = (picture: Element): Promise<number> => new Promise((resolve) => {
  picture.setAttribute('elementtiming', 'picture')
  const observer = new PerformanceObserver((list) => {
    observer.disconnect()
    resolve((list.getEntries()[0] as PerformanceEntry & { renderTime: number }).renderTime)
  })
  observer.observe({ type: 'element' })
  setTimeout(resolve, 1000, 0)
})

/**
 * Puts something else on the screen and notes when it was there. A change is drawn in the next frame and seen in the one after,
 * but the first pictures after the app was opened take the graphics card up to 160 ms longer.
 */
async function show(stage: HTMLElement, what: Element | null, file: string | null): Promise<number> {
  const picture = what instanceof HTMLImageElement && what.naturalWidth > 0 ? drawn(what) : 0
  stage.replaceChildren(...what ? [what] : [])
  await frame()
  const due = await frame()
  const said = await picture
  const at = said > due + 17 ? said : due
  const { x, y, width, height } = (what ?? stage).getBoundingClientRect()
  void window.lab.pictureShown(Date.now() - performance.now() + at, file, file === null ? null
    : { x: x / innerWidth, y: y / innerHeight, width: width / innerWidth, height: height / innerHeight })
  return at
}

async function present(stage: HTMLElement): Promise<void> {
  const { folder, files, seconds, statements, begin } = await window.lab.pictures()
  const say = document.createElement('p')
  say.textContent = begin
  stage.replaceChildren(say)
  const cross = document.createElement('div')
  cross.className = 'cross'
  await press(' ')
  for (const file of files) {
    const since = await show(stage, cross, null)
    const picture = new Image()
    picture.src = `gaze-media://study/pictures/${encodeURIComponent(folder)}/${encodeURIComponent(file)}`
    picture.alt = `“${file}” can’t be shown.`
    await picture.decode().catch(() => {})
    await until(since + CROSS_MS)
    const at = await show(stage, picture, file)
    await (seconds === null ? press(' ') : until(at + seconds * 1000))
    for (const statement of statements) {
      const keys = keysOf(statement.scale)
      await show(stage, question(statement), null)
      void window.lab.pictureRated(file, statement.survey, statement.id, points(statement.scale)[keys.indexOf(await press(...keys))])
    }
  }
  await show(stage, null, null)
  window.close()
}

/** The participant's screen while a study shows its pictures: one after another on the grey of the calibration. */
export function Pictures(): React.JSX.Element {
  const stage = useRef<HTMLDivElement>(null)
  useEffect(() => void present(stage.current!), [])
  return <div ref={stage} className="pictures" />
}
