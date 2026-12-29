# Glossary

StudyLoop uses one name for each concept across the protocol, StudyLoop Web, StudyCode and
this documentation. The protocol field is the source of truth; the words in
**Avoid** are checked automatically in the user-facing documentation and
the web app's interface text, so they do not creep back in.

| Term | Protocol field | Meaning | Avoid |
|---|---|---|---|
| Study | `study` | One investigation with its own protocol, participants and data. | |
| Protocol | `protocolVersion` | The approved, versioned description of a study that StudyLoop compiles and StudyCode runs. | |
| Research question | `researchQuestions` | A question the study is designed to answer; analysis recipes are tied to it. | |
| Condition | `conditions` | One experimental arm a session runs under, such as *without AI* or *with Copilot*. | treatment group, control group, experimental group, trial arm |
| Control condition | `controlConditions` | A condition that serves as the comparison for the others. | control group |
| Factor | `factors` | One of two things a study varies at once, each with two levels. The conditions are their four combinations. The second can be groups of people, so that each does two of the four. | |
| AI access | `aiAccess` | Which AI tools each condition may use, and how deviations are handled. | |
| Participant | `participants` | A person taking part in the study. | subject, subjects, test subject |
| Session | – | One recording: a participant does one task in one condition. | |
| Visit | `session` | A participant's whole appointment, with all of their sessions. | |
| Task | `tasks` | What participants do in a session, as an addressable unit. | |
| Measure | `measures` | An outcome selected to answer a research question: a construct, the instrument that records it and the captured fields. | |
| Main measure | `mainMeasure` | The measure the conclusion rests on, often called the primary outcome. The others are secondary. | |
| Instrument | `instruments` | A data-collecting component: StudyCode, code metrics, agent capture, the task harness or surveys. | |
| Survey | `instruments.surveys` | A questionnaire instrument, such as raw NASA-TLX or SUS, scored as the protocol declares. | |
| Analysis plan | `analysisPlan` | Which analysis recipes answer which research question, fixed before data arrive. | |
| Analysis recipe | `analysisPlan.recipes` | A named, versioned analysis that StudyLoop runs on exported data. | |
| Capture | `capture` | What is recorded during sessions and which external producers are required. | |
| Phase | `phases` | A stage of the study lifecycle with the gates required to move past it. | |
| Design card | – | The exported, human-readable record of an applied design and how its sessions went. | |
| Preregistration draft | – | An export that answers the questions of a preregistration from the protocol and marks what is missing. | |
| Pilot session | – | A tagged session that checks capture and recipes; left out of the analysis. | |
| Evidence map | – | A versioned set of studies and passages that support or limit a design choice. | |
