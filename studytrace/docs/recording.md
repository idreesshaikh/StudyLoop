# Recording a session

How to record with `studytrace`, what keeps a long session safe, and how to test without a tracker. [Setup on a Mac](setup.md) comes first.

## Record from the terminal

Recordings go to `recordings/` in the folder you run it in, unless `--root` names another folder; use the same folder or `--root` for every command.

```sh
studytrace doctor                               # what this Mac still needs
studytrace calibrate P01 S01 --distance 65      # calibrate and validate
studytrace start P01 S01 --distance 65 --codegrits
studytrace status P01 S01                       # during the session: is gaze arriving and being saved?
studytrace check-accuracy P01 S01               # during the session, at a break: accuracy from the recorded gaze
studytrace stop P01 S01
studytrace calibrate P01 S01 --validate-only    # validate again after recording
studytrace audit P01 S01                        # check the saved session without changing it
```

- `--gaze none` records the screen only.
- `--gaze-rate` sets the Tobii sampling rate; give the same rate to `calibrate` and `start`. Without it, calibration uses the rate Titta sets for the model (Spark and Nano 60 Hz, Fusion 120, Spectrum 600) and `start` keeps it. The recorder holds the session at that rate, also after the tracker lost power. `start` refuses a rate other than the calibration's, and with `--codegrits` a CodeGRITS sample frequency that differs: CodeGRITS sets the tracker to its own rate when it starts, and a tracker runs at one rate for every program.
- Calibration and validation show their targets on Titta's grey. With a dark editor theme, set `calibration_background` under `[display]` in `config.toml` to the editor's background colour, so the pupil is the size it will be during the task: a pupil-based tracker reports gaze shifted with pupil size, and Culemann et al. (2026) recommend calibrating at the task's brightness. Nothing lighter than Titta's grey (#808080) is allowed, since Titta writes some of its instructions in white; for a light theme, keep the grey. The calibration record and the methods draft name the colour. On a dark background the target's black disc hardly shows, but its white cross does.
- `--codegrits` adds the JetBrains IDE through CodeGRITS. `--vscode` adds VS Code, and `--agent-project FOLDER` the coding agents run in that folder.
- `--video-quality` (1080p, 720p, native) and `--segment-seconds` set the screen video. Complete checkpoints survive a crash; only the last unfinished one can be lost.
- The StudyGaze app runs the same recorder with a window instead of these commands.
- Use `stop` while a session's processes are running, and `recover` after they have exited. `start` never overwrites an existing session folder.
- `studytrace` alone lists every command, in the order a study needs them.

## Long sessions

- **Disk.** `status`, and StudyGaze while recording, says how much more fits, and warns 30 minutes before the space runs out. The video is kept as checkpoints until `stop`, which needs as much free space again to save it. The pilot recorded 0.68 GB an hour at 1080p.
- **Sleep.** `start` keeps the Mac and its displays awake until the recorders exit.
- **The tracker stops.** When a cable is pulled or the tracker restarts, the recorder keeps trying to reopen it. It puts the session's calibration back first, because a tracker without power forgets it. `gaze/outages.jsonl` has each outage, and `stop` reports them. This was tested on a simulated tracker only, so try it in the pilot.
- **The participant leaves.** A minute or more without eyes is an absence: someone left the desk or looked off the recorded screen. `gaze/absences.jsonl` has each one, and `stop`, `studytrace audit` and the methods draft give the data loss with and without them, so a break doesn't read as poor tracking. In P44 it is 47.8% with its four absences and 34.4% without.
- **The end.** `stop` merges the gaze a few MB at a time, which takes about 120 MB of memory at any length: 11 s for 8 hours at 60 Hz, about 8 s for each hour at 1200 Hz. If the recorder hangs, `stop` ends it and merges the gaze itself.

### Check the accuracy during a session

Accuracy changes most when the participant leaves the desk and comes back (Chatelain et al., 2018, [doi:10.1109/TCYB.2018.2866274](https://doi.org/10.1109/TCYB.2018.2866274)), so run `check-accuracy` after a break. Tell the participant first that dots are coming. It shows the validation's nine targets over the participant's screen for about ten seconds, while everything keeps recording. The screen stays visible around the target, so the pupil keeps the size it has during the task.

It measures the gaze as Titta measures a validation, over the last 300 ms of each target, and counts samples that never arrived as lost. A participant who is still reading misses the first targets, so a target where the gaze is more than 5° and three times the usual distance from the others' median offset is left out, and the check says how many were. It prints both eyes beside the accuracy after calibration, with the pupil then and now, and warns when:

- samples are missing: check the tracker's cable;
- an eye loses more than `max_data_loss_pct`: check how the participant sits;
- an eye is further off than `max_accuracy_deg`: stop, and calibrate a new session. If the pupil is 1 mm or more off the validation's, part of the error may stay;
- the gaze from the check wasn't saved: check the disk.

The session keeps its calibration. Each result goes into `accuracy_checks.jsonl`, and `ACCURACY_CHECK_START` and `_END` mark the interval in the timeline: leave it out of the analysis. This was tested on synthetic gaze only, so try it in the pilot.

## One display

Keep every study window on the participant display: the tracker sees gaze only there. The foreground log records whether the front window is on that display. StudyGaze warns during recording when it is not, and `stop` warns after a minute in total on another screen.

## Without an eye tracker: the simulator

Set `STUDYTRACE_SIMULATE` to a recorded session folder to replay its gaze in real time (looping), or to `synthetic` for generated fixations, saccades and blinks at 60 Hz (or at `--gaze-rate`). Calibration, validation and gaze recording then use the simulator; screen, foreground, IDE and browser capture run as usual.

```sh
STUDYTRACE_SIMULATE=synthetic studytrace calibrate P990 S01 --distance 65
STUDYTRACE_SIMULATE=synthetic studytrace start P990 S01 --distance 65
open --env STUDYTRACE_SIMULATE=synthetic StudyGaze.app    # the whole app
```

Simulated sessions are marked as such in the device record and calibration, `stop` warns that they are not participant data, and every export leaves them out unless asked. A real tracker refuses a simulated calibration and vice versa, and the simulator refuses a recordings folder that holds a real session: give it a folder of its own (`--root`), or a new study in StudyGaze. The simulator cannot test the Tobii SDK, the calibration screen or CodeGRITS's own gaze, so pilot on the tracker before the first participant.
