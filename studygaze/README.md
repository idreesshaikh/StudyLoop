<p align="center">
  <img src="assets/icon.svg" alt="" width="96" height="96">
</p>

<h1 align="center">StudyGaze</h1>

<p align="center">Eye-tracking studies on Mac and Linux, free and open source.</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="docs/first-session.md">Your first session</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="https://github.com/idreesshaikh/StudyLoop">StudyLoop</a>
</p>

StudyGaze calibrates a Tobii eye tracker, records the gaze and the screen together, and measures what each participant
looked at.

![A session in StudyGaze: the screen recording with the gaze on it, a timeline of the apps in front and of two areas, and the measured accuracy](docs/session.webp)

*A simulated session. The ring around the gaze is as large as its measured error.*

- **Set up** the conditions and tasks. StudyGaze gives every participant their order, balanced or from your own table, and asks
  your own questionnaires, in as many languages as you need, before, during and after a session.
- **Show** pictures full screen, each for a set time or until a key is pressed, in an order drawn for each session. Or let
  participants use any program, or an experiment in PsychoPy that says what it showed when.
- **Record** the screen, the gaze and the app in front on one clock. Accuracy is measured before and after, a session
  that is interrupted can be recovered, and everything stays on your computer.
- **Enter** what you count or judge yourself, such as errors or a score, beside each session's video.
- **Look** at the gaze on the video, detect fixations, and draw areas to see how long each was looked at, on a timeline
  or as a focus map. On your own pictures, one map and one set of areas cover every participant. Web pages need no
  drawing: StudyGaze lists their headings, paragraphs and code blocks, and who saw or missed each.
- **Export** the study as tables for your statistics program, with a codebook and a draft of the methods section.

It works with the Tobii screen-based trackers that [Titta](https://github.com/dcnieho/Titta) supports, and is tested with
the Tobii Pro Spark. Without one, StudyGaze records the screen alone.

## Install

On a Mac with Apple silicon, paste this into Terminal:

```sh
curl -fsSL https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyGaze
```

On Linux with an Intel or AMD processor:

```sh
wget -qO- https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyGaze
```

StudyGaze is then among your apps. The same command updates it.

- **Without the terminal:** download [StudyGaze.dmg](https://github.com/idreesshaikh/StudyLoop/releases/latest/download/StudyGaze.dmg), open it and drag StudyGaze to
  Applications. The first time, macOS says that it can't check the app, because it isn't registered with Apple. Choose **Done**,
  then **System Settings → Privacy & Security → Open Anyway**. For Ubuntu and Debian there is
  [StudyGaze.deb](https://github.com/idreesshaikh/StudyLoop/releases/latest/download/StudyGaze.deb).
- **On Linux, StudyGaze works with GNOME 45 or later,** the standard desktop of Ubuntu since 24.04. Before the first recording you
  log out and in once, for a small GNOME extension that tells StudyGaze which app is in front, and choose which screen to share.
  Other desktops need X11: choose the session named **Xorg** or **X11** on the login screen.
- **What is tested:** on Linux, whole sessions on virtual computers with Ubuntu 24.04 and 26.04, but no eye tracker yet. On a Mac, both.

To record gaze, choose **StudyGaze → Settings → Eye tracking → Add** once. It downloads 270 MB, which includes Tobii's own
software under Tobii's licence for research use, and needs 2 GB of free space.

## Documentation

- [Your first session](docs/first-session.md): an example to look at, then a short session of your own, in ten minutes.
- [Running a study](docs/running-a-study.md): preparing the computer, piloting and recording participants.
- [Study design](docs/study-design.md): the known problems of such studies, what StudyGaze does about each, and what it
  leaves to you.
- [What each measurement means](docs/research-checks.md): what to report for each, and what it can't show.
- [Quickstart in the terminal](docs/quickstart.md): a complete session without an eye tracker.
- [Evaluating the tools](docs/evaluating-the-tools.md): checks without a participant, and how to measure the tools themselves.

## The framework

StudyGaze is part of [StudyLoop](https://github.com/idreesshaikh/StudyLoop), a framework of tools for studies of people working at a computer. It needs
none of the others. A study adds the ones it needs, and what they record joins the same timeline.

| Tool | What it is for |
| --- | --- |
| [StudyLoop](https://github.com/idreesshaikh/StudyLoop) | its own app: designing a study from the literature, preregistering it, and comparing its data |
| [StudyTrace](../studytrace) | the recorder inside StudyGaze, on its own in the terminal |
| [StudyCode](https://github.com/idreesshaikh/StudyLoop/tree/main/extension) | what happens in VS Code |
| [StudyBrowser](browser-extension) | pages and AI chats in Chrome |
| [StudyAgent](../studyagent) | what Claude Code, Codex and Gemini CLI do |
| [CodeGRITS](https://github.com/codegrits/CodeGRITS) | what happens in a JetBrains IDE, and the code that was looked at |

## Build

You need Node.js 22.13 or newer, [uv](https://docs.astral.sh/uv/) and, for the JetBrains bridge, a JDK 21. In the folder `studygaze/`:

```sh
../studytrace/setup.sh                        # once: the recorder's Python
../studytrace/intellij-bridge/build.sh        # once: the bridge for JetBrains IDEs
npm ci
npm run dev                                   # the app, with live reload
npm run dist                                  # the app for this computer in dist/, with everything it needs inside
```

On a Mac the build is ad-hoc signed, so macOS asks for Screen Recording permission again after every rebuild. With an Apple Developer ID, remove `identity`
from `electron-builder.yml` and set `notarize` to `true`.

## Test

In the same folder:

```sh
export PYTHONPATH="$PWD/../studytrace/src:$PWD" STUDYTRACE_PYTHON="$PWD/../studytrace/.venv/bin/python"
npm run typecheck && npm --prefix browser-extension run typecheck && npm test
"$STUDYTRACE_PYTHON" -B -m pytest -q tests/*.py
```

Where loopback sockets are blocked, `STUDYGAZE_TEST_TRANSPORT=memory npm test` runs the bridge tests in memory.

## Credits

StudyBrowser (`browser-extension/`) is a capture-only fork of the MIT-licensed `vitalysim/browser-bridge`. Gaze recording uses [Titta](https://github.com/dcnieho/Titta) (Niehorster et al., 2020), and IDE gaze uses [CodeGRITS](https://github.com/codegrits/CodeGRITS). StudyGaze is MIT-licensed ([LICENSE](../LICENSE)); what it is built with, and what **Add** downloads, is in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md); to cite it, see [CITATION.cff](../CITATION.cff). How to report a problem or add a recorder: [CONTRIBUTING.md](../CONTRIBUTING.md).
