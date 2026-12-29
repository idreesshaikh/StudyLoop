"""Makes the example study the app carries, in example/: four sessions of made-up people reading two short texts,
with and without a figure. Every session says that it is simulated.

    uv run --project ../studytrace --frozen scripts/build_example.py      (npm run dist does it)

example/study.json holds its setup, saved by StudyGaze itself; the pages and where their words stand are beside it.
"""

import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import h5py
import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from studytrace.sync import MARKER_PATTERN

HERE = Path(__file__).resolve().parents[1]
MADE, OUT = HERE / "scripts" / "example", HERE / "example"
FPS, RATE, SECONDS, SIZE, FLASH = 20, 60, 90, (1920, 1080), 2.0
#: Read, answer, look something up, answer again.
PARTS = [("page", 0, 48), ("notes", 48, 60), ("page", 60, 74), ("notes", 74, SECONDS)]
APPS = {"page": ("Safari", "com.apple.Safari"), "notes": ("Notes", "com.apple.Notes")}
DEVICE = {
    "model": "Simulated tracker",
    "serial": "SIMULATED",
    "firmware": "",
    "frequency_hz": 60.0,
    "display_area_mm": [597.0, 336.0],
    "address": "simulated://synthetic",
}
#: Next to nothing moves in the videos, so they can be small.
FFMPEG, SMALL = (
    (get_ffmpeg_exe(), "-v", "error"),
    ("-c:v", "libx264", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart"),
)
#: Who, when, in which condition, about what, and what they answered: easy to understand, enjoyable, right answers.
SESSIONS = [
    ("P01", "S01", "With a figure", "headphones", (6, 5, 3)),
    ("P01", "S02", "Text only", "tides", (4, 4, 2)),
    ("P02", "S01", "Text only", "headphones", (5, 3, 2)),
    ("P02", "S02", "With a figure", "tides", (6, 6, 3)),
]
MORNING = 1_797_840_000_000  # 2026-12-21, 08:00 UTC
STUDY = json.loads((MADE / "study.json").read_text())
PLACES = json.loads((MADE / "places.json").read_text())


def screens(topic: str, condition: str) -> dict[str, str]:
    return {"page": f"{topic}-{'figure' if condition == 'With a figure' else 'text'}", "notes": f"{topic}-notes"}


def video(path: Path, shown: dict[str, str]) -> None:
    frames = {part: cv2.imread(str(MADE / f"{name}.png")) for part, name in shown.items()}
    flat = {"black": np.zeros((SIZE[1], SIZE[0], 3), np.uint8), "white": np.full((SIZE[1], SIZE[0], 3), 255, np.uint8)}
    size = f"{SIZE[0]}x{SIZE[1]}"
    with subprocess.Popen(
        [*FFMPEG, "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", size, "-r", str(FPS), "-i", "-", *SMALL, path],
        stdin=subprocess.PIPE,
    ) as made:
        for t in np.arange(SECONDS * FPS) / FPS:
            frame = frames[next(part for part, since, until in PARTS if since <= t < until)]
            for mark in (FLASH, SECONDS - 3.0):
                for offset, colour in MARKER_PATTERN:
                    if mark + offset / 1000 <= t < mark + offset / 1000 + 0.1:
                        frame = flat[colour]
            made.stdin.write(frame)


def looks(rng, shown: dict[str, str]) -> list[tuple[float, float, float, float]]:
    """(start, end, x, y) of each fixation: along the words, back now and then, and over the figure."""
    found = []
    for part, since, until in PARTS:
        t, words, i = since + 0.4, PLACES[shown[part]]["words"], 0
        figure = PLACES[shown[part]].get("figure")
        if part == "page" and since:
            i = len(words) * 11 // 20  # back to what the question is about
        while t < until - 0.4:
            if figure and rng.random() < 0.04:
                for _ in range(rng.integers(3, 8)):
                    lasts = rng.uniform(0.22, 0.5)
                    place = figure[0] + figure[2] * rng.uniform(0.1, 0.9), figure[1] + figure[3] * rng.uniform(0.2, 0.8)
                    found.append((t, t + lasts, *place))
                    t += lasts + 0.05
            x, y = words[i % len(words)]
            lasts = float(np.clip(rng.gamma(6, 0.042), 0.12, 0.7))
            found.append((t, t + lasts, x + rng.normal(0, 0.003), y + rng.normal(0, 0.004)))
            t += lasts + 0.03
            i = max(0, i + int(rng.choice([1, 2, 2, 3, -2], p=[0.3, 0.3, 0.15, 0.15, 0.1])))
    return found


def gaze(path: Path, rng, shown: dict[str, str], device0: int) -> tuple[int, int, float]:
    t = np.arange(FLASH + 0.6, SECONDS - 3, 1 / RATE)
    x, y = np.full(len(t), np.nan), np.full(len(t), np.nan)
    for since, until, at_x, at_y in looks(rng, shown):
        here = (t >= since) & (t < until)
        x[here], y[here] = at_x + rng.normal(0, 0.0012, here.sum()), at_y + rng.normal(0, 0.002, here.sum())
    for blink in np.cumsum(rng.uniform(2.5, 7, 40)):
        x[(t >= blink) & (t < blink + 0.15)] = np.nan
    for i in np.flatnonzero(np.isnan(x[:-2]) & np.isfinite(np.roll(x, 1)[:-2]) & np.isfinite(x[2:])):
        for axis in (x, y):  # the 30 ms jump from one look to the next
            axis[i : i + 2] = np.linspace(axis[i - 1], axis[i + 2], 4)[1:3]
    ok = np.isfinite(x) & np.isfinite(y)
    with h5py.File(path, "w") as f:
        f["system_time_stamp"] = f["device_time_stamp"] = (t * 1e6).astype(np.int64) + device0
        for side, shift in (("left", -0.002), ("right", 0.002)):
            f[f"{side}_gaze_point_on_display_area_x"] = (x + shift).astype(np.float32)
            f[f"{side}_gaze_point_on_display_area_y"] = y.astype(np.float32)
            f[f"{side}_gaze_point_valid"] = f[f"{side}_pupil_valid"] = ok
            f[f"{side}_pupil_diameter"] = np.where(ok, 3.2, np.nan).astype(np.float32)
    return len(t), int((~ok).sum()), float(t[-1] - t[0])


def session(n: int, who: str, which: str, condition: str, topic: str, answers: tuple[int, int, int]) -> None:
    rng, folder, shown = np.random.default_rng(11 + n), OUT / who / which, screens(topic, condition)
    began, device0 = MORNING + (n // 2) * 3_600_000 + (n % 2) * 900_000, 500_000_000
    (folder / "gaze").mkdir(parents=True)

    def save(name: str, value) -> None:
        (folder / name).write_text(json.dumps(value, indent=2))

    def clock(at: float) -> dict:
        return {
            "wall_ns": began * 1_000_000 + int(at * 1e9),
            "device_us": device0 + int(at * 1e6),
            "uncertainty_ns": 20_000,
        }

    video(folder / "screen.mov", shown)
    samples, missing, lasted = gaze(folder / "gaze" / "gaze.h5", rng, shown, device0)
    summary = {
        "n_samples": samples,
        "n_missing": missing,
        "missing_pct": 100 * missing / samples,
        "effective_rate_hz": 60.0,
        "duration_s": lasted,
        "status": "complete",
        "n_unsaved": 0,
    }
    save("gaze/recording_meta.json", {"device": DEVICE, "clock_start": clock(0)})
    save("gaze/clock_end.json", clock(SECONDS))
    save("gaze/summary.json", summary)
    ids = {"participant": who, "session": which}
    save(
        "metadata.json",
        {
            "schema": 1,
            **ids,
            "created_unix_ms": began,
            "ended_unix_ms": began + SECONDS * 1000,
            "simulated": "synthetic",
            "capture": {"gaze": "tobii", "video": "1080p"},
            "viewing_distance_cm": 65.0,
            "display_px": list(SIZE),
            "device": DEVICE,
            "config": {
                "quality": {
                    "max_accuracy_deg": 1.0,
                    "max_data_loss_pct": 20.0,
                    "max_drift_ms": 5.0,
                    "foreground_stale_s": 30.0,
                }
            },
            "flash_start_ns": [clock(FLASH + i / 10)["wall_ns"] for i in range(6)],
            "flash_end_ns": [clock(SECONDS - 3 + i / 10)["wall_ns"] for i in range(6)],
            "gaze_summary": summary,
        },
    )
    for name, at in (("calibration.json", -60), ("validation_post.json", SECONDS + 30)):
        eyes = {
            side: {
                "accuracy_deg": round(rng.uniform(0.35, 0.7), 2),
                "precision_rms_s2s_deg": 0.1,
                "precision_std_deg": 0.1,
                "data_loss_pct": 0.0,
            }
            for side in ("left", "right")
        }
        save(
            name,
            {
                **ids,
                **eyes,
                "timestamp_unix_ms": began + at * 1000,
                "device": DEVICE,
                "viewing_distance_cm": 65.0,
                "display": {"name": "Display", "width_mm": 597.0, "height_mm": 336.0, "scale": 1.0},
                "settings": {"simulated": True, "source": "synthetic", "max_accuracy_deg": 1.0},
                "targets": [],
                "attempts": 1,
                "accepted": True,
            },
        )
    (folder / "foreground.jsonl").write_text(
        "".join(
            json.dumps({"unix_ms": began + int(at * 1000), "app_name": APPS[part][0], "bundle_id": APPS[part][1]})
            + "\n"
            for part, since, until in PARTS
            for at in np.arange(since, until, 10.0)
        )
    )
    plan = STUDY["plan"]
    save(
        "studygaze-study.json",
        {
            **ids,
            "studyName": STUDY["name"],
            "plan": plan,
            "condition": condition,
            "taskId": topic,
            "role": "participant",
            "requested": {"browser": False, "replay": False, "codegrits": False, "gaze": "tobii"},
        },
    )
    lines = []
    for survey in plan["surveys"]:
        given = answers[2:] if survey["id"] == "results" else answers[:2]
        lines.append(
            {
                "v": 6,
                "source": "studytrace-questionnaires",
                "seq": len(lines),
                "ts": f"2026-12-21T{8 + n // 2:02}:{15 * (n % 2) + 5:02}:00.000Z",
                "type": "survey_response",
                "participantId": who,
                "sessionId": f"{who}-{which}",
                "payload": {
                    "instrumentId": survey["id"],
                    "instrumentVersion": survey["version"],
                    "instrumentHash": survey["sha256"],
                    "timing": survey["timing"],
                    "responses": {item["id"]: value for item, value in zip(survey["items"], given, strict=True)},
                    **({} if survey["id"] == "results" else {"msToComplete": 21_000, "score": None}),
                },
            }
        )
    (folder / "questionnaires.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    for step in ("timeline", "fixations", "replay"):  # the recorder's own steps after a recording
        subprocess.run(
            [sys.executable, "-m", "studytrace.cli", step, who, which, "--root", OUT],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    replay = folder / "derived" / "gaze-replay.mp4"
    subprocess.run([*FFMPEG, "-i", replay, *SMALL, folder / "small.mp4"], check=True)
    (folder / "small.mp4").replace(replay)


if __name__ == "__main__":
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    shutil.copyfile(MADE / "study.json", OUT / "study.json")
    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda n: session(n, *SESSIONS[n]), range(len(SESSIONS))))
