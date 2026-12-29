"""Session folder layout. Pseudonymous IDs only; existing sessions are never overwritten."""

import re
from pathlib import Path

# ASCII digits only: \d also matches Arabic-Indic and fullwidth digits, which the export cannot read back.
_PARTICIPANT = re.compile(r"^P[0-9]{2,}$")
_SESSION = re.compile(r"^S[0-9]{2,}$")
SUBDIRS = ("gaze", "derived", "codegrits_raw")
VIDEO_NAMES = (
    "screen.mov",
    "screen.mp4",
    "screen.m4v",
    "screen.mkv",
)  # what the researcher saves the screen recording as
_CALIBRATION_RAW = Path("calibration_raw")  # Titta's validation images, written during calibration
_LOGS = Path("logs")  # stdout/stderr of the recorder processes (a failed start leaves these behind)


class SessionExistsError(FileExistsError):
    """The session folder already exists (and holds data we must not touch)."""


def validate_ids(participant: str, session: str) -> None:
    if not _PARTICIPANT.fullmatch(participant):
        raise ValueError(f"participant id must look like 'P01' (P and at least 2 digits), got {participant!r}")
    if not _SESSION.fullmatch(session):
        raise ValueError(f"session id must look like 'S01' (S and at least 2 digits), got {session!r}")


def studyloop_participant(participant: str) -> str:
    """StudyLoop's spelling of a participant ID. P07 and P007 are the same participant, written P07."""
    return "P" + participant[1:].lstrip("0").rjust(2, "0") if _PARTICIPANT.fullmatch(participant) else participant


def pilot_participants(pilots) -> set[str]:
    """The pilot IDs a researcher named, in StudyLoop's spelling. A mistyped one is an error, never a silent miss that
    would leave a pilot's data in the confirmatory dataset."""
    for pilot in pilots:
        if not _PARTICIPANT.fullmatch(pilot):
            raise ValueError(f"pilot {pilot!r} is not a participant ID like P01")
    return {studyloop_participant(pilot) for pilot in pilots}


def participant_folder(root: Path, participant: str) -> str:
    """The folder that holds this participant: the ID as given, or its other spelling when only that exists."""
    return _other_spelling(Path(root), participant) or participant


def _other_spelling(root: Path, participant: str) -> str | None:
    """The folder that already holds this participant under another spelling (P07 when P007 is asked for)."""
    if (root / participant).exists() or not root.is_dir():
        return None
    same = studyloop_participant(participant)
    return next(
        (
            folder.name
            for folder in sorted(root.iterdir())
            if folder.is_dir() and _PARTICIPANT.fullmatch(folder.name) and studyloop_participant(folder.name) == same
        ),
        None,
    )


def _is_calibration_file(rel: Path) -> bool:
    """Files the calibration step may leave in a session folder before the session starts."""
    if _CALIBRATION_RAW in rel.parents or _LOGS in rel.parents:
        return True
    if rel == Path("questionnaires.jsonl"):  # answered in StudyGaze before the calibration
        return True
    if len(rel.parts) != 1 or rel.suffix != ".json":
        return False
    return rel.name == "studygaze-study.json" or rel.name.startswith(("calibration", "validation"))


_CALIBRATION_DIRS = frozenset({_CALIBRATION_RAW.name, _LOGS.name} | set(SUBDIRS))


def _only_calibration_inside(session_dir: Path) -> bool:
    for p in session_dir.rglob("*"):
        rel = p.relative_to(session_dir)
        if p.is_dir():
            # Only the known calibration subdirectories and standard session subdirectories are
            # permitted at the top level; any other directory (even empty) means the session folder
            # has been used for something else.
            if len(rel.parts) == 1 and rel.name not in _CALIBRATION_DIRS:
                return False
        elif not _is_calibration_file(rel):
            return False
    return True


def create_session_dir(root: Path, participant: str, session: str, allow_calibration_only: bool = False) -> Path:
    """Create ``root/P01/S01`` with its standard subfolders.

    Refuses an existing folder, and a participant already recorded under another spelling (P007 when P07 exists).
    With ``allow_calibration_only`` a folder that holds at most calibration/validation result files (written before
    the session starts) is reused.
    """
    validate_ids(participant, session)
    if other := _other_spelling(Path(root), participant):
        raise ValueError(f"this participant's sessions are in {other}; use {other}")
    session_dir = Path(root) / participant / session
    if session_dir.exists():
        if not (allow_calibration_only and _only_calibration_inside(session_dir)):
            raise SessionExistsError(f"{session_dir} already exists; refusing to overwrite")
    else:
        session_dir.mkdir(parents=True)
    for sub in SUBDIRS:
        (session_dir / sub).mkdir(exist_ok=True)
    return session_dir
