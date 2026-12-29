"""One study as tables for a statistics program, in a new folder:

    studytrace export --root recordings --out reading-export

``sessions.csv`` has a row per session: who, which condition and task, how good the gaze was, how AI was used, and the
scores and every answer of each questionnaire. ``apps.csv`` has a row per session and app in front, ``trials.csv`` one per
trial an experiment wrote down, ``areas.csv`` one per area drawn on a session's video, and per trial with any,
``page_parts.csv`` one per heading, paragraph, code block or picture of the web pages it opened, and ``fixations.csv`` one
per fixation. ``columns.csv`` says what each column means, and ``methods.md`` drafts the methods
section. Pilots, simulated and unfinished sessions stay out; the draft's last line names them.

Counts, times and answers only, never what was said to an AI (``prompts`` writes that) or typed in an app; an answer
can be in the participant's own words. An empty cell is something that was not measured or never happened, never a zero.
"""

import argparse
import csv
import os
import re
import shutil
import tempfile
from itertools import zip_longest
from pathlib import Path

from . import areas, page_parts
from .ai_use import prompts_sent
from .export_checks import _valid_unix_ms
from .fixations import _cell, out_of_date
from .gaze_io import pupil_during
from .methods_report import _finished, _json, _n, collect, collect_all, draft, markdown, setup
from .overview import _apps, _foreground, _gaze, _stale_ms, overview
from .paths import studyloop_participant
from .questionnaires import ONCE, OTHER, join, language, options, points, questions
from .simulator import marked_simulated
from .studyloop_export import QUESTIONNAIRES, session_rows
from .studyloop_export import answers as given_answers
from .timeline import _session_window
from .trials import in_pixels, places, ratings, read

WHO = {
    "participant": "Participant ID",
    "session": "Session ID",
    "order": "Which of the participant's sessions this was, 1 for the first; one left out had its turn too",
    "condition": "Condition, as named in the study's setup",
    "task": "Task, as named in the study's setup",
}
# Each column: what it means, and the field of the session's metrics it comes from.
MEASURED = {
    "minutes": ("Length of the recording", "durationMinutes"),
    "gaze_source": ("Eye tracker (tobii) or no gaze (none)", "gazeSource"),
    "accuracy_deg": (
        "Mean accuracy of both eyes at calibration, in degrees; lower is better",
        "calibrationAccuracyDeg",
    ),
    "accuracy_after_deg": ("The same after the recording", "validationAccuracyDeg"),
    "precision_deg": ("Median RMS sample-to-sample deviation within fixations, in degrees", "taskPrecisionRmsS2SDeg"),
    "gaze_loss_pct": ("Samples without either eye, in percent", "gazeLossPct"),
    "gaze_loss_at_desk_pct": ("The same without the minutes in which nobody was there", "gazeLossAtDeskPct"),
    "fixations": ("Fixations found (I2MC)", "fixations"),
    "fixation_median_ms": ("Their median length, in ms", "fixationMedianMs"),
    "fixation_time_pct": ("Time spent in fixations, in percent of the recording", "fixationTimePct"),
}
AI = {
    "ai_prompts": "Prompts the participant sent to an AI; empty when nothing recorded could have seen one",
    "ai_minutes": "Minutes with an AI chat page in front; empty when the browser was not recorded",
    "ai_tool_calls": "Tools coding agents used",
    "ai_suggestions_accepted": "Inline code suggestions accepted; empty when no editor was recorded",
    "ai_tools": "Which AI tools were used",
}
APPS = {
    **WHO,
    "app": "App in front",
    "minutes": "Time it was in front",
    "share": "The same as a share of the recording, 0 to 1",
    "gaze_loss_pct": "Samples without either eye while it was in front, in percent",
}
TRIALS = {
    **WHO,
    "trial": "Trial, as the experiment named it",
    "position": "Which of the session's trials this was, 1 for the first",
    "start_ms": "When it began, from the session's start, in ms",
    "shown_ms": "How long it was there, until the next one or a blank, in ms",
    "gaze_loss_pct": "Samples without either eye during it, in percent",
    "fixations": "Fixations that began during it",
    "fixation_ms": "Total length of these fixations; what outlasted the trial is left out",
    "mean_fixation_ms": "Their mean length, each with its whole length; empty without any",
}
PLACES = {
    "x_px": "Left edge of the picture, from the left edge of the participant's display, in pixels, as in fixations.csv",
    "y_px": "Its top edge, from the top edge of the display",
    "width_px": "Its width",
    "height_px": "Its height",
}
AREAS = {
    **WHO,
    "area": "Area, as named when it was drawn on the video or picture",
    "trial": "Trial this row is about, as the experiment named it, or the picture; empty for the time outside the trials. "
    "With several trials a participant has several rows: average them first, or use a mixed model",
    "size": "The part of the screen it covered, 0 to 1; the mean of its places if it had several",
    "x_px": "Its left edge, from the left edge of the participant's display, in pixels, as in fixations.csv; empty if it "
    "had several places",
    "y_px": "Its top edge, from the top edge of the display",
    "width_px": "Its width",
    "height_px": "Its height",
    "shown_ms": "How long it was there and counted, in ms",
    "fixations": "Fixations with their centre in it",
    "dwell_ms": "Total length of these fixations; what outlasted the trial is left out",
    "dwell_low_ms": "The same, counting only fixations further inside than the measured gaze error",
    "dwell_high_ms": "The same, counting also those outside but within the error",
    "dwell_share": "dwell_ms as a share of the length of all fixations while it was there, 0 to 1",
    "visits": "Times it was looked at: runs of fixations in it, each ended by a fixation elsewhere or a second without any",
    "mean_fixation_ms": "Mean length of its fixations, each with its whole length; empty without any",
    "first_fixation_ms": "Time from when it was first there to the first fixation in it; empty when it was never looked at",
    "error_deg": "The gaze error in degrees, on average over the recording; low and high use the error at each moment",
}
PAGE_PARTS = {
    **WHO,
    "page": "Web page, without what follows a question mark in its address",
    "part": "The part's place on the page, 1 for the first",
    "section": "The headings above it, from the largest to the nearest",
    "kind": "heading, text, list, table, code or picture; of a list each item is a part, of a table each row",
    "text": "How it begins, or a picture's description",
    "words": "How many words it has",
    "shown_ms": "How long any of it was in view, in ms; 0 when nobody scrolled to it",
    "fixations": "Fixations with their centre in it; 0 with shown_ms above 0 means it was there and not looked at",
    "dwell_ms": "Total length of these fixations",
    "dwell_low_ms": "The same, counting only fixations further inside than the measured gaze error",
    "dwell_high_ms": "The same, counting also those outside but within the error",
    "visits": "Times it was looked at: runs of fixations in it, each ended by a fixation elsewhere or a second without any",
    "first_fixation_ms": "Time from when it first came into view to the first fixation in it; empty when it was never "
    "looked at",
}
FIXATIONS = {
    **WHO,
    "trial": "Trial it began in, as the experiment named it; empty outside the trials",
    "area": "Area its centre was in, as counted in areas.csv; several are separated by semicolons",
    "page_part": "Part of a web page its centre was on, as the page and the part's place there in page_parts.csv",
    "app": "App it was on; where the windows were not recorded, the app in front",
    "start_ms": "When it began, from the session's start, in ms",
    "duration_ms": "How long it lasted, in ms",
    "x_px": "Its centre, from the left edge of the participant's display, in pixels",
    "y_px": "Its centre, from the top edge",
    "pupil_mm": "Mean pupil diameter during it, in mm; the screen's brightness changes it more than effort does",
    "flanked_by_loss": "true when gaze was lost right before or after it, so that it may have lasted longer",
}


WHEN = {
    "before-study": "once, before the first session; the same in each of the participant's rows",
    "pre-task": "before the session",
    "during-task": "during the session",
    "post-task": "after the session",
    "after-study": "once, after the last session; the same in each of the participant's rows",
}


def _column(survey: str, item: str) -> str:
    """``raw_nasa_tlx_effort``; an item that already names its questionnaire keeps its own ID (``sus_1``)."""
    name, item = survey.replace("-", "_"), item.replace("-", "_")
    return item if item.startswith(f"{name}_") else f"{name}_{item}"


def _question(title: str, item: dict) -> str:
    """What a column with the answers to a question means."""
    text, scale, unit = (
        join(f"{title}: {item['text']}", "").strip(),
        item.get("scale"),
        (item.get("number") or {}).get("unit"),
    )
    if unit:
        return f"{text} In {unit}"
    if not scale:
        return text
    said = points(scale)
    if len(said) > 2 or scale["max"] - scale["min"] == 1:
        return f"{text} {', '.join(f'{point} is “{words}”' for point, words in said)}"
    return f"{text} From {scale['min']} ({scale['lowLabel']}) to {scale['max']} ({scale['highLabel']})"


def _answered(title: str, name: str, asks: dict, given: dict):
    """The columns of one question: their names, values and meanings. What people choose is told in the words of the
    questionnaire's own language; where they can choose several, each has a column."""
    value, chosen, meaning = given.get(name), options(asks), _question(title, asks)
    if asks.get("several"):
        for option, words in chosen.items():
            right = ", which is right" if option in (asks.get("correct") or []) else ""
            told = f"{meaning} 1 if “{words}” was checked{right}, 0 if not"
            yield f"{name}_{option}", None if value is None else int(option in value), told
    else:
        if "correct" in asks:
            right = asks["correct"]
            meaning = join(meaning, f"The right answer is {f'“{chosen.get(right, right)}”' if chosen else right}")
        if asks.get("reverse"):
            meaning += "; as answered, reversed only in the score"
        yield name, chosen.get(value, value) if chosen else value, meaning
    if asks.get("other"):
        yield (
            f"{name}_{OTHER}_words",
            given.get(f"{name}_{OTHER}"),
            join(f"{title}: {asks['text']}", "What “other” was"),
        )


def _answers(rows: list[dict], surveys: list) -> tuple[dict, dict]:
    """A session's questionnaire columns, and what each means. A questionnaire's last answer counts."""
    asked = {survey.get("id"): survey for survey in surveys if isinstance(survey, dict)}
    answered = [row["payload"] for row in rows if row["type"] in ("survey_response", "pre_task_covariate")]
    values, meanings = {}, {}
    for payload in {payload["instrumentId"]: payload for payload in answered}.values():
        name, given, when = (
            payload["instrumentId"],
            payload["responses"],
            WHEN.get(payload["timing"], "after each picture, the mean over them"),
        )
        survey = asked.get(name, {})
        entered = survey.get("answeredBy") == "researcher"
        title = "Entered by the researcher" if entered else survey.get("title") or name
        known = {item: asks for item, asks in questions(survey).items() if item in given or not entered}
        known |= {item: {"text": item} for item in given if item.removesuffix(f"_{OTHER}") not in known}

        def add(item: str, value, meaning: str, of: str = name) -> None:
            values[_column(of, item)], meanings[_column(of, item)] = value, meaning

        if payload.get("score") is not None:
            add("score", payload["score"], f"{title}, score, asked {when}")
        for scale in survey.get("scales") or []:
            item = f"{scale['id']}_score" if scale["id"] in known else scale["id"]
            how = {"sum": "sum", "right": "right answers"}.get(scale.get("rule"), "mean")
            rests = f"the {how} of {', '.join(_column(name, one) for one in scale['items'])}"
            add(
                item,
                (payload.get("scores") or {}).get(scale["id"]),
                ", ".join(dict.fromkeys((title, scale["label"], rests))) + f"; asked {when}",
            )
        if "checksMissed" in payload:
            add("checks_missed", payload["checksMissed"], f"{title}: attention checks that were wrong or left out")
        if payload.get("order"):
            add("random_order", " ".join(payload["order"]), f"{title}: its questions in the random order they came in")
        if survey.get("answeredBy") == "gaze":
            for item, asks in known.items():
                of = f"the area “{asks['text'].rstrip(' ?')}”"
                asked_of = (asks.get("scale") or {}).get("max") == 1
                add(
                    item,
                    given.get(item),
                    f"1 if {of} was looked at, else 0" if asked_of else f"Looking time on {of}, in %",
                )
            continue
        for item, asks in known.items():
            if entered and (asks.get("scale") or {}).get("max", 0) > 1:
                asks = {"text": asks["text"]}  # what could be entered at most says nothing
            for column, value, meaning in _answered(title, item, asks, given):
                add(
                    column,
                    value,
                    f"{meaning}; the mean over the session's pictures"
                    if payload["timing"] == "each-picture"
                    else meaning,
                )
    return values, meanings


def _once(root: Path, study_id: str | None) -> dict[str, tuple[dict, dict]]:
    """What each participant was asked only once, before the first or after the last session. It is about the person, so
    it counts also when that session is left out."""
    found: dict[str, tuple[dict, dict]] = {}
    for file in sorted(Path(root).glob("*/*/questionnaires.jsonl")):
        folder, study = file.parent, _json(file.parent / "studygaze-study.json")
        if study_id and study.get("studyId") != study_id:
            continue
        name = folder.parent.name
        rows = given_answers(folder, {"participantId": name, "sessionId": f"{name}-{folder.name}"}, [])
        rows = [row for row in rows if row["payload"]["timing"] in ONCE]
        values, meanings = _answers(rows, (study.get("plan") or {}).get("surveys") or [])
        mine = found.setdefault(studyloop_participant(name), ({}, {}))
        mine[0].update(values)
        mine[1].update(meanings)
    return found


def _looked(folder: Path) -> tuple[list[dict], list[dict] | None]:
    """A row for each trial of a session, in the order shown, and for each fixation: None before they are detected."""
    meta, start, end, _ = _session_window(folder)
    try:
        spans = _apps(_foreground(folder), start, end, _stale_ms(meta))
        found = None if out_of_date(folder) else areas._fixations(folder, start, spans)
    except areas.AreaError:
        found = None
    shown = read(folder, start, end)
    lost = {}
    if shown:
        during = {i: [[since, until]] for i, (_, since, until) in enumerate(shown)}
        _, lost = _gaze(folder, meta, start, end - start, 1, during)
    rows, stood = [], places(folder)
    for i, (name, since, until) in enumerate(shown):
        inside = [row for row in found or [] if since <= start + row["at"] < until]
        for row in inside:
            row["trial"] = name
        whole = [row["ms"] for row in inside]
        rows.append(
            {
                "trial": name,
                "position": i + 1,
                "start_ms": round(since - start),
                "shown_ms": round(until - since),
                **in_pixels(stood.get(name), meta.get("display_px")),
                "gaze_loss_pct": lost.get(i),
                "fixations": None if found is None else len(whole),
                "fixation_ms": None
                if found is None
                else round(sum(min(row["ms"], until - start - row["at"]) for row in inside)),
                "mean_fixation_ms": round(sum(whole) / len(whole)) if whole else None,
            }
        )
    pupils: list[float | None] = []
    if found and all("start_system_us" in row["raw"] for row in found) and (folder / "gaze" / "gaze.h5").is_file():
        spans = [[int(row["raw"][f"{edge}_system_us"]) for edge in ("start", "end")] for row in found]
        pupils = pupil_during(folder / "gaze" / "gaze.h5", spans)
    return rows, found and [
        {
            "trial": row.get("trial"),
            "app": row["app"],
            "start_ms": round(row["at"]),
            "duration_ms": round(row["ms"]),
            **{name: row["raw"].get(name) for name in ("x_px", "y_px", "flanked_by_loss", "page_part")},
            "pupil_mm": pupil,
        }
        for row, pupil in zip_longest(found, pupils)
    ]


def turns_of(root: Path, study_id: str | None) -> dict[tuple, int]:
    """Which of its participant's sessions each one was. One excluded or broken off had its turn too, as in StudyGaze's
    schedule. A start that failed had none, and pilots and simulated sessions are no part of it."""
    began: dict[str, dict] = {}
    for file in sorted(Path(root).glob("*/*/metadata.json")):
        folder, meta, study = file.parent, _json(file), _json(file.parent / "studygaze-study.json")
        start = meta.get("created_unix_ms")
        if not _valid_unix_ms(start) or meta.get("startup_failed") or (study_id and study.get("studyId") != study_id):
            continue
        gaze = (_json(folder / name) for name in ("calibration.json", "gaze/recording_meta.json"))
        if study.get("role") == "pilot" or marked_simulated(meta, *gaze):
            continue
        began.setdefault(studyloop_participant(folder.parent.name), {}).setdefault(folder.name, start)
    return {
        (participant, name): turn
        for participant, sessions in began.items()
        for turn, name in enumerate(sorted(sessions, key=sessions.get), 1)
    }


def whose(folder: Path, study: dict, turns: dict[tuple, int]) -> dict:
    """The first columns of every table (``WHO``) for a session."""
    tasks = (study.get("plan") if isinstance(study.get("plan"), dict) else {}).get("tasks") or []
    titles = {task.get("id"): task.get("title") for task in tasks if isinstance(task, dict)}
    participant = studyloop_participant(folder.parent.name)
    return {
        "participant": participant,
        "session": folder.name,
        "order": turns[participant, folder.name],
        "condition": study.get("condition"),
        "task": titles.get(study.get("taskId")) or study.get("taskId"),
    }


def tables(root: Path, study_id: str | None = None, pilots=(), measured=None) -> tuple[dict, dict, list[str]]:
    """Rows and column meanings by table, and what was left out and why. ``measured`` is what ``areas.study`` found."""
    notes: list[str] = []
    done = sorted(_finished(root, study_id, pilots, notes), key=lambda one: one[2]["created_unix_ms"])
    columns = {
        "sessions": dict(WHO),
        "apps": APPS,
        "trials": TRIALS,
        "areas": AREAS,
        "page_parts": PAGE_PARTS,
        "fixations": FIXATIONS,
    }
    rows: dict[str, list] = {name: [] for name in columns}
    drawn, without = measured or areas.study(root, study_id, pilots)
    inside: dict[tuple, list] = {}  # the areas of each fixation, by its session and start
    for area in drawn:
        for *_, at, _ in area["points"]:
            inside.setdefault((area["row"]["participant"], area["row"]["session"], at), []).append(area["row"]["area"])
    turns, once = turns_of(root, study_id), _once(root, study_id)
    factors, asked, rated = {}, {}, {}
    for name, folder, _, study in done:
        plan = study.get("plan") if isinstance(study.get("plan"), dict) else {}
        who = whose(folder, study, turns)
        participant, condition = who["participant"], who["condition"]
        found, _ = session_rows(folder)
        metrics = found[-1]["payload"] if found else {}
        levels = (plan.get("levels") or {}).get(condition) or {}
        factors |= {f"factor_{name}": f"The condition's level of {name}" for name in levels}
        # What the researcher entered can be newer than the session's plan, so it comes with its own words.
        own = [row for row in found if row["source"] != QUESTIONNAIRES or row["payload"]["timing"] not in ONCE]
        now = (_json(root / "study.json").get("plan") or {}).get("surveys") or []
        planned = [survey for survey in now if survey.get("answeredBy") == "gaze"]
        answers, meanings = _answers(own, [*(plan.get("surveys") or []), study.get("results"), *planned])
        person, about = once.get(participant, ({}, {}))
        asked |= about | meanings
        for survey in plan.get("surveys") or []:
            if survey.get("timing") == "each-picture":
                rated |= {
                    _column(survey["id"], item): _question(survey["title"], asks)
                    for item, asks in questions(survey).items()
                }
        seen, trials, fixations = None, [], []
        try:
            seen = overview(folder)
            trials, fixations = _looked(folder)
            given = ratings(folder)
            for trial in trials:
                trial |= {_column(*key.split("/", 1)): value for key, value in given.get(trial["trial"], {}).items()}
        except (ValueError, OSError, KeyError) as exc:  # one damaged session doesn't stop the rest
            notes.append(f"{name}: its recording can't be read: {exc} (apps.csv, trials.csv and fixations.csv)")
        seen = seen or {"ai": {"used": [], "watched": []}, "apps": [], "durationMs": 0}
        ai, watched = seen["ai"], set(seen["ai"]["watched"])
        rows["sessions"].append(
            {
                **who,
                **{f"factor_{name}": level for name, level in levels.items()},
                **{name: metrics.get(field) for name, (_, field) in MEASURED.items()},
                "ai_prompts": prompts_sent(ai),
                "ai_minutes": metrics.get("aiMinutes"),
                "ai_tool_calls": sum(tool["tools"] for tool in ai["used"]) if "agents" in watched else None,
                "ai_suggestions_accepted": len(seen["accepted"]) if "suggestions" in watched else None,
                "ai_tools": "; ".join(tool["tool"] for tool in ai["used"]) or None,
                "place": study.get("place"),
                "language": study.get("language") and language(study["language"]),
                **person,
                **answers,
            }
        )
        rows["apps"] += [
            {
                **who,
                "app": app["name"],
                "minutes": round(app["ms"] / 60000, 2),
                "share": round(app["ms"] / seen["durationMs"], 4),
                "gaze_loss_pct": app["lossPct"],
            }
            for app in seen["apps"]
        ]
        rows["trials"] += [{**who, **trial} for trial in trials]
        rows["page_parts"] += [{**who, **part} for part in (page_parts.read(folder) if fixations else [])]
        rows["fixations"] += [
            {**who, **row, "area": "; ".join(inside.get((participant, folder.name, row["start_ms"]), []))}
            for row in fixations or []
        ]
        if fixations is None and (folder / "gaze" / "gaze.h5").is_file():
            reason = out_of_date(folder) or "detect the session's fixations first"
            notes.append(f"{name}: {reason} (fixations.csv)")
    known = {(row["participant"], row["session"]): {name: row[name] for name in WHO} for row in rows["sessions"]}
    if drawn:  # a session missing from only this table
        said = {note.removesuffix(" (fixations.csv)") for note in notes}
        notes += [f"{note} (areas.csv)" for note in without if note not in said]
    rows["areas"] = [area["row"] | known[area["row"]["participant"], area["row"]["session"]] for area in drawn]
    empty = {
        "trial": not rows["trials"],
        "area": not drawn,
        "page_part": not rows["page_parts"],
    }  # nothing could fill them
    for name in ("areas", "fixations"):
        columns[name] = {column: text for column, text in columns[name].items() if not empty.get(column)}
    columns["trials"] = TRIALS | (PLACES if any(row["x_px"] is not None for row in rows["trials"]) else {}) | rated
    ai = {name: text for name, text in AI.items() if any(row[name] is not None for row in rows["sessions"])}
    if any(row["place"] for row in rows["sessions"]):
        ai["place"] = "Where it took place"
    if any(row["language"] for row in rows["sessions"]):
        ai["language"] = "Language the questionnaires were asked in"
    columns["sessions"] |= factors | {name: text for name, (text, _) in MEASURED.items()} | ai | asked
    return rows, columns, notes


def export(root: Path, out: Path, study_id: str | None = None, pilots=()) -> tuple[int, list[str]]:
    """Writes the folder whole or not at all; how many sessions it holds, and what was left out and why."""
    recorded = collect_all(root, study_id, pilots)
    gaze, notes = collect(root, study_id, pilots)
    if not recorded:
        raise ValueError("no finished participant sessions: " + ("; ".join(notes) or "none found"))
    measured = areas.study(root, study_id, pilots)
    rows, columns, left = tables(root, study_id, pilots, measured)
    kept = [name for name in rows if rows[name]]
    folder = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    try:
        for name in kept:
            write(folder / f"{name}.csv", columns[name], rows[name])
        meanings = [
            {"file": f"{name}.csv", "column": column, "meaning": text}
            for name in kept
            for column, text in columns[name].items()
        ]
        write(folder / "columns.csv", meanings[0], meanings)
        text = markdown(draft(gaze) if gaze else None, notes, recorded, setup(root), areas.section(measured[0]))
        (folder / "methods.md").write_text(text, encoding="utf-8")
        os.chmod(folder, 0o755)
        os.rename(folder, out)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return len(rows["sessions"]), left


def grouped(notes: list[str]) -> list[str]:
    """What was left out, with the sessions that share a reason in one line."""
    groups: dict[tuple, list[str]] = {}
    for note in notes:
        name, _, reason = note.partition(": ")
        if "/" not in name:  # about no session of the study
            groups[note, None] = []
            continue
        table = re.search(r" \(([^()]+\.csv)\)$", reason)
        where = f"Not in {table[1]}" if table else "Left out"
        groups.setdefault((where, reason[: table.start()] if table else reason), []).append(name.replace("/", " "))
    return [f"{where}: {', '.join(names)} ({reason})" if names else where for (where, reason), names in groups.items()]


def write(path: Path, columns, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([_plain(row.get(column)) for column in columns] for row in rows)


def _plain(value) -> str:
    """A cell that a spreadsheet doesn't take for a formula: "- shorter, please" gets a space before it."""
    text = _cell(value)
    return f" {text}" if isinstance(value, str) and text.startswith(("=", "+", "-", "@")) else text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, required=True, help="the folder to make")
    parser.add_argument("--study", help="only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID to leave out (repeatable)")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} exists; choose a new folder")
    try:
        sessions, left = export(args.root, args.out, args.study, set(args.pilot))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{_n(sessions, 'session')} saved to {args.out}")
    for line in grouped(left):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
