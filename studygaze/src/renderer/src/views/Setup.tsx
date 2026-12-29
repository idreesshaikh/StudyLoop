import { Fragment, useEffect, useId, useRef, useState } from 'react'
import { QuestionnaireEditor, TIMINGS, askedAt, newSurvey } from '@shared/questionnaire/Editor'
import { fromFile } from '@shared/questionnaire/limesurvey'
import { differs, languagesOf, questionsOf, settled, type Survey, type Timing } from '@shared/questionnaire/model'
import { languageName } from '@shared/questionnaire/words'
import { areasIn } from '@shared/questionnaires'
import { MOST, balancedAfter, conditionOpen, grid, placeWith, placesOf } from '@shared/schedule'
import { READY, changed, hostsIn, lines, planOf, recordersOf, setupFrom, setupOf, several, tasksEach, withNames, type StudySetup } from '@shared/setup'
import { EXTENSIONS, SITE, foldersOf, picturesFor, type Pictures } from '@shared/protocol'
import { isPilotId, type OpenStudy, type StudySnapshot } from '@shared/study'
import { KEEPS, RECORD, RECORDERS } from '../components/Recorders'
import { Button, Group, Row, Select, Switch, TextInput, Toolbar } from '../components/UI'
import { connectedOf } from '../lib/draft'
import { count, errorMessage, facts } from '../lib/format'

const DESIGNS = { 'within-subjects': 'Within-subjects', 'between-subjects': 'Between-subjects', groups: 'Existing groups' }

/** Names, one per line: quick to type, and to paste from a document or a table. */
function Names({ title, detail, example, value, fixed, tall, imported, onChange }: {
  title: string
  detail: string
  example: string
  value: string
  fixed: boolean
  tall?: boolean
  /** Never typed here, so its box is as high as its names. */
  imported?: boolean
  onChange: (value: string) => void
}): React.JSX.Element {
  const id = useId()
  return <section className="group names">
    <h2><label htmlFor={id}>{title}</label>{detail && <small id={`${id}detail`}>{detail}</small>}</h2>
    <textarea id={id} aria-describedby={detail ? `${id}detail` : undefined} className={imported ? 'input fit' : tall ? 'input tall' : 'input'} value={value} readOnly={fixed} spellCheck={false}
      placeholder={fixed ? 'None' : `For example\n${example}`} onChange={(event) => onChange(event.target.value)} />
  </section>
}

/** When a questionnaire is asked, and how long it is. */
const asked = (survey: Survey): string => facts(askedAt(survey), survey.conditions && `in ${survey.conditions.join(' and ')}`,
  survey.tasks && `with ${survey.tasks.map((task) => `“${task}”`).join(' and ')}`, differs(survey) && 'texts differ by condition', count(questionsOf(survey).length, 'question'),
  languagesOf(survey).length > 1 && languagesOf(survey).map(languageName).join(' and '))

/** What participants are asked: the study's own questionnaires, those from a file and the ready ones. */
function Asked({ setup, fixed, onChange }: { setup: StudySetup; fixed: boolean; onChange: (questionnaires: Survey[]) => void }): React.JSX.Element {
  const { questionnaires, conditions, tasks, pictures } = setup
  /** The one being written, and where it goes when it is done. */
  const [open, setOpen] = useState<{ survey: Survey; at: number; notes?: string[] } | null>(null)
  const [removed, setRemoved] = useState<{ survey: Survey; at: number } | null>(null)
  const [problem, setProblem] = useState('')
  const file = useRef<HTMLInputElement | null>(null)
  const ids = questionnaires.map(({ id }) => id)
  const ready = READY.filter(({ id }) => !ids.includes(id))

  function save(survey: Survey, at: number): void {
    const before = questionnaires[at] ?? null
    const next = settled(survey, before, ids.filter((id) => id !== before?.id))
    onChange(before ? questionnaires.map((other, index) => index === at ? next : other) : [...questionnaires, next])
    setRemoved(null)
  }
  function add(value: string): void {
    setProblem('')
    if (value === 'file') file.current?.click()
    else if (value === 'new') setOpen({ survey: newSurvey(ids, 'post-task'), at: questionnaires.length })
    else save(READY.find(({ id }) => id === value)!, questionnaires.length)
  }
  async function read(chosen: File | undefined): Promise<void> {
    if (!chosen) return
    try {
      const { survey, left } = fromFile(await chosen.text())
      setOpen({ survey, at: questionnaires.length, notes: left })
    } catch (reason) {
      setProblem(errorMessage(reason))
    }
  }
  const undo = removed && <Row key="removed" label={`“${removed.survey.title}” removed`}>
    <Button onClick={() => { onChange([...questionnaires.slice(0, removed.at), removed.survey, ...questionnaires.slice(removed.at)]); setRemoved(null) }}>Undo</Button></Row>

  return <Group title="Questionnaires">
    {questionnaires.map((survey, at) => <Fragment key={survey.id}>
      {removed?.at === at && undo}
      <Row label={survey.title} detail={asked(survey)}>{!fixed && <>
        <Button aria-label={`Edit ${survey.title}…`} onClick={() => setOpen({ survey, at })}>Edit…</Button>
        <Button aria-label={`Remove ${survey.title}`} onClick={() => { onChange(questionnaires.filter((other) => other !== survey)); setRemoved({ survey, at }) }}>Remove</Button>
      </>}</Row>
    </Fragment>)}
    {(removed?.at ?? -1) >= questionnaires.length && undo}
    {fixed ? questionnaires.length === 0 && <Row label="None" detail="StudyGaze asks nothing" />
      : <Row label={questionnaires.length ? 'Another one' : 'None yet'} wrong={Boolean(problem)} detail={problem || 'Your own, or a LimeSurvey file'} control>
        <Select value="" onChange={(event) => add(event.target.value)}>
          <option value="">Add…</option>
          <option value="new">New Questionnaire…</option>
          <option value="file">From a File…</option>
          {ready.length > 0 && <optgroup label="Ready to use">{ready.map(({ id, title }) => <option key={id} value={id}>{title}</option>)}</optgroup>}
        </Select>
        <input ref={file} type="file" accept=".lss,.json" hidden aria-label="Questionnaire file" onChange={(event) => { void read(event.target.files?.[0]); event.target.value = '' }} />
      </Row>}
    {open && <QuestionnaireEditor survey={open.survey} study={setup.id} notes={open.notes} conditions={conditions}
      people={several(setup) ? [] : conditions.map((name) => ({ name, conditions: [name] }))} tasks={tasks.map((name) => ({ id: name, name }))} onClose={() => setOpen(null)}
      timings={(Object.keys(TIMINGS) as Timing[]).filter((timing) => timing !== 'each-picture' || pictures || open.survey.timing === timing)}
      onDone={(survey) => { save(survey, open.at); setOpen(null) }} />}
  </Group>
}

/** What the study compares and what everyone does. It is saved as it is typed; recorded sessions keep what they had. */
export function Setup({ study, snapshot, recording, onNew, onImport, onTable, onPictures, onPreview, onSave }: {
  study: OpenStudy
  snapshot: Pick<StudySnapshot, 'sessions' | 'browser' | 'eyeTracking' | 'extensions'>
  recording: boolean
  onNew: () => void
  onImport: () => void
  /** Asks for the researcher's own schedule. */
  onTable: () => Promise<StudySetup['table'] | undefined>
  /** Asks for pictures and copies them into the study. */
  onPictures: () => Promise<Pick<Pictures, 'folder' | 'files'> | null | undefined>
  onPreview: (pictures: Pictures) => void
  onSave: (setup: StudySetup) => void
}): React.JSX.Element {
  const { sessions, browser, eyeTracking, extensions } = snapshot
  const imported = study.plan && !study.plan.local ? study.plan : undefined
  const planned = areasIn(study.plan)
  const [setup, setSetup] = useState(() => setupOf(study.plan, sessions))
  const [conditions, setConditions] = useState(() => setup.conditions.map((name) => imported ? facts(name) : name).join('\n'))
  const [tasks, setTasks] = useState(() => setup.tasks.join('\n'))
  const [results, setResults] = useState(() => setup.results.join('\n'))
  const [seconds, setSeconds] = useState(() => String(setup.pictures ? setup.pictures.seconds ?? '' : 5))
  const [sites, setSites] = useState(() => setup.sites.join(', '))
  /** What it recorded when the page was opened: a row that is turned off stays where it is. */
  const [before] = useState(() => recordersOf(study.plan, sessions, eyeTracking))
  const [changing, setChanging] = useState(false)
  const unsaved = useRef<{ setup: StudySetup; timer: number } | null>(null)

  function save(): void {
    if (!unsaved.current) return
    window.clearTimeout(unsaved.current.timer)
    onSave(unsaved.current.setup)
    unsaved.current = null
  }
  const leave = useRef(save)
  leave.current = save
  useEffect(() => () => leave.current(), [])

  function change(changes: Partial<StudySetup>): void {
    const next = changed(setup, changes)
    window.clearTimeout(unsaved.current?.timer)
    unsaved.current = { setup: next, timer: window.setTimeout(save, 400) }
    setSetup(next)
  }

  async function order(value: string): Promise<void> {
    if (value !== 'import') return change({ table: null, balanced: value === 'balanced' })
    const table = await onTable()
    if (!table) return
    const stated = setupFrom(table, setup.design)
    setConditions(stated.conditions.join('\n'))
    setTasks(stated.tasks.join('\n'))
    change(stated)
  }

  /** The time in the box, when it is one a picture can be shown for. */
  const timed = (text: string): number | null => Number(text) >= 0.1 && Number(text) <= 3600 ? Number(text) : null

  async function show(value: string): Promise<void> {
    if (value !== 'choose') return change({ pictures: null })
    const chosen = await onPictures()
    if (chosen) change({ pictures: { ...chosen, seconds: timed(seconds), random: setup.pictures?.random ?? true } })
  }

  const recorded = sessions.filter((row) => row.role === 'participant' && !row.simulated && row.stage !== 'prepared' && !row.startupFailed &&
    row.plan && row.plan.studyId === study.plan?.studyId).length
  const kept = recorded > 0 && !changing
  const held = recording || kept || Boolean(study.problem)
  const fixed = Boolean(imported) || held
  /** What is entered can be thought of after the sessions, until something has been. */
  const entered = recording || Boolean(study.problem || imported) || (kept && sessions.some((row) => row.results))
  const { table, pictures } = setup
  const recorders = setup.recorders ?? before
  const records = (name: string): boolean => recorders.includes(name)
  const record = (name: string, on: boolean): void =>
    change({ recorders: on ? [...recorders, name] : recorders.filter((other) => other !== name && !(name === 'gaze' && other === 'intellij')) })
  const recorder = (name: string, label: string, detail: React.ReactNode, off = false): React.JSX.Element => <Row key={name} label={label} detail={detail} control={!held}>
    {held ? records(name) ? 'On' : 'Off' : <Switch checked={records(name)} disabled={off} onChange={(on) => record(name, on)} />}</Row>
  const connected = [...new Set([...browser.recorders.map((item) => item.recorder), ...connectedOf(before)])]
  const strange = hostsIn(sites).find((site) => !SITE.test(site))
  const compared = setup.conditions.length > 1
  const within = several(setup)
  const each = tasksEach(setup)
  const rated = setup.questionnaires.find(({ timing }) => timing === 'each-picture')
  const ordered = within || setup.tasks.length > 1
  /** Which of the tasks somebody does then changes from person to person. */
  const some = !within && each < setup.tasks.length
  const balanced = setup.balanced || some
  /** One task for every condition is meant; one of several that comes back rarely is. */
  const repeated = !table && within && setup.tasks.length > 1 && each * setup.conditions.length > setup.tasks.length
  const folders = [...new Set(pictures?.files.flatMap(foldersOf))]
  const nobodys = folders.filter((name) => !picturesFor([`${name}/`], [...setup.conditions, ...setup.tasks]).length)
  const unseen = Boolean(rated) && !pictures
  const note = study.problem ?? (recording ? 'Stop the recording to change the setup.'
    : unseen ? `“${rated!.title}” is asked after each picture. Choose the pictures.`
    : imported && !nobodys.length ? 'Made in StudyLoop. Only its pictures and what it records are changed here.'
    : kept ? `${count(recorded, 'session')} recorded with this setup.`
    : nobodys.length ? `No condition or task is called ${nobodys.map((name) => `“${name}”`).join(' or ')}, so ${nobodys.length > 1 ? 'their' : 'its'} pictures aren’t shown.`
    : repeated ? `With ${each * setup.conditions.length} sessions and ${setup.tasks.length} tasks, everyone repeats a task.`
    : recorded ? 'Recorded sessions keep the setup they had.' : '')

  /* What can't be changed now is text in the same place, not a control nobody can use. */
  /** Its names come from the table, and so do the design and who does how much. */
  const given = fixed || Boolean(table)
  const named = (name: string): React.JSX.Element => <span title={name}>{name}</span>
  const detail = (text: string): string => fixed ? '' : table ? 'From the table' : text
  const stated = planOf(setup, study.name)
  const plan = imported ?? (stated && { ...stated, sha256: '' })
  /** Whoever comes brings their group along; a condition that comes with a link is known only in StudyLoop. */
  const open = Boolean(plan && conditionOpen(plan))
  const known = plan?.participants && !(open && plan.linked)
  const schedule = plan?.participants ? grid(plan, sessions) : []
  const longest = Math.max(1, ...schedule.map(({ blocks }) => blocks.length))
  const fewest = Math.min(longest, ...schedule.map(({ blocks }) => blocks.length))
  /** Where the study runs in several places, the one a participant is counted in; undefined before the first of them. */
  const placeOf = (participant: string | undefined): string | undefined => participant && plan && placesOf(plan).length && !plan.linked && !plan.participants?.table
    ? sessions.find((row) => row.participant === participant && row.place)?.place ?? placeWith(plan, Number(participant.slice(1))) ?? '' : undefined
  const people = schedule.filter(({ participant }) => !isPilotId(participant))
  const finished = people.filter(({ blocks, done }) => done >= blocks.length).length
  const { conditions: first, all } = known ? balancedAfter(plan) : { conditions: 1, all: 1 }

  return <>
    <Toolbar title="Setup" note={note} wrong={Boolean(study.problem) || (!recording && (unseen || (!kept && nobodys.length > 0)))}>
      {imported && <Button disabled={recording} onClick={onImport}>Import…</Button>}
      {recorded > 0 && <Button disabled={recording} onClick={() => setChanging(!changing)}>{changing ? 'Done' : 'Change'}</Button>}
      <Button variant="primary" className="button--next" disabled={recording} onClick={onNew}>New Session</Button>
    </Toolbar>
    <div className="page">
      <div className="columns setup">
        <div className="column">
          <Names title="Conditions" detail={detail('One per line, none if nothing is compared')} example={'Old design\nNew design'} value={conditions} fixed={given} imported={Boolean(imported)}
            onChange={(text) => { setConditions(text); change(withNames(setup, 'conditions', lines(text))) }} />
          <Names title="Tasks" tall detail={detail('One per line')} example={'Find a product\nCompare two prices'} value={tasks} fixed={given} imported={Boolean(imported)}
            onChange={(text) => { setTasks(text); change(withNames(setup, 'tasks', lines(text))) }} />
          {(!imported || setup.results.length > 0) && <Names title="Results" detail={entered ? '' : 'You enter them for each session; a question is yes or no'} example={'Errors\nScore (out of 20)\nFinished the task?'} value={results} fixed={entered} imported={Boolean(imported)}
            onChange={(text) => { setResults(text); change({ results: lines(text) }) }} />}
          {planned.length > 0 && <Names title="Areas" detail={`You draw them on ${rated || setup.pictures?.files.length ? 'the pictures' : 'the sessions’ videos'}`} example="" value={planned.join('\n')} fixed imported onChange={() => {}} />}
          <Asked setup={setup} fixed={fixed} onChange={(questionnaires) => change({ questionnaires })} />
        </div>
        <div className="column">
          <Group title="Participants">
            {imported && !imported.participants ? <Row label="Not stated" detail="The protocol doesn’t say who does what" /> : <>
            <Row label="Planned" detail={finished ? `${finished} finished` : placesOf(imported).length ? `In ${placesOf(imported).join(' and ')}` : 'How many take part'} control={!given}>
              {given ? (table ? people.length : setup.planned) ?? 'Not stated'
                : <TextInput type="number" min={1} max={MOST} step={1} value={setup.planned ?? ''}
                  onChange={(event) => change({ planned: Math.min(MOST, Math.floor(Math.abs(Number(event.target.value)))) || null })} />}
            </Row>
            <Row label="Design" detail={!compared ? 'Nothing is compared' : within ? imported?.participants?.arms ? 'Each does those of their group' : table ? 'Everyone does several' : 'Everyone does all' : setup.design === 'groups' ? 'Each belongs to one' : table ? 'Everyone does one' : 'Each gets one, at random'} control={!given}>
              {given ? compared ? DESIGNS[setup.design] : 'One group'
                : <Select value={compared ? setup.design : ''} disabled={!compared} onChange={(event) => change({ design: event.target.value as StudySetup['design'], each: null })}>
                  {!compared && <option value="">One group</option>}
                  {Object.entries(DESIGNS).map(([design, name]) => <option key={design} value={design}>{name}</option>)}
                </Select>}
            </Row>
            {(!imported || ordered || table) && <Row label="Order" detail={table ? 'From the table' : !ordered ? 'Of conditions and tasks'
              : balanced ? 'Changes by participant' : 'The same for everyone'} control={!fixed}>
              {fixed ? table ? named(table.file) : !ordered ? 'None' : balanced ? 'Balanced' : 'As listed'
                : <Select value={table ? 'table' : !ordered ? '' : balanced ? 'balanced' : 'listed'} onChange={(event) => void order(event.target.value)}>
                  {ordered || table ? <><option value="balanced">Balanced</option>
                  {!some && <option value="listed">As listed</option>}</> : <option value="">None</option>}
                  {table && <option value="table">{table.file}</option>}
                  <option value="import">From a Table…</option>
                </Select>}
            </Row>}
            <Row label={within ? 'Tasks per condition' : 'Tasks per participant'} detail={fewest < longest ? `${fewest} to ${longest} sessions each`
              : `${count(plan ? longest : each, 'session')} each`} control={!given}>
              {given ? table ? 'As in the table' : each
                : <Select value={each} disabled={setup.tasks.length < 2} onChange={(event) => change({ each: Number(event.target.value) })}>
                  {Array.from({ length: Math.max(1, setup.tasks.length) }, (_, index) => <option key={index} value={index + 1}>{index + 1}</option>)}
                </Select>}
            </Row></>}
          </Group>
          <Group title="Recorded" detail="Besides the screen, more in Settings">
            {recorder('gaze', RECORDERS.gaze, RECORD.gaze)}
            {EXTENSIONS.filter((name) => extensions.includes(name) || before.includes(name)).map((name) => <Fragment key={name}>
              {name === 'intellij' ? recorder(name, RECORDERS[name], records('gaze') ? RECORD[name] : 'Needs eye tracking', !records('gaze')) : recorder(name, RECORDERS[name], RECORD[name])}
              {name === 'browser' && <Row label="Websites" wrong={records(name) && Boolean(strange)} detail={records(name) && strange ? `“${strange}” isn’t an address` : 'Separated by commas'} control={!held}>
                {held ? named(sites || 'None') : <TextInput value={sites} disabled={!records(name)} spellCheck={false} placeholder="chatgpt.com"
                  onChange={(event) => { setSites(event.target.value); change({ sites: hostsIn(event.target.value).filter((site) => SITE.test(site)) }) }} />}</Row>}
            </Fragment>)}
            {connected.map((name) => {
              const found = browser.recorders.find((item) => item.recorder === name)
              return recorder(name, found?.title ?? name, found ? KEEPS[found.content] : 'Not connected')
            })}
          </Group>
          {/* Last in its column and with room for all its rows, so that choosing pictures moves nothing. */}
          <Group title="Pictures" className="pictures-setup" detail={held || !pictures ? undefined : 'Shown on a grey screen, never enlarged'}>
            <Row label="Show" detail={pictures ? facts(count(pictures.files.length, 'picture'), folders.length > 0 && count(folders.length, 'folder')) : 'PNG or JPEG files'} control={!held}>
              {held ? named(pictures?.folder ?? 'Nothing') : <Select value={pictures ? 'chosen' : ''} onChange={(event) => void show(event.target.value)}>
                <option value="">Nothing</option>
                {pictures && <option value="chosen">{pictures.folder}</option>}
                <option value="choose">Choose…</option>
              </Select>}
            </Row>
            {pictures && <>
            <Row label="Time for each" detail={timed(seconds) ? 'After a cross for 1 s' : 'Until the space bar'} control={!held}>
              {held ? timed(seconds) ? `${timed(seconds)} s` : 'No limit'
                : <span className="unit"><TextInput type="number" min={0.1} max={3600} step="any" value={seconds} onChange={(event) => {
                setSeconds(event.target.value)
                change({ pictures: { ...pictures, seconds: timed(event.target.value) } })
              }} /><span aria-hidden="true">s</span></span>}
            </Row>
            <Row label="Picture order" detail={pictures.random ? 'Drawn for each session' : 'By the pictures’ names'} control={!held}>
              {held ? pictures.random ? 'Random' : 'As listed' : <Select value={pictures.random ? 'random' : 'listed'}
                onChange={(event) => change({ pictures: { ...pictures, random: event.target.value === 'random' } })}>
                <option value="random">Random</option>
                <option value="listed">As listed</option>
              </Select>}
            </Row>
            <Row label="As participants see it" detail="Esc ends it"><Button disabled={recording} onClick={() => onPreview(pictures)}>Preview</Button></Row></>}
          </Group>
        </div>
        {plan?.participants && <Group title="Schedule" detail={!known || plan.participants.table ? undefined
          : open ? 'New Session asks for each participant’s group' : all === 1 ? `The same for everyone${setup.pictures?.random ? ' but the pictures’ order' : ''}` : `Balanced after every ${all} participants${first > 1 && first < all ? `, the conditions alone after ${first}` : ''}`}>
          {!known ? <Row label={plan.participants.groups ? 'Kept in StudyLoop' : 'Drawn in StudyLoop'} detail="Create the participants’ links there, then import its study file again" />
            : <table className="schedule">
            <thead><tr><th scope="col">Participant</th>{Array.from({ length: longest }, (_, index) => <th key={index} scope="col">Session {index + 1}</th>)}<th scope="col">Recorded</th></tr></thead>
            <tbody>{schedule.map(({ participant, blocks, done }, at) => <Fragment key={participant}>
              {placeOf(participant) !== placeOf(schedule[at - 1]?.participant) && <tr><th scope="rowgroup" colSpan={longest + 2}>{placeOf(participant) || 'Elsewhere'}</th></tr>}
              <tr>
              <th scope="row">{participant}</th>
              {blocks.map((block) => {
                const task = plan.tasks.find((item) => item.id === block.taskId)?.title
                return <td key={block.index} title={facts(compared && block.condition, task)}>
                  {facts(compared && block.condition) || (task ?? '—')}{compared && block.condition && task && <small>{task}</small>}</td>
              })}
              {blocks.length < longest && <td colSpan={longest - blocks.length} />}
              <td>{done} of {blocks.length}</td>
              </tr></Fragment>)}</tbody>
          </table>}
        </Group>}
      </div>
    </div>
  </>
}
