import type { StudyAccuracyCheck, StudyCalibration, StudySession } from '@shared/study'
import { time } from '../lib/format'
import { Group } from './UI'

/*
 * What a session records, named and ordered the same way before, during and after it: first the switch, then the live
 * figure, then what was saved.
 */
export const RECORDERS = {
  screen: 'Screen', gaze: 'Eye tracking', browser: 'Browser', intellij: 'JetBrains IDE', vscode: 'VS Code', agents: 'Coding agents'
} as const

/** What each needs or keeps, in a few words. */
export const RECORD = {
  gaze: 'With a Tobii tracker', browser: 'Pages in Chrome, with StudyBrowser', intellij: 'Gaze on code, with CodeGRITS', vscode: 'Edits, with StudyCode', agents: 'Prompts and tool calls'
} as const

/** What a connected recorder keeps of the text the participant typed or read, from its recorder.json. */
export const KEEPS = { 'metadata-only': 'Keeps no text', redacted: 'Keeps text, known secrets masked', full: 'Keeps text as written' }

const degrees = (value: number | null): string => value === null ? '—' : `${value.toFixed(2)}°`

function Line({ name, left, right }: { name: string; left: string; right: string }): React.JSX.Element {
  return <tr><th scope="row">{name}</th><td>{left}</td><td>{right}</td></tr>
}

function Measured({ name, result: { accepted, standardPrecision, left, right } }: { name: string; result: StudyCalibration }): React.JSX.Element {
  // Titta's own precision figure, in older recordings, is not RMS-S2S and is left out.
  const precise = accepted && standardPrecision
  return (
    <tr>
      <th scope="row">{name}{accepted ? precise && <small>Precision, RMS-S2S</small> : <small className="is-danger">Outside the limits</small>}</th>
      {[left, right].map((eye, index) => <td key={index}>{degrees(eye.accuracyDeg)}{precise && <small>{degrees(eye.precisionDeg)}</small>}</td>)}
    </tr>
  )
}

/** How far the measured gaze was off, per eye: at calibration, at each check during the task, and afterwards. It is due while the participant sits. */
export function Accuracy({ row, due, after }: { row?: Pick<StudySession, 'calibration' | 'validation' | 'accuracyChecks'>; due?: boolean; after?: string }): React.JSX.Element {
  const checks: StudyAccuracyCheck[] = row?.accuracyChecks ?? []
  const limit = row?.calibration?.limitDeg
  return (
    <Group title="Accuracy" detail={limit ? `${row.calibration!.accepted && row.validation?.accepted !== false ? 'Within the limit of' : 'Limit'} ${limit}°` : undefined}>
      <table className="figures">
        <thead><tr><th scope="col"><span className="sr-only">When</span></th><th scope="col">Left eye</th><th scope="col">Right eye</th></tr></thead>
        <tbody>
          {row?.calibration ? <Measured name="Before" result={row.calibration} /> : <Line name="Before" left="—" right="—" />}
          {checks.map((check, index) => <Line key={index} name={check.shownAt === null ? `Check ${index + 1}` : `At ${time.format(check.shownAt)}`}
            left={degrees(check.leftDeg)} right={degrees(check.rightDeg)} />)}
          {row?.validation ? <Measured name="After" result={row.validation} />
            : (due || after) && <tr><th scope="row">After{due && <small>Before they get up</small>}</th><td colSpan={2}>{due ? 'Due now' : after}</td></tr>}
        </tbody>
      </table>
    </Group>
  )
}
