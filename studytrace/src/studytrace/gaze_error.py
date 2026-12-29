"""How far off a session's gaze was through its time.

The error is measured at dots: after the calibration, at each accuracy check and at the validation afterwards. What
counts here is the gaze that is drawn and analysed, the mean of both eyes. Their errors partly cancel out, so it is off by
less than each eye alone. Between two measurements the error is taken to change evenly. It is an average at the dots,
not a bound: single samples can be further off.
"""

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .accuracy_check import checks, missed
from .fixations import FixationError, px_per_deg, screen_geometry


@dataclass(frozen=True)
class GazeError:
    """The error through a session as (Unix ms, degrees), and what a degree is in the video."""

    measured: tuple
    distance_cm: float  # the eyes' median distance from the screen
    px_per_deg: float

    def degrees(self, unix_ms):
        return np.interp(unix_ms, *zip(*self.measured, strict=True))

    def radius_px(self, unix_ms):
        return self.degrees(unix_ms) * self.px_per_deg


def _offsets(record: dict) -> np.ndarray:
    """The offset of both eyes together at each dot that was looked at, in degrees to the right and up."""
    together = [[at.get("offset_deg")] for at in (record.get("per_target") or {}).get("both") or []]
    if not together:  # a calibration's record has each eye's
        dots: dict = {}
        for at in record.get("targets") or []:
            dots.setdefault((at.get("x_norm"), at.get("y_norm")), []).append(at.get("offset_deg"))
        together = list(dots.values())
    seen = [[eye for eye in eyes if eye and all(isinstance(v, int | float) for v in eye)] for eyes in together]
    found = np.array([np.mean(eyes, axis=0) for eyes in seen if eyes], dtype=float).reshape(-1, 2)
    found = found[np.isfinite(found).all(axis=1)]
    return found[~missed(found.tolist())]


def _error_deg(record: dict) -> float | None:
    """The mean error over the dots, or over the eyes where the record has no dots."""
    offsets = _offsets(record)
    if len(offsets):
        return float(np.hypot(*offsets.T).mean())
    eyes = [(record.get(eye) or {}).get("accuracy_deg") for eye in ("left", "right")]
    eyes = [eye for eye in eyes if isinstance(eye, int | float) and math.isfinite(eye)]
    return sum(eyes) / len(eyes) if eyes else None


def measurements(session: Path) -> list[tuple[float, float]]:
    """Every measurement as (Unix ms, degrees), in order of time."""
    found = [((check.get("shown_unix_ms") or [None])[-1], check) for check in checks(session)]
    for name in ("calibration.json", "validation_post.json"):
        try:
            record = json.loads((session / name).read_text(encoding="utf-8"))
            found.append((record.get("timestamp_unix_ms"), record))
        except (OSError, ValueError):
            pass
    return sorted((at, error) for at, record in found if at and (error := _error_deg(record)) is not None)


def measured_error(session: Path, meta: dict, video_width: int) -> GazeError | None:
    """The error of the gaze as it is drawn, in a video this wide. None when the session has no measurement, display
    size or distance."""
    found = measurements(session)
    try:
        geometry = screen_geometry(meta, session / "gaze" / "gaze.h5")
    except FixationError:
        return None
    if not found:
        return None
    scale = px_per_deg(video_width, geometry["cm"][0], geometry["distance_cm"])
    return GazeError(tuple(found), geometry["distance_cm"], scale)
