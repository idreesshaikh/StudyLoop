interface OutputIssue {
  tone: 'danger' | 'warn'
  text: string
}

/** The problems a command printed, in order and each once: StudyTrace's `ERROR:` and `WARNING:` lines, and the
 * `Check failed:` of the check of this Mac. */
export function outputIssues(output: string): OutputIssue[] {
  const issues: OutputIssue[] = []
  const seen = new Set<string>()
  for (const raw of output.split('\n')) {
    const match = /^(ERROR|Check failed|WARNING):\s*(.+)$/.exec(raw.trim())
    if (!match || seen.has(match[2])) continue
    seen.add(match[2])
    issues.push({ tone: match[1] === 'WARNING' ? 'warn' : 'danger', text: match[2] })
  }
  return issues
}

interface PoorMeasure {
  name: 'Accuracy' | 'Data loss'
  /** null when the tracker gave no figure for that eye. */
  left: number | null
  right: number | null
  limit: number
  unit: '°' | '%'
}

/** The figures behind the last calibration or validation that StudyTrace rejected (calibration.poor_quality). */
export function poorQuality(output: string): PoorMeasure[] {
  const line = output.split('\n').filter(row => row.startsWith('Quality is poor (')).at(-1) ?? ''
  const read = (label: string): Pick<PoorMeasure, 'left' | 'right' | 'limit'> | null => {
    const match = new RegExp(`${label} L (\\S+) / R (\\S+) \\S+, limit ([\\d.]+)`).exec(line)
    if (!match) return null
    const [left, right] = [match[1], match[2]].map(text => Number.isFinite(Number(text)) ? Number(text) : null)
    return { left, right, limit: Number(match[3]) }
  }
  const accuracy = read('accuracy')
  const loss = read('data loss')
  return [
    ...accuracy ? [{ name: 'Accuracy' as const, unit: '°' as const, ...accuracy }] : [],
    ...loss ? [{ name: 'Data loss' as const, unit: '%' as const, ...loss }] : []
  ]
}
