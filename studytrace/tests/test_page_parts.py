import csv
import json
from pathlib import Path

import pytest

from studytrace import page_parts
from studytrace.chat_areas import spans, under
from studytrace.fixations import _browser_parts

SCREEN = [0, 0, 1000, 800]
WIN = [0, 0, 1000, 800]  # the browser fills the screen, its page below 100 points of toolbar
WINDOWS = [
    {
        "unix_ms": 0,
        "screen": SCREEN,
        "windows": [{"app": "Google Chrome", "bundle_id": "com.google.Chrome", "box": WIN}],
    }
]
URL = "https://docs.example.org/start?from=mail"
PARTS = [
    {"part": 1, "kind": "heading", "section": "Install", "text": "Install", "words": 1},
    {"part": 2, "kind": "text", "section": "Install", "text": "Same words.", "words": 2},
    {"part": 3, "kind": "text", "section": "Install", "text": "Same words.", "words": 2},
    {"part": 4, "kind": "list", "section": "Install", "text": "Needs Node", "words": 2},
    {"part": 5, "kind": "code", "section": "Install", "text": "npm install", "words": 2},
]


def told(t, doc="a.1", parts=PARTS, path="/start"):
    row = {"t": t, "k": "parts", "tabId": 1, "frameId": 0, "url": URL, "doc": doc, "conversation": path}
    return {**row, "parts": parts}


def layout(t, boxes, doc="a.1", path="/start"):
    row = {"t": t, "k": "layout", "tabId": 1, "frameId": 0, "url": URL, "doc": doc, "conversation": path}
    boxes = [{"part": part, "box": box} for part, box in boxes]
    return {**row, "win": WIN, "view": [1000, 700], "dpr": 2, "zoom": 1, "boxes": boxes}


def write(folder: Path, rows) -> Path:
    path = folder / "browser" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def look(t, x, y, ms=200.0):
    """A fixation on the page's CSS pixel (x, y)."""
    return {"start_unix_ms": t, "duration_ms": ms, "x_norm": x / 1000, "y_norm": (y + 100) / 800}


def measure(path: Path, rows, radius=None):
    found = spans(path)
    points = [(row["start_unix_ms"], row["x_norm"], row["y_norm"]) for row in rows]
    return page_parts.measure(path, found, rows, under(found, WINDOWS, points), radius)


def test_what_was_looked_at_only_shown_or_never_scrolled_to(tmp_path: Path):
    path = write(
        tmp_path,
        [
            told(1000),
            layout(1000, [(1, [100, 0, 600, 40]), (2, [100, 60, 600, 100]), (3, [100, 180, 600, 100])]),
            layout(5000, [(3, [100, 0, 600, 100]), (4, [100, 120, 600, 200])]),  # scrolled
            {"t": 9000, "k": "hidden", "tabId": 1, "frameId": 0, "url": URL},
        ],
    )
    rows = [
        look(1500, 300, 100),  # the first of two paragraphs that read the same
        look(1800, 320, 110),
        look(2100, 900, 110),  # beside the parts
        look(2400, 300, 155),
        look(6000, 300, 50),  # the second, after scrolling
        look(6300, 300, -50),  # the browser's toolbar
        look(9500, 300, 50),  # another tab is in front by now
    ]
    summary, table = measure(path, rows, lambda unix_ms: 0.01)  # 10 px
    assert [row.get("page_part") for row in rows] == [
        *["docs.example.org/start#2"] * 2,
        None,
        "docs.example.org/start#2",
        "docs.example.org/start#3",
        None,
        None,
    ]
    keys = ("part", "kind", "shown_ms", "fixations", "dwell_ms", "dwell_low_ms", "dwell_high_ms", "visits")
    assert [tuple(row[key] for key in keys) for row in table] == [
        (1, "heading", 4000, 0, 0, 0, 0, 0),
        (2, "text", 4000, 3, 600, 400, 600, 2),
        (3, "text", 8000, 1, 200, 200, 200, 1),
        (4, "list", 4000, 0, 0, 0, 0, 0),
        (5, "code", 0, 0, 0, 0, 0, 0),
    ]
    assert [row["first_fixation_ms"] for row in table] == [None, 500, 5000, None, None]
    assert summary["fixations"] == {"text": 4, "page": 1, "browser": 1}
    assert (summary["pages"], summary["parts"], summary["shown"], summary["looked_at"]) == (1, 5, 4, 2)


def test_a_page_opened_twice_is_one_and_a_part_inside_another_counts_alone(tmp_path: Path):
    more = [*PARTS[:3], {"part": 4, "kind": "text", "section": "Install", "text": "New", "words": 1}, {"part": 5}, 7]
    path = write(
        tmp_path,
        [
            told(1000),
            layout(1000, [(4, [100, 100, 600, 300]), (5, [150, 200, 300, 50])]),
            told(3000, "b.1", more),  # loaded again, with a part it didn't have before
            layout(3000, [(1, [100, 0, 600, 40]), (4, [100, 60, 600, 40])], "b.1"),
            told(5000, "b.2", PARTS[:1], "/other"),
            layout(5000, [(1, [100, 0, 600, 40]), (9, [0, 0, 1000, 700])], "b.2", "/other"),
            {"t": 6000, "k": "hidden", "tabId": 1, "frameId": 0, "url": URL},
        ],
    )
    rows = [look(1100, 200, 220), look(1400, 500, 220), look(3100, 200, 20), look(3400, 200, 80), look(5100, 200, 20)]
    summary, table = measure(path, rows)
    page = "docs.example.org/start"
    assert [row["page_part"] for row in rows] == [
        f"{page}#6",
        f"{page}#5",
        f"{page}#1",
        f"{page}#4",
        "docs.example.org/other#1",
    ]
    assert [(row["page"], row["part"], row["text"]) for row in table[3:]] == [
        (page, 4, "New"),
        (page, 5, "Needs Node"),
        (page, 6, "npm install"),
        ("docs.example.org/other", 1, "Install"),
    ]
    assert table[0]["dwell_low_ms"] is None and table[0]["dwell_high_ms"] is None  # the error was not measured
    assert summary["pages"] == 2


def test_a_part_that_comes_later_has_its_place_and_is_one_under_any_heading(tmp_path: Path):
    def part(number, after, kind, section, text):
        return {"part": number, "after": after, "kind": kind, "section": section, "text": text, "words": 2}

    first = [part(1, 0, "heading", "macOS", "macOS"), part(2, 1, "text", "macOS", "Back it up.")]
    path = write(
        tmp_path,
        [
            told(1000, parts=first),
            told(2000, parts=[part(3, 1, "heading", "Windows", "Windows")]),  # another tab of the page, above the text
            told(
                3000, "b.1", [part(1, 0, "heading", "Windows", "Windows"), part(2, 1, "text", "Windows", "Back it up.")]
            ),
            layout(3000, [(2, [0, 0, 1000, 700])], "b.1"),
        ],
    )
    _, table = measure(path, [look(3100, 300, 300)])
    assert [(row["part"], row["text"], row["fixations"]) for row in table] == [
        (1, "macOS", 0),
        (2, "Windows", 0),
        (3, "Back it up.", 1),
    ]


def test_time_in_view_ends_with_the_recording_and_counts_once_in_two_windows(tmp_path: Path):
    other = {**layout(3000, [(1, [0, 0, 600, 40])], "b.1"), "tabId": 2}
    stop = {"kind": "browser-watch-stop", "endedAt": "1970-01-01T00:00:07.000Z", "events": 4}
    path = write(tmp_path, [told(1000), told(1000, "b.1"), layout(1000, [(1, [0, 0, 600, 40])]), other, stop])
    _, table = measure(path, [look(1500, 300, 20)])
    assert table[0]["shown_ms"] == 6000


def test_a_chat_and_a_page_in_one_session(tmp_path: Path):
    chat = {**layout(4000, []), "site": "chatgpt", "conversation": "/c/1"}
    del chat["doc"]
    chat["boxes"] = [{"area": "answer", "index": 1, "id": "m1", "box": [0, 0, 1000, 300]}]
    write(tmp_path, [told(1000), layout(1000, [(1, [0, 0, 1000, 300])]), chat])
    rows = [{**look(t, 300, 100), "end_unix_ms": t + 200, "gaze_app": "Google Chrome"} for t in (1500, 4500)]
    (summary, answers), (_, parts) = _browser_parts(tmp_path, rows, WINDOWS, 1000)
    assert [(row.get("chat_area"), row.get("page_part")) for row in rows] == [
        (None, "docs.example.org/start#1"),
        ("answer", None),
    ]
    assert summary["fixations"] == {"answer": 1} and answers[0]["fixations"] == 1 and parts[0]["fixations"] == 1


def test_nothing_without_a_page_that_told_its_parts(tmp_path: Path):
    path = write(tmp_path, [layout(1000, [(1, [0, 0, 10, 10])])])
    assert measure(path, [look(1100, 5, 5)]) is None
    chat = {**layout(1000, []), "site": "chatgpt"}
    del chat["doc"]
    assert measure(write(tmp_path, [chat]), []) is None


def test_every_session_by_part(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def session(name: str, parts) -> Path:
        folder = tmp_path / name / "S01"
        (folder / "derived").mkdir(parents=True)
        with (folder / "derived" / "page_parts.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(page_parts.FIELDS)
            for n, (text, shown, dwell) in enumerate(parts, 1):
                writer.writerow(
                    ["docs/start", n, "Install", "text", text, 2, shown, int(dwell > 0), dwell, "", "", 1, ""]
                )
        return folder

    done = [
        ("P01/S01", session("P01", [("One", 900, 300), ("Two", 900, 0)]), {}, {"condition": "Short"}),
        ("P02/S01", session("P02", [("Zero", 100, 0), ("One", 900, 500), ("Two", 0, 0)]), {}, {"condition": "Long"}),
        ("P03/S01", tmp_path, {}, {"condition": "Long"}),  # no page was recorded
    ]
    monkeypatch.setattr("studytrace.methods_report._finished", lambda *_: done)
    [page] = page_parts.study(tmp_path)["pages"]
    assert page["page"] == "docs/start" and page["conditions"] == ["Short", "Long"]
    assert [part["text"] for part in page["parts"]] == ["Zero", "One", "Two"]
    assert page["parts"][0]["looks"] == [[1, 100, 0]]
    assert page["parts"][1]["looks"] == [[0, 900, 300], [1, 900, 500]]
