"""Draft the methods section of recorded sessions: the eye tracking and the AI tools.

The eye tracking goes item by item through Dunn et al. (2023); the AI tools are reported as Baltes et al. (2026) ask
(ai_methods.py).

    studytrace methods-report --root recordings --out methods.md [--study ID] [--pilot P44]

Dunn, M. J., et al. (2023). Minimal reporting guideline for research involving eye tracking (2023 edition).
Behavior Research Methods, 56, 4351-4357. https://doi.org/10.3758/s13428-023-02187-1

Every number comes from the sessions' own records. Items StudyTrace cannot know (lighting, head restraint, analysis
done later) are written as [Researcher: ...] placeholders, never guessed.
Simulated sessions are always left out; pilot participants are left out when named.
"""

import argparse
import json
import math
import statistics
import unicodedata
from pathlib import Path

from . import __version__, ai_methods, design_methods
from .accuracy_check import MISSED_DEG, checks
from .calibration import precision
from .codegrits_io import line_degrees
from .export_checks import exclusion_reason
from .fixations import advised_downsamples, px_per_deg
from .gaze_io import SIGNALS, loss_outside, measured_signals, pupil_diameter, session_app_pupils, viewing_distance
from .gaze_recorder import absences, checked_after
from .paths import pilot_participants, studyloop_participant
from .recorders import described
from .simulator import marked_simulated

DUNN = "Dunn et al., 2023"
# How a tracker finds the gaze, where its maker's specification was read.
TECHNIQUE = {
    "Tobii Pro Spark": "Video-based tracking of the pupil and the corneal reflection, with dark and bright pupil "
    "illumination (Tobii, https://www.tobii.com/products/eye-trackers/screen-based/tobii-pro-spark).",
}
# The guideline's own item titles, so a reviewer can match each paragraph to its checklist.
ITEMS = (
    ("A1", "Manufacturer and model"),
    ("A2", "Software and firmware versions"),
    ("A3", "Eye tracking technology"),
    ("A4", "Sampling frequency"),
    ("A5", "Head movement restrictions"),
    ("A6", "Eye(s) recorded"),
    ("A7", "Parameters recorded"),
    ("A8", "Environment lighting"),
    ("A9", "Calibration"),
    ("A10", "Measurement uncertainty"),
    ("A11", "Data processing steps"),
    ("A12", "Data loss"),
    ("B1", "Signal latencies"),
    ("C1", "Participant to display monitor distance"),
)


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else {}
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return value if isinstance(value, float) and math.isfinite(value) else None


def _list(value):
    return value if isinstance(value, list) else []


def _finished(root: Path, study_id: str | None, pilots, notes: list):
    """The (name, folder, metadata, assignment) of each session that counts: finished, neither simulated nor a pilot,
    and not excluded by the researcher. The rest go to notes."""
    counted, people = set(), set()
    pilots = pilot_participants(pilots)
    for folder in sorted(p for p in Path(root).glob("*/*") if p.is_dir()):
        meta = _json(folder / "metadata.json")
        study = _json(folder / "studygaze-study.json")
        name = f"{folder.parent.name}/{folder.name}"
        if not meta or (study_id and study.get("studyId") != study_id):
            continue
        key = (studyloop_participant(folder.parent.name), folder.name)
        people.add(key[0])
        if key in counted:  # P007/S01 beside P07/S01: one session, as in the export
            notes.append(f"{name}: another folder is also {key[0]}/{key[1]}, left out")
            continue
        counted.add(key)
        if reason := exclusion_reason(folder, meta, study):
            notes.append(f"{name}: {reason}")
            continue
        if marked_simulated(meta, _json(folder / "calibration.json"), _json(folder / "gaze" / "recording_meta.json")):
            notes.append(f"{name}: simulated gaze")
            continue
        if study.get("role") == "pilot" or key[0] in pilots:
            notes.append(f"{name}: pilot")
            continue
        if reason := study.get("excluded"):  # the researcher's decision, in StudyGaze
            notes.append(f"{name}: excluded, {reason}")
            continue
        yield name, folder, meta, study
    notes += [f"pilot {pilot} has no sessions here: check the ID" for pilot in sorted(pilots - people)]


def setup(root: Path) -> dict | None:
    """The study's setup as it is now, which StudyGaze keeps beside the participants. A session has the one of its day."""
    plan = _json(Path(root) / "study.json").get("plan")
    return plan if isinstance(plan, dict) else None


def collect_all(root: Path, study_id: str | None = None, pilots=()) -> list[dict]:
    """The recorders and AI use of every session that counts, with or without gaze."""
    return [
        {
            **ai_methods.record(folder, meta, study),
            "participant": studyloop_participant(folder.parent.name),
            "study": study,
            "recorders": described(folder),
        }
        for _, folder, meta, study in _finished(root, study_id, pilots, [])
    ]


def collect(root: Path, study_id: str | None = None, pilots=()) -> tuple[list, list]:
    """One record per session that counts and has gaze, and notes on what was left out."""
    sessions, notes, dark = [], [], []
    for name, folder, meta, _ in _finished(root, study_id, pilots, notes):
        gaze_meta = _json(folder / "gaze" / "recording_meta.json")
        calibration = _json(folder / "calibration.json")
        if (meta.get("capture") or {}).get("gaze") == "none":
            dark.append(name)
            continue
        summary = _json(folder / "gaze" / "summary.json") or meta.get("gaze_summary") or {}
        if not summary or summary.get("n_samples") == 0:
            notes.append(f"{name}: no gaze measurements")
            continue
        sessions.append(
            {
                "participant": studyloop_participant(folder.parent.name),
                "meta": meta,
                "device": gaze_meta.get("device") or meta.get("device") or {},
                "versions": gaze_meta.get("software_versions") or meta.get("software_versions") or {},
                "calibration": calibration,
                "validation": _json(folder / "validation_post.json"),
                "summary": summary,
                "replay": _json(folder / "derived" / "replay_report.json"),
                "alignment": _json(folder / "derived" / "alignment_report.json"),
                "recorders": described(folder),
                "distance": _measured_distance(folder / "gaze" / "gaze.h5"),
                "pupil": _measured_pupil(folder / "gaze" / "gaze.h5"),
                "signals": _signals(folder / "gaze" / "gaze.h5"),
                "app_pupils": session_app_pupils(folder),
                "checks": checks(folder),
                "absences": _absences(folder / "gaze"),
                "fixations": _json(folder / "derived" / "fixations.json"),
            }
        )
        sessions[-1]["loss_at_desk"] = _loss_at_desk(folder / "gaze", sessions[-1]["absences"] is not None)
    if sessions and dark:  # in a study without eye tracking, nothing is missing
        notes.append(f"{', '.join(dark)}: screen only")
    if len({s["device"].get("model") for s in sessions}) > 1:
        raise ValueError("Report each gaze device separately. Select a single study or device folder.")
    return sessions, notes


# In place of a figure no session holds: marked like every other gap, so it can't slip into a paper.
MISSING = "[Researcher: not recorded]"


def _stat(values, unit: str, digits: int = 2) -> str:
    values = [v for v in values if v is not None]
    if not values:
        return MISSING
    if len(values) == 1:
        return f"{values[0]:.{digits}f}{unit} (n = 1)"
    if f"{min(values):.{digits}f}" == f"{max(values):.{digits}f}":  # the same each time: a spread would say nothing
        return f"{values[0]:.{digits}f}{unit} (n = {len(values)})"
    sd = statistics.stdev(values)
    return f"M = {statistics.mean(values):.{digits}f}{unit} (SD = {sd:.{digits}f}, range {min(values):.{digits}f}-{max(values):.{digits}f}, n = {len(values)})"


def _attempts(values) -> str:
    """How many calibrations it took."""
    known = {v for v in values if v is not None}
    if not known:
        return "[Researcher: the number of attempts was not recorded.] "
    if len(known) > 1 or None in values:
        return f"It took {_stat(values, '', 1)} attempts per session. "
    return f"It took {_n(*known, 'attempt')}{' in each session' if _several(values) else ''}. "


def _several(values) -> bool:
    """Whether a statistic summarises more than one session, so that "across sessions" belongs after it."""
    return sum(v is not None for v in values) > 1


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _eyes(sessions, record: str, key: str) -> dict:
    return {
        eye: [_num((s[record].get(eye) or {}).get(key)) for s in sessions if s[record]] for eye in ("left", "right")
    }


def _precision(sessions, record: str, which: int) -> dict:
    """RMS-S2S (``which`` 0) or STD (1) per eye; a record holding Titta's own figures, which are not these, gives none."""
    return {eye: [_num(precision(s[record], eye)[which]) for s in sessions if s[record]] for eye in ("left", "right")}


def _code_line(session: dict) -> tuple:
    """(height in points, height in degrees, calibration accuracy in line heights) of a session's code lines, from
    CodeGRITS's mapping (``code_lines`` in the alignment report), the tracker's display height over CodeGRITS's screen
    height in points, and the eyes' distance to the screen: measured, else entered. None where any is missing."""
    lines = session["alignment"].get("code_lines")
    lines = lines if isinstance(lines, dict) else {}
    area = _list((session["calibration"].get("display") or {}).get("tracker_stored_area_mm"))
    entered = _num(session["meta"].get("viewing_distance_cm"))
    distance = session["distance"]["median_mm"] if session["distance"] else entered * 10 if entered else None
    height, degrees = _num(lines.get("height_pt")), line_degrees(lines, area[1] if len(area) == 2 else None, distance)
    if degrees is None:
        return height, None, None
    accuracy = [_num((session["calibration"].get(eye) or {}).get("accuracy_deg")) for eye in ("left", "right")]
    accuracy = [a for a in accuracy if a is not None]
    return height, degrees, (sum(accuracy) / len(accuracy) / degrees if accuracy else None)


def _target_text(sessions) -> str:
    """The calibration target as the calibration records list it (``settings.targets_shown``): appearance, size and
    timing, which the minimal reporting guideline asks for (Dunn et al., 2023, A9). Empty when no record lists it."""
    listed = []
    for s in sessions:
        shown = ((s["calibration"] or {}).get("settings") or {}).get("targets_shown")
        if isinstance(shown, dict):
            listed.append((s, shown))
    if not listed:
        return ""

    def mm(s, shown) -> str | None:
        area = _list((s["calibration"].get("display") or {}).get("tracker_stored_area_mm"))
        width_mm = _num(area[0]) if len(area) == 2 else None
        width_px = _num((_list(s["meta"].get("display_px")) or [None])[0])
        outer = _num(shown.get("outer_px"))
        return f"{outer * width_mm / width_px:.1f}" if outer and width_mm and width_px else None

    def seconds(targets, key) -> str:
        return _distinct(f"{v:g}" for v in (_num(t.get(key)) for t in targets) if v is not None)

    px = _distinct(f"{v:g}" for v in (_num(t.get("outer_px")) for _, t in listed) if v is not None)
    widths = [w for w in (mm(s, t) for s, t in listed) if w]
    size = f"{px} px ({_distinct(widths)} mm) across" if widths else f"{px} px across"
    colours = _distinct(t.get("background") or "grey" for _, t in listed)
    background = "a grey background" if colours == "grey" else f"a background of {colours}"
    if all(t.get("target") == "Titta's MyDot2" for _, t in listed):
        text = (
            "The target was Titta's default, a black disc with a white cross and a black centre (the combination of "
            f"bull's eye and cross hair Thaler et al., 2013, recommend), {size}, on {background}"
        )
    else:
        text = f"The target was {size} [Researcher: the custom target's appearance]"
    animated = [t for _, t in listed if t.get("animated")]
    still = [t for _, t in listed if not t.get("animated")]
    moved = (
        f"moved to each position in random order over {seconds(animated, 'move_s')} s at twice that size, then "
        f"pulsed in size while it stayed {seconds(animated, 'shown_s')} s"
    )
    appeared = f"appeared at each position in random order and stayed {seconds(still, 'shown_s')} s"
    if animated and still:
        text += f". In {len(animated)} of these {len(listed)} sessions it {moved}; in the others it {appeared}"
    else:
        text += f". It {moved if animated else appeared}"
    coverage = f" (listed in {len(listed)} of {len(sessions)} sessions)" if len(listed) < len(sessions) else ""
    return f"{text}{coverage}; validation used the gaze of the last 300 ms at each target. "


def _check_accuracy(check: dict) -> bool:
    """Whether an accuracy check measured an accuracy for either eye."""
    return any(_num((check.get(eye) or {}).get("accuracy_deg")) is not None for eye in ("left", "right"))


def _absences(gaze_dir: Path) -> list | None:
    """The session's minutes without eyes, or None when its recorder predates logging them (its status has no
    ``away``): no file then means unknown, not none."""
    return absences(gaze_dir) if "away" in _json(gaze_dir / "status.json") else None


def _absence_text(sessions, n_sessions: int) -> str:
    logged = [s for s in sessions if s["absences"] is not None]
    away = [s for s in logged if s["absences"]]
    if not logged:
        return ""
    which = "" if len(logged) == n_sessions else " whose recorder logged it"
    if len(logged) == 1:
        scope = "In the session" if n_sessions == 1 else f"In the one session{which}"
        if not away:
            return f"{scope}, the tracker never went a minute or more without finding eyes. "
    elif not away:
        return (
            f"In none of the {len(logged)} sessions{which} did the tracker go a minute or more without finding eyes. "
        )
    else:
        scope = f"In {len(away)} of the {len(logged)} sessions{which}"
    times = sum(len(s["absences"]) for s in away)
    followed = sum(checked_after(s["absences"], s["checks"]) for s in away)
    minutes = [sum(r["to_unix_ms"] - r["from_unix_ms"] for r in s["absences"]) / 60000 for s in away]
    each = f"{_stat(minutes, ' min', 1)} without eyes" + ("" if len(logged) == 1 else " per such session")
    return (
        f"{scope}, the tracker found no eyes for a minute or more ({_n(times, 'time')} in all; {each}), and an "
        f"accuracy check followed {followed} of them. "
    )


def _fixation_settings(report: dict) -> str | None:
    """How I2MC was set for one session, from ``derived/fixations.json``; None if the file is not one of ours."""
    settings = report.get("settings") if isinstance(report.get("settings"), dict) else {}
    try:
        kept = [int(d) for d in settings["downsamples"]]
        per_deg = px_per_deg(float(settings["xres"]), float(settings["scrSz"][0]), float(settings["disttoscreen"]))
        merge = float(settings["maxMergeDist"]) / per_deg
        advised = advised_downsamples(float(settings["freq"]))
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return None
    if not kept:
        return None
    factors = " and ".join(map(str, kept))
    if kept != advised:
        factors += f" (its authors advise {' and '.join(map(str, advised))}; only factors that divide the rate work)"
    filtered = (
        f"with a Chebyshev filter of order {settings.get('chebyOrder', 8):g}"
        if settings.get("downsampFilter", True)
        else "without a filter"
    )
    step = float(settings.get("steptime", 0.02))
    moved = "one sample at a time" if step == 0 else f"{step * 1000:g} ms at a time"
    return (
        f"gaps of up to 100 ms were interpolated (Steffen interpolation); the clustering used downsampling by "
        f"{factors} {filtered} and a 200 ms window moved {moved}, and samples whose clustering weight was below its "
        f"mean plus two standard deviations were taken as fixation; fixations closer than {merge:.2f}° and 30 ms were "
        "merged, and those shorter than 40 ms dropped"
    )


def _fixation_text(sessions) -> str:
    done = [s["fixations"] for s in sessions if s.get("fixations")]
    described = [d for d in done if _fixation_settings(d)]
    if not described:
        return ""
    algorithm = _distinct(d.get("algorithm") for d in described)
    scope = "In each session" if len(described) == len(sessions) else f"In {len(described)} of {len(sessions)} sessions"
    settings = "; in others, ".join(dict.fromkeys(_fixation_settings(d) for d in described))
    stretches = " / ".join(
        dict.fromkeys(
            f"about {(_num(d.get('segment_s')) or 300) / 60:g} minutes, cut where no eye was found for "
            f"{_num(d.get('split_s')) or 1:g} s or more"  # files from before split_s was recorded used 1 s
            for d in described
        )
    )
    medians = [d.get("median_duration_ms") for d in described if isinstance(d.get("median_duration_ms"), (int, float))]
    found = (
        f"The median fixation lasted {_stat(medians, ' ms', 0)}. "
        if medians
        else "No fixations were found. "
        if not any(d.get("fixations") for d in described)
        else ""
    )
    return (
        f"{scope}, StudyTrace classified fixations with {algorithm} (Hessels et al., 2017, "
        f"https://doi.org/10.3758/s13428-016-0822-1) with its authors' settings for the tracker's rate, on stretches "
        f"of {stretches}: {settings}. {found}{_code_text(described)}{_area_text(described)}{_app_text(described)}"
        f"{_chat_text(described)}{_page_text(described)}{_suggestion_text(described)}"
    )


def _area_text(described) -> str:
    """How fixations were given the IDE's areas, from the ``ide_areas`` block of each session's ``fixations.json``."""
    labelled = [d for d in described if isinstance(d.get("ide_areas"), dict)]
    if not labelled:
        return ""
    scope = (
        "each fixation" if len(labelled) == len(described) else f"each fixation in {len(labelled)} of those sessions"
    )
    on = (
        "on the IDE's window"
        if all(d["ide_areas"].get("gate") == "window" for d in labelled)
        else "made while the IDE was in front"
    )
    names = {
        str(name)
        for d in labelled
        if isinstance(d["ide_areas"].get("fixations"), dict)
        for name in d["ide_areas"]["fixations"]
    }
    kinds = ["the editor", "a tool window"] + [
        kind
        for kind, found in (
            ("the code completion list", "completion" in names),
            ("a popup", "popup" in names),
            ("a dialog", "dialog" in names),
            ("the sticky lines", "sticky_lines" in names),
            ("a pending inline suggestion", any(name.startswith("suggestion") for name in names)),
        )
        if found
    ]
    return (
        f"StudyTrace gave {scope} {on} the IDE area under its centre ({', '.join(kinds[:-1])} or {kinds[-1]}, the one "
        "on top where they overlapped), from snapshots of where the IDE showed them, taken every half second (as "
        "Weber et al., 2023, https://doi.org/10.1145/3603555.3603571, labelled fixations with Visual Studio's "
        "windows). "
    )


def _app_text(described) -> str:
    """How fixations were given the app looked at, from the ``apps`` block of each session's ``fixations.json``."""
    labelled = [d for d in described if isinstance(d.get("apps"), dict)]
    if not labelled:
        return ""
    scope = (
        "each fixation" if len(labelled) == len(described) else f"each fixation in {len(labelled)} of those sessions"
    )
    rates = {d["apps"].get("read_hz") for d in labelled}
    rate = next(iter(rates)) if len(rates) == 1 else None
    read = f"read {rate:g} times a second" if isinstance(rate, (int, float)) else "read with the front application"
    areas = " and between IDE areas" if any(isinstance(d.get("ide_areas"), dict) for d in described) else ""
    return (
        f"StudyTrace also gave {scope} the application whose window was on top under its centre, from the windows on "
        f"the participant display, front to back, {read}, and counted the switches between "
        f"applications{areas} over consecutive fixations (attention switching; Sharafi et al., 2015, "
        "https://doi.org/10.1109/APSEC.2015.53). "
    )


def _chat_text(described) -> str:
    """How fixations on an AI chat in Chrome were given its parts, from the ``chat_areas`` block of each session's
    ``fixations.json``."""
    labelled = [d for d in described if isinstance(d.get("chat_areas"), dict)]
    if not labelled:
        return ""
    scope = "sessions" if len(labelled) == len(described) else f"{len(labelled)} of those sessions"
    text = (
        f"In {scope} with an AI chat in Chrome, a fixation where the chat's window was on top was given the part of "
        "the chat under its centre (an answer, a code block in an answer, a prompt, or the box for writing the next "
        "one), from the boxes of the messages in view that the browser extension reported whenever they changed and "
        "every 10 s, each trusted for 25 s at most, as Alakmeh et al. (2026, https://doi.org/10.1145/3744916.3773132) "
        "took each suggestion's box from the page. "
    )
    counts = [d["chat_areas"].get("fixations") for d in labelled]
    if all(
        isinstance(c, dict) and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in c.values())
        for c in counts
    ):
        total, unknown = sum(sum(c.values()) for c in counts), sum(c.get("unknown", 0) for c in counts)
        if unknown:
            text += (
                f"Where the page was on the screen could not be told for {unknown:,} of the {total:,} fixations on the "
                f"chat's window ({100 * unknown / total:.1f}%: the page pinched, or developer tools or a side panel "
                "open and the pointer still since); they have no part. "
            )
    return text


def _page_text(described) -> str:
    """How fixations on the study's web pages were given their parts, from the ``page_parts`` block of each session's
    ``fixations.json``."""
    pages = [d["page_parts"] for d in described if isinstance(d.get("page_parts"), dict)]
    if not pages:
        return ""
    scope = "sessions" if len(pages) == len(described) else f"{len(pages)} of those sessions"
    text = (
        f"In {scope} with a recorded web page in Chrome, a fixation was given the heading, paragraph, list item, table "
        "row, code block or picture of the page's main content under its centre, from the boxes of those in view that "
        "the browser extension reported whenever they changed and every 10 s, each trusted for 25 s at most. A part "
        "counted as looked at with at least one fixation. "
    )
    counts = [[page.get(key) for key in ("parts", "shown", "looked_at")] for page in pages]
    if all(isinstance(n, int) and not isinstance(n, bool) for count in counts for n in count):
        shares = [[100 * n / count[0] for n in count[1:]] for count in counts if count[0]]
        if shares:
            shown, looked = (statistics.fmean(share) for share in zip(*shares, strict=True))
            text += (
                f"On average {shown:.0f}% of the parts of the pages a participant opened came into view, and "
                f"{looked:.0f}% were looked at. "
            )
    return text


OUTCOME_WORDS = {  # suggestions.OUTCOMES, as the methods say them
    "accepted": "accepted with Tab",
    "accepted_in_parts": "accepted a word or a line at a time",
    "typed_out": "typed out to their end",
    "rejected_active": "dismissed with Esc or a click",
    "rejected_passive": "passed over as the participant typed on",
    "ended": "ended otherwise",
    "unknown": "of unknown end",
}


def _suggestion_text(described) -> str:
    """How inline suggestions were measured, from the ``suggestions`` block of each session's ``fixations.json``."""
    measured = [d["suggestions"] for d in described if isinstance(d.get("suggestions"), dict)]
    counts = [
        m
        for m in measured
        if all(isinstance(m.get(k), int) and not isinstance(m.get(k), bool) for k in ("shown", "visible", "looked_at"))
        and isinstance(m.get("not_looked_at"), int)
        and isinstance(m.get("outcomes_looked_at"), dict)
    ]
    if not counts:
        return ""
    scope = (
        "each inline code suggestion"
        if len(measured) == len(described)
        else (f"each inline code suggestion in {len(measured)} of those sessions")
    )
    method = (
        f"StudyTrace measured {scope} the IDE showed from its own inline-completion events (when it was shown "
        "and hidden, and why), as Alakmeh et al. (2026, https://doi.org/10.1145/3744916.3773132) measured GitHub "
        "Copilot's in VS Code: a suggestion was looked at when a fixation's centre fell within two line heights to "
        "either side of where its text was drawn, or one above or below, while it showed, the IDE's window was on "
        "top there and no popup or tool window covered it; those visible for less than 250 ms were left out as "
        "incidental. "
    )
    plugins = sorted({name for m in counts for name in (m.get("plugins") or {}) if isinstance(name, str)})
    if len(plugins) > 1:
        method += f"The suggestions came from {len(plugins)} plugins ({', '.join(p or 'unnamed' for p in plugins)}). "
    if len(counts) == 1:
        m = counts[0]
        outcomes = [
            f"{n:,} {OUTCOME_WORDS.get(name, name)}"
            for name, n in m["outcomes_looked_at"].items()
            if isinstance(n, int) and n
        ]
        told = m["looked_at"] + m["not_looked_at"]
        unknown = f" (for {m['visible'] - told:,} it could not be told)" if m["visible"] > told else ""
        ended = ", and of those looked at, " + (", ".join(outcomes[:-1]) + " and " if len(outcomes) > 1 else "")
        found = (
            f"Of {m['shown']:,} suggestions shown, {m['visible']:,} were visible for 250 ms or more; of these, "
            f"{m['looked_at']:,} were looked at and {m['not_looked_at']:,} were not{unknown}"
            f"{ended + outcomes[-1] if outcomes else ''}. "
        )
        return method + found
    looked = [
        100 * m["looked_at"] / (m["looked_at"] + m["not_looked_at"])
        for m in counts
        if m["looked_at"] + m["not_looked_at"]
    ]
    accepted = [100 * (m["outcomes_looked_at"].get("accepted") or 0) / m["looked_at"] for m in counts if m["looked_at"]]
    return method + (
        f"Of the suggestions visible for 250 ms or more whose looking could be told, {_stat(looked, '%', 0)} were "
        f"looked at per session, and {_stat(accepted, '%', 0)} of those looked at were accepted with Tab. "
    )


def _code_text(described) -> str:
    """How fixations were given code lines, from the ``code`` block of each session's ``fixations.json``."""
    coded = [d for d in described if isinstance(d.get("code"), dict) and isinstance(d["code"].get("fixations"), dict)]
    if not coded:
        return ""
    rows = [
        (f.get("on_code"), d.get("fixations"), f.get("other_app_in_front"), f.get("line_covered", 0))
        for d in coded
        for f in [d["code"]["fixations"]]
    ]
    rows = [row for row in rows if all(isinstance(v, int) and not isinstance(v, bool) for v in row) and row[1]]
    shares = [d["code"].get("median_share") for d in coded if isinstance(d["code"].get("median_share"), (int, float))]
    if not rows:
        return ""
    by_window = sum(d["code"].get("gate") == "window" for d in coded)
    other = (
        "fell on another app's window or on none"
        if by_window == len(coded)
        else "came while another app was in front or its window was under the gaze"
        if by_window
        else "came while another app was in front"
    )
    covered = "were on a tool window, popup, dialog, sticky line or pending suggestion over the editor"
    if len(rows) == 1:
        on_code, total, elsewhere, on_covered = rows[0]
        parts = [
            f"{on_code:,} of {total:,} fixations were on a code line"
            + (f", with a median of {shares[0]:.0%} of their samples on it" if shares else ""),
            f"{elsewhere:,} {other}",
        ] + ([f"{on_covered:,} {covered}"] if on_covered else [])
    else:
        parts = [
            f"{_stat([100 * a / n for a, n, _, _ in rows], '%', 0)} of each session's fixations were on a code line, "
            f"with a median of {_stat([100 * v for v in shares], '%', 0)} of their samples on it",
            f"{_stat([100 * e / n for _, n, e, _ in rows], '%', 0)} {other}",
        ] + ([f"{_stat([100 * c / n for _, n, _, c in rows], '%', 0)} {covered}"] if any(r[3] for r in rows) else [])
    counts = ", ".join(parts[:-1]) + ", and " + parts[-1]
    scope = "each fixation" if len(coded) == len(described) else f"each fixation in {len(coded)} of those sessions"
    if by_window == len(coded):
        shown = (
            "only where the IDE's window was on top under the gaze, by the windows logged on the participant display"
        )
    elif by_window:
        shown = (
            f"only where the IDE's window was on top under the gaze, by the windows logged on the participant display "
            f"(in {by_window} of those sessions), or while the IDE was in front on that display (in the others)"
        )
    else:
        shown = "only while the IDE was in front on the participant display"
    if any(isinstance(d.get("ide_areas"), dict) for d in coded):
        shown += (
            ", and not where the StudyTrace bridge saw one of the IDE's tool windows, popups or dialogs, its sticky "
            "lines, or a pending inline suggestion, there"
        )
    return (
        f"StudyTrace gave {scope} the code line most of CodeGRITS's samples with both eyes during it fell on (as "
        "iTrace-Toolkit does for its targets; Behler et al., 2023, https://doi.org/10.1109/ICSE-Companion58688.2023.00022), "
        f"{shown}, because CodeGRITS maps gaze into the editor under other windows too: {counts}. "
    )


def _distinct(values, unit: str = "") -> str:
    seen = sorted({str(v) for v in values if v not in (None, "")})
    return " / ".join(seen) + unit if seen else MISSING


def _measured_pupil(h5: Path) -> dict:
    try:
        return (pupil_diameter(h5) if h5.is_file() and not h5.is_symlink() else None) or {}
    except (OSError, ValueError):
        return {}


def _signals(h5: Path) -> dict:
    try:
        return measured_signals(h5) if h5.is_file() and not h5.is_symlink() else {}
    except (OSError, ValueError):
        return {}


def _loss_at_desk(gaze_dir: Path, logged: bool) -> float | None:
    """Data loss leaving out the session's minutes without eyes, the ones running at the stop included; None without
    any (then it is the session's own)."""
    h5 = gaze_dir / "gaze.h5"
    spans = [
        (row["from_system_us"], row["to_system_us"])
        for row in (absences(gaze_dir, until_stop=True) if logged else [])
        if isinstance(row.get("from_system_us"), int) and isinstance(row.get("to_system_us"), int)
    ]
    if not spans:
        return None
    try:
        result = loss_outside(h5, spans) if h5.is_file() and not h5.is_symlink() else None
    except (OSError, ValueError):
        return None
    return result["missing_pct"] if result else None


def _measured_distance(h5: Path) -> dict:
    try:
        return (viewing_distance(h5) if h5.is_file() and not h5.is_symlink() else None) or {}
    except (OSError, ValueError, KeyError):  # an unreadable file: the item says so
        return {}


def draft(sessions: list) -> dict:
    """Item ID -> (status, text). Status is "filled", "partial" or "researcher"."""
    n_sessions = len(sessions)
    n_people = len({s["participant"] for s in sessions})
    model = _distinct(s["device"].get("model") for s in sessions)
    firmware = _distinct(s["device"].get("firmware") for s in sessions)
    versions = {}
    for s in sessions:
        for k, v in s["versions"].items():
            versions.setdefault(k, set()).add(str(v))
    wanted = ("studygaze", "studytrace", "tobii_research", "TittaPy", "titta", "psychopy", "python")
    software = ", ".join(f"{k} {'/'.join(sorted(versions[k]))}" for k in wanted if k in versions)
    freq = _distinct((_num(s["device"].get("frequency_hz")) for s in sessions), " Hz")
    rates = [_num(s["summary"].get("effective_rate_hz")) for s in sessions]
    loss = [_num(s["summary"].get("missing_pct")) for s in sessions]
    at_desk = [s["loss_at_desk"] for s in sessions if s.get("loss_at_desk") is not None]
    distances = [_num(s["meta"].get("viewing_distance_cm")) for s in sessions]
    measured = [s["distance"] for s in sessions if s["distance"]]
    medians = [m["median_mm"] / 10 for m in measured]
    spreads = [(m["p95_mm"] - m["p5_mm"]) / 10 for m in measured]
    px = _distinct(("x".join(str(v) for v in s["meta"].get("display_px") or []) for s in sessions), " px")
    areas = _distinct(
        (
            "x".join(
                f"{v:.0f}"
                for v in (s["calibration"].get("display") or {}).get("tracker_stored_area_mm")
                or s["device"].get("display_area_mm")
                or []
            )
            for s in sessions
        ),
        " mm",
    )
    settings = [s["calibration"].get("settings") or {} for s in sessions]
    points = _distinct(each.get("n_calibration_points") for each in settings)
    limits = [(s["meta"].get("config") or {}).get("quality") or {} for s in sessions]
    limit = _distinct(
        (own.get("max_accuracy_deg") or each.get("max_accuracy_deg") for own, each in zip(settings, limits)), "°"
    )
    loss_limit = _distinct((each.get("max_data_loss_pct") for each in limits), "%")
    attempts = [_num(s["calibration"].get("attempts")) for s in sessions]
    validated = sum(1 for s in sessions if s["validation"])
    pairs = [s for s in sessions if all(k in (s["replay"].get("markers") or {}) for k in ("start", "end"))]
    drift = [_num((s["replay"].get("video_clock") or {}).get("drift_ppm")) for s in pairs]
    offsets = [_num(s["alignment"].get("offset_ms")) for s in sessions]
    acc_cal, acc_val = _eyes(sessions, "calibration", "accuracy_deg"), _eyes(sessions, "validation", "accuracy_deg")
    rms_cal, rms_val = _precision(sessions, "calibration", 0), _precision(sessions, "validation", 0)
    std_cal = _precision(sessions, "calibration", 1)
    titta_only = sum(
        1
        for s in sessions
        for record in ("calibration", "validation")
        if s[record] and precision(s[record], "left")[0] is None
    )
    has_precision = any(v is not None for d in (rms_cal, rms_val, std_cal) for values in d.values() for v in values)

    signals = {eye: set().union(*(s["signals"].get(eye, ()) for s in sessions)) for eye in ("left", "right")}
    eyes = [eye for eye, found in signals.items() if "gaze_point" in found]
    captured = [words for name, words in SIGNALS.items() if any(name in found for found in signals.values())]
    code_lines = [_code_line(s) for s in sessions]
    pupils = [s["pupil"] for s in sessions if _num(s["pupil"].get("median_mm")) is not None]
    cal_pupils = [v for v in (_num(s["calibration"].get("pupil_mm")) for s in sessions if s["calibration"]) if v]
    # Per session, how far apart the task's apps kept the pupil: their gaze is shifted by different amounts.
    app_gaps = [max(a.values()) - min(a.values()) for a in (s["app_pupils"] for s in sessions) if len(a) > 1]
    checked = [s for s in sessions if s["checks"]]
    results = [c for s in checked for c in s["checks"] if _check_accuracy(c)]
    sessions_measured = sum(1 for s in checked if any(_check_accuracy(c) for c in s["checks"]))
    with_result, failed = len(results), sum(len(s["checks"]) for s in checked) - len(results)
    acc_check, acc_worst = {}, {}
    for eye in ("left", "right"):  # per session, the mean over its checks and the largest one
        per_session = [[_num((c.get(eye) or {}).get("accuracy_deg")) for c in s["checks"]] for s in checked]
        per_session = [[v for v in values if v is not None] for values in per_session]
        acc_check[eye] = [statistics.mean(values) for values in per_session if values]
        acc_worst[eye] = [max(values) for values in per_session if values]
    known_drift = [d for d in drift if d is not None]
    known_offsets = [o for o in offsets if o is not None]
    drift_text = f" (video clock drift {_stat(known_drift, ' ppm', 1)})" if known_drift else ""
    windows = [w for s in sessions for w in _list(s["alignment"].get("window_offsets_ms")) if _num(w) is not None]
    offset_text = (
        "; the offset of CodeGRITS's timestamps was estimated by cross-correlating its gaze with the recorder's "
        f"({_stat(known_offsets, ' ms', 1)}"
        + (f"; two-minute windows ranged {min(windows):.1f} to {max(windows):.1f} ms" if windows else "")
        + ")"
        if known_offsets
        else ""
    )

    task_rms = [
        d["median_rms_deg"]
        for d in (s.get("fixations") for s in sessions)
        if d and _fixation_settings(d) and isinstance(d.get("median_rms_deg"), (int, float))
    ]
    task_precision = (
        f"During the task, the fixations' RMS sample-to-sample deviation had a median of {_stat(task_rms, '°')}"
        f"{' across sessions' if _several(task_rms) else ''}, as I2MC computes it: from the mean of the eyes found, "
        "leaving out interpolated samples, in degrees at the screen's centre."
        if task_rms
        else ""
    )
    missing = [] if has_precision else ["precision at validation." if task_rms else "precision of the gaze data."]
    if titta_only:
        missing.append(
            f"StudyTrace left out the precision of {_n(titta_only, 'calibration or validation record')} "
            "holding Titta's own figures, which are not RMS-S2S or STD."
        )
    precision_note = f"[Researcher: {' '.join(missing)}]" if missing else ""
    sources = (
        f"Values are from {n_people} participants" if n_people > 1 else "Values are from one participant"
    ) + ". Each available session contributes once per eye and measure. Repeated sessions have equal weight."

    def per_eye(values: dict, unit="°") -> str:
        return "; ".join(f"{eye} eye {_stat(values[eye], unit)}" for eye in ("left", "right"))

    target = _target_text(sessions)
    unmeasured = f"; {_n(failed, 'more check')} found no gaze to measure" if failed else ""
    check_settings = [c.get("settings") if isinstance(c.get("settings"), dict) else {} for c in results]
    durations = [_list(cs.get("target_s")) for cs in check_settings]
    firsts = _distinct(f"{v:g}" for v in (_num(d[0]) for d in durations if d) if v is not None)
    eaches = _distinct(f"{v:g}" for d in durations for v in (_num(x) for x in d[1:]) if v is not None)
    check_window = _distinct(f"{v:g}" for v in (_num(cs.get("window_ms")) for cs in check_settings) if v is not None)
    backgrounds = {cs.get("background") for cs in check_settings}
    timing = (
        f"for {firsts} s (the first) and {eaches} s each"
        if MISSING not in (firsts, eaches)
        else "[Researcher: how long each target stayed]"
    )
    measured_part = (
        f"in the last {check_window} ms of each target"
        if check_window != MISSING
        else "[Researcher: the part of each target's gaze measured]"
    )
    behind = (
        "over the participant's screen"
        if backgrounds == {"the participant's screen"}
        else "[Researcher: the background behind the targets]"
    )
    skipped = sum(_num(c.get("targets_missed")) or 0 for c in results)
    left_out = (
        f" Left out {'was' if skipped == 1 else 'were'} {_n(skipped, 'target')} the participant did not look at, where the "
        f"gaze was more than {MISSED_DEG:g}° and three times the usual distance from the targets' median offset."
        if skipped
        else ""
    )
    during = (
        "StudyTrace did not check calibration quality during recording. "
        if not checked
        else f"Accuracy checks during recording were run in {len(checked)} of {n_sessions} sessions, but none found "
        "gaze to measure. "
        if not with_result
        else f"Accuracy was also checked during recording ({_n(with_result, 'check')} in {sessions_measured} of "
        f"{n_sessions} sessions{unmeasured}): while recording continued, the same target was shown still {behind} at "
        f"the validation positions {timing}, and accuracy was computed as above from the recorded gaze "
        f"{measured_part}.{left_out} Per session, the mean over its checks was {per_eye(acc_check)}, and the "
        f"largest check was {per_eye(acc_worst)}. "
    )

    text = {
        "A1": ("filled", f"{model} (Tobii AB, Sweden).")
        if model.startswith("Tobii ")
        else ("partial", f"{model}. [Researcher: the manufacturer.]"),
        "A2": ("filled", f"Software: {software or MISSING}. Firmware: {firmware}."),
        "A3": ("filled", TECHNIQUE[model])
        if model in TECHNIQUE
        else ("researcher", "[Researcher: the tracker's measurement technique as the manufacturer documents it.]"),
        "A4": (
            "filled",
            f"The native sampling frequency was {freq}; the effective rate of stored samples was {_stat(rates, ' Hz')}.",
        ),
        "A5": (
            "partial" if measured else "researcher",
            "[Researcher: head movement restriction, e.g. none (remote tracker, no chin rest).]"
            + (
                f" Within a session, the middle 90% of the distances from the eyes to the screen the tracker measured spanned "
                f"{_stat(spreads, ' cm', 1)}{' across sessions' if _several(spreads) else ''}."
                if measured
                else ""
            ),
        ),
        "A6": ("filled", "Both eyes, each with its own gaze point." if len(eyes) > 1 else f"The {eyes[0]} eye.")
        if eyes
        else ("researcher", "[Researcher: which eyes were recorded.]"),
        "A7": (
            "filled",
            f"For each eye, {'; '.join(captured)}. Each value has a flag that says whether it was valid, and each sample "
            "the time on the tracker's and on the computer's clock (µs).",
        )
        if captured
        else ("researcher", "[Researcher: the captured signals, their units and coordinate system.]"),
        "A8": (
            "partial" if pupils else "researcher",
            "[Researcher: room lighting, at least dark, moderate or light, and whether the screen was mostly light or dark.]"
            + (
                f" The pupil diameter the tracker measured (mean of the eyes) had a median of "
                f"{_stat([p['median_mm'] for p in pupils], ' mm')}{' per session' if _several(pupils) else ''}, and its middle 90% spanned "
                f"{_stat([p['p95_mm'] - p['p5_mm'] for p in pupils], ' mm')}"
                + (f"; at the validation after calibration it was {_stat(cal_pupils, ' mm')}" if cal_pupils else "")
                + "."
                + (
                    " Between the apps in front for a tenth or more of the measured pupil, the median pupil differed"
                    f" by {_stat(app_gaps, ' mm')}{' per session' if _several(app_gaps) else ''}, so gaze on them"
                    " may be shifted by different amounts."
                    if app_gaps
                    else ""
                )
                if pupils
                else ""
            ),
        ),
        "A9": (
            "partial",
            f"The calibration used {points} targets. "
            + _attempts(attempts)
            + target
            + f"The configured limits for each eye were {limit} for accuracy and {loss_limit} for lost samples. "
            "Accuracy is the median angle between the gaze and the target per validation target, averaged over "
            f"targets (as Titta computes it). After calibration it was {per_eye(acc_cal)}"
            + (f", and after recording {per_eye(acc_val)}" if validated else "")
            + f". Validation was repeated after recording in {validated} of {n_sessions} sessions. "
            + during
            + _absence_text(sessions, n_sessions)
            + sources
            + (
                " [Researcher: the participant's task during calibration.]"
                if target
                else " [Researcher: target appearance and duration, and the participant's task during calibration.]"
            ),
        ),
        "A10": (
            ("partial" if missing else "filled") if has_precision else "partial" if task_rms else "researcher",
            " ".join(
                part
                for part in (
                    f"Precision (RMS sample-to-sample) after calibration was {per_eye(rms_cal)}, and after recording "
                    f"{per_eye(rms_val)}; precision (STD) after calibration was {per_eye(std_cal)}. "
                    "Precision is the RMS of the angles between successive samples and the standard deviation of the "
                    "gaze direction around its mean, per validation target, averaged over targets (Niehorster et al., "
                    "2020, https://doi.org/10.3758/s13428-020-01400-9). " + sources
                    if has_precision
                    else "",
                    task_precision,
                    precision_note,
                )
                if part
            ),
        ),
        "A11": (
            "partial",
            "StudyTrace stored the samples as the tracker gave them, without filtering or interpolation. "
            + (fixation_text := _fixation_text(sessions))
            + (
                "[Researcher: further processing in the analysis.]"
                if fixation_text
                else "[Researcher: processing and event detection in the analysis.]"
            ),
        ),
        "A12": (
            "partial",
            f"Both eyes were marked invalid in {_stat(loss, '%', 1)} of received samples. "
            + (
                f"Leaving out the minutes without eyes for a minute or more, in the {_n(len(at_desk), 'session')} "
                f"that had them, it was {_stat(at_desk, '%', 1)}. "
                if at_desk
                else ""
            )
            + "[Researcher: report undelivered samples and additional exclusions during analysis separately.]",
        ),
        "B1": (
            "partial",
            f"The video holds the markers of the start and the end in {len(pairs)} of {n_sessions} sessions"
            + drift_text
            + offset_text
            + ". [Researcher: end-to-end tracker latency was not measured, or how it was measured.]",
        ),
        "C1": (
            "filled",
            f"Participants sat {_stat(distances, ' cm', 0)} from the display, as entered before calibration. "
            + (
                f"The tracker measured a median distance from the eyes to the screen of "
                f"{_stat(medians, ' cm', 1)}{' across sessions' if _several(medians) else ''}. "
                if measured
                else ""
            )
            + f"The tracked display area measured {areas} at {px}."
            + (
                " Code lines in the editor were "
                f"{_stat([h for h, _, _ in code_lines], ' pt', 1)} tall, "
                f"{_stat([d for _, d, _ in code_lines], '°')} at the eyes' distance, as CodeGRITS mapped gaze to "
                f"lines; accuracy after calibration (mean of the eyes) was {_stat([r for _, _, r in code_lines], '', 2)} "
                "line heights. Gaze is assigned to the neighbouring line once its vertical error exceeds half a line."
                if any(h for h, _, _ in code_lines)
                else ""
            ),
        ),
    }
    for item, (status, body) in text.items():
        if status == "filled" and MISSING in body:
            text[item] = ("partial", body)
    return {"sessions": n_sessions, "participants": n_people, "items": text, "recorders": recorder_summary(sessions)}


def recorder_summary(sessions: list) -> dict:
    """(title, version) -> sessions and capture sentences, from each session's recorder.json files."""
    recorders = {}
    for session in sessions:
        for manifest in session.get("recorders", []):
            entry = recorders.setdefault((manifest["title"], manifest["version"]), {"sessions": 0, "captures": []})
            entry["sessions"] += 1
            entry["captures"] = list(dict.fromkeys([*entry["captures"], *manifest["captures"]]))
    return recorders


def _folded(name) -> str:
    """A name as folders are compared: on a Mac's drive the Finder's “/” is a “:”."""
    return " ".join(unicodedata.normalize("NFC", str(name or "")).replace(":", "/").split()).lower()


def _pictures(sessions: list) -> list[str]:
    """What StudyGaze showed, from the plan each session was recorded with (``pictures``). A picture in a folder is for
    the condition or the task the folder is named after, so sessions may have seen different ones."""
    shown: dict = {}
    for session in sessions:
        study = session["study"]
        plan = study.get("plan") if isinstance(study.get("plan"), dict) else {}
        pictures = plan.get("pictures")
        if not isinstance(pictures, dict) or not _list(pictures.get("files")):
            continue
        tasks = {
            _folded(task.get("title")): task.get("id") for task in _list(plan.get("tasks")) if isinstance(task, dict)
        }
        conditions = {_folded(name) for name in _list(plan.get("conditions"))}
        folders = [{_folded(name) for name in str(file).split("/")[:-1]} for file in pictures["files"]]
        mine = {_folded(study.get("condition"))} | {title for title, own in tasks.items() if own == study.get("taskId")}
        count = sum(names <= mine for names in folders)
        by = [
            kind for kind, known in (("condition", conditions), ("task", set(tasks))) if set().union(*folders) & known
        ]
        key = (count, _num(pictures.get("seconds")), pictures.get("random") is True, " and ".join(by))
        if count:
            shown[key] = shown.get(key, 0) + 1
    if not shown:
        return []
    lines = ["## Pictures", ""]
    for (count, seconds, random, by), times in shown.items():
        order = "in an order drawn for each session" if random else "in the same order for everyone"
        time = f"for {seconds:g} s" if seconds else "until the participant pressed the space bar"
        chosen = f"Which ones depended on the session's {by}. " if by else ""
        lines += [
            f"In {_n(times, 'session')}, the participant viewed {_n(count, 'picture')} one after another, {order}. {chosen}Each "
            f"stayed {time} and followed a black fixation cross shown for 1 s. The pictures stood in the middle of a grey "
            "screen (#808080), in their own size or, if larger, as large as the screen allowed. [Researcher: what the "
            "pictures show, where they come from, their size, and what participants were asked to do.]",
            "",
        ]
    return lines


def _eye_tracking(result: dict) -> list[str]:
    sessions = f"{_n(result['sessions'], 'session')} of {_n(result['participants'], 'participant')}"
    return [
        "## Eye tracking",
        "",
        f"From {sessions}, following the minimal reporting guideline ({DUNN}, "
        "https://doi.org/10.3758/s13428-023-02187-1).",
        "",
        "\n\n".join(f"**{topic}**  \n{result['items'][item][1]}" for item, topic in ITEMS),
        "",
    ]


def _checklist(result: dict) -> list[str]:
    status = {
        "filled": "Filled from the recordings",
        "partial": "Partly filled: complete it",
        "researcher": "Needs you",
    }
    lines = ["## Eye-tracking checklist", "", "| Item | Topic | Status |", "|---|---|---|"]
    return lines + [f"| {item} | {topic} | {status[result['items'][item][0]]} |" for item, topic in ITEMS]


def markdown(result: dict | None, notes: list, recorded: list | None = None, plan=None, areas=()) -> str:
    """``result`` is the eye-tracking draft, None for a study without gaze; ``recorded`` is every session that counts,
    ``plan`` the study's setup as it is now, and ``areas`` the lines about its areas."""
    lines = [
        "# Methods (draft)",
        "",
        f"Drafted from the recordings by StudyTrace {__version__}, StudyGaze's recorder. Replace every [Researcher: ...] before submission.",
        "",
    ]
    lines += design_methods.section(recorded, notes, plan) + _pictures(recorded) if recorded else []
    lines += _eye_tracking(result) if result else []
    lines += areas
    recorders = recorder_summary(recorded) if recorded else (result or {}).get("recorders")
    if recorders:
        lines += ["## Other recorded data" if result else "## Recorded data", ""]
        lines += [
            f"- **{title} {version}** ({_n(entry['sessions'], 'session')}): " + " ".join(entry["captures"])
            for (title, version), entry in sorted(recorders.items())
        ]
        lines.append("")
    lines += ai_methods.section(recorded) if recorded else []
    lines += _checklist(result) if result else []
    if notes:
        lines += ["", f"Left out{' of the eye-tracking part' if result else ''}: " + "; ".join(notes) + "."]
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, required=True, help="the Markdown file to write")
    parser.add_argument("--study", help="only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID to leave out (repeatable)")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} exists; choose a new file")
    try:
        sessions, notes = collect(args.root, args.study, set(args.pilot))
        recorded = collect_all(args.root, args.study, set(args.pilot))
    except ValueError as error:
        parser.error(str(error))
    if not recorded:
        parser.error("no finished participant sessions: " + ("; ".join(notes) or "none found"))
    from . import areas  # which takes the sessions that count from here

    drawn, _ = areas.study(args.root, args.study, set(args.pilot))
    result = draft(sessions) if sessions else None
    text = markdown(result, notes, recorded, setup(args.root), areas.section(drawn))
    args.out.write_text(text, encoding="utf-8")
    print(f"Methods draft for {_n(len(recorded), 'session')} written to {args.out}")


if __name__ == "__main__":
    main()
