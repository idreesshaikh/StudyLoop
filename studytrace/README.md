<p align="center">
  <img src="https://raw.githubusercontent.com/idreesshaikh/StudyLoop/main/studytrace/assets/icon.svg" alt="" width="96" height="96">
</p>

<h1 align="center">StudyTrace</h1>

StudyTrace records one study session into one folder: the screen video, gaze from a Tobii eye tracker with its calibration and validation, the app in front, and optional IDE, browser and coding-agent
evidence, all on one checked clock. After the session it finds fixations, checks what was captured, and exports the
sessions to StudyLoop and to BIDS, with a methods draft. It is the terminal version of the StudyGaze app, which carries
the same recorder: use whichever you prefer. It needs a Mac with Apple silicon, or Linux with GNOME 45 or
later or with X11, where it is not yet tested with an eye tracker.

## What a session records

| Stream | From | Kept as |
| --- | --- | --- |
| Gaze | Tobii trackers driven by Titta (Pro Spark, Nano, Fusion, Spectrum) | `gaze/gaze.h5`, with calibration and validation records |
| Screen | screen capture, in checkpoints that survive a crash | `screen.mov` |
| App in front, windows | macOS, GNOME or X11 | `foreground.jsonl`, `windows.jsonl` |
| JetBrains IDE | CodeGRITS, started and stopped through the included JetBrains bridge | `codegrits_raw/`, `ide_layout.jsonl`, `suggestions.jsonl` |
| VS Code | StudyCode, following the recording | `vscode/` |
| Chrome | StudyBrowser, through StudyGaze | `browser/` |
| Coding agents | the logs of Claude Code and Codex; live telemetry through StudyAgent | `agent/`, `studyagent-live/` |
| Any other recorder | a `recorder.json` and Study Event rows | `<recorder>/` |

Every stream is put on the wall clock and checked against the start and end flashes in the video. The details are in
[Session files and timing](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/session-files.md).

## Install

With [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`), which brings Python 3.10 itself:

```sh
uv tool install --python 3.10 "studytrace[eye-tracking] @ git+https://github.com/idreesshaikh/StudyLoop#subdirectory=studytrace"
studytrace doctor    # what this computer still needs
```

Without `[eye-tracking]` it is much smaller and records sessions without gaze. Recordings and `config.toml` are in
the folder you run it in, so give each study a folder of its own.

To change StudyTrace, or to run exactly the versions it is tested with, run `./setup.sh` in this folder instead. The command is
then `./studytrace`.

[Setup](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/setup.md) covers the tracker, the display, permissions and CodeGRITS.

## Record a session

```sh
studytrace calibrate P01 S01 --distance 65      # calibrate and validate
studytrace start P01 S01 --distance 65 --codegrits
studytrace stop P01 S01
studytrace calibrate P01 S01 --validate-only    # validate again after recording
studytrace audit P01 S01                        # check the saved session without changing it
studytrace fixations                            # of every session that has none yet
```

Without a tracker, `STUDYTRACE_SIMULATE=synthetic` replays generated gaze through the same code, and
`STUDYTRACE_SIMULATE=<session folder>` replays a recorded session. `studytrace` alone lists every command.

## Documentation

- [Setup](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/setup.md): one-time setup and each session.
- [Recording a session](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/recording.md): the commands, long sessions, the tracker losing power, and the simulator.
- [Session files and timing](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/session-files.md): what the folder holds, and how its streams share one clock.
- [Analysis and exports](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/analysis.md): fixations, the trials of an experiment, areas of interest drawn on the video and
  found in the IDE, AI chats and web pages, tables for the statistics, StudyLoop and BIDS exports, and the methods draft.
- [Recorders beyond gaze and screen](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/recorders.md): coding agents, IDE and browser recorders, ActivityWatch,
  and how to add a recorder.
- [Architecture](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/architecture.md) and [why these tools](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/docs/software-decision.md).

StudyTrace is one tool of [StudyLoop](https://github.com/idreesshaikh/StudyLoop), whose tools each work alone.

## Test

```sh
PYTHONPATH=src .venv/bin/python -m pytest -q tests   # no tracker, display or JetBrains IDE needed
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
```

How to report a problem or add a recorder: [CONTRIBUTING.md](https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md).

## Licence

StudyTrace is MIT-licensed ([LICENSE](https://github.com/idreesshaikh/StudyLoop/blob/main/studytrace/LICENSE)); to cite it, and Titta and I2MC with it, see [CITATION.cff](https://github.com/idreesshaikh/StudyLoop/blob/main/CITATION.cff). Installing it downloads its dependencies under their own licences, and this repository contains none of their code: Titta (CC BY 4.0, which asks for the citation), PsychoPy (GPL-3.0-or-later, with PyQt6 under GPL-3.0) for the calibration window, I2MC (MIT), and Tobii's `tobii-research`, which Tobii licenses for research use under its Pro SDK licence and which only Tobii distributes. Whoever passes on StudyTrace together with an installed environment passes on those packages too, under their terms.
