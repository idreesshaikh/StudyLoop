import json
from pathlib import Path

from studytrace import fixations
from studytrace.chat_areas import ANSWER_FIELDS, NOWHERE, _layout, _place, answers, areas, spans, summary, under

SCREEN = [0, 0, 1512, 982]
WIN = [100, 50, 1200, 900]  # Chrome's window, in points
ZOOM = 1.25  # the page's zoom: its viewport, 960 x 640 CSS pixels, is 1200 x 800 points, below 100 of toolbar
ORIGIN = (100, 150)
BOXES = [
    {"area": "answer", "index": 1, "id": "a1", "box": [100, 50, 600, 400]},
    {"area": "code", "index": 1, "id": "a1", "box": [120, 200, 560, 100]},
    {"area": "prompt", "index": 2, "box": [100, 470, 600, 80]},
    {"area": "answer", "index": 3, "id": "a3", "box": [100, 560, 600, 80]},
    {"area": "composer", "box": [150, 560, 600, 70]},  # floats over the conversation's bottom
]


def layout(t, tab=7, **extra):
    row = {"t": t, "k": "layout", "tabId": tab, "frameId": 0, "url": "https://chatgpt.com/c/abc", "site": "chatgpt"}
    row.update(conversation="/c/abc", win=WIN, view=[960, 640], dpr=2.5, zoom=ZOOM, boxes=BOXES)
    return {**row, **extra}


def write(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def at(t, px, py):
    """A gaze point on the page's CSS pixel (px, py) at time t, as normalised display coordinates."""
    return (t, (ORIGIN[0] + px * ZOOM) / SCREEN[2], (ORIGIN[1] + py * ZOOM) / SCREEN[3])


CHROME = {"app": "Chrome", "bundle_id": "com.google.Chrome", "box": WIN}
INTELLIJ = {"app": "IntelliJ", "bundle_id": "com.jetbrains.intellij", "box": SCREEN}
WINDOWS = [
    {"unix_ms": 0, "screen": SCREEN, "windows": [CHROME, INTELLIJ]},
    {"unix_ms": 60_000, "screen": SCREEN, "windows": [INTELLIJ, CHROME]},
]


def on_top(*windows):
    return [{"unix_ms": 0, "screen": SCREEN, "windows": list(windows)}]


def test_a_layout_holds_until_its_tab_shows_something_else(tmp_path: Path):
    path = write(
        tmp_path / "events.jsonl",
        [
            layout(1_000),
            {"t": 1_500, "k": "scroll", "tabId": 7, "frameId": 0, "url": "https://chatgpt.com/c/abc"},
            {"t": 1_600, "k": "click", "tabId": 7, "frameId": 3, "url": "https://sandbox.example/frame"},  # a frame
            layout(1_200, tab=8),  # another tab's
            layout(2_000),
            {"t": 3_000, "k": "hidden", "tabId": 7, "frameId": 0, "url": "https://chatgpt.com/c/abc"},
            layout(4_000),
            {"t": 4_500, "k": "hidden", "tabId": 7, "frameId": 2, "url": "https://chatgpt.com/c/abc"},  # a frame's
            # Chrome's route changes: the same conversation, then the page's own row (the address it loaded at)
            {"t": 4_600, "k": "nav", "via": "hint", "tabId": 7, "url": "https://chatgpt.com/c/abc?model=x"},
            {"t": 4_700, "k": "nav", "tabId": 7, "frameId": 0, "url": "https://chatgpt.com/"},
            {"t": 5_000, "k": "nav", "via": "hint", "tabId": 7, "url": "https://chatgpt.com/c/other"},
            layout(6_000),
            layout(7_000, win="wide"),  # one that cannot be used ends the one before
            layout(8_000),
            {"kind": "gap", "at": 9_000, "reason": "extension-disconnected"},  # the page keeps its rows meanwhile
            layout(10_000),
            {"t": 11_000, "k": "frozen", "tabId": 7},
            layout(12_000),
            {"t": 13_000, "k": "left", "tabId": 7},  # another page, perhaps one StudyBrowser does not watch
            layout(14_000),  # nothing after it: it lapses
            layout(50_000),
            {"t": 80_000, "k": "hidden", "tabId": 7, "frameId": 0},
            {"t": 12_000, "k": "chat", "tabId": 8},
            "not a row",
        ],
    )
    path.write_text(path.read_text() + "{not json\n")
    held = [(span["tab"], span["start_ms"], span["end_ms"]) for span in spans(path)]
    assert held == [
        (7, 1_000, 2_000),
        (8, 1_200, 26_200),
        (7, 2_000, 3_000),
        (7, 4_000, 5_000),
        (7, 6_000, 7_000),
        (7, 8_000, 10_000),
        (7, 10_000, 11_000),
        (7, 12_000, 13_000),
        (7, 14_000, 39_000),
        (7, 50_000, 75_000),
    ]
    # The file is in the order rows arrived: the service worker's can overtake the page's, so they are put in time order
    late = write(tmp_path / "late.jsonl", [layout(1_000), {"t": 3_000, "k": "closed", "tabId": 7}, layout(2_000)])
    assert [(span["start_ms"], span["end_ms"]) for span in spans(late)] == [(1_000, 2_000), (2_000, 3_000)]
    assert spans(tmp_path / "missing.jsonl") == []
    (tmp_path / "linked.jsonl").symlink_to(path)
    assert spans(tmp_path / "linked.jsonl") == []
    boxes = spans(path)[0]["chat"]
    assert [(box["area"], box["message"], box["own_id"]) for box in boxes] == [
        ("answer", "a1", True),
        ("code", "a1", True),
        ("prompt", "/c/abc#2", False),  # no ID of its own: its place in the conversation, as the chat rows give it
        ("answer", "a3", True),
        ("composer", "", False),
    ]


def placed(box=WIN, **extra):
    window = {**CHROME, "box": box}
    return _place(_layout(layout(0, **{"win": box, **extra}), 0), window)


def test_the_page_is_put_on_the_screen_from_the_pointer_or_else_the_window():
    pointer = [100 + 400 * ZOOM, 150 + 200 * ZOOM, 400, 200]  # screen points, then CSS pixels in the page
    assert placed() == (100, 150, ZOOM, "window")
    assert placed(pointer=pointer) == (100, 150, ZOOM, "pointer")
    panel = {"view": [800, 640], "win": WIN}  # a side panel 200 points wide on the left
    assert placed(**panel) is None  # the window cannot say which side
    on_right = [300 + 400 * ZOOM, 150 + 200 * ZOOM, 400, 200]
    assert placed(**panel, pointer=on_right) == (300, 150, ZOOM, "pointer")
    assert placed(pointer=[5, 5, 400, 200]) == (100, 150, ZOOM, "window")  # outside the window: stale
    assert placed(zoom=None) is None  # no zoom from the service worker
    # The worker read 1.1 as the row passed, after the participant zoomed in: the page drew it at 1.25 (scale 2)
    assert placed(zoom=1.1) == (100, 150, ZOOM, "window")
    assert placed(dpr=None) == (100, 150, ZOOM, "window")
    assert placed(pinch=2) is None  # pinched on the trackpad: the page is not where its boxes say
    assert placed(pinch=1) == (100, 150, ZOOM, "window")
    # Developer tools docked at the bottom, 400 points high: the viewport is not at the window's bottom
    docked = {"view": [960, 320]}
    assert placed(**docked) is None
    assert placed(**docked, pointer=pointer) == (100, 150, ZOOM, "pointer")
    # Linux can draw 1.5 pixels for each point: the page's own ratio is then no zoom
    assert placed(view=[1200, 800], zoom=1, dpr=1.5) == (100, 150, 1, "window")
    # At zoom 4 a whole number of CSS pixels can be 3 points short of the window: 300.75 is 300
    assert placed([100, 50, 1203, 900], view=[300, 200], zoom=4, dpr=8) == (100, 150, 4, "window")


def test_each_fixation_gets_the_part_of_the_chat_under_it(tmp_path: Path):
    rows = [layout(1_000), layout(20_000, zoom=None), layout(30_000), layout(62_000)]
    found = spans(write(tmp_path / "events.jsonl", rows))
    points = [
        at(2_000, 300, 100),  # the answer
        at(2_000, 300, 250),  # code in it
        at(2_000, 300, 500),  # a prompt
        at(2_000, 160, 600),  # the answer under the composer: the composer
        at(2_000, 120, 600),  # that answer, left of the composer
        at(2_000, 900, 300),  # the rest of the page
        at(2_000, 300, -40),  # Chrome's toolbar
        at(500, 300, 100),  # before any layout
        at(21_000, 300, 100),  # where the page was is not known
        at(56_000, 300, 100),  # after it lapsed
        at(63_000, 300, 100),  # IntelliJ's window on top there
        (2_000, 0.01, 0.01),  # outside Chrome's window
        (2_000, float("nan"), 0.5),
        None,  # the window log was not being kept
    ]
    assert areas(found, WINDOWS, points) == [
        ("answer", "a1", "window"),
        ("code", "a1", "window"),
        ("prompt", "/c/abc#2", "window"),
        ("composer", "", "window"),
        ("answer", "a3", "window"),
        ("page", "", "window"),
        ("browser", "", "window"),
        NOWHERE,
        ("unknown", "", ""),
        NOWHERE,
        NOWHERE,
        NOWHERE,
        NOWHERE,
        NOWHERE,
    ]
    moved = on_top({**CHROME, "box": [400, 50, 1200, 900]})
    assert areas(found, moved, [at(2_000, 300, 100)]) == [NOWHERE]  # another window than the chat's
    assert areas(found, [], [at(2_000, 300, 100)]) == [NOWHERE]
    # IntelliJ filling the same space as Chrome; Chrome's web app for the chat is Chrome
    assert areas(found, on_top({**INTELLIJ, "box": WIN}), [at(2_000, 300, 100)]) == [NOWHERE]
    web_app = on_top({**CHROME, "bundle_id": "com.google.Chrome.app.cadlkienfkclaiaibeoongdcgmdikeeg"})
    assert areas(found, web_app, [at(2_000, 300, 100)]) == [("answer", "a1", "window")]


def test_on_linux_a_page_is_where_its_window_is_not_where_the_browser_says(tmp_path: Path):
    # What Chrome said on GNOME, and where GNOME said its window was
    plain = {"win": [0, 0, 1000, 700], "zoom": 1, "dpr": 1}
    x11 = {**plain, "win": [10, 42, 1000, 700], "view": [956, 569], "pointer": [700, 500, 668, 352]}
    wayland = {**plain, "view": [980, 590], "pointer": [341, 455, 331, 358]}
    window = {**CHROME, "bundle_id": "google-chrome"}

    def on(row, box, **extra):
        found = spans(write(tmp_path / "events.jsonl", [layout(0, **row)]))
        (there,) = under(found, on_top({**window, "box": box, **extra}), [(1, 700 / SCREEN[2], 500 / SCREEN[3])])
        return there and there[0]["place"]

    assert on(x11, [32, 61, 956, 656]) == (32, 148, 1, "pointer")
    assert on({**x11, "pointer": None}, [32, 61, 956, 656]) == (32, 148, 1, "window")
    # On Wayland it takes the corner of its own shadow for the screen's
    x, y, *_, by = on(wayland, [469, 155, 980, 677], adrift=True)
    assert (x, by) == (469, "pointer") and abs(y - 242) <= 2
    assert on({**wayland, "pointer": None}, [469, 155, 980, 677], adrift=True) == (469, 242, 1, "window")
    assert on(wayland, [469, 155, 980, 677]) is None  # an app that knows where it is: another window
    assert on(wayland, [469, 155, 700, 677], adrift=True) is None


def test_a_page_can_have_a_chat_beside_its_own_parts(tmp_path: Path):
    text = [{"part": 1, "box": [720, 50, 200, 400]}, {"part": 2, "box": [720, 460, 200, 40]}]
    rows = [layout(1_000, doc="x.1", boxes=text), layout(2_000, doc="x.1", boxes=text, chat=BOXES)]
    alone, both = spans(write(tmp_path / "events.jsonl", rows))
    assert (alone["chat"], [box["part"] for box in both["parts"]]) == (None, [1, 2])
    assert [box["area"] for box in both["chat"]] == ["answer", "code", "prompt", "answer", "composer"]
    points = [at(1_500, 300, 100), at(2_500, 300, 100), at(2_500, 800, 100)]
    assert areas([alone, both], WINDOWS, points) == [NOWHERE, ("answer", "a1", "window"), ("page", "", "window")]


def test_of_two_tabs_in_the_window_the_one_whose_page_is_under_the_gaze_counts(tmp_path: Path):
    # Another tab in the same window reported later: it is the one shown
    found = spans(write(tmp_path / "one.jsonl", [layout(1_000), layout(1_500, tab=8, boxes=[])]))
    assert areas(found, WINDOWS, [at(2_000, 300, 100)]) == [("page", "", "window")]
    # Split view: each tab's page fills half the window, placed by the pointer; the earlier one's is under the gaze
    half = {"view": [480, 640]}
    left = layout(1_000, **half, pointer=[100 + 100 * ZOOM, 150 + 100 * ZOOM, 100, 100])
    right = layout(1_500, tab=8, **half, pointer=[700 + 100 * ZOOM, 150 + 100 * ZOOM, 100, 100])
    found = spans(write(tmp_path / "split.jsonl", [left, right]))
    assert areas(found, WINDOWS, [at(2_000, 300, 100), at(2_000, 600, 100)]) == [
        ("answer", "a1", "pointer"),
        ("answer", "a1", "pointer"),  # 600 CSS pixels into the left page is 120 into the right one's
    ]


def test_the_summary_counts_time_per_area_and_on_each_answer(tmp_path: Path):
    unnamed = {"area": "answer", "index": 4, "box": [100, 700, 600, 80]}  # the site gave it no ID
    found = spans(write(tmp_path / "events.jsonl", [layout(1_000, boxes=[*BOXES, unnamed])]))
    rows = [{"duration_ms": d} for d in (200, 300, 100, 400, 250, 150)]
    placed = [
        ("answer", "a1", "window"),
        ("code", "a1", "pointer"),
        ("composer", "", "window"),
        ("answer", "a3", "window"),
        NOWHERE,
        ("answer", "/c/abc#4", "window"),
    ]
    report = summary(rows, found, placed)
    assert report["fixations"] == {"answer": 3, "code": 1, "composer": 1}
    assert report["seconds"] == {"answer": 0.8, "code": 0.3, "composer": 0.1}
    assert report["placed_by"] == {"pointer": 1, "window": 4}
    assert (report["answers_in_view"], report["answers_looked_at"], report["median_answer_dwell_ms"]) == (2, 2, 450)
    assert report["answer_fixations_without_id"] == 1
    assert "Alakmeh" in report["citation"]
    empty = summary([], [], [])
    assert (empty["answers_in_view"], empty["median_answer_dwell_ms"]) == (0, None)


def test_fixations_on_the_chat_get_their_area_while_the_window_log_was_kept(tmp_path: Path):
    write(tmp_path / "browser" / "events.jsonl", [layout(1_000)])
    rows = [
        {"start_unix_ms": t, "x_norm": x, "y_norm": y, "duration_ms": 100, "gaze_app": app}
        for (t, x, y), app in ((at(2_000, 300, 250), "Chrome"), (at(2_000, 300, 100), ""))
    ]
    report, table = fixations._chat_areas(tmp_path, rows, WINDOWS)
    assert (rows[0]["chat_area"], rows[0]["chat_message"]) == ("code", "a1")
    assert "chat_area" not in rows[1]  # no window row could be trusted then
    assert report["fixations"] == {"code": 1}
    assert [(row["answer"], row["fixations"], row["code_dwell_ms"]) for row in table] == [("a1", 1, 100), ("a3", 0, 0)]
    assert fixations._chat_areas(tmp_path, rows, []) is None
    assert fixations._chat_areas(tmp_path / "none", rows, WINDOWS) is None


def test_each_answer_in_view_gets_a_row_with_its_length_and_the_time_on_it(tmp_path: Path):
    chat = {"k": "chat", "role": "assistant", "site": "chatgpt", "conversation": "/c/abc", "tabId": 7, "frameId": 0}
    path = write(
        tmp_path / "events.jsonl",
        [
            {**chat, "t": 500, "messageId": "a1", "chars": 900, "text": "an answer with code"},
            {**chat, "t": 4_000, "messageId": "a1", "chars": 950, "revision": 1, "text": "edited"},  # a later change
            {**chat, "t": 200, "messageId": "a3", "chars": 80, "initial": True, "text": "from before"},
            {**chat, "t": 300, "role": "user", "messageId": "p2", "chars": 40, "text": "a prompt"},
            layout(1_000),
            layout(6_000, boxes=[BOXES[0], BOXES[1]]),  # a3 scrolled out
            {"t": 9_000, "k": "hidden", "tabId": 7, "frameId": 0},
        ],
    )
    found = spans(path)
    rows = [{"start_unix_ms": t, "duration_ms": d} for t, d in ((1_400, 200), (2_000, 300), (7_000, 250), (7_500, 100))]
    placed = [("answer", "a1", "window"), ("code", "a1", "window"), ("answer", "a1", "pointer"), ("prompt", "", "")]
    table = answers(path, found, rows, placed)
    assert [list(row) for row in table] == [list(ANSWER_FIELDS)] * 2
    assert table[0] == {
        "answer": "a1",
        "site": "chatgpt",
        "conversation": "/c/abc",
        "earlier": "no",
        "chars": 900,  # as first recorded
        "first_in_view_unix_ms": 1_000,
        "in_view_ms": 8_000,  # 1,000 to 9,000, over two layouts
        "fixations": 3,
        "dwell_ms": 750,
        "code_dwell_ms": 300,
        "first_fixation_ms": 400,
    }
    assert table[1] == {
        "answer": "a3",
        "site": "chatgpt",
        "conversation": "/c/abc",
        "earlier": "yes",  # in the conversation before the capture began
        "chars": 80,
        "first_in_view_unix_ms": 1_000,
        "in_view_ms": 5_000,
        "fixations": 0,
        "dwell_ms": 0,
        "code_dwell_ms": 0,
        "first_fixation_ms": None,
    }
    # An answer whose chat row is missing still gets its row, from the layout
    bare = write(tmp_path / "bare.jsonl", [layout(1_000)])
    lone = answers(bare, spans(bare), [], [])
    assert [(row["answer"], row["site"], row["conversation"], row["earlier"], row["chars"]) for row in lone] == [
        ("a1", None, "/c/abc", None, None),
        ("a3", None, "/c/abc", None, None),
    ]
    assert answers(bare, [], [], []) == []
