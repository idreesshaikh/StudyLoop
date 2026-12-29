"""Results somebody wrote into a table, read for StudyGaze's **Import Results…**: grades from two raters' sheet, or the
types given to each prompt in the file of ``studytrace prompts``.

    python -m studytrace.results table.csv --root recordings --result Errors --result "Finished?"

The table has the columns ``participant`` and ``session`` and one named like each result. With a row per session, a
cell is the result, and an empty one is not entered. With several rows of a session, as with one per prompt, they are
added up, and an empty cell counts nothing. It prints JSON and changes nothing.
"""

import argparse
import csv
import io
import json
import math
import re
from pathlib import Path

from .paths import studyloop_participant

YES, NO = {"x", "✓", "yes", "true"}, {"no", "false"}
# What a result's name says about its range, as in “Score (out of 20)”: nobody repeats that above a column.
RANGE = re.compile(r"\W*(?:\bout of|/|\b0 ?(?:to|[-–—])) ?\d{1,5}(?: ?points)?\W*$")


def _words(text: str) -> str:
    return " ".join(text.split()).casefold()


def _column(result: str, header: list[str], results: list[str]) -> int | None:
    """The column of a result: named like it, or like it without its range and question mark if no other result is."""
    if _words(result) in header:
        return header.index(_words(result))
    short = [RANGE.sub("", _words(name)).rstrip(" ?") for name in results]
    mine = short[results.index(result)]
    return header.index(mine) if short.count(mine) == 1 and mine in header else None


def _number(cell: str, comma: bool) -> float:
    """A cell's number; ``comma``: it may be written 3,5, as the table's columns are set apart by something else."""
    if _words(cell) in YES | NO:
        return float(_words(cell) in YES)
    value = float(cell.replace(",", ".") if comma else cell)
    if not math.isfinite(value):
        raise ValueError(cell)
    return value


def read(path: Path, root: Path, results: list[str]) -> dict:
    """``sessions``: for each session in the table its folder's IDs and ``values`` by result. ``added``: whether rows
    were added up. ``unknown``: sessions in the table that the study doesn't have. ``missing``: results without a
    column."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path.name} can't be read as text. Save it as CSV with the encoding UTF-8") from exc
    split = max(",;\t", key="".join(text.lstrip().splitlines()[:1]).count)
    lines = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=split) if any(map(str.strip, row))]
    header = [_words(cell) for cell in lines[0]] if lines else []
    if "participant" not in header:
        raise ValueError(f"{path.name} has no column “participant”")
    places = {name: at for name in results if (at := _column(name, header, results)) is not None}
    if not places:
        raise ValueError(f"{path.name} has no column named like a result of this study: {', '.join(results)}")
    known: dict[str, dict[str, tuple[str, str]]] = {}
    for meta in sorted(Path(root).glob("*/*/metadata.json")):
        person, name = meta.parent.parent.name, meta.parent.name
        known.setdefault(studyloop_participant(person), {})[name] = (person, name)
    found: dict[tuple[str, str], list[dict]] = {}
    unknown: dict[str, None] = {}
    for number, line in enumerate(lines[1:], 2):
        row = [cell.strip() for cell in line] + [""] * (len(header) - len(line))
        person = studyloop_participant(row[header.index("participant")])
        mine = known.get(person, {})
        name = row[header.index("session")] if "session" in header else next(iter(mine), "") if len(mine) < 2 else None
        if name is None:
            raise ValueError(f"{path.name} needs a column “session”: {person} has several")
        if name not in mine:
            unknown[f"{person} {name}".strip()] = None
            continue
        values = {}
        for result, place in places.items():
            try:
                values[result] = _number(row[place], split != ",") if row[place] else None
            except ValueError:
                raise ValueError(f"{path.name}, row {number}: “{row[place]}” is not a number ({result})") from None
        found.setdefault(mine[name], []).append(values)
    added = any(len(rows) > 1 for rows in found.values())
    sessions = []
    for (person, name), rows in found.items():
        given = {result: [row[result] for row in rows if row[result] is not None] for result in places}
        values = {result: round(sum(cells), 2) for result, cells in given.items() if cells or added}
        if values:
            sessions.append({"participant": person, "session": name, "values": values})
    missing = [name for name in results if name not in places]
    return {"sessions": sessions, "added": added, "unknown": list(unknown), "missing": missing}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("table", type=Path, help="a CSV file")
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--result", action="append", required=True, help="a result's name (repeatable)")
    args = parser.parse_args()
    try:
        print(json.dumps(read(args.table, args.root, args.result), ensure_ascii=False))
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
