"""What happened when a study ran: participant flow and protocol versions.

Plain counts over links and sessions. The middleware gathers them; the design card,
the analysis report and the preregistration draft all print them from here.
"""

from __future__ import annotations

from collections import Counter

import yaml


def study_conduct(
    conditions: list[str],
    links: list[dict],
    sessions: list[dict],
    protocols: dict[str, dict],
    *,
    protocol_hash: str | None = None,
    applied_at: str | None = None,
    synthetic_example: bool = False,
    gives_links: bool = True,
) -> dict:
    """
    Links carry ``conditions``, ``connected``, ``revoked`` and ``erased`` (everything
    recorded about the participant was deleted). Sessions carry
    ``sessionId``, ``condition``, ``startedAt``, ``finished``, ``recorded``, ``pilot``,
    ``inclusionDecision``, ``protocolHash`` (None when no link recorded it), ``aiUse``
    (what only an AI does was recorded, None where no recorder would have seen it) and
    ``models``, the AI models their recordings name. ``protocols`` holds each version's
    text by hash. ``alongside`` names the StudyCode session of the same work, so one
    that StudyGaze also recorded counts once.
    Without ``gives_links`` each is a participant StudyGaze recorded.
    """
    ran = [s for s in sessions if not s.get("alongside")]
    names = list(
        dict.fromkeys(
            [
                *conditions,
                *(c for link in links for c in link["conditions"]),
                *(s["condition"] for s in ran),
            ]
        )
    )
    used = Counter(s["protocolHash"] for s in ran)
    study = [s for s in ran if not s["pilot"]]
    first = min((s["startedAt"] for s in study if s["startedAt"]), default=None)
    return {
        "syntheticExample": synthetic_example,
        "givesLinks": gives_links,
        "sessions": sessions,
        "flow": [_flow_row(name, links, ran) for name in names],
        "counts": {
            "study": len(study),
            "pilot": len(ran) - len(study),
        },
        "protocolHash": protocol_hash,
        "appliedAt": applied_at or None,
        "firstSessionAt": first,
        "protocolChange": _change(
            protocol_hash, applied_at, first, {s["protocolHash"] for s in study}
        ),
        "versions": [
            {"protocolHash": h, "sessions": used[h], "protocol": protocols.get(h)}
            for h in dict.fromkeys(s["protocolHash"] for s in ran)
        ],
    }


def left_out_reason(session: dict) -> str | None:
    """The first reason a session is not in the analysis, or None when it is."""
    if session["pilot"]:
        return "pilot"
    if session["inclusionDecision"] == "exclude":
        return "excluded by the researcher"
    if not session["recorded"]:
        return "nothing recorded"
    return None


def _flow_row(condition: str, links: list[dict], sessions: list[dict]) -> dict:
    mine = [link for link in links if condition in link["conditions"]]
    ran = [s for s in sessions if s["condition"] == condition]
    unused = [link for link in mine if not link["connected"]]
    revoked = sum(link["revoked"] for link in unused)
    expired = sum(link.get("expired", False) and not link["revoked"] for link in unused)
    left_out = Counter(filter(None, map(left_out_reason, ran)))
    analysed = [s for s in ran if left_out_reason(s) is None]
    models = Counter(model for s in analysed for model in s.get("models", ()))
    return {
        "condition": condition,
        "linksCreated": len(mine),
        "linksConnected": len(mine) - len(unused),
        "linksNotConnected": {
            "revoked": revoked,
            "expired": expired,
            "not used": len(unused) - revoked - expired,
        },
        "participantsDeleted": sum(link.get("erased", False) for link in mine),
        "sessionsStarted": len(ran),
        "sessionsFinished": sum(s["finished"] for s in ran),
        "sessionsAnalysed": len(analysed),
        "sessionsLeftOut": dict(sorted(left_out.items())),
        "models": dict(sorted(models.items())),
        "sessionsWithAiUse": sum(bool(s.get("aiUse")) for s in analysed),
        "sessionsWatchedForAi": sum(
            s.get("aiUse", False) is not None for s in analysed
        ),
    }


def _change(
    current: str | None, applied_at: str | None, first: str | None, used: set
) -> str:
    """How the applied protocol relates to the first session that isn't a pilot."""
    if first is None:
        return "no-sessions"
    if not applied_at or not current:
        return "unknown"
    earlier = bool(used - {None, current})
    if applied_at <= first:
        return "older-links" if earlier else "applied-before"
    if earlier:
        return "changed"
    return "unknown" if None in used else "applied-again"


def protocol_files(conduct: dict | None) -> dict[str, bytes]:
    """Each protocol version that sessions ran under, as files named by its hash."""
    return {
        f"protocols/{v['protocolHash']}.yaml": yaml.safe_dump(
            v["protocol"], sort_keys=False, default_flow_style=False
        ).encode()
        for v in (conduct or {}).get("versions", [])
        if v.get("protocol")
    }


def when(ts: str | None) -> str:
    return f"{ts[:10]} {ts[11:16]} UTC" if ts else "an unrecorded time"


def count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def table(headers: list[str], rows: list[list]) -> list[str]:
    """A Markdown table; cells can hold any text a researcher wrote."""

    def line(cells: list) -> str:
        text = (" ".join(str(c).split()).replace("|", "\\|") for c in cells)
        return f"| {' | '.join(text)} |"

    return [line(headers), line(["---"] * len(headers)), *map(line, rows), ""]


EXAMPLE_NOTE = (
    "This is StudyLoop's synthetic example. Nobody took part, so nothing in it is a "
    "finding."
)


def flow_markdown(conduct: dict) -> list[str]:
    """The participant flow, one row per condition."""
    linked = conduct.get("givesLinks", True)
    if not any(r["linksCreated"] or r["sessionsStarted"] for r in conduct["flow"]):
        links = "links have been created and no " if linked else ""
        return [f"No {links}sessions recorded.", ""]

    def reasons(row: dict) -> str:
        waiting = row["linksNotConnected"] if linked else {}
        deleted = row.get("participantsDeleted", 0)
        parts = [
            *(f"{count(n, 'link')} {why}" for why, n in waiting.items() if n),
            *([f"{count(deleted, 'participant')}: data deleted"] if deleted else ()),
            *(
                f"{count(n, 'session')}: {why}"
                for why, n in row["sessionsLeftOut"].items()
            ),
        ]
        return "; ".join(parts) or "None"

    return [
        *table(
            [
                "Condition",
                *(
                    ("Links created", "Links connected")
                    if linked
                    else ("Participants",)
                ),
                "Sessions started",
                "Sessions finished",
                "Sessions in the analysis",
                "Left out, and why",
            ],
            [
                [
                    row["condition"] or "Not recorded",
                    row["linksCreated"],
                    *((row["linksConnected"],) if linked else ()),
                    row["sessionsStarted"],
                    row["sessionsFinished"],
                    row["sessionsAnalysed"],
                    reasons(row),
                ]
                for row in conduct["flow"]
            ],
        ),
        f"A {'link that covers' if linked else 'participant who works under'} several "
        "conditions counts once in each. Finished means "
        "the session's end was recorded, not that the task was solved. A test can use "
        "fewer sessions than the analysis holds.",
        "",
    ]


def concerns_ai(document: dict, conduct: dict | None = None) -> bool:
    """Whether a protocol or design card has AI rules, or a session recorded AI use."""
    return bool(
        document.get("aiAccess")
        or document.get("controlConditions")
        or any(row["sessionsWithAiUse"] for row in (conduct or {}).get("flow", []))
    )


def ai_use_markdown(conduct: dict) -> list[str]:
    """Recorded AI use in every condition, allowed or not, and the models named."""
    rows = [row for row in conduct["flow"] if row["sessionsAnalysed"]]
    if not rows:
        return ["No session is in the analysis yet.", ""]
    return [
        *table(
            ["Condition", "Sessions with recorded AI use", "Models, with sessions"],
            [
                [
                    row["condition"] or "Not recorded",
                    f"{row['sessionsWithAiUse']} of {row['sessionsWatchedForAi']}"
                    if row["sessionsWatchedForAi"]
                    else "Not recorded",
                    ", ".join(f"{m} ({n})" for m, n in row["models"].items())
                    or "None named",
                ]
                for row in rows
            ],
        ),
        "Counted over the sessions in the analysis. AI use is a prompt, an agent's "
        "message or tool use, or an accepted suggestion. A session without any may "
        "still have used AI where nothing recorded it.",
        "",
    ]


def versions_markdown(conduct: dict) -> list[str]:
    """Which protocol the sessions ran under, and whether it changed since."""
    current = conduct["protocolHash"]
    if not conduct["versions"]:
        return [f"No sessions yet. The applied protocol is `{str(current)[:8]}`.", ""]

    def under(version: dict) -> str:
        h = version["protocolHash"]
        if h is None:
            return f"{version['sessions']} with no recorded version"
        note = " (the applied protocol)" if h == current else ""
        return f"{version['sessions']} under `{h[:8]}`{note}"

    known = sum(v["protocolHash"] is not None for v in conduct["versions"])
    total = sum(v["sessions"] for v in conduct["versions"])
    lines = [
        (
            f"Sessions ran under {count(known, 'protocol version')}: "
            f"{', '.join(map(under, conduct['versions']))}."
            if known
            else f"No protocol version is recorded for {count(total, 'session')}."
        )
        + (" Pilot sessions are included." if conduct["counts"]["pilot"] else "")
    ]
    applied, first = when(conduct["appliedAt"]), when(conduct["firstSessionAt"])
    lines.append(
        {
            "no-sessions": "Only pilot sessions have been recorded so far.",
            "unknown": "StudyLoop can't tell whether the protocol changed after the "
            "first session that isn't a pilot.",
            "applied-before": f"The applied protocol dates from {applied}, before the "
            f"first session that isn't a pilot ({first}).",
            "older-links": f"**Some sessions ran under an earlier protocol.** The "
            f"applied protocol dates from {applied}, before the first session that "
            f"isn't a pilot ({first}), but a link keeps the protocol it was created "
            "with. Report what differed.",
            "applied-again": f"The applied protocol dates from {applied}, after the "
            f"first session that isn't a pilot ({first}). Its content is the same as "
            "the version those sessions ran under.",
            "changed": f"**The protocol changed after data collection started.** The "
            f"applied protocol dates from {applied}. The first session that isn't a "
            f"pilot started on {first}, and sessions ran under a different version. "
            "Report what changed and why.",
        }[conduct["protocolChange"]]
    )
    return ["\n\n".join(lines), ""]
