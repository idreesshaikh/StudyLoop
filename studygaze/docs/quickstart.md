# Quickstart: a complete session without an eye tracker

This walks through one session from calibration to a StudyLoop dataset in about ten minutes, on any Apple Silicon Mac, with no tracker attached. StudyTrace's simulator stands in for the Tobii tracker. Everything it records is marked as a test, so it can never be mistaken for participant data.

## 1. Install StudyTrace

You need [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv tool install --python 3.10 "studytrace[eye-tracking] @ git+https://github.com/idreesshaikh/StudyLoop#subdirectory=studytrace"
studytrace doctor
```

This is the recorder of the StudyGaze app, on its own in the terminal. Without a tracker, `doctor` says that none was found, which is expected here. The first time, macOS asks whether your terminal may record the screen; the screen video needs it.

## 2. Record a session from the terminal

```sh
export STUDYTRACE_SIMULATE=synthetic        # or a recorded session folder, which is replayed in real time
studytrace calibrate P900 S01 --distance 65 --root /tmp/studytrace-demo
studytrace start     P900 S01 --distance 65 --root /tmp/studytrace-demo
studytrace status    P900 S01 --root /tmp/studytrace-demo    # "gaze is arriving"
# work on the screen for a minute
studytrace stop      P900 S01 --root /tmp/studytrace-demo
studytrace calibrate P900 S01 --validate-only --root /tmp/studytrace-demo
studytrace audit     P900 S01 --root /tmp/studytrace-demo
studytrace replay    P900 S01 --root /tmp/studytrace-demo
```

The screen flashes white and black briefly at start and at stop. Those flashes are the markers that align the video with the gaze. Stop prints a warning that the session used simulated gaze.

The session folder `/tmp/studytrace-demo/P900/S01/` now holds:
- the screen video, checkpointed every 15 s;
- the gaze in HDF5;
- the calibration and the validation after recording;
- the foreground-app log and a merged `derived/timeline.csv`;
- `derived/gaze-replay.mp4`, the video with the gaze drawn on it, in a ring as large as the measured error.

## 3. Hand the session to StudyLoop

```sh
studytrace studyloop-export --root /tmp/studytrace-demo --out /tmp/studytrace-demo/dataset.json
```

StudyLoop's analysis loads the file with `Dataset.from_json`. The simulated session is marked `synthetic`, so StudyLoop keeps it out of confirmatory analysis.

For a public dataset or the paper, two more exports work on any study's folder:

```sh
studytrace bids-export --root recordings --out bids/ --author "Your Name"    # BIDS 1.11 eye tracking
studytrace methods-report --root recordings --out methods.md --pilot P44   # methods section, Dunn et al. 2023
```

Both leave simulated sessions out. `methods-report` refuses to run when only simulated sessions exist, so try it on real recordings.

## 4. The same session in the desktop app

```sh
open --env STUDYTRACE_SIMULATE=synthetic -a StudyGaze
```

Quit StudyGaze first if it is open.

1. Choose **New Study…** and name it. The simulator needs a study of its own; StudyGaze refuses to simulate beside real sessions.
2. **Setup** opens. Type two conditions and two tasks to see how participants get their order, or leave it empty. Then choose **New Session**.
3. If it asks for eye tracking, add it once in **Settings**. Enter a viewing distance and confirm the consent. The button at the top right is always the next step: **Calibrate**, **Start Recording**, **Stop Recording**, **Check Accuracy**.
4. The session now shows its video, its timeline and what was recorded. **Generate** the gaze on the video.

The new session is titled **Simulated Session**, its recording says **Simulated**, and it never counts as a participant's.

## 5. With real hardware

Unset `STUDYTRACE_SIMULATE`, connect the Tobii Pro tracker and install Tobii Pro Eye Tracker Manager. Run `studytrace doctor` again; it should say “Ready to record”. Before the first participant, run a 5-minute pilot on yourself: calibrate, record, stop, validate after recording, audit.

To capture a JetBrains IDE (CodeGRITS), VS Code, Chrome or coding agents, see [Running a study](running-a-study.md#what-can-be-recorded).
