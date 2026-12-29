# Analysis and exports

What StudyTrace computes after a session, and the tables, datasets and reports it writes. The commands are for the terminal; the names in bold are the same in StudyGaze.

## Tables for the statistics

```sh
studytrace fixations                                     # first, for every session that has none yet
studytrace export --root recordings --out reading-export
```

or **Export Study…**, which does both, makes a folder with a table per kind of row:

| File | A row for each |
| --- | --- |
| `sessions.csv` | Session: who, condition, task, order, data quality, fixations, AI use, the questionnaires' scores and answers, and the results you entered |
| `apps.csv` | App in a session, with its time in front |
| `trials.csv` | [Trial](#trials), if there are any |
| `areas.csv` | [Area](#areas-on-the-video) in a session or trial, if any are drawn |
| `page_parts.csv` | [Part of a web page](#web-pages), if any were recorded |
| `fixations.csv` | Fixation |
| `columns.csv` | Column of these tables, with what it means |

`methods.md` beside them is a [draft of the methods section](#standard-data-and-a-methods-draft).

- **An empty cell** was not measured or never happened. `ai_prompts` and `ai_minutes` are 0 only when something that could see them was recording.
- **Left out**, and named in the output, are excluded, pilot, simulated and unfinished sessions, and those whose recording can't be read, except for their row in `sessions.csv`. `order` counts them.
- **The words** of a conversation are never in these tables. Only [Export AI Prompts…](#prompts-to-an-ai) writes them.
- An existing folder is never written over, and nothing is left behind if the export fails.

## Fixations

```sh
studytrace fixations P01 S01
```

or **Fixations → Detect** finds a session's fixations with I2MC (Hessels et al., 2017, [doi:10.3758/s13428-016-0822-1](https://doi.org/10.3758/s13428-016-0822-1)), which was made for remote trackers with noisy gaze and data loss. An hour at 60 Hz takes about 3 minutes, and running it again gives the same fixations.

- **Settings** are the authors' own for the tracker's rate, with thresholds that keep their angle at the distance the tracker measured.
- **Rate.** Below 40 Hz nothing is classified: on the same synthetic gaze, I2MC found 4 to 7 fixations at 25 to 33 Hz, and 32 to 38 from 40 Hz on.
- **Long sessions** are cut into stretches of about five minutes, each with its own threshold, and only where no eye was found for at least 0.2 s.

`derived/fixations.csv` has a row per fixation, with its precision, whether data loss is next to it and how much was interpolated. `derived/fixations.json` has the settings, the rule behind each column below, and the sums per app and area.

### What a fixation was on

| Column in `derived/fixations.csv` | What it says | Needs |
| --- | --- | --- |
| `gaze_app` | The app whose window was on top there. `(no window)` is the desktop, the menu bar or the Dock | StudyTrace 0.2.0 |
| `code_file`, `code_line` | The code line most of its samples fell on, counted from 0 | CodeGRITS, aligned with the video |
| `code_token`, `code_token_type` | The word there, and its kind, which tells code from comments (`IDENTIFIER`, `END_OF_LINE_COMMENT`) | the same |
| `code_share` | The share of its samples on that line | the same |
| `ide_area` | The [part of the JetBrains IDE](#parts-of-the-jetbrains-ide) | the StudyTrace bridge |
| `suggestion` | The number of the [inline suggestion](#inline-suggestions) | the StudyTrace bridge 0.5.0 |
| `chat_area`, `chat_message` | The [part of an AI chat](#ai-chats), and which message | StudyBrowser 0.5.0 |
| `page_part` | The [part of a web page](#web-pages): the page, `#` and the part's number | StudyBrowser 0.6.0 |

An empty cell means that it doesn't apply or wasn't recorded; `unknown` means that it couldn't be told. Apps and areas go by the fixation's centre at the moment it began.

`fixations.json` also counts the **switches** between apps and between parts of the IDE, the attention switching of Sharafi et al. (2015, [doi:10.1109/APSEC.2015.53](https://doi.org/10.1109/APSEC.2015.53)). Divide by the minutes of the task to compare with theirs. The count is a lower bound: the eyes may have been elsewhere while they weren't seen.

The parts of web pages, of AI chats and those from bridge 0.5.0 have been checked with test programs, not yet in a session with a tracker. Compare them with the video in a pilot.

### Code lines

A fixation has a code line only where the IDE's window was on top and nothing lay over the editor; `fixations.json` counts the others as `line_covered`. Choosing the line by most samples follows iTrace-Toolkit (Behler et al., 2023, [doi:10.1109/ICSE-Companion58688.2023.00022](https://doi.org/10.1109/ICSE-Companion58688.2023.00022)).

Treat the line of a single fixation as uncertain, or keep those with a high `code_share`: lines are often no taller than the gaze error. If CodeGRITS is aligned again later, detect the fixations again. The export and StudyGaze say when a session needs it.

### Parts of the JetBrains IDE

The StudyTrace bridge reports where the IDE's parts were, as Weber et al. (2023, [doi:10.1145/3603555.3603571](https://doi.org/10.1145/3603555.3603571)) did for Visual Studio.

| `ide_area` | Part |
| --- | --- |
| `editor` | The text editor |
| `tool:Terminal`, `tool:Run`, `tool:Project` | A tool window, by the IDE's own ID; a chat plugin has one too |
| `completion` | The list of code completions |
| `suggestion:com.github.copilot` | A pending inline suggestion, by its plugin |
| `sticky_lines` | The lines that stay at the editor's top. Off in Settings → Editor → General → Sticky Lines |
| `popup`, `dialog`, `window` | Anything else the IDE opened |
| `ide`, `outside` | The rest of its window, or beside it |

Everything after the tool windows needs bridge 0.5.0. The bridge is asked once a second, so a label can be half a second late, and something shown for less than a second can be missed.

### Inline suggestions

`derived/suggestions.csv` has a row for each suggestion the IDE showed, without its text, measured as Alakmeh et al. (2026, [doi:10.1145/3744916.3773132](https://doi.org/10.1145/3744916.3773132)) measured Copilot's in VS Code.

| Column | What it says |
| --- | --- |
| `plugin` | Who made it |
| `visible_ms` | How long it showed |
| `chars`, `lines` | Its length when it was drawn in full |
| `switches`, `changes`, `partial_accepts` | How often the participant chose another variant, typed into it, or took a word or a line |
| `looked_at` | `yes`, `no`, or empty when it can't be told |
| `fixations`, `dwell_ms`, `first_fixation_ms` | The fixations on it, their time, and the time until the first |
| `fixated_pct` | The share of its time with any fixation. A low one means that the tracker lost the eyes |
| `reason` | Why the IDE hid it |
| `outcome` | `accepted` with Tab, `accepted_in_parts` a word or line at a time, `typed_out` by hand (not an acceptance), `rejected_active` with Esc or a click, `rejected_passive` by typing something else or moving on, `ended` or `unknown` |

A fixation counts for a suggestion up to two line heights to its left or right and one above or below, the paper's margins for the tracker's error. The sums in `fixations.json` leave out suggestions shown for less than 250 ms, as the paper does.

Turn off what the study doesn't measure: the IDE's Full Line Code Completion shows grey text too. Copilot's Next Edit Suggestions can't be measured: untick **Enable Next Edit Suggestions(NES)** in its settings.

### AI chats

For ChatGPT, Claude and a study's own prototype in Chrome, StudyBrowser reports where each message was on the page, without its text. `chat_area` is `answer`, `code` (a code block in an answer), `prompt`, `composer` (where the next prompt is typed), `page` for the rest of the page or `browser` for the window around it.

`derived/chat_answers.csv` has a row for each answer that was in view: its length (`chars`), how long it was in view, the fixations on it, their time, the time on its code (`code_dwell_ms`) and the time until the first. Messages touch each other, so a fixation near a boundary is uncertain.

Keep developer tools and side panels closed and don't pinch to zoom: StudyTrace can't always place the page then, and the area is `unknown`.

### Web pages

On every other page of the study's websites, StudyBrowser reports where the headings, paragraphs, list items, table rows, code blocks and pictures of its main content are. The main content is the page's only `<article>`, or its `<main>`, or all of it, so an old site that marks neither lists its menus too. What is folded away or behind a tab becomes a part once it is shown.

`derived/page_parts.csv` has a row for each part of each page that was opened. With `shown_ms` 0 nobody scrolled there; with more and no fixations it was there and not looked at. The page's window can lie behind another while it is in view, so use the time looked at, not the time shown, to say how long someone used it. **Pages** in StudyGaze shows what all participants looked at.

On a made-up study of eight people whose gaze was generated on the parts of a real page, all 107 parts that were looked at came out as looked at, one other did too, and half of the times were within 0.6%. That checks the arithmetic, not a tracker.

## Trials

```sh
studytrace trials experiment.csv --root recordings
```

or **Import Trials…** tells the sessions what an experiment showed. Its script, in PsychoPy or anything else on the Mac that records, writes a row when something appears: the time and a name. StudyGaze’s `docs/running-a-study.md` has an example.

- **The time** is Python's `time.time()`, JavaScript's `Date.now()`, or a date and time with its zone. The two columns are the first two, or those a header calls `time` and `trial`.
- **A trial** lasts until the next row. A row without a name ends it.
- **One file can hold a whole study**: each row goes to the session whose recording time it falls in. Rows outside every session are counted in the output. Importing again replaces the trials of the sessions the file touches.

A fixation belongs to the trial it began in, and its time counts until that trial ends; the mean has its whole length. Statements that StudyGaze asked after each picture have a column each in `trials.csv`; in `sessions.csv` a session has the mean over its pictures.

## Areas on the video

```sh
studytrace areas P01 S01                                                 # one session, in words
studytrace areas --root recordings --out areas.csv --visits visits.csv   # every session
```

measure the time and the fixations on rectangles you draw on the screen video with **Areas → Draw**, or once for all sessions on the **Pictures** that StudyGaze shows. They stay where they were drawn and don't follow a page that scrolls or a window that moves. For parts of the JetBrains IDE, of AI chats and of web pages, use the fixations' own columns, which do.

By hand they go into the session's `areas.json`:

```json
{"areas": [{"name": "Chat", "x": 0.5, "y": 0.1, "width": 0.45, "height": 0.8, "app": "Google Chrome", "from_ms": 60000, "to_ms": 900000}]}
```

`x`, `y`, `width` and `height` are shares of the screen. The rest is optional: the area counts only while `app` is looked at, between `from_ms` and `to_ms` from the session's start, and in the [trials](#trials) named `trial`. Two rectangles with the same name are one area that moved. Areas on pictures are in `pictures/<folder>/areas.json` in the recordings folder, as shares of the picture, with the picture's name as `trial`.

**How it is counted.** A fixation counts where its centre is. A visit is a run of fixations in the area; a fixation elsewhere ends it, and so does a second without any, or the next trial. An area nobody looked at has a row with 0. In a session with trials there is a row for each trial and one with an empty `trial` for the time outside them; they add up to the whole.

**How sure it is.** Gaze error is often as large as an area's margin, so `dwell_low_ms` counts only the fixations further inside than the error measured around that time, and `dwell_high_ms` also those outside by no more than that. If a result holds only for `dwell_ms`, the areas are too small or too close together for this tracker. Leave a gap between areas at least as wide as the ring in the [gaze video](#gaze-on-the-video).

`--visits` has a row per visit, for sequences and transitions. `--study` keeps one StudyLoop study's sessions, and `--pilot P44` leaves out a pilot the recording doesn't mark.

## Gaze on the video

```sh
studytrace replay P01 S01
```

or **Gaze on video → Generate** writes `derived/gaze-replay.mp4`, a copy of the screen video with the gaze drawn on it, in a ring as large as the gaze error at that time. The error is measured at the calibration, the checks during the recording and the validation after it, and is taken to change evenly in between. It is the error of both eyes together and an average at the targets, so single samples can be further off. A session without a measured accuracy gets a larger dot and no ring.

## Prompts to an AI

```sh
studytrace prompts --root recordings --out reading-prompts.csv
```

or **Export AI Prompts…** writes a row for each prompt that `ai_prompts` counts: the session, `prompt_number`, `sent_s` (seconds from its start), `ai`, `chat` (the conversation's address), `model` (of a coding agent), `prompt`, `answer` (all that came before the next prompt in the same tab or from the same agent) and `answer_looked_ms` (the fixations on it, once they are detected). Texts are cut at 32,000 characters, as much as a spreadsheet's cell holds, and one that begins with `=`, `+`, `-` or `@` gets a space before it, so that it isn't taken for a formula.

To count kinds of prompts, add a column for each kind and write 1 beside its prompts. **Import Results…** in StudyGaze adds them up by session.

## Back to StudyLoop

```sh
studytrace studyloop-export --root recordings --out dataset.json --study <studyId> --pilot P44
```

or **Export for StudyLoop…** writes the finished sessions as one StudyLoop dataset, with their events, answers and a row of measures each. Detect the fixations first; the export names the sessions they are missing or out of date for. `--session P01 S01` exports one session.

- **Never included**: the text of a conversation, and active, unfinished or inconsistent sessions, which are listed.
- **Marked**: simulated sessions as synthetic, and pilots, also those named with `--pilot`. StudyLoop leaves both out of the analysis. An excluded session carries its reason, which becomes StudyLoop's decision.
- **Areas planned in StudyLoop** come along as the answers of a questionnaire called `areas`: the percentage of the looking time spent on each while it was there, or 1 and 0 for whether it was looked at. An area that isn't drawn in a session has no answer and is named.
- **Participant IDs** are spelled as StudyLoop spells them: a folder `P007` becomes `P07`.

A measure that is missing is null, and a 0 means that something looked. What the names mean:

| Measure | What it says |
| --- | --- |
| `gazeInvalidSamples`, `gazeLossPct` | Received samples with neither eye valid, and their share |
| `gazeEstimatedDroppedSamples` | Samples that never arrived, estimated from gaps in the timestamps |
| `absences`, `absenceMinutes`, `absencesFollowedByCheck` | Minutes without eyes, and how many were followed by an accuracy check |
| `gazeLossAtDeskPct` | The loss with those minutes left out |
| `aiPrompts` | Prompts the participant sent, from every recorder that could see one, each once |
| `aiMinutes` | Time a page with an AI chat was on screen while its browser was the app in front |
| `fixations`, `fixationMedianMs`, `fixationTimePct` | How many, their median duration, and their share of the time |
| `taskPrecisionRmsS2SDeg` | The median RMS deviation within fixations, from the mean of the eyes. It can't be compared with one eye's precision at validation |
| `codeLineFixationPct` | Of the fixations on the IDE that CodeGRITS placed, the share on a code line |
| `appFixationSeconds`, `ideAreaSeconds`, `chatAreaSeconds` | Seconds per app, part of the IDE and part of an AI chat |
| `pagePartsLookedAtPct`, `pagePartsShownPct`, `pageMinutes`, `pagePartSeconds` | Of the parts of the web pages the participant opened, the share looked at and the share that came into view; the minutes looked at, and the seconds per kind of part |
| `appSwitches`, `ideAreaSwitches` | How often attention moved from one to another |
| `suggestionsShown`, `suggestionPlugins`, `suggestionsLookedAtPct`, `suggestionOutcomes`, `suggestionDwellMedianMs` | The inline suggestions: how many, whose, the share looked at, what became of those, and the median time on them |
| `chatAnswerDwellMedianMs` | The median time on each AI answer looked at |

## Standard data and a methods draft

```sh
studytrace bids-export --root recordings --out bids/ --study <studyId> --author "Your Name"
studytrace methods-report --root recordings --out methods.md --study <studyId> --pilot P44
```

`bids-export` writes each finished session's gaze as a BIDS 1.11 eye-tracking dataset, which the official validator (3.1.1) accepts without errors:

- one `*_recording-eye1|eye2_physio.tsv.gz` per eye, in display pixels on the tracker's clock, with the device, the calibration and the rate beside it;
- an events file with the screen's geometry, the apps in front and the trials;
- `_physioevents` with the sync markers, the calibration, the accuracy checks, each minute or more without eyes (`NO_EYES`), and the fixations. It carries nothing from the IDE.

`SamplingFrequency` is the rate the tracker was set to, or else measured from the timestamps; `StudyTraceSamplingFrequencySource` says which. `ScreenDistance` is the measured distance, or else the one entered. BIDS has no field for the validation after the recording, so that is under `StudyTraceValidationAfterRecording`.

`methods-report` drafts a methods section, which **Export Study…** writes too:

- **The design**: conditions, tasks, assignment, order, questionnaires, and the sessions of each condition.
- **The eye tracking**, item by item from the minimal reporting guideline (Dunn et al., 2023, [doi:10.3758/s13428-023-02187-1](https://doi.org/10.3758/s13428-023-02187-1)). Precision is RMS-S2S and STD as Niehorster et al. (2020) define them.
- **The areas of interest**: their names, their sizes in degrees, and the rule for a fixation in one.
- **Code lines**, with CodeGRITS: their height in degrees, and the accuracy in line heights.
- **Other recorded data**: each recorder, with what its `recorder.json` says it captures.

What the recordings can't show, such as the lighting, is a `[Researcher: ...]` placeholder. Excluded, simulated, pilot and unfinished sessions are left out, and its last line names them.
