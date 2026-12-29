"""
The post-run data bundle: a study's collected data as plain, tidy files a
researcher can open in a spreadsheet or pandas without the platform.

Pure functions over already study-scoped rows (see ``app._joined_rows``), so the
route owns scoping and auth and this module owns only the shape of the zip.
The zip is deterministic: fixed member timestamps and permissions, sorted
members, so two exports of the same data are byte-identical.
"""

import csv
import hashlib
import io
import json
import re
import zipfile

import yaml
from analysis.outcomes import answer_columns, session_values
from protocol.conduct import protocol_files, table
from protocol.design_card import ENTERED, TIMING, design_card, design_card_markdown
from protocol.versioning import RECOMPUTE_HASH, content_hash

FORMAT_VERSION = 1
EVENTS = "events/all.json"

JOIN_COLUMNS = [
    "participantId",
    "condition",
    "sessionId",
    "taskId",
    "ts",
    "schemaVersion",
    "source",
    "seq",
    "flags",
    "pilot",
    "inclusionDecision",
]
SESSION_COLUMNS = [
    "sessionId",
    "participantId",
    "order",
    "condition",
    "taskId",
    "task",
    "startedAt",
    "finished",
    "recorded",
    "pilot",
    "inclusionDecision",
    "decisionReason",
    "protocolHash",
    "alongside",
    "aiUse",
    "models",
]
_EPOCH = (1980, 1, 1, 0, 0, 0)

README = (
    """# Data bundle

Everything here is plain text (UTF-8) a spreadsheet, pandas or R can open.

## Files

- `events/<type>.csv`: one table per event type (RFC 4180 CSV, `\\n` line
  endings, header row first). Join keys come first (participantId, condition,
  sessionId, taskId, ts, schemaVersion, source, seq, flags); payload fields
  follow, nested objects flattened to `a.b` columns, lists and flags as JSON
  text. An empty cell means the value was absent or null.
- `events/all.json`: the full joined timeline, every leg on one clock.
- `notebook.ipynb`: the planned analysis as a Jupyter notebook, ready to run from this
  folder. It needs StudyLoop's Python packages: `pip install studyloop`.
- `sessions.csv`: one row per session, also of those left out of the analysis:
  `pilot`, `inclusionDecision` and `decisionReason` say which and why. `order` is
  which of the participant's sessions it was; one left out had its turn too.
  `finished` says whether its end was recorded, and `protocolHash` is the version of
  the protocol its link was created with. `alongside` names the StudyCode session a
  StudyGaze session recorded the same work as. `aiUse` says whether a prompt, an
  agent's message or tool use, or an accepted suggestion was recorded; it is
  empty where nothing would have seen one. `models` names the AI models. After these
  come the values a session has one of: the time to its first passing test, whether
  its last test run passed, StudyGaze's measurements, and each questionnaire's scores
  and answers, such as `raw_nasa_tlx_score`; one that was asked once stands with all
  of the participant's sessions. An empty cell is something that was not measured.
  What happened many times in a session is in the event tables, joined on
  `sessionId`.
- `protocol.yaml`: the protocol applied when this bundle was made. It can differ
  from the one a session ran under.
- `protocols/`: each protocol version sessions ran under, named by its SHA-256.
- `data-dictionary.md`: what each table and column holds.
- `files/`: artifacts uploaded for this study, if any.
- `design-card.md`: the design for a reader. `design-card.json` is the full
  record, with power assumptions, survey wording, session tool versions, review
  results and decisions. No validity score.
- `manifest.json`: provenance and integrity, described below.

Participant IDs replace names, but file paths, code, conversation text and what people
wrote in a questionnaire may still identify someone. So may a few answers together,
such as age, job and place. Review the data before you share it.

## Conventions

- Timestamps (`ts`) are ISO 8601 in UTC.
- `schemaVersion` is the event schema each row was written under.
- A protocol has two checksums. `protocolHash`, which is `sha256` in `manifest.json`,
  is of what it says. `protocolSha256`, which StudyGaze saves with a session, is of
  the study file it was given.
- Simulated sessions exist only in the example study, never beside real ones;
  `manifest.json` says so (`includesSynthetic`).

## manifest.json

- `formatVersion`: version of this bundle layout.
- `studyId`, `protocol`: the study and the protocol's id, version, title and
  sha256, the same value the design card and `sessions.csv` use.
- `includesSynthetic`, `encoding`, `timestampFormat`.
- `schemaVersions`: event schema versions present in the data.
- `participants`: each participant's condition(s).
- `rows`, `tables`: total and per-table row counts.
- `members`: sha256 of every other file in the bundle.

The bundle is deterministic: re-exporting unchanged data gives identical bytes,
so it carries no export timestamp.

## Check a protocol's SHA-256

"""
    + RECOMPUTE_HASH
)


def protocol_yaml(protocol: dict) -> bytes:
    """The bundle's protocol.yaml. StudyGaze reads it and records its SHA-256 with
    each session, so the same protocol must always give the same bytes."""
    return yaml.safe_dump(protocol, sort_keys=False, default_flow_style=False).encode()


def is_synthetic(row: dict) -> bool:
    return bool((row.get("payload") or {}).get("synthetic"))


def flatten(value: object, prefix: str = "") -> dict[str, object]:
    """Flatten nested dicts to dotted keys; lists and scalars stay as values."""
    if not isinstance(value, dict):
        return {prefix or "value": value}
    out: dict[str, object] = {}
    for key, inner in value.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(inner, dict) and inner:
            out.update(flatten(inner, path))
        else:
            out[path] = inner
    return out


def _cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return value


def _table_csv(rows: list[dict]) -> str:
    flat = [flatten(r["payload"] or {}) for r in rows]
    payload_cols = sorted({k for f in flat for k in f} - set(JOIN_COLUMNS))
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(JOIN_COLUMNS + payload_cols)
    for r, f in zip(rows, flat, strict=True):
        writer.writerow(
            [_cell(r.get(c)) for c in JOIN_COLUMNS]
            + [_cell(f.get(c)) for c in payload_cols]
        )
    return buf.getvalue()


def _sessions_csv(conduct: dict, rows: list[dict], protocol: dict | None) -> str:
    ran = {v["protocolHash"]: v["protocol"] for v in conduct["versions"]}
    values = session_values(rows, [p for p in (protocol, *ran.values()) if p])

    def task(session: dict) -> str | None:
        version = ran.get(session["protocolHash"]) or protocol or {}
        titles = {t["id"]: t.get("title") for t in version.get("tasks") or []}
        return titles.get(session["taskId"])

    table = [
        {
            **{column: session.get(column) for column in SESSION_COLUMNS},
            "task": task(session),
            **values.get(session["sessionId"], {}),
        }
        for session in conduct["sessions"]
    ]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    columns = list(dict.fromkeys(column for row in table for column in row))
    writer.writerow(columns)
    writer.writerows([_cell(row.get(column)) for column in columns] for row in table)
    return buf.getvalue()


def _answers_md(protocol: dict | None) -> str:
    """What each questionnaire's columns in sessions.csv hold."""
    lines = []
    for survey in ((protocol or {}).get("instruments") or {}).get("surveys") or []:
        rows = [
            [f"`{column}`", what, how]
            for column, _, what, how in answer_columns(survey, {})
        ]
        lines += [f"## {survey['title']}, in sessions.csv", ""]
        by = survey.get("answeredBy")
        when = ENTERED[by] if by else f"asked {TIMING[survey['timing']]}"
        lines += [f"{when[0].upper()}{when[1:]}.", ""]
        lines += table(["Column", "Question", "Answers"], rows)
    return "\n".join(["", *lines])


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "unnamed"


def _protocol_meta(protocol: dict | None) -> dict | None:
    if protocol is None:
        return None
    study = protocol.get("study") or {}
    return {
        "id": study.get("id"),
        "title": study.get("title"),
        "version": protocol.get("protocolVersion"),
        "sha256": content_hash(protocol),
    }


def _assignments(rows: list[dict]) -> dict[str, list[str]]:
    seen: dict[str, set[str]] = {}
    for r in rows:
        if r.get("participantId") and r.get("condition"):
            seen.setdefault(r["participantId"], set()).add(r["condition"])
    return {p: sorted(c) for p, c in sorted(seen.items())}


def build_bundle(
    study_id: str,
    rows: list[dict],
    dictionary_md: str,
    files: list[tuple[str, bytes]],
    *,
    protocol: dict | None = None,
    design_card_record: dict | None = None,
    conduct: dict | None = None,
    notebook: dict | None = None,
) -> bytes:
    """Zip the tidy tables, timeline, protocol, dictionary and uploaded files."""
    by_type: dict[str, list[dict]] = {}
    for r in rows:
        by_type.setdefault(r["type"], []).append(r)

    members: dict[str, bytes] = {
        "README.md": README.encode(),
        "data-dictionary.md": dictionary_md.encode(),
        EVENTS: json.dumps(
            {"studyId": study_id, "rows": rows}, indent=1, sort_keys=True
        ).encode(),
    }
    if notebook:
        members["notebook.ipynb"] = json.dumps(notebook, indent=1).encode()
    if protocol is not None:
        members["protocol.yaml"] = protocol_yaml(protocol)
    members.update(protocol_files(conduct))
    if conduct and conduct["sessions"]:
        members["sessions.csv"] = _sessions_csv(conduct, rows, protocol).encode()
        members["data-dictionary.md"] += _answers_md(protocol).encode()
    card = design_card_record or (
        design_card(protocol, rows=rows, conduct=conduct) if protocol else None
    )
    if card:
        members["design-card.json"] = json.dumps(
            card, indent=2, sort_keys=True
        ).encode()
        members["design-card.md"] = design_card_markdown(card).encode()
    used: set[str] = set()
    for type_, group in sorted(by_type.items()):
        stem = _safe(type_)
        while stem in used:  # two types that sanitise alike must not overwrite
            stem += "_"
        used.add(stem)
        members[f"events/{stem}.csv"] = _table_csv(group).encode()
    for name, data in files:
        members[f"files/{_safe(name)}"] = data

    manifest = {
        "formatVersion": FORMAT_VERSION,
        "studyId": study_id,
        "protocol": _protocol_meta(protocol),
        "includesSynthetic": any(is_synthetic(r) for r in rows),
        "encoding": "utf-8",
        "timestampFormat": "ISO 8601, UTC",
        "schemaVersions": sorted(
            {r["schemaVersion"] for r in rows if r.get("schemaVersion") is not None}
        ),
        "participants": _assignments(rows),
        "rows": len(rows),
        "tables": {t: len(g) for t, g in sorted(by_type.items())},
        "members": {
            name: hashlib.sha256(data).hexdigest()
            for name, data in sorted(members.items())
        },
    }
    members["manifest.json"] = json.dumps(manifest, indent=1, sort_keys=True).encode()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return buf.getvalue()
