"""Which part of a study's own web page each fixation fell on (``page_part``), and what of the page was looked at, only
shown, or never scrolled to: every heading, paragraph, list item, table row, code block and picture, from the parts and
boxes StudyBrowser reports of a page that is no AI chat (``parts`` and ``layout`` rows in ``browser/events.jsonl``).

The gaze error is about as large as a short paragraph, so each time comes with two more, as for the areas a researcher
draws (``areas``): ``low`` counts only the fixations further inside than the error at that time, ``high`` also those
outside but within it.

``python -m studytrace.page_parts --root recordings`` prints what everyone looked at as JSON, page by page, for StudyGaze.
"""

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

from .areas import GAP_MS
from .chat_areas import BROWSER, PAGE, UNKNOWN, _inside, _page

FIELDS = (
    "page",
    "part",
    "section",
    "kind",
    "text",
    "words",
    "shown_ms",
    "fixations",
    "dwell_ms",
    "dwell_low_ms",
    "dwell_high_ms",
    "visits",
    "first_fixation_ms",
)
KINDS = ("heading", "text", "list", "table", "code", "picture")


def together(pages: list[list[dict]]) -> tuple[list[tuple], list[list[tuple]]]:
    """The parts of a page that was opened several times, or by several people: what tells each part apart, in the
    page's order, and the same for each of ``pages``. Words that no opening had twice are one part, whatever heading
    was above them then (tabs and folds change it); the others are told apart by their headings and their turn."""
    twice: set[tuple] = set()
    for parts in pages:
        seen = Counter((part["kind"], part["text"]) for part in parts)
        twice.update(what for what, times in seen.items() if times > 1)
    order: list[tuple] = []
    there: set[tuple] = set()
    keys = []
    for parts in pages:
        turns: Counter = Counter()
        mine, at = [], 0  # what only one opening had goes behind the part it stood behind there
        for part in parts:
            key = (part["kind"], part["text"])
            if key in twice:
                key = (*key, part["section"])
                turns[key] += 1
                key = (*key, turns[key])
            if key not in there:
                order.insert(at, key)
                there.add(key)
            elif not (at < len(order) and order[at] == key):
                at = order.index(key)
            at += 1
            mine.append(key)
        keys.append(mine)
    return order, keys


def told(path: Path) -> dict[tuple[str, int], dict]:
    """What each part a page told of is, by its page's ``doc`` and number there. The same part of the same page is one
    however often the page was opened (``together``), and has its place in the page as its number."""
    pages: dict[str, dict[str, list[dict]]] = {}  # the parts in the page's order, by page and doc
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"parts"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not (isinstance(row, dict) and row.get("k") == "parts" and isinstance(row.get("parts"), list)):
                continue
            doc, address = row.get("doc"), row.get("conversation")
            if row.get("frameId") not in (0, None) or not isinstance(doc, str) or not isinstance(address, str):
                continue
            host = str(row.get("url") or "").partition("://")[2].partition("/")[0].lower()
            mine = pages.setdefault(f"{host}{address}", {}).setdefault(doc, [])
            for part in row["parts"]:
                if not isinstance(part, dict) or not isinstance(part.get("part"), int) or part.get("kind") not in KINDS:
                    continue
                after = part.get("after", mine[-1]["number"] if mine else 0)
                behind = next((i for i in range(len(mine) - 1, -1, -1) if mine[i]["number"] == after), -1)
                one = {key: str(part.get(key) or "") for key in ("section", "kind", "text")}
                one["words"] = part["words"] if isinstance(part.get("words"), int) else 0
                mine.insert(behind + 1, {"number": part["part"], **one})
    known: dict[tuple[str, int], dict] = {}
    for page, docs in pages.items():
        order, keys = together(list(docs.values()))
        place = {key: n for n, key in enumerate(order, 1)}
        parts: dict[tuple, dict] = {}
        for (doc, mine), what in zip(docs.items(), keys, strict=True):
            for one, key in zip(mine, what, strict=True):
                known[doc, one["number"]] = parts.setdefault(key, {**one, "page": page, "part": place[key]})
    return known


def _length(spans: list[tuple[float, float]]) -> float:
    """How long the spans last together, what two of them share once: a page can be shown in two windows."""
    total, until = 0.0, -math.inf
    for start, end in sorted(spans):
        total += max(0.0, end - max(start, until))
        until = max(until, end)
    return total


def _hits(span: dict, x: float, y: float, margin: float | None) -> tuple[int | None, bool, list[int]]:
    """The part at a point of the page (CSS pixels), the smallest where one is inside another; whether the point is
    further inside it than ``margin``; and every part no further away than that."""
    inside = [box for box in span["parts"] if _inside(box["box"], x, y)]
    on = min(inside, key=lambda box: box["box"][2] * box["box"][3], default=None)
    if margin is None:
        return on and on["part"], False, []

    def grown(box: list, by: float) -> list:
        return [box[0] - by, box[1] - by, box[2] + 2 * by, box[3] + 2 * by]

    near = [box["part"] for box in span["parts"] if _inside(grown(box["box"], margin), x, y)]
    return on and on["part"], bool(on) and _inside(grown(on["box"], -margin), x, y), near


def measure(path: Path, found: list[dict], rows: list[dict], on: list, radius) -> tuple[dict, list[dict]] | None:
    """Give each fixation on one of the pages its ``page_part`` (the page and the part's number there; empty beside the
    parts), and return the summary for ``fixations.json`` with the table for ``derived/page_parts.csv``: a row for each
    part of each page that was opened, whether or not it ever came into view (``FIELDS``). ``on`` is what
    ``chat_areas.under`` found for the fixations, and ``radius`` gives the gaze error in shares of the display's width
    at a time, or None when it was not measured. None without a page that told its parts."""
    spans = [span for span in found if span["doc"]]
    known = told(path) if spans else {}
    if not known:
        return None
    table = {
        id(part): {
            "part": part,
            "shown": [],
            "fixations": 0,
            "dwell": 0.0,
            "low": 0.0,
            "high": 0.0,
            "visits": 0,
            "looked": None,
        }
        for part in known.values()
    }

    def entry(doc: str, number: int) -> dict | None:
        part = known.get((doc, number))
        return table[id(part)] if part else None

    for span in spans:
        for box in span["parts"]:
            if one := entry(span["doc"], box["part"]):
                one["shown"].append((span["start_ms"], span["end_ms"]))
    fixations: dict[str, int] = {}
    seconds: dict[str, float] = {}
    by: dict[str, int] = {}
    last, until = None, 0.0
    for row, there in zip(rows, on, strict=True):
        if there is None or not there[0]["doc"]:
            last = None
            continue
        span, x, y, across = there
        page, one, kind = _page(span, x, y), None, UNKNOWN
        if span["place"] is not None:
            zoom, placed_by = span["place"][2:]
            by[placed_by] = by.get(placed_by, 0) + 1
            kind = PAGE if page else BROWSER
        if page:
            error = radius(row["start_unix_ms"]) if radius else None
            number, well_inside, near = _hits(span, *page, None if error is None else error * across / zoom)
            if one := number and entry(span["doc"], number):
                kind = one["part"]["kind"]
                row["page_part"] = f"{one['part']['page']}#{one['part']['part']}"
                one["fixations"] += 1
                one["dwell"] += row["duration_ms"]
                one["low"] += row["duration_ms"] if well_inside else 0.0
                one["visits"] += one is not last or row["start_unix_ms"] - until > GAP_MS
                one["looked"] = row["start_unix_ms"] if one["looked"] is None else one["looked"]
            for other in near:
                if beside := entry(span["doc"], other):
                    beside["high"] += row["duration_ms"]
        last, until = one, row["start_unix_ms"] + row["duration_ms"]
        fixations[kind] = fixations.get(kind, 0) + 1
        seconds[kind] = seconds.get(kind, 0.0) + row["duration_ms"] / 1000
    ordered = sorted(table.values(), key=lambda one: (one["part"]["page"], one["part"]["part"]))
    pages = list(dict.fromkeys(part["page"] for part in known.values()))
    ordered.sort(key=lambda one: pages.index(one["part"]["page"]))  # the pages as they were opened
    result = []
    for one in ordered:
        first = min((start for start, _ in one["shown"]), default=None)
        result.append(
            {
                **{key: one["part"][key] for key in ("page", "part", "section", "kind", "text", "words")},
                "shown_ms": round(_length(one["shown"])),
                "fixations": one["fixations"],
                "dwell_ms": round(one["dwell"]),
                "dwell_low_ms": round(one["low"]) if radius else None,
                "dwell_high_ms": round(one["high"]) if radius else None,
                "visits": one["visits"],
                "first_fixation_ms": round(max(0.0, one["looked"] - first))
                if one["looked"] is not None and first is not None
                else None,
            }
        )
    summary = {
        "source": "browser/events.jsonl (StudyBrowser's parts and layout rows: the headings, paragraphs, list items, table "
        "rows, code blocks and pictures of a page's main content, and the boxes of those in view, sent when they "
        "changed and every 10 s while the page was shown)",
        "rule": "the part under the fixation's centre at its start, the smallest where one is inside another, where the "
        "browser's window the page was in was on top there by windows.jsonl; 'page' beside the parts, 'browser' on the "
        "window around the page, 'unknown' when where the page was could not be told. A layout holds until the next, "
        "until its page is hidden or replaced or the recording stops, or for 25 s",
        "fixations": dict(sorted(fixations.items(), key=lambda item: -item[1])),
        "seconds": {name: round(seconds[name], 1) for name in sorted(seconds, key=lambda name: -seconds[name])},
        "placed_by": dict(sorted(by.items())),
        "pages": len(pages),
        "parts": len(result),
        "shown": sum(row["shown_ms"] > 0 for row in result),
        "looked_at": sum(row["fixations"] > 0 for row in result),
    }
    return summary, result


def read(session: Path) -> list[dict]:
    """A session's ``derived/page_parts.csv``, with numbers as numbers; empty without one."""
    path = Path(session) / "derived" / "page_parts.csv"
    if path.is_symlink() or not path.is_file():
        return []
    words = ("page", "section", "kind", "text")
    with path.open(encoding="utf-8", newline="") as f:
        return [
            {key: value if key in words else int(value) if value else None for key, value in row.items()}
            for row in csv.DictReader(f)
        ]


def study(root: Path, study_id: str | None = None, pilots=()) -> dict:
    """What every session that counts looked at of the pages the study recorded: each page with the condition of every
    session that opened it, and its parts in order, each with ``[which of these sessions, ms in view, ms looked at]``."""
    from .fixations import out_of_date
    from .methods_report import _finished

    notes: list[str] = []
    pages: dict[str, dict[tuple, list[dict]]] = {}  # each session's rows, by page
    for name, folder, _, about in _finished(root, study_id, pilots, notes):
        try:
            found = [] if out_of_date(folder) else read(folder)
        except (OSError, ValueError) as exc:
            notes.append(f"{name}: derived/page_parts.csv can't be read: {exc}")
            continue
        for row in found:
            pages.setdefault(row["page"], {}).setdefault((name, about.get("condition")), []).append(row)
    result = []
    for page, sessions in sorted(pages.items(), key=lambda one: -len(one[1])):
        order, keys = together(list(sessions.values()))
        parts: dict[tuple, dict] = {}
        for place, (rows, mine) in enumerate(zip(sessions.values(), keys, strict=True)):
            for row, key in zip(rows, mine, strict=True):
                part = parts.setdefault(key, {**{name: row[name] for name in ("section", "kind", "text")}, "looks": []})
                part["looks"].append([place, row["shown_ms"], row["dwell_ms"]])
        conditions = [condition for _, condition in sessions]
        result.append({"page": page, "conditions": conditions, "parts": [parts[key] for key in order]})
    return {"pages": result, "notes": notes}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--study", help="only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID to leave out (repeatable)")
    args = parser.parse_args()
    print(json.dumps(study(args.root, args.study, set(args.pilot)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
