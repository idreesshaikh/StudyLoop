"""Synthetic video helpers shared by the replay tests."""

from pathlib import Path

import cv2
import numpy as np

from studytrace.sync import MARKER_PATTERN

DARK_IDE = 40


def write_video(path: Path, seconds: float, level_at, fps: float = 30.0, size=(320, 180)) -> Path:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    for k in range(int(round(seconds * fps))):
        writer.write(np.full((size[1], size[0], 3), level_at(k / fps), dtype=np.uint8))
    writer.release()
    return path


def marker_level(t: float, marker_times, base: int = 100) -> int:
    for m in marker_times:
        for offset_ms, color in MARKER_PATTERN:
            start = m + offset_ms / 1000.0
            if start <= t < start + 0.1:
                return 255 if color == "white" else 0
    return base


def read_frame_at(path: Path, seconds: float):
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(seconds * fps)))
    ok, frame = cap.read()
    cap.release()
    assert ok, f"no frame at {seconds}s"
    return frame
