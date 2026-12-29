# Enter the protocol details directly

If you already know the design, skip the chat: one form states the whole study. It works without a
model, and the chat stays available afterwards.

On a new study without a connected model, choose **Enter protocol details**. On a study with a draft,
choose **Edit details**.

## Fill it in

| Part | What it asks |
| --- | --- |
| **Study** | Its name and your research questions |
| **Design and conditions** | The [design](#choose-a-design), then each condition and **How they differ**: what one has that another doesn't, and what happens between them, such as a training. Whoever reads or repeats the study needs it |
| **Participants** | Who takes part, how many, and optionally the ethics approval and [several labs](record-with-studygaze.md#record-in-several-places) |
| **Tasks** | How long a visit takes, and what participants do. A session is one task in one condition; a visit is all of a participant's sessions together |
| **What is recorded** | The screen, eye tracking, the browser, a coding agent or an editor. It decides which measures the form offers |
| **Measures** | What you compare. The **main measure** is the one your conclusion rests on |
| **Questionnaires** | [Your own](questionnaires.md), in any language, written here or taken from a file |
| **AI rules** | For each condition, whether participants work without AI and which AI tools they may use |

Choose **Save draft**. If something is missing or out of range, the form lists each problem and links
to its field. Nothing reaches a participant yet: [review and apply the protocol](protocol-draft.md) next.

## Choose a design

| Design | Who does what |
| --- | --- |
| **Within-subjects** | Everyone does every condition, in a balanced order or the same one |
| **Between-subjects** | Each participant gets one condition, drawn at random |
| **Two factors** | You vary two things at once, such as two layouts and two page lengths |
| **Existing groups** | Participants belong to a condition already, such as novices and experts |
| **Correlational** | Everyone works the same way, and [your measures are related to each other](#relate-measures-to-each-other) |
| **No comparison** | Everyone works the same way, and you describe what happens |

## Choose measures

Tick the few that answer your research questions. Everything else is recorded all the same, and
[Data](data.md) can show it.

- **Other measures** searches the measure catalogue. For workload, trust and the like, look there for
  a published questionnaire before you write one: others have checked that it measures what it says.
- **Results you enter** are what you count or judge yourself, such as “Errors” or “Finished?”. You type
  them in StudyGaze beside each session's video, during the study or long after it. A name that ends with
  a question mark is answered yes or no, and “Score (out of 20)” sets the highest number. If it is a
  judgement, write down the rule first, and
  [check it with a second person](data.md#results-you-judge-yourself).
- **Areas you draw** are parts of what participants see, such as the price tag in an advert, when eye
  tracking is recorded. Each measures how much of the looking went there; with a question mark at the
  end of its name, whether the eyes rested there at all. You draw them in StudyGaze on your pictures or
  a session's video. The parts of a web page need no drawing: tick **Page parts looked at**.

## Main question

A study with two factors has three answers: what the first factor changes, what the second changes, and
whether one depends on the other. **Main question** says which of them your conclusion rests on. It is
tested as if it stood alone, and the other two are corrected for each other. **All three alike** corrects
all three, which takes more participants.

Where the second factor is groups of people, it starts with **Whether one group changes more**. For a
training that is the question to ask: those without it get better at a second test too, so only the
difference between the groups says what the training adds.

## Relate measures to each other

Choose **Correlational** if you ask how something people differ in goes with a result, such as whether
those with more experience make fewer errors. The **main measure** is what you want to explain.
StudyLoop relates each other measure to it and
[tests every relation](data.md#studies-that-relate-measures), so tick only those your questions name.

A relation doesn't say what causes what. If people can be drawn into groups, compare the groups.

## AI rules

Write them down before you collect data, so readers can see what each condition allowed. **Say how they
are kept and checked…** adds what happens to the data of someone who breaks them. StudyLoop's own analyses
always go by the condition participants were given; any other choice is for you to carry out. The
[check for AI use](control-arm-review.md) covers the conditions in which **Participants work without AI**.

## Next steps

- [Questionnaires](questionnaires.md)
- [Review and apply the protocol](protocol-draft.md)
