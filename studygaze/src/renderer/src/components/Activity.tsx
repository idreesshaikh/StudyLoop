import { useEffect, useRef } from 'react'
import { CircleAlert, TriangleAlert } from 'lucide-react'
import { CANCELLABLE_STUDY_COMMANDS, type StudyActivity, type StudyCommand } from '@shared/study'
import type { Lab, Message } from '../lib/lab'
import { count } from '../lib/format'
import { outputIssues, poorQuality } from '../lib/output'
import { Button, Spinner } from './UI'

/** What each command is called while it runs, once it has gone well, and otherwise. */
const names: Record<StudyCommand, [doing: string, done: string, failed?: string]> = {
  preflight: ['Checking this computer', 'Ready to record', 'This computer isn’t ready'],
  smoke: ['Testing the display’s corners', ''], calibrate: ['Calibrating', ''], start: ['Starting the recording', ''], stop: ['Saving the recording', ''],
  recover: ['Recovering the recording', ''], validate: ['Checking accuracy', ''], 'check-accuracy': ['Checking accuracy', ''], replay: ['Drawing the gaze on the video', ''],
  fixations: ['Detecting fixations', ''], 'import-codegrits': ['Importing CodeGRITS', ''],
  'add-eye-tracking': ['Adding eye tracking', '', 'Eye tracking wasn’t added']
}
const SHOWN = 5

/** Whether the panel has anything to say about this: a command that went well speaks through its result on the page. */
const speaks = (activity: StudyActivity | null): activity is StudyActivity =>
  Boolean(activity && (activity.running || (!activity.cancelled && (activity.exitCode !== 0 || names[activity.command][1]))))

/** The figures a poor calibration was measured at, against their limits. */
function Poor({ output }: { output: string }): React.JSX.Element {
  return (
    <table className="figures">
      <thead><tr><th scope="col"><span className="sr-only">Measure</span></th><th scope="col">Left eye</th><th scope="col">Right eye</th><th scope="col">Limit</th></tr></thead>
      <tbody>{poorQuality(output).map(({ name, unit, limit, left, right }) => <tr key={name}>
        <th scope="row">{name}</th>
        {[left, right].map((value, eye) => <td key={eye} className={value === null || value > limit ? 'is-danger' : undefined}>
          {value === null ? 'No gaze' : `${value.toFixed(unit === '°' ? 2 : 1)}${unit}`}</td>)}
        <td>{limit}{unit}</td>
      </tr>)}</tbody>
    </table>
  )
}

/**
 * What the app is doing, asks or found, over the foot of the page: it never pushes anything the researcher is looking at.
 * An error or a receipt comes before the last command's result.
 */
export function Activity({ activity, message, onDismiss, tell }: {
  activity: StudyActivity | null
  message: Message | null
  onDismiss: () => void
  tell: Lab['tell']
}): React.JSX.Element | null {
  const again = useRef<HTMLButtonElement | null>(null)
  const prompt = activity?.prompt
  // A question takes the keyboard to its default button, as a Mac alert does.
  useEffect(() => { if (prompt) again.current?.focus() }, [prompt])

  if (message && !activity?.running) return (
    <section className="activity" role={message.tone === 'danger' ? 'alert' : 'status'}>
      <header>{message.tone === 'danger' && <CircleAlert size={16} className="is-danger" aria-hidden="true" />}<p className="activity-text">{message.text}</p>
        <Button onClick={onDismiss}>Close</Button></header>
    </section>
  )
  if (!speaks(activity)) return null
  const { command, running, cancelled, exitCode } = activity
  const output = activity.output.trim()
  const warned = exitCode === 2 && !['preflight', 'smoke', 'calibrate', 'start', 'validate'].includes(command)
  const issues = running ? [] : outputIssues(output)
  const lines = output.split('\n')
  const [doing, done, failed = `${doing} failed`] = names[command]
  return (
    <section className="activity" aria-label={doing}>
      <header>
        {running ? !prompt && <Spinner /> : exitCode !== 0 && (warned ? <TriangleAlert size={16} aria-hidden="true" /> : <CircleAlert size={16} className="is-danger" aria-hidden="true" />)}
        <div className="activity-text" role="status">
          <h2>{running ? cancelled ? 'Cancelling' : prompt ? `${prompt === 'validate' ? 'Accuracy' : 'Calibration'} is outside the limits` : `${doing}…`
            : exitCode === 0 ? done : warned ? `${doing}: something to check` : failed}</h2>
          {/* While a long command runs, its latest line says what it is doing. */}
          {running && !prompt && <p title={output}>{output.slice(output.lastIndexOf('\n') + 1) || ' '}</p>}
        </div>
        {!running ? <Button onClick={onDismiss}>Close</Button> : !prompt && CANCELLABLE_STUDY_COMMANDS.includes(command) &&
          <Button disabled={cancelled} onClick={() => tell(window.lab.cancel)}>Cancel</Button>}
      </header>
      {prompt && <div role="alert">
        <Poor output={output} />
        <footer>
          <Button onClick={() => tell(() => window.lab.answer(false))}>{prompt === 'validate' ? 'Keep This Result' : 'Not Now'}</Button>
          <Button ref={again} variant="primary" onClick={() => tell(() => window.lab.answer(true))}>{prompt === 'validate' ? 'Check Again' : 'Calibrate Again'}</Button>
        </footer>
      </div>}
      {issues.length > 0 && <ul>
        {issues.slice(0, SHOWN).map(({ text }) => <li key={text}>{text}</li>)}
        {issues.length > SHOWN && <li>{count(issues.length - SHOWN, 'more problem')} in the full output</li>}
      </ul>}
      {!running && output && <>
        {!issues.length && (exitCode === 0 ? <ul>{lines.map((line) => <li key={line}>{line}</li>)}</ul> : <pre tabIndex={0}>{lines.slice(-8).join('\n')}</pre>)}
        {exitCode !== 0 && lines.length > (issues.length ? 1 : 8) && <footer><Button variant="plain" onClick={() => void navigator.clipboard.writeText(output)}>Copy Full Output</Button></footer>}
      </>}
    </section>
  )
}
