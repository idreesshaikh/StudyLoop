"""Measure the timestamp offset between the gaze recorded by TittaPy and the gaze logged by CodeGRITS.

Both streams carry the same physical gaze, so cross-correlating the changes in their horizontal coordinate gives a
measured offset between CodeGRITS's millisecond timestamps and the recorder's: no alignment is assumed. The offset
is estimated over the whole overlap and again in two-minute windows, whose spread shows whether it is stable.
"""

import xml.etree.ElementTree as ET
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from .codegrits_io import code_line_height, parse_eye_tracking, screen_points
from .config import QualityConfig
from .gaze_io import valid_gaze_x
from .replay import load_clock_map
from .storage import write_json
from .sync import NoCorrelation, estimate_stream_offset, windowed_stream_offsets


def cross_stream_offset(session_dir: Path, quality: QualityConfig, *, overwrite: bool = False) -> dict:
    """Measure the offset (see ``measure_offset``) and write it to ``derived/alignment_report.json``."""
    session = Path(session_dir)
    report = measure_offset(session, quality)
    (session / "derived").mkdir(exist_ok=True)
    write_json(session / "derived" / "alignment_report.json", report, overwrite=overwrite)
    return report


def measure_offset(session: Path, quality: QualityConfig) -> dict:
    """Offset (ms) of CodeGRITS's gaze timestamps relative to the recorder's, without writing anything.

    Raises ``NoCorrelation`` when the streams do not correlate (too little overlap or gaze, or CodeGRITS mapped to a
    different screen), and ``FileNotFoundError`` when either stream is missing.
    """
    session = Path(session)
    h5 = session / "gaze" / "gaze.h5"
    runs = sorted((session / "codegrits_raw").glob("*/eye_tracking.xml"))
    if not h5.exists() or not runs:
        raise FileNotFoundError("both gaze/gaze.h5 and codegrits_raw/*/eye_tracking.xml are needed")
    tittapy_ms, tittapy_x = valid_gaze_x(h5, load_clock_map(session / "gaze", quality.max_drift_ms))
    frames = [parse_eye_tracking(run) for run in runs]
    cg = pd.concat(frames)
    left, right = cg["left_valid"].to_numpy(), cg["right_valid"].to_numpy()
    n = left.astype(int) + right.astype(int)
    x = np.where(
        n > 0, (np.where(left, cg["left_x"], 0.0) + np.where(right, cg["right_x"], 0.0)) / np.maximum(n, 1), np.nan
    )
    keep = n > 0
    streams = (tittapy_ms, tittapy_x, cg["unix_ms"].to_numpy(dtype=float)[keep], x[keep])
    method = "velocity"
    try:
        estimate = estimate_stream_offset(*streams, velocity=True)
    except NoCorrelation:
        method = "position"  # too few saccades in common, e.g. a short or mostly still recording
        estimate = estimate_stream_offset(*streams)
    windows = windowed_stream_offsets(*streams, velocity=method == "velocity")
    tolerance = quality.max_stream_offset_ms
    lines = code_line_height(cg)
    screen = None
    if lines and (ide := runs[0].parent / "ide_tracking.xml").is_file():
        try:
            screen = screen_points(ide)
        except ET.ParseError:
            screen = None
    return {
        **asdict(estimate),
        "method": f"cross-correlation of gaze x {method}",
        "window_ms": 120_000,
        "window_offsets_ms": [round(o, 2) for o in windows],
        "within_tolerance": bool(all(abs(o) <= tolerance for o in [estimate.offset_ms, *windows])),
        "tolerance_ms": tolerance,
        "n_tittapy_samples": int(len(tittapy_ms)),
        "n_codegrits_samples": int(keep.sum()),
        # How tall a code line was, for comparing accuracy with it: see codegrits_io.code_line_height.
        "code_lines": {**lines, "screen_pt": screen} if lines else None,
    }
