"""Which part of an AI chat in Chrome each fixation fell on (``chat_area``): an answer, the code in one, a prompt or the
composer, from the boxes StudyBrowser reports of the chat in view (``layout`` rows in ``browser/events.jsonl``), as
Alakmeh, D'Angelo and Fritz (2026) took each Copilot suggestion's box from the page and counted the fixations inside it.
``page_parts`` does the same for the parts of any other page, whose layouts come with a ``doc``, and with the chat
beside them (``chat``) where the page is a study's own prototype that marks its messages."""

from __future__ import annotations

import bisect
import json
import math
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .suggestions import CITATION

AREAS = ("composer", "code", "answer", "prompt")  # looked for in this order: the composer floats over the conversation
PAGE, BROWSER, UNKNOWN = "page", "browser", "unknown"
# After these a tab's page is no longer on the screen as it was: hidden, its tab closed (or given a new ID), frozen or
# discarded, or the page replaced by another (`left`, from StudyBrowser's service worker).
ENDS = ("hidden", "closed", "frozen", "discarded", "left")
STOP = "browser-watch-stop"  # the end of the recording, on StudyGaze's clock
LAPSE_MS = 25_000  # a page that is shown sends its layout every 10 s; one not heard from for longer is not believed
WINDOW_PT = 4  # how far apart each edge of the window Chrome gave and the one the system logged may be (points)
SHADOW_PT = 40  # the widest shadow a browser on Linux may count as part of its window; Chrome's is 10 to 25
POINTER_PT = 2  # how far outside the window a viewport placed by the pointer may start: their rounding, at zoom 1
# The most of the window above the page: tabs and toolbar (87 pt in Chrome for Testing 151 on macOS, measured
# headless), a bookmarks bar and an infobar.
TOOLBAR_PT = 160
MAX_BOXES = 5000
# The Chrome window under the gaze: Chrome, its channels and its installed web apps (com.google.Chrome.app.*), or
# another Chromium browser StudyBrowser can be loaded in, as macOS and as Linux name them. A window of another app with
# the same bounds is not it.
CHROMIUM = (
    "com.google.chrome",
    "org.chromium.",
    "com.microsoft.edgemac",
    "com.brave.browser",
    "company.thebrowser.",
    "com.vivaldi.",
    "com.operasoftware.",
    "google-chrome",
    "chromium",
    "microsoft-edge",
    "brave-browser",
    "vivaldi",
    "opera",
)
NOWHERE = ("", "", "")


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _numbers(value, n: int) -> bool:
    return isinstance(value, list) and len(value) == n and all(_number(v) for v in value)


def _zoom(span: dict, width: float) -> float | None:
    """The page's zoom when it drew the row, in a window ``width`` points wide. The service worker reads the tab's zoom
    as the row passes (``zoom``), which is right when the page then fills the window. Else it may have changed since:
    the page's ``devicePixelRatio`` (``dpr``) is its zoom times the display's scale (1 or 2 on a Mac), as it was when
    the row was measured, so the zoom is the one of ``dpr / 1``, ``dpr / 2`` or ``dpr / 3`` nearest the worker's."""
    zoom, dpr = span["zoom"], span["dpr"]
    if not (_number(zoom) and zoom > 0):
        return None
    if not (_number(dpr) and dpr > 0) or abs(span["view"][0] * zoom - width) <= max(POINTER_PT, zoom):
        return zoom
    return min((dpr / scale for scale in (1, 2, 3)), key=lambda z: abs(z - zoom))


def _shift(win: list, window: dict) -> tuple[float, float] | None:
    """What to add to a point as a browser counts it to get where it is on the screen, None when the window is not the
    browser's. On Linux a browser counts its window's shadow as part of it, and on Wayland no app is told where on the
    screen its windows are (``adrift``), so there only the size tells them apart."""
    x, y, width, height = window["box"]
    beside, above = (win[2] - width) / 2, (win[3] - height) / 2  # the shadow, almost the same on every side
    if not all(-WINDOW_PT <= 2 * shadow <= 2 * SHADOW_PT for shadow in (beside, above)):
        return None
    dx, dy = x - win[0] - beside, y - win[1] - above
    if window.get("adrift"):
        return dx, dy
    return (0, 0) if max(abs(dx), abs(dy)) <= WINDOW_PT else None


def _place(span: dict, window: dict) -> tuple[float, float, float, str] | None:
    """Where the viewport's top left was on the screen (points) and the zoom, and what placed it: the pointer, whose
    position Chrome gives on the screen in points and in the page in CSS pixels (screen = origin + page x zoom), or else
    the window (one ``_shift`` knows), whose viewport fills its width and bottom. None when neither can: no zoom, the
    page pinched on the trackpad (``pinch``), or no pointer since the window, the viewport or the zoom changed and the
    viewport narrower than the window (a side panel, or developer tools docked at the side) or more than ``TOOLBAR_PT``
    below its top (developer tools docked at the bottom). The tolerance for rounding grows with the zoom: the viewport's
    size in CSS pixels is whole."""
    wx, wy, ww, wh = window["box"]
    zoom = _zoom(span, ww)
    if zoom is None or span["pinch"] != 1:
        return None
    vw, vh = span["view"][0] * zoom, span["view"][1] * zoom
    slack = max(POINTER_PT, zoom)
    pointer = span["pointer"]
    if _numbers(pointer, 4):
        dx, dy = _shift(span["win"], window)
        ox, oy = pointer[0] - pointer[2] * zoom + dx, pointer[1] - pointer[3] * zoom + dy
        if wx - slack <= ox <= wx + ww - vw + slack and wy - slack <= oy <= wy + wh - vh + slack:
            return ox, oy, zoom, "pointer"
    if abs(vw - ww) <= slack and -slack <= wh - vh <= TOOLBAR_PT:
        return wx, wy + wh - vh, zoom, "window"
    return None


def _message(box: dict, conversation) -> tuple[str, bool]:
    """A message's key, as the chat rows give it, and whether it is the site's own ID: else the conversation's path and
    the message's place among those on the page, which moves when the site loads or lets go of older turns."""
    if isinstance(box.get("id"), str) and box["id"]:
        return "".join(c if c.isprintable() else "?" for c in box["id"][:200]), True
    index = box.get("index")
    if isinstance(index, int) and not isinstance(index, bool) and index >= 0 and isinstance(conversation, str):
        return f"{conversation[:200]}#{index}", False
    return "", False


def _drawn(boxes: list) -> list[dict]:
    return [
        box
        for box in boxes[:MAX_BOXES]
        if isinstance(box, dict) and _numbers(box.get("box"), 4) and box["box"][2] > 0 and box["box"][3] > 0
    ]


def _chat(boxes: list, conversation) -> list[dict]:
    """The parts of a chat among the boxes."""
    kept = []
    for box in _drawn(boxes):
        if box.get("area") in AREAS:
            message, own = ("", False) if box["area"] == "composer" else _message(box, conversation)
            kept.append({"area": box["area"], "box": box["box"], "message": message, "own_id": own})
    return kept


def _layout(row: dict, at: float) -> dict | None:
    win, view, boxes = row.get("win"), row.get("view"), row.get("boxes")
    if not (
        _numbers(win, 4)
        and win[2] > 0
        and win[3] > 0
        and _numbers(view, 2)
        and view[0] > 0
        and view[1] > 0
        and isinstance(boxes, list)
        and len(boxes) <= MAX_BOXES
    ):
        return None
    chat = row.get("chat") if "doc" in row else boxes
    return {
        "tab": row.get("tabId"),
        "url": row.get("url"),
        "doc": row.get("doc"),
        "address": (_host(row.get("url")), row.get("conversation")),
        "start_ms": at,
        "end_ms": at + LAPSE_MS,
        "win": win,
        "view": view,
        "zoom": row.get("zoom"),
        "dpr": row.get("dpr"),
        "pinch": row.get("pinch", 1),
        "pointer": row.get("pointer"),
        "parts": [
            {"part": box["part"], "box": box["box"]}
            for box in (_drawn(boxes) if "doc" in row else [])
            if isinstance(box.get("part"), int)
        ],
        "chat": _chat(chat, row.get("conversation")) if isinstance(chat, list) else None,
    }


def _host(url) -> str | None:
    try:
        return urlsplit(url).netloc.lower() if isinstance(url, str) else None
    except ValueError:
        return None


def _moved(row: dict, span: dict) -> bool:
    """A route change Chrome reported (``nav`` via ``hint``, from the service worker) to another conversation than the
    layout's. The page's own rows give the address it was loaded at, which a route change does not alter, so a layout's
    conversation is its own (``conversation``, the page's path then)."""
    if row.get("k") != "nav" or row.get("via") != "hint" or not isinstance(row.get("url"), str):
        return False
    try:
        parts = urlsplit(row["url"])
    except ValueError:
        return True
    way = f"#{parts.fragment}" if parts.fragment.startswith(("/", "!/")) else ""  # an app's own address
    return (parts.netloc.lower(), parts.path + way) != span["address"]


def spans(path: Path) -> list[dict]:
    """The layouts StudyBrowser reported, of chats and (with a ``doc``) of other pages, each holding from its time until
    the next from its tab, until that tab's page was hidden, the tab closed, frozen or discarded, the page replaced or
    its route moved to another conversation, until the recording stopped, or for ``LAPSE_MS`` (the page sends its layout every 10 s while shown; one that crashed sends nothing):
    ``{"tab", "url", "doc", "address", "start_ms", "end_ms", "win", "view", …, "parts", "chat"}``, oldest first;
    ``chat`` is None on a page without one. Only the top frame's rows count (``frameId`` 0, or none from the service worker). A layout row that cannot be used ends the one
    before it. A break in the connection to Chrome ends none: the pages keep their rows until it is back. A linked file
    is not read."""
    if path.is_symlink() or not path.is_file():
        return []
    kinds = ("layout", "nav", *ENDS)
    needles = tuple(f'"{kind}"' for kind in (*kinds, STOP))
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f):
            # Most rows, the page's text among them, are none of these: they are not parsed.
            if not any(needle in line for needle in needles):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or (row.get("k") not in kinds and row.get("kind") != STOP):
                continue
            at = row.get("t") if _number(row.get("t")) else row.get("receivedAt", row.get("at"))
            if row.get("kind") == STOP:
                try:
                    at = datetime.fromisoformat(str(row.get("endedAt")).replace("Z", "+00:00")).timestamp() * 1000
                except ValueError:
                    continue
            if _number(at):
                rows.append((at, n, row))
    rows.sort(key=lambda item: item[:2])
    found: list[dict] = []
    holding: dict = {}
    for at, _, row in rows:
        if row.get("kind") == STOP:
            for span in holding.values():
                span["end_ms"] = min(span["end_ms"], at)
            holding.clear()
            continue
        if row.get("frameId") not in (0, None):
            continue
        tab = row.get("tabId")
        span = holding.get(tab)
        if span and at >= span["end_ms"]:
            del holding[tab]
            span = None
        if span and (row.get("k") in ("layout", *ENDS) or _moved(row, span)):
            span["end_ms"] = at
            del holding[tab]
        if row.get("k") == "layout" and (new := _layout(row, at)) is not None:
            holding[tab] = new
            found.append(new)
    return found


def _inside(box: list, x: float, y: float) -> bool:
    return box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


def _page(span: dict, x: float, y: float) -> tuple[float, float] | None:
    """Where on the page (CSS pixels from the viewport's top left) a point on the screen was, or None when it was not
    on it or where the page was is not known."""
    if span["place"] is None:
        return None
    ox, oy, zoom, _ = span["place"]
    px, py = (x - ox) / zoom, (y - oy) / zoom
    return (px, py) if 0 <= px < span["view"][0] and 0 <= py < span["view"][1] else None


def _area(span: dict, x: float, y: float) -> tuple[str, str, str]:
    if span["place"] is None:
        return UNKNOWN, "", ""
    by = span["place"][3]
    if (page := _page(span, x, y)) is None:
        return BROWSER, "", by  # the window's tabs, toolbar or side panel
    px, py = page
    for area in AREAS:
        for box in span["chat"]:
            if box["area"] == area and _inside(box["box"], px, py):
                return area, box["message"], by
    return PAGE, "", by


def under(found: list[dict], windows: list[dict], points) -> list[tuple[dict, float, float, float] | None]:
    """For each gaze point ``(unix_ms, x_norm, y_norm)`` on the participant display, or None: the layout in force then
    with where its page was (``place``), the point and the display's width in points, where the window on top under it, by
    the windows logged then (``windows.jsonl``), is a Chromium browser's (``CHROMIUM``) and the one the layout was in;
    None elsewhere. Of two tabs in that window (side by side in split view), the one whose page the point is on, else the
    one heard from last."""
    by_tab: dict = {}
    for span in found:
        by_tab.setdefault(span["tab"], []).append(span)
    starts = {tab: [span["start_ms"] for span in rows] for tab, rows in by_tab.items()}
    times = [row["unix_ms"] for row in windows]
    placed = []
    for point in points:
        if point is None:
            placed.append(None)
            continue
        unix_ms, x_norm, y_norm = point
        i = bisect.bisect_right(times, unix_ms) - 1
        if i < 0 or windows[i]["windows"] is None or not (math.isfinite(x_norm) and math.isfinite(y_norm)):
            placed.append(None)
            continue
        sx, sy, sw, sh = windows[i]["screen"]
        x, y = sx + x_norm * sw, sy + y_norm * sh
        top = next((w for w in windows[i]["windows"] if _inside(w["box"], x, y)), None)
        held = []
        if top is not None and str(top.get("bundle_id") or "").lower().startswith(CHROMIUM):
            for tab, rows in by_tab.items():
                j = bisect.bisect_right(starts[tab], unix_ms) - 1
                if j < 0 or unix_ms >= rows[j]["end_ms"] or _shift(rows[j]["win"], top) is None:
                    continue
                held.append(({**rows[j], "place": _place(rows[j], top)}, x, y, sw))
        placed.append(max(held, key=lambda on: (_page(*on[:3]) is not None, on[0]["start_ms"]), default=None))
    return placed


def areas(found: list[dict], windows: list[dict], points) -> list[tuple[str, str, str]]:
    """``(area, message, placed_by)`` for each point ``under`` finds on a chat, ``NOWHERE`` for the others. ``area`` is
    one of ``AREAS``, ``page`` for the rest of the page, ``browser`` for the window around it, or ``unknown`` when where
    the page was on the screen cannot be told."""
    on = under(found, windows, points)
    return [NOWHERE if one is None or one[0]["chat"] is None else _area(*one[:3]) for one in on]


ANSWER_FIELDS = (
    "answer",
    "site",
    "conversation",
    "earlier",
    "chars",
    "first_in_view_unix_ms",
    "in_view_ms",
    "fixations",
    "dwell_ms",
    "code_dwell_ms",
    "first_fixation_ms",
)


def _answer_rows(path: Path) -> dict[str, dict]:
    """The first chat row recorded of each answer with the site's own ID (``messageId``): its site, conversation,
    length and whether it was in the conversation before (``initial``). Only lines with an answer are parsed."""
    first: dict[str, dict] = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"chat"' not in line or '"assistant"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not (isinstance(row, dict) and row.get("k") == "chat" and row.get("role") == "assistant"):
                continue
            key, _ = _message({"id": row.get("messageId")}, None)
            at = row.get("t")
            if key and _number(at) and (key not in first or at < first[key]["t"]):
                first[key] = row
    return first


def answers(path: Path, found: list[dict], rows: list[dict], placed: list[tuple[str, str, str]]) -> list[dict]:
    """One row per answer in view at some time, by the site's own ID, for ``derived/chat_answers.csv`` (``ANSWER_FIELDS``,
    in the order they first came into view): from the chat rows its site, conversation, whether it was there before the
    capture began (``earlier``) and its length (``chars``, of its text as first recorded); from the layouts when it
    first came into view and for how long it was (``in_view_ms``: its page shown and part of it in the viewport, its
    window perhaps behind another); and from the fixations the number on it or its code, their time (``dwell_ms``, and
    ``code_dwell_ms`` on its code) and the time from its first coming into view to the first of them
    (``first_fixation_ms``), as Alakmeh et al. (2026) measured each suggestion from its showing."""
    shown: dict[str, list] = {}
    for span in found:
        for message in dict.fromkeys(b["message"] for b in span["chat"] if b["area"] == "answer" and b["own_id"]):
            seen = shown.setdefault(message, [span["start_ms"], 0.0, span["address"][1]])
            seen[0] = min(seen[0], span["start_ms"])
            seen[1] += span["end_ms"] - span["start_ms"]
    looked: dict[str, list] = {}
    for row, (area, message, _) in zip(rows, placed, strict=True):
        if area in ("answer", "code") and message in shown:
            on = looked.setdefault(message, [0, 0.0, 0.0, math.inf])
            on[0] += 1
            on[1] += row["duration_ms"]
            on[2] += row["duration_ms"] if area == "code" else 0.0
            on[3] = min(on[3], row["start_unix_ms"])
    recorded = _answer_rows(path) if shown else {}
    table = []
    for message, (first, in_view, path_then) in sorted(shown.items(), key=lambda item: item[1][0]):  # page order ties
        chat = recorded.get(message, {})
        count, dwell, code, start = looked.get(message, (0, 0.0, 0.0, math.inf))
        table.append(
            {
                "answer": message,
                "site": chat.get("site") if isinstance(chat.get("site"), str) else None,
                "conversation": chat["conversation"] if isinstance(chat.get("conversation"), str) else path_then,
                "earlier": "yes" if chat.get("initial") is True else "no" if chat else None,
                "chars": chat["chars"] if _number(chat.get("chars")) and chat["chars"] >= 0 else None,
                "first_in_view_unix_ms": round(first),
                "in_view_ms": round(in_view),
                "fixations": count,
                "dwell_ms": round(dwell),
                "code_dwell_ms": round(code),
                "first_fixation_ms": round(start - first) if count else None,
            }
        )
    return table


def summary(rows: list[dict], found: list[dict], placed: list[tuple[str, str, str]]) -> dict:
    """For ``fixations.json``: the fixations and seconds per chat area, how the page was put on the screen for them, and
    of the answers in view at some time, how many were looked at (a fixation on them or their code) and the median of
    the time on each of those. Answers count only by the site's own ID: a place on the page can name another answer
    later. The fixations on answers without one are counted apart (``answer_fixations_without_id``)."""
    fixations: dict[str, int] = {}
    seconds: dict[str, float] = {}
    by: dict[str, int] = {}
    dwell: dict[str, float] = {}
    own = {box["message"] for span in found for box in span["chat"] if box["own_id"]}
    unidentified = 0
    for row, (area, message, placed_by) in zip(rows, placed, strict=True):
        if not area:
            continue
        fixations[area] = fixations.get(area, 0) + 1
        seconds[area] = seconds.get(area, 0.0) + row["duration_ms"] / 1000
        if placed_by:
            by[placed_by] = by.get(placed_by, 0) + 1
        if area in ("answer", "code") and message in own:
            dwell[message] = dwell.get(message, 0.0) + row["duration_ms"]
        elif area in ("answer", "code"):
            unidentified += 1
    in_view = {box["message"] for span in found for box in span["chat"] if box["area"] == "answer" and box["own_id"]}
    times = sorted(dwell.values())
    middle = len(times) // 2
    return {
        "source": "browser/events.jsonl (StudyBrowser's layout rows on pages with an AI chat: the boxes of the messages in view, "
        "the code in answers and the composer, sent when they changed and every 10 s while the page was shown)",
        "rule": "the area under the fixation's centre at its start, where the Chrome window the chat was in was on top "
        "there by windows.jsonl: the composer, then code in an answer, then an answer or a prompt, else the rest of the "
        "page; the window around the page is 'browser', and 'unknown' when where the page was could not be told. A "
        "layout holds until the next, until its page is hidden, replaced or moved to another conversation or the "
        "recording stops, or for 25 s",
        "citation": CITATION,
        "fixations": dict(sorted(fixations.items(), key=lambda item: -item[1])),
        "seconds": {name: round(seconds[name], 1) for name in sorted(seconds, key=lambda name: -seconds[name])},
        "placed_by": dict(sorted(by.items())),
        "answers_in_view": len(in_view),
        "answers_looked_at": len(dwell),
        "answer_fixations_without_id": unidentified,
        "median_answer_dwell_ms": (
            round(times[middle] if len(times) % 2 else (times[middle - 1] + times[middle]) / 2) if times else None
        ),
    }
