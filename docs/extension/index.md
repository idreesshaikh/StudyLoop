# About StudyCode

StudyCode is the VS Code extension participants run during a study. It times the
session, asks the study's short questions, and records editor activity as one
file per session. It does not record keystrokes or the code participants write.

[Install it](install.md) once and connect it with the link your researcher sent. From
then on the study decides what is recorded:

- You read the study's consent statement and choose **I consent** before any session
  can start.
- The study assigns your condition. StudyCode doesn't show it to you.
- Events are written to your computer first and then sent to the study server.

## What participants see

| Where | What it shows |
| --- | --- |
| Status bar | `Study: idle`, then the countdown (`42:10`), `42:10 paused` during a break, and `Study: debrief` at the end. Click it to open the session menu. |
| **StudyLoop study** sidebar | Three views: **Session**, **What is captured** and **Your data**. |
| Prompts | The fatigue question, the stuck prompt on the code, and the questions at the start and end of a session. |

[Run a session](using.md) walks through each of these.

## For researchers

### What the signals can show

An edit marked `origin: ai` arrived within 500 ms of an accepted inline
suggestion, or added 80 or more characters in under 50 ms. Formatters,
snippets and renames can produce the same pattern, and the error rates of
these signals have not been measured. StudyCode cannot show that a participant in
a no-AI condition used no AI, and a missing signal does not show that no AI
was used.

Coding agents such as Claude Code are recorded by hooks you install, and
structural measures of Python code are computed after the session. StudyLoop
joins them to StudyCode's events by session.

### Try it without a study

StudyCode also runs unpaired: each session asks for a participant ID and a condition,
shows no consent statement and writes to a local folder. The repository includes
[`extension/examples/studycode-lab`](https://github.com/idreesshaikh/StudyLoop/tree/main/extension/examples/studycode-lab),
a workspace set to a 15-minute session and a 15-second stuck threshold. Open
`sample_app.py`, start a session, make a few edits, then stay on `prioritize_tasks`
without typing to see the stuck prompt.

Unpaired sessions read the `studycode.*` settings, which are described in the **Settings**
editor under *StudyCode*. While StudyCode is connected to a study, changing them does not
change what is recorded, and the attempt is recorded as `settings_override_attempt`.

## Next steps

- [Install and connect](install.md)
- [Captured data](captured-data.md) and [Privacy](privacy.md)
- Researchers: [Give participants StudyCode](../platform/give-participants-studycode.md)
