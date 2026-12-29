"""Calibration/validation records and quality logic.

Pure logic lives here (testable without hardware). The Titta + PsychoPy flow that produces the
numbers is added below it and verified on the real Spark. Never imports ``tobii_research``.
"""

import json
import math
import warnings
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from .config import background_rgb
from .device import DeviceInfo
from .versions import software_versions

# Normalized display-area positions, (0, 0) = top-left. These match Titta's 9-point grid
# (indices 0,1,2,5,6,7,10,11,12 of its 13-point array).
CALIBRATION_POSITIONS = tuple((x, y) for y in (0.1, 0.5, 0.9) for x in (0.1, 0.5, 0.9))
# Validation targets: none coincides with a calibration target, and together they cover all nine
# screen regions (edges and corners included) so accuracy can be reported per region.
VALIDATION_POSITIONS = (
    (0.2, 0.2),
    (0.5, 0.2),
    (0.8, 0.2),
    (0.2, 0.5),
    (0.4, 0.5),
    (0.8, 0.5),
    (0.2, 0.8),
    (0.5, 0.8),
    (0.8, 0.8),
)


# Titta 2.2.2's validation reports as RMS the RMS of the differences between successive sample-to-sample angles, and
# as SD their standard deviation (helpers_tobii.rms and sd as Tobii._compute_data_quality applies them; the same on
# Titta's master branch, read 12-24), not RMS-S2S and STD. On P44's gaze, in 300 ms windows where the eye was
# still, they came to 0.71 and about 0.45 times those. StudyTrace computes both from each target's samples instead
# and marks the record with this definition; a record without it holds Titta's figures.
PRECISION = (
    "RMS-S2S and STD of the gaze direction per validation target (Niehorster et al., 2020, Eq. 1 and 2, "
    "doi:10.3758/s13428-020-01400-9), mean over targets"
)


def precision(record: dict, eye: str) -> tuple:
    """(RMS-S2S, STD) in degrees of a calibration record's eye, or (None, None) when the record holds Titta's own
    figures, which are not these measures."""
    values = record.get(eye) if isinstance(record, dict) else None
    if not isinstance(values, dict) or (record.get("settings") or {}).get("precision") != PRECISION:
        return None, None
    return tuple(
        v if isinstance(v, int | float) and not isinstance(v, bool) else None
        for v in (values.get("precision_rms_s2s_deg"), values.get("precision_std_deg"))
    )


def _sight_lines(point: dict, eye: str) -> np.ndarray:
    """Vectors from the eye to its gaze point on the screen in millimetres, one row per sample; NaN without gaze."""
    return np.stack(
        [
            np.asarray(point[f"{eye}_gaze_point_in_user_coordinates_{axis}"], dtype=float)
            - np.asarray(point[f"{eye}_gaze_origin_in_user_coordinates_{axis}"], dtype=float)
            for axis in "xyz"
        ],
        axis=1,
    )


def _directions(point: dict, eye: str) -> np.ndarray:
    """Unit gaze directions of a target's samples, one row each; NaN where a sample has no gaze."""
    gaze = _sight_lines(point, eye)
    with np.errstate(invalid="ignore", divide="ignore"):
        return gaze / np.sqrt((gaze * gaze).sum(axis=1, keepdims=True))


def sight_distance_mm(point: dict, eye: str) -> float:
    """Median distance from the eye to where it looked on the screen during one target, in millimetres; NaN when
    the samples hold no eye positions."""
    try:
        lengths = np.sqrt((_sight_lines(point, eye) ** 2).sum(axis=1))
    except (KeyError, ValueError):
        return math.nan
    lengths = lengths[np.isfinite(lengths) & (lengths > 0)]
    return float(np.median(lengths)) if lengths.size else math.nan


def _degrees_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.degrees(np.arccos(np.clip((a * b).sum(axis=1), -1.0, 1.0)))


PUPIL_MM = (1.0, 10.0)  # diameters outside are not counted: human pupils measure about 2 to 8 mm


def pupil_mm(samples: dict) -> np.ndarray:
    """Per sample, the mean diameter in mm of the eyes whose pupil the tracker measured; NaN where neither. A pupil-
    based tracker reports gaze shifted when the pupil changes size although the eye does not move (Drewes et al.,
    2014, doi:10.1371/journal.pone.0111197), by up to 2 deg between pupils of 2 and 6 mm in reading (Culemann et al.,
    2026, doi:10.3758/s13428-025-02912-y), so a pupil much larger or smaller than at validation weakens what the
    validation says about the data. ``KeyError`` when the samples hold no pupil."""
    total, seen = 0.0, 0
    for eye in ("left", "right"):
        diameter = np.asarray(samples[f"{eye}_pupil_diameter"], dtype=float)
        with np.errstate(invalid="ignore"):
            ok = (
                np.asarray(samples[f"{eye}_pupil_valid"], dtype=bool)
                & (diameter >= PUPIL_MM[0])
                & (diameter < PUPIL_MM[1])
            )
        total = total + np.where(ok, diameter, 0.0)
        seen = seen + ok
    return np.where(seen > 0, total / np.maximum(seen, 1), np.nan)


def median_pupil_mm(samples: dict) -> float | None:
    """The median of ``pupil_mm`` in mm to two decimals, or None without a measured pupil."""
    try:
        values = pupil_mm(samples)
    except KeyError:
        return None
    values = values[np.isfinite(values)]
    return round(float(np.median(values)), 2) if values.size else None


def target_precision(point: dict, eye: str) -> tuple:
    """RMS-S2S and STD in degrees of one target's samples, with the angle between gaze directions as the distance:
    RMS-S2S over successive samples that are both valid, STD around their mean direction (Niehorster et al., 2020,
    Eq. 1 and 2). NaN when there are too few samples."""
    directions = _directions(point, eye)
    ok = np.isfinite(directions).all(axis=1)
    pairs = ok[1:] & ok[:-1]
    steps = _degrees_between(directions[1:][pairs], directions[:-1][pairs])
    rms = math.sqrt(float(np.mean(steps * steps))) if steps.size else math.nan
    kept = directions[ok]
    if len(kept) < 2:
        return rms, math.nan
    centre = kept.mean(axis=0)
    centre /= math.sqrt(float((centre * centre).sum()))
    spread = _degrees_between(kept, centre[None, :])
    return rms, math.sqrt(float(np.mean(spread * spread)))


@dataclass(frozen=True)
class EyeMetrics:
    accuracy_deg: float  # mean angular offset to the validation targets
    precision_rms_s2s_deg: float  # RMS of sample-to-sample distances
    precision_std_deg: float  # standard deviation of samples around their mean
    data_loss_pct: float


@dataclass(frozen=True)
class TargetResult:
    x_norm: float  # target position on the display area, 0..1
    y_norm: float
    offset_deg: tuple  # (dx, dy) mean gaze minus target, in degrees
    accuracy_deg: float
    eye: str = "both"


@dataclass(frozen=True)
class SystematicOffset:
    mean_dx_deg: float
    mean_dy_deg: float
    sd_deg: float  # scatter of per-target offsets around their mean

    @property
    def bias_deg(self) -> float:
        return math.hypot(self.mean_dx_deg, self.mean_dy_deg)


@dataclass
class CalibrationRecord:
    participant: str
    session: str
    timestamp_unix_ms: int
    device: DeviceInfo
    display: dict
    viewing_distance_cm: float | None
    settings: dict
    left: EyeMetrics
    right: EyeMetrics
    targets: list = field(default_factory=list)
    attempts: int = 1
    accepted: bool = False
    software_versions: dict = field(default_factory=dict)
    calibration_blob: dict | None = None
    pupil_mm: float | None = None  # median of both eyes over the kept validation's samples (see pupil_mm)


def poor_quality(left: EyeMetrics, right: EyeMetrics, max_accuracy_deg: float, max_data_loss_pct: float) -> str:
    """The line shown before asking to recalibrate. StudyGaze reads the figures from it (lib/output.ts)."""
    return (
        f"Quality is poor (accuracy L {left.accuracy_deg:.2f} / R {right.accuracy_deg:.2f} deg, limit {max_accuracy_deg:g}; "
        f"data loss L {left.data_loss_pct:.1f} / R {right.data_loss_pct:.1f} %, limit {max_data_loss_pct:g})."
    )


def needs_recalibration(left: EyeMetrics, right: EyeMetrics, max_accuracy_deg: float, max_data_loss_pct: float) -> bool:
    """True when either eye is too inaccurate, loses too much data, or has no accuracy at all."""
    for eye in (left, right):
        if math.isnan(eye.accuracy_deg) or eye.accuracy_deg > max_accuracy_deg:
            return True
        if math.isnan(eye.data_loss_pct) or eye.data_loss_pct > max_data_loss_pct:
            return True
    return False


def systematic_offset(targets: Sequence[TargetResult]) -> SystematicOffset:
    """Mean offset vector and the scatter around it. Reporting only: never applied to gaze."""
    if not targets:
        raise ValueError("need at least one validation target")
    dxs = [t.offset_deg[0] for t in targets]
    dys = [t.offset_deg[1] for t in targets]
    mean_dx = sum(dxs) / len(dxs)
    mean_dy = sum(dys) / len(dys)
    scatter = math.sqrt(sum((x - mean_dx) ** 2 + (y - mean_dy) ** 2 for x, y in zip(dxs, dys)) / len(targets))
    return SystematicOffset(mean_dx, mean_dy, scatter)


def target_offset_deg(gaze_x, gaze_y, target, display_mm, distance_mm: float) -> tuple:
    """Signed (dx, dy) offset of the median gaze point from a validation target, in degrees.

    Positive dx = gaze right of the target, positive dy = gaze above it (y grows downward on screen).
    Small, approximate conversion: display-area millimetres over the distance from the eye to the screen.
    Missing samples (NaN) are ignored; with none left the result is (nan, nan).
    """
    distance_mm = _positive_finite(distance_mm, "Distance")
    gx = np.asarray(gaze_x, dtype=float)
    gy = np.asarray(gaze_y, dtype=float)
    ok = ~(np.isnan(gx) | np.isnan(gy))
    if not ok.any():
        return (math.nan, math.nan)
    dx_mm = (float(np.median(gx[ok])) - target[0]) * display_mm[0]
    dy_mm = (target[1] - float(np.median(gy[ok]))) * display_mm[1]
    return (math.degrees(math.atan2(dx_mm, distance_mm)), math.degrees(math.atan2(dy_mm, distance_mm)))


def screen_region(x_norm: float, y_norm: float) -> str:
    col = "left" if x_norm < 1 / 3 else "right" if x_norm > 2 / 3 else ""
    row = "top" if y_norm < 1 / 3 else "bottom" if y_norm > 2 / 3 else ""
    if not row and not col:
        return "center"
    return "-".join(part for part in (row, col) if part)


def accuracy_by_region(targets: Sequence[TargetResult]) -> dict:
    """Mean accuracy (deg) per cell of a 3x3 screen grid; regions without targets are omitted."""
    buckets: dict = {}
    for t in targets:
        buckets.setdefault(screen_region(t.x_norm, t.y_norm), []).append(t.accuracy_deg)
    return {region: sum(vals) / len(vals) for region, vals in buckets.items()}


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _check_result_name(name: str) -> str:
    """Return a plain result filename, never an absolute path or a path outside the session."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or Path(name).is_absolute()
        or Path(name).name != name
    ):
        raise ValueError("Calibration result name must be a plain file name inside the session directory")
    return name


def _result_path(session_dir: Path, name: str) -> Path:
    return Path(session_dir) / _check_result_name(name)


def _positive_finite(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a positive finite number")
    return float(value)


VIEWING_DISTANCE_CM = (20.0, 200.0)  # a check on the unit, not on a tracker: 650 (mm) or 0.65 (m) fails


def _validate_distance(value, *, required: bool = False):
    """The measured eye-to-screen distance in centimetres. Visual angles depend on it, so a value typed in
    millimetres or metres would scale every accuracy and fixation threshold; it is refused instead."""
    if value is None:
        if required:
            raise ValueError("A positive viewing distance is required")
        return None
    low, high = VIEWING_DISTANCE_CM
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:  # NaN fails too
        raise ValueError(f"Viewing distance must be {low:g} to {high:g} cm, measured from eye to screen (got {value})")
    return float(value)


def write_calibration_json(session_dir: Path, record: CalibrationRecord, name: str = "calibration.json") -> Path:
    """Write the record next to the session. Refuses to overwrite an existing file."""
    path = _result_path(session_dir, name)
    data = asdict(record)
    data["regions"] = accuracy_by_region(record.targets)
    if record.targets:
        offset = systematic_offset(record.targets)
        data["systematic_offset"] = {**asdict(offset), "bias_deg": offset.bias_deg}
    else:
        data["systematic_offset"] = None
    with open(path, "x", encoding="utf-8") as f:  # "x": FileExistsError instead of overwriting
        json.dump(_json_safe(data), f, indent=2, allow_nan=False)
    return path


# ---------------------------------------------------------------------------------------------
# Titta + PsychoPy flow. Everything below needs an eye tracker and a screen; the guards at the top of
# each public function are unit-tested, the rest is verified on hardware (plan Task 5, steps 3+5).
# ---------------------------------------------------------------------------------------------


def _session_ids(session_dir: Path) -> tuple:
    from .paths import validate_ids

    session_dir = Path(session_dir)
    participant, session = session_dir.parent.name, session_dir.name
    validate_ids(participant, session)
    return session_dir, participant, session


def _refuse_if_exists(session_dir: Path, name: str) -> None:
    path = _result_path(session_dir, name)
    if path.exists():
        raise FileExistsError(f"{path} already exists; refusing to overwrite")


def _titta_settings(session_dir: Path, n_cal_targets: int, model: str, rate_hz: int = 0):
    from titta import Titta

    try:
        settings = Titta.get_defaults(model)  # the connected tracker's own model, never an assumed one
    except Exception as exc:
        raise RuntimeError(f"Titta has no defaults for the tracker model {model!r}: {exc}") from exc
    if rate_hz:
        settings.SAMPLING_RATE = rate_hz  # Titta's init() refuses a rate the tracker does not offer
    settings.N_CAL_TARGETS = n_cal_targets  # 9 = calibrate; 0 = validation only
    settings.VAL_POS_TOBII = np.array(VALIDATION_POSITIONS)
    raw_dir = session_dir / "calibration_raw"
    raw_dir.mkdir(exist_ok=True)
    settings.DATA_STORAGE_PATH = str(raw_dir)  # Titta's validation images land here
    settings.FILENAME = "titta"
    return settings


def titta_targets(settings, background: str = "") -> dict:
    """What the participant saw during calibration and validation, from the Titta settings used: the minimal
    reporting guideline asks for target appearance and duration (Dunn et al., 2023, A9). In Titta 2.2.2 an animated
    target moves to each position over ``move_s`` at twice its size, then pulses in size while it stays ``shown_s``
    (``helpers_tobii.AnimatedCalibrationDisplay``); validation keeps the last 300 ms at each target. Both shuffle
    their positions. The window is PsychoPy's default grey unless the study chose a darker ``background``."""
    graphics = getattr(settings, "graphics", None)

    def value(owner, name):
        v = getattr(owner, name, None)
        return v if isinstance(v, int | float) and not isinstance(v, bool) else None

    return {
        "target": "Titta's MyDot2" if getattr(settings, "CAL_TARGET", None) is None else "custom",
        "outer_px": value(graphics, "TARGET_SIZE"),
        "inner_px": value(graphics, "TARGET_SIZE_INNER"),
        "animated": bool(getattr(settings, "ANIMATE_CALIBRATION", False)),
        "move_s": value(settings, "MOVE_TARGET_DURATION"),
        "shown_s": value(settings, "PACING_INTERVAL"),
        "auto_pace": value(settings, "AUTO_PACE"),
        "validation_samples_ms": 300,  # Tobii.py's validation loop: peek_N of the last 0.300 s at each target
        "order": "random",  # Tobii.py shuffles the calibration and the validation positions alike
        "background": background or "grey",
    }


def corner_probe_is_flush(img, side: int = 40) -> bool:
    """True if ``img`` (an RGB capture) shows exactly four red ``side`` x ``side`` squares, each flush in a corner.

    Used to prove that PsychoPy's pixel units equal real framebuffer pixels: squares drawn at the
    corners must land exactly in the corners at exactly the requested size.
    """
    arr = np.asarray(img)
    h, w = arr.shape[:2]
    red = (arr[:, :, 0] > 200) & (arr[:, :, 1] < 60) & (arr[:, :, 2] < 60)
    if abs(int(red.sum()) - 4 * side * side) > 0.05 * 4 * side * side:
        return False
    corners = (red[:side, :side], red[:side, w - side :], red[h - side :, :side], red[h - side :, w - side :])
    return all(c.mean() > 0.98 for c in corners)


def _points(display) -> tuple:
    return (round(display.width_px / display.scale), round(display.height_px / display.scale))


def _pyglet_screen_index(display) -> int:
    """PsychoPy's number for ``display``, found by its size rather than assumed to follow the OS's display order."""
    import pyglet

    hits = [
        i for i, s in enumerate(pyglet.canvas.get_display().get_screens()) if (s.width, s.height) == _points(display)
    ]
    if len(hits) != 1:
        raise RuntimeError(
            f"cannot tell which PsychoPy screen is the participant monitor "
            f"({len(hits)} screens of {_points(display)[0]}x{_points(display)[1]}): pass --screen N"
        )
    return hits[0]


def _open_window(cfg, viewing_distance_cm: float | None, screen_index: int | None):
    from psychopy import monitors, visual

    from .device import expected_area_mm, list_displays, participant_display

    display = participant_display(list_displays(), cfg)
    if screen_index is None:
        screen_index = _pyglet_screen_index(display)
    mon = monitors.Monitor(
        "study_display",
        width=expected_area_mm(display, cfg)[0] / 10.0,
        **({} if viewing_distance_cm is None else {"distance": viewing_distance_cm}),
    )
    mon.setSizePix((display.width_px, display.height_px))
    rgb = background_rgb(cfg.display.calibration_background)  # None: PsychoPy's grey, as Titta expects
    win = visual.Window(
        size=_points(display),
        fullscr=True,
        screen=screen_index,
        monitor=mon,
        units="pix",
        allowGUI=False,
        **({} if rgb is None else {"color": rgb, "colorSpace": "rgb255"}),
    )
    # On macOS PsychoPy switches Retina scaling on whatever is requested, which halves its "pix" units (the draw
    # scale is 2 / win.size * 2 although win.size is already in framebuffer pixels). With the flag off the units
    # equal real framebuffer pixels = win.size, which is what Titta assumes for its target positions.
    win.useRetina = False
    try:
        _verify_pixel_units(win)  # on every OS: never calibrate on units that are not real pixels
    except BaseException:
        win.close()
        raise
    return win


def _verify_pixel_units(win, side: int = 40) -> None:
    """Draw four squares in the corners and read the frame back: refuse to go on if units are not real pixels."""
    from psychopy import visual

    width, height = (float(v) for v in win.size)
    win.clearBuffer()
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        visual.Rect(
            win,
            width=side,
            height=side,
            pos=(sx * (width / 2 - side / 2), sy * (height / 2 - side / 2)),
            fillColor="red",
            lineColor=None,
        ).draw()
    frame = np.asarray(win._getFrame(buffer="back").convert("RGB"))
    win.clearBuffer()
    if not corner_probe_is_flush(frame, side):
        raise RuntimeError(
            f"PsychoPy pixel units do not match the framebuffer ({frame.shape[1]}x{frame.shape[0]}): calibration targets "
            "would be misplaced. Not continuing."
        )


class _QualityCapture:
    """Keeps Titta's per-target validation data.

    Titta only exposes per-attempt means; per-target accuracy is computed in the private
    ``_compute_data_quality``. Wrapping it (titta is pinned to 2.2.2) lets us report accuracy per
    screen region and the signed offset of every target.
    """

    def __init__(self, tracker):
        self.calls: list = []
        original = tracker._compute_data_quality

        def wrapper(validation_data, val_point_positions, eye):
            result = original(validation_data, val_point_positions, eye)
            self.calls.append(
                {
                    "eye": eye,
                    "positions": np.array(val_point_positions)[:, :2],
                    "data": validation_data,
                    "deviation": result[0],
                }
            )
            return result

        tracker._compute_data_quality = wrapper

    def validations(self) -> list:
        """(left call, right call) of every validation, in order: Titta computes the left eye first, then the right."""
        out, pending = [], {}
        for call in self.calls:
            pending[call["eye"]] = call
            if len(pending) == 2:
                out.append((pending["left"], pending["right"]))
                pending = {}
        return out

    def kept(self, dev_left: float, dev_right: float) -> tuple | None:
        """The (left, right) calls of the validation whose mean deviations are ``dev_left``/``dev_right`` (the summary
        row the operator kept), or ``None`` if none matches: results of a different calibration must never be reported."""
        for left, right in reversed(self.validations()):
            if math.isclose(float(np.nanmean(left["deviation"])), dev_left, rel_tol=0, abs_tol=1e-9) and math.isclose(
                float(np.nanmean(right["deviation"])), dev_right, rel_tol=0, abs_tol=1e-9
            ):
                return left, right
        return None

    def precision_for(self, dev_left: float, dev_right: float) -> tuple | None:
        """((RMS-S2S, STD) left, (RMS-S2S, STD) right) of the kept validation: per target, then the mean over targets,
        as Titta averages its own figures. ``None`` if no validation matches or its samples lack the eye positions:
        the record then keeps Titta's figures, marked as such, rather than lose a finished calibration."""
        calls = self.kept(dev_left, dev_right)
        if calls is None:
            return None
        out = []
        for call in calls:
            try:
                per_target = np.array([target_precision(point, call["eye"]) for point in call["data"]], dtype=float)
            except (KeyError, TypeError, ValueError):
                return None
            with np.errstate(invalid="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)  # a target without samples is NaN, not a warning
                out.append(tuple(float(v) for v in np.nanmean(per_target, axis=0)))
        return tuple(out)

    def pupil_for(self, dev_left: float, dev_right: float) -> float | None:
        """The median pupil diameter (mean of the eyes) over the samples Titta kept at the validation's targets, the
        last 300 ms of each; None if no validation matches or its samples hold no pupil."""
        calls = self.kept(dev_left, dev_right)
        if calls is None:
            return None
        names = {f"{eye}_pupil_{part}" for eye in ("left", "right") for part in ("diameter", "valid")}
        try:  # never lose a finished calibration over its pupil
            joined = {name: np.concatenate([np.asarray(point[name]) for point in calls[0]["data"]]) for name in names}
        except (KeyError, TypeError, ValueError):
            return None
        return median_pupil_mm(joined)

    def targets_for(self, dev_left: float, dev_right: float, display_mm, distance_mm: float) -> list | None:
        """Per-target results of the kept validation (see ``kept``), or ``None`` if none matches.

        Offsets are converted at the distance the tracker measured from the eye to the screen during each target;
        ``distance_mm``, as entered, only where the samples hold no eye positions. P44's were converted at the
        entered 70 cm while the tracker measured a median of 54.4 cm during the recording: about a fifth too small."""
        calls = self.kept(dev_left, dev_right)
        if calls is None:
            return None
        targets = []
        for call in calls:
            for i, (tx, ty) in enumerate(call["positions"]):
                point = call["data"][i]
                measured = sight_distance_mm(point, call["eye"])
                dx, dy = target_offset_deg(
                    point[f"{call['eye']}_gaze_point_on_display_area_x"],
                    point[f"{call['eye']}_gaze_point_on_display_area_y"],
                    (float(tx), float(ty)),
                    display_mm,
                    measured if math.isfinite(measured) else distance_mm,
                )
                targets.append(TargetResult(float(tx), float(ty), (dx, dy), float(call["deviation"][i]), call["eye"]))
        return targets


def _metrics_from_titta(tracker) -> tuple:
    if not tracker.deviations:
        raise RuntimeError("the calibration was aborted: there is no validation result to report")
    # Titta stores one row per validation: Dev_L, Dev_R, RMS_L, RMS_R, Loss_L(%), Loss_R(%), SD_L, SD_R
    dev_l, dev_r, rms_l, rms_r, loss_l, loss_r, sd_l, sd_r = (
        float(v) for v in tracker.deviations[tracker.selected_calibration - 1]
    )
    return EyeMetrics(dev_l, rms_l, sd_l, loss_l), EyeMetrics(dev_r, rms_r, sd_r, loss_r)


def _raw_prefix(name: str, attempt: int) -> str:
    """Titta names its files ``<FILENAME>_...``; a prefix per result file and attempt keeps every run's files apart."""
    return f"{Path(name).stem}_attempt{attempt}"


def _refuse_existing_raw(raw_dir: Path, name: str) -> None:
    from .tracker_calibration import blob_name

    stem = f"{Path(name).stem}_attempt"
    if any(p.name.startswith(stem) or p.name == blob_name(name) for p in Path(raw_dir).iterdir()):
        raise FileExistsError(f"{raw_dir} already holds Titta files for {Path(name).stem}: refusing to overwrite them")


def _restoring_validation(tracker, blob):
    original = tracker._run_validation

    def validate():
        tracker.buffer.calibration_apply_data(list(blob))
        result = tracker._wait_for_action_complete()
        if result.get("status") != 0:
            raise RuntimeError(f"the session calibration could not be applied: {result}")
        return original()

    return validate


def _record_tracker_calibration(session_dir, name, timeout_s, session, *, run=None):
    from .tracker_calibration import blob_name, run_tool

    run = run or run_tool
    relative = Path("calibration_raw") / blob_name(name)
    result = run(["snapshot", "--out", str(session_dir / relative)], timeout_s)
    if not result["bytes"]:
        raise RuntimeError("the tracker returned an empty calibration")
    saved = {"file": str(relative), **result}
    if session is not None:
        saved["matches_session"] = result["sha256"] == session.sha256
    return saved


def _check_display_area(stored, expected, tolerance):
    from .device import compare_display_area

    if not compare_display_area(stored, expected, tolerance).ok:
        raise RuntimeError(
            f"tracker display area is {stored[0]:.1f} x {stored[1]:.1f} mm but the configured screen is "
            f"{expected[0]:.1f} x {expected[1]:.1f} mm; correct the tracker display setup and recalibrate"
        )


def _wants_retry(ask, prompt: str) -> bool:
    """Ask the researcher whether to recalibrate. With no terminal attached (EOFError) the answer is no."""
    try:
        answer = ask(prompt)
    except EOFError:
        return False
    return not answer.strip().lower().startswith("n")


def _run(session_dir, participant, session, cfg, viewing_distance_cm, screen_index, name, n_cal_targets, ask):
    name = _check_result_name(name)
    viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    import time

    import TittaPy_v2
    from titta import Titta

    from .device import area_tolerance_mm, expected_area_mm, list_displays, participant_display
    from .tracker_calibration import load_session_calibration

    session_cal = load_session_calibration(session_dir) if n_cal_targets == 0 else None

    trackers = TittaPy_v2.find_all_eye_trackers()
    if not trackers:
        raise RuntimeError("no Tobii eye tracker found")
    settings = _titta_settings(session_dir, n_cal_targets, trackers[0]["model"], cfg.capture.gaze_rate_hz)
    _refuse_existing_raw(session_dir / "calibration_raw", name)
    tracker = Titta.Connect(settings)
    tracker.init()
    if session_cal is not None:
        tracker._run_validation = _restoring_validation(tracker, session_cal.blob)
    capture = _QualityCapture(tracker)
    area = tracker.buffer.display_area
    display_mm = (float(area["width"]), float(area["height"]))
    display = participant_display(list_displays(), cfg)
    screen_mm = expected_area_mm(display, cfg)
    _check_display_area(display_mm, screen_mm, area_tolerance_mm(cfg))
    win = _open_window(cfg, viewing_distance_cm, screen_index)
    attempts, accepted = 0, False
    try:
        while True:
            attempts += 1
            tracker.settings.FILENAME = _raw_prefix(
                name, attempts
            )  # so no attempt or later run overwrites Titta's files
            tracker.calibrate(win)
            left, right = _metrics_from_titta(tracker)
            if not needs_recalibration(left, right, cfg.quality.max_accuracy_deg, cfg.quality.max_data_loss_pct):
                accepted = True
                break
            print(poor_quality(left, right, cfg.quality.max_accuracy_deg, cfg.quality.max_data_loss_pct))
            if attempts >= cfg.quality.max_calibration_attempts:
                print("Maximum number of attempts reached; keeping the last result, marked as not accepted.")
                break
            # Return control to the operator before asking, rather than leaving a full-screen window on top.
            win.close()
            win = None
            if not _wants_retry(ask, "Validate again? [Y/n] " if n_cal_targets == 0 else "Recalibrate? [Y/n] "):
                break
            win = _open_window(cfg, viewing_distance_cm, screen_index)
    finally:
        if win is not None:
            win.close()
    targets = capture.targets_for(left.accuracy_deg, right.accuracy_deg, display_mm, viewing_distance_cm * 10.0)
    measured = capture.precision_for(left.accuracy_deg, right.accuracy_deg)
    pupil = capture.pupil_for(left.accuracy_deg, right.accuracy_deg)
    if measured is not None:  # Titta's own precision figures are not RMS-S2S and STD (see PRECISION)
        (left_rms, left_std), (right_rms, right_std) = measured
        left = replace(left, precision_rms_s2s_deg=left_rms, precision_std_deg=left_std)
        right = replace(right, precision_rms_s2s_deg=right_rms, precision_std_deg=right_std)
    blob = _record_tracker_calibration(session_dir, name, cfg.quality.ready_timeout_s, session_cal)
    if session_cal is not None and not blob["matches_session"]:
        raise RuntimeError("the tracker calibration changed during validation; result cannot be trusted")
    record = CalibrationRecord(
        participant=participant,
        session=session,
        timestamp_unix_ms=time.time_ns() // 1_000_000,
        device=_device_info_from_buffer(tracker.buffer),
        display={
            "name": display.name,
            "width_mm": screen_mm[0],
            "height_mm": screen_mm[1],
            "scale": display.scale,
            "tracker_stored_area_mm": list(display_mm),
        },
        viewing_distance_cm=viewing_distance_cm,
        settings={
            "n_calibration_points": n_cal_targets,
            "calibration_positions": [list(p) for p in CALIBRATION_POSITIONS] if n_cal_targets else [],
            "validation_positions": [list(p) for p in VALIDATION_POSITIONS],
            "per_target_results": "matched" if targets else "unavailable",
            "pixel_units_verified": True,  # corner probe read back from the framebuffer (see _verify_pixel_units)
            "max_accuracy_deg": cfg.quality.max_accuracy_deg,
            "precision": PRECISION if measured is not None else "Titta 2.2.2's own figures, not RMS-S2S and STD",
            "targets_shown": titta_targets(settings, cfg.display.calibration_background),
        },
        left=left,
        right=right,
        targets=targets or [],
        attempts=attempts,
        accepted=accepted,
        software_versions=software_versions(),
        calibration_blob=blob,
        pupil_mm=pupil,
    )
    write_calibration_json(session_dir, record, name)
    return record


def _device_info_from_buffer(buffer) -> DeviceInfo:
    area = buffer.display_area
    return DeviceInfo(
        model=buffer.model,
        serial=buffer.serial_number,
        firmware=buffer.firmware_version,
        frequency_hz=float(buffer.frequency),
        display_area_mm=(float(area["width"]), float(area["height"])),
        address=buffer.address,
    )


def run_calibration_and_validation(
    session_dir: Path,
    cfg,
    viewing_distance_cm: float,
    *,
    screen_index: int | None = None,
    name: str = "calibration.json",
    ask=input,
) -> CalibrationRecord:
    """Nine-point calibration + validation on the participant monitor; retries while quality is poor and the researcher agrees."""
    session_dir, participant, session = _session_ids(session_dir)
    name = _check_result_name(name)
    viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    _refuse_if_exists(session_dir, name)
    return _run(session_dir, participant, session, cfg, viewing_distance_cm, screen_index, name, 9, ask)


def run_validation_only(
    session_dir: Path,
    cfg,
    name: str = "validation_post.json",
    *,
    viewing_distance_cm: float | None = None,
    screen_index: int | None = None,
    ask=input,
) -> CalibrationRecord:
    """Validate the CURRENT calibration without recalibrating (post-session drift check)."""
    session_dir, participant, session = _session_ids(session_dir)
    name = _check_result_name(name)
    if viewing_distance_cm is not None:
        viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    _refuse_if_exists(session_dir, name)
    if viewing_distance_cm is None:
        earlier = session_dir / "calibration.json"
        viewing_distance_cm = json.loads(earlier.read_text()).get("viewing_distance_cm") if earlier.exists() else None
        if viewing_distance_cm is None:
            raise ValueError("viewing distance unknown: pass it (the session has no calibration.json to take it from)")
    viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    return _run(session_dir, participant, session, cfg, viewing_distance_cm, screen_index, name, 0, ask)


def corner_smoke_test(cfg, screen_index: int | None = None, seconds: float = 15.0) -> None:
    """Show four red squares in the corners and a white dot in the centre of the participant monitor.

    ``_open_window`` has already verified the pixel units, so what the researcher sees is a visual double check:
    the squares must touch the four screen corners. Press any key to stop.
    """
    from psychopy import event, visual

    win = _open_window(cfg, None, screen_index)
    try:
        width, height = (float(v) for v in win.size)
        side = 40.0
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            visual.Rect(
                win,
                width=side,
                height=side,
                pos=(sx * (width / 2 - side / 2), sy * (height / 2 - side / 2)),
                fillColor="red",
                lineColor=None,
            ).draw()
        visual.Circle(win, radius=20, pos=(0, 0), fillColor="white", lineColor=None).draw()
        visual.TextStim(
            win,
            text=f"{width:.0f} x {height:.0f} px | red squares must touch the 4 screen corners | any key quits",
            pos=(0, -80),
            height=26,
            color="white",
        ).draw()
        win.flip()
        print(
            f"window {width:.0f} x {height:.0f} px; pixel units verified against the framebuffer. Press any key to stop."
        )
        event.waitKeys(maxWait=seconds)
    finally:
        win.close()
