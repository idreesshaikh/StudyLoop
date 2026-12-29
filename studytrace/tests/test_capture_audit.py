import json

import h5py
import numpy as np
import pytest

from studytrace import gaze_io
from studytrace.agent_transcripts import NOTHING
from studytrace.check_capture import audit, check_chat


def test_audit_missing_streams(tmp_path):
    before = list(tmp_path.iterdir())
    counts, issues = audit(tmp_path)
    assert not counts and len(issues) >= 5
    assert "The screen video is missing" in issues
    assert list(tmp_path.iterdir()) == before


def test_screen_only_downscale_and_optional_plugins(tmp_path):
    import json

    import cv2
    import numpy as np

    metadata = {
        "created_unix_ms": 1000,
        "ended_unix_ms": 2000,
        "flash_start_ns": [1],
        "flash_end_ns": [2],
        "display_px": [2560, 1440],
        "capture": {"gaze": "none", "video": "720p"},
    }
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps(metadata))
    (tmp_path / "derived").mkdir()
    (tmp_path / "derived/timeline.csv").write_text(
        "unix_ms,source,kind,detail,time_basis\n1500,foreground,app,IDE,wall_clock\n"
        "1600,foreground,ide_layout,editor,wall_clock\n"  # where IntelliJ's panels were: not an app row
        "1700,foreground,suggestion_show,com.github.copilot,wall_clock\n"  # nor an inline suggestion
    )
    writer = cv2.VideoWriter(str(tmp_path / "screen.mov"), cv2.VideoWriter_fourcc(*"mp4v"), 30, (1280, 720))
    assert writer.isOpened()
    for _ in range(10):
        writer.write(np.zeros((720, 1280, 3), np.uint8))
    writer.release()
    counts, issues = audit(tmp_path)
    assert not issues
    assert counts == {"video frames": 10, "changes of the app in front": 1}
    # One interruption is one line, though the flash at the end is missing too.
    meta.write_text(json.dumps({**metadata, "recovered": True, "flash_end_ns": None}))
    assert audit(tmp_path)[1] == ["The recording was interrupted and recovered: look through it before you use it"]
    metadata.update(vscode_enabled=True, agents_enabled=True)
    metadata["capture"]["video"] = "1080p"
    meta.write_text(json.dumps(metadata))
    _, issues = audit(tmp_path)
    assert "The video has another size than was chosen" in issues
    assert issues.count("VS Code recorded nothing") == issues.count(NOTHING) == 1
    metadata.update(codegrits_enabled=True)
    meta.write_text(json.dumps(metadata))
    assert [issue for issue in audit(tmp_path)[1] if "CodeGRITS" in issue] == ["CodeGRITS's files are missing"]


def test_chrome_readiness_boundaries(tmp_path):
    import json

    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "none"}, "recorders_ready_unix_ms": 2000}))
    (tmp_path / "derived").mkdir()
    (tmp_path / "derived/timeline.csv").write_text(
        "unix_ms,source,kind\n1000,event,SYNC_MARKER_START\n5000,event,SYNC_MARKER_END\n"
    )
    folder = tmp_path / "browser"
    folder.mkdir()
    (folder / "events.jsonl").write_text('{"k":"nav"}\n')
    summary = dict(
        events=1,
        startedAt="1970-01-01T00:00:00Z",
        readyAt="1970-01-01T00:00:01Z",
        stopRequestedAt="1970-01-01T00:00:04Z",
        endedAt="1970-01-01T00:00:05Z",
    )
    (folder / "session.json").write_text(json.dumps(summary))
    assert audit(tmp_path)[0]["ms with recorders ready before Stop"] == 2000
    summary["readyAt"] = "1970-01-01T00:00:02Z"
    (folder / "session.json").write_text(json.dumps(summary))
    assert "Chrome was ready only after the session began" in audit(tmp_path)[1]


def test_a_chat_without_its_layout_is_reported(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "none"}}))
    folder = tmp_path / "browser"
    folder.mkdir()
    turn = {"k": "chat", "t": 1000, "role": "user", "site": "chatgpt", "index": 0, "text": "why?"}
    (folder / "events.jsonl").write_text(json.dumps(turn) + "\n")
    (folder / "session.json").write_text(json.dumps({"events": 1, "endedAt": "1970-01-01T00:00:05Z"}))
    message = (
        "Where the AI's answers were on the page wasn't recorded, so looks at them can't be told apart: "
        "reload StudyBrowser in Chrome"
    )
    counts, issues = audit(tmp_path)
    assert message in issues and counts["chat layouts"] == 0
    layout = {"k": "layout", "t": 1001, "win": [0, 0, 800, 600], "view": [800, 500], "boxes": []}
    (folder / "events.jsonl").write_text(json.dumps(turn) + "\n" + json.dumps(layout) + "\n")
    (folder / "session.json").write_text(json.dumps({"events": 2, "endedAt": "1970-01-01T00:00:05Z"}))
    counts, issues = audit(tmp_path)
    assert message not in issues and counts["chat layouts"] == 1


@pytest.mark.parametrize("chunk", [4, 1 << 18])
def test_audit_reads_gaze_a_block_at_a_time(tmp_path, monkeypatch, chunk):
    """Counts and the order check are the same whatever the block size, also for a step back where a block starts."""
    monkeypatch.setattr(gaze_io, "CHUNK", chunk)
    (tmp_path / "gaze").mkdir()
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    (tmp_path / "calibration.json").write_text(json.dumps({"accepted": True}))
    (tmp_path / "gaze" / "summary.json").write_text(json.dumps({"n_samples": 12, "status": "complete"}))
    stamps = np.arange(12, dtype=np.int64) * 1_000

    def write(stamps):
        with h5py.File(tmp_path / "gaze" / "gaze.h5", "w") as f:
            f["system_time_stamp"] = stamps
            for eye, valid in (("left", np.arange(12) % 3 == 0), ("right", np.arange(12) % 4 == 0)):
                f[f"{eye}_gaze_point_valid"] = valid
                f[f"{eye}_gaze_point_on_display_area_x"] = np.full(12, 0.5, np.float32)
                f[f"{eye}_gaze_point_on_display_area_y"] = np.where(np.arange(12) == 9, np.nan, 0.5).astype(np.float32)

    write(stamps)
    counts, issues = audit(tmp_path)
    assert counts["gaze samples"] == 12 and counts["valid gaze samples"] == 5  # 0, 3, 4, 6, 8 (9 is NaN)
    assert (
        "The gaze samples aren't in the order of time" not in issues and "The tracker never found an eye" not in issues
    )
    stamps[4] = stamps[3]  # the first sample of the second block when blocks hold 4
    write(stamps)
    assert "The gaze samples aren't in the order of time" in audit(tmp_path)[1]


def test_audit_gives_the_code_line_height_in_degrees_and_the_accuracy_in_lines(tmp_path, monkeypatch):
    """P44's figures: 24 pt lines on a 1440-pt-high screen whose active area is 336.2 mm high, at 54.4 cm."""
    (tmp_path / "gaze").mkdir()
    (tmp_path / "derived").mkdir()
    (tmp_path / "metadata.json").write_text(
        json.dumps({"capture": {"gaze": "tobii"}, "codegrits_enabled": True, "viewing_distance_cm": 70})
    )
    calibration = {
        "accepted": True,
        "display": {"tracker_stored_area_mm": [597.7, 336.2]},
        "left": {"accuracy_deg": 0.43},
        "right": {"accuracy_deg": 0.70},
    }
    (tmp_path / "calibration.json").write_text(json.dumps(calibration))
    with h5py.File(tmp_path / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = np.arange(3, dtype=np.int64)
    lines = {"height_pt": 24.0, "share": 0.93, "stretches": 899, "screen_pt": [2560, 1440]}
    (tmp_path / "derived" / "alignment_report.json").write_text(json.dumps({"code_lines": lines}))

    monkeypatch.setattr(gaze_io, "viewing_distance", lambda h5: {"median_mm": 544})
    counts = audit(tmp_path)[0]
    assert counts["pt per code line"] == 24.0
    assert counts["degrees per code line at the eyes' distance"] == 0.59
    assert counts["line heights: accuracy after calibration (mean of the eyes)"] == 0.96  # 0.565 / 0.590

    monkeypatch.setattr(gaze_io, "viewing_distance", lambda h5: None)  # no eye positions: the entered 70 cm
    assert audit(tmp_path)[0]["degrees per code line at the eyes' distance"] == 0.46

    (tmp_path / "derived" / "alignment_report.json").write_text(json.dumps({"code_lines": None}))
    assert not any("code line" in name for name in audit(tmp_path)[0])

    # IntelliJ's layout: nothing said for a session from before its log, a warning when the bridge never answered.
    empty = "No IDE layout was logged, so looks at its parts can't be told apart: install the StudyTrace bridge again"
    assert empty not in audit(tmp_path)[1]
    (tmp_path / "ide_layout.jsonl").write_text("")
    assert empty in audit(tmp_path)[1]
    layout = {"unix_ms": 1, "screen": [0, 0, 10, 10], "frame": [0, 0, 10, 10], "areas": []}
    (tmp_path / "ide_layout.jsonl").write_text(json.dumps(layout) + "\n" + json.dumps({"unix_ms": 2, "areas": None}))
    counts, issues = audit(tmp_path)
    assert counts["IDE layouts"] == 1 and empty not in issues

    # IntelliJ's inline suggestions: likewise, and a warning for events the bridge lost or StudyTrace could not read.
    deaf = "The IDE never reported inline suggestions: install the StudyTrace bridge again"
    assert deaf not in audit(tmp_path)[1]
    (tmp_path / "suggestions.jsonl").write_text("")
    assert deaf in audit(tmp_path)[1]
    (tmp_path / "suggestions.jsonl").write_text(json.dumps({"unix_ms": 1, "listening": False}) + "\n")
    assert deaf in audit(tmp_path)[1]
    log = [
        {"unix_ms": 1, "listening": True},
        {"unix_ms": 2, "event": "show", "plugin": "com.github.copilot"},
        {"unix_ms": 3, "event": "hide", "reason": "SELECTED"},
        {"unix_ms": 4, "dropped": 1200},
        {"unix_ms": 4, "rejected": 2},
        {"unix_ms": 5, "event": "show", "plugin": "com.github.copilot"},
    ]
    (tmp_path / "suggestions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in log))
    counts, issues = audit(tmp_path)
    assert counts["inline suggestions shown"] == 2 and deaf not in issues
    assert "The bridge lost 1,200 inline-suggestion events: suggestions shown then have no end" in issues
    assert "2 inline-suggestion events were of a shape StudyTrace does not know" in issues
    assert not any("plugins" in issue for issue in issues)
    log += [
        {"unix_ms": 6, "dropped": None},  # some lost before the bridge first answered: how many is not known
        {"unix_ms": 7, "editor": 2, "event": "show", "plugin": "org.jetbrains.completion.full.line"},
    ]
    (tmp_path / "suggestions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in log))
    issues = audit(tmp_path)[1]
    assert "The bridge lost 1,200 or more inline-suggestion events: suggestions shown then have no end" in issues
    assert (
        "Inline suggestions came from 2 plugins (com.github.copilot, org.jetbrains.completion.full.line): turn off "
        "those the study does not look at (the IDE's own: disable the Full Line Code Completion plugin under "
        "Settings > Plugins), or analyse derived/suggestions.csv by plugin"
    ) in issues
    (tmp_path / "suggestions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in [log[0], log[6]]))
    assert "The bridge lost some inline-suggestion events: suggestions shown then have no end" in audit(tmp_path)[1]

    # The windows on the participant display: likewise, nothing for an older session, a warning for an empty log.
    none = (
        "No windows were logged on the participant's display, so looks can't be told apart by app: check display.name"
    )
    assert none not in audit(tmp_path)[1]
    (tmp_path / "windows.jsonl").write_text(json.dumps({"unix_ms": 1, "windows": None}) + "\n")
    assert none in audit(tmp_path)[1]
    seen = {
        "unix_ms": 2,
        "screen": [0, 0, 10, 10],
        "windows": [{"app": "Terminal", "bundle_id": "", "box": [0, 0, 5, 5]}],
    }
    (tmp_path / "windows.jsonl").write_text(json.dumps(seen) + "\n")
    counts, issues = audit(tmp_path)
    assert counts["window layouts on the participant display"] == 1 and none not in issues


def test_audit_counts_the_accuracy_checks_made_during_recording(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    assert "accuracy checks during recording" not in audit(tmp_path)[0]
    (tmp_path / "accuracy_checks.jsonl").write_text('{"check": 1}\n{"check": 2}\n')
    assert audit(tmp_path)[0]["accuracy checks during recording"] == 2


def test_audit_counts_the_absences_and_the_checks_after_them(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    (tmp_path / "gaze").mkdir()
    assert not any("without eyes" in name for name in audit(tmp_path)[0])
    spans = [(1_000_000, 1_090_000), (2_000_000, 2_180_000)]
    (tmp_path / "gaze" / "absences.jsonl").write_text(
        "".join(json.dumps({"from_unix_ms": a, "to_unix_ms": b}) + "\n" for a, b in spans)
    )
    (tmp_path / "accuracy_checks.jsonl").write_text(
        json.dumps({"shown_unix_ms": [2_200_000, 2_210_000], "left": {"accuracy_deg": 0.7}}) + "\n"
    )
    counts, issues = audit(tmp_path)[:2]
    assert counts["times without eyes for a minute or more"] == 2
    assert counts["min without eyes in those"] == 4.5
    assert counts["of those followed by an accuracy check"] == 1
    assert not any("Absences" in issue for issue in issues)
    assert not any("leaving out" in name for name in counts)  # no tracker times, no gaze.h5

    import h5py
    import numpy as np

    rows = [{"from_unix_ms": 1, "to_unix_ms": 60_001, "from_system_us": 9_000_000, "to_system_us": 40_000_000}]
    (tmp_path / "gaze" / "absences.jsonl").write_text(json.dumps(rows[0]) + "\n")
    valid = np.ones(100, bool)
    valid[10:40] = False
    valid[50] = False
    with h5py.File(tmp_path / "gaze" / "gaze.h5", "w") as f:
        f["system_time_stamp"] = np.arange(100, dtype=np.int64) * 1_000_000
        f["left_gaze_point_valid"] = f["right_gaze_point_valid"] = valid
    counts = audit(tmp_path)[0]
    assert counts["% of samples with neither eye valid, leaving out those minutes"] == round(100 / 70, 2)


def test_audit_gives_the_pupil_while_recording_beside_the_pupil_at_validation(tmp_path, monkeypatch):
    from studytrace import gaze_io

    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    (tmp_path / "calibration.json").write_text(json.dumps({"accepted": True, "pupil_mm": 3.42}))
    (tmp_path / "gaze").mkdir()
    (tmp_path / "gaze" / "gaze.h5").write_bytes(b"")
    monkeypatch.setattr(gaze_io, "pupil_diameter", lambda h5: {"median_mm": 3.74, "p5_mm": 2.73, "p95_mm": 4.77})
    counts = audit(tmp_path)[0]
    assert counts["mm pupil diameter while recording, median (mean of the eyes)"] == 3.74
    assert counts["mm pupil diameter while recording, spread of the middle 90%"] == 2.04
    assert counts["mm pupil diameter at the validation after calibration"] == 3.42
    monkeypatch.setattr(gaze_io, "pupil_diameter", lambda h5: None)  # no pupil columns
    assert not any("pupil" in name for name in audit(tmp_path)[0])


WALL0_MS, DEVICE0_US = 1_800_000_000_000, 5_000_000_000


def _pupil_h5(path, left, right=None, valid=None):
    """Samples at 10 Hz from DEVICE0_US, with these pupils in mm (both eyes measured unless ``valid`` says not)."""
    n = len(left)
    valid = np.ones(n, bool) if valid is None else valid
    with h5py.File(path, "w") as f:
        f["system_time_stamp"] = DEVICE0_US + np.arange(n, dtype=np.int64) * 100_000
        for eye, mm in (("left", left), ("right", left if right is None else right)):
            f[f"{eye}_pupil_diameter"] = np.asarray(mm, np.float32)
            f[f"{eye}_pupil_valid"] = valid


def test_the_pupil_is_measured_per_app_in_front_while_its_row_holds(tmp_path):
    class Clock:
        def device_us_to_unix_ms(self, us):
            return WALL0_MS + (us - DEVICE0_US) / 1000

    # 10 s: IntelliJ from 2 s, Chrome from 5 s, each row trusted for 3 s; the pupil is 9 mm outside both rows.
    left, right, valid = np.full(100, 9.0), np.full(100, 9.0), np.ones(100, bool)
    left[20:50], right[20:50] = 4.0, 4.2  # the mean of the eyes
    left[50:80] = right[50:80] = 3.0
    valid[60] = False  # neither pupil measured
    _pupil_h5(tmp_path / "gaze.h5", left, right, valid)
    rows = [
        {"unix_ms": WALL0_MS + 2_000, "app_name": "IntelliJ IDEA"},
        {"unix_ms": WALL0_MS + 5_000, "app_name": "Google Chrome"},
    ]
    found = gaze_io.pupil_by_app(tmp_path / "gaze.h5", Clock(), rows, 3_000)
    assert found == {"IntelliJ IDEA": {"median_mm": 4.1, "n": 30}, "Google Chrome": {"median_mm": 3.0, "n": 29}}
    assert gaze_io.pupil_by_app(tmp_path / "gaze.h5", Clock(), [], 3_000) == {}


def test_audit_warns_when_the_task_apps_keep_the_pupil_a_millimetre_apart(tmp_path, monkeypatch):
    """60 s: StudyGaze for 3 s (too short to be one of the task's apps), IntelliJ to 30 s, then Chrome."""
    monkeypatch.setattr(gaze_io, "CHUNK", 7)  # rows and apps run across blocks
    (tmp_path / "metadata.json").write_text(json.dumps({"capture": {"gaze": "tobii"}}))
    (tmp_path / "calibration.json").write_text(json.dumps({"accepted": True}))
    (tmp_path / "gaze").mkdir()
    start = {"wall_ns": WALL0_MS * 1_000_000, "device_us": DEVICE0_US, "uncertainty_ns": 0}
    (tmp_path / "gaze" / "recording_meta.json").write_text(json.dumps({"clock_start": start}))
    apps = (("StudyGaze", "com.studygaze.app", 0), ("IntelliJ IDEA", "com.jetbrains.intellij", 3_000))
    apps += (("Google Chrome", "com.google.Chrome", 30_000),)
    (tmp_path / "foreground.jsonl").write_text(
        "".join(json.dumps({"unix_ms": WALL0_MS + ms, "app_name": a, "bundle_id": b}) + "\n" for a, b, ms in apps)
    )
    for chrome, warned in ((3.4, False), (3.0, True)):
        _pupil_h5(tmp_path / "gaze" / "gaze.h5", np.r_[np.full(30, 2.0), np.full(270, 4.0), np.full(300, chrome)])
        counts, issues = audit(tmp_path)
        assert counts["mm pupil diameter with IntelliJ IDEA in front, median"] == 4.0
        assert counts["mm pupil diameter with Google Chrome in front, median"] == chrome
        assert not any("StudyGaze" in name for name in counts)
        warning = [i for i in issues if i.startswith("The pupil was")]
        assert warning == (
            [
                "The pupil was 1.0 mm larger with IntelliJ IDEA in front than with Google Chrome, so gaze on the two is "
                "shifted by different amounts. Give both the same appearance, dark or light"
            ]
            if warned
            else []
        )


def test_audit_gives_the_gaze_loss_of_the_worst_five_minutes(tmp_path, monkeypatch):
    """12 minutes at 10 Hz: 10% lost in the first five, 50% in the next, none in the last two; then a session whose
    last window is too short to count."""
    monkeypatch.setattr(gaze_io, "CHUNK", 1_000)  # windows run across blocks
    (tmp_path / "gaze").mkdir()
    meta = {"capture": {"gaze": "tobii"}, "config": {"quality": {"max_data_loss_pct": 20}}}
    (tmp_path / "metadata.json").write_text(json.dumps(meta))
    (tmp_path / "calibration.json").write_text(json.dumps({"accepted": True}))

    def write(seconds, lost):
        n = seconds * 10
        (tmp_path / "gaze" / "summary.json").write_text(json.dumps({"n_samples": n, "status": "complete"}))
        valid = ~lost(np.arange(n) / 10)
        with h5py.File(tmp_path / "gaze" / "gaze.h5", "w") as f:
            f["system_time_stamp"] = 7_000_000 + np.arange(n, dtype=np.int64) * 100_000
            for eye in ("left", "right"):
                f[f"{eye}_gaze_point_valid"] = valid
                f[f"{eye}_gaze_point_on_display_area_x"] = np.full(n, 0.5, np.float32)
                f[f"{eye}_gaze_point_on_display_area_y"] = np.full(n, 0.5, np.float32)

    worst = "% of samples lost (no valid eye, or never received) in the worst five minutes"
    write(720, lambda t: ((t < 300) & (t % 10 < 1)) | ((t >= 300) & (t < 600) & (t % 10 < 5)))
    counts, issues = audit(tmp_path)
    assert counts[worst + " (5 to 10 min after the first sample)"] == 50.0
    assert counts["of the 3 five-minute windows lost more than 20% of their samples"] == 1
    assert "More gaze was lost than the limit allows" in issues  # 1,800 of 7,200 samples: 25%

    write(630, lambda t: ((t < 300) & (t % 10 < 1)) | ((t >= 300) & (t % 10 < 5)) | (t >= 600))
    counts = audit(tmp_path)[0]
    assert counts[worst + " (5 to 10 min after the first sample)"] == 50.0  # the last 30 s, all lost, are left out
    assert counts["of the 2 five-minute windows lost more than 20% of their samples"] == 1

    write(240, lambda t: t % 10 < 5)  # one window: the session's own figure says it
    assert not any(worst in name or "five-minute" in name for name in audit(tmp_path)[0])

    # 20 minutes with no samples at all from minute 3 to 15 (the tracker unplugged): a window holds the samples the
    # tracker's rate predicts, so the outage is loss: 40% of the first window, all of the next two, none of the last.
    write(1200, lambda t: t < 0)
    with h5py.File(tmp_path / "gaze" / "gaze.h5", "a") as f:
        t = np.arange(12_000) / 10
        keep = (t < 180) | (t >= 900)
        for name in list(f):
            data = f[name][()][keep]
            del f[name]
            f[name] = data
    (tmp_path / "gaze" / "summary.json").write_text(json.dumps({"n_samples": int(keep.sum()), "status": "complete"}))
    counts = audit(tmp_path)[0]
    assert counts[worst + " (5 to 10 min after the first sample)"] == 100.0
    assert counts["of the 4 five-minute windows lost more than 20% of their samples"] == 3
    meta["device"] = {"frequency_hz": 5.0}  # the rate recorded for the tracker comes first, not the samples' step
    (tmp_path / "metadata.json").write_text(json.dumps(meta))
    counts = audit(tmp_path)[0]
    assert counts[worst + " (5 to 10 min after the first sample)"] == 100.0
    assert counts["of the 4 five-minute windows lost more than 20% of their samples"] == 2  # 3 min at 10 Hz fill 5


def test_a_prompt_counts_once_it_has_its_complete_answer(tmp_path):
    (tmp_path / "session.json").write_text("{}")
    (tmp_path / "ai-transcript.md").write_text("Question\n\nReply")
    question = dict(k="chat", role="user", text="Question", tabId=1, index=0, conversation="/", site="chatgpt")
    # The site gives a new chat its address only with the first answer.
    reply = dict(question, role="assistant", text="Reply", index=1, conversation="/c/42")

    def check(*rows):
        (tmp_path / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        return check_chat(tmp_path)

    assert check(question, reply, dict(reply, revision=1)) == (1, [])  # a regenerated answer is no second one
    for asked, answered in (
        (dict(question, initial=True), dict(reply, initial=True)),  # there before the recording
        (question, dict(reply, tabId=2)),
        (dict(question, conversation="/c/99"), reply),
        (question, dict(reply, partial=True)),
        (question, dict(reply, text="Missing")),
    ):
        pairs, issues = check(asked, answered)
        assert pairs == 0 and issues
