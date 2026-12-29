import { useEffect, useRef, useState } from 'react'
import type { MenuCommand, StudyCommand, StudyIds, StudyInput, StudySession, StudySnapshot } from '@shared/study'
import { picturesOf } from '@shared/protocol'
import { areasIn, questionnairesFor, ratedWith, resultsFor, type Questionnaire } from '@shared/questionnaires'
import { Activity } from './components/Activity'
import { Questionnaires } from './components/Questionnaires'
import { Sidebar, type Page } from './components/Sidebar'
import { Button, Toolbar } from './components/UI'
import { draftFor, nextDraft, readiness, type Draft } from './lib/draft'
import { useDevices, useHealth, useLab, type Lab } from './lib/lab'
import { askedAfter, askedDuring, canValidate, isOpen, nameOf, openedPages, opensAt, sameSession } from './lib/session'
import { NewSession } from './views/NewSession'
import { PagesPage } from './views/PagesPage'
import { PicturesPage } from './views/PicturesPage'
import { Recording } from './views/Recording'
import { Session } from './views/Session'
import { Setup } from './views/Setup'

export default function App(): React.JSX.Element | null {
  const lab = useLab()
  const { snapshot, act, refresh } = lab

  useEffect(() => window.lab.onCommand((command: MenuCommand, about?: string) => {
    const actions: Partial<Record<MenuCommand, () => Promise<unknown>>> = {
      'open-study': () => window.lab.openStudy(about), 'open-example': window.lab.openExample, 'new-study': () => window.lab.newStudy(false), 'new-study-from-protocol': () => window.lab.newStudy(true), 'receive-study': () => window.lab.receiveStudy(about!),
      'import-protocol': window.lab.importProtocol, 'import-trials': () => window.lab.importTrials().finally(refresh), 'import-results': () => window.lab.importResults().finally(refresh), 'show-study': window.lab.showStudy, 'remove-study': window.lab.removeStudy,
      'export-study': () => window.lab.exportStudy().finally(refresh), 'export-prompts': () => window.lab.exportPrompts().finally(refresh), 'export-for-studyloop': () => window.lab.exportForStudyLoop().finally(refresh)
    }
    const action = actions[command]
    if (action) void act(action)
  }), [act])

  if (!snapshot) return <div className="window" />
  if (snapshot.study) return <Study key={snapshot.study.folder} lab={lab} snapshot={snapshot} />
  return (
    <div className="window">
      <Sidebar study={null} sessions={[]} selected={null} page={null} creating={false} finding={0} renaming={false}
        onSelect={() => {}} onPage={() => {}} onNew={() => {}} onRename={() => {}} />
      <main className="detail">
        <Toolbar title="StudyGaze" />
        <div className="empty">
          <h2>Start with a study</h2>
          <p>A study is a folder with its participants’ sessions.</p>
          <div>
            <Button disabled={lab.busy} onClick={() => void act(() => window.lab.openStudy())}>Open Study…</Button>
            <Button disabled={lab.busy} onClick={() => void act(() => window.lab.newStudy(true))}>New from StudyLoop…</Button>
            <Button variant="primary" disabled={lab.busy} onClick={() => void act(() => window.lab.newStudy(false))}>New Study…</Button>
          </div>
          <Button variant="plain" disabled={lab.busy} onClick={() => void act(window.lab.openExample)}>Look at an example first</Button>
        </div>
        <Activity activity={null} message={lab.message} onDismiss={lab.dismiss} tell={lab.tell} />
      </main>
    </div>
  )
}

/** One study: its sessions at the left, the chosen one at the right. */
function Study({ lab, snapshot }: { lab: Lab; snapshot: StudySnapshot }): React.JSX.Element {
  const { act, busy, activity } = lab
  const { sessions } = snapshot
  const study = snapshot.study!
  // A new study starts with what it compares.
  const [chosen, choose] = useState<StudyIds | 'new' | Page | null>(sessions.length || study.plan ? null : 'setup')
  const [draft, setDraft] = useState<Draft>(() => nextDraft(snapshot))
  const [asking, setAsking] = useState<{ input: StudyInput; surveys: Questionnaire[]; during?: boolean } | null>(null)
  const [renaming, setRenaming] = useState(false)
  const [finding, setFinding] = useState(0)

  // A recording is where the researcher is needed; otherwise the newest session, or the first one to record.
  const open = sessions.find(isOpen)
  const saved = sessions.filter((row) => row.stage === 'saved')
  const setup = chosen === 'setup'
  const pictures = chosen === 'pictures' ? study.plan?.pictures : undefined
  const pages = chosen === 'pages' && sessions.some(openedPages)
  const page: Page | null = setup ? 'setup' : pictures ? 'pictures' : pages ? 'pages' : null
  const session = typeof chosen === 'object' ? chosen : null
  const shown = page ? undefined : chosen === 'new' ? open : sessions.find((row) => session && sameSession(row, session)) ?? open ?? saved[0]
  const creating = !shown && !page
  const devices = useDevices(creating && !busy, draft.gaze === 'tobii' && snapshot.eyeTracking)
  const ready = readiness(snapshot, draft, devices)
  const health = useHealth(open, busy, lab.refresh)
  // Who comes next, and with what, follows from the plan.
  const plan = JSON.stringify([study.plan?.sha256, study.plan?.recorders])
  const planned = useRef(plan)
  useEffect(() => {
    if (planned.current === plan) return
    planned.current = plan
    setDraft(nextDraft(snapshot))
  }, [plan])

  function startNew(): void {
    choose('new')
    // Whoever is being prepared stays; after a recording it is the next one's turn.
    if (!ready.current && !draft.distance && !draft.consent) setDraft(nextDraft(snapshot))
  }

  useEffect(() => window.lab.onCommand((command: MenuCommand) => {
    if (command === 'new-session') startNew()
    if (command === 'setup') choose('setup')
    if (command === 'find') setFinding((value) => value + 1)
    if (command === 'rename-study') setRenaming(true)
  }))

  /** Opens the questionnaires after the task that this session still misses. */
  function ask(row: StudySession): void {
    const open = askedAfter(row).filter((item) => item.state !== 'answered').map((item) => item.id)
    const surveys = questionnairesFor(row.plan, row).filter((survey) => open.includes(survey.id))
    if (surveys.length) setAsking({ surveys, input: answering(row) })
  }
  const answering = (row: StudySession): StudyInput => ({ participant: row.participant, session: row.session, distanceCm: null, codegrits: false, condition: row.condition, language: row.language })

  // What has its minute opens by itself, once nothing else is going on.
  const recording = open?.stage === 'recording' && !health?.exited && !busy && !asking ? open : undefined
  const next = recording && opensAt(recording, askedDuring(recording).find(({ minutes }) => minutes !== undefined))
  useEffect(() => {
    if (!recording || !next) return
    const timer = window.setTimeout(() => setAsking({ during: true, input: answering(recording),
      surveys: askedDuring(recording).filter((survey) => (opensAt(recording, survey) ?? Infinity) <= next) }), next - Date.now())
    return () => window.clearTimeout(timer)
  }, [next, recording?.participant, recording?.session])
  // They fill the screen. While it records, StudyGaze comes to the front for them and goes away again.
  const cover = asking && (asking.during ? 'during' : 'here')
  const was = useRef(cover)
  useEffect(() => {
    if (cover !== was.current) lab.tell(() => window.lab.cover(Boolean(cover), (cover ?? was.current) === 'during'))
    was.current = cover
  }, [cover])

  /** The study's pictures, over the whole screen, until the last one is over or Esc is pressed. */
  function present(row: StudySession): void {
    const pictures = row.plan?.pictures
    if (pictures && picturesOf(row).length) void act(() => window.lab.showPictures(pictures, { participant: row.participant, session: row.session }))
  }

  /** Whether it worked. */
  async function run(command: StudyCommand, input: StudyInput): Promise<boolean> {
    const result = await act(() => window.lab.run(command, input))
    const row = result?.sessions.find((item) => sameSession(item, input))
    if (!result || !row) return false
    const worked = result.activity?.exitCode === 0
    if (command === 'start' && isOpen(row)) {
      choose(row)
      if (row.stage === 'recording') present(row)
    }
    if ((command === 'stop' || command === 'recover') && row.stage === 'saved') {
      choose(row)
      setDraft(nextDraft(result))
    }
    // The tracker's validation comes first, while the participant still sits as they did during the task.
    const over = command === 'stop' ? !canValidate(row) : command === 'validate' && worked
    if (over && row.stage === 'saved' && askedAfter(row).some((item) => item.state === 'missing')) ask(row)
    return worked
  }

  /** A saved or open session is run as it was recorded. */
  const again = (row: StudySession): StudyInput => ({
    participant: row.participant, session: row.session, gaze: row.requested?.gaze, gazeRateHz: row.requested?.gazeRateHz, codegrits: row.codegritsEnabled,
    distanceCm: row.calibration?.distanceCm ?? null, displayIndex: devices.display?.index ?? null, consent: true
  })

  function trash(ids: StudyIds): void {
    const index = sessions.findIndex((row) => sameSession(row, ids))
    const next = sessions.slice(index + 1).concat(sessions.slice(0, index).reverse()).find((row) => row.stage !== 'prepared')
    void act(() => window.lab.trashSession(ids)).then((result) => {
      if (!result || result.sessions.some((row) => sameSession(row, ids))) return
      if (!creating) choose(next ?? null)
      setDraft(nextDraft(result))
    })
  }

  function select(row: StudySession): void {
    if (row.stage !== 'prepared') return choose(row)
    // Not recorded yet: it goes on where it was left.
    setDraft(draftFor(snapshot, row.participant, draft))
    choose('new')
  }

  const show = (ids: StudyIds): void => lab.tell(() => window.lab.showSession(ids))
  return (
    <div className="window">
      {asking && <Questionnaires who={asking.input} surveys={asking.surveys} condition={asking.input.condition} language={asking.input.language} during={asking.during}
        onClose={() => {
          // The next ones wait until these count as asked.
          if (asking.during) return void act(window.lab.snapshot).finally(() => setAsking(null))
          setAsking(null)
          lab.refresh()
        }}
        onAnswer={async (answer) => { await window.lab.answerQuestionnaire(asking.input, answer) }} />}
      <Sidebar study={study} sessions={sessions} selected={shown ?? (creating && ready.current || null)} page={page} creating={creating && !ready.current} finding={finding} renaming={renaming}
        onSelect={select} onPage={choose} onNew={startNew} onRename={(name) => { setRenaming(false); if (name) void act(() => window.lab.renameStudy(name)) }} />
      <main className="detail">
        {setup ? <Setup key={study.plan && !study.plan.local ? study.plan.sha256 : 'here'} study={study} snapshot={snapshot} recording={Boolean(open)} onNew={startNew} onImport={() => void act(window.lab.importProtocol)}
            onTable={() => act(window.lab.importSchedule)} onPictures={() => act(window.lab.addPictures)} onPreview={(pictures) => void act(() => window.lab.showPictures(pictures))} onSave={(next) => lab.tell(async () => { await window.lab.saveSetup(next); lab.refresh() })} />
          : pictures ? <PicturesPage key={pictures.folder} pictures={pictures} planned={areasIn(study.plan)} statements={ratedWith(study.plan)} conditions={study.plan!.conditions} sessions={sessions} busy={busy} act={act} tell={lab.tell} />
          : pages ? <PagesPage sessions={sessions} busy={busy} act={act} tell={lab.tell} />
          : !shown ? <NewSession snapshot={snapshot} draft={draft} devices={devices} busy={busy} onDraft={setDraft} onShow={show} onTrash={trash}
            onAsk={() => setAsking({ input: ready.input, surveys: ready.unasked })} onRun={(command) => void run(command, ready.input)}
            onFolder={() => void act(() => window.lab.chooseAgentFolder())} />
          : isOpen(shown) ? <Recording row={shown} name={nameOf(shown, sessions)} snapshot={snapshot} health={health} busy={busy} onRun={(command) => void run(command, again(shown))} onShow={() => present(shown)}
              onAsk={(surveys) => setAsking({ during: true, surveys, input: answering(shown) })} />
          : <Session key={`${shown.participant}/${shown.session}`} row={shown} folder={study.folder} act={act} tell={lab.tell} busy={busy || Boolean(open)}
              name={nameOf(shown, sessions)}
              results={resultsFor(study.plan, shown)} planned={study.plan?.pictures?.files.length ? [] : areasIn(study.plan)}
              onResults={(results) => lab.tell(async () => { await window.lab.enterResults({ participant: shown.participant, session: shown.session }, results); lab.refresh() })}
              onRun={(command) => run(command, again(shown))} onAsk={() => ask(shown)} onNew={startNew}
              onShow={() => show(shown)} onTrash={() => trash(shown)} />}
        <Activity activity={activity && !['preflight', 'smoke'].includes(activity.command) ? activity : null} message={lab.message}
          onDismiss={lab.dismiss} tell={lab.tell} />
      </main>
    </div>
  )
}
