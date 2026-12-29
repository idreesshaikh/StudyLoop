# Evaluating the tools

For whoever writes about StudyGaze and StudyTrace themselves, or changes them.

## Check the tools without recording a person

Run the commands from `studygaze/`. The tests create temporary data and use a generated test pattern. No tracker, desktop recording, live browser, credentials or participant files are required.

```sh
export PYTHONPATH="$PWD/../studytrace/src"
export STUDYTRACE_PYTHON="$PWD/../studytrace/.venv/bin/python"
"$STUDYTRACE_PYTHON" -B -m pytest -q ../studytrace/tests/test_session_pipeline.py ../studytrace/tests/test_video_chunks.py ../studytrace/tests/test_studyloop_export.py
STUDYGAZE_TEST_TRANSPORT=memory npm test
"$STUDYTRACE_PYTHON" -B scripts/check_studyloop.py
```

The last check works in the [StudyLoop repository](https://github.com/idreesshaikh/StudyLoop), after `uv sync --all-packages` there. It needs no server.

| Check | Expected observation | Boundary |
| --- | --- | --- |
| Simulated session | HDF5 sample count agrees with the audit. Both flash markers are found. Three agent events and one metrics row are marked synthetic. | Display, foreground and user activity are simulated. |
| Video | A 2560 × 1440 test pattern yields 1920 × 1080 frames. Marker timing survives checkpoint assembly. A damaged checkpoint blocks publication. | Live display capture and disk throughput need a pilot. |
| Desktop | The selected-session export respects cancellation, rejects overwrite and preserves the pilot or synthetic marker. | The native save dialog is mocked. Component tests check rendered markup. |
| StudyLoop | Three fixtures yield 12 raw rows. Confirmatory analysis excludes P001 as synthetic and P002 as pilot. P003 supplies three events and one metrics row. | The fixture exercises the reader and exclusion logic. P003 is fictional. |

The separation between a repeatable example and evidence from a real deployment follows [ACM SIGSIM artifact evaluation guidance](https://sigsim.acm.org/conf/pads/2026/blog/artifact-evaluation/). Retain the exact source revision or archive digest, lockfiles, platform, test logs and limitations for each release.

## Evaluate the tools themselves

For a usability pilot, have researchers unfamiliar with the project set up a standalone screen-only task and a StudyLoop task with the intended plugins. Counterbalance order. Record time to first verified session, help requests, setup errors, missed events and successful independent export. Report all attempts and reasons for failure.

For a capture benchmark, annotate an independent reference video with known IDE edits, tab changes and prompt/reply pairs. Compare per-source recall, duplicate counts, clock offset, drift, recovery gaps and peak disk use. Repeat on each planned hardware profile and resolution. Validate camera estimates against known targets and report them separately from tracker data. A synthetic pass establishes pipeline behavior only.

Compare with [iTrace](https://www.i-trace.org/) and [CodeGRITS](https://github.com/codegrits/CodeGRITS) on tasks with common instrumentation. Evaluate StudyGaze's protocol handoff, capture recovery and exclusion handling separately from gaze-to-code mapping. Make performance or usability claims only after collecting the corresponding measurements.
