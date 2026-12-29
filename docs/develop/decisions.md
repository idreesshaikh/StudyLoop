# Design decisions

StudyGaze is one tool of a small framework for studies of people working at a computer. This page gives the design
choices behind the framework, the evidence for each, and what is not built yet. Any of these choices can be revisited
when better evidence appears.

## In short

- **One recorder per place.** StudyCode records VS Code, CodeGRITS records JetBrains IDEs, StudyBrowser records Chrome,
  StudyAgent and StudyTrace's importers record coding agents, and StudyTrace records gaze and the screen. Each one
  works alone and writes its own files.
- **The tools connect through one data contract, not through code** (Decision 6), and a study combines the ones it
  needs (Decision 15).
- **StudyLoop designs the study and assigns participants.** StudyGaze runs every session that records gaze or the
  screen, and every session outside VS Code. StudyCode alone can run a session in VS Code.
- **No tool has a study built in.** Hints, tutoring styles and seeded bugs belong in the study's protocol.
- **Scope:** one person at a time at one screen, under any number of conditions: looking at pictures, reading, browsing,
  writing code, with or without AI. Team
  studies, large field surveys and repository mining are out of scope. The main study of this problem concludes that no
  platform should be expected to support every experiment [1], so the framework does not claim to be universal.
- **Why a researcher would use it:** one protocol says who does what and what is recorded, and everything lands on
  one timeline with a list of what is missing. It targets mistakes researchers report making by hand: the wrong
  group, missed consent, a forgotten recording [1].

## Decision 1: StudyCode is the only VS Code recorder

StudyCode (`extension/`) records edits, the cursor, focus and idle time in VS Code. It never
stores source text, and it records file paths relative to the workspace, so the user name never reaches the data.

- **Alone** it shows its own consent text and closing survey and writes its own data folder.
- **Paired with StudyLoop** it streams events to the study server, and the server keeps the data.
- **Following StudyGaze**, it watches the recording's `session.json`. StudyGaze opens VS Code at the start of a
  recording, and StudyCode asks there before it follows; **StudyCode: Follow a StudyGaze or StudyTrace Recording** does it by hand.
  It writes `vscode/events.jsonl` and a `recorder.json` into that session, with file names replaced by `doc-1`,
  `doc-2` and so on, and stops when the recording stops. StudyTrace reads that folder onto the timeline.
- **What it can't do that CodeGRITS does:** log every IDE action, tie gaze to a word, or see results in VS Code's
  Testing panel. VS Code gives extensions no public way to do these. A study that needs gaze on words should use a
  JetBrains IDE with CodeGRITS.
- **Prior tools.** Tako [2] and Flight Recorder [3] also record VS Code. StudyCode's difference is the study protocol,
  and that it stores no source text.

## Decision 2: coding agents are recorded from two sources

| Source | Tool | What only it gives |
| --- | --- | --- |
| Transcripts: the agent's own conversation log | `studytrace agent-transcripts` | the true send time of a prompt typed while a command runs; interrupts |
| Telemetry: the agent's OpenTelemetry export | StudyAgent | who allowed each tool call; tokens, cost and latency per request |

We did not use a terminal recorder. It would replay the screen rather than give prompts and tool calls as data, and
StudyTrace already films the screen.

- **Why two sources.** We ran four scripted Claude Code sessions, each with 5 prompts, 7 tool calls, 1 failure
  and 1 interrupt. The transcript held the send time of a prompt sent mid-command to within 1 ms. Telemetry sends
  nothing for an interrupt during a tool run; the transcript marks it. Anthropic and OpenAI also warn that their log
  formats change.
- **Why not hooks.** They are commands the agent runs at each prompt and tool call. They caught every event, but stamped
  the prompt sent mid-command 9.2 s late, and each researcher has to install them. Nothing used StudyTrace's command
  for them, so it is gone. A tool of one's own writes a recorder folder (Decision 6).
- **Supported means tested.** An agent counts as supported in a place (terminal, VS Code, JetBrains) only after it
  passes the same scripted test there. StudyAgent has been checked end to end with Claude Code, Codex and GitHub
  Copilot CLI, and with Gemini CLI from its source.
- **Not supported yet:**
  - Cline: its telemetry can only be switched on from its enterprise dashboard, and it hashes paths and commands.
  - Codex command failures: these are not read from transcripts.
- **Privacy.** The policies are metadata-only, redacted and full. Known key formats are masked under every policy;
  passwords can still remain under "full", so the consent text must say so. StudyAgent drops the e-mail address,
  account, repository and computer names these agents attach. Reasoning is never exported. "No log found" is a
  warning, never "no agent was used".

## Decision 3: StudyLoop grows by kinds of design, not by studies

StudyLoop already runs many studies side by side, including two-condition studies without AI. What limits it is the
kind of design it can state, in the protocol, in the study builder and in the analysis.

We wrote the outline of eight published studies [5–12] (conditions, tasks and recorders) as StudyLoop protocols. The
outline leaves out each study's treatment. All eight were refused, because none of them uses StudyCode, the agent
recorder or the test runner. Three also need more tasks per person than StudyLoop gives. One is an observation study
with no conditions. The two with several factors can be written as a list of combined conditions. Factorial designs
are a minority: 23 of 94 code-comprehension experiments [4].

**What StudyLoop analyses today.** One condition (described, not tested), 2 to 12 conditions compared in pairs, and two
factors with two levels each, of which the second can be groups of people (Decision 17). Everything else is exported for R or Python, with order, task, levels and
completion as columns. The paired test reports a difference adjusted for task order.

**Protocol version 7.** Versions 1–6 stay valid and keep their schedules. New studies use version 7. Built so far:

- **Balanced order.** Each condition takes each position equally often and follows every other equally often. Tasks
  are balanced separately, so a task is not tied to a position or a condition. StudyGaze computes the same schedule.
- **Several tasks per condition**, or some of the tasks per person in a between-subjects study.
- **No instrument is required**, so a protocol can state a study recorded only with gaze or the browser. In
  the study builder, StudyCode is one of the things a study records, beside StudyGaze's recorders, and can be left
  out. It stays ticked while a chosen measure, or a check on the AI rules, needs it. Leaving it out also leaves out
  the task tests. **Run** then lists participants and their conditions and asks nobody to
  install anything.
- **Pilots.** Researchers can't tell in advance how a design will work and pilot it to find out [1], so pilots are
  their own participants: P901 to P999. The study itself starts at P01 with the first place in the balanced order,
  however many people tried it out. StudyLoop leaves pilot sessions out of the analysis, and StudyGaze selects
  **Pilot** for these IDs.
- **Replacements.** In interviews with ten researchers, six had trouble with counterbalancing, and one found the error
  only after running the study [17]. When someone drops out, **Replace participant…** gives a new participant the same
  conditions and tasks in the same order. The new ID is the next free number with the same place in the balanced
  order, so StudyGaze works out the same schedule from it without being told.
- **Study file.** Researchers report that no study can be taken "off the shelf" and adapted [1]. A study's design
  exports as one file, and a new study can start from it. The researchers' names and the ethics approval stay behind,
  because they belong to the first study.
- **Observation studies.** **No comparison** in the study builder is a study with one condition, so every tool that
  reads conditions keeps working. The report runs no test. It gives the median over participants with a
  distribution-free 95% interval, or the pass rate with its exact 95% interval, and the Plan tab shows how wide that
  interval is for the planned number of participants.
- **Questionnaires without StudyCode.** StudyGaze asks them on the study Mac: before the calibration, and after the
  recording and the tracker's validation. It covers its window, so the participant doesn't see the condition. A
  participant can skip a questionnaire, and that is recorded. The answers stay in the session folder and reach
  StudyLoop with the session's export, so nothing has to be online. When a study uses StudyCode, StudyCode asks them,
  so nobody is asked twice.
- **Recorders.** The protocol names what StudyGaze must record: eye tracking, screen video, the browser, a JetBrains
  IDE or a connected recorder. The consent text describes each, and StudyGaze switches them on at import and says
  which are off.
- **Gaze measures.** A study can name fixation duration, the share of fixations on code and the share of suggestions
  looked at as outcomes. Choosing one adds the recorders it needs. StudyGaze exports a whole study to one file,
  StudyLoop imports it into the study, checks it, and compares the conditions.

**Why these three gaze measures.** What a fixation means depends on the task [13], so StudyLoop describes fixation
duration as a duration and never as workload. Raw fixation counts are left out: they grow with time on task, and in a
study with 60 participants neither they nor mean fixation duration differed significantly between AI-assisted and
unassisted work [14]. Shares don't grow with session length. The tool and thresholds that find fixations can change a study's conclusions [15], so
the report names the classifier (I2MC) and shows data loss and accuracy for each condition beside the result.
Suggestions looked at is there because developers may not look at every suggestion they are shown [16].

An imported session never moves a participant on to their next condition, because StudyCode may have recorded the same
work. The participant flow then counts the two recordings as one session.

The researcher's own assignment table does the rest. Some researchers already write theirs in Excel or Python [18].
Importing it covers random order, blocks and designs with several factors, without a setting for each. StudyGaze's
**Setup** reads one (Decision 12); a StudyLoop protocol doesn't hold one yet.

Left to the researcher, on purpose:

- **Factor levels, and descriptions of what is withheld or said in the debrief.** They belong in the analysis script
  and the ethics application, and no tool here would act on them.
- **Surveys sent to people at home.** Survey tools such as Qualtrics and LimeSurvey do this well. Questionnaires in the lab are
  asked by StudyGaze (Decision 18).
- **Questions during a task.** They interrupt the work being measured. Participants in one study complained about a
  message that appeared whenever they pasted code [19].
- **Notes typed into StudyGaze while recording.** The researcher and the participant share one Mac, so typing would
  take the keyboard away from the participant's editor. The guide asks for the clock time on paper instead.
- **Automatic exclusion.** The tools show data loss, accuracy and possible AI use. The researcher decides.

The design is complete when all eight studies can be run with their real treatments without editing YAML, using an
imported table where the built-in balance doesn't fit. Timed stages inside one task are run by the researcher.

## Decision 4: one name per tool

Each tool that can be installed alone gets one name: `Study` plus what it does. Its files, settings and data use the
same name. StudyCode's had another one until StudyLoop 1.2; `protocol/names.py` reads it, so older studies still open.

| Tool | What it does | Stored identifiers that keep an older name |
| --- | --- | --- |
| StudyLoop | designs and conducts studies; web app, server and analysis | |
| StudyCode | VS Code recorder | |
| StudyBrowser | Chrome recorder for AI chats and web pages | settings file `browser-capture.json` |
| StudyAgent | coding-agent telemetry recorder | output folder `studyagent-live/` |
| StudyTrace | gaze and screen recorder | `study_rig` in the metadata of early recordings |
| StudyGaze | the session app | session file `studygaze-study.json` |
| CodeGRITS | JetBrains recorder, third party, unchanged | |
| Kev | the model behind StudyLoop's measure mapping | `kev-measuremap` |

## Decision 5: one visual identity

Every tool's mark is a dark rounded tile with a white line glyph and one accent element in the tool's colour. The tile
is shaped like a macOS icon. The accents are Apple's dark-mode system colours: StudyLoop blue, StudyGaze mint,
StudyTrace orange, StudyCode purple, StudyBrowser red and StudyAgent green. Against the tile's lightest shade, each
accent has a contrast of at least 3.7:1, above the 3:1 that WCAG 2.2 requires for graphics. One script in StudyLoop's
`brand/` folder writes every mark, and its README gives the rules for a new tool's mark.

StudyLoop and StudyGaze show a study the same way: its sessions in a list on the left, the chosen one on the right. Both
compute the sessions from the protocol, and StudyGaze's schedule is tested against StudyLoop's own. Researchers report
counterbalancing as a common source of error, found late [17], so neither tool leaves the order to a person: StudyLoop
gives each participant theirs, and StudyGaze fills in the participant, session, task and condition of the next session.
Conditions are named only in a study that compares them.

One level down, a session is a strip under its video: the app in front, the gaze seen, typing and AI use on one
clock. A summary figure hides what a researcher needs to judge a recording. In the 45-minute demo session, 47.8% of the
gaze is lost, and the strip shows that it went in long blocks, not here and there. StudyTrace computes the strip
(`studytrace session-overview`) from files it only reads, as times and counts without any text.

The two share one set of colours and the system font; StudyGaze keeps the Mac's own control sizes. Every tool opens in its light appearance; StudyGaze (**View → Appearance**), StudyLoop's web app
(**Settings**) and its documentation offer Dark and Automatic as choices. StudyCode takes VS Code's own theme. StudyBrowser's options page and StudyCode's sidebar use the same labels and
sentence style. Every StudyGaze view was checked with axe-core in light and dark themes, in each recording state, and
had no violations.

## Decision 6: plugins are folders that follow one contract

Every tool works alone. A study that wants only gaze uses only StudyGaze.

A plugin is never code that another tool runs. It is a recorder that writes a folder in an agreed form, and each host
reads any folder in that form. StudyTrace's adapters are trusted code inside StudyTrace that read data; nothing in a
session folder is ever executed. Running other tools' code would make every host as unsafe as its least careful
plugin, and would tie their releases together.

**The contract has three parts.** The schemas live in StudyLoop's `protocol/` package, so any tool can depend on them
alone. StudyLoop serves them at `/schemas/event` and `/schemas/recorder`. StudyTrace and StudyGaze carry copies, check
them with small validators that pass the same 30 cases, and fail their tests when a copy drifts.

1. **Events.** Study Event v6: one JSON object per line, a timestamp with a time zone, and a `source` naming the
   recorder (`study-event.schema.json`).
2. **Folder or endpoint.** A recorder writes `<session>/<recorder>/events.jsonl` plus a `recorder.json`
   (`recorder.schema.json`). The manifest gives the recorder's name and version, its events files and readable files,
   what it captures, and its content policy.

   A recorder that can't write files, such as a browser extension, says `hello` with its manifest on StudyGaze's local
   socket (localhost, one token per session). StudyGaze then:
   - lists it among the extensions in **Settings** and in each study's **Setup**, with whether it keeps text;
   - records it only in studies that chose it;
   - fills in the session's identifiers and writes its folder;
   - holds it to its content policy, so a metadata-only recorder that sends text is refused.

   The built-in folders `browser`, `agent` and `vscode` are read by their own adapters.
3. **Start and stop.** A recorder either runs alone or follows a host by watching `session.json`. It records while
   that file exists with `startup_in_progress: false`, and stops when `end_flash_attempted` is true or the file is
   gone. StudyCode and StudyAgent (`studyagent record --follow`) both follow sessions this way. StudyTrace starts and
   stops CodeGRITS, which we don't change, and an adapter reads its output.

StudyTrace reads every folder with a valid manifest onto the timeline, lists each problem when the session stops,
exports the events to StudyLoop and names the recorder in the methods draft. The guide for recorder authors is
StudyLoop's documentation page **Reference → Add a recorder**.

| Recorder | Alone | In StudyGaze or StudyTrace | In StudyLoop |
| --- | --- | --- | --- |
| StudyTrace (gaze, screen) | command line | StudyGaze's engine | session folder exported |
| StudyGaze (sessions) | app, bundles StudyTrace | | sessions exported to one file and imported; schedule checked |
| StudyCode (VS Code) | own consent and data folder | follows `session.json` | streams to the study server |
| CodeGRITS (JetBrains) | its own plugin | started by StudyTrace, read by an adapter | through the session folder |
| StudyBrowser (Chrome) | not yet | through StudyGaze's local socket | through the session folder |
| StudyAgent (agents) | `studyagent record --out` | `studyagent record --follow` | through the session folder |

**Reusing existing tools.** Importing tools that already record extends coverage faster than writing new recorders.
StudyTrace imports [ActivityWatch](https://docs.activitywatch.net/en/latest/watchers.html). Its watchers cover the
front window, idle time, browser tabs and editors StudyGaze doesn't record, such as Vim, Neovim, Emacs, Zed and
Sublime Text. The import reads every bucket for the session window from ActivityWatch's local REST API and writes an
`activitywatch/` folder under the contract.

Lab Streaming Layer is not imported. Its timestamps come from a monotonic clock that "has no relation to the time of
day", and the XDF file header holds no wall-clock start
([LSL time synchronization](https://labstreaminglayer.readthedocs.io/info/time_synchronization.html),
[XDF specification](https://github.com/sccn/xdf/wiki/Specifications)). Joining it to a session would need a recorder
that logs clock pairs during the session.

## Decision 7: a study holds its participants

A participant or a session is only ever seen inside its study. StudyLoop opens on the list of studies; StudyGaze, which
runs one at a time, opens the last one, and its name is the menu that changes it. Every study has a
P01, so sessions of two studies in one place would share IDs, and StudyGaze would count one study's sessions as steps
of the other.

- **In StudyGaze a study is a folder** with a folder per participant, and optionally `study.json` with its name and
  protocol. The folder is the study: it can be copied, archived or opened on another Mac, and StudyTrace's commands
  take it as `--root`. Opening a study writes nothing into it. **Remove Study from List…** never deletes files, and one
  session goes to the Trash, where it can be put back.
- **The Mac's own setup is not part of any study.** The tracker's folder, screen access and StudyBrowser are set once,
  in the Settings window.
- **Conditions appear only when a study compares some.** A study with one condition never shows it as a choice.
- **A new session records what the study's Setup says** (Decision 15). Researchers ask to reuse configurations
  and report forgotten recordings [1]; repeating the choices per session would invite both.
- **The list keeps the study and its sessions apart.** Setup and Pictures are pages about the study and stand under its name. The
  sessions have a heading of their own, with the button that adds one and the field that searches them.
- **Simulated gaze has a study of its own.** The simulator refuses a folder that holds a real session, and simulated
  sessions never count in a study's numbers. A rehearsal can't be mistaken for data.
- **Pilots stay in the study**, marked before recording and counted apart. A checklist drawn from
  many eye-tracking studies has the analysis scripts run on the pilot's data too [20], so a pilot exports like any
  other session.
- **A session is left out where it is looked at.** StudyGaze asks whether it is in the analysis and why not, with the
  reasons studies report: gaze lost, a poor calibration, a technical problem, a task not finished [21, 38]. Without this,
  the only way was to delete it. Every table leaves it out and says why, because readers need the count and the reasons.
- **A dropout's order goes to someone new.** An exclusion leaves one of the balanced orders with a person fewer.
  **New Session** suggests the number that has the missing order before a new round of orders begins, by the
  rule of StudyLoop's **Replace participant…**: the number alone decides the order, so nothing else has to be stored.
- **One decision per session in StudyLoop**: undecided, include, exclude or pilot, with a reason. StudyGaze's reason
  arrives with the import; what the researcher saves in StudyLoop stays. A study of AI code
  assistants excluded 5 of its 49 participants for not following the guidelines, with suspected AI use in the task
  without AI as its example [21]. In a trial of AI tools the condition was missed in both directions: AI used where it
  was not allowed, and not used where it was [22]. The tools show the
  evidence for both, and the researcher decides.

## Decision 8: one app to install, and eye tracking is added to it

Software that has to be put together before it runs is often never run: of 98 published tools for biology, 28% could not
be installed, and papers whose software was easy to install were cited more [23]. StudyGaze therefore carries its recorder and the recorder's own Python. Someone who conducts a study
opens a disk image and records, without a terminal.

- **Eye tracking is the one part that is added**, with one button in Settings. It is most of what the
  recorder installs, a study without gaze never needs it, and it contains Tobii's software, which Tobii licenses for
  research use and we don't pass on. TittaPy, which records the gaze, carries Tobii's library too.
- **The exact versions are fixed at the build**, with their hashes, so two Macs with the same StudyGaze record with the
  same software. A new version asks for the part again when its packages changed.
- **StudyTrace stays a command of its own** for people who prefer the terminal or script their studies. It is the same
  recorder: `uv tool install`, with or without the eye-tracking part.
- **The other recorders are switches, not products to choose** (Decision 15).

## Decision 9: the gaze video shows its own error

The replay draws the gaze as a small dot in a ring, and the ring is as large as the error measured around that time. A dot
alone reads as exact. In P44 the ring covers two lines of terminal text. Gaze error
changes which area of interest a sample falls in, most where areas lie close together [24], and drawing the possible
positions as a circle has been used for the same purpose [25].

- **Measured, never set,** so two researchers see the same ring for the same session. It is the average error at the
  targets, not a limit: single samples can be further off.
- **As it was at that time.** The error is measured after the calibration, at each accuracy check and at the end, and taken to
  change evenly in between. Showing the largest one throughout made the ring bigger than the gaze deserved for most of a session.
- **Of the gaze that is drawn,** the mean of both eyes. Their errors partly cancel out: in P44, 0.43° at the start for both
  together against 0.56° for the mean of the two.
- **Not from the pupil's size.** The pupil follows light and effort and says nothing about how sure the gaze is. When it changes, a
  Tobii's gaze shifts, which **Needs attention** and the checks warn about.

## Decision 10: one Mac app, StudyGaze, and planning only where it changes a recording

*Decision 26 replaces the part about one app.*

StudyLoop is the framework and its website. StudyGaze is the one app to install. There is no separate design app.

- **People expect one program.** Tobii Pro Lab has Design, Record and Analyze in one application, and iMotions has study
  design, recording and analysis in one platform [26, 27]. Both name only Windows 11. The Pro Spark works with macOS
  too [28], so a lab with a Mac has the tracker's hardware and none of these programs.
- **What fails is the running of a study, not advice about it.** Researchers put errors down to manual work: the wrong
  group, a forgotten recording, data thrown away [1]. A chatbot can suggest a design but can't prevent these. So
  StudyGaze takes the decisions that change a recording (conditions, order, tasks, questionnaires, recorders), and
  advice and literature stay with StudyLoop's website or whatever chatbot a researcher already uses.
- **Few things on screen.** In an experiment with 3 versions of a product, 66% chose the one with the most features, and
  after using it 56% preferred a simpler one [29]. A part a study doesn't use isn't shown.
- **The name stays.** Of 69 scientists and engineers, 93% of those who develop software and 77% of the others find
  programs with a web search, and 80% and 92% ask colleagues [30]. A search for StudyLoop also finds a student app and an
  AI study helper; one for StudyGaze or StudyTrace found no other software (December 2026). Both are free on PyPI, Homebrew and npm. The same survey
  puts features (96%), file formats (93%), price (91%) and operating system (88%) first, so the work goes there.
- **Names say which part.** StudyLoop is the framework, and its web app is StudyLoop Web. Because the name also belongs
  to study aids for students, "research" is the first word of the line under it.

## Decision 11: areas are drawn on the recording, and say how sure they are

Areas of interest are among the measures eye-tracking studies report most, and any lab with a tracker expects them. In
StudyGaze a researcher drags a rectangle on the video, types a name and sees the time looked at.

- **On the recording, not on a stimulus.** Participants who use real programs give no picture to draw on before the
  session. An area therefore counts only while its app is looked at, and can start and end at a time. The study's own
  pictures are different (Decision 13).
- **Every time comes with a range.** Fixations near a border can belong to either side, and the size chosen for the
  areas can change a study's result [31]. The range is the same area made smaller and larger by the error at that
  time, the ring of Decision 9.
- **Drawn once, copied to the others.** Drawing by hand is slow [32], more so when it is done again for every
  participant. **Copy to 14 Others** gives them to every session of the same task and condition; not across conditions, because
  one condition often shows what the other lacks. They are copied, not shared, so that moving one for a participant whose window
  stood elsewhere never changes another participant's numbers. A copy knows where it came from until someone changes it, so a
  correction reaches the untouched copies and no others.
- **One table for the study**, a row per session and area with its condition and task, because that is what R and SPSS read.
- **Not a heatmap of the session.** Heatmaps are easy to make and often misused [33], and one of a screen that scrolls
  and changes apps adds up things that were never there together. Inside one area, and only for the app in the picture,
  a map does show where the eyes were. It darkens what was not looked at instead of colouring what was [34], because
  colour covers the very words the participant read.

## Decision 12: a study is set up where it is recorded

StudyGaze's **Setup** page states what a study compares, its tasks and its questionnaires, and the app then gives each
participant their condition and task. A lab needs no website for that.

- **The researcher types names, and the app assigns.** Putting a participant in the wrong group is one of the errors
  researchers report from their own labs [1]. The next participant, their task and their condition are filled in, and a different choice is
  shown but not refused.
- **The same rules as StudyLoop.** Both use the same plan format and the same function for the order, so a study that begins in
  StudyGaze isn't a second kind of study. The app that records gives out the conditions. StudyGaze draws
  a between-subjects condition in blocks from a fixed seed, so the schedule can be computed again from the study's file.
  When StudyCode records too, participants join with a link, and StudyLoop draws their condition as it makes the link. Its study
  file then carries the conditions, so nobody looks them up or types them.
- **Nobody is added twice.** Without links, StudyLoop learns of a participant, and of the condition or group they had, from the
  first import. Before, someone who had recorded eight people in StudyGaze had to add the same eight in StudyLoop, and
  in a between-subjects study each new batch meant adding them first, then exporting and importing the study file again. The cost:
  a fixed block lets a researcher who watches the schedule know the next condition, which StudyLoop's own draw for links
  avoids. StudyLoop's design card says so.
- **Existing groups are never drawn.** Novices and experts come as what they are. With the plain between-subjects design the
  app would propose a group, and the methods draft would claim that people were assigned to it at random. So this design
  asks for the group, and the draft asks how the groups were told apart. StudyLoop has the same design: whoever makes the
  links chooses the group, and its design card and preregistration draft never speak of an experiment with random assignment.
- **Two text boxes instead of a builder.** Names come from a document or a table, so they are typed or pasted one per
  line. What was understood shows at once in the schedule below.
- **The researcher's own schedule instead of more settings.** **Order → From a Table…** reads a CSV with a row for each
  session. Its conditions and tasks replace the typed ones, so the two can't disagree, and a row that can't be read is
  named instead of skipped. A session keeps only its own participant's rows.
- **The planned number stands beside the progress.** Deciding when to stop before the first participant is the first rule against false
  findings [39], and a StudyLoop protocol already states the number. The schedule lists everyone planned, with how many of their
  sessions are recorded. Sessions left out of the analysis don't count, so someone who has to be replaced stands out.
- **Recorded sessions are protected.** Each keeps the setup it was recorded with. The page locks after the first
  participant, and the methods draft says when the setup changed.
- **Only questionnaires with a clear licence.** The Raw NASA-TLX and the System Usability Scale are free to use.
  Other published ones come with a StudyLoop protocol.
- **A researcher's own questionnaires** are made in the app (Decision 18).
- **Questionnaires look as they were published.** The NASA-TLX has 21 steps, and fewer would no longer be the NASA-TLX.
  Its printed form is one line with 21 marks and no numbers [35], so the app draws that, not 21 keys. No marker stands
  on the line before the answer.
- **One export for the statistics.** Tables with a meaning for every column, and the methods draft, in one folder. The
  separate exports for areas and for the draft are gone.

## Decision 13: StudyGaze shows pictures, and an experiment writes down what it showed

Many eye-tracking studies show one picture after another, each participant in a different order. StudyGaze first left that
to PsychoPy, OpenSesame and jsPsych. But it is meant to replace commercial software for a department, and Tobii Pro Lab
shows pictures, videos, web pages and text, randomises them and sets how long each stays [37]. Without that, the simplest
study needs a second program and a script. So the app shows pictures, and nothing else:

- **A folder of pictures is the experiment.** One time for each, or the space bar; one order for everyone, or one drawn
  for each session. A slide exported as a picture covers text, instructions and two things side by side, so there is
  no editor. Nor is there a new step for the researcher: the pictures follow **Start Recording**.
- **The study keeps them.** They are copied into its folder, a new folder for each choice, so what a recorded participant
  saw stays, and a study can be moved to another Mac.
- **The calibration's grey and a cross for a second** stand before each picture. The pupil follows brightness, and the
  first fixation otherwise starts wherever the last picture left the eyes.
- **Its times are good enough for fixations, not for reaction times.** They were compared with the screen video of real
  recordings (12-26). After a start of the app, three of six pictures were drawn 140 to 160 ms late, the first of their
  kind for the graphics card. Chromium says so itself, so its time is noted whenever it is more than a frame later than
  planned, and the time for each picture counts from there. The other 40 changes, 12-megapixel photographs among them, were
  within a video frame. Nobody has measured it on the glass with a photodiode yet.
- **Areas are drawn once on the picture, not on each recording.** Every session notes where each picture stood on its
  screen, so one rectangle counts for all participants, on any display, also for those recorded later. Copying areas from
  session to session, as Decision 11 does, would be the most repeated work in such a study, and slow [32].
- **One map for everyone, and it says of how many.** A picture that stays the same for all is what a heatmap is for,
  unlike a screen that changes (Decision 11). Each session weighs the same, so that whoever looked longest doesn't decide
  the map. It is spread by the measured error, not by a setting that makes it look smoother. The number of sessions
  stands beside it and in the saved file's name.
- **The table beside the map gives the numbers**, because a map alone is easily misread [33]: how many looked, how long, how
  soon. The map is hidden while areas are drawn: an area drawn around where the eyes were would prove itself.
- **A folder's name says whom its pictures are for.** Most comparisons show each condition something else, such as one text
  in two fonts, with every participant reading each text once. A picture in folders is shown when each of them is named
  after the session's condition or task, so the schedule that sets those also picks the pictures. Setup names a
  folder that matches nothing, since a typing error would show nobody anything.
- **A picture can be rated as soon as it has gone.** Someone new to the app planned a study of adverts and could only ask
  “I would buy this product” once, after all of them. A recent study of adverts with a Tobii tracker shows what is usual:
  a cross for a second, the advert, then statements rated from 1 to 7 [41]. So a questionnaire with ratings can come
  after each picture. They are answered with the number keys, or yes and no with the arrow that points to each, so that no
  pointer has to appear. In the tables of sessions, and in StudyLoop, a session counts with the mean over its pictures, so that it
  counts once however many it showed.
- **A study from StudyLoop shows pictures too.** Someone new to both tools planned a study in StudyLoop and found no way
  to give it pictures in StudyGaze. StudyLoop's plan says that a questionnaire follows each picture, since that belongs to
  the design and its preregistration. The pictures are files on the lab's Mac, so they are chosen in StudyGaze, and a
  newer plan from StudyLoop leaves them as they are.
- **What a researcher needs beyond this** is an experiment, and there are good free tools for those: videos, sounds,
  timed answers. A researcher keeps the one they know, and it writes a table.

What was missing for those is which picture was on the screen when. Tobii Pro Lab calls such stretches Times of Interest
[36], and without them an area drawn on one participant's third picture says nothing about another's.

- **A table, not a connection.** The gaze, the video and a script on the same Mac share one clock, so a row with
  `time.time()` and a name is enough. Nothing has to be connected before a participant sits down, nothing can drop out
  during the session, and a forgotten import can be done later. Lab Streaming Layer would need a recorder (Decision 6).
- **The time finds the session.** One file can hold every participant, and nobody types an ID a second time, which is
  the manual work errors come from [1]. Times outside every session are counted, not guessed.
- **An area belongs to a trial by its name.** It then counts whenever that trial was shown, so areas drawn once can be
  copied to a participant who saw another order.
- **A row per trial**, with its place in the order and its share of gaze lost, because trials are left out by those.

## Decision 14: StudyLoop says what the tests found, when it is asked

A study's answer stood only in a report inside the replication kit. An agent playing a researcher who had never seen
StudyLoop planned, recorded and imported a whole study and then found no answer on the Data page.

- **The result stands beside the question it answers**, with the planned test: which condition is higher, the p-value, the
  effect size, how many people were in the test and why anyone is missing. The report has the same rows in `results.csv`.
- **Nobody sees it by accident.** Looking at a result and then deciding whether to go on makes false findings more
  likely [39], so the page shows none until **Show results** is pressed, and says how many planned sessions are in.
- **Exact p-values for small samples, with ties too.** Questionnaire scores tie often, and studies here have few
  people. With six people who all changed by the same amount, the approximation gave 0.014; the exact value is 0.031.

## Decision 15: a study combines what it needs

Eye-tracking labs, usability labs and studies of programmers want different things recorded. An app that offers all of
it to everyone reads as an app for somebody else, and one app for each kind of study would have to be built and kept up
several times.

- **StudyGaze itself does what most studies need:** the screen, the gaze, pictures and questionnaires. What happens inside
  another program is an extension: the browser, a JetBrains IDE, VS Code, coding agents, or a recorder that someone else wrote.
- **Two choices, each made once.** **Settings** says which extensions this Mac has, and each study's **Setup** picks from
  those. A lab that shows pictures never sees a row about code. Nobody assembles an app: a study is the combination,
  and its `study.json` states it.
- **What is recorded belongs to the study, not to the last session.** Participants consent to it, and sessions recorded
  differently can't be compared. A forgotten recording is also one of the mistakes researchers report [1].
- **So do the websites.** None is listed until the researcher names it. Two AI chats used to be there from the start, which
  made every browser study look like a study of AI.
- **The app has no opinion about the topic.** It shows AI use on the timeline if it was recorded, as it shows typing, and doesn't
  comment on it. It speaks up only when data was lost or damaged, because that has to be known before the analysis.
- **A new recorder needs no change here.** It describes itself in its manifest and is listed while it is connected (Decision 6).
  The four that StudyGaze knows by name are the ones it starts, checks or reads with an adapter.
- **StudyLoop starts from a general study too.** Its first template, **Two designs compared**, has two versions of anything, two
  matched tasks, time, gaze and a usability questionnaire, and assumes neither code nor AI. A template is a data file, so a lab
  adds its own kind of study without writing code. It takes time and opinion together, because a review of 180 studies names
  comparing objective with subjective measures as a challenge for usability research [42].
- **StudyLoop refuses no topic.** A list of words used to turn away studies of exams, patients or social media. Now its chat takes any
  study in which one person at a time works at a computer, and says what it can't do for the rest.
- **The measures decide the recorder.** A study starts with the screen, recorded by StudyGaze. StudyCode joins when a chosen
  measure can only come from VS Code, so a study of two websites never asks its participants to install a programming tool.
- **Each measure answers one research question.** With two or more questions, the form asks which, and the analysis plan, the
  results and the report follow. Before, every measure went to the first question, and the others were never analysed. The
  goal–question–metric approach also ties the data to a question, but lets one measure serve several [43]. Our form asks for one,
  so that no difference is tested twice; a protocol file can leave the question out, and the measure then counts for all.
- **A document leaves out what the study doesn't have.** The design card and the report speak of AI only if the protocol has
  rules for it or a session recorded it.

## Decision 16: what only the researcher can see is typed beside the video

Errors, a grade or whether a task was finished are among the most common outcomes, and no recorder can count them. They used to
go into a spreadsheet, which then had to be matched with the tables by hand, where errors come from [1].

- **A result is a name.** A question mark at its end makes it yes or no, and everything else is a number. There is no type to
  choose. The highest number is read from the name too: someone new to the tools wrote “Questions answered correctly (out of
  6)” and could then enter 12. StudyLoop can also plan a range. The box says it and refuses anything outside.
- **They may be thought of late.** Videos are coded after the last participant, so the study's setup of today says which
  results there are, not the one a session was recorded with. Adding one leaves those already entered as they are.
- **Nothing is overwritten.** Each entry adds a line with all the session's results to its answers, and the last line counts. A
  correction can be seen, in StudyLoop as well, which keeps every imported event as it came.
- **Each counts by itself**, unlike the items of a questionnaire: an error count is worth having before the grade is there.
- **The methods draft asks how it was judged, by whom, and whether they knew the condition.** In 21 clinical trials with both kinds of
  judges, those who knew the treatment overstated the odds ratio by 36% on average [44].

## Decision 17: a study says which answers count before it has any

Every further test is another chance of a false finding. In a survey of 119 player-experience papers, 81.5% didn't correct
several tests of one hypothesis, and in 51.3% the role of extra measures was unclear [45].

- **One main measure.** The conclusion rests on it, and the others add detail. StudyLoop suggests the result that the
  question names, and Plan, Data, the design card and the preregistration draft say which one it is.
- **Two factors are three questions:** each factor by itself, and whether one depends on the other. Without a correction the
  chance of a false finding is 14%, not 5% [46]. So a study names the one its conclusion rests on: that one is tested by
  itself, and the other two are corrected for each other. Where groups are compared before and after something, it is whether
  one group changes more. Without a choice StudyLoop corrects for all three and plans enough people for that.
- **Each answer is the plain test for two conditions**, on two numbers per person. A researcher can check it by hand, and no
  model has to be explained.
- **The second factor can be groups of people**, such as novices and experts, or people with and without a training. Whether
  the difference depends on the group is then the test for two groups, on each person's difference. Plan asks which question
  the number of people is for, because this one takes about four times as many.
- **Two levels each.** More levels, or a third factor, make more questions than most studies have people for.

## Decision 18: a study asks its own questions, in the participants' languages

This replaces the box for statements on one shared scale. We had left everything beyond that to survey tools. But a lab study commonly asks
about experience once, tests what people remember, and rates a tool afterwards, and one that runs in two countries does all of it twice. In a
survey tool that is one more window for the participant, one more ID to type, and tables to join by hand, where errors come from [1].

- **One editor, in both programs.** It shows the questionnaire as participants will see it, with the settings of the chosen part beside
  it. The page in the editor, **Try It** and the real one are the same code, so what a researcher tries is what people get.
- **Few kinds of question that combine:** rating, yes or no, one or several answers, number, text. Statements, conditions for showing, right
  answers and attention checks are settings of these. Rankings, uploads and dates stay out until a study needs them.
- **A translation belongs to the same questionnaire.** The answers of two labs stand in one column under the same name, and the
  language stands beside them. The fingerprint of a questionnaire leaves translations out, so adding a language changes nothing that was
  recorded. Whether a scale measures the same in both languages is for the researcher to check, and the guide says so.
- **Scores are typed as papers print them,** such as “Trust: 1, 2, 3R”. A score with a missing answer is missing, never filled in.
- **LimeSurvey files are read,** since labs have their surveys there already. What has no place here is named when the file is opened, not
  dropped in silence.
- **Nothing is chosen for the analysis by itself.** Every answer is recorded, and only what the researcher ticks as a measure is tested,
  because every further test is another chance of a false finding (Decision 17).
- **Relating is a design.** Asking how experience goes with errors compares nothing. The **Correlational** design relates each other measure to the
  main one over people, and Plan says how strong a relation the planned number can show.
- **Two labs share one study file.** The protocol names the places, and each gets a range of participant numbers with its own
  share of the orders, so nobody has to agree on who is P51. StudyGaze asks where a session is and goes on in that place's range,
  and StudyLoop imports both exports, compares the places on request and refuses a number that two people were given. Nothing has
  to be online.
- **A questionnaire can come in the middle of a session,** at its minute or when the researcher opens it. StudyGaze steps in front of
  the participant's work and away again, and the recording goes on. It isn't taken out of the time on task: the answers say when they
  were given and how long they took, and what to do with that depends on the study.

## Decision 19: someone who withdraws can be deleted

Leaving a session out of the analysis isn't what a consent form promises. An exclusion keeps the answers and says why they
don't count, because readers need the count and the reasons. A deletion takes everything away.

- **StudyLoop deletes a person, not a session:** answers, events, measured values and what the researcher wrote about them, in
  one step that can't be undone. Only that they took part stays, so that the participant flow adds up.
- **A deletion holds.** What arrives late is thrown away, and an import of an older export leaves them out. Their ID can be
  free again in StudyGaze, so a session recorded after the deletion counts as someone new.
- **Each tool deletes its own.** StudyLoop can't reach recordings, downloads or backups, and says so before it deletes.

## Decision 20: a web page says itself what its parts are

Which parts of a guide do people see, and which do they miss? On a page that scrolls, hand-drawn areas can't answer that:
they would have to be drawn again wherever the page stood, for every participant, and drawing by hand takes long [47].

- **The browser knows where everything is.** StudyBrowser reports each heading, paragraph, list item, table row, code block
  and picture of the study's own websites, and its place whenever the page scrolls or changes. Mapping gaze to a page's elements as
  it is read isn't new [47]. New here is that nobody has to do anything for it, and that the same study also has its screen,
  code and AI chats on the same clock.
- **Missed has two meanings, and the tables tell them apart:** the part was in view and nobody looked, or nobody scrolled there.
- **Every time has the same range as a drawn area** (Decision 11). A line of text is smaller than the error of most trackers,
  so a part is never less than a paragraph, and a heading in **Pages** counts its whole section.
- **StudyLoop gets one number per session,** the share of the parts looked at and the minutes, to compare or to relate to people's
  traits. Which parts those were stays in StudyGaze and its tables, since a page has too many for a hypothesis each.
- **Looked at isn't read.** One fixation is enough for it. The number of words is in the table for whoever wants a stricter rule.

## Decision 21: where people look can be the question, not only a finding

“Do experts look longer at the warning?” is what many studies with pictures ask. StudyLoop could plan errors, ratings and
minutes for it, but not the looking itself, so the main measure was missing from the plan, the preregistration and the test.

- **An area is planned by its name.** One line in the protocol, such as “Main message”, makes it a measure like any other. It can be the
  one the conclusion rests on (Decision 17), and Plan says how many people it takes.
- **It is drawn where it is seen.** StudyGaze asks for the planned areas by name, on the study's pictures or a session's video.
  Nobody types a number, and none is stored: the export measures the areas as they are drawn then.
- **One number per session,** the share of the looking while the area was there, since pictures and sessions differ in length.
  Whether it was looked at at all is the other question people ask, and a question mark in the name asks it, as with results
  (Decision 16).
- **Not drawn is not zero.** A session without the area has no value, and both programs say which one it is.
- **The borders are the researcher's,** and they can change a result [31]. So the preregistration draft asks what each area holds
  and how much larger than its content it is drawn, and the range of Decision 11 stays beside every number.

## Decision 22: studies of people and AI come first

The framework began with studies of people who program with an AI, and the parts that record AI use come from there.
The rest stays general, because these studies differ in task, not in method: they compare conditions,
ask questionnaires and count results like any other.

- **They are not mostly about programming.** In StudyLoop's library, 2,637 of the 17,943 papers since 2023 mention ChatGPT or a
  similar AI in their abstract. Of these, 34% are about learning, 32% about looking for information, 24% about
  programming, 18% about design, 17% about decisions and 12% about writing. We sorted them by words in their abstracts, one paper
  can be in several groups, and nobody checked the sorting by hand. So the templates name no field.
- **Five questions, five templates:** whether an AI helps, whether people notice when it is wrong, which of two helps more,
  what people can do alone afterwards, and what they use it for.
- **AI use is a measure, not a remark.** Prompts and time can be planned, tested and preregistered. In an experiment about writing,
  81% of the people offered ChatGPT used it, and 10 to 20% of those who weren't did so too [48].
- **A broken rule is pointed out.** If the protocol says that people work without AI in a condition, a session there with a prompt says
  so in StudyGaze and in StudyLoop's Run. Nothing is left out by itself: the researcher decides, and the methods draft
  counts such sessions.
- **Right answers are counted apart** for cases in which the AI was right and in which it was wrong. Someone who always
  follows it has as many right answers as the AI, so one number can't show whether people judge [49].
- **The cases are a questionnaire,** not a new kind of thing. To see whether advice changed somebody's mind, people decide alone,
  see it, and decide again [49]. So a page can close the one before and keep it in view, and a text to read can stand in some
  conditions only. A question can't: groups who answer different questions have no scores to compare. The template brings two such
  cases to write and duplicate, or to fill from a table, since such studies need many: Schemmer et al. asked 16.
- **Cases come in a random order** for each participant. In an experiment, people who first saw an AI do well made more errors
  than those who first saw it fail [52]. The same order for everyone would build one of the two into the result. The order is
  drawn from the participant, the session and the questionnaire, so it is the same when it is opened again, and it is saved with the answers.
- **Prompts are sorted by people, in a table.** Studies of how people use an AI put each prompt with its answer into kinds and
  count them [51]. StudyGaze writes that table and reads it back, adding up the prompts of a kind by session, so a kind of prompt is a
  result like any other. No model sorts them, since nobody has checked one on a study's own kinds. The words are in this one
  file only, which somebody has to ask for, and never in the study's other exports.
- **A study's own prototype counts like ChatGPT.** Of 2,002 abstracts since 2023 in StudyLoop's library that mention such an AI and
  people taking part, 61% say that the authors made something, by the words in them. Its chat is read if each message says who
  wrote it, in one attribute, and without any change if it was made with Streamlit or Gradio; we ran a chat in each to see that.
  The rest of the page stays measured, because in many prototypes the AI is beside the work.
- **Trust is asked with three published questions** [50]. They were tested against what people intend, not what they do, so the guide
  asks for a result beside them.

## Decision 23: other people's tools are connected, and ours stay small

- **What sets the framework apart.** The hosted tools give participants an AI made for the experiment [53]. The loggers record one
  real program, such as Copilot [54] or web searches [55]. Of the ten we read about, none records people with the AI they really use beside the
  screen, the eyes, the questionnaires and what they achieved. RECAP had chats from only 29 of 41 students, because the others used an AI elsewhere [54].
- **Connect, don't copy.** A tool that records by itself joins a session through the recorder folder (Decision 6). StudyLoop's guide
  brings SearchLog in with 30 lines, and a test runs them as printed. Its code stays with its authors, so it gets their updates.
- **A part must earn its place.** Researchers ask for clear and short documentation first, and the main reason against a tool
  is that nobody else uses it [56]. Toolkits die when nobody can maintain them [57]. Both speak for less: a check runs by itself
  instead of waiting for a button, and a screen says nothing when all is well.
- **No chat of our own for participants.** It would compete with the hosted tools and lose what sets this apart.

## Decision 24: one repository

All tools are in one repository, each in its own folder with its own README, tests and version. StudyGaze can't be built without
StudyTrace, the questionnaires and the recorder format are the same in several tools, and most changes touch more than one. One
commit now changes them together, and the tests compare every copy with its original. Whoever wants one tool still installs only
that one.

## Decision 25: an example comes before an explanation

StudyGaze opened with an empty list, and its first user after us didn't know what to do with it. Now the first screen offers a
finished study: four simulated sessions of two people, small enough to come with the app, which open like real ones and can be
changed. A page with pictures then leads through a short recording of one's own. Neither needs an eye tracker or a participant.
Simulated sessions stay out of every analysis.

## Decision 26: two apps, one to plan and compare, one to record

- **StudyLoop is an app, too.** Before, it needed a second program to install it, and a terminal that stays open. The app is a window
  around the same server, less than 100 lines, so there is still one StudyLoop to maintain. The browser version stays for Windows, and
  for servers that participants reach with a link.
- **Two apps, not one.** The recorder often runs on another computer than the planning: the lab's, beside the tracker. It asks for the
  right to record the screen and carries Tobii's software, neither of which a person who plans a study should have to accept. Who only
  records needs no StudyLoop.
- **Together they feel like one.** With both on one computer, **Record in StudyGaze** opens the planned study there, and **Send to
  StudyLoop** brings the sessions back. A page on the web can hold such a link as well, so StudyGaze only takes a study from this computer.
- **Mac and Linux.** The Tobii software runs on both, and so does every other part.
- **One command installs either.** A Mac warns about a downloaded app that isn't registered with Apple, which costs 99 dollars a year. It
  doesn't about one that a command fetched, and the command also updates the app.

## Decision 27: on Wayland, ask the desktop

Ubuntu 26.04 has only Wayland, where no program sees the screen or the windows of others by itself.

- **The screen comes from the desktop's own screen sharing,** which asks once. Every program it takes is part of Ubuntu's desktop since
  22.04, so there is nothing to install. The alternative, a program that runs as administrator, would have to be trusted with everything.
- **The windows come from a GNOME extension of ours,** 40 lines that give each window's app and place, never its title. GNOME offers no
  other way. It costs one logout, because GNOME looks for new extensions only at login.
- **Positions come from GNOME, not from the app.** On Wayland an app isn't told where its window is: Chrome says 0, 0 and counts the
  window's shadow as part of it. So gaze on a chat or in the IDE is measured from where GNOME says the window is.
- **StudyGaze itself runs as an app for X11,** because it moves its own window off the participant's screen.
- **Only GNOME,** Ubuntu's desktop. Another one would need a second extension and its own tests. Others still offer X11, KDE only
  [up to Plasma 6.7](https://blogs.kde.org/2025/11/26/going-all-in-on-a-wayland-future/).

## Not built yet

- An eye tracker on Linux is built, but not tried. Tobii has no software for Linux on ARM, so StudyGaze doesn't run there either.
- Prompts to assistants other than ChatGPT, Claude, Claude Code, Codex and a study's own prototype. They are in the screen video, but nobody counts them.
- Scores for how well people rely on an AI, from their answers before and after its advice [49]. Both answers are in the data.
- Areas that follow a window that moves. The parts of web pages, of the JetBrains IDE and of AI chats already do.
- The rest of protocol version 7, the study builder for it, and the question page (Decision 3).
- The researcher's own schedule in a StudyLoop protocol (Decision 3).
- Videos (Decision 13). Someone has to need them first.
- Gaze from a webcam. We built it, tried it and took it out, because it was too far off. On public recordings of 42 people [40]
  the error was 2.2 to 2.5° right after calibrating and 3.8° at the end of the session, against 1.1 to 2.0° for the Tobii
  tracker beside it, and trained networks from others helped little or not at all. A model that does much better on those
  recordings would be a reason to try again.
- StudyBrowser on its own, with its own consent, start and stop, and saved file.
- JetBrains IDE events without a Tobii tracker. CodeGRITS's eye tracking must then be off, so the mouse isn't saved as gaze.
- StudyLoop reads StudyGaze's export file, not session folders, and StudyGaze doesn't send it on its own.
- One agent importer for StudyLoop and StudyTrace. StudyLoop's `agent-capture/` stays separate while it is part of
  the instrument being calibrated.
- Not planned: plugins that run code inside another tool, dashboards across studies, factors with more than two levels.

## What the evidence doesn't settle

- No researcher outside the project has used StudyGaze yet. An AI agent that had never seen it, playing a psychologist, went
  through nine tasks from planning to a withdrawal and stopped at 11 places, mostly unclear words and limits that weren't
  shown. A second one took a study from StudyLoop's Plan to StudyGaze and back, and stumbled over units and an effect that Plan
  had filled in, and over which file goes where. Such a test finds what is hard to understand. It can't say whether researchers want the tool or trust its data.
- We found no published comparison of hooks, transcripts and telemetry, so the scripted test above is our only
  evidence for Claude Code. Copilot CLI was tested in one scripted session, not the four-session test.
- Nobody has compared the questionnaire editor with a survey tool, or measured whether it saves a lab work.
- We found no study measuring how many researchers need designs StudyLoop
  can't state. We chose the eight studies ourselves, and most are about cognitive bias, so they show what is needed,
  not how often.
- StudyCode's labels for AI use have no measured error rate yet. A calibration study measures them on a frozen build.

## Sources

1. Davis et al. 2023, doi:10.1145/3587157
2. Tako, marketplace.visualstudio.com/items?itemName=codelounge.tako; used by Tufano et al. 2024, arXiv:2411.11401
3. Dick et al. 2026, Flight Recorder, github.com/se-sic/flight-recorder
4. Wyrich et al. 2023, arXiv:2206.11102
5. Salman 2019, doi:10.1007/s10664-018-9668-8
6. Alaboudi 2020, arXiv:2005.13652
7. Spadini 2020, research.chalmers.se/publication/524536
8. Huang 2020, huang.isis.vanderbilt.edu/cs8395/readings/huang-bias.pdf
9. Yabesi 2026, arXiv:2604.08713
10. Khojah 2026, research.chalmers.se/publication/555365
11. Wyrich 2022, arXiv:2203.13705
12. Chattopadhyay 2020, par.nsf.gov/servlets/purl/10289961
13. Sharafi et al. 2020, par.nsf.gov/servlets/purl/10206986
14. Burelli et al. 2026, arXiv:2606.20598
15. Dörzapf et al. 2024, "Data Analysis Tools Affect Outcomes of Eye-Tracking Studies"
16. Alakmeh et al. 2026, "An Eye for AI", ICSE 2026 (abstract only)
17. Eiselmayer et al. 2019, "Touchstone2: An Interactive Environment for Exploring Trade-offs in HCI Experiment
    Design", CHI 2019
18. Bielicke et al. 2026, "PLanet", arXiv:2505.09094
19. Stransky et al. 2017, "Lessons Learned from Using an Online Platform to Conduct Large-Scale, Online Controlled
    Security Experiments with Software Developers"
20. Grabinger et al. 2025, doi:10.1145/3723010.3723018 (Table 2, planning)
21. Mousavi et al. 2026, arXiv:2607.11348, §3.2
22. Becker et al. 2025, arXiv:2507.09089, App. C.3.2
23. Mangul et al. 2019, doi:10.1371/journal.pbio.3000333
24. Wang et al. 2022, "Impact of Gaze Uncertainty on AOIs in Information Visualisations", ETRA 2022,
    elib.uni-stuttgart.de/handle/11682/13455
25. Pathmanathan et al. 2025, "Uncertainty-Aware Scarf Plots", arXiv:2505.05038
26. Tobii Pro Lab, tobii.com/products/software/behavior-research-software/tobii-pro-lab (read December 2026)
27. iMotions Lab, imotions.com/products/imotions-lab and its system requirements (read December 2026)
28. Tobii Pro Spark, tobii.com/products/eye-trackers/screen-based/tobii-pro-spark (read December 2026)
29. Thompson, Hamilton & Rust 2005, "Feature Fatigue", doi:10.1509/jmkr.2005.42.4.431; figures from the university's
    summary, rhsmith.umd.edu/node/1681
30. Hucka & Graham 2016, arXiv:1605.02265, Figures 7 and 8
31. Orquin, Ashby & Clarke 2016, "Areas of Interest as a Signal Detection Problem", doi:10.1002/bdm.1867 (abstract read)
32. Hessels et al. 2018, "A Validation of Automatically-Generated Areas-of-Interest in Videos of a Face",
    doi:10.3389/fpsyg.2018.01367
33. Bojko 2009, "Informative or Misleading? Heatmaps Deconstructed", doi:10.1007/978-3-642-02574-7_4 (abstract read)
34. Špakov & Miniotas 2007, "Visualization of Eye Gaze Data using Heat Maps", doi:10.5755/j02.eie.10372 (abstract read)
35. NASA Task Load Index, the printed form (after Hart & Staveland 1988), humansystems.arc.nasa.gov/groups/TLX; read in the
    University of Bologna's copy
36. Tobii Pro Lab User Manual 1.207 (2022), section 9.7, automatic and custom Times of Interest (contents page read)
37. Tobii Pro Lab, screen-based studies, tobii.com/products/software/behavior-research-software/tobii-pro-lab/
    screen-based-eye-tracking-studies (read December 2026)
38. Lohr et al. 2022, "GazeBaseVR", arXiv:2210.07533 (58 participants excluded, with the reasons)
39. Simmons et al. 2011, "False-Positive Psychology", doi:10.1177/0956797611417632
40. Papoutsaki et al. 2018, "The Eye of the Typer", ETRA 2018, doi:10.1145/3204493.3204552, with the recordings at
    webgazer.cs.brown.edu/data
41. Liu et al. 2025, "How Visual Style Shapes Tourism Advertising Effectiveness", Journal of Eye Movement Research 18(5), 42,
    doi:10.3390/jemr18050042 (procedure read)
42. Hornbæk 2006, "Current practice in measuring usability: Challenges to usability studies and research",
    doi:10.1016/j.ijhcs.2005.06.002 (abstract read)
43. Basili, Caldiera & Rombach 1994, "Goal Question Metric Paradigm", Encyclopedia of Software Engineering, pp. 528–532,
    cs.umd.edu/~basili/publications/technical/T89.pdf (pp. 528–530 read)
44. Hróbjartsson et al. 2012, "Observer bias in randomised clinical trials with binary outcomes", doi:10.1136/bmj.e1119
    (abstract read)
45. Vornhagen et al. 2020, "Statistical Significance Testing at CHI PLAY", doi:10.1145/3410404.3414229
46. Cramer et al. 2016, "Hidden multiplicity in exploratory multiway ANOVA", doi:10.3758/s13423-015-0913-5
47. Hienert et al. 2024, "EyeLiveMetrics: Real-time Analysis of Online Reading with Eye Tracking", ETRA 2024,
    doi:10.1145/3649902.3656495
48. Noy & Zhang 2023, "Experimental evidence on the productivity effects of generative artificial intelligence",
    doi:10.1126/science.adh2586 (the working paper read)
49. Schemmer et al. 2023, "Appropriate Reliance on AI Advice: Conceptualization and the Effect of Explanations",
    doi:10.1145/3581641.3584066, arXiv:2302.02187
50. McGrath et al. 2025, "Measuring trust in artificial intelligence: validation of an established scale and its short form",
    doi:10.3389/frai.2025.1582880
51. Isa et al. 2026, "From Code Generation to Conceptual Learning: Student Use of LLMs in a Web Programming Course", CHI 2026,
    doi:10.1145/3772318.3793207 (abstract read)
52. Nourani et al. 2021, "Anchoring Bias Affects Mental Model Formation and User Reliance in Explainable AI Systems", IUI 2021,
    doi:10.1145/3397481.3450639 (abstract read)
53. Qian et al. 2026, "Deliberate Lab: A Platform for Real-Time Human–AI Social Experiments", IUI 2026, arXiv:2510.13011
54. He, Ma et al. 2026, "RECAP: An End-to-End Platform for Capturing, Replaying, and Analyzing AI-Assisted Programming
    Interactions", arXiv:2605.01104
55. He et al. 2026, "SearchLog: A Web Browser Extension for Capturing Search Logs in Laboratory Studies", CIKM 2026, doi:10.1145/3799682.3840250
56. Mourão et al. 2025, a survey of 173 researchers on adopting research software, JSERD 13:12, doi:10.5753/jserd.2025.3696
57. Rädle and Klokmose 2017, "Paper accepted, toolkit abandoned", HCI.Tools workshop at CHI 2017
