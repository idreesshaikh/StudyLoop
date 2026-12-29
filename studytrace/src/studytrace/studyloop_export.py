"""Export finished StudyTrace sessions as one StudyLoop dataset: StudyEvent rows plus one metrics row per session.

The file loads with StudyLoop's ``analysis.dataset.Dataset.from_json``. Conversation text is never exported: agent
rows keep counts, models, tools and timing only. Simulated sessions are marked ``synthetic`` and sessions named with
``--pilot`` are marked ``pilot``, so StudyLoop keeps both out of confirmatory analysis. A session excluded in
StudyGaze carries its reason.

Events from any other recorder folder that follows the recorder contract (recorders.py) are exported with numbers,
true/false and, from recorders that keep no text, single words of their payload.

Answers to the questionnaires StudyGaze asked (questionnaires.jsonl) are exported as they were given, also those written
in the participant's own words, and ratings after each picture (ratings.csv) as their mean over the session's pictures.
The areas of interest that the study planned (areas.py) are exported in the same way, answered by the gaze.

Rows use StudyLoop's dataset fields: ``schemaVersion`` is the version the event was written under, and ``seq`` is the
number its source gave it, counted per session and source as the Study Event schema says. A gap in a source stays a
gap, so StudyLoop sees it, and the notes count it.
"""

import argparse
import json
import math
import re
from pathlib import Path

from . import areas
from .accuracy_check import checks
from .agent_transcripts import SOURCE as AGENTS
from .ai_use import ai_use, prompts_sent
from .calibration import precision
from .export_checks import exclusion_reason
from .fixations import out_of_date
from .foreground import off_display_seconds
from .gaze_io import loss_outside, viewing_distance
from .gaze_recorder import absences, checked_after
from .ide_plugins import _iso, _stamp
from .overview import ai_minutes
from .paths import participant_folder, pilot_participants, studyloop_participant
from .questionnaires import questions, scored
from .recorders import events as recorder_events
from .recorders import plain, readable
from .simulator import marked_simulated
from .storage import write_json
from .trials import ratings

QUESTIONNAIRES = "studytrace-questionnaires"
ANSWERED = ("instrumentId", "instrumentVersion", "instrumentHash", "timing")
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_SAFE_INT = 2**53 - 1  # largest integer exactly representable by StudyLoop's JavaScript consumers


def _json(path: Path):
    if path.is_symlink() or not path.is_file():
        return None
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


# Only structured study fields belong in a dataset. Local file paths, client IDs,
# prompts, responses and unrecognised client fields stay in the source session.
FIELDS = frozenset(
    {
        "agent",
        "helper",
        "kind",
        "role",
        "model",
        "tool",
        "chars",
        "durationMs",
        "reasoning",
        "thinking",
        "encrypted",
    }
)


def _events(path, keys, meta, notes):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return []
    valid = []
    skipped = gaps = 0
    seen = set()
    expected = 0
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if (
                    not isinstance(row, dict)
                    or row.get("v") != 6
                    or row.get("source") != AGENTS
                    or row.get("type") not in ("agent_turn", "tool_call", "agent_session_meta")
                    or not isinstance(row.get("payload"), dict)
                    or any(row.get(k) != keys[k] for k in ("sessionId", "participantId"))
                    or any(row.get(k, keys[k]) != keys[k] for k in ("condition", "taskId"))
                    or type(row.get("seq")) is not int
                    or not 0 <= row["seq"] <= _SAFE_INT
                    or row["seq"] in seen
                ):
                    raise ValueError
                stamp = _stamp(row)
                if not meta["created_unix_ms"] <= stamp <= meta["ended_unix_ms"]:
                    raise ValueError
                gaps += row["seq"] != expected
                expected = row["seq"] + 1
                row["ts"] = _iso(stamp)
                seen.add(row["seq"])
                valid.append(row)
            except (TypeError, ValueError, KeyError, AttributeError, OSError, OverflowError):
                skipped += 1
    if skipped:
        notes.append(f"{keys['sessionId']} skipped {skipped} invalid, duplicate or unassigned rows from {path.name}")
    if gaps:
        notes.append(_gaps(keys["sessionId"], path.name, gaps))
    return valid


def _fits(value) -> bool:
    """A number, what was chosen or written, or everything that was chosen."""
    if isinstance(value, list):
        return bool(value) and all(isinstance(one, str) for one in value)
    return isinstance(value, str) or _number(value) is not None


def answers(session: Path, keys: dict, notes: list) -> list:
    """What the participant answered in StudyGaze's questionnaires, as StudyCode records it. Those asked before and
    after the recording have times outside the session's."""
    path = session / "questionnaires.jsonl"
    if path.is_symlink() or not path.is_file():
        return []
    kept, skipped = [], 0
    for line in path.read_bytes().splitlines():
        try:
            row = json.loads(line)
            payload = row["payload"]
            responses = payload.get("responses")
            if (
                row["v"] != 6
                or row["source"] != QUESTIONNAIRES
                or row["type"] not in ("pre_task_covariate", "survey_response", "survey_skipped")
                or any(row[k] != keys[k] for k in ("sessionId", "participantId"))
                or row["seq"] != len(kept) + skipped
                or not all(isinstance(payload[k], str) for k in ANSWERED)
                or (row["type"] == "survey_skipped") != (responses is None)
                or not all(map(_fits, (responses or {}).values()))
                or not all(isinstance(name, str) for name in payload.get("order") or [])
            ):
                raise ValueError
            fields = (*ANSWERED, "language", "responses", "msToComplete", "score", "scores", "checksMissed", "order")
            kept.append({**row, "ts": _iso(_stamp(row)), "payload": {k: payload[k] for k in fields if k in payload}})
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            skipped += 1
    if skipped:
        notes.append(f"{keys['sessionId']} skipped {skipped} invalid rows from questionnaires.jsonl")
    return kept


def _answer(survey: dict, responses: dict, ended_ms: float, seq: int, **more) -> dict:
    payload = {
        "instrumentId": survey["id"],
        "instrumentVersion": survey.get("version"),
        "instrumentHash": survey.get("sha256"),
        "timing": survey["timing"],
        "responses": responses,
        **more,
    }
    return dict(v=6, source=QUESTIONNAIRES, seq=seq, ts=_iso(ended_ms), type="survey_response", payload=payload)


def _looked(session: Path, survey: dict, session_id: str, notes: list) -> dict:
    """What the gaze says about each area the study planned: the percentage of the looking time that went there or, for
    a name with a question mark, whether any did. An area that isn't drawn has no answer: that is not a 0."""
    try:
        drawn = {one["row"]["area"].casefold(): one["row"] for one in areas.measure(session)}
    except areas.AreaError as exc:
        notes.append(f"{session_id}: areas not measured, {exc}")
        return {}
    found = {}
    for item in survey["items"]:
        name = item["text"].rstrip(" ?？؟")
        row = drawn.get(name.casefold())
        if not row:
            notes.append(f"{session_id}: the area “{name}” isn't drawn")
        elif row["dwell_share"] is not None:
            asked = item["scale"]["max"] == 1
            found[item["id"]] = int(row["fixations"] > 0) if asked else round(row["dwell_share"] * 100, 2)
    return found


def _rated(session: Path, plan: dict, ended_ms: float, seq: int) -> list:
    """The ratings after each picture as one answer: each question's mean over the pictures, one number for a session."""
    given, found = list(ratings(session).values()), []
    for survey in plan.get("surveys") or []:
        if survey.get("timing") == "each-picture":
            rated = {
                name: [row[key] for row in given if (key := f"{survey['id']}/{name}") in row]
                for name in questions(survey)
            }
            if means := {name: round(sum(each) / len(each), 4) for name, each in rated.items() if each}:
                found.append(_answer(survey, means, ended_ms, seq + len(found), **scored(survey, means)))
    return found


def _gaps(session_id, where, count):
    return f"{session_id} {where} has {count} sequence gap{'s' if count > 1 else ''}: events are missing there"


ON_PAGE = ("heading", "text", "list", "table", "code", "picture", "page")  # not the window around it


def _record(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    if type(value) is int:
        return value if abs(value) <= _SAFE_INT else None
    if type(value) is float:
        return value if math.isfinite(value) else None
    return None


def _metric_value(value):
    """Keep only JSON values that JavaScript and strict JSON parsers can represent safely."""
    if value is None or isinstance(value, (str, bool)):
        return value
    number = _number(value)
    if number is not None:
        return number
    if isinstance(value, dict):
        return {str(key): _metric_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_metric_value(item) for item in value]
    return None


def _quality_metrics(prefix, record):
    """Keep per-eye measurements and the original mean accuracy used by StudyLoop."""
    result = {}
    accepted = _record(record).get("accepted")
    result[prefix + "Accepted"] = accepted if type(accepted) is bool else None
    accuracy = []
    for side in ("left", "right"):
        eye = _record(_record(record).get(side))
        key = prefix + side.title()
        value = _number(eye.get("accuracy_deg"))
        if value is not None:
            accuracy.append(value)
        result[key + "AccuracyDeg"] = value
        result[key + "PrecisionRmsS2SDeg"] = _number(precision(_record(record), side)[0])  # None: Titta's own figure
        result[key + "LossPct"] = _number(eye.get("data_loss_pct"))
    result[prefix + "AccuracyDeg"] = (
        _number(round(sum(value / len(accuracy) for value in accuracy), 3)) if accuracy else None
    )
    return result


def _check_metrics(session: Path) -> dict:
    """How often accuracy was checked during recording, and the largest accuracy (mean of the eyes) a check found."""
    done = checks(session)
    means = []
    for check in done:
        values = [_number(_record(check.get(side)).get("accuracy_deg")) for side in ("left", "right")]
        values = [value for value in values if value is not None]
        if values:
            means.append(sum(values) / len(values))
    return {"accuracyChecks": len(done), "accuracyCheckMaxDeg": round(max(means), 3) if means else None}


def _absence_metrics(session: Path) -> dict:
    """Each minute or more without eyes: how many, how long in all, how many an accuracy check followed, and the data
    loss leaving them out. All null when the recorder predates logging them (no ``away`` in its status)."""
    keys = ("absences", "absenceMinutes", "absencesFollowedByCheck", "gazeLossAtDeskPct")
    if "away" not in (_json(session / "gaze" / "status.json") or {}):
        return dict.fromkeys(keys)
    rows = absences(session / "gaze")
    spans = [
        (r["from_system_us"], r["to_system_us"])
        for r in absences(session / "gaze", until_stop=True)
        if isinstance(r.get("from_system_us"), int) and isinstance(r.get("to_system_us"), int)
    ]
    h5 = session / "gaze" / "gaze.h5"
    try:
        at_desk = loss_outside(h5, spans) if spans and h5.is_file() and not h5.is_symlink() else None
    except (OSError, ValueError):
        at_desk = None
    return dict(
        zip(
            keys,
            (
                len(rows),
                round(sum(r["to_unix_ms"] - r["from_unix_ms"] for r in rows) / 60000, 2),
                checked_after(rows, checks(session)),
                at_desk["missing_pct"] if at_desk else None,
            ),
            strict=True,
        )
    )


def _fixation_metrics(session: Path, session_id: str, notes: list) -> dict:
    """What ``studytrace fixations`` found (``derived/fixations.json``); all null when it has not run.

    The share fixating is of the time from the first to the last tracker sample. The precision during the task is the
    median of the fixations' RMS sample-to-sample deviation, as I2MC computes it from the mean of the eyes found: not
    comparable with one eye's precision at validation. The code-line share is of the
    fixations CodeGRITS placed while IntelliJ was in front (on a code line or elsewhere in IntelliJ); fixations it had
    no gaze for are left out. The seconds per IntelliJ area and per app looked at, and the switches between them
    (``"a > b"``: how often, Sharafi et al., 2015), are kept as objects keyed by name. Of the inline suggestions visible
    for 250 ms or more (Alakmeh et al., 2026), the share looked at leaves out those it cannot tell, and their outcomes
    and median dwell are of those looked at. The seconds per part of an AI chat in Chrome (an answer, its code, a
    prompt, the composer, the rest of the page) are kept by name too, with the median time on each answer looked at.
    Both
    of ``studytrace fixations``'s files must be there: a report without its fixations is not counted."""
    csv_path = session / "derived" / "fixations.csv"
    report = _json(session / "derived" / "fixations.json") if csv_path.is_file() and not csv_path.is_symlink() else None
    rerun = f"run `studytrace fixations {session.parent.name} {session.name}` and export again"
    if not report and (session / "gaze" / "gaze.h5").is_file():
        notes.append(f"{session_id} has no fixations: {rerun} to include them")
    report = report or {}
    if report and (reason := out_of_date(session)):
        notes.append(f"{session_id}: {reason}, so their code lines are missing or misplaced: {rerun}")
    if report.get("warnings"):
        notes.append(f"{session_id}: derived/fixations.json has warnings, read them before using the fixation metrics")
    code = _record(_record(report.get("code")).get("fixations"))
    on, off = _number(code.get("on_code")), _number(code.get("off_code"))
    if off is not None:  # a line under a tool window, popup or suggestion is not one looked at
        off += _number(code.get("line_covered")) or 0
    share = _number(report.get("share_of_time_fixating"))

    def counted(value) -> dict | None:
        return {str(k): v for k, v in _record(value).items() if _number(v) is not None} or None

    areas, apps = _record(report.get("ide_areas")), _record(report.get("apps"))
    shown, chat = _record(report.get("suggestions")), _record(report.get("chat_areas"))
    page = _record(report.get("page_parts"))
    parts, in_view, read = (_number(page.get(key)) for key in ("parts", "shown", "looked_at"))
    on_page = {kind: spent for kind, spent in (counted(page.get("seconds")) or {}).items() if kind in ON_PAGE}
    looked, unlooked = _number(shown.get("looked_at")), _number(shown.get("not_looked_at"))

    return dict(
        fixations=_number(report.get("fixations")),
        fixationMedianMs=_number(report.get("median_duration_ms")),
        fixationTimePct=None if share is None else round(share * 100, 1),
        taskPrecisionRmsS2SDeg=_number(report.get("median_rms_deg")),
        codeLineFixationPct=round(100 * on / (on + off), 1)
        if on is not None and off is not None and on + off
        else None,
        ideAreaSeconds=counted(areas.get("seconds")),
        ideAreaSwitches=counted(areas.get("switches")),
        appFixationSeconds=counted(apps.get("seconds")),
        appSwitches=counted(apps.get("switches")),
        suggestionsShown=_number(shown.get("shown")),
        suggestionsLookedAtPct=round(100 * looked / (looked + unlooked), 1)
        if looked is not None and unlooked is not None and looked + unlooked
        else None,
        suggestionOutcomes=counted(shown.get("outcomes_looked_at")),
        suggestionPlugins=counted(shown.get("plugins")),
        suggestionDwellMedianMs=_number(shown.get("median_dwell_ms")),
        chatAreaSeconds=counted(chat.get("seconds")),
        chatAnswerDwellMedianMs=_number(chat.get("median_answer_dwell_ms")),
        pageMinutes=round(sum(on_page.values()) / 60, 2) if parts else None,
        pagePartSeconds=on_page or None,
        pagePartsShownPct=round(100 * in_view / parts, 1) if parts and in_view is not None else None,
        pagePartsLookedAtPct=round(100 * read / parts, 1) if parts and read is not None else None,
    )


def session_rows(session: Path, pilot: bool = False) -> tuple[list, list]:
    """(rows, notes) for one finished session; an unfinished session gives no rows and says why."""
    meta = _json(session / "metadata.json")
    study = _json(session / "studygaze-study.json") or {}
    participant, name = session.parent.name, session.name
    if reason := exclusion_reason(session, meta, study):
        return [], [f"{participant}/{name}: {reason}, left out"]
    keys = dict(
        sessionId=f"{participant}-{name}",
        participantId=participant,
        condition=str(study.get("condition") or ""),
        taskId=str(study.get("taskId") or ""),
    )
    # Rows are checked against the folder's IDs and exported with StudyLoop's spelling (P07, not P007).
    out = {**keys, "participantId": studyloop_participant(participant)}
    out["sessionId"] = f"{out['participantId']}-{name}"
    calibration = _json(session / "calibration.json")
    device = _json(session / "gaze/recording_meta.json")
    marks = {"synthetic": True} if marked_simulated(meta, calibration, device) else {}
    if pilot or study.get("role") == "pilot":
        marks["pilot"] = True
    notes = []
    found = {AGENTS: _events(session / "agent" / "transcripts.jsonl", keys, meta, notes)}
    for folder, manifest in readable(session):
        kept, left, gaps, reason = [], 0, 0, None
        for event, problem in recorder_events(
            session, folder, manifest, meta["created_unix_ms"], meta["ended_unix_ms"]
        ):
            gaps += event is not None and problem is not None  # a kept row after a sequence gap
            if event is None or any(event.get(k, keys[k]) != keys[k] for k in ("condition", "taskId")):
                left += 1
                reason = reason or (problem if event is None else None)  # say why, e.g. a source of another folder
                continue
            if not 0 <= event["seq"] <= _SAFE_INT:
                left += 1
                reason = reason or "sequence number exceeds the exact JSON integer range"
                continue
            stamp, payload = event.pop("unix_ms"), plain(event.pop("payload"), manifest["content"])
            kept.append({**event, "ts": _iso(stamp), "payload": payload})
        found[folder.name] = kept
        if left:
            first = f", first: {reason}" if reason else ""
            notes.append(f"{keys['sessionId']} skipped {left} invalid or unassigned rows from {folder.name}{first}")
        if gaps:
            notes.append(_gaps(keys["sessionId"], folder.name, gaps))
    plan = _record(study.get("plan"))
    given = answers(session, keys, notes)
    given += _rated(session, plan, meta["ended_unix_ms"], len(given))
    # Areas can be drawn after everyone was recorded, so they go by the plan the study has now.
    now = _record((_json(session.parent.parent / "study.json") or {}).get("plan")) or plan
    for survey in now.get("surveys") or []:
        if survey.get("answeredBy") == "gaze":
            looked = _looked(session, survey, keys["sessionId"], notes)
            given.append(_answer(survey, looked, meta["ended_unix_ms"], len(given)))
    found[QUESTIONNAIRES] = given
    events = sorted(
        (row for rows in found.values() for row in rows), key=lambda r: (r["ts"], r["source"], r.get("seq", 0))
    )
    rows = []
    for row in events:
        payload = row["payload"]
        if row["source"] == AGENTS:
            payload = {
                k: v for k, v in payload.items() if k in FIELDS and (type(v) in (str, bool) or _number(v) is not None)
            }
        rows.append(
            dict(
                schemaVersion=int(row["v"]),  # the schema allows 6.0 for 6; StudyLoop stores and checks integers
                source=row["source"],
                ts=row["ts"],
                type=row["type"],
                **out,
                seq=int(row["seq"]),
                flags=[],
                payload=_metric_value({**payload, **marks}),
            )
        )

    gaze = _json(session / "gaze/summary.json") or _record(meta.get("gaze_summary"))
    capture = _record(meta.get("capture"))
    tracker = _record(meta.get("device")) or _record(_record(device).get("device"))
    quality = _record(_record(meta.get("config")).get("quality"))
    heartbeat = _number(quality.get("foreground_heartbeat_s"))
    if heartbeat is None or heartbeat <= 0:
        heartbeat = 10
    alignment = _json(session / "derived/alignment_report.json") or {}
    window_offsets = alignment.get("window_offsets_ms")
    if not isinstance(window_offsets, list):
        window_offsets = []
    if plan.get("local"):  # set up in StudyGaze: StudyLoop holds no protocol with this fingerprint
        plan = {}
    digest = plan.get("sha256")
    access = _record(plan.get("aiAccess"))
    rule = _record(_record(access.get("conditions")).get(keys["condition"]))
    agent = _record(_record(plan.get("agents")).get(keys["condition"]))
    verification = rule.get("verification")
    checks = verification if isinstance(verification, list) and all(isinstance(v, str) for v in verification) else []
    if "agent-hooks" in checks and not found[AGENTS]:  # StudyLoop's name for looking at the coding agents' logs
        notes.append(f"{keys['sessionId']}: the coding agents' logs were to be checked, none was recorded")
    samples = _number(gaze.get("n_samples"))
    loss = _number(gaze.get("missing_pct")) if samples != 0 else None
    rate = _number(gaze.get("effective_rate_hz")) if samples is None or samples > 1 else None
    foreground = session / "foreground.jsonl"
    off = None  # sessions recorded before the display was logged say nothing about it
    try:
        if (
            not foreground.is_symlink()
            and foreground.is_file()
            and '"on_participant_display"' in foreground.read_text(errors="replace")
        ):
            off = off_display_seconds(foreground, meta["ended_unix_ms"], heartbeat * 1500)
    except (OSError, ValueError, KeyError, TypeError):
        off = None
    browser = _json(session / "browser" / "session.json") or {}
    h5 = session / "gaze" / "gaze.h5"
    try:  # the tracker's median distance from the eyes to the screen
        measured = (viewing_distance(h5) if h5.is_file() and not h5.is_symlink() else None) or {}
    except (OSError, ValueError, KeyError):
        measured = {}
    window = meta["created_unix_ms"], meta["ended_unix_ms"]
    with_ai = ai_minutes(session, meta, *window)
    if not with_ai and browser.get("prompts"):
        with_ai = None  # a chat whose place on the screen was not reported was there, for a time nobody knows
    source = capture.get("gaze") or _record(study.get("requested")).get("gaze")
    eyes = source != "none"  # what holds for the gaze says nothing about a session without any
    metrics = dict(
        durationMinutes=round((meta["ended_unix_ms"] - meta["created_unix_ms"]) / 60000, 3),
        gazeSource=source,
        place=study.get("place"),
        language=study.get("language"),
        plannedAiAllowed=rule.get("aiAllowed") if type(rule.get("aiAllowed")) is bool else None,
        plannedVerification=", ".join(checks) or None,
        plannedDeviationStrategy=access.get("deviationStrategy"),
        plannedChannel=agent.get("channel"),
        plannedReasoning=agent.get("reasoning"),
        plannedModel=agent.get("model"),
        device=tracker.get("model"),
        nominalRateHz=_number(tracker.get("frequency_hz")),
        viewingDistanceCm=_number(meta.get("viewing_distance_cm")),
        measuredViewingDistanceCm=round(measured["median_mm"] / 10, 1) if measured else None,
        gazeLossPct=None if loss is None else round(loss, 2),
        gazeRateHz=None if rate is None else round(rate, 2),
        gazeSamples=samples,
        gazeInvalidSamples=_number(gaze.get("n_missing")),
        gazeEstimatedDroppedSamples=_number(gaze.get("n_dropped_est")),
        gazeUnsavedSamples=_number(gaze.get("n_unsaved")),
        gazeMaxGapMs=_number(gaze.get("max_gap_ms")),
        gazeStatus=gaze.get("status"),
        maxDataLossPct=_number(quality.get("max_data_loss_pct")) if eyes else None,
        maxAccuracyDeg=_number(quality.get("max_accuracy_deg")) if eyes else None,
        codegritsWindowOffsetsMs=[o for o in window_offsets if _number(o) is not None] or None,
        codegritsOffsetMs=_number(alignment.get("offset_ms")),
        checkpointSeconds=_number(capture.get("segment_seconds")),
        studytraceVersion=_record(meta.get("software_versions")).get("studytrace"),
        protocolVersion=_number(plan.get("protocolVersion")),
        protocolSha256=digest if isinstance(digest, str) and re.fullmatch(r"[a-fA-F0-9]{64}", digest) else None,
        recovered=bool(meta.get("recovered") or meta.get("metadata_rebuilt")),
        **_quality_metrics("calibration", calibration),
        **_quality_metrics("validation", _json(session / "validation_post.json")),
        **(_check_metrics(session) if eyes else {}),
        **_absence_metrics(session),
        **_fixation_metrics(session, keys["sessionId"], notes),
        offDisplayMinutes=_number(None if off is None else round(off / 60, 2)),
        videoQuality=capture.get("video"),
        agentRows=len(found[AGENTS]),
        browserEvents=_number(browser.get("events")),
        browserPrompts=_number(browser.get("prompts")),
        browserResponses=_number(browser.get("responses")),
        aiPrompts=prompts_sent(ai_use(session, *window)),
        aiMinutes=with_ai,
        **marks,
        # The researcher's reason in StudyGaze, which becomes the decision in StudyLoop.
        **({"excluded": study["excluded"]} if study.get("excluded") else {}),
    )
    rows.append(
        dict(
            schemaVersion=6,
            source="metrics",
            ts=_iso(meta["ended_unix_ms"]),
            type="session",
            **out,
            seq=None,  # metrics are not a recorder stream; StudyLoop uses a null sequence for them
            flags=[],
            payload=_metric_value(metrics),
        )
    )
    return rows, notes


def export(root: Path, study_id: str | None = None, pilots=(), *, only=None) -> tuple[dict, list]:
    """The dataset document for every finished session under ``root`` (of one study when ``study_id`` is given)."""
    rows, notes, studies, exported, people = [], [], set(), set(), set()
    pilots = pilot_participants(pilots)
    if only and (len(only) != 2 or not all(_SESSION.fullmatch(part) for part in only)):
        raise ValueError("Invalid participant or session ID")
    folders = [Path(root) / participant_folder(root, only[0]) / only[1]] if only else sorted(Path(root).glob("*/*"))
    for session in folders:
        if not session.is_dir():
            continue
        if session.is_symlink() or session.parent.is_symlink():
            continue
        if not re.fullmatch(r"P[0-9]{2,}", session.parent.name) or not re.fullmatch(r"S[0-9]{2,}", session.name):
            continue
        study = _json(session / "studygaze-study.json") or {}
        if study_id and study.get("studyId") != study_id:
            continue
        people.add(studyloop_participant(session.parent.name))
        found, why = session_rows(session, pilot=studyloop_participant(session.parent.name) in pilots)
        if found and found[0]["sessionId"] in exported:
            notes.append(
                f"{session.parent.name}/{session.name}: another folder is also {found[0]['sessionId']}, left out"
            )
            continue
        exported.update(row["sessionId"] for row in found)
        rows.extend(found)
        notes.extend(why)
        if found and isinstance(study.get("studyId"), str):
            studies.add(study["studyId"])
    if not study_id and len(studies) > 1:
        notes.append(f"sessions from {len(studies)} studies were exported together: pass --study to export one")
    if not only:
        notes += [f"pilot {pilot} has no sessions here: check the ID" for pilot in sorted(pilots - people)]
    document_study = study_id or (next(iter(studies)) if len(studies) == 1 else "")
    if not isinstance(document_study, str):
        document_study = ""
    return {"studyId": document_study, "rows": rows}, notes


def _grouped(notes: list, sessions: set) -> list:
    """The notes, with the sessions that one is about together in one line."""
    groups: dict[str, list] = {}
    for note in notes:
        name, _, text = note.partition(": ")
        about = name in sessions
        groups.setdefault(text if about else note, []).extend([name] if about else [])
    return [
        f"{'every session' if len(names) == len(sessions) > 1 else ', '.join(names)}: {text}" if names else text
        for text, names in groups.items()
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, required=True, help="the dataset file to write (JSON)")
    parser.add_argument("--study", help="export only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID (repeatable)")
    parser.add_argument("--session", nargs=2, metavar=("PARTICIPANT", "SESSION"), help="export only this session")
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error("Choose an existing recordings folder")
    if args.out.exists():
        parser.error(f"{args.out} exists; choose a new file")
    if args.session and not all(_SESSION.fullmatch(part) for part in args.session):
        parser.error("Invalid participant or session ID")
    try:
        document, notes = export(args.root, args.study, set(args.pilot), only=args.session)
    except ValueError as error:
        parser.error(str(error))
    if not document["rows"]:
        parser.error(notes[0] if notes else "No finished session" + (" of this study" if args.study else ""))
    try:
        write_json(args.out, document)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    sessions = {r["sessionId"] for r in document["rows"]}
    print(f"{len(sessions)} session{'s' if len(sessions) != 1 else ''} saved to {args.out}")
    for note in _grouped(notes, sessions):
        print(f"note: {note}")


if __name__ == "__main__":
    main()
