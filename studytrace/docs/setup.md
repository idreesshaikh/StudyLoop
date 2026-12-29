# Setup

StudyTrace runs on Macs with Apple silicon and on Linux with GNOME 45 or later or with X11, where it has not been used with an eye tracker yet. It records from the Tobii trackers that the Tobii Pro SDK 2.1 bundled with TittaPy 2.1 drives: the Pro Spark, Nano, Fusion and Spectrum. It has been used in sessions with a Pro Spark only, so pilot any other model before a study.

## One-time setup

1. Install StudyTrace as the [README](../README.md#install) says. For gaze, include the eye-tracking part and install Tobii Pro Eye Tracker Manager. Without a tracker, skip step 2.
2. Connect the tracker and participant monitor, and make the participant monitor the main display. In Tobii Pro Eye Tracker Manager, create a display setup for it. Use a separate researcher display for the controls when available.
3. Edit `config.toml` with the participant monitor name and its measured visible width and height. Without measurements, StudyTrace uses the size the display reports and accepts a difference of up to `reported_size_tolerance_mm` from the tracker's display area, because reported sizes are rounded. An installed `studytrace` reads the `config.toml` of the folder it runs in and saves to `recordings/` there; the file needs only the values you change. Run `studytrace doctor` and fix any reported issue.
4. On a Mac, allow the Terminal app **Screen & System Audio Recording** in macOS Privacy & Security. The first `studytrace doctor` makes macOS ask for it. On Linux with GNOME, `studytrace doctor` asks you to log out and in once, for a small extension that says which app is in front (it is listed in GNOME's Extensions app), and then which screen to share: choose the participant's.
5. Install the CodeGRITS plugin in the JetBrains IDE. In its settings, enable IDE Tracking and Eye Tracking, select the Tobii tracker, set its sample frequency to the rate your sessions record at (60 Hz on a Spark), turn Screen Recording off, and set its output folder to `codegrits_out` in the folder you record in.
6. To let StudyTrace start and stop CodeGRITS automatically, build its bridge in StudyTrace's repository with `./intellij-bridge/build.sh`, followed by the folder that contains the IDE's `lib` unless that is IntelliJ IDEA in Applications. This needs a JDK with `javac` and `jar`; the bridge targets IntelliJ 2026.1. Install `dist/studytrace-intellij-bridge.zip` from the JetBrains IDE's **Settings → Plugins → gear → Install Plugin from Disk**, restart the JetBrains IDE and open one project. Then run `studytrace doctor --codegrits`: it also names the Python interpreter that CodeGRITS has to use.

CodeGRITS's screen-recording option stays off. StudyTrace makes the one screen video and keeps CodeGRITS XML beside it as separate data.

The bridge uses a private local socket and does not need Accessibility or Automation permissions. From version 0.4.0 it also reports where the JetBrains IDE's editors and tool windows are on the screen, which StudyTrace logs during a session (`ide_layout.jsonl`) to tell gaze on a terminal, run console or chat panel apart. From 0.5.0 it also reports what the JetBrains IDE shows over them: the code completion list, popups, dialogs, the sticky lines at the editor's top and a pending inline suggestion such as GitHub Copilot's, with the ID of the plugin that made it; and it listens to the JetBrains IDE's inline-suggestion events (shown, typed into, accepted, hidden and why), which StudyTrace logs as `suggestions.jsonl`. It reads only positions, IDs, Java class names and the suggestion's length, never contents or the suggestion's text. After an update, restart the JetBrains IDE.

## Each session

Measure the participant's eye-to-screen distance, calibrate, record, and validate the calibration again if your protocol requires it:

```bash
studytrace calibrate P01 S01 --distance 65
studytrace start P01 S01 --distance 65 --codegrits
studytrace stop P01 S01
studytrace calibrate P01 S01 --validate-only
```

The session folder is `recordings/P01/S01/`. It contains the screen video, gaze files, copied CodeGRITS XML in `codegrits_raw/`, and a separate `derived/timeline.csv`. CodeGRITS content is not rendered into the video.

Run a short pilot first. Check that the correct monitor is recorded, gaze arrives, the calibration is acceptable and CodeGRITS XML appears in the session folder. Use `studytrace recover P01 S01` after an interrupted session.
