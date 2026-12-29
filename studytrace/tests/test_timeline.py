import json
import shutil
from pathlib import Path

import pandas as pd

from studytrace.timeline import build_timeline

FIX = Path(__file__).parent / "fixtures"
T0 = 1_794_569_000_000
IDE = "com.jetbrains.intellij"


def gaze_xml(rows):
    body = "".join(
        f'<gaze timestamp="{t}"><left_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/>'
        f'<right_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/>'
        f'<location path="{path}" line="{line}" column="3" x="1" y="1"/></gaze>'
        for t, path, line in rows
    )
    return f'<?xml version="1.0"?><eye_tracking><setting eye_tracker="x" sample_frequency="60"/><gazes>{body}</gazes></eye_tracking>'


def make_session(tmp_path: Path, foreground=True, codegrits=True) -> Path:
    s = tmp_path / "P000" / "S01"
    (s / "derived").mkdir(parents=True)
    (s / "events.jsonl").write_text(
        json.dumps({"name": "SYNC_MARKER_START", "unix_ms": T0, "mono_ns": 1, "note": ""})
        + "\n"
        + json.dumps({"name": "SYNC_MARKER_END", "unix_ms": T0 + 5000, "mono_ns": 2, "note": ""})
        + "\n"
    )
    if foreground:
        (s / "foreground.jsonl").write_text(
            json.dumps({"unix_ms": T0 - 1000, "app_name": "IntelliJ IDEA", "bundle_id": IDE})
            + "\n"
            + json.dumps({"unix_ms": T0 + 3000, "app_name": "Google Chrome", "bundle_id": "com.google.Chrome"})
            + "\n"
        )
    if codegrits:
        raw = s / "codegrits_raw" / "1794569000000"
        raw.mkdir(parents=True)
        shutil.copy(FIX / "ide_tracking.xml", raw / "ide_tracking.xml")
        (raw / "eye_tracking.xml").write_text(
            gaze_xml(
                [
                    (T0 + 1000, "/src/Foo.java", 41),
                    (T0 + 2000, "/src/Foo.java", 42),
                    (T0 + 3500, "/src/Foo.java", 43),
                    (T0 + 4000, "/src/Foo.java", 44),
                ]
            )
        )
    return s


def test_gaze_to_code_mappings_only_count_while_the_ide_is_frontmost(tmp_path):
    s = make_session(tmp_path)
    tl = build_timeline(s, IDE, 30.0)
    gaze = tl[tl["source"] == "codegrits_gaze"].set_index("unix_ms")
    assert list(gaze["kind"]) == [
        "code_location",
        "code_location",
        "code_location_suppressed",
        "code_location_suppressed",
    ]
    assert gaze.loc[T0 + 1000, "detail"] == "/src/Foo.java:41:3"
    assert gaze.loc[T0 + 3500, "detail"] == "/src/Foo.java:43:3"  # kept for audit, but flagged as suppressed
    assert set(gaze["time_basis"]) == {"codegrits_raw_unverified"}


def test_events_foreground_and_ide_rows_are_merged_and_sorted(tmp_path):
    tl = build_timeline(make_session(tmp_path), IDE, 30.0)
    assert tl["unix_ms"].is_monotonic_increasing
    assert list(tl.columns) == ["unix_ms", "source", "kind", "detail", "time_basis"]
    assert {"event", "foreground", "ide", "codegrits_gaze"} <= set(tl["source"])
    ev = tl[tl["source"] == "event"]
    assert list(ev["kind"]) == ["SYNC_MARKER_START", "SYNC_MARKER_END"]
    assert set(ev["time_basis"]) == {"wall_clock"}
    fg = tl[tl["source"] == "foreground"]
    assert fg["detail"].iloc[1] == "Google Chrome (com.google.Chrome)"
    assert "mouse" in set(tl[tl["source"] == "ide"]["kind"])


def test_timeline_csv_is_written_and_matches(tmp_path):
    s = make_session(tmp_path)
    tl = build_timeline(s, IDE, 30.0)
    on_disk = pd.read_csv(s / "derived" / "timeline.csv")
    assert len(on_disk) == len(tl) and list(on_disk.columns) == list(tl.columns)


def test_valid_alignment_report_corrects_codegrits_rows_and_labels_them(tmp_path):
    session = make_session(tmp_path)
    (session / "derived" / "alignment_report.json").write_text(
        json.dumps({"offset_ms": 25.0, "within_tolerance": True})
    )

    tl = build_timeline(session, IDE, 30.0)
    gaze = tl[tl["source"] == "codegrits_gaze"]
    assert T0 + 1000 not in set(gaze["unix_ms"])
    assert T0 + 975 in set(gaze["unix_ms"])
    assert set(gaze["time_basis"]) == {"codegrits_corrected"}


def test_without_a_foreground_log_mappings_are_marked_ungated_not_trusted(tmp_path):
    tl = build_timeline(make_session(tmp_path, foreground=False), IDE, 30.0)
    kinds = set(tl[tl["source"] == "codegrits_gaze"]["kind"])
    assert kinds == {"code_location_ungated"}


def test_without_codegrits_output_the_timeline_still_builds(tmp_path):
    tl = build_timeline(make_session(tmp_path, codegrits=False), IDE, 30.0)
    assert set(tl["source"]) == {"event", "foreground"}


def test_multiple_codegrits_runs_in_one_session_are_all_included(tmp_path):
    s = make_session(tmp_path)
    second = s / "codegrits_raw" / "1794569009999"
    second.mkdir()
    (second / "eye_tracking.xml").write_text(gaze_xml([(T0 + 1500, "/src/Bar.java", 7)]))
    tl = build_timeline(s, IDE, 30.0)
    assert "/src/Bar.java:7:3" in set(tl["detail"])


def test_a_code_location_without_a_line_number_keeps_the_rest_of_the_timeline(tmp_path):
    s = make_session(tmp_path)
    xml = s / "codegrits_raw" / "1794569000000" / "eye_tracking.xml"
    xml.write_text(xml.read_text().replace('line="42" ', ""))
    gaze = build_timeline(s, IDE, 30.0).query("source == 'codegrits_gaze'").set_index("unix_ms")
    assert gaze.loc[T0 + 2000, "detail"] == "/src/Foo.java::3"
    assert gaze.loc[T0 + 1000, "detail"] == "/src/Foo.java:41:3"


def test_gaze_rows_without_a_code_location_are_not_in_the_timeline(tmp_path):
    s = make_session(tmp_path)
    xml = s / "codegrits_raw" / "1794569000000" / "eye_tracking.xml"
    xml.write_text(
        xml.read_text().replace(
            "</gazes>",
            '<gaze remark="Fail | No Editor" timestamp="TS"><left_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/><right_eye gaze_point_x="0.5" gaze_point_y="0.4" gaze_validity="1" pupil_diameter="3" pupil_validity="1"/></gaze></gazes>'.replace(
                "TS", str(T0 + 4500)
            ),
        )
    )
    tl = build_timeline(s, IDE, 30.0)
    assert (T0 + 4500) not in set(tl[tl["source"] == "codegrits_gaze"]["unix_ms"])


def test_without_an_ide_id_nothing_is_trusted_even_with_a_foreground_log(tmp_path):
    tl = build_timeline(make_session(tmp_path), "", 30.0)
    assert set(tl[tl["source"] == "codegrits_gaze"]["kind"]) == {"code_location_ungated"}


def test_the_ide_the_recorder_found_counts_before_the_one_in_the_config(tmp_path):
    s = make_session(tmp_path)
    (s / "metadata.json").write_text(json.dumps({"ide": IDE}))
    tl = build_timeline(s, "com.example.other", 30.0)
    kinds = tl[tl["source"] == "codegrits_gaze"].set_index("unix_ms")["kind"]
    assert kinds[T0 + 1000] == "code_location" and kinds[T0 + 3500] == "code_location_suppressed"


def test_a_foreground_reading_that_has_gone_stale_no_longer_gates(tmp_path):
    s = make_session(tmp_path)  # last foreground row (Chrome) is at T0 + 3000; the logger then "dies"
    xml = s / "codegrits_raw" / "1794569000000" / "eye_tracking.xml"
    xml.write_text(gaze_xml([(T0 + 4000, "/src/Foo.java", 1), (T0 + 3000 + 31_000, "/src/Foo.java", 2)]))
    tl = build_timeline(s, IDE, 30.0)
    kinds = tl[tl["source"] == "codegrits_gaze"].set_index("unix_ms")["kind"]
    assert kinds[T0 + 4000] == "code_location_suppressed"  # fresh reading says Chrome was in front
    assert kinds[T0 + 34_000] == "code_location_ungated"  # 31 s without a reading: nothing is proven


def test_browser_evidence_joins_the_timeline_without_keystroke_noise(tmp_path):
    s = make_session(tmp_path, codegrits=False)
    (s / "browser").mkdir()
    rows = [
        {"kind": "browser-header", "startedAt": "x"},
        {"k": "nav", "t": T0 + 100, "url": "https://chatgpt.com/", "via": "load"},
        {"k": "input", "t": T0 + 200, "url": "https://chatgpt.com/", "value": "how do pre"},
        {
            "k": "chat",
            "t": T0 + 300,
            "url": "https://chatgpt.com/c/1",
            "site": "chatgpt",
            "role": "user",
            "text": "How do prekeys work?",
        },
        {
            "k": "chat",
            "t": T0 + 350,
            "url": "https://chatgpt.com/c/1",
            "site": "chatgpt",
            "role": "assistant",
            "text": "Earlier answer",
            "initial": True,
            "revision": 1,
        },
        {"k": "selection", "t": T0 + 400, "url": "https://chatgpt.com/c/1", "text": "x" * 400},
        {"kind": "gap", "reason": "extension-disconnected", "at": T0 + 500},
        {"k": "frozen", "t": T0 + 600, "tabId": 7},
        {"k": "unfrozen", "t": T0 + 700, "tabId": 7},
    ]
    (s / "browser" / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + '\n{"k": "nav", "t"')
    tl = build_timeline(s, IDE, 30.0)
    browser = tl[tl["source"] == "browser"]
    assert list(browser["kind"]) == ["nav", "chat", "chat", "selection", "gap", "frozen", "unfrozen"]
    assert json.loads(browser[browser["kind"] == "frozen"]["detail"].iloc[0]) == {"tab": 7}
    chat = json.loads(browser[browser["kind"] == "chat"]["detail"].iloc[0])
    assert chat == {"url": "https://chatgpt.com/c/1", "role": "user", "site": "chatgpt", "text": "How do prekeys work?"}
    earlier = json.loads(browser[browser["kind"] == "chat"]["detail"].iloc[1])
    assert earlier["earlier"] is True and earlier["revision"] == 1
    assert len(json.loads(browser[browser["kind"] == "selection"]["detail"].iloc[0])["text"]) == 300
    assert set(browser["time_basis"]) == {"wall_clock"}


def test_off_participant_display_window_suppresses_code_location(tmp_path):
    s = make_session(tmp_path)
    path = s / "foreground.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["on_participant_display"] = False
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    tl = build_timeline(s, IDE, 30.0)
    gaze = tl[tl["source"] == "codegrits_gaze"].set_index("unix_ms")
    assert gaze.loc[T0 + 1000, "kind"] == "code_location_suppressed"


def test_torn_foreground_tail_builds_timeline_and_is_reported(tmp_path):
    from studytrace.plugins import plugin_warnings
    from studytrace.timeline import timeline_warnings

    s = make_session(tmp_path, codegrits=False)
    with (s / "foreground.jsonl").open("ab") as stream:
        stream.write(b'{"unix_ms": "\xf0\x9f')  # also cut off in the middle of a UTF-8 character
    with (s / "events.jsonl").open("a") as stream:
        stream.write(json.dumps({"unix_ms": T0 + 6000}) + "\n")  # reads, but has no name

    tl = build_timeline(s, IDE, 30.0)
    assert len(tl[tl["source"] == "foreground"]) == 2 and len(tl[tl["source"] == "event"]) == 2
    # Named relative to the session folder: the warnings are saved with the session and may be shared with it.
    assert timeline_warnings(s) == [
        "events.jsonl: invalid event row ignored",
        "foreground.jsonl: torn final JSONL row 3 ignored",
    ]
    assert "foreground.jsonl: torn final JSONL row 3 ignored" in plugin_warnings(s)


def test_a_timeline_input_that_cannot_be_read_is_one_warning_not_an_error(tmp_path):
    from studytrace.plugins import plugin_warnings

    s = make_session(tmp_path, codegrits=False)
    (s / "foreground.jsonl").unlink()
    (s / "foreground.jsonl").mkdir()  # exists, but cannot be read as a file
    timeline = build_timeline(s, IDE, 30.0)
    assert len(timeline[timeline["source"] == "event"]) == 2
    assert timeline[timeline["source"] == "foreground"].empty
    assert any(warning.startswith("Timeline inputs verification failed") for warning in plugin_warnings(s))


def test_non_finite_or_out_of_range_timestamps_are_ignored(tmp_path):
    from studytrace.timeline import timeline_warnings

    for name, value in (("infinite", "1e999"), ("nan", "NaN"), ("huge", str(10**1000)), ("bool", "true")):
        s = make_session(tmp_path / name, codegrits=False)
        (s / "foreground.jsonl").write_text('{"unix_ms": ' + value + ', "app_name": "A", "bundle_id": "a"}\n')
        timeline = build_timeline(s, IDE, 30.0)
        assert timeline[timeline["source"] == "foreground"].empty
        assert "foreground.jsonl: invalid foreground row ignored" in timeline_warnings(s)


def test_fractional_timestamps_are_normalized_in_csv(tmp_path):
    s = make_session(tmp_path)
    path = s / "foreground.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["unix_ms"] = float(T0 - 1000) + 0.5
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    timeline = build_timeline(s, IDE, 30.0)
    assert pd.api.types.is_integer_dtype(timeline["unix_ms"])
    on_disk = pd.read_csv(s / "derived" / "timeline.csv")
    assert pd.api.types.is_integer_dtype(on_disk["unix_ms"])


def test_linked_jsonl_is_not_followed(tmp_path):
    from studytrace.timeline import timeline_warnings

    s = make_session(tmp_path, codegrits=False)
    outside = tmp_path / "outside.jsonl"
    outside.write_text(json.dumps({"name": "outside", "unix_ms": T0 + 100, "note": "/private/Client.java"}) + "\n")
    (s / "events.jsonl").unlink()
    (s / "events.jsonl").symlink_to(outside)
    timeline = build_timeline(s, IDE, 30.0)
    assert timeline[timeline["source"] == "event"].empty
    assert "events.jsonl: linked JSONL input ignored" in timeline_warnings(s)


def test_invalid_metadata_produces_an_empty_warned_timeline(tmp_path):
    from studytrace.timeline import timeline_warnings

    for name, content in (("list", "[]"), ("time", '{"created_unix_ms": "bad", "ended_unix_ms": 2}')):
        s = make_session(tmp_path / name, codegrits=False)
        (s / "metadata.json").write_text(content)
        timeline = build_timeline(s, IDE, 30.0)
        assert timeline.empty
        assert "metadata.json: invalid session metadata ignored" in timeline_warnings(s)


def test_damaged_codegrits_xml_is_skipped_and_reported(tmp_path):
    from studytrace.timeline import timeline_warnings

    s = make_session(tmp_path)
    (s / "codegrits_raw" / str(T0) / "eye_tracking.xml").write_text("<broken")
    timeline = build_timeline(s, IDE, 30.0)
    assert not timeline.empty
    assert any("invalid or linked XML ignored" in warning for warning in timeline_warnings(s))


def test_huge_alignment_offset_falls_back_to_raw_clock(tmp_path):
    s = make_session(tmp_path)
    (s / "derived" / "alignment_report.json").write_text(json.dumps({"offset_ms": 10**1000, "within_tolerance": True}))
    timeline = build_timeline(s, IDE, 30.0)
    assert set(timeline[timeline["source"] == "codegrits_gaze"]["time_basis"]) == {"codegrits_raw_unverified"}


def test_absences_join_the_timeline_as_away_and_back(tmp_path):
    s = make_session(tmp_path, codegrits=False)
    (s / "metadata.json").write_text(json.dumps({"created_unix_ms": T0, "ended_unix_ms": T0 + 5000}))
    (s / "gaze").mkdir()
    (s / "gaze" / "absences.jsonl").write_text(
        json.dumps({"from_unix_ms": T0 + 1000, "to_unix_ms": T0 + 4000, "s": 3.0})
        + "\n"
        + json.dumps({"from_unix_ms": T0 + 4500, "to_unix_ms": T0 + 9000, "s": 4.5})  # back after the end
        + "\n"
        + json.dumps({"from_unix_ms": T0 + 4700, "to_unix_ms": T0 + 4900, "s": 0.2, "until_stop": True})  # not back
        + "\n"
    )
    tl = build_timeline(s, IDE, 30.0)
    gaze = tl[tl["source"] == "gaze"]
    assert [(r.unix_ms - T0, r.kind, json.loads(r.detail)["s"]) for r in gaze.itertuples()] == [
        (1000, "away", 3.0),
        (4000, "back", 3.0),
        (4500, "away", 4.5),
        (4700, "away", 0.2),
    ]


def test_intellij_layout_changes_join_the_timeline(tmp_path):
    s = make_session(tmp_path, codegrits=False)
    layout = {"screen": [0, 0, 2560, 1440], "frame": [0, 25, 2560, 1415]}
    (s / "ide_layout.jsonl").write_text(
        json.dumps(
            {"unix_ms": T0 + 500, **layout, "areas": [{"name": "editor", "box": [300, 90, 1700, 900], "layer": 1}]}
        )
        + "\n"
        + json.dumps({"unix_ms": T0 + 1500, "areas": None})
        + "\n"
        + json.dumps(
            {
                "unix_ms": T0 + 2500,
                **layout,
                "areas": [
                    {"name": "editor", "box": [300, 90, 1700, 600], "layer": 1},
                    {"name": "tool:Terminal", "box": [0, 700, 2560, 740], "layer": 1},
                ],
            }
        )
        + "\n"
        + json.dumps({"unix_ms": T0 + 2600, **layout, "areas": [{"name": "editor", "box": [0, 0, 0, 10]}]})  # damaged
        + "\n"
    )
    tl = build_timeline(s, IDE, 30.0)
    got = tl[tl.kind == "ide_layout"]
    assert list(zip(got.unix_ms, got.source, got.detail, strict=True)) == [
        (T0 + 500, "foreground", "editor"),
        (T0 + 1500, "foreground", "unknown"),
        (T0 + 2500, "foreground", "editor, tool:Terminal"),
        (T0 + 2600, "foreground", "unknown"),  # damaged: the layout before it no longer holds
    ]


def test_inline_suggestions_shown_accepted_and_hidden_join_the_timeline(tmp_path):
    s = make_session(tmp_path, codegrits=False)
    log = [
        {"unix_ms": T0 + 100, "listening": True},
        {"unix_ms": T0 + 200, "event": "request", "plugin": "com.github.copilot"},
        {"unix_ms": T0 + 500, "event": "show", "plugin": "com.github.copilot"},
        {"unix_ms": T0 + 510, "event": "drawn", "boxes": [], "screen": [0, 0, 10, 10], "line_height": 20},
        {"unix_ms": T0 + 900, "event": "insert"},
        {"unix_ms": T0 + 905, "event": "hide", "reason": "SELECTED"},
    ]
    (s / "suggestions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in log))
    tl = build_timeline(s, IDE, 30.0)
    got = tl[tl.kind.str.startswith("suggestion")]
    assert list(zip(got.unix_ms, got.kind, got.detail, strict=True)) == [
        (T0 + 500, "suggestion_show", "com.github.copilot"),
        (T0 + 900, "suggestion_insert", ""),
        (T0 + 905, "suggestion_hide", "SELECTED"),
    ]
