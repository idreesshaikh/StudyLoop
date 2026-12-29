import { useEffect, useRef, useState } from 'react'
import { ChevronDown, FileText, Image, Plus, Search, SlidersHorizontal, TriangleAlert } from 'lucide-react'
import type { OpenStudy, StudyIds, StudySession } from '@shared/study'
import { arrows } from '../lib/arrows'
import { day, facts, lasted } from '../lib/format'
import { STATES, isOpen, leftOut, matchesSearch, nameOf, openedPages, sameSession } from '../lib/session'

/** A study with this many sessions can be searched, as in StudyLoop. */
const SEARCHED = 9

/** What a study has besides its sessions. */
export type Page = 'setup' | 'pictures' | 'pages'

/** The study: its name, which opens its menu, its setup, and its sessions, the newest first. */
export function Sidebar({ study, sessions, selected, page, creating, finding, renaming, onSelect, onPage, onNew, onRename }: {
  study: OpenStudy | null
  sessions: StudySession[]
  selected: StudyIds | null
  /** Which page is in view when it isn't a session's. */
  page: Page | null
  creating: boolean
  /** Counts up when the menu asks for the search field. */
  finding: number
  renaming: boolean
  onSelect: (row: StudySession) => void
  onPage: (page: Page) => void
  onNew: () => void
  /** Null keeps the name. */
  onRename: (name: string | null) => void
}): React.JSX.Element {
  const [query, setQuery] = useState('')
  const search = useRef<HTMLInputElement | null>(null)
  const recording = sessions.some(isOpen)
  const compared = (study?.plan?.conditions.length ?? 0) > 1
  const shown = sessions.filter((row) => matchesSearch(row, query.trim()))

  useEffect(() => { if (finding) search.current?.select() }, [finding])

  return (
    <aside className="sidebar">
      {renaming && study
        ? <input className="input sidebar-name" aria-label="Study name" defaultValue={study.name} maxLength={240} autoFocus onFocus={(event) => event.target.select()}
            onBlur={(event) => onRename(event.target.value.trim() && event.target.value.trim() !== study.name ? event.target.value.trim() : null)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.currentTarget.blur()
              if (event.key === 'Escape') { event.currentTarget.value = study.name; event.currentTarget.blur() }
            }} />
        : <button type="button" className="sidebar-name" aria-haspopup="menu" title={study?.name} onClick={(event) => {
            const { left, bottom } = event.currentTarget.getBoundingClientRect()
            void window.lab.studyMenu({ x: left, y: bottom + 4 })
          }}><span>{study?.name ?? 'Choose a Study'}</span><ChevronDown size={14} aria-hidden="true" /></button>}
      {study && <nav aria-label="Study" onKeyDown={(event) => arrows(event, 'ArrowUp', 'ArrowDown', '.sidebar-row')}>
        {([['setup', 'Setup', SlidersHorizontal, true], ['pictures', 'Pictures', Image, study.plan?.pictures], ['pages', 'Pages', FileText, sessions.some(openedPages)]] as const).map(([name, label, Icon, there]) =>
          there && <button key={name} type="button" className="sidebar-row sidebar-page" aria-current={page === name || undefined} onClick={() => onPage(name)}>
            <Icon size={14} aria-hidden="true" />{label}</button>)}
        <header><h2>Sessions</h2>
          <button type="button" className="button button--plain button--icon" aria-label="New Session" title="New Session" aria-current={creating || undefined} disabled={recording} onClick={onNew}>
            <Plus size={16} aria-hidden="true" /></button></header>
        {sessions.length >= SEARCHED && <label className="sidebar-search"><Search size={14} aria-hidden="true" />
          <input ref={search} type="search" className="input" aria-label="Search sessions" placeholder="Search"
            value={query} onChange={(event) => setQuery(event.target.value)} /></label>}
        <div className="sidebar-list">
          {shown.map((row) => (
            <button key={`${row.participant}/${row.session}`} type="button" className="sidebar-row"
              aria-current={(selected && sameSession(selected, row)) || undefined} onClick={() => onSelect(row)}>
              <b>{nameOf(row, sessions)}</b>
              <span>{row.stage === 'saved' && !row.excluded && !row.simulated && row.warnings.length > 0 && <TriangleAlert size={12} role="img" aria-label="Has something to check" />}
                {row.stage === 'saved' && row.durationMs !== null && lasted(row.durationMs)}</span>
              <small className={row.stage === 'recording' ? 'is-live' : undefined}>{STATES[row.stage]
                ?? facts(leftOut(row), compared && row.condition, day(row.timestamp))}</small>
            </button>
          ))}
          {!shown.length && <p>{sessions.length ? 'No session matches.' : 'None yet'}</p>}
        </div>
      </nav>}
    </aside>
  )
}
