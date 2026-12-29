import { expect, it } from 'vitest'
import { outputIssues, poorQuality } from '../src/renderer/src/lib/output'

it('lists what a command reported as wrong, once each', () => {
  const output = [
    'Checking the display...',
    'WARNING: CodeGRITS timestamps are unverified',
    'WARNING: CodeGRITS timestamps are unverified',
    'ERROR: IntelliJ is not running.',
    'everything else is fine'
  ].join('\n')
  expect(outputIssues(output)).toEqual([
    { tone: 'warn', text: 'CodeGRITS timestamps are unverified' },
    { tone: 'danger', text: 'IntelliJ is not running.' }
  ])
  expect(outputIssues('Disk has room.\nCheck failed: No Tobii eye tracker found.')).toEqual([{ tone: 'danger', text: 'No Tobii eye tracker found.' }])
  expect(outputIssues('1,200 gaze samples\neverything is ready\n')).toEqual([])
})

it('reads the figures of the last rejected calibration', () => {
  const line = (left: string) => `Quality is poor (accuracy L ${left} / R 0.61 deg, limit 1; data loss L 3.0 / R 41.5 %, limit 20).`
  expect(poorQuality(`${line('1.42')}\nRecalibrate? [Y/n] ${line('ignored')}\n${line('nan')}\nRecalibrate? [Y/n] `)).toEqual([
    { name: 'Accuracy', unit: '°', left: null, right: 0.61, limit: 1 },
    { name: 'Data loss', unit: '%', left: 3, right: 41.5, limit: 20 }
  ])
  expect(poorQuality('Recalibrate? [Y/n] ')).toEqual([])
})
