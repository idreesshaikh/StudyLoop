# Gaze quality

What to settle in the pilot, and the evidence for it. The steps themselves are in [Running a study](running-a-study.md). P44 is this project's own 45-minute pilot on a Tobii Pro Spark. The figures named here are in the methods draft of **Export Study…**, and `studytrace audit P01 S01` in a terminal prints them for one session.

## Font size

**Do:** choose a font whose lines are much taller than twice the tracker's error, use it for everyone, and ask participants not to zoom. If that isn't possible, analyse blocks or methods, not lines.

CodeGRITS gives each gaze sample to the code line under it, so a vertical error of more than half a line lands on the next one. Tighter lines act like more vertical noise (Carr et al., 2022, [doi:10.3758/s13428-021-01554-0](https://doi.org/10.3758/s13428-021-01554-0)). Tang et al. (2024, [arXiv:2405.16081](https://arxiv.org/abs/2405.16081)) set the IDE to 20 points with a Tobii Pro Fusion.

`studytrace audit` gives the height of a code line in points and in degrees at the measured distance, and the accuracy in line heights. In P44, lines were 24 pt (0.59° at 54.4 cm) and the accuracy was 0.95 line heights, so its gaze can't be placed on single lines. Accuracy is the whole angular error, so the vertical part can be smaller.

**Gaze on the video** draws the gaze in a ring as large as the error measured around that time, for both eyes together. If the ring covers more than one line, the gaze can't tell those lines apart.

Correcting lines afterwards is no dependable fallback. On 47 trials of reading Java code, the best automatic correction put 69.5% of fixations on the line human correctors chose, and no algorithm passed 75.9% on either dataset tested (Al Madi, 2024, [doi:10.16910/jemr.17.1.4](https://doi.org/10.16910/jemr.17.1.4)). Those algorithms also expect one fixed page of text, not an editor that scrolls.

The font is in the JetBrains IDE under Settings → Editor → Font.

## Light and pupil

**Do:** keep one editor theme and one room lighting for every participant, with the lights on. Give the IDE, Chrome and the chat site the same appearance, all light or all dark. With a dark theme, set `calibration_background` under `[display]` in StudyTrace's `config.toml` to the editor's background colour.

A tracker that finds gaze from the pupil reports it shifted when the pupil changes size, although the eye doesn't move:

- In reading, by up to 2° between pupils of 2 and 6 mm. Even at constant brightness the pupil varied: the middle 95% of its sizes spanned a median of 0.78 to 1.38 mm (Culemann et al., 2026, [doi:10.3758/s13428-025-02912-y](https://doi.org/10.3758/s13428-025-02912-y)).
- Between a black and a white screen, by 0.3° to 5.2°, 2.6° on average, across 39 people (Drewes et al., 2014, [doi:10.1371/journal.pone.0111197](https://doi.org/10.1371/journal.pone.0111197)).

Both measured an EyeLink; the size of the shift differs between trackers (Hooge et al., 2021, [doi:10.3758/s13428-020-01512-2](https://doi.org/10.3758/s13428-020-01512-2)). Bright screens keep pupils small, and small pupils shift gaze less and differ less between people (Culemann et al., 2026).

Titta calibrates on mid grey, the lightest its white instructions allow, which suits a light theme. A dark editor needs its own colour, so that the calibration sees the pupil the task will have. The IDE shows it under Settings → Editor → Color Scheme → General → Text → Default text, **Background**: #191A1C for Islands Dark in the 2026.1 IDEs, #1E1F22 for Dark.

Every window of the task counts. In P44 the pupil was a median 4.10 mm with the IDE in front and 2.95 mm with Chrome, smaller with Chrome in each of the seven five-minute windows that had both, so gaze on the chat and on the code were shifted by different amounts. **Needs attention** says so when two apps differ by 1 mm or more. The methods draft reports them under A8, as Culemann et al. recommend.

## Seating distance

**Do:** choose one distance, check it in the pilot, and set the font for it.

A remote tracker loses the eyes when the head leaves its tracking box, and the box grows with distance: for the Spark 20 × 20 cm at 50 cm and 35 × 35 cm at 65 to 80 cm, with at least one eye tracked, within 45 to 95 cm and for screens up to 27 inches ([Tobii Pro Spark specifications](https://www.tobii.com/products/eye-trackers/screen-based/tobii-pro-spark)). Sitting farther makes code lines smaller: P44's would be 0.49° at 65 cm instead of 0.59°.

Compare the distance you entered with the one the tracker measured. For P44, 70 cm was entered and the median measured was 54.4 cm, near the small box. It lost 47.8% of its gaze. With the IDE in front it lost 23.9%, and 82% of the lost samples fell while another window was in front, so the distance explains only part of it.

## Breaks and long sessions

**Do:** plan a break away from the desk as the end of a session, and calibrate a new one after it. If someone leaves during a recording anyway, choose **Check Accuracy** when they are back.

Accuracy changes most when the participant leaves the desk and comes back. In a month-long test of a Tobii Eye Tracker 4C with 13 participants, mean accuracy was 0.30° worse after leaving and returning, while time alone added about 0.13° a month (Chatelain et al., 2018, [doi:10.1109/TCYB.2018.2866274](https://doi.org/10.1109/TCYB.2018.2866274)). Over minutes, the time since calibration had no significant effect in the study they cite.

Tell the participant that dots are coming, then choose **Check Accuracy**. It shows the validation's nine targets over the participant's screen for about ten seconds, while everything keeps recording. The screen stays visible, so the pupil keeps the size it has during the task. Targets the participant did not look at are left out. A Tobii tracker keeps its calibration:

- Over the study's limit: stop, and calibrate a new session.
- Pupil 1 mm or more off the validation's: part of the error may remain after calibrating again on the grey screen.
- Samples lost: calibrating fixes nothing. The warning says whether to check the cable or how the participant sits.

Each check is saved in `accuracy_checks.jsonl`, reported in the methods draft and marked in the timeline; leave its interval out of the analysis. It has been tested on synthetic gaze only, so try it in the pilot.

StudyGaze suggests a check when the tracker found no eyes for a minute or more. Looking off the recorded screen causes that too, and then needs no check; keep every window of the task on the participant's display.

CodeGRITS keeps every gaze sample in the IDE's memory until the recording stops, and can lose them all if it fills. At 60 Hz that is up to 0.61 GB an hour (measured on P44), so the default 2 GB lasts at most about 3 hours, less what the IDE itself uses. Before longer sessions, raise it under Help → Change Memory Settings: 0.7 GB for each hour, plus what the IDE's Memory Indicator shows with the project open. StudyGaze warns 30 minutes before it fills.
