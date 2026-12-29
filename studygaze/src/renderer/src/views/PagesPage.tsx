import { useEffect, useState } from 'react'
import { lacksFixations, type PageResults, type StudySession } from '@shared/study'
import { Button, Group, Row, Select, Toolbar } from '../components/UI'
import { seconds } from '../lib/areas'
import { count, facts } from '../lib/format'
import type { Lab } from '../lib/lab'
import { outline } from '../lib/pages'

/** The page that was looked at last, to come back to. */
let last = ''

/** The web pages the study recorded, each as its parts from top to bottom: what everyone saw of it and what they missed. */
export function PagesPage({ sessions, busy, act, tell }: { sessions: StudySession[]; busy: boolean; act: Lab['act']; tell: Lab['tell'] }): React.JSX.Element {
  const [found, setFound] = useState<PageResults | null>(null)
  const [address, choose] = useState(last)
  const [condition, compare] = useState('')
  last = address
  const saved = sessions.filter((row) => row.stage === 'saved')
  const without = saved.filter((row) => !row.simulated && row.role !== 'pilot' && lacksFixations(row))
  const measured = saved.map((row) => [row.participant, row.session, row.fixations?.count, row.fixations?.outOfDate].join('/')).join()
  useEffect(() => {
    let stopped = false
    tell(async () => {
      const results = await window.lab.pageResults()
      if (!stopped) setFound(results)
    })
    return () => { stopped = true }
  }, [measured])

  const page = found?.pages.find((one) => one.page === address) ?? found?.pages[0]
  const conditions = [...new Set(page?.conditions.filter((name) => name !== null))].sort()
  const { sessions: of, rows } = page ? outline(page, conditions.includes(condition) ? condition : '') : { sessions: 0, rows: [] }

  return <>
    <Toolbar title={page?.page ?? 'Pages'} subtitle={page ? count(of, 'session') : undefined} />
    <div className="page">
      <div className="columns">
        <div className="column">
          {page ? <Group title="What was looked at" detail="Mean ± SD"><table className="figures outline">
            <thead><tr><td /><th scope="col">In view</th><th scope="col">Looked at</th><th scope="col">Time</th></tr></thead>
            <tbody>{rows.map(({ kind, text, inView, lookedAt, time }, at) => <tr key={at} className={kind}>
              <th scope="row"><span title={text} style={{ '--seen': of ? lookedAt / of : 0 } as React.CSSProperties}>{text || 'Picture'}</span></th>
              <td>{inView} of {of}</td><td>{lookedAt} of {of}</td><td>{lookedAt ? seconds(time) : '—'}</td></tr>)}</tbody>
          </table></Group> : found && <p className="note">Nothing to show yet</p>}
        </div>
        <div className="column">
          <Group title="Analysis">
            {found && found.pages.length > 1 && <Row label="Page" control><Select value={page!.page} onChange={({ target }) => choose(target.value)}>
              {found.pages.map((one) => <option key={one.page} value={one.page}>{facts(one.page, count(one.conditions.length, 'session'))}</option>)}</Select></Row>}
            {conditions.length > 1 && <Row label="Condition" control><Select value={conditions.includes(condition) ? condition : ''} onChange={({ target }) => compare(target.value)}>
              <option value="">All</option>{conditions.map((name) => <option key={name}>{name}</option>)}</Select></Row>}
            <Row label="Fixations" detail={without.length > 0 && `Missing in ${count(without.length, 'session')}`}>
              {without.length ? <Button disabled={busy} onClick={() => void act(window.lab.detectFixations)}>Detect</Button> : count(saved.filter((row) => row.fixations?.pages).length, 'session')}</Row>
          </Group>
        </div>
      </div>
    </div>
  </>
}
