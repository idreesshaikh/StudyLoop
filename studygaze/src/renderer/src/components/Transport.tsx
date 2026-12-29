import { useEffect, useState, type RefObject } from 'react'
import { Maximize2, Pause, Play } from 'lucide-react'
import type { SessionOverview } from '@shared/study'
import { Button, Select } from './UI'

const SPEEDS = [0.5, 1, 2, 4, 8]

export function playOrPause(player: HTMLVideoElement | null): void {
  if (player) void (player.paused ? player.play().catch(() => {}) : player.pause())
}

/** Where the video stands, in ms from the session's start, however it was moved. */
export function usePosition(video: RefObject<HTMLVideoElement | null> | null, { durationMs, video: { startMs } }: SessionOverview): [number, (ms: number) => void] {
  const [position, setPosition] = useState(0)
  useEffect(() => {
    const player = video?.current
    if (!player) return
    const follow = (): void => setPosition(Math.min(durationMs, Math.max(0, startMs + player.currentTime * 1000)))
    follow()
    player.addEventListener('timeupdate', follow)
    player.addEventListener('seeking', follow)
    return () => { player.removeEventListener('timeupdate', follow); player.removeEventListener('seeking', follow) }
  }, [])
  return [position, setPosition]
}

/** What moves the video, under it: the player's own controls would lie over the screen that was recorded. */
export function Transport({ video, says }: { video: RefObject<HTMLVideoElement | null>; says: string }): React.JSX.Element {
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)

  useEffect(() => {
    const player = video.current
    if (!player) return
    const follow = (): void => { setPlaying(!player.paused); setSpeed(player.playbackRate) }
    follow()
    const changes = ['play', 'pause', 'emptied', 'ratechange']
    changes.forEach((name) => player.addEventListener(name, follow))
    return () => changes.forEach((name) => player.removeEventListener(name, follow))
  }, [])

  return (
    <div className="transport">
      <Button variant="plain" className="button--icon" aria-label={playing ? 'Pause' : 'Play'} title={playing ? 'Pause' : 'Play'} onClick={() => playOrPause(video.current)}>
        {playing ? <Pause size={16} fill="currentColor" aria-hidden="true" /> : <Play size={16} fill="currentColor" aria-hidden="true" />}</Button>
      <p aria-hidden="true">{says}</p>
      <Select aria-label="Speed" title="Speed" value={speed} onChange={({ target }) => {
        // The gaze replay and the plain video take turns in one player, which starts each at its default speed.
        if (video.current) video.current.playbackRate = video.current.defaultPlaybackRate = Number(target.value)
      }}>{SPEEDS.map((value) => <option key={value} value={value}>{value}×</option>)}</Select>
      <Button variant="plain" className="button--icon" aria-label="Full screen" title="Full screen" onClick={() => void video.current?.requestFullscreen().catch(() => {})}>
        <Maximize2 size={16} aria-hidden="true" /></Button>
    </div>
  )
}
