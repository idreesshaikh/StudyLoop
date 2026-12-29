"""What an experiment showed, and when: the trials its script wrote down while sessions were recorded.

    studytrace trials experiment.csv --root recordings

A script on the same computer, in PsychoPy or anything else, writes a row when something appears: the time on its
clock and a name, such as ``time.time()`` and ``image 3``. A trial lasts until the next row, and a row without a name
ends it. One file may cover many sessions: every row goes to the session it falls in, as its ``trials.csv``.
"""

import argparse
import csv
import math
import re
from bisect import bisect_left, bisect_right
from pathlib import Path

from .fixations import _replace
from .recorders import unix_ms
from .timeline import _session_window

FILE = "trials.csv"
RATINGS = "ratings.csv"


def _time(text: str) -> float:
    """Unix ms from seconds or milliseconds since 1970, or from a date and time with its zone, as PsychoPy writes it."""
    try:
        value = float(text)
    except ValueError:
        iso = re.sub(r"^(\d{4}-\d\d-\d\d)[_ ]", r"\1T", text.strip())
        return float(unix_ms(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", iso)))
    if 1e9 <= value < 1e10:
        return round(value * 1000, 3)
    if 1e12 <= value < 1e13:
        return value
    raise ValueError("not a time since 1970")


def rows(path: Path) -> list[tuple[float, str]]:
    """(Unix ms, name) for each row: from the columns ``time`` and ``trial``, or without such a header the first two."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").lstrip().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path.name} can't be read as text") from exc
    found: list[tuple[float, str]] = []
    at, named = 0, 1
    for n, row in enumerate(csv.reader(lines, delimiter=max(",;\t", key="".join(lines[:1]).count)), 1):
        if not any(cell.strip() for cell in row):
            continue
        try:
            time = _time(row[at])
        except (IndexError, ValueError):
            if n > 1:
                raise ValueError(
                    f"{path.name}, row {n}: “{row[at] if at < len(row) else ''}” is not a time on this computer's clock, "
                    "such as Python's time.time()"
                ) from None
            header = [cell.strip().lower() for cell in row]
            at = header.index("time") if "time" in header else 0
            named = header.index("trial") if "trial" in header else 1
            continue
        found.append((time, " ".join(row[named].split()) if named < len(row) else ""))
    return found


def read(session: Path, start: float, end: float) -> list[tuple[str, float, float]]:
    """(name, from, to) for each trial, in Unix ms and in order; none without the file."""
    path = Path(session) / FILE
    if path.is_symlink() or not path.is_file():
        return []
    marks = sorted(mark for mark in rows(path) if start <= mark[0] <= end)
    ends = [time for time, _ in marks[1:]] + [end]
    return [(name, time, until) for (time, name), until in zip(marks, ends, strict=True) if name and until > time]


def places(session: Path) -> dict[str, dict[str, float]]:
    """Where the picture of each trial stood, as shares of the screen: what showed it can write that down in the columns
    ``x``, ``y``, ``width`` and ``height``, as StudyGaze does."""
    path = Path(session) / FILE
    if path.is_symlink() or not path.is_file():
        return {}
    found = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                place = {key: float(row[key]) for key in ("x", "y", "width", "height")}
            except (KeyError, TypeError, ValueError):
                continue
            name = " ".join((row.get("trial") or "").split())
            if name and all(map(math.isfinite, place.values())) and place["width"] > 0 and place["height"] > 0:
                found[name] = place
    return found


def in_pixels(place: dict | None, display) -> dict[str, float | None]:
    """A place in the pixels of the participant's display, as the fixations have theirs; empty without either."""
    try:
        width, height = display
        sides = {"x": width, "y": height, "width": width, "height": height}
        return {f"{key}_px": round(place[key] * side, 1) for key, side in sides.items()}
    except (TypeError, ValueError):
        return dict.fromkeys(("x_px", "y_px", "width_px", "height_px"))


def ratings(session: Path) -> dict[str, dict[str, int]]:
    """What the participant rated each trial with, by trial and ``questionnaire/question``: StudyGaze asks after each
    picture. A file from before 12-28 names statements, which were one questionnaire."""
    path = Path(session) / RATINGS
    found: dict[str, dict[str, int]] = {}
    if path.is_file() and not path.is_symlink():
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if not (row["rating"] or "").isdigit():  # cut off when the app or the computer stopped
                    continue
                question = (
                    f"{row['questionnaire']}/{row['question']}"
                    if "question" in row
                    else f"statements/{row['statement']}"
                )
                found.setdefault(" ".join(row["trial"].split()), {})[question] = int(row["rating"])
    return found


def assign(root: Path, files: list[Path]) -> tuple[int, int, int]:
    """Gives each finished session the rows that fall in it, replacing those it had: sessions, trials, rows left over."""
    marks = sorted({mark for path in files for mark in rows(path)})
    if not any(name for _, name in marks):
        raise ValueError("there are no trials in " + " or ".join(path.name for path in files))
    times = [time for time, _ in marks]
    sessions = trials = 0
    used: set[int] = set()
    for meta in sorted(Path(root).glob("*/*/metadata.json")):
        _, start, end, problem = _session_window(meta.parent)
        if problem or not math.isfinite(start) or not math.isfinite(end):
            continue
        inside = range(bisect_left(times, start), bisect_right(times, end))
        mine = [marks[i] for i in inside]
        if count := sum(1 for _, name in mine if name):

            def write(out, mine: list = mine) -> None:
                csv.writer(out, lineterminator="\n").writerows([("time", "trial"), *mine])

            _replace(meta.parent / FILE, write)
            sessions, trials = sessions + 1, trials + count
            used.update(inside)
    if not sessions:
        raise ValueError(
            "none of these times falls in a session of this study. The script must run on the computer that records, "
            "and write its clock, such as Python's time.time()"
        )
    return sessions, trials, len(marks) - len(used)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path, help="CSV files with a time and a name in each row")
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    args = parser.parse_args()
    try:
        sessions, trials, left = assign(args.root, args.files)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{trials} trial{'s' if trials != 1 else ''} in {sessions} session{'s' if sessions != 1 else ''}", end="")
    print(f"; {left} row{'s' if left != 1 else ''} outside every session" if left else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
