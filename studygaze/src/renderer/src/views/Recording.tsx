import { useEffect, useState } from 'react'
import type { StudyHealth, StudySession, StudySnapshot } from '@shared/study'
import { Accuracy, RECORDERS } from '../components/Recorders'
import { Button, Group, Row, Toolbar } from '../components/UI'
import { picturesOf } from '@shared/protocol'
import { momentOf, questionnairesFor, type Questionnaire } from '@shared/questionnaires'
import { clock, count, minutes, time } from '../lib/format'
import { TIMED, about, askedDuring, keptOut, opensAt, uncheckedAbsence } from '../lib/session'

/** Time since the recording started, updated every second without drawing the view around it again. */
function Elapsed({ since }: { since: number }): React.JSX.Element {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return <div className="stage"><p className="clock" role="timer" aria-label="Recording time">{clock(Math.max(0, Math.floor((now - since) / 1000)))}</p></div>
}

/** The session that records now, or that stopped without a stop. The same list as before it, with live figures. */
export function Recording({ row, name, snapshot, health, busy, onRun, onShow, onAsk }: {
  row: StudySession
  name: string
  snapshot: StudySnapshot
  health: StudyHealth | null
  busy: boolean
  onRun: (command: 'check-accuracy' | 'stop' | 'recover') => void
  onShow: () => void
  onAsk: (surveys: Questionnaire[]) => void
}): React.JSX.Element {
  const { browser } = snapshot
  const { requested } = row
  const pictures = picturesOf(row).length
  // Recover when every recorder process has exited; while any still runs, only stop can end it.
  const questions = questionnairesFor(row.plan, row).filter(({ timing }) => momentOf(timing) === 'during')
  const left = askedDuring(row)
  const next = opensAt(row, left[0])
  const crashed = health ? Boolean(health.exited) : row.stage === 'interrupted'
  const recorders = browser.recorders.filter((item) => item.recording)
  const absence = uncheckedAbsence(health?.away, row.accuracyChecks)
  const problems = crashed ? ['Nothing is being recorded: the recorder stopped by itself. Recover the session to save what it has.'] : [
    ...health?.problems ?? [],
    ...!requested?.browser ? [] : browser.error && !keptOut(browser.error) ? [browser.error]
      : !browser.watching || !browser.connected || (requested.replay && !browser.replay) ? ['The browser isn’t being recorded. Check StudyBrowser in Chrome.'] : [],
    ...browser.watching && browser.chatWarning ? [browser.chatWarning] : [],
    ...recorders.filter((item) => item.away).map((item) => `${item.title} disconnected. Its events have a gap until it is back.`),
    ...absence ? [`The tracker found no eyes for ${minutes(absence.minutes)} until ${time.format(absence.until)}. If the participant left the desk, check the accuracy now.`] : []
  ]
  return <>
    <Toolbar title={name} subtitle={about(row, crashed ? 'interrupted' : `recording since ${time.format(row.timestamp)}`)} note={pictures || crashed ? '' : TIMED}>
      {pictures > 0 && <Button disabled={busy || crashed || row.pictures === pictures} onClick={onShow}>Show Pictures</Button>}
      {questions.length > 0 && <Button disabled={busy || crashed || !left.length} onClick={() => onAsk(left.slice(0, 1))}>Ask Questions</Button>}
      {requested?.gaze !== 'none' && <Button disabled={busy || crashed} onClick={() => onRun('check-accuracy')}>Check Accuracy</Button>}
      <Button variant="primary" className="button--next" disabled={busy} onClick={() => onRun(crashed ? 'recover' : 'stop')}>{crashed ? 'Recover Session' : 'Stop Recording'}</Button>
    </Toolbar>
    <div className="page">
      <div className="columns">
        <div className="column">
          {!crashed && <Elapsed since={row.timestamp} />}
          {problems.length > 0 && <Group title={crashed ? 'Interrupted' : 'Needs attention'}>
            {problems.map((text) => <p key={text} className="finding" role="alert">{text}</p>)}
          </Group>}
          {!crashed && browser.watching && keptOut(browser.error) && <p className="note" role="status">{browser.error}</p>}
        </div>
        <div className="column">
          <Group title="Recorded">
            <Row label={RECORDERS.screen}>{health?.diskMinutesLeft != null ? `Room for ${minutes(health.diskMinutesLeft)}` : 'On'}</Row>
            {requested?.gaze !== 'none' && <Row label={RECORDERS.gaze}>{health?.samplesSaved != null ? count(health.samplesSaved, 'sample') : 'Starting…'}</Row>}
            {pictures > 0 && <Row label="Pictures">{`${row.pictures} of ${pictures} shown`}</Row>}
            {questions.length > 0 && <Row label="Questions" detail={left.length > 0 && `Next${next ? ` at ${time.format(next)}` : ''}: ${left[0].title}`}>{`${questions.length - left.length} of ${questions.length} asked`}</Row>}
            {requested?.browser && <Row label={RECORDERS.browser} detail={browser.prompts > 0 && count(browser.prompts, 'prompt')}>{browser.watching ? count(browser.events, 'event') : 'Off'}</Row>}
            {requested?.codegrits && <Row label={RECORDERS.intellij}>On</Row>}
            {requested?.vscode && <Row label={RECORDERS.vscode}>On</Row>}
            {requested?.agents && <Row label={RECORDERS.agents}>On</Row>}
            {recorders.map((item) => <Row key={item.recorder} label={item.title}>{item.away ? 'Disconnected' : count(item.events, 'event')}</Row>)}
          </Group>
          {requested?.gaze !== 'none' && <Accuracy row={row} />}
        </div>
      </div>
    </div>
  </>
}
