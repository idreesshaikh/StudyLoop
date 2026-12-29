"""Shared eligibility checks for local session exports."""

from datetime import datetime, timezone


def _valid_unix_ms(value) -> bool:
    if type(value) is not int:
        return False
    try:
        seconds, milliseconds = divmod(value, 1000)
        datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=milliseconds * 1000)
    except (OverflowError, OSError, ValueError, TypeError):
        return False
    return True


def exclusion_reason(session, meta, study):
    if session.is_symlink() or session.parent.is_symlink():
        return "linked session folder"
    if (
        not isinstance(meta, dict)
        or not meta
        or (session / "session.json").exists()
        or meta.get("startup_failed")
        or not all(_valid_unix_ms(meta.get(key)) for key in ("created_unix_ms", "ended_unix_ms"))
        or meta["ended_unix_ms"] <= meta["created_unix_ms"]
    ):
        return "not finished"
    if not isinstance(study, dict):
        return "unreadable study assignment"
    assignment = session / "studygaze-study.json"
    if assignment.is_symlink() or (assignment.exists() and not study):
        return "unreadable study assignment"
    if "role" in study and study["role"] not in ("participant", "pilot"):
        return "invalid session role"
    for record in (meta, study):
        if (
            record.get("participant", session.parent.name) != session.parent.name
            or record.get("session", session.name) != session.name
        ):
            return "conflicting session identifiers"
    return None
