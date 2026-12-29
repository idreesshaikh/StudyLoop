import { useEffect, useRef, useState } from 'react'
import type { StudyActivity, StudyDisplay, StudyHealth, StudyIds, StudySnapshot, StudyTracker } from '@shared/study'
import { errorMessage } from './format'
import { sameSession } from './session'

/** What the app says about the last action: what went wrong, or the receipt of a saved file. */
export interface Message { tone: 'danger' | 'info'; text: string }

export interface Lab {
  snapshot: StudySnapshot | null
  activity: StudyActivity | null
  message: Message | null
  busy: boolean
  /** One action at a time. A snapshot it returns becomes the state and a text a message; an error is said, never thrown. */
  act: <T>(action: () => Promise<T>) => Promise<T | undefined>
  /** What goes along with a running action, such as its answer or its Cancel: only an error is said. */
  tell: (action: () => Promise<unknown>) => void
  refresh: () => void
  dismiss: () => void
}

export function useLab(): Lab {
  const [snapshot, setSnapshot] = useState<StudySnapshot | null>(null)
  const [activity, setActivity] = useState<StudyActivity | null>(null)
  const [message, setMessage] = useState<Message | null>(null)
  const [working, setWorking] = useState(false)
  /** Counts what was asked for, so that an older answer never replaces a newer one. */
  const newest = useRef(0)

  const fail = (reason: unknown): void => setMessage({ tone: 'danger', text: errorMessage(reason) })
  const refresh = (): void => {
    const turn = ++newest.current
    void window.lab.snapshot().then((next) => { if (turn === newest.current) setSnapshot(next) }, fail)
  }

  useEffect(() => {
    void window.lab.snapshot().then((next) => { setSnapshot(next); setActivity(next.activity) }, fail)
    // The study's folder may have changed in the Finder, and this Mac in Settings.
    window.addEventListener('focus', refresh)
    const off = [
      window.lab.onActivity(setActivity),
      window.lab.onBrowserStatus((browser) => setSnapshot((previous) => previous && { ...previous, browser }))
    ]
    return () => { window.removeEventListener('focus', refresh); off.forEach((stop) => stop()) }
  }, [])

  async function act<T>(action: () => Promise<T>): Promise<T | undefined> {
    if (working) return undefined
    setWorking(true)
    setMessage(null)
    try {
      const result = await action()
      if (typeof result === 'string') setMessage({ tone: 'info', text: result })
      else if (result && typeof result === 'object' && 'sessions' in result) {
        newest.current++
        const next = result as unknown as StudySnapshot
        setSnapshot(next)
        // Its activity was already told as it went; one that was closed stays closed. Another study has none.
        if (!next.activity) setActivity(null)
      }
      return result
    } catch (reason) {
      fail(reason)
      return undefined
    } finally {
      setWorking(false)
    }
  }

  return {
    snapshot, activity, message, act, refresh, tell: (action) => void action().catch(fail), busy: working || Boolean(activity?.running),
    dismiss: () => { setMessage(null); setActivity(null) }
  }
}

export interface Devices {
  /** The main display, where the participant sits: undefined while it is looked up, null when there is none. */
  display: StudyDisplay | null | undefined
  tracker: StudyTracker | null
}

/** The participant's display and the eye tracker, looked for while `wanted`, and again until they are there. */
export function useDevices(wanted: boolean, usesTracker: boolean): Devices {
  const [display, setDisplay] = useState<StudyDisplay | null>()
  const [tracker, setTracker] = useState<StudyTracker | null>(null)

  useEffect(() => {
    let again = 0
    const read = (): void => {
      window.clearTimeout(again)
      void window.lab.displays().then((all) => setDisplay(all.find((item) => item.isMain) ?? null), () => {
        setDisplay(null)
        again = window.setTimeout(read, 4000)
      })
    }
    read()
    const stop = window.lab.onDisplayChange(read)
    return () => { window.clearTimeout(again); stop() }
  }, [])

  const missing = !tracker || tracker.status === 'missing' || tracker.status === 'error'
  useEffect(() => {
    if (!wanted || !usesTracker || !missing) return
    const look = (): void => void window.lab.tracker(Boolean(tracker)).then(setTracker, (reason) => setTracker({
      status: 'error', model: null, serial: null, frequencyHz: null, frequencies: [], defaultHz: null, message: errorMessage(reason)
    }))
    if (!tracker) return look()
    const timer = window.setTimeout(look, 4000)
    return () => window.clearTimeout(timer)
  }, [wanted, usesTracker, tracker])

  return { display, tracker }
}

/** How the open recording is doing, asked every five seconds; null before the first answer. */
export function useHealth(open: StudyIds | undefined, busy: boolean, refresh: () => void): StudyHealth | null {
  const [health, setHealth] = useState<(StudyHealth & StudyIds) | null>(null)
  const { participant, session } = open ?? {}
  useEffect(() => {
    if (!participant || !session || busy) return
    const ids = { participant, session }
    let timer: number | undefined
    let stopped = false
    const poll = async (): Promise<void> => {
      const latest = await window.lab.health(ids).catch((): StudyHealth =>
        ({ running: true, ok: false, problems: ['The recorder’s health check could not run.'], samplesSaved: null }))
      if (stopped) return
      setHealth({ ...ids, ...latest })
      if (!latest.running) refresh()
      timer = window.setTimeout(() => void poll(), 5000)
    }
    void poll()
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [participant, session, busy])
  return open && health && sameSession(open, health) ? health : null
}
