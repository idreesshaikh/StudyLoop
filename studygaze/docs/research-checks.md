# What each measurement means

What to report for each measurement, and what it can't show. [Gaze quality](gaze-quality.md) says what to settle before the study, and StudyTrace's `docs/analysis.md` what each column holds.

For the methods section, follow the minimal reporting guideline (Dunn et al., 2023, [doi:10.3758/s13428-023-02187-1](https://doi.org/10.3758/s13428-023-02187-1)). The methods draft fills in what the recordings show and leaves a placeholder for the rest. Decide before the first participant which sessions to exclude, and why.

## Samples and loss

Report the share of samples without a valid eye, and the samples that never arrived: they are different faults. A long session can lose most of a stretch and still pass in total: look at the timeline, or at the worst five minutes in `studytrace audit`.

Someone who leaves the desk isn't a tracker that failed. Report the loss with those minutes and without them (`gazeLossAtDeskPct`), and how often a **Check Accuracy** followed.

## Accuracy and precision

Report each eye's accuracy, precision and loss, before and after the task. A missing validation after the task stays unknown: don't fill it in from the one before.

- Precision is RMS-S2S and STD as Niehorster et al. (2020, [doi:10.3758/s13428-020-01400-9](https://doi.org/10.3758/s13428-020-01400-9)) define them.
- The limit in **Limits and video** is a warning, not an exclusion rule.

## Pupil size

Report its median and spread while recording, and at the validation. Trackers report the gaze shifted when the pupil changes size, by up to 2° in reading (Culemann et al., 2026, [doi:10.3758/s13428-025-02912-y](https://doi.org/10.3758/s13428-025-02912-y)). **Needs attention** says so when two apps of the task keep it 1 mm or more apart.

## Fixations

Report the algorithm and its settings, and use the same for every session. On the same data, ten algorithms gave mean durations from 114 to 399 ms (Andersson et al., 2017, [doi:10.3758/s13428-016-0738-9](https://doi.org/10.3758/s13428-016-0738-9)), so compare durations only with studies that used the same one. StudyGaze uses I2MC.

## Areas and pictures

Draw the areas before looking at the results. Report the time together with its two limits, which allow for the measured error: a difference that holds only for the middle figure is within the tracker's error. The heatmap shows where people looked, not whether two conditions differ.

## Code lines

Compare the height of a line with the accuracy before relying on single lines: when the error is larger than half a line, analyse blocks or methods. StudyTrace doesn't correct vertical drift, and [Gaze quality](gaze-quality.md#font-size) says why.

## Inline suggestions

Looked at means that a fixation fell on the suggestion while it showed. Accepted means taken with Tab, as Alakmeh et al. (2026, [doi:10.1145/3744916.3773132](https://doi.org/10.1145/3744916.3773132)) counted it, so the rates can be compared. If taking a word or a line at a time counts in your study, report both rates. Typing the same code isn't an acceptance.

## AI chats

Time on an answer isn't time spent understanding it. Code blocks are where reading the AI's code can be told from reading its prose. Report the model, the setting that was asked for and whether the site confirmed it. That no reasoning was visible doesn't show that the model did none.

## Apps and switches

The app looked at (`gaze_app`) and the app in front differ whenever windows stand side by side. An app in front doesn't show that anyone read it. Fix before the study which apps and areas count as code and which as the assistant, and divide switches by the minutes of the task.

## Privacy

Look through the files before you share them. In a small group, times, tasks and models can identify someone even without a name. The video, the gaze and the conversations stay under the study's own rules for access and deletion.
