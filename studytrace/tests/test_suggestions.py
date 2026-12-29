import json
from pathlib import Path

from studytrace import suggestions
from studytrace.suggestions import episodes, measure, read, summary

SCREEN = [0, 0, 1000, 500]  # points: a normalised x of 0.1 is 100 points from the left


def show(at, plugin="com.github.copilot", editor=1):
    return {"unix_ms": at, "editor": editor, "event": "show", "plugin": plugin}


def drawn(at, boxes, chars=40, lines=1, line_height=20, editor=1):
    return {
        "unix_ms": at,
        "editor": editor,
        "event": "drawn",
        "boxes": boxes,
        "screen": SCREEN,
        "line_height": line_height,
        "chars": chars,
        "lines": lines,
    }


def hide(at, reason, editor=1):
    return {"unix_ms": at, "editor": editor, "event": "hide", "reason": reason}


def request(at, trigger="DocumentChange", editor=1):
    return {"unix_ms": at, "editor": editor, "event": "request", "plugin": "com.github.copilot", "trigger": trigger}


def change(at, trigger="DocumentChange", editor=1):
    return {"unix_ms": at, "editor": editor, "event": "change", "chars_change": 1, "trigger": trigger}


def fixation(start, end, x, y, area=None):
    found = {"start_unix_ms": start, "end_unix_ms": end, "x_norm": x / 1000, "y_norm": y / 500}
    return found if area is None else {**found, "ide_area": area}


def test_the_log_is_read_in_its_order_leaving_out_rows_of_no_known_kind(tmp_path: Path):
    path = tmp_path / "suggestions.jsonl"
    lines = [
        {"unix_ms": 1, "listening": True},
        show(2),
        {"unix_ms": 3, "event": "telemetry"},
        {"unix_ms": True, "event": "insert"},
        {"event": "insert"},
        {"unix_ms": 4, "dropped": 2},
        {"unix_ms": 4, "dropped": None},  # how many is not known
        {"unix_ms": 4, "dropped": "2"},
        {"unix_ms": 5, "rejected": 1},
        {"unix_ms": 6, "listening": "yes"},
        {"unix_ms": 7, "restarted": True},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n{not json\n[1]\n")
    assert [row["unix_ms"] for row in read(path)] == [1, 2, 4, 4, 5, 7]
    assert read(tmp_path / "missing.jsonl") == []
    (tmp_path / "linked.jsonl").symlink_to(path)
    assert read(tmp_path / "linked.jsonl") == []
    # Events written twice (a write cut short, then made again) are read once; a restarted bridge numbers from 1
    again = [{"seq": n, "unix_ms": 10 + n, "editor": 1, "event": "insert"} for n in (1, 2, 3, 2, 3, 4)]
    path.write_text("\n".join(json.dumps(line) for line in [*again, {"unix_ms": 20, "restarted": True}, again[0]]))
    assert [(row.get("seq"), row["unix_ms"]) for row in read(path)] == [
        (1, 11),
        (2, 12),
        (3, 13),
        (4, 14),
        (None, 20),
        (1, 11),
    ]


def test_each_suggestion_runs_from_its_show_to_its_hide_and_ends_as_intellij_said():
    rows = [
        hide(500, "TYPED"),  # shown before the log began
        request(900),
        show(1_000, plugin=""),  # whose it is comes from the request
        drawn(1_010, [[100, 100, 300, 20]], chars=61, lines=3),
        change(1_200),
        {"unix_ms": 1_300, "editor": 1, "event": "switch"},
        drawn(1_320, [[100, 100, 200, 20]], chars=30),  # the other variant
        {"unix_ms": 1_400, "editor": 1, "event": "insert"},
        hide(1_500, "SELECTED"),
        show(2_000),
        hide(2_100, "ESCAPE_PRESSED"),
        show(3_000),
        hide(3_400, "MOUSE_PRESSED"),
        show(4_000),
        hide(4_300, "INVALIDATED"),
        show(5_000),
        hide(5_300, "TYPED"),
        show(6_000),
        hide(6_300, "FOCUS_LOST"),
        show(7_000),
        hide(7_300, "SOME_NEWER_REASON"),
    ]
    found = episodes(rows)
    assert [(e["shown_unix_ms"], e["hidden_unix_ms"], e["outcome"]) for e in found] == [
        (1_000, 1_500, "accepted"),
        (2_000, 2_100, "rejected_active"),
        (3_000, 3_400, "rejected_active"),
        (4_000, 4_300, "rejected_passive"),
        (5_000, 5_300, "typed_out"),
        (6_000, 6_300, "ended"),
        (7_000, 7_300, "ended"),
    ]
    first = found[0]
    assert first["plugin"] == "com.github.copilot" and (first["chars"], first["lines"]) == (61, 3)
    assert (first["switches"], first["changes"], first["inserts"]) == (1, 1, 1) and len(first["drawn"]) == 2
    assert found[1]["chars"] is None and found[1]["drawn"] == []


def test_a_suggestion_whose_end_was_not_seen_has_no_end_and_an_unknown_outcome():
    rows = [
        show(500),
        {"unix_ms": 600, "listening": False},  # the bridge kept its events while it did not answer
        {"unix_ms": 700, "listening": True},
        hide(650, "SELECTED"),
        show(1_000),
        {"unix_ms": 1_500, "restarted": True},  # IntelliJ restarted: its events are gone
        hide(1_600, "SELECTED"),  # of one already closed: left out
        show(2_500),
        {"unix_ms": 2_600, "dropped": 3},  # its later events may be among those lost
        show(3_000),
        {"unix_ms": 3_100, "rejected": 1},
        show(3_500),
        {"unix_ms": 3_600, "dropped": None},  # some lost, how many not known
        hide(3_700, "SELECTED"),  # perhaps of another suggestion: not taken for this one's end
        show(3_800),
        show(3_900),  # a second show in one editor: the first one's hide was lost
        show(4_000, editor=2),  # the session ends first
    ]
    found = episodes(rows)
    assert [(e["shown_unix_ms"], e["hidden_unix_ms"], e["outcome"]) for e in found] == [
        (500, 650, "accepted"),
        (1_000, None, "unknown"),
        (2_500, None, "unknown"),
        (3_000, None, "unknown"),
        (3_500, None, "unknown"),
        (3_800, None, "unknown"),
        (3_900, None, "unknown"),
        (4_000, None, "unknown"),
    ]


def test_each_editor_has_its_own_suggestion():
    rows = [
        show(1_100, editor=1),
        drawn(1_110, [[100, 100, 300, 20]], editor=1),
        show(5_100, editor=2),  # the participant went to another editor, leaving the first one's pending
        drawn(5_110, [[600, 300, 100, 20]], editor=2),
        hide(6_000, "SELECTED", editor=2),
        hide(9_000, "ESCAPE_PRESSED", editor=1),
    ]
    found = episodes(rows)
    assert [(e["shown_unix_ms"], e["hidden_unix_ms"], e["outcome"], len(e["drawn"])) for e in found] == [
        (1_100, 9_000, "rejected_active", 1),
        (5_100, 6_000, "accepted", 1),
    ]


def test_copilots_next_suggestion_goes_on_with_the_suggestion_it_replaces():
    rows = [
        request(900),
        show(1_000),
        drawn(1_010, [[100, 100, 300, 20]], chars=20),
        hide(1_500, "INVALIDATED"),  # the first Alt+] restarts Copilot's provider
        request(1_510, "Cycling"),
        show(1_800),
        drawn(1_810, [[100, 100, 200, 20]], chars=12),
        {"unix_ms": 2_000, "editor": 1, "event": "switch"},  # a later Alt+]
        hide(2_500, "SELECTED"),
        show(3_000),
        hide(3_500, "INVALIDATED"),  # typed something else: ended
        request(3_510),
        show(3_800),
        hide(4_000, "INVALIDATED"),
        request(4_050),
        request(4_100, "Cycling"),  # asked with nothing showing: the next one is a suggestion of its own
        show(4_200),
        hide(4_300, "INVALIDATED"),
        show(4_400),  # (its request lost)
        hide(4_500, "SELECTED"),
        show(5_000),
        hide(5_100, "INVALIDATED"),
        request(5_110, "Cycling"),
        {"unix_ms": 5_200, "restarted": True},  # IntelliJ restarted: its editors are numbered anew
        show(5_400),
        hide(5_500, "SELECTED"),
        show(6_000),
        hide(6_100, "INVALIDATED"),  # the last event of the log
    ]
    found = episodes(rows)
    assert [(e["shown_unix_ms"], e["hidden_unix_ms"], e["outcome"], e["switches"]) for e in found] == [
        (1_000, 2_500, "accepted", 2),
        (3_000, 3_500, "rejected_passive", 0),
        (3_800, 4_000, "rejected_passive", 0),
        (4_200, 4_300, "rejected_passive", 0),
        (4_400, 4_500, "accepted", 0),
        (5_000, 5_100, "rejected_passive", 0),
        (5_400, 5_500, "accepted", 0),
        (6_000, 6_100, "rejected_passive", 0),
    ]
    assert found[0]["drawn"][1][:2] == (1_500, [])  # nothing of it showed until the next one came
    assert found[0]["chars"] == 20


def test_a_suggestion_taken_a_word_or_line_at_a_time_is_accepted_in_parts():
    rows = [
        show(1_000),
        drawn(1_010, [[100, 100, 100, 20]], chars=10),
        drawn(1_020, [[100, 100, 300, 20]], chars=61, lines=3),  # its next element, drawn after the first
        change(1_200, "InsertNextWord"),
        drawn(1_210, [[150, 100, 250, 20]], chars=50, lines=3),
        change(1_300, "InsertNextLine"),
        hide(1_400, "TYPED"),  # the last part taken
        show(2_000),
        drawn(2_010, [[100, 100, 100, 20]], chars=30),
        change(2_100),
        drawn(2_110, [[100, 100, 150, 20]], chars=45),  # what the typing made of it: not its size
        hide(2_200, "TYPED"),  # typed to its end
        show(3_000),
        change(3_100, "InsertNextWord"),
        hide(3_200, "ESCAPE_PRESSED"),  # part taken, the rest dismissed
    ]
    found = episodes(rows)
    assert [(e["outcome"], e["partial_accepts"], e["changes"]) for e in found] == [
        ("accepted_in_parts", 2, 0),
        ("typed_out", 0, 1),
        ("rejected_active", 1, 0),
    ]
    assert (found[0]["chars"], found[0]["lines"]) == (61, 3)  # all of it, as first drawn in full
    assert found[1]["chars"] == 30


def test_a_suggestion_is_looked_at_when_a_fixation_falls_in_its_padded_area_while_it_shows():
    rows = [
        show(1_000),
        drawn(1_010, [[100, 100, 300, 20]]),  # padded: x 60 to 440, y 80 to 140 (line height 20)
        drawn(1_600, [[600, 300, 100, 20]]),  # scrolled: padded x 560 to 740, y 280 to 340
        hide(2_000, "SELECTED"),
        show(3_000),
        drawn(3_010, [[100, 100, 300, 20]]),
        hide(3_400, "INVALIDATED"),
        show(4_000),
        drawn(4_010, []),  # out of sight the whole time
        hide(4_500, "INVALIDATED"),
        show(5_000),
        drawn(5_010, [[100, 100, 300, 20]]),
        hide(5_300, "TYPED"),  # no fixation anywhere while it showed
        show(6_000),  # never hidden: no measures
        show(8_000),
        drawn(8_010, [[100, 100, 300, 20]]),
        drawn(8_200, []),  # its tab hidden: no one can see it
        hide(9_000, "ESCAPE_PRESSED"),
    ]
    fixations = [
        fixation(800, 1_200, 70, 130),  # inside, though it began before the suggestion: 200 ms count
        fixation(1_250, 1_500, 450, 110),  # just outside the padding
        fixation(1_550, 1_700, 70, 130),  # where it was when this began (moved only at 1 600): 150 ms count
        fixation(1_700, 1_900, 70, 130),  # where it no longer was
        fixation(1_900, 2_200, 600, 310),  # where it had moved to: 100 ms count
        fixation(3_100, 3_300, 200, 110),  # inside, but another app's window was on top there
        fixation(4_100, 4_400, 200, 110),
        fixation(6_100, 6_200, 200, 110),
        fixation(8_020, 8_050, 200, 110, area="popup"),  # on a popup over the editor there
        fixation(8_060, 8_100, 200, 110, area="suggestion:com.github.copilot"),
        fixation(8_110, 8_150, 200, 110, area="editor"),
        fixation(8_300, 8_500, 200, 110, area="editor"),  # where it was before its tab was hidden
    ]
    on_ide = [True, True, True, True, True, False, True, True, True, True, True, True]
    rows = measure(episodes(rows), fixations, on_ide)
    first = rows[0]
    assert (first["suggestion"], first["visible_ms"], first["fixations"], first["dwell_ms"]) == (1, 1_000, 3, 450)
    assert first["first_fixation_ms"] == 0 and first["looked_at"] == "yes"
    assert first["fixated_pct"] == 90.0  # 200 + 250 + 150 + 200 + 100 of 1 000 ms
    assert (rows[1]["looked_at"], rows[1]["fixations"], rows[1]["first_fixation_ms"]) == ("no", 0, None)
    assert rows[2]["looked_at"] == "" and rows[2]["fixations"] == 0  # drawn nowhere it could be seen
    assert rows[3]["looked_at"] == "" and rows[3]["fixated_pct"] == 0.0  # the tracker saw no fixation
    assert rows[4]["visible_ms"] is None and rows[4]["looked_at"] == "" and rows[4]["fixations"] is None
    assert (rows[5]["fixations"], rows[5]["dwell_ms"], rows[5]["first_fixation_ms"]) == (2, 80, 60)
    assert "suggestion" not in fixations[8] and fixations[9]["suggestion"] == 6 and "suggestion" not in fixations[11]
    assert tuple(first) == suggestions.FIELDS


def test_the_summary_reports_suggestions_as_alakmeh_et_al_did():
    base = {"fixated_pct": 90.0, "fixations": 1, "first_fixation_ms": 0, "plugin": "com.github.copilot"}
    rows = [
        {**base, "visible_ms": 1_000, "dwell_ms": 400, "looked_at": "yes", "outcome": "accepted"},
        {**base, "visible_ms": 1_500, "dwell_ms": 600, "looked_at": "yes", "outcome": "rejected_passive"},
        {**base, "visible_ms": 3_000, "dwell_ms": 900, "looked_at": "yes", "outcome": "rejected_passive"},
        {**base, "visible_ms": 800, "dwell_ms": 0, "looked_at": "no", "outcome": "rejected_passive"},
        {**base, "visible_ms": 700, "dwell_ms": None, "looked_at": "", "outcome": "ended"},
        {**base, "visible_ms": 249, "dwell_ms": 200, "looked_at": "yes", "outcome": "accepted"},  # incidental
        {**base, "visible_ms": None, "dwell_ms": None, "looked_at": "", "outcome": "unknown"},
    ]
    logged = [{"unix_ms": 1, "dropped": 3}, {"unix_ms": 2, "dropped": None}, {"unix_ms": 3, "rejected": 1}]
    report = summary(rows, logged)
    assert (report["shown"], report["visible"], report["looked_at"]) == (7, 5, 3)
    assert (report["not_looked_at"], report["unknown"]) == (1, 1)
    assert report["outcomes_looked_at"] == {"rejected_passive": 2, "accepted": 1}
    assert (report["median_visible_ms"], report["median_dwell_ms"]) == (1_000, 600)
    assert (report["events_lost"], report["events_lost_uncounted"], report["events_rejected"]) == (3, 1, 1)
    assert "2 line heights left or right" in report["rule"] and "under 250 ms" in report["rule"]
    assert report["plugins"] == {"com.github.copilot": 7} and "by_plugin" not in report
    assert summary([], [])["median_visible_ms"] is None

    other = {**rows[0], "plugin": "org.jetbrains.completion.full.line", "outcome": "typed_out"}
    report = summary([*rows, other, other], [])
    assert report["plugins"] == {"com.github.copilot": 7, "org.jetbrains.completion.full.line": 2}
    assert report["looked_at"] == 5 and report["by_plugin"]["com.github.copilot"]["looked_at"] == 3
    assert report["by_plugin"]["org.jetbrains.completion.full.line"]["outcomes_looked_at"] == {"typed_out": 2}
