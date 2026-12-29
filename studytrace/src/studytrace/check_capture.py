"""Read-only integrity check for a completed StudyTrace or StudyGaze session."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import h5py
import numpy as np

from studytrace.codegrits_io import NOT_ALIGNED
from studytrace.gaze_io import parts
from studytrace.gaze_recorder import early_end_warnings
from studytrace.recorders import unix_ms
from studytrace.session import RECOVERED, video_warnings
from studytrace.simulator import marked_simulated
from studytrace.video_chunks import expected_dimensions

# Gaze loss is also given per five minutes of tracker time: a long session can lose most of one stretch and still
# pass on its total. A last window under a minute is left out, so that a session's final seconds don't read as one.
WINDOW_US, LAST_WINDOW_MIN_US = 300_000_000, 60_000_000

# What the timeline's sources hold, in words.
SOURCES = {
    "event": "markers",
    "foreground": "changes of the app in front",
    "browser": "events from the browser",
    "ide": "events from the IDE",
    "codegrits_gaze": "gaze samples from CodeGRITS",
    "vscode": "events from VS Code",
    "agent": "events from the coding agents",
}


def _minutes(us: int) -> int:
    return round(us / 60_000_000)


def loss_windows(n: np.ndarray, lost: np.ndarray, span_us: int, step_us: float) -> list[tuple[int, int, float]]:
    """``(from_us, to_us, percent lost)`` of each five-minute window, counted from the first sample. A sample is
    lost when it has no valid eye or never arrived: a window holds as many samples as ``step_us`` (the tracker's
    sample interval) fits into it, so a tracker outage, which leaves no samples at all, counts as loss too."""
    kept = []
    for i, (count, invalid) in enumerate(zip(n.tolist(), lost.tolist(), strict=True)):
        start, end = i * WINDOW_US, min((i + 1) * WINDOW_US, span_us)
        if end - start < LAST_WINDOW_MIN_US and (i + 1) * WINDOW_US > span_us:
            continue  # a last window under a minute
        missing = max(0, round((end - start) / step_us) - count)
        if count + missing:
            kept.append((start, end, 100 * (invalid + missing) / (count + missing)))
    return kept


def check_chat(folder):
    """Match new completed replies to prompts, including a new chat's initial URL change."""
    pending = set()
    pairs = 0
    issues = []
    summary = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    if summary.get("chatWarning"):
        issues.append(summary["chatWarning"])
    transcript = (folder / "ai-transcript.md").read_text(encoding="utf-8")
    with (folder / "events.jsonl").open(encoding="utf-8") as events:
        for event in map(json.loads, events):
            if event.get("k") != "chat" or event.get("initial"):
                continue
            if not event.get("text") or event["text"] not in transcript:
                issues.append("A message is missing from the transcript")
                continue
            if event.get("partial") or event["text"].endswith("\n[…]"):
                issues.append("An answer was still being written, or too long to keep whole")
                continue
            key = event["tabId"], event["site"], event.get("frameId", 0)
            index = event["index"]
            path = event.get("conversation") or urlsplit(event.get("url", "")).path
            if event["role"] == "user" and not event.get("revision"):
                pending.add((*key, path, index))
            elif event["role"] == "assistant":
                for origin in dict.fromkeys((path, "/", "/new")):
                    prompt = (*key, origin, index - 1)
                    if prompt in pending:
                        pending.remove(prompt)
                        pairs += 1
                        break
    if not pairs:
        issues.append("No prompt got a complete answer during the session")
    if pending:
        issues.append("A prompt has no complete answer")
    return pairs, issues


def audit(folder):
    issues = []
    counts = {}

    def check(ok, message):
        if not ok:
            issues.append(message)

    def report(name):
        try:
            raw = json.loads((folder / name).read_text())
            if isinstance(raw, dict):
                return raw
        except (ValueError, OSError):
            pass
        issues.append(f"{name} is missing or can't be read")
        return {}

    def inspect(label, action):
        try:
            action()
        except Exception as exc:
            issues.append(f"{label} could not be verified ({exc})")

    meta = report("metadata.json")
    check(not (folder / "session.json").exists(), "The recording wasn't saved to its end: recover it first")
    check(not meta.get("startup_failed"), "The recording didn't start")
    check(not meta.get("metadata_rebuilt"), "The session's own details were damaged and put together again")
    check(not meta.get("recovered"), RECOVERED)
    capture = meta.get("capture") or {}
    if not isinstance(capture, dict):
        issues.append("What was to be recorded can't be read")
        capture = {}
    provider = capture.get("gaze", "tobii")
    check(provider in ("tobii", "none"), "The kind of eye tracker isn't known")
    if provider != "none":
        calibration = report("calibration.json")
        check(calibration.get("accepted") is True, "No calibration was within the limits")
        if marked_simulated(meta, calibration):
            counts["simulated sessions (excluded from participant analysis)"] = 1
            check(bool(meta.get("simulated")), "The gaze is made up, but the session isn't marked so")
            check(marked_simulated(calibration), "The session is marked as made up, but its calibration isn't")

    if not meta.get("flash_start_ns"):
        issues.append("The flash at the start wasn't recorded: the video can't be matched with the gaze")
    else:
        issues.extend(video_warnings(folder, meta))
    details = report("studygaze-study.json") if (folder / "studygaze-study.json").exists() else {}
    requested = details.get("requested") or {}
    if not isinstance(requested, dict):
        issues.append("Which recorders were chosen can't be read")
        requested = {}

    def video():
        path = next(
            (
                folder / name
                for name in ("screen.mov", "screen.mp4", "screen.m4v", "screen.mkv")
                if (folder / name).is_file()
            ),
            None,
        )
        if not path:
            issues.append("The screen video is missing")
            return
        stream = cv2.VideoCapture(str(path))
        try:
            n = int(stream.get(cv2.CAP_PROP_FRAME_COUNT))
            counts["video frames"] = n
            if n <= 0:
                issues.append("The screen video is damaged and can't be opened")
                return
            if (folder / "video_chunks").exists():
                info = report("video_chunks/published.json")
                check(info.get("frames") == n, "The video holds another number of pictures than were recorded")
                check(
                    info.get("bytes") == path.stat().st_size, "The video file has another size than when it was saved"
                )

            # Variable frame rate videos can overshoot the final frame on a random seek.
            for pos in (0, n // 2, int(n * 0.9)):
                stream.set(cv2.CAP_PROP_POS_FRAMES, pos)
                ok, frame = stream.read()
                check(ok and frame is not None, f"The video can't be read at picture {pos}")
                if ok and pos == 0 and meta.get("display_px"):
                    size = tuple(meta["display_px"])
                    if "video" in capture:
                        size = expected_dimensions(*size, capture["video"])
                    check(frame.shape[1::-1] == size, "The video has another size than was chosen")
        finally:
            stream.release()

    def gaze():
        summary = report("gaze/summary.json") if (folder / "gaze/summary.json").exists() else {}
        issues.extend(early_end_warnings(folder / "gaze", meta.get("ended_unix_ms")))
        with h5py.File(folder / "gaze/gaze.h5", "r") as f:
            n = len(f["system_time_stamp"])
            counts["gaze samples"] = n
            if not n:
                issues.append("No gaze samples were saved")
                return
            check(
                not summary or n == summary.get("n_samples"),
                "The gaze file holds another number of samples than the recorder counted",
            )
            ordered, n_valid, last, first = True, 0, None, None
            per_n, per_lost, steps = np.zeros(0, np.int64), np.zeros(0, np.int64), []
            for part in parts(n):  # a block at a time: an 8-hour session at 1200 Hz has 35 million samples
                ts = f["system_time_stamp"][part].astype(np.int64, copy=False)
                ordered = ordered and bool(np.all(np.diff(ts) > 0)) and (last is None or ts[0] > last)
                first = int(ts[0]) if first is None else first
                last = ts[-1]
                if len(ts) > 1:
                    steps.append(float(np.median(np.diff(ts))))
                valid = np.zeros(len(ts), dtype=bool)
                for eye in ("left", "right"):
                    prefix = eye + "_gaze_point_"
                    good = f[prefix + "valid"][part].astype(bool)
                    for axis in "xy":
                        good &= np.isfinite(f[prefix + "on_display_area_" + axis][part])
                    valid |= good
                n_valid += int(valid.sum())
                window = np.maximum(ts - first, 0) // WINDOW_US
                size = max(len(per_n), int(window.max()) + 1)
                per_n, per_lost = np.pad(per_n, (0, size - len(per_n))), np.pad(per_lost, (0, size - len(per_lost)))
                per_n += np.bincount(window, minlength=size)
                per_lost += np.bincount(window[~valid], minlength=size)
            check(ordered, "The gaze samples aren't in the order of time")
            counts["valid gaze samples"] = n_valid
            check(n_valid > 0, "The tracker never found an eye")
            limit = meta.get("config", {}).get("quality", {}).get("max_data_loss_pct")
            if limit is not None and n:
                check(100 * (1 - n_valid / n) <= limit, "More gaze was lost than the limit allows")
            rate = (meta.get("device") or {}).get("frequency_hz")
            rate = rate if isinstance(rate, int | float) and not isinstance(rate, bool) and rate > 0 else None
            step_us = 1e6 / rate if rate else float(np.median(steps)) if steps else None
            windows = loss_windows(per_n, per_lost, int(last) - first, step_us) if n and step_us else []
            if len(windows) > 1:  # with one window, the session's own figure says it
                start, end, worst = max(windows, key=lambda w: w[2])
                when = f"{_minutes(start)} to {_minutes(end)} min after the first sample"
                key = f"% of samples lost (no valid eye, or never received) in the worst five minutes ({when})"
                counts[key] = round(worst, 1)
                if limit is not None:
                    over = sum(w[2] > limit for w in windows)
                    counts[f"of the {len(windows)} five-minute windows lost more than {limit:g}% of their samples"] = (
                        over
                    )

    markers = {}
    sources = Counter()  # the timeline's rows

    def timeline():
        if not (folder / "derived/timeline.csv").is_file():
            issues.append("The list of events (derived/timeline.csv) is missing")
            return
        with (folder / "derived/timeline.csv").open(newline="") as stream:
            for row in csv.DictReader(stream):
                timestamp = float(row["unix_ms"])
                if row["source"] == "event" and row.get("kind") in ("SYNC_MARKER_START", "SYNC_MARKER_END"):
                    markers[row["kind"]] = timestamp
                if not (row.get("kind") or "").startswith(("ide_layout", "suggestion_")):  # counted from their own logs
                    sources[row["source"]] += 1
        counts.update({SOURCES.get(name, f"events from {name}"): n for name, n in sources.items()})
        check(sources["foreground"], "It isn't recorded which app was in front")
        if requested.get("browser") and (folder / "browser/events.jsonl").is_file():
            check(sources["browser"], "The browser recorded nothing")
        if meta.get("codegrits_enabled") or requested.get("codegrits"):
            root = (folder / "codegrits_raw").resolve()
            manifest = report("codegrits_raw/manifest.json")
            if not manifest:
                issues.append("CodeGRITS's files are missing")
                return
            check(sources["ide"], "The IDE recorded nothing")
            check(sources["codegrits_gaze"], "CodeGRITS recorded no gaze")
            if sources["codegrits_gaze"]:
                check(report("derived/alignment_report.json").get("within_tolerance"), NOT_ALIGNED)
            for name, digest in manifest.items():
                target = (root / name).resolve()
                if (
                    not target.is_relative_to(root)
                    or not target.is_file()
                    or hashlib.sha256(target.read_bytes()).hexdigest() != digest
                ):
                    issues.append("A CodeGRITS file was changed after it was saved")
                    break

    def code_lines():
        """The height of a code line and the accuracy after calibration in line heights: a line-level analysis needs
        accuracy well under half a line, since gaze beyond that lands on the next line."""
        from studytrace.codegrits_io import line_degrees
        from studytrace.gaze_io import viewing_distance

        lines = report("derived/alignment_report.json").get("code_lines")
        if not isinstance(lines, dict) or not isinstance(lines.get("height_pt"), (int, float)):
            return
        counts["pt per code line"] = lines["height_pt"]
        measured = viewing_distance(folder / "gaze/gaze.h5") or {}
        entered = meta.get("viewing_distance_cm")
        distance = measured.get("median_mm") or (entered * 10 if isinstance(entered, (int, float)) else None)
        area = (calibration.get("display") or {}).get("tracker_stored_area_mm") or []
        degrees = line_degrees(lines, area[1] if len(area) == 2 else None, distance)
        if degrees is None:
            return
        counts["degrees per code line at the eyes' distance"] = round(degrees, 2)
        accuracy = [(calibration.get(eye) or {}).get("accuracy_deg") for eye in ("left", "right")]
        accuracy = [a for a in accuracy if isinstance(a, (int, float))]
        if accuracy:
            counts["line heights: accuracy after calibration (mean of the eyes)"] = round(
                sum(accuracy) / len(accuracy) / degrees, 2
            )

    def ide_layout():
        """Where IntelliJ's editors and tool windows were, which the StudyTrace bridge reports from 0.4.0 (and what
        covers them from 0.5.0): an empty log means the installed bridge is older, or IntelliJ never answered."""
        from studytrace.foreground import ide_layouts

        path = folder / "ide_layout.jsonl"
        if not path.exists():  # a session from before the log, or without an IDE named in the config
            return
        known = [row for row in ide_layouts(path) if row["areas"] is not None]
        if known:
            counts["IDE layouts"] = len(known)
        check(
            known,
            "No IDE layout was logged, so looks at its parts can't be told apart: install the StudyTrace bridge again",
        )

    def suggestions():
        """IntelliJ's inline suggestions, which the StudyTrace bridge reports from 0.5.0: a log with no answer from the
        bridge means it is older or IntelliJ never answered; events it lost leave suggestions with no end."""
        from studytrace.suggestions import episodes, read

        path = folder / "suggestions.jsonl"
        if not path.exists():  # a session from before the log, or without an IDE named in the config
            return
        rows = read(path)
        listened = any(row.get("listening") is True for row in rows)
        check(listened, "The IDE never reported inline suggestions: install the StudyTrace bridge again")
        found = episodes(rows) if listened else []
        if listened:
            counts["inline suggestions shown"] = len(found)
        plugins = sorted({episode["plugin"] or "(unnamed)" for episode in found})
        check(
            len(plugins) < 2,
            f"Inline suggestions came from {len(plugins)} plugins ({', '.join(plugins)}): turn off those the study "
            "does not look at (the IDE's own: disable the Full Line Code Completion plugin under Settings > Plugins), or "
            "analyse derived/suggestions.csv by plugin",
        )
        lost = [row["dropped"] for row in rows if "dropped" in row]
        counted = sum(n for n in lost if n is not None)
        number = f"{counted:,}" + (" or more" if None in lost else "") if counted else "some"
        check(not lost, f"The bridge lost {number} inline-suggestion events: suggestions shown then have no end")
        rejected = sum(row.get("rejected", 0) for row in rows)
        check(not rejected, f"{rejected:,} inline-suggestion events were of a shape StudyTrace does not know")

    def windows():
        """The windows on the participant display, which give each fixation the app under it: an empty log means the
        window list could never be read, or no display fit ``display.name``."""
        from studytrace.foreground import window_logs

        path = folder / "windows.jsonl"
        if not path.exists():  # a session from before the log
            return
        known = [row for row in window_logs(path) if row["windows"] is not None]
        if known:
            counts["window layouts on the participant display"] = len(known)
        check(
            known,
            "No windows were logged on the participant's display, so looks can't be told apart by app: check display.name",
        )

    def pupil():
        """The pupil while recording beside the pupil at the validation: a pupil-based tracker reports gaze shifted
        when the pupil changes size, so a validation says less about gaze recorded with a much larger or smaller one.
        The same holds between the apps of a task: in P44 the pupil was a median 1.12 mm smaller with Chrome in front
        than with IntelliJ (0.80 to 1.42 mm in each of the 7 five-minute windows that had both), so gaze on the chat
        and on the code were shifted by different amounts."""
        from studytrace.accuracy_check import PUPIL_GAP_MM
        from studytrace.gaze_io import pupil_diameter, session_app_pupils

        h5 = folder / "gaze/gaze.h5"
        measured = pupil_diameter(h5) if h5.is_file() else None  # a missing file is the gaze check's to report
        if not measured:
            return
        counts["mm pupil diameter while recording, median (mean of the eyes)"] = measured["median_mm"]
        counts["mm pupil diameter while recording, spread of the middle 90%"] = round(
            measured["p95_mm"] - measured["p5_mm"], 2
        )
        if isinstance(calibration.get("pupil_mm"), (int, float)):
            counts["mm pupil diameter at the validation after calibration"] = calibration["pupil_mm"]
        main = session_app_pupils(folder)  # no clock pair: the gaze check and the replay report it
        for name, mm in main.items():
            counts[f"mm pupil diameter with {name} in front, median"] = mm
        if len(main) > 1:
            large, small = max(main, key=main.get), min(main, key=main.get)
            check(
                main[large] - main[small] < PUPIL_GAP_MM,
                # by about 0.4 to 0.9 deg for each mm (Culemann et al., 2026)
                f"The pupil was {main[large] - main[small]:.1f} mm larger with {large} in front than with {small}, so gaze "
                "on the two is shifted by different amounts. Give both the same appearance, dark or light",
            )

    def absences():
        """Each minute or more without eyes, and whether an accuracy check followed it: accuracy changes most when
        the participant leaves the desk and comes back."""
        from studytrace.accuracy_check import checks
        from studytrace.gaze_recorder import absences as read
        from studytrace.gaze_recorder import checked_after

        rows, every = read(folder / "gaze"), read(folder / "gaze", until_stop=True)
        if not every:
            return
        if rows:  # the one still running at the stop is no break: no check could follow it
            counts["times without eyes for a minute or more"] = len(rows)
            minutes = sum(r["to_unix_ms"] - r["from_unix_ms"] for r in rows) / 60000
            counts["min without eyes in those"] = round(minutes, 1)
            counts["of those followed by an accuracy check"] = checked_after(rows, checks(folder))
        spans = [
            (r["from_system_us"], r["to_system_us"])
            for r in every
            if isinstance(r.get("from_system_us"), int) and isinstance(r.get("to_system_us"), int)
        ]
        h5 = folder / "gaze/gaze.h5"
        if spans and h5.is_file():  # data loss at the desk, beside the session's own
            from studytrace.gaze_io import loss_outside

            if at_desk := loss_outside(h5, spans):
                counts["% of samples with neither eye valid, leaving out those minutes"] = at_desk["missing_pct"]

    def browser():
        if not (folder / "browser/events.jsonl").is_file():
            issues.append("The browser recorded nothing")
            return
        summary = report("browser/session.json")
        check(summary.get("endedAt") and not summary.get("error"), "The browser recording didn't finish")
        n = layouts = 0
        has_turns = False
        open_gap = False  # Chrome disconnected and has not come back yet; pages keep their events meanwhile
        with (folder / "browser/events.jsonl").open() as stream:
            for line in stream:
                row = json.loads(line)
                if row.get("k") == "chat" and not row.get("initial"):
                    has_turns = True
                if row.get("k"):
                    n += 1
                layouts += row.get("k") == "layout" and ("doc" not in row or "chat" in row)
                if row.get("kind") == "gap":
                    check(
                        row.get("reason") == "extension-disconnected",
                        "Chrome was disconnected for a while: what happened in the browser then is missing",
                    )
                    open_gap = True
                elif row.get("kind") == "resumed":
                    open_gap = False
        check(not open_gap, "Chrome was disconnected for a while: what happened in the browser then is missing")
        check(
            n and n == summary.get("events"), "The browser recording holds another number of events than were counted"
        )
        if has_turns:

            def chat():
                pairs, problems = check_chat(folder / "browser")
                counts["new complete AI exchanges"] = pairs
                issues.extend(problems)

            inspect("AI transcript", chat)
            # StudyBrowser 0.5.0 sends where the chat was on the page, from which fixations get its parts
            counts["chat layouts"] = layouts
            check(
                layouts,
                "Where the AI's answers were on the page wasn't recorded, so looks at them can't be told apart: "
                "reload StudyBrowser in Chrome",
            )
        if summary.get("chatWarning"):
            issues.append(str(summary["chatWarning"]))
        if len(markers) == 2 and summary.get("startedAt") and summary.get("endedAt"):

            def coverage():
                start, end = [unix_ms(summary[k]) for k in ("startedAt", "endedAt")]
                first, last = markers["SYNC_MARKER_START"], markers["SYNC_MARKER_END"]
                if meta.get("recorders_ready_unix_ms"):
                    ready, stop = [unix_ms(summary[k]) for k in ("readyAt", "stopRequestedAt")]
                    check(start <= ready <= first, "Chrome was ready only after the session began")
                    check(
                        first <= meta["recorders_ready_unix_ms"] <= stop <= end,
                        "The recorders' start and stop times contradict each other",
                    )
                    counts["ms with recorders ready before Stop"] = round(stop - meta["recorders_ready_unix_ms"])
                counts["ms from start marker to browser start"] = round(start - first)
                counts["ms from browser stop to end marker"] = round(last - end)
                check(min(end, last) > max(first, start), "The browser was recorded at another time than the session")

            inspect("Browser timing", coverage)
        if requested.get("replay") or summary.get("replayEvents"):
            with (folder / "browser/rrweb.jsonl").open() as stream:
                full = n = 0
                for line in stream:
                    full += int(json.loads(line)["event"]["type"] == 2)
                    n += 1
            counts["DOM events"] = n
            check(
                full and n == summary.get("replayEvents") and not summary.get("replayError"),
                "The page replay is incomplete",
            )
            check((folder / "browser/replay.html").stat().st_size, "The page replay is empty")

    def plugins():
        from studytrace.plugins import plugin_warnings

        issues.extend(plugin_warnings(folder))

    inspect("Video", video)
    if provider != "none":
        inspect("Gaze", gaze)
        inspect("Windows", windows)
    inspect("Timeline", timeline)
    if provider != "none":
        from studytrace.accuracy_check import checks

        if done := checks(folder):
            counts["accuracy checks during recording"] = len(done)
        inspect("Pupil", pupil)
        inspect("Absences", absences)
    if provider != "none" and (meta.get("codegrits_enabled") or requested.get("codegrits")):
        inspect("Code lines", code_lines)
        inspect("IDE layout", ide_layout)
        inspect("Inline suggestions", suggestions)
    inspect("Plugins", plugins)
    if requested.get("browser") or (folder / "browser").exists():
        inspect("Browser", browser)
    return counts, list(dict.fromkeys(issues))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    counts, issues = audit(parser.parse_args().session)
    for name, count in counts.items():
        print(f"{count:,} {name}")
    for issue in issues:
        print(f"WARNING: {issue}")
    raise SystemExit(2 if issues else 0)
