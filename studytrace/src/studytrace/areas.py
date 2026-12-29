"""Time and fixations on the areas a researcher drew on the videos: one session's, or one table for a whole study with
a row per session and area. It needs the sessions' fixations, and writes only the files it is given.

    studytrace areas P07 S01 --root recordings
    studytrace areas --root recordings --out areas.csv --visits visits.csv
    studytrace areas --root recordings --pictures Paintings --json

A session's ``areas.json`` holds ``{"areas": [...]}``, each with a ``name``; ``x``, ``y``, ``width`` and ``height`` as shares of the
screen; ``from_ms`` and ``to_ms`` from the session's start (left out: from its start, to its end); ``app``, when the area only
counts while that app is under the gaze; and ``trial``, when it only counts in the trials of that name (``trials.py``).
Rows with the same name are one area that moved. In a session with trials a table has a row per area and trial.

The study's own pictures take areas once for every session: ``pictures/<folder>/areas.json`` holds them as shares of the
picture named by ``trial``, or of every picture without one, and each session has them where its pictures stood.

A fixation counts for an area when its centre lies in it. The measured gaze error is about as large as many areas, so
each time comes with two more: ``low`` counts only the fixations further inside than the error at that time, ``high``
also those outside but within it. Of a fixation that outlasts its trial, only the time in the trial counts.
"""

import argparse
import csv
import json
import math
import statistics
from bisect import bisect_right
from pathlib import Path

import numpy as np

from .ai_methods import _count, _list
from .fixations import _cell, _replace, out_of_date
from .gaze_error import measured_error
from .methods_report import _finished
from .overview import _apps, _json, _stale_ms
from .paths import studyloop_participant, validate_ids
from .timeline import _foreground, _session_window
from .trials import in_pixels, places, ratings
from .trials import read as trials_of

GAP_MS = 1000.0  # without a fixation for this long, the eyes may have been elsewhere: the visit is over
FIELDS = (
    "participant",
    "session",
    "condition",
    "task",
    "area",
    "trial",
    "size",
    "x_px",
    "y_px",
    "width_px",
    "height_px",
    "shown_ms",
    "fixations",
    "dwell_ms",
    "dwell_low_ms",
    "dwell_high_ms",
    "dwell_share",
    "visits",
    "mean_fixation_ms",
    "first_fixation_ms",
    "error_deg",
)
VISIT_FIELDS = (*FIELDS[:6], "start_ms", "end_ms", "fixations", "dwell_ms")


class AreaError(ValueError):
    """The session has no areas or no fixations, or they can't be read."""


def _number(value, low: float, high: float) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and low <= value <= high


def _drawn(path: Path) -> list[dict]:
    """The areas in an ``areas.json``, checked: each names what is wrong with it. None without the file."""
    try:
        areas = json.loads(path.read_text(encoding="utf-8"))["areas"]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AreaError(f"{path.name} can't be read: {exc}") from exc
    if not isinstance(areas, list):
        raise AreaError(f"{path.name} can't be read: “areas” is not a list")
    for n, area in enumerate(areas, 1):
        if not isinstance(area, dict) or not isinstance(area.get("name"), str) or not area["name"].strip():
            raise AreaError(f"{path.name}: area {n} has no name")
        where = f"{path.name}: “{area['name']}”"
        x, y, width, height = (area.get(key) for key in ("x", "y", "width", "height"))
        if not (_number(x, 0, 1) and _number(y, 0, 1) and _number(width, 0, 1) and _number(height, 0, 1)):
            raise AreaError(f"{where} needs x, y, width and height as shares of the screen, 0 to 1")
        if width == 0 or height == 0 or x + width > 1.000001 or y + height > 1.000001:
            raise AreaError(f"{where} is empty or reaches past the screen")
        since, until = area.get("from_ms"), area.get("to_ms")
        if any(value is not None and not _number(value, 0, math.inf) for value in (since, until)) or (
            until is not None and until <= (since or 0)
        ):
            raise AreaError(f"{where} needs from_ms and to_ms in order, from the session's start")
        for key in ("app", "trial"):
            if area.get(key) is not None and not isinstance(area[key], str):
                raise AreaError(f"{where}: {key} must be a name")
    return areas


def _pictures(session: Path) -> str | None:
    """The folder in the study's ``pictures`` that a session's came from."""
    plan = _json(session / "studygaze-study.json").get("plan")
    pictures = plan.get("pictures") if isinstance(plan, dict) else None
    folder = pictures.get("folder") if isinstance(pictures, dict) else None
    return folder if isinstance(folder, str) and Path(folder).name == folder and not folder.startswith(".") else None


def load(session: Path) -> list[dict]:
    """A session's areas: those drawn on its video, and those drawn on the study's pictures, where each stood."""
    drawn = _drawn(session / "areas.json")
    if folder := _pictures(session):
        stood = places(session)
        for area in _drawn(session.parent.parent / "pictures" / folder / "areas.json"):
            for trial, place in stood.items():
                if not area.get("trial") or area["trial"] == trial:
                    on_screen = {
                        "x": place["x"] + area["x"] * place["width"],
                        "y": place["y"] + area["y"] * place["height"],
                        "width": area["width"] * place["width"],
                        "height": area["height"] * place["height"],
                    }
                    drawn.append({"name": area["name"], "trial": trial, **on_screen})
    if not drawn:
        raise AreaError("no areas are drawn on its video or pictures")
    return drawn


def _fixations(session: Path, start: float, spans: dict) -> list[dict]:
    """Each fixation's time from the session's start, place, length and app: the one under it, or in a session
    without the window log the one in front."""
    path, h5 = session / "derived" / "fixations.csv", session / "gaze" / "gaze.h5"
    recorded = h5.is_file() and not h5.is_symlink()
    if path.is_symlink() or not path.is_file():
        raise AreaError("detect the session's fixations first" if recorded else "no gaze was recorded")
    with path.open(encoding="utf-8", newline="") as f:
        found = list(csv.DictReader(f))
    front = sorted((since, until, app) for app, mine in spans.items() for since, until in mine)
    starts = [edge[0] for edge in front]
    rows = []
    for row in found:
        try:
            at, x, y, length = (float(row[key]) for key in ("start_unix_ms", "x_norm", "y_norm", "duration_ms"))
        except (KeyError, TypeError, ValueError) as exc:
            raise AreaError(f"derived/fixations.csv can't be read: {exc}") from exc
        if "gaze_app" in row:
            app = row["gaze_app"]
        else:
            i = bisect_right(starts, at) - 1
            app = front[i][2] if i >= 0 and at < front[i][1] else ""
        rows.append({"at": at - start, "x": x, "y": y, "ms": length, "app": app, "raw": row})
    return rows


def _within(place: dict, x: float, y: float, dx: float, dy: float) -> bool:
    """Whether a point lies in the area made larger by (dx, dy), or smaller. The screen's own edge stays where it is:
    there is nothing beyond it to look at instead."""
    left, top, right, bottom = place["x"], place["y"], place["x"] + place["width"], place["y"] + place["height"]
    return (left - dx if left > 0.001 else -math.inf) <= x < (right + dx if right < 0.999 else math.inf) and (
        top - dy if top > 0.001 else -math.inf
    ) <= y < (bottom + dy if bottom < 0.999 else math.inf)


def _there(place: dict, row: dict) -> bool:
    return (place.get("from_ms") or 0) <= row["at"] < (place.get("to_ms") or math.inf) and all(
        not place.get(key) or place[key] == row[key] for key in ("app", "trial")
    )


def _both(one: list, other: list) -> list[list[float]]:
    """The spans two lists of spans have in common."""
    return [[max(a, c), min(b, d)] for a, b in one for c, d in other if min(b, d) > max(a, c)]


def _during(session: Path, start: float, end: float) -> dict[str, list[list[float]]]:
    """Each trial's spans by its name, from the session's start, and under "" the time outside them; empty without."""
    during: dict[str, list[list[float]]] = {}
    last = 0.0
    for name, since, until in trials_of(session, start, end):
        if since - start > last:
            during.setdefault("", []).append([last, since - start])
        last = until - start
        during.setdefault(name, []).append([since - start, last])
    if during and end - start > last:
        during.setdefault("", []).append([last, end - start])
    return during


def _shown(places: list[dict], spans: dict, during: dict, length: float) -> list[list[float]]:
    """When the area was there: its periods, each only while its app was in front and in its trials."""
    pieces = []
    for place in places:
        inside = [[place.get("from_ms") or 0, min(length, place.get("to_ms") or math.inf)]]
        if place.get("app"):
            inside = _both(inside, spans.get(place["app"], []))
        if place.get("trial"):
            inside = _both(inside, during.get(place["trial"], []))
        pieces += inside
    shown: list[list[float]] = []
    for since, until in sorted(pieces):
        if shown and since <= shown[-1][1]:
            shown[-1][1] = max(shown[-1][1], until)
        else:
            shown.append([since, until])
    return shown


def _visits(hits: list[tuple[dict, bool]]) -> list[dict]:
    """Runs of fixations in the area, one after another: a fixation elsewhere ends one, and so does a gap without any,
    or the next trial, which shows something else."""
    visits: list[dict] = []
    current = None
    for row, inside in hits:
        if current and (not inside or row["at"] - current["end"] > GAP_MS or row["part"] != current["part"]):
            current = None
        if not inside:
            continue
        if current is None:
            current = {"start": row["at"], "end": row["at"], "fixations": 0, "dwell": 0.0, "part": row["part"]}
            visits.append(current)
        current["end"] = row["at"] + row["counts"]
        current["fixations"] += 1
        current["dwell"] += row["counts"]
    return visits


def measure(session: Path, by_trial: bool = False, drawn: list[dict] | None = None) -> list[dict]:
    """Each area by name, in the order drawn: its row, when it was there, its visits, and the fixations in it as
    ``[x, y, ms, start_ms, app]`` with the error to spread them by, both as shares of the screen. ``by_trial`` gives an
    area once for each trial it was there in, and once for the time outside them, so that they add up to the whole.
    ``drawn`` measures other areas than the session's own."""
    session = Path(session)
    drawn = drawn or load(session)
    meta, start, end, warning = _session_window(session)
    if warning or not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise AreaError("the session has not ended, or its length is not known")
    stale = out_of_date(session)
    if stale:
        raise AreaError(stale)
    spans = _apps(_foreground(session), start, end, _stale_ms(meta))
    rows = _fixations(session, start, spans)
    spans = {app: [[since - start, until - start] for since, until in mine] for app, mine in spans.items()}
    try:
        during = _during(session, start, end)
    except ValueError as exc:
        raise AreaError(str(exc)) from exc
    edges = sorted((since, until, trial) for trial, mine in during.items() for since, until in mine)
    starts = [edge[0] for edge in edges]
    in_trial: dict[str | None, list[dict]] = {None: rows}
    for row in rows:
        row["part"] = bisect_right(starts, row["at"]) - 1
        row["trial"] = edges[row["part"]][2] if edges else ""
        row["counts"] = max(0.0, min(row["ms"], edges[row["part"]][1] - row["at"])) if edges else row["ms"]
        in_trial.setdefault(row["trial"], []).append(row)
    try:
        width, height = (float(value) for value in meta["display_px"])
        error = measured_error(session, meta, round(width))
    except (KeyError, TypeError, ValueError):
        error = None
    for row in rows if error else []:
        radius = error.radius_px(start + row["at"])
        row["dx"], row["dy"] = radius / width, radius / height
    usual = float(error.degrees(np.linspace(start, end, 100)).mean()) if error else None
    study = _json(session / "studygaze-study.json")
    who = {
        "participant": studyloop_participant(session.parent.name),
        "session": session.name,
        "condition": study.get("condition"),
        "task": study.get("taskId"),
    }

    measured = []
    for name in dict.fromkeys(area["name"].strip() for area in drawn):
        places = [area for area in drawn if area["name"].strip() == name]
        whole = _shown(places, spans, during, end - start)
        for trial in during if by_trial and during else [None]:
            shown = whole if trial is None else _both(whole, during[trial])
            if trial is not None and not shown:
                continue

            here = [place for place in places if trial is None or place.get("trial") in (None, "", trial)]
            # The places it had at each fixation: in their period, with their app under the gaze.
            there = [(row, [place for place in places if _there(place, row)]) for row in in_trial.get(trial, [])]

            def dwell(way: int, there: list = there) -> int | None:
                if not error:
                    return None
                near = (any(_within(p, r["x"], r["y"], way * r["dx"], way * r["dy"]) for p in now) for r, now in there)
                return round(sum(row["counts"] for (row, _), counts in zip(there, near, strict=True) if counts))

            hits = [(row, any(_within(place, row["x"], row["y"], 0, 0) for place in now)) for row, now in there]
            while_there = sum(row["counts"] for row, now in there if now)
            mine = [row for row, inside in hits if inside]
            dwelt = sum(row["counts"] for row in mine)
            visits = _visits(hits)
            what = {**who, "area": name, "trial": trial or None}
            measured.append(
                {
                    "row": {
                        **what,
                        "size": round(statistics.fmean(p["width"] * p["height"] for p in here), 4),
                        **in_pixels(here[0] if len(here) == 1 else None, meta.get("display_px")),
                        "shown_ms": round(sum(until - since for since, until in shown)),
                        "fixations": len(mine),
                        "dwell_ms": round(dwelt),
                        "dwell_low_ms": dwell(-1),
                        "dwell_high_ms": dwell(1),
                        "dwell_share": round(dwelt / while_there, 4) if while_there else None,
                        "visits": len(visits),
                        "mean_fixation_ms": round(statistics.fmean(row["ms"] for row in mine)) if mine else None,
                        "first_fixation_ms": round(max(0, visits[0]["start"] - shown[0][0]))
                        if visits and shown
                        else None,
                        "error_deg": round(usual, 3) if error else None,
                    },
                    "degrees": [
                        statistics.fmean(p[key] for p in here) * side / error.px_per_deg
                        for key, side in (("width", width), ("height", height))
                    ]
                    if error
                    else None,
                    "shown": [[round(since), round(until)] for since, until in shown],
                    "visits": [
                        {
                            **what,
                            "start_ms": round(visit["start"]),
                            "end_ms": round(visit["end"]),
                            "fixations": visit["fixations"],
                            "dwell_ms": round(visit["dwell"]),
                        }
                        for visit in visits
                    ],
                    "points": [
                        [round(row["x"], 4), round(row["y"], 4), round(row["counts"]), round(row["at"]), row["app"]]
                        for row in mine
                    ],
                    "spread": [round(usual * error.px_per_deg / side, 4) for side in (width, height)]
                    if error
                    else None,
                }
            )
    return measured


def study(root: Path, study_id: str | None = None, pilots=()) -> tuple[list[dict], list[str]]:
    """The areas of every session that counts, and what was left out and why, as the methods draft does it."""
    measured: list[dict] = []
    notes: list[str] = []
    on_video: dict = {}  # by condition: an area drawn for one participant and forgotten for the next reads like 0
    for name, folder, _, session in _finished(root, study_id, pilots, notes):
        try:
            measured += measure(folder, by_trial=True)
            if names := {area["name"] for area in _drawn(folder / "areas.json")}:
                on_video.setdefault(session.get("condition"), {})[name] = names
        except AreaError as exc:
            notes.append(f"{name}: {exc}")
    for condition, sessions in on_video.items():
        every = sorted(set().union(*sessions.values()))
        for name, names in sessions.items():
            if missing := [f'"{area}"' for area in every if area not in names]:
                notes.append(
                    f"{name}: no area {' or '.join(missing)}, unlike others{' of its condition' if condition else ''}"
                )
    return measured, notes


def on_pictures(root: Path, folder: str, study_id: str | None = None, pilots=()) -> dict:
    """What every session that counts looked at on the study's pictures in ``folder``: for each picture its fixations
    as ``[x, y, ms, ms after it appeared]`` with the error to spread them by, both as shares of the picture, and what
    it was rated with. And what was left out, and why."""
    sessions, notes = [], []
    for name, session, _, study in _finished(root, study_id, pilots, notes):
        stood = places(session)
        try:
            if (_pictures(session) or folder) != folder:
                raise AreaError("other pictures were shown")
            whole = [{"name": "", "trial": trial, **place} for trial, place in stood.items()]
            whole = [one for one in measure(session, True, whole) if one["row"]["trial"]] if whole else []
            if not whole:
                raise AreaError("no pictures were shown")
        except AreaError as exc:
            notes.append(f"{name}: {exc}")
            continue
        pictures, given = {}, ratings(session)
        for one in whole:
            place, since = stood[one["row"]["trial"]], one["shown"][0][0]
            across, down = place["width"], place["height"]
            pictures[one["row"]["trial"]] = {
                "points": [
                    [round((x - place["x"]) / across, 4), round((y - place["y"]) / down, 4), ms, max(0, at - since)]
                    for x, y, ms, at, _ in one["points"]
                ],
                "spread": one["spread"] and [round(one["spread"][0] / across, 4), round(one["spread"][1] / down, 4)],
                "ratings": given.get(one["row"]["trial"], {}),
            }
        if any(one["spread"] is None for one in whole):
            notes.append(f"{name}: its gaze error was not measured, so it is not in the map")
        who = {"participant": studyloop_participant(session.parent.name), "session": session.name}
        sessions.append({**who, "condition": study.get("condition"), "pictures": pictures})
    return {"sessions": sessions, "notes": notes}


def section(measured: list[dict]) -> list[str]:
    """The areas' part of a methods draft."""
    if not measured:
        return []
    names: dict[str, list] = {}
    for area in measured:
        names.setdefault(area["row"]["area"], []).extend([area["degrees"]] if area["degrees"] else [])
    sized = [
        f"“{name}”" + (f" ({' by '.join(f'{statistics.fmean(side):.1f}°' for side in zip(*sizes))})" if sizes else "")
        for name, sizes in names.items()
    ]
    return [
        "## Areas of interest",
        "",
        f"The time on {_count(len(names), 'area')} was measured: {_list(sized)}. "
        f"{'The sizes are means over the sessions. ' if any(names.values()) else ''}A fixation counted for an area when its centre lay in it, without a margin around the area. "
        "[Researcher: how the areas were chosen, and whether they were drawn before anyone saw the gaze on them.]",
        "",
    ]


def _table(path: Path, fields: tuple, rows: list[dict]) -> None:
    def write(out) -> None:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows([_cell(row[field]) for field in fields] for row in rows)

    _replace(path, write)


def _length(ms: float) -> str:
    return f"{ms / 1000:.1f} s" if ms < 60_000 else f"{int(ms // 60000)}:{int(ms // 1000) % 60:02d} min"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("participant", nargs="?", help="one session's; without it, every session's")
    parser.add_argument("session", nargs="?")
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, help="the CSV file to write, a row per session and area")
    parser.add_argument("--visits", type=Path, help="a second CSV file, a row per visit to an area")
    parser.add_argument("--study", help="only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID to leave out (repeatable)")
    parser.add_argument(
        "--pictures", metavar="FOLDER", help="with --json: every session's fixations on these pictures of the study"
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args()
    files = [path for path in (args.out, args.visits) if path]
    for path in files:
        if path.exists():
            parser.error(f"{path} exists; choose a new file")
    if args.pictures:
        if args.participant or files or not args.json:
            parser.error("--pictures goes with --json alone, for every session")
        print(json.dumps(on_pictures(args.root, args.pictures, args.study, set(args.pilot))))
        return 0
    notes: list[str] = []
    try:
        if args.participant:
            if not args.session:
                parser.error("name the session too, such as S01")
            validate_ids(args.participant, args.session)
            measured = measure(args.root / args.participant / args.session, by_trial=bool(files))
        else:
            if not files and not args.json:
                parser.error("name one session, or a file for every session's areas with --out")
            measured, notes = study(args.root, args.study, set(args.pilot))
            if not measured:
                raise AreaError("no session has areas to measure: " + ("; ".join(notes) or "none found"))
    except ValueError as exc:
        parser.error(str(exc))
    if args.out:
        _table(args.out, FIELDS, [area["row"] for area in measured])
    if args.visits:
        counted = [area for area in measured if area["row"]["visits"] is not None]
        _table(args.visits, VISIT_FIELDS, [visit for area in counted for visit in area["visits"]])
    if args.json:
        print(json.dumps(measured))
    elif files:
        sessions = len({(area["row"]["participant"], area["row"]["session"]) for area in measured})
        print(f"{sessions} session{'s' if sessions != 1 else ''} saved to {' and '.join(map(str, files))}")
        for note in notes:
            print(f"note: {note}")
    else:
        for row in (area["row"] for area in measured):
            known = row["dwell_low_ms"] is not None
            low_high = (
                f" ({_length(row['dwell_low_ms'])} to {_length(row['dwell_high_ms'])} given the error)" if known else ""
            )
            count = f"{row['fixations']} fixations in {row['visits']} visits"
            print(f"{row['area']}: {_length(row['dwell_ms'])}{low_high}, {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
