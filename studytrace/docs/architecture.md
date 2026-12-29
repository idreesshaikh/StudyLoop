# Architecture

```text
Tobii tracker (Titta) ─── calibration, validation, gaze ──┐
macOS screen capture ──── checkpointed screen video ──────┤
macOS ─────────────────── app in front, windows ──────────┤
JetBrains + CodeGRITS ─── XML, layout, suggestions ───────┼── session folder ── timeline.csv, fixations,
VS Code + StudyCode ───── editor events ──────────────────┤                     audit, exports
Chrome + StudyBrowser ─── browser and AI chat events ─────┤
Coding agents ─────────── logs, telemetry ────────────────┤
Any recorder ──────────── recorder.json + Study Events ───┘
```

`studytrace start` starts the gaze, screen and foreground recorders together and shows a flash at the start; `stop`
shows another and stops them. The flashes' spacing in the video is checked against the wall clock. Every other source writes
its own folder in the session, on the same wall clock: CodeGRITS through the included JetBrains bridge (its XML is
copied into `codegrits_raw/`), StudyCode and StudyBrowser through StudyGaze or by following the session folder, and
any other tool through the recorder contract (`src/studytrace/contract/`).

After the session, `timeline` merges every source into `derived/timeline.csv`, `fixations` classifies fixations
with I2MC and maps each to the code line, IDE area, app and AI chat part under it, and `audit` checks the session
against what was requested. These analyses never change the recorded files: what they compute goes to `derived/`,
and the exports read from there. The screen video carries only the flashes; the gaze replay is a separate file.

See [setup](setup.md) for the Mac and tracker requirements, and [session files](session-files.md) for each file.
