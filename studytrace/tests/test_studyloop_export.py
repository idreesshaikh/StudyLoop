import json
import os
import shutil
from pathlib import Path

import pytest

from studytrace.studyloop_export import _grouped, export, main


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, list):
        path.write_text("".join(json.dumps(v) + "\n" for v in value))
    else:
        path.write_text(json.dumps(value))


def _session(
    root: Path, participant: str, *, simulated=False, finished=True, study="s1", replies=(), kind="agent_turn"
):
    folder = root / participant / "S01"
    meta = {"created_unix_ms": 1_000_000, "capture": {"gaze": "tobii", "video": "1080p"}}
    meta["gaze_summary"] = {"missing_pct": 12.345, "effective_rate_hz": 59.9, "status": "complete"}
    if finished:
        meta["ended_unix_ms"] = 1_000_000 + 30 * 60_000
    if simulated:
        meta["simulated"] = "P44/S01"
    _write(folder / "metadata.json", meta)
    _write(folder / "studygaze-study.json", {"studyId": study, "condition": "socratic", "taskId": "d03"})
    _write(folder / "calibration.json", {"left": {"accuracy_deg": 0.4}, "right": {"accuracy_deg": 0.6}})
    base = {"v": 6, "sessionId": f"{participant}-S01", "participantId": participant, "condition": "socratic"}
    _write(
        folder / "agent" / "transcripts.jsonl",
        [
            dict(
                base,
                source="studytrace-agent-transcript",
                seq=i,
                ts=f"1970-01-01T00:17:0{i}.500Z",
                type=kind,
                payload={"kind": "response", "text": "participant words", "thinking": t},
            )
            for i, t in enumerate(replies)
        ],
    )
    return folder


def test_exports_rows_studyloop_can_join_and_never_text(tmp_path: Path):
    _session(tmp_path, "P001", replies=["absent", "present"])
    document, notes = export(tmp_path)
    assert document["studyId"] == "s1" and notes == []
    rows = document["rows"]
    assert [r["seq"] for r in rows if r["source"] != "metrics"] == [0, 1]
    assert rows[-1]["seq"] is None
    assert all({"sessionId", "participantId", "condition", "ts", "type", "flags", "payload"} <= set(r) for r in rows)
    assert "participant words" not in json.dumps(document)
    metrics = rows[-1]
    assert metrics["source"] == "metrics" and metrics["payload"]["durationMinutes"] == 30.0
    assert metrics["payload"]["calibrationAccuracyDeg"] == 0.5 and metrics["payload"]["gazeLossPct"] == 12.35
    assert metrics["payload"]["offDisplayMinutes"] is None  # not logged, so not claimed to be zero


def test_recorder_numbers_reach_studyloop_as_integers_and_gaps_are_counted(tmp_path: Path):
    # The event schema takes 6.0 and 2.0 as integers. StudyLoop's ingest stores them as 6 and 2, and its outcome
    # check reports any other type as a sequence or schema problem.
    folder = _session(tmp_path, "P001")
    manifest = {"contract": 1, "recorder": "studyhelp", "title": "StudyHelp", "version": "1", "captures": ["Help."]}
    _write(folder / "studyhelp" / "recorder.json", {**manifest, "content": "metadata-only", "events": ["events.jsonl"]})
    event = {"sessionId": "P001-S01", "participantId": "P001", "condition": "socratic", "source": "studyhelp"}
    event.update(v=6.0, type="help_opened", payload={"seconds": 4})
    times = ("1970-01-01T00:17:00.250Z", "1970-01-01T00:17:01.250Z", "1970-01-01T00:17:02.250Z")
    _write(
        folder / "studyhelp" / "events.jsonl", [dict(event, seq=seq, ts=ts) for seq, ts in zip((0.0, 2.0, 4), times)]
    )
    document, notes = export(tmp_path)
    rows = [r for r in document["rows"] if r["source"] == "studyhelp"]
    assert [(r["schemaVersion"], r["seq"]) for r in rows] == [(6, 0), (6, 2), (6, 4)]
    assert all(type(r["schemaVersion"]) is type(r["seq"]) is int for r in rows)
    assert "sourceSeq" not in json.dumps(document)  # seq is the source's own number, so no copy is kept
    assert notes == ["P001-S01 studyhelp has 2 sequence gaps: events are missing there"]


def test_marks_simulated_and_pilot_sessions_and_skips_unfinished(tmp_path: Path):
    _session(tmp_path, "P001", simulated=True)
    _session(tmp_path, "P002")
    _session(tmp_path, "P003", finished=False)
    document, notes = export(tmp_path, pilots={"P002"})
    marks = {r["sessionId"]: r["payload"] for r in document["rows"] if r["source"] == "metrics"}
    assert marks["P01-S01"].get("synthetic") is True and marks["P02-S01"].get("pilot") is True
    assert "P03-S01" not in marks and any("P003/S01: not finished" in n for n in notes)


def test_filters_by_study(tmp_path: Path):
    _session(tmp_path, "P001", study="a")
    _session(tmp_path, "P002", study="b")
    document, notes = export(tmp_path)
    assert document["studyId"] == "" and any("2 studies" in n for n in notes)
    assert {r["participantId"] for r in export(tmp_path, "b")[0]["rows"]} == {"P02"}


def test_legacy_simulator_detection_and_unfinished_marker(tmp_path):
    folder = _session(tmp_path, "P001", replies=["absent"])
    _write(folder / "calibration.json", {"settings": {"simulated": True}})
    assert all(r["payload"]["synthetic"] for r in export(tmp_path)[0]["rows"])
    _write(folder / "session.json", {"end_flash_attempted": True})
    assert not export(tmp_path)[0]["rows"]


def test_foreign_stale_or_damaged_turns_cannot_relabel_a_session(tmp_path):
    folder = _session(tmp_path, "P001", replies=["absent"])
    path = folder / "agent/transcripts.jsonl"
    event = json.loads(path.read_text())
    event["payload"].update(files=["/private/name"], prompt="private", extra="private", model="qwen3")
    _write(
        path,
        [
            event,
            event,
            dict(event, seq=1, participantId="P002"),
            dict(event, seq=2, ts="2026-12-22T10:00:00Z"),
            dict(event, seq=3, taskId="other"),
        ],
    )
    with path.open("ab") as stream:
        stream.write(b'{"broken":')
    document, notes = export(tmp_path)
    assert len(document["rows"]) == 2 and "skipped 5" in notes[0]
    assert "private" not in json.dumps(document)
    assert document["rows"][0]["payload"]["model"] == "qwen3"


def test_selected_session_export_preserves_methods_and_unknowns(tmp_path):
    _session(tmp_path, "P001")
    folder = _session(tmp_path, "P002")
    _write(folder / "gaze/summary.json", {"n_samples": 77, "missing_pct": 0, "effective_rate_hz": 59.97})
    _write(folder / "gaze/recording_meta.json", {"device": {"frequency_hz": 60, "serial": "private"}})
    _write(folder / "studygaze-study.json", {"studyId": "s1", "plan": {"sha256": "a" * 64, "protocolVersion": 6}})
    from studytrace.calibration import PRECISION

    _write(
        folder / "validation_post.json",
        {"accepted": False, "left": {"precision_rms_s2s_deg": 0.21}, "settings": {"precision": PRECISION}},
    )
    _write(folder / "calibration.json", {"accepted": True, "left": {"precision_rms_s2s_deg": 0.11}})  # Titta's own
    doc, notes = export(tmp_path, only=("P002", "S01"))
    assert not notes and len(doc["rows"]) == 1 and "private" not in json.dumps(doc)
    result = doc["rows"][0]["payload"]
    assert result["gazeSamples"] == 77 and result["gazeLossPct"] == 0
    assert result["gazeRateHz"] == 59.97 and result["nominalRateHz"] == 60
    assert result["validationLeftPrecisionRmsS2SDeg"] == 0.21 and result["calibrationLeftPrecisionRmsS2SDeg"] is None
    assert result["validationRightPrecisionRmsS2SDeg"] is None and result["validationAccepted"] is False
    assert result["protocolSha256"] == "a" * 64 and result["protocolVersion"] == 6


def test_rejects_relabelled_session_folder(tmp_path):
    folder = _session(tmp_path, "P001")
    _write(folder / "studygaze-study.json", {"participant": "P002"})
    doc, notes = export(tmp_path)
    assert not doc["rows"] and "conflicting" in notes[0]


def test_empty_gaze_has_no_measured_loss_or_rate(tmp_path):
    folder = _session(tmp_path, "P001")
    _write(folder / "gaze/summary.json", {"n_samples": 0, "missing_pct": 0, "effective_rate_hz": 0})
    result = export(tmp_path)[0]["rows"][0]["payload"]
    assert result["gazeSamples"] == 0 and result["gazeLossPct"] is None and result["gazeRateHz"] is None


def test_pilot_and_ai_policy_persist_without_observed_agent_events(tmp_path):
    folder = _session(tmp_path, "P001")
    plan = {
        "aiAccess": {
            "conditions": {"A": {"aiAllowed": False, "verification": ["agent-hooks"]}},
            "deviationStrategy": "itt",
        },
        "tasks": [{"id": "T", "defectSet": "D03"}],  # older plans carried a study's own fields: not exported
        "agents": {"A": {"channel": "none"}},
    }
    _write(folder / "studygaze-study.json", {"condition": "A", "taskId": "T", "role": "pilot", "plan": plan})
    doc, notes = export(tmp_path)
    payload = doc["rows"][0]["payload"]
    assert payload["pilot"] and payload["plannedAiAllowed"] is False
    assert payload["plannedDeviationStrategy"] == "itt" and "plannedDefectSet" not in payload
    assert notes == ["P001-S01: the coding agents' logs were to be checked, none was recorded"]
    assert "aiUsed" not in payload and doc["rows"][0]["condition"] == "A"


def test_an_excluded_session_carries_its_reason_and_any_other_says_nothing(tmp_path):
    _write(_session(tmp_path, "P01") / "studygaze-study.json", {"excluded": "not finished"})
    _session(tmp_path, "P02")
    marks = {row["participantId"]: row["payload"].get("excluded") for row in export(tmp_path)[0]["rows"]}
    assert marks == {"P01": "not finished", "P02": None}
    assert "excluded" not in export(tmp_path, only=("P02", "S01"))[0]["rows"][0]["payload"]


def test_corrupt_assignment_cannot_silently_admit_pilot(tmp_path):
    folder = _session(tmp_path, "P001")
    (folder / "studygaze-study.json").write_text("{")
    assert export(tmp_path)[0]["rows"] == []


def test_exports_studyloop_participant_spelling(tmp_path):
    _session(tmp_path, "P001", replies=["absent"], kind="agent_session_meta")
    _session(tmp_path, "P002")
    document, notes = export(tmp_path, pilots={"P02"})
    assert {(r["participantId"], r["sessionId"]) for r in document["rows"]} == {("P01", "P01-S01"), ("P02", "P02-S01")}
    assert notes == [] and any(r["payload"].get("pilot") for r in document["rows"] if r["participantId"] == "P02")


def test_two_spellings_of_one_session_are_exported_once(tmp_path):
    _session(tmp_path, "P001")
    _session(tmp_path, "P01")
    document, notes = export(tmp_path)
    assert {r["sessionId"] for r in document["rows"]} == {"P01-S01"}
    assert notes == ["P01/S01: another folder is also P01-S01, left out"]


@pytest.mark.parametrize(("finished", "said"), [(True, "No finished session of this study"), (False, "not finished")])
def test_an_export_without_a_session_fails_and_writes_nothing(tmp_path, monkeypatch, capsys, finished, said):
    root, out = tmp_path / "recordings", tmp_path / "out.json"
    _session(root, "P01", finished=finished)
    study = "another" if finished else "s1"
    monkeypatch.setattr("sys.argv", ["export", "--root", str(root), "--out", str(out), "--study", study])
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code and said in capsys.readouterr().err
    assert not out.exists()


def test_a_mistyped_pilot_is_an_error_and_a_session_is_found_by_either_spelling(tmp_path):
    _session(tmp_path, "P007")
    for pilot in ("P7", "p07", "P07 ", "P07\n"):
        with pytest.raises(ValueError, match="not a participant ID"):
            export(tmp_path, pilots={pilot})
    document, notes = export(tmp_path, pilots={"P09"})
    assert notes == ["pilot P09 has no sessions here: check the ID"]
    assert {r["sessionId"] for r in export(tmp_path, only=("P07", "S01"))[0]["rows"]} == {"P07-S01"}


def test_export_ignores_symlinks_non_numeric_folders_and_corrupt_browser_stats(tmp_path):
    _session(tmp_path, "P01")
    session = tmp_path / "P01" / "S01"
    outside = tmp_path / "outside.jsonl"
    outside.write_text(
        json.dumps({"ts": "1970-01-01T00:17:00.000Z", "unix_ms": 1_020_000, "on_participant_display": False}) + "\n"
    )
    (session / "foreground.jsonl").symlink_to(outside)
    _write(
        session / "browser" / "session.json",
        {"events": {"nested": "private"}, "prompts": "bad", "responses": 3},
    )
    archive = tmp_path / "archive" / "old_pilot"
    archive.mkdir(parents=True)
    _write(archive / "metadata.json", {"created_unix_ms": 1_000_000, "ended_unix_ms": 2_000_000})

    document, _ = export(tmp_path)
    assert {r["sessionId"] for r in document["rows"]} == {"P01-S01"}
    metrics = [r["payload"] for r in document["rows"] if r["source"] == "metrics"][0]
    assert metrics["offDisplayMinutes"] is None
    assert metrics["browserEvents"] is None
    assert metrics["browserPrompts"] is None
    assert metrics["browserResponses"] == 3


def test_ai_use_is_a_number_only_where_something_could_see_it(tmp_path):
    def ai(participant):
        rows = export(tmp_path, only=(participant, "S01"))[0]["rows"]
        return [rows[-1]["payload"][name] for name in ("aiPrompts", "aiMinutes")]

    for participant in ("P01", "P02", "P03"):
        folder = _session(tmp_path, participant)
        app = {"unix_ms": 1_000_000, "app_name": "Chrome", "bundle_id": "com.google.Chrome"}
        (folder / "foreground.jsonl").write_text(json.dumps(app) + "\n")
        shutil.rmtree(folder / "agent")
    assert ai("P01") == [None, None]
    (tmp_path / "P02" / "S01" / "browser").mkdir()
    (tmp_path / "P02" / "S01" / "browser" / "events.jsonl").write_text("")
    assert ai("P02") == [0, 0]
    # A chat whose place on the screen was not reported took a time nobody knows.
    _write(tmp_path / "P03" / "S01" / "browser" / "session.json", {"prompts": 1})
    chat = {"k": "chat", "t": 1_005_000, "role": "user", "site": "chatgpt"}
    (tmp_path / "P03" / "S01" / "browser" / "events.jsonl").write_text(json.dumps(chat) + "\n")
    assert ai("P03") == [1, None]


def test_malformed_numeric_inputs_do_not_crash_export(tmp_path):
    huge = _session(tmp_path / "huge", "P001")
    _write(huge / "gaze" / "summary.json", {"n_samples": 10**1000})
    document, _ = export(tmp_path / "huge")
    metrics = next(row["payload"] for row in document["rows"] if row["source"] == "metrics")
    assert metrics["gazeSamples"] is None

    infinite = _session(tmp_path / "infinite", "P001")
    (infinite / "foreground.jsonl").write_text('{"unix_ms": 1e999, "on_participant_display": false}\n')
    document, _ = export(tmp_path / "infinite")
    metrics = next(row["payload"] for row in document["rows"] if row["source"] == "metrics")
    assert metrics["offDisplayMinutes"] is None


def test_invalid_heartbeat_cannot_create_negative_off_display_time(tmp_path):
    session = _session(tmp_path, "P001")
    metadata = json.loads((session / "metadata.json").read_text())
    metadata["config"] = {"quality": {"foreground_heartbeat_s": -5}}
    (session / "metadata.json").write_text(json.dumps(metadata))
    (session / "foreground.jsonl").write_text(
        '{"unix_ms": 1000000, "on_participant_display": false}\n{"unix_ms": 1001000, "on_participant_display": true}\n'
    )
    document, _ = export(tmp_path)
    metrics = next(row["payload"] for row in document["rows"] if row["source"] == "metrics")
    assert metrics["offDisplayMinutes"] == 0.02


def test_invalid_alignment_and_session_times_do_not_abort_export(tmp_path):
    aligned = _session(tmp_path / "alignment", "P001")
    (aligned / "derived").mkdir(exist_ok=True)
    (aligned / "derived" / "alignment_report.json").write_text('{"window_offsets_ms": 5}')
    document, _ = export(tmp_path / "alignment")
    metrics = next(row["payload"] for row in document["rows"] if row["source"] == "metrics")
    assert metrics["codegritsWindowOffsetsMs"] is None

    for name, created, ended in (("huge-time", 0, 10**1000), ("out-of-range-time", 1_000_000, 10**20)):
        session = _session(tmp_path / name, "P001")
        metadata = json.loads((session / "metadata.json").read_text())
        metadata.update(created_unix_ms=created, ended_unix_ms=ended)
        (session / "metadata.json").write_text(json.dumps(metadata))
        document, notes = export(tmp_path / name)
        assert document["rows"] == []
        assert "not finished" in notes[0]


def test_metric_math_and_dataset_json_stay_finite(tmp_path):
    session = _session(tmp_path, "P001")
    calibration = json.loads((session / "calibration.json").read_text())
    calibration["left"]["accuracy_deg"] = 1e308
    calibration["right"]["accuracy_deg"] = 1e308
    (session / "calibration.json").write_text(json.dumps(calibration))
    document, _ = export(tmp_path)
    metrics = next(row["payload"] for row in document["rows"] if row["source"] == "metrics")
    assert metrics["calibrationAccuracyDeg"] == 1e308
    json.dumps(document, allow_nan=False)


def test_unsafe_sequence_numbers_are_not_exported(tmp_path):
    session = _session(tmp_path, "P001", replies=["absent"])
    path = session / "agent" / "transcripts.jsonl"
    row = json.loads(path.read_text())
    row["seq"] = 2**53
    path.write_text(json.dumps(row) + "\n")
    document, notes = export(tmp_path)
    assert not [row for row in document["rows"] if row["source"] == "studytrace-agent-transcript"]
    assert "skipped 1" in notes[0]


def test_the_measured_viewing_distance_goes_beside_the_entered_one(tmp_path: Path):
    import h5py
    import numpy as np

    folder = _session(tmp_path, "P01")
    n, angle = 50, np.arange(50) * 2.4
    (folder / "gaze").mkdir()
    with h5py.File(folder / "gaze" / "gaze.h5", "w") as f:  # eyes 612.5 mm before a screen at z = 0
        f["system_time_stamp"] = np.arange(n, dtype=np.int64) * 16_667
        for eye in ("left", "right"):
            for axis, wave in (("x", np.cos), ("y", np.sin)):
                f[f"{eye}_gaze_origin_in_user_coordinates_{axis}"] = np.zeros(n, np.float32)
                f[f"{eye}_gaze_point_in_user_coordinates_{axis}"] = (250.0 * wave(angle)).astype(np.float32)
            f[f"{eye}_gaze_origin_in_user_coordinates_z"] = np.full(n, 612.5, np.float32)
            f[f"{eye}_gaze_point_in_user_coordinates_z"] = np.zeros(n, np.float32)
            f[f"{eye}_gaze_origin_valid"] = np.ones(n, bool)
            f[f"{eye}_gaze_point_valid"] = np.ones(n, bool)
    doc, _ = export(tmp_path)
    assert doc["rows"][-1]["payload"]["measuredViewingDistanceCm"] == 61.2  # whole millimetres, rounded down
    (folder / "gaze" / "gaze.h5").write_bytes(b"not HDF5")
    doc, _ = export(tmp_path)
    assert doc["rows"][-1]["payload"]["measuredViewingDistanceCm"] is None


def test_accuracy_checks_during_recording_are_counted_with_the_largest_accuracy(tmp_path):
    folder = _session(tmp_path, "P01")
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert payload["accuracyChecks"] == 0 and payload["accuracyCheckMaxDeg"] is None
    checks = [
        {"check": 1, "left": {"accuracy_deg": 0.5}, "right": {"accuracy_deg": 0.7}},
        {"check": 2, "left": {"accuracy_deg": 0.9}, "right": None},
        {"check": 3, "left": None, "right": None},
    ]
    (folder / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks))
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert payload["accuracyChecks"] == 3 and payload["accuracyCheckMaxDeg"] == 0.9


def test_minutes_without_eyes_are_exported_only_where_the_recorder_logged_them(tmp_path):
    folder = _session(tmp_path, "P01")
    keys = ("absences", "absenceMinutes", "absencesFollowedByCheck", "gazeLossAtDeskPct")
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert [payload[key] for key in keys] == [None] * 4  # not logged: unknown, not zero
    (folder / "gaze").mkdir(exist_ok=True)
    (folder / "gaze" / "status.json").write_text(json.dumps({"away": {"n": 0}}))
    assert [export(tmp_path)[0]["rows"][-1]["payload"][key] for key in keys] == [0, 0, 0, None]
    rows = [{"from_unix_ms": 1_000_000, "to_unix_ms": 1_150_000}, {"from_unix_ms": 2_000_000, "to_unix_ms": 2_090_000}]
    (folder / "gaze" / "absences.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (folder / "accuracy_checks.jsonl").write_text(
        json.dumps({"check": 1, "shown_unix_ms": [1_200_000, 1_210_000], "left": {"accuracy_deg": 0.7}}) + "\n"
    )
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert [payload[key] for key in keys] == [2, 4.0, 1, None]  # no tracker times: no loss at the desk


def test_fixation_metrics_come_from_the_fixation_report_and_are_null_without_one(tmp_path):
    folder = _session(tmp_path, "P01")
    keys = (
        "fixations",
        "fixationMedianMs",
        "fixationTimePct",
        "taskPrecisionRmsS2SDeg",
        "codeLineFixationPct",
        "ideAreaSeconds",
        "ideAreaSwitches",
        "appFixationSeconds",
        "appSwitches",
        "suggestionsShown",
        "suggestionsLookedAtPct",
        "suggestionOutcomes",
        "suggestionPlugins",
        "suggestionDwellMedianMs",
        "chatAreaSeconds",
        "chatAnswerDwellMedianMs",
        "pageMinutes",
        "pagePartSeconds",
        "pagePartsShownPct",
        "pagePartsLookedAtPct",
    )
    result, notes = export(tmp_path)
    assert [result["rows"][-1]["payload"][key] for key in keys] == [None] * 20
    assert not any("fixations" in note for note in notes)  # no gaze recorded: nothing to classify
    (folder / "gaze").mkdir()
    (folder / "gaze" / "gaze.h5").write_bytes(b"")
    notes = export(tmp_path)[1]
    assert "P01-S01 has no fixations: run `studytrace fixations P01 S01` and export again to include them" in notes
    report = {
        "fixations": 4629,
        "median_duration_ms": 216.3,
        "median_rms_deg": 0.418,
        "share_of_time_fixating": 0.452,
        "warnings": ["a stretch was given up"],
        "code": {
            "fixations": {"on_code": 1213, "off_code": 1327, "other_app_in_front": 1503, "no_codegrits_gaze": 586}
        },
        "ide_areas": {
            "seconds": {"editor": 301.5, "tool:Terminal": 12.25, "bad": "x", "nan": float("nan")},
            "switches": {"editor > tool:Terminal": 3},
        },
        "apps": {
            "seconds": {"IntelliJ IDEA": 400.5, "Google Chrome": 100.0},
            "switches": {"IntelliJ IDEA > Google Chrome": 12, "Google Chrome > IntelliJ IDEA": 11, "bad": None},
        },
        "suggestions": {
            "shown": 140,
            "visible": 90,
            "looked_at": 45,
            "not_looked_at": 30,
            "unknown": 15,
            "outcomes_looked_at": {"rejected_passive": 32, "accepted": 10, "rejected_active": 3},
            "plugins": {"com.github.copilot": 140},
            "median_dwell_ms": 900,
        },
        "chat_areas": {"seconds": {"answer": 61.2, "code": 20.5, "bad": "x"}, "median_answer_dwell_ms": 4100},
        "page_parts": {
            "seconds": {"text": 200.0, "code": 90.0, "page": 10.0, "browser": 7.0, "unknown": 3.0},
            "parts": 80,
            "shown": 60,
            "looked_at": 36,
        },
    }
    _write(folder / "derived" / "fixations.json", report)
    result, notes = export(tmp_path)
    assert [result["rows"][-1]["payload"][key] for key in keys] == [None] * 20  # the report without its fixations
    assert "P01-S01 has no fixations: run `studytrace fixations P01 S01` and export again to include them" in notes
    (folder / "derived" / "fixations.csv").write_text("start_system_us\n")
    result, notes = export(tmp_path)
    payload = result["rows"][-1]["payload"]
    assert [payload[key] for key in keys] == [
        4629,
        216.3,
        45.2,
        0.418,
        47.8,  # 1,213 of the 2,540 fixations CodeGRITS placed with IntelliJ in front
        {"editor": 301.5, "tool:Terminal": 12.25},
        {"editor > tool:Terminal": 3},
        {"IntelliJ IDEA": 400.5, "Google Chrome": 100.0},
        {"IntelliJ IDEA > Google Chrome": 12, "Google Chrome > IntelliJ IDEA": 11},
        140,
        60.0,  # 45 of the 75 visible for 250 ms or more that could be told
        {"rejected_passive": 32, "accepted": 10, "rejected_active": 3},
        {"com.github.copilot": 140},
        900,
        {"answer": 61.2, "code": 20.5},
        4100,
        5.0,  # not the browser's own toolbar
        {"text": 200.0, "code": 90.0, "page": 10.0},
        75.0,
        45.0,
    ]
    assert "P01-S01: derived/fixations.json has warnings, read them before using the fixation metrics" in notes

    report["code"]["fixations"]["line_covered"] = 160  # lines under a tool window, popup or suggestion: not looked at
    _write(folder / "derived" / "fixations.json", report)
    assert export(tmp_path)[0]["rows"][-1]["payload"]["codeLineFixationPct"] == 44.9  # 1,213 of 2,700
    report.update(code={"fixations": {"on_code": 0, "off_code": 0}}, ide_areas={"seconds": {}}, fixations=True, apps=[])
    report.update(suggestions={"shown": 3, "looked_at": 0, "not_looked_at": 0, "outcomes_looked_at": {}})
    _write(folder / "derived" / "fixations.json", report)
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert payload["fixations"] is None and payload["codeLineFixationPct"] is None and payload["ideAreaSeconds"] is None
    assert (
        payload["appFixationSeconds"] is None and payload["appSwitches"] is None and payload["ideAreaSwitches"] is None
    )
    assert payload["suggestionsShown"] == 3 and payload["suggestionsLookedAtPct"] is None
    assert payload["suggestionOutcomes"] is None and payload["suggestionDwellMedianMs"] is None
    assert payload["suggestionPlugins"] is None
    assert payload["chatAreaSeconds"] == {"answer": 61.2, "code": 20.5}
    report["chat_areas"] = {"seconds": {}, "median_answer_dwell_ms": None}
    _write(folder / "derived" / "fixations.json", report)
    payload = export(tmp_path)[0]["rows"][-1]["payload"]
    assert payload["chatAreaSeconds"] is None and payload["chatAnswerDwellMedianMs"] is None


def test_the_export_says_when_fixations_were_detected_before_codegrits_was_aligned(tmp_path):
    folder = _session(tmp_path, "P01")
    (folder / "derived").mkdir(exist_ok=True)
    (folder / "derived" / "fixations.csv").write_text("start_system_us\n")
    report = {"fixations": 10, "code": {"offset_ms": 12.35, "fixations": {"on_code": 4, "off_code": 6}}}
    _write(folder / "derived" / "fixations.json", report)
    stale = (
        "P01-S01: CodeGRITS was aligned after these fixations were detected, so their code lines are missing or "
        "misplaced: run `studytrace fixations P01 S01` and export again"
    )
    assert stale not in export(tmp_path)[1]  # no alignment: nothing to compare with
    alignment = folder / "derived" / "alignment_report.json"
    _write(alignment, {"offset_ms": 12.349, "within_tolerance": True})
    assert stale not in export(tmp_path)[1]  # placed with the offset the alignment gives
    _write(alignment, {"offset_ms": 40.0, "within_tolerance": False})
    assert stale in export(tmp_path)[1]  # aligned again since: the lines moved
    del report["code"]
    _write(folder / "derived" / "fixations.json", report)
    os.utime(alignment, ns=(1_000_000_000, 1_000_000_000))
    assert stale not in export(tmp_path)[1]  # aligned before, and still no code lines: running again changes nothing
    os.utime(alignment, ns=(4_000_000_000_000_000_000, 4_000_000_000_000_000_000))
    assert stale in export(tmp_path)[1]  # aligned after: running again places them


def test_questionnaire_answers_are_exported_though_asked_outside_the_recording(tmp_path):
    folder = _session(tmp_path, "P007")
    asked = {"instrumentId": "tlx", "instrumentVersion": "1", "instrumentHash": "a" * 64}
    base = {"v": 6, "source": "studytrace-questionnaires", "participantId": "P007", "sessionId": "P007-S01"}

    def row(seq, kind, timing, ts, **answers):
        return {**base, "seq": seq, "type": kind, "ts": ts, "payload": {**asked, "timing": timing, **answers}}

    given = {"responses": {"mental": 40}, "score": 40, "msToComplete": 9000}
    _write(
        folder / "questionnaires.jsonl",
        [
            row(0, "pre_task_covariate", "pre-task", "1970-01-01T00:00:01.000Z", **given),
            row(1, "survey_response", "post-task", "1970-01-01T09:00:00.000Z", **given, note="free text"),
            row(2, "survey_skipped", "post-task", "1970-01-01T09:01:00.000Z"),
            row(3, "survey_response", "post-task", "1970-01-01T09:02:00.000Z", responses={"mental": None}),
            {**row(4, "survey_skipped", "post-task", "1970-01-01T09:03:00.000Z"), "participantId": "P008"},
        ],
    )
    document, notes = export(tmp_path)
    answers = [r for r in document["rows"] if r["source"] == "studytrace-questionnaires"]
    assert [(r["type"], r["seq"]) for r in answers] == [
        ("pre_task_covariate", 0),
        ("survey_response", 1),
        ("survey_skipped", 2),
    ]
    assert answers[1]["payload"] == {**asked, "timing": "post-task", **given}
    assert (answers[1]["participantId"], answers[1]["condition"], answers[1]["taskId"]) == ("P07", "socratic", "d03")
    assert notes == ["P007-S01 skipped 2 invalid rows from questionnaires.jsonl"]


def test_sessions_with_the_same_note_stand_in_one_line():
    notes = ["P01-S01: areas not measured, none", "P01-S02: areas not measured, none", "P01-S01: late", "check: the ID"]
    said = ["P01-S01: late", "check: the ID"]
    both, more = {"P01-S01", "P01-S02"}, {"P01-S01", "P01-S02", "P02-S01"}
    assert _grouped(notes, both) == ["every session: areas not measured, none", *said]
    assert _grouped(notes, more) == ["P01-S01, P01-S02: areas not measured, none", *said]
