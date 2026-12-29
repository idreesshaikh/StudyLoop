# Sessions without AI

When a condition works without AI, StudyLoop checks its sessions for what StudyCode
captured that points to AI use, and says so on the session on [Run](sessions.md). It is a prompt for your judgement,
not a verdict. The error rates of its signals have not been measured, and no
outcome verifies that a participant used AI or stayed free of it.

The check covers conditions the protocol declares as control conditions. It never
guesses them from condition names.

## What each outcome means

| Shown as | Meaning |
| --- | --- |
| **AI-use signal recorded** | A rule fired on the captured data: an accepted inline suggestion, or an agent turn or tool call from hooks you installed. It is a reason to look, not proof of AI use |
| **No AI-use signal recorded** | No such signal appears in the captured data. AI use outside the capture is still possible, so this never shows that no AI was used |
| **Still running** or **No end recorded** | The session has not ended, or its end never arrived, so the review abstains for now |
| **Some capture was off** | A setting the review needs, such as pastes, was switched off for that link. Nothing is lost; the review can't cover it |
| **Recording incomplete** | Events never arrived, so the review abstains |
| **Not checked for AI use: old condition** | The session ran under a condition name the protocol no longer has, so StudyLoop can't tell whether AI was allowed |

Provider queries, bulk-edit heuristics and pastes are shown as ambiguous signals
and do not count as evidence: formatters, snippets and renames can produce the
same pattern. The review never excludes a session by itself.

!!! warning "Accuracy not yet measured"
    Under **What the recording can't see** the review says its error rates are not
    measured. Independent scripted calibration sessions, with a person taking each route,
    are required before its sensitivity and specificity can be stated. Until then,
    treat every outcome as a prompt for your own judgement.

## Use the review

1. On **Run**, choose the line that says how many sessions **need a look**, or any session
   without AI in the list.
2. Read why it is listed and which signals were recorded, such as accepted inline
   suggestions, agent messages and agent tool uses.
3. Record your decision with a reason. See
   [Decide whether it counts](sessions.md#decide-whether-it-counts).

Open **What the recording can't see** for the limits: external command-line
agents, drag-and-drop and clipboard tools, activity outside the editor, and the
inline-suggestion routes that keybindings miss.

## Analysing with the review

Use random assignment as the primary comparison. Treat accepted suggestions and
hooked-agent events as a lower bound on captured use, not total exposure. Do not
exclude participants, or describe a control arm as clean, because a session shows
**No AI-use signal recorded**. Use self-report and
[Non-compliance sensitivity](non-compliance.md) to describe AI use you could not
observe.

Also look the other way: someone who was allowed AI may not have used it. The design card
and the analysis report count the sessions with recorded AI use in every condition, and
`sessions.csv` in the data bundle has it for each session as `aiUse`.

## Next steps

- [StudyCode's captured data](../extension/captured-data.md) lists every event the review reads
- [Scope and limits](../reference/scope.md)
