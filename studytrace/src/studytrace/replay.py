"""Turn a recorded session folder into a gaze-overlay replay (``derived/gaze-replay.mp4``)."""

import json
from dataclasses import asdict
from pathlib import Path

from .clocks import ClockMap, clock_pairs, pair_from_json
from .config import QualityConfig
from .gaze_error import measured_error
from .gaze_io import gaze_frame_from_h5
from .overlay import probe_video, render_overlay
from .paths import VIDEO_NAMES
from .sync import MarkerMismatch, MarkerNotFound, find_markers, fit_video_clock, pair_markers, single_marker

DOT_PX = 18  # the dot's radius in the video, and beside a ring: small enough to read the code under it
DOT_IN_RING_PX = 5
_COLORS = {  # BGR
    "red": (0, 0, 255),
    "green": (0, 255, 0),
    "blue": (255, 0, 0),
    "yellow": (0, 255, 255),
    "cyan": (255, 255, 0),
    "magenta": (255, 0, 255),
    "white": (255, 255, 255),
    "orange": (0, 165, 255),
}


def align_video(meta: dict, starts: list, ends: list, max_mismatch_ms: float, warnings: list) -> tuple:
    """The video clock and the markers it rests on: both flashes when the video shows both, else the start flash.

    An end flash that was shown but cannot be found in the video (the screen changed while it ran, or the recording
    stopped during it) falls back to the start flash with a warning. Two flashes whose spacing disagrees with the wall
    clock are still refused: that means a wrong recording, not a damaged flash.
    """
    start_ms = meta["flash_start_ns"][0] / 1e6
    if "flash_end_ns" in meta:
        end_ms = meta["flash_end_ns"][0] / 1e6
        try:
            start, end = pair_markers(starts, ends, (end_ms - start_ms) / 1000.0, max_mismatch_ms)
        except MarkerMismatch:
            raise
        except MarkerNotFound as exc:
            if not starts:
                raise
            warnings.append(
                f"the end flash was not found in the video ({exc}); aligned on the start flash only, so the video's "
                "drift against the wall clock is not checked"
            )
        else:
            markers = {
                "start": {"video_s": start.video_s, "unix_ms": start_ms, "confidence": start.confidence},
                "end": {"video_s": end.video_s, "unix_ms": end_ms, "confidence": end.confidence},
            }
            return fit_video_clock([start_ms, end_ms], [start.video_s, end.video_s]), markers
    else:
        warnings.append("no end flash was recorded: the video's drift against the wall clock cannot be checked")
    start = single_marker(starts)
    markers = {"start": {"video_s": start.video_s, "unix_ms": start_ms, "confidence": start.confidence}}
    return fit_video_clock([start_ms], [start.video_s]), markers


def parse_color(text: str) -> tuple:
    """A name (red, green, ...) or an ``R,G,B`` triple; returns OpenCV's BGR tuple."""
    key = text.strip().lower()
    if key in _COLORS:
        return _COLORS[key]
    try:
        parts = [int(p) for p in key.split(",")]
    except ValueError:
        raise ValueError(f"unknown colour {text!r}") from None
    if len(parts) != 3 or not all(0 <= p <= 255 for p in parts):
        raise ValueError(f"colour must be a name or three 0-255 numbers 'R,G,B', got {text!r}")
    r, g, b = parts
    return (b, g, r)


def load_clock_map(gaze_dir: Path, max_drift_ms: float) -> ClockMap:
    """The recorder's own device/wall clock pairs: ``recording_meta.json`` at the start, ``clock_pairs.jsonl`` each
    minute and ``clock_end.json`` at the end (missing after a crash: the minute pairs still cover the session)."""
    meta_file = Path(gaze_dir) / "recording_meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    if "clock_start" not in meta:
        raise ValueError(f"{meta_file} lacks 'clock_start': the gaze recorder's clock pair is required")
    end_file = Path(gaze_dir) / "clock_end.json"
    end = pair_from_json(json.loads(end_file.read_text(encoding="utf-8"))) if end_file.exists() else None
    return ClockMap.from_pairs(pair_from_json(meta["clock_start"]), end, max_drift_ms, clock_pairs(gaze_dir))


def generate_replay(
    session_dir: Path,
    quality: QualityConfig,
    *,
    video: Path | None = None,
    out_name: str = "gaze-replay.mp4",
    dot_radius_px: int | None = None,
    opacity: float = 0.5,
    color_bgr: tuple = (0, 0, 255),
    trail_ms: int = 0,
    smooth_ms: float = 80.0,
    max_gap_ms: float | None = None,
) -> dict:
    """Align gaze, clocks and video, write the replay and ``derived/replay_report.json``; return the report.

    The dot has a ring as large as the gaze error measured around that time (``measured_error``), so nobody reads more
    out of the dot than the tracker could tell. Without a measurement there is only a larger dot.

    Everything is checked before anything is written: the video must contain flashes whose spacing agrees with the
    wall clock (``MarkerNotFound`` / ``MarkerMismatch`` otherwise), and its aspect ratio must match the recorded display.
    A session without an end flash (for example after ``studytrace recover``) is aligned on its start flash alone, with a
    warning. ``report["warnings"]`` lists everything the researcher must look at.
    """
    session = Path(session_dir)
    if Path(out_name).name != out_name or not out_name.endswith(".mp4"):
        raise ValueError("output must be a simple .mp4 filename")
    h5 = session / "gaze" / "gaze.h5"
    if not h5.exists():
        raise FileNotFoundError(f"{h5} not found (run `studytrace recover` first)")
    if video is None:
        video = next((session / n for n in VIDEO_NAMES if (session / n).exists()), None)
    if video is None or not Path(video).exists():
        raise FileNotFoundError(f"no screen recording in {session} (looked for {', '.join(VIDEO_NAMES)})")
    meta = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    if "flash_start_ns" not in meta:
        raise ValueError("metadata.json lacks 'flash_start_ns': the start flash was never recorded")
    derived = session / "derived"
    derived.mkdir(exist_ok=True)
    report_name = "replay_report.json" if out_name == "gaze-replay.mp4" else f"{Path(out_name).stem}_report.json"
    out, report_file = derived / out_name, derived / report_name
    for existing in (out, report_file):
        if existing.exists():
            raise FileExistsError(f"{existing} already exists; refusing to overwrite")

    warnings = []
    stored_area = meta.get("device", {}).get("display_area_mm") or []
    display_config = meta.get("config", {}).get("display", {})
    expected_area = (display_config.get("width_mm"), display_config.get("height_mm"))
    tolerance = meta.get("config", {}).get("quality", {}).get("display_tolerance_mm")
    if len(stored_area) == 2 and all(v is not None for v in expected_area) and tolerance is not None:
        if any(abs(a - b) > tolerance for a, b in zip(stored_area, expected_area, strict=True)):
            warnings.append(
                "the tracker display area did not match the configured monitor; gaze placement and angular accuracy may be unreliable"
            )
    clock_map = load_clock_map(session / "gaze", quality.max_drift_ms)
    if clock_map.flagged:
        step = (
            f", by up to {clock_map.max_step_ms:.1f} ms within one minute"
            if clock_map.max_step_ms > quality.max_drift_ms
            else ""
        )
        warnings.append(
            f"the tracker/wall clock offset moved by {clock_map.drift_ms:+.1f} ms during the recording{step} "
            f"(limit {quality.max_drift_ms:g} ms): a clock step or large drift; alignment is uncertain"
        )
    fps, width, height = probe_video(video)
    if "display_px" in meta:
        shown_w, shown_h = meta["display_px"]
        mismatch = abs(width / height - shown_w / shown_h) / (shown_w / shown_h)
        if mismatch > quality.max_aspect_mismatch:
            raise ValueError(
                f"the video is {width}x{height} but the tracked display is {shown_w}x{shown_h}: the aspect ratios differ by "
                f"{mismatch:.1%} (limit {quality.max_aspect_mismatch:.1%}); wrong display recorded, or the recording was cropped"
            )
    else:
        warnings.append("metadata.json has no display size: the video could not be checked against the tracked display")

    starts, ends = find_markers(video, quality.marker_edge_search_s)
    video_clock, markers = align_video(meta, starts, ends, quality.max_marker_mismatch_ms, warnings)

    gaze = gaze_frame_from_h5(h5, clock_map)
    ring = measured_error(session, meta, width)
    overlay_report = render_overlay(
        Path(video),
        gaze,
        video_clock,
        out,
        dot_radius_px=dot_radius_px or (DOT_IN_RING_PX if ring else DOT_PX),
        ring_radius_px=ring.radius_px if ring else None,
        opacity=opacity,
        color_bgr=color_bgr,
        trail_ms=trail_ms,
        smooth_ms=smooth_ms,
        max_gap_ms=quality.max_gap_ms if max_gap_ms is None else max_gap_ms,
    )

    report = {
        "video": Path(video).name,
        "video_size_px": [width, height],
        "markers": markers,
        "video_clock": {"offset_s": video_clock.offset_s, "drift_ppm": video_clock.drift_ppm},
        "clock_map": {
            "drift_ms": clock_map.drift_ms,
            "max_step_ms": clock_map.max_step_ms,
            "n_pairs": clock_map.n_pairs,
            "flagged": clock_map.flagged,
            "pair_uncertainty_ns": clock_map.uncertainty_ns,
        },
        "gaze": {"n_samples": int(len(gaze)), "n_valid": int(gaze["valid"].sum())},
        "overlay": asdict(overlay_report),
        "ring": {
            "measured": [[at, round(degrees, 3)] for at, degrees in ring.measured],
            "px_per_deg": round(ring.px_per_deg, 2),
            "distance_cm": round(ring.distance_cm, 1),
        }
        if ring
        else None,
        "smoothing_ms": smooth_ms,
        "warnings": warnings,
        "limitations": [
            "Marker times are quantised to the video frame period, and the delay between the logged flash "
            "time and the first frame that shows it (about one or two frames) is not measured here.",
            "The gaze dot is a visualization of tracked coordinates, not proof of attention or comprehension.",
            "The ring is the average error measured at the validation targets: single samples can be further off.",
        ],
    }
    report_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
