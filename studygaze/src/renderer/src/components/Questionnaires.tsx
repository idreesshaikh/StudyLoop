import { useEffect, useRef, useState } from 'react'
import { Ask } from '@shared/questionnaire/Ask'
import { inCondition, questionsOf } from '@shared/questionnaire/model'
import { directionOf, languageName, wordsOf } from '@shared/questionnaire/words'
import type { QuestionnaireAnswer, StudyIds } from '@shared/study'
import { seedOf, type Questionnaire } from '@shared/questionnaires'
import { Button } from './UI'
import { count, facts } from '../lib/format'

/**
 * The questionnaires, over the whole screen: the participant answers on the study computer, so nothing of the session (its
 * condition, its data quality) may show. The researcher opens it and hands over; only its own buttons leave it.
 */
export function Questionnaires({ who, surveys, condition, language, during, onAnswer, onClose }: {
  who: StudyIds
  surveys: Questionnaire[]
  /** The session's: what people read can differ by it. */
  condition?: string | null
  /** What they are asked in. Without one each comes as it was written. */
  language?: string
  /** While it records: the participant sits there already, and goes on after the last answer. */
  during?: boolean
  onAnswer: (answer: QuestionnaireAnswer) => Promise<void>
  onClose: () => void
}): React.JSX.Element {
  const dialog = useRef<HTMLDialogElement | null>(null)
  const heading = useRef<HTMLHeadingElement | null>(null)
  const [step, setStep] = useState(during ? 0 : -1)
  const survey = surveys[step]
  const own = language ?? surveys.at(-1)?.language ?? 'en'
  const words = wordsOf(own)

  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => heading.current?.focus(), [step])

  return (
    // Chromium closes a dialog on a second Escape even when its cancel event was refused, so the key is refused too.
    <dialog ref={dialog} className="questionnaires" aria-labelledby="questionnaire-title" onCancel={(event) => event.preventDefault()}
      onKeyDown={(event) => { if (event.key === 'Escape') event.preventDefault() }}>
      <div className="questionnaires-body">
        {step < 0 ? (
          <div className="questionnaires-page">
            <h2 ref={heading} id="questionnaire-title" tabIndex={-1}>Questionnaires for {who.participant}</h2>
            <ul>{surveys.map((item) => <li key={item.id}>{item.title} <span>{facts(count(questionsOf(item).length, 'question'), language && languageName(item.translations?.[language] ? language : item.language ?? 'en'))}</span></li>)}</ul>
            <p>Hand the computer to the participant, then choose Begin.</p>
            <div className="questionnaires-actions">
              <Button onClick={onClose}>Not Now</Button>
              <Button variant="primary" onClick={() => setStep(0)}>Begin</Button>
            </div>
          </div>
        ) : !survey ? (
          <div className="questionnaires-page" lang={own} dir={directionOf(own)}>
            <h2 ref={heading} id="questionnaire-title" tabIndex={-1}>{words.thanks}</h2>
            <p>{words.tell}</p>
            <div className="questionnaires-actions">
              <Button variant="primary" onClick={onClose}>{words.done}</Button>
            </div>
          </div>
        ) : (
          <Ask key={survey.id} survey={inCondition(survey, condition)} language={language ?? survey.language ?? 'en'} seed={seedOf(survey, who)} step={surveys.length > 1 ? `${step + 1} / ${surveys.length}` : undefined}
            onAnswer={async (responses, msToComplete) => { await onAnswer({ id: survey.id, responses, msToComplete }); if (during && step + 1 === surveys.length) onClose(); else setStep(step + 1) }} />
        )}
      </div>
    </dialog>
  )
}
