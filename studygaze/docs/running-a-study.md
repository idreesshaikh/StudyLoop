# Running a study

How to set up StudyGaze on the study's computer, pilot, and record participants. The app has this guide under **Help → StudyGaze Help**.

New to StudyGaze? Start with [Your first session](first-session.md), which needs neither an eye tracker nor a participant.

## Set up the computer once

These choices are in **Settings** (⌘,) and hold for every study.

1. **Eye tracking**, if you record gaze. **Add** downloads 270 MB and takes about five minutes. For a Tobii tracker, also install Tobii Pro Eye Tracker Manager.
2. **Display.** With a laptop and a monitor, the participant sits at the monitor and StudyGaze stays on the laptop. In the system's settings for displays, extend the desktop and make the display with the tracker the main one: that is the one recorded. Give the participant a keyboard and mouse of their own. Then confirm its active area in Tobii Pro Eye Tracker Manager. Then test the **Display corners**: a red square must sit in each.
3. **Extensions** record what happens in other programs. Switch on those your studies need.
   - **Browser.** Under **StudyBrowser**, open the extension's folder, load it in `chrome://extensions` with Developer mode on, and paste the token into its options. Load it in one Chrome profile only.
   - **JetBrains IDE.** Install [CodeGRITS](https://github.com/codegrits/CodeGRITS), then the bridge that comes with StudyGaze: in the IDE's **Settings → Plugins → gear → Install Plugin from Disk**, choose `StudyGaze.app/Contents/Resources/plugins/studytrace-intellij-bridge.zip` (in the Finder, Control-click StudyGaze and choose **Show Package Contents**; on Linux it is in `~/.local/share/StudyGaze/resources/plugins`, or with the .deb in `/opt/StudyGaze/resources/plugins`). Restart the IDE and open one project. In CodeGRITS's settings, turn on IDE Tracking and Eye Tracking, choose the Tobii tracker and the rate your sessions record at, and keep Screen Recording off. The Python interpreter is `~/Library/Application Support/StudyGaze/eye-tracking/bin/python3` and the output folder is `~/Library/Application Support/StudyGaze/codegrits_out`; on Linux both are in `~/.config/StudyGaze`. If you log in with Wayland there, as Ubuntu does, add the line `-Dawt.toolkit.name=XToolkit` under **Help → Edit Custom VM Options…**: without it, CodeGRITS isn't told where on the screen the IDE is.
   - **VS Code.** Install StudyCode, StudyLoop's VS Code extension.
   - **Coding agents.** Nothing to install. In **New Session**, choose the [folder](../plugins/agents/README.md) they run in.
   - **Any other recorder** is listed by itself while it is connected. To write one, see **Reference → Add a recorder** in StudyLoop's documentation.
4. **Ready to record → Check** looks at the disk, screen access, the display and the tracker. Linux with GNOME then asks which screen to share: choose the participant's. While it records, GNOME shows a symbol at the top of that screen. A click on it ends the sharing and the recording.

**Limits and video** opens `config.toml` with the limits for a good calibration and the video's quality, 1080p without sound by default. Remove the `#` before a line to change it.

## Make the study

A study is a folder on your drive, so P01 in one study never meets P01 in another. The menu under the study's name makes, opens and renames studies. To move one to another computer, copy its folder and choose **Open Study…**.

**With StudyLoop:** choose **Record in StudyGaze** there, on the study's **Run** page. If StudyLoop is on another computer or in a browser, save the study file there and choose **New Study from StudyLoop…** here. **Setup** then shows what it states. Only the pictures and what is recorded are changed here. For a newer version, do the same again.

**Without it:** choose **New Study…** and fill in **Setup**. Everything is saved as you type.

- **Conditions** and **Tasks** are names, one per line. During the session you open the texts, pages or programs yourself; [pictures](#show-pictures) are the one thing StudyGaze shows by itself.
- **Results** are what you count or judge yourself, such as “Errors”. You [enter them](#after-the-session) beside each session's video, and participants never see them. A name that ends with a question mark is answered yes or no, and “Score (out of 20)” takes nothing above 20.
- **Questionnaires** are [your own](#your-own-questionnaires), or ready to use.
- **Planned** is how many participants the study is to have. Decide it before the first one: stopping when a result looks good makes false findings more likely ([Simmons et al., 2011](https://doi.org/10.1177/0956797611417632)).
- **Design:** within-subjects, everyone works in every condition. Between-subjects, everyone gets one, drawn at random in blocks. With **Existing groups**, such as novices and experts, **New Session** asks for each participant's group.
- **Order:** **Balanced** changes the order from one participant to the next (a Williams design). **As listed** is the same for everyone. **From a Table…** takes [a schedule of your own](#a-schedule-of-your-own). **Schedule** shows who does what, and after how many participants the order is balanced: plan a multiple of that number.
- **Recorded** is what the study records besides the screen. For the browser, name the websites: nothing else is recorded in it. A study from StudyLoop that uses ChatGPT or Claude names them already.

Once a participant was recorded, the page can only be read until you choose **Change**. Sessions already recorded keep the setup they had.

To record one study in several places, name them in StudyLoop and give every computer the same study file. **New Session** then asks for the **Place** once, and each place has participant numbers of its own.

### Your own questionnaires

Under **Questionnaires → Add…**, choose **New Questionnaire…**, or **From a File…** for a LimeSurvey survey (exported as **Survey structure (.lss)**) or a questionnaire saved in another study. At the left is what participants see; choose a part of it and change it at the right. **Try It** asks you everything and saves nothing.

StudyLoop has the same editor. Its guide, **Design a study → Questionnaires**, describes every setting: kinds of questions, scores, languages, random orders, and questions that open during a session.

Before they answer the System Usability Scale, say which system it is about, and cite Brooke (1996) in the report. For “About the AI assistant”, cite [McGrath et al. (2025)](https://doi.org/10.3389/frai.2025.1582880). Ask that one only where people used an AI.

### Show pictures

StudyGaze can show photographs, designs or pages of a text over the whole screen while it records. Under **Pictures**, choose **Show → Choose…** and take a folder of PNG or JPEG files. The study keeps a copy.

- **Time for each** is in seconds. Leave it empty to let participants go on with the space bar.
- **Picture order** is drawn for each session, or follows the pictures' names.
- **Other pictures for each condition or task:** put them in folders with exactly those names. Those in `Bold` are shown only in the condition Bold, those in `Bold/Tides` only when the task Tides is due as well. Pictures in no folder are shown to everyone.
- **A questionnaire after each picture:** make your own with ratings and choose **Asked → After each picture**. Participants answer with the number keys.
- **Preview** shows them as participants will see them and saves nothing.

Before each picture a cross stands on grey for a second. A picture stands in the middle in its own size, or smaller if the screen is. For text, instructions or a comparison side by side, export slides as pictures.

**Start Recording** opens the first screen, on which the participant presses the space bar to begin. Esc interrupts it; **Show Pictures** goes on with the next one.

The time of a picture is exact to about one of the video's frames (33 ms). That is enough for fixations. For reaction times, or pictures shorter than a tenth of a second, use PsychoPy.

**What everyone looked at** is on the **Pictures** page, above the sessions in the list.

- **Focus map** darkens what was looked at less. Each session weighs the same, and each fixation is spread by that session's measured gaze error.
- **Fixations → Detect** finds those of every session that still lacks them. The map and the table need them.
- **Areas → Draw** is for the numbers. Drag a rectangle on the picture and type its name. It counts in every session, those still to come too. The map is hidden while you draw, so that an area follows the picture and not the eyes. The table says how many sessions looked there, for how long, and how soon.

### A schedule of your own

For a random order, or a list your lab already has, make a table with one row for each session, save it as CSV, and choose it under **Order → From a Table…**:

```
participant,condition,task
P01,"Figure, hard",Tides
P01,"Text, easy",Headphones
P02,"Text, easy",Tides
P02,"Figure, hard",Headphones
```

Leave out `condition` if nothing is compared, or `task` if there is only one. A participant does their rows from top to bottom, or by number if there is a `session` column. With several factors, name each combination, as above. To change something, change the file and choose it again.

## Record a session

1. **Before they come,** open the task's windows on the participant's display, close other tabs of the recorded sites, and turn on Do Not Disturb. **Settings → Ready to record → Check** says whether everything is there.
2. Choose **New Session**. The participant, task and condition are filled in from the schedule. Enter the distance from the eyes to the screen, and confirm the consent.
3. **Ask Questionnaires…** comes first if the study has any before the task. They fill the participant's display, which shows neither the condition nor any data.
4. **Calibrate**, and compare both eyes with the limit above them. If they are outside, calibrate again.
5. **Start Recording.** The screen flashes, and StudyGaze leaves the participant's display. With a second display it stays there and says when something needs attention. With one it hides: click its Dock icon to get it back. The icon shows an exclamation mark when something needs attention.
6. Write down on paper when something could affect the data, such as an interruption or a question. It tells you later which part to check ([Sharafi et al., 2020](https://par.nsf.gov/servlets/purl/10206986)).
7. **Stop Recording** once the last AI answer has finished.
8. **Check Accuracy** while the participant still sits as they did. The questionnaires after the task open next.

The filled button at the top right is always the next step. If StudyGaze or the recorder stopped by itself, it says **Recover Session**.

## What can be recorded

| | What it saves | Needs |
|---|---|---|
| Screen | The participant's display, as video | Always on |
| Eye tracker | Gaze, pupils and the measured accuracy | A Tobii tracker |
| Browser | Pages on the study's websites, and each prompt and answer in ChatGPT, Claude or [your own prototype](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/human-ai.md#a-prototype-of-your-own) | StudyBrowser |
| JetBrains IDE | Editing, and which code each gaze sample fell on | CodeGRITS, the StudyTrace bridge and a Tobii tracker |
| VS Code | Edits, with files named only by a number | StudyCode |
| Coding agents | Prompts, answers and tool calls, from their own logs | [The folder they run in](../plugins/agents/README.md) |
| An experiment of yours | What it showed, and when | [A table it writes](#trials-of-an-experiment) |

In the browser, passwords, keys and tokens are masked before they reach the disk. Turn off Chrome's Energy Saver (Settings → Performance) or keep the computer on mains power: otherwise Chrome stops a busy tab that has been hidden for five minutes.

## Participants and the schedule

- **Pilots** are P901 to P999: switch **Pilot** on, and StudyGaze gives the next free one. It can't be changed after recording, so the decision can't depend on the results.
- **Time on task** is the length of the recording. If you compare it, press **Start Recording** when the participant starts and stop when they finish.
- **A session you can't use:** open it and choose the reason under **In the analysis**. Its files and its place in the schedule stay, and every table leaves it out. Set the rules before you collect data, and decide by them, not by the result.
- **AI where there should be none:** if the protocol says that people work without AI in a condition, a session there with a prompt says so under **Needs attention**. StudyGaze can’t see an AI on a phone or on a website the study doesn’t record.
- **Someone drops out:** exclude one of their sessions, for example as **not finished**. **New Session** later gives their order to someone new. The number can skip ahead for that, for example from P04 to P07, because it also decides the order.
- **Someone withdraws:** open one of their sessions, press the bin at the top, and choose to move all of their sessions. Then empty the Trash, delete the exports they are in, and remember your backups. If you imported their sessions into StudyLoop, first choose **Delete all data…** there, in the menu of one of their sessions on **Run**.
- **A protocol from StudyLoop with links:** when StudyCode records too, participants join with a link, and StudyLoop draws their condition. Export the study file again after you create links, and choose **Import…** in **Setup**.

## Pilot first

Record a few minutes with the same tracker, display and programs as the study.

1. Open the session. **Recorded** has every recorder the study needs, and **Needs attention** isn't there: it appears only when a file is missing, damaged or at odds with the others.
2. **Generate** the **Gaze on the video** and check that it follows known targets.
3. Settle the font, the light and the seating distance: [Gaze quality](gaze-quality.md) says how, and why each one matters.
4. If the study measures how people use an AI, use it as they will, then **Detect** the fixations. In the IDE, accept one suggestion with Tab and dismiss one with Esc: `derived/suggestions.csv` has a row for each. In Chrome, read an answer with a code block: `chat_area` in `derived/fixations.csv` says `answer` and `code` where the video shows the gaze. Keep docked developer tools and pinch zoom out of sessions.

## Look at a session

- **Video.** Click it to play or pause.
- **Timeline.** The whole session: the app in front, AI use, typing, and how much gaze was seen. Click or drag to move the video there; Space plays it, and the arrow keys move by 5 seconds.
- **Recorded** gives what each recorder saved, and how much gaze was lost. Red means that something is wrong.
- **Accuracy** gives each eye before, during and after the task. No limit fits every study: the error has to be clearly smaller than the areas you compare.
- **Fixations → Detect** uses I2MC and takes about 3 minutes for each hour of 60 Hz gaze. Exports and **Draw** do it by themselves.
- **Areas → Draw** measures how long something on the screen was looked at. Drag a rectangle on the video and type its name, or take the one the study planned in StudyLoop. It counts only while the app under it is in use, and from start to end, unless you move the video and press **Set Here** beside **From** or **To**. The two times in brackets are the same area made smaller and larger by the measured gaze error: if they are far apart, the area is too small for the tracker. Press an area to see what was looked at inside it. Areas don't follow a page that scrolls; for the study's websites use [Pages](#what-people-saw-of-a-web-page).
- **The same areas for everyone:** **Copy to 14 Others** gives them to every other session of the same task and condition. Then open each one and check that its windows stood in the same places.

## What people saw of a web page

If the study records the browser, StudyGaze knows where every heading, paragraph, list item, table row, code block and picture of its websites was, however people scrolled. There is nothing to draw. Once a session's fixations are found, **Pages** appears above the sessions and shows a page from top to bottom:

- **In view** is how many sessions had the part on the screen, and **Looked at** how many looked at it at least once. The more of them looked at a part, the darker its words.
- **Time** is how long they looked, on average over all sessions that opened the page.

To study a document of your own, such as a guide or an article, put it on a website and name that website in **Setup → Recorded → Browser**. Each language or version needs an address of its own. Don't change the text during the study: parts are matched between people by their words.

**Export Study…** writes `page_parts.csv` with a row for each part and session, also for the ones nobody saw. A short paragraph is about as large as the gaze error, so look at the range (`dwell_low_ms` to `dwell_high_ms`) before you compare neighbours. Looked at doesn't mean read; compare the time with the number of words.

To find out which kinds of information people miss, say what each part is about. In Python, or the same way in R:

```python
import pandas as pd

parts = pd.read_csv("page_parts.csv")
same = ["page", "section", "kind", "text"]
parts[same].drop_duplicates().to_csv("topics.csv", index=False)
```

Open `topics.csv` in a spreadsheet, add a column `topic`, such as *installing* or *example*, and save it. Then:

```python
parts = parts.merge(pd.read_csv("topics.csv"), on=same)
parts["missed"] = parts["fixations"] == 0
missed = parts.groupby(["participant", "topic"])["missed"].mean().unstack()
missed.to_csv("missed.csv")
```

`missed.csv` has a row for each person and the share of each topic they missed. Have a second person code some of the parts too, and report how often you agreed.

## Trials of an experiment

An experiment of your own, with sounds, videos or keys to press, can say what was on the screen. In PsychoPy, or any script on the same computer, write a row with the time and a name whenever something appears:

```python
import csv, time

trials = csv.writer(open("trials.csv", "a", buffering=1, newline=""))


def shown(name=""):
    trials.writerow([time.time(), name])
```

In PsychoPy, call it with `win.callOnFlip(shown, "picture 3")`, in the Builder in a Code component under **Begin Routine**: the time is then the one at which it appears. A trial lasts until the next row, and `shown()` without a name ends the last one.

After recording, choose **Import Trials…** in the study's menu. One file can hold every participant: each row goes to the session it falls in, by its time. The timeline gets a lane with the trials, a new area counts only **During** the trial on the screen, and the exported tables name the trial.

## After the session

If the study has **Results**, open a session and type them beside its video. If one is a judgement, write down the rule first, let someone judge who doesn't know the condition where that is possible, and have a second person judge some of the sessions.

If the results are in a table already, choose **Import Results…** in the study's menu. The table is a CSV file with the columns `participant` and `session` and one named like each result. Several rows of a session are added up. StudyGaze says what it found and what it replaces before it enters anything.

### Sort the prompts to an AI

**Export AI Prompts…** in the study's menu writes a table with a row for each prompt to ChatGPT, Claude or a coding agent, with its answer. To count the kinds of prompts, name a result for each kind in **Setup**, add a column of that name to the table, write 1 beside each prompt of that kind, and bring the table back with **Import Results…**.

People tell an AI private things, so read the table before you share it. No other export holds what they wrote.

### Tables for the statistics

**Export Study…** in the study's menu makes a folder with everything the statistics need:

| File | What it holds |
|---|---|
| `sessions.csv` | A row per session: participant, condition, task and order; length; accuracy and gaze lost; AI use; every questionnaire's scores and answers; the results you entered |
| `apps.csv` | A row per session and app: how long it was in front |
| `trials.csv` | A row per picture or trial: how long it was shown, the gaze lost, and what it was rated with |
| `areas.csv` | A row per session and area, and per trial if there are any: how long and how often it was looked at, and the range that the gaze error allows |
| `page_parts.csv` | A row per session and part of each web page it opened |
| `fixations.csv` | A row per fixation: when, how long, where, on which app, area and trial |
| `columns.csv` | What each column means, with the wording and scale of each question |
| `methods.md` | A draft of the methods section |

An empty cell was not measured or never happened; it is never a zero. Excluded, pilot, simulated and unfinished sessions stay out, and the message says which. The pupil follows the brightness of the screen more than effort, so compare it only between screens of the same brightness ([Mathôt and Vilotijević, 2022](https://doi.org/10.3758/s13428-022-01957-7)).

**Send to StudyLoop**, in the menu under the study's name, puts every finished session into the study there, if StudyLoop is open. For a study that came as a file, the menu has **Export for StudyLoop…** instead, and StudyLoop takes that file with **Import recordings…** on the study's **Run** page. What is there already isn't added twice. Chat text and video stay in the session folder, `<study folder>/<participant>/<session>/`; StudyTrace's `docs/session-files.md` says what each file holds.

## Long sessions

- Make each block between breaks away from the desk a session of its own, as a task in **Setup** or in the StudyLoop protocol, with its own calibration. [Gaze quality](gaze-quality.md#breaks-and-long-sessions) says why.
- StudyGaze warns 30 minutes before the drive is full.
- Raise the IDE's memory before sessions longer than about 3 hours.
