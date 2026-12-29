"""A simulated eye tracker, for building and testing StudyTrace and StudyGaze without the hardware.

Set ``STUDYTRACE_SIMULATE`` to a recorded session folder to replay its gaze in real time (looping), or to
``synthetic`` for generated fixations, saccades and blinks at 60 Hz. Calibration, validation, the gaze recorder and
the calibration checks then use the simulator instead of the Tobii tracker; the screen video, foreground log, IDE and
browser capture run as usual. Every simulated record says so: the device model is "Simulated tracker", the
calibration settings carry ``"simulated": true``, and stopping the session warns that it is not participant data.
A real calibration is never accepted by a simulated session, nor a simulated one by a real tracker (their serials
differ), and the simulator refuses a recordings folder that holds real sessions.
"""

import json
import os
import time
from pathlib import Path

import numpy as np

ENV = "STUDYTRACE_SIMULATE"
SERIAL = "SIMULATED"
RATE_HZ = 60.0  # synthetic gaze when no rate is chosen
# Quality typical of a screen-based tracker, used when the source session has no calibration of its own to copy.
_METRICS = {"accuracy_deg": 0.5, "precision_rms_s2s_deg": 0.12, "precision_std_deg": 0.1, "data_loss_pct": 0.0}


def marked_simulated(*records) -> bool:
    """Classify a saved run from its evidence, independent of the current environment."""
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("simulated"):
            return True
        device = record.get("device")
        if isinstance(device, dict) and (device.get("serial") == SERIAL or device.get("model") == "Simulated tracker"):
            return True
        for key in ("settings", "calibration"):
            details = record.get(key)
            if isinstance(details, dict) and details.get("simulated"):
                return True
    return False


def keep_apart(root: Path) -> None:
    """Refuse to simulate in a recordings folder that holds a real session, so made-up gaze never lies among real
    data. A session counts as real once it is calibrated or recorded without the simulator."""
    for session in sorted(Path(root).glob("*/*/")):
        records = [_read(session / name) for name in ("session.json", "metadata.json", "calibration.json")]
        records.append(_read(session / "gaze" / "recording_meta.json"))
        if any(records) and not marked_simulated(*records):
            raise RuntimeError(
                f"The simulated tracker is on, and {root} holds real sessions ({session.parent.name}/{session.name}). "
                "Choose an empty recordings folder for tests, or turn the simulator off."
            )


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def active() -> str | None:
    """The simulator source (a session folder or "synthetic"), or None when the real tracker is used."""
    value = os.environ.get(ENV, "").strip()
    return value or None


def label(source: str | None = None) -> str:
    """A name for the source that carries no local path: "synthetic" or the recorded session's P###/S## ids."""
    source = source or active()
    if not source or source == "synthetic":
        return "synthetic"
    folder = _session_folder(source)
    return f"{folder.parent.name}/{folder.name}"


def _session_folder(source: str) -> Path:
    path = Path(source).expanduser()
    return path.parent if path.name == "gaze" else path


def device_info(source: str | None = None, rate_hz: float = 0, display_area_mm: tuple = (0.0, 0.0)) -> dict:
    return {
        "model": "Simulated tracker",
        "serial": SERIAL,
        "firmware": f"replay {label(source)}",
        "frequency_hz": float(rate_hz or RATE_HZ),
        "display_area_mm": [float(v) for v in display_area_mm],
        "address": "simulated://" + label(source),
    }


def calibrated_area(session_dir: Path) -> tuple:
    """The display area the session's simulated calibration stored, as a real tracker keeps the area it was given;
    (0, 0) without a readable one."""
    try:
        area = json.loads((Path(session_dir) / "calibration.json").read_text(encoding="utf-8"))["device"]
        width, height = (float(v) for v in area["display_area_mm"])
    except (OSError, ValueError, KeyError, TypeError):
        return (0.0, 0.0)
    return (width, height) if all(np.isfinite(v) and v > 0 for v in (width, height)) else (0.0, 0.0)


def now_us() -> int:
    return time.monotonic_ns() // 1000


class SimulatedGazeSource:
    """Gaze in the recorder's format, released in real time: a recorded session replayed in a loop, or synthetic."""

    def __init__(
        self,
        source: str | None = None,
        *,
        clock=now_us,
        seed: int = 7,
        rate_hz: float = 0,
        display_area_mm: tuple = (0.0, 0.0),
    ):
        self.source = source or active() or "synthetic"
        self._display_area_mm = display_area_mm
        self._rate_hz = float(rate_hz or RATE_HZ)  # synthetic gaze only: a replay keeps its recording's timing
        self._clock = clock
        self._rng = np.random.default_rng(seed)
        self._t0: int | None = None
        self._released_us = -1  # samples at or before this time (µs after start) were handed out; -1: none
        self._recorded = None if self.source == "synthetic" else _load_recorded(self.source)
        self._fixation = np.array([0.5, 0.5])
        self._next_saccade_us = 0
        self._blink_until_us = -1

    def device_info(self) -> dict:
        return device_info(self.source, self._rate_hz, self._display_area_mm)

    def now_us(self) -> int:
        return self._clock()

    def start(self) -> None:
        self._t0 = self._clock()

    def stop(self) -> None:
        pass

    def consume(self) -> dict:
        if self._t0 is None:
            return {}
        until = self._clock() - self._t0
        rows = self._replay(until) if self._recorded is not None else self._synthetic(until)
        self._released_us = until
        return rows

    def _replay(self, until: int) -> dict:
        offsets, arrays, period = self._recorded
        parts = []
        loop = max(self._released_us, 0) // period
        while loop * period <= until:  # each pass of the recording starts one period after the last
            base = loop * period
            lo = np.searchsorted(offsets, self._released_us - base, side="right")
            hi = np.searchsorted(offsets, until - base, side="right")
            if hi > lo:
                part = {key: value[lo:hi] for key, value in arrays.items()}
                stamps = self._t0 + base + offsets[lo:hi]
                part["system_time_stamp"] = stamps
                if "device_time_stamp" in part:
                    part["device_time_stamp"] = stamps.copy()
                parts.append(part)
            loop += 1
        if not parts:
            return {}
        return {key: np.concatenate([part[key] for part in parts]) for key in parts[0]}

    def _synthetic(self, until: int) -> dict:
        step = int(1e6 / self._rate_hz)
        first = (self._released_us // step + 1) * step if self._released_us >= 0 else 0
        stamps = np.arange(first, until + 1, step, dtype=np.int64)
        xs, ys, valid = [], [], []
        for stamp in stamps:
            if stamp >= self._next_saccade_us:  # a new fixation every 200-600 ms, mostly near the last one
                jump = self._rng.normal(0, 0.15, 2)
                self._fixation = np.clip(self._fixation + jump, 0.02, 0.98)
                self._next_saccade_us = stamp + int(self._rng.uniform(200_000, 600_000))
                if self._rng.random() < 0.08:  # a blink about every 5 s
                    self._blink_until_us = stamp + 150_000
            point = self._fixation + self._rng.normal(0, 0.004, 2)
            ok = stamp > self._blink_until_us
            xs.append(point[0] if ok else np.nan)
            ys.append(point[1] if ok else np.nan)
            valid.append(ok)
        if not len(stamps):
            return {}
        x, y, ok = np.array(xs), np.array(ys), np.array(valid)
        rows = {"system_time_stamp": self._t0 + stamps, "device_time_stamp": self._t0 + stamps}
        for eye, shift in (("left", -0.003), ("right", 0.003)):
            rows[f"{eye}_gaze_point_on_display_area_x"] = x + shift
            rows[f"{eye}_gaze_point_on_display_area_y"] = y.copy()
            rows[f"{eye}_gaze_point_valid"] = ok.copy()
            rows[f"{eye}_gaze_point_available"] = np.ones_like(ok)
            rows[f"{eye}_pupil_diameter"] = np.where(ok, 3.2, np.nan)
            rows[f"{eye}_pupil_valid"] = ok.copy()
        return rows


def _load_recorded(source: str):
    """(sample offsets from the first sample in µs, the other fields, loop period in µs) from a session's chunks."""
    folder = _session_folder(source) / "gaze"
    files = sorted(folder.glob("chunk_*.npz"))
    if not files:
        raise FileNotFoundError(f"{ENV}: {folder} has no gaze chunks to replay")
    batches = []
    for file in files:
        with np.load(file) as chunk:
            batches.append({key: chunk[key] for key in chunk.files})
    keys = [key for key in batches[0] if all(key in batch for batch in batches)]
    arrays = {key: np.concatenate([batch[key] for batch in batches]) for key in keys}
    stamps = arrays.pop("system_time_stamp").astype(np.int64)
    order = np.argsort(stamps, kind="stable")
    stamps = stamps[order]
    arrays = {key: value[order] for key, value in arrays.items()}
    offsets = stamps - stamps[0]
    interval = int(np.median(np.diff(offsets))) if len(offsets) > 1 else int(1e6 / RATE_HZ)
    return offsets, arrays, int(offsets[-1]) + max(interval, 1)


def calibrate(session_dir: Path, cfg, viewing_distance_cm: float | None, name: str, source: str | None = None):
    """Write a simulated calibration (or validation) record in the real format, with quality copied from the
    source session when it has one. Accepted at once: there is no participant to look at targets."""
    from .calibration import (
        PRECISION,
        CalibrationRecord,
        EyeMetrics,
        TargetResult,
        _check_result_name,
        _validate_distance,
        write_calibration_json,
    )
    from .device import DeviceInfo, list_displays, participant_display
    from .tracker_calibration import fingerprint
    from .versions import software_versions

    source = source or active() or "synthetic"
    session_dir = Path(session_dir)
    name = _check_result_name(name)
    if viewing_distance_cm is None and name == "calibration.json":
        raise ValueError("A positive viewing distance is required for calibration")
    if viewing_distance_cm is not None:
        viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    if (session_dir / name).exists():
        raise FileExistsError(f"{session_dir / name} already exists")
    template = {}
    if source != "synthetic":
        for candidate in (name, "calibration.json"):
            path = _session_folder(source) / candidate
            if path.is_file():
                template = json.loads(path.read_text(encoding="utf-8"))
                break
    if viewing_distance_cm is None and name != "calibration.json":
        earlier = session_dir / "calibration.json"
        if earlier.exists():
            viewing_distance_cm = json.loads(earlier.read_text(encoding="utf-8")).get("viewing_distance_cm")
    viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    display = participant_display(list_displays(), cfg)
    device = device_info(source, cfg.capture.gaze_rate_hz)
    blob = f"StudyTrace simulated calibration for {session_dir.parent.name}/{session_dir.name}\n".encode()
    relative = Path("calibration_raw") / f"{Path(name).stem}.simulated.bin"
    (session_dir / relative).parent.mkdir(parents=True, exist_ok=True)
    (session_dir / relative).write_bytes(blob)

    def eye(side):
        values = {**_METRICS, **{k: v for k, v in (template.get(side) or {}).items() if k in _METRICS}}
        return EyeMetrics(**{k: float(v) for k, v in values.items()})

    targets = [
        TargetResult(t["x_norm"], t["y_norm"], tuple(t["offset_deg"]), t["accuracy_deg"], t.get("eye", "both"))
        for t in template.get("targets") or []
    ]
    record = CalibrationRecord(
        participant=session_dir.parent.name,
        session=session_dir.name,
        timestamp_unix_ms=time.time_ns() // 1_000_000,
        device=DeviceInfo(**{**device, "display_area_mm": tuple(display.physical_mm or (0.0, 0.0))}),
        display={
            "name": display.name,
            "width_mm": (display.physical_mm or (None, None))[0],
            "height_mm": (display.physical_mm or (None, None))[1],
            "scale": 1.0,
        },
        viewing_distance_cm=viewing_distance_cm,
        settings={"simulated": True, "source": label(source), "precision": PRECISION},
        left=eye("left"),
        right=eye("right"),
        targets=targets,
        attempts=1,
        accepted=True,
        software_versions=software_versions(),
        calibration_blob={"file": str(relative), **fingerprint(blob)},
    )
    write_calibration_json(session_dir, record, name)
    return record


def prepare_calibration(session_dir: Path, cfg) -> dict:
    """The simulated counterpart of putting the session calibration back on the tracker."""
    from .tracker_calibration import load_session_calibration

    saved = load_session_calibration(session_dir)
    report = json.loads((Path(session_dir) / "calibration.json").read_text(encoding="utf-8"))
    if report.get("device", {}).get("serial") != SERIAL:
        raise RuntimeError("this session was calibrated with a real tracker; use a new session ID for simulation")
    if not saved.accepted:
        raise RuntimeError("the session calibration did not pass the quality limits; recalibrate before starting")
    return {"sha256": saved.sha256, "bytes": saved.bytes, "applied": False, "simulated": True, "accepted": True}


def check_calibration(session_dir: Path, cfg) -> dict:
    from .tracker_calibration import load_session_calibration

    saved = load_session_calibration(session_dir)
    return {"sha256": saved.sha256, "bytes": saved.bytes, "matches": True, "simulated": True}
