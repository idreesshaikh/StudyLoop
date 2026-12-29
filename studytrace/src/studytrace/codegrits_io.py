"""Read CodeGRITS output (ide_tracking.xml, eye_tracking.xml) and its plugin settings.

Field names come from CodeGRITS's Data Format page and from real output of this installation
(0.3.3). Line and column numbers are kept exactly as CodeGRITS writes them (zero-based).
"""

import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from array import array
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class IdeTracking:
    environment: dict
    events: pd.DataFrame  # kind, id, unix_ms, path, detail (sorted by time)


@dataclass(frozen=True)
class CodegritsSettings:
    python_interpreter: str
    ide_tracking: bool
    eye_tracking: bool
    screen_recording: bool
    output_path: str
    eye_tracker_device: int  # 0 = Mouse, 1 = Tobii (labelled "Tobii Pro Fusion" in the plugin)
    sample_freq: float | None = None  # gaze samples a second CodeGRITS asks for (its sampleFreq)


# (section, element kind, how to build the human-readable detail from the element's attributes)
NOT_ALIGNED = "CodeGRITS's gaze isn't aligned with the recorder's: its code lines may be wrong or missing"
_IDE_SECTIONS = {
    "actions": ("action", lambda a: ""),
    "typings": ("typing", lambda a: f"{a.get('character', '')} {a.get('line', '')}:{a.get('column', '')}".strip()),
    "files": ("file", lambda a: f"{a['old_path']}->{a['new_path']}" if "old_path" in a else ""),
    "mouses": ("mouse", lambda a: f"{a.get('x', '')},{a.get('y', '')}"),
    "carets": ("caret", lambda a: f"{a.get('line', '')}:{a.get('column', '')}"),
    "selections": ("selection", lambda a: f"{a.get('start_position', '')}-{a.get('end_position', '')}"),  # no text
    "visible_areas": (
        "visible_area",
        lambda a: f"{a.get('x', '')},{a.get('y', '')},{a.get('width', '')},{a.get('height', '')}",
    ),
    "archives": ("archive", lambda a: a.get("remark", "")),  # never the archived file content
}


def parse_ide_tracking(path: Path) -> IdeTracking:
    """CodeGRITS's IDE events, oldest first, read as a stream like parse_eye_tracking: mouse moves alone came to
    23,175 of P44's 26,958 events in 45.8 minutes."""
    environment = None
    times = array("q")
    texts = {"kind": [], "id": [], "path": [], "detail": []}
    kept = {}
    open_ = []  # the root, a section, an event: the elements whose end has not been read yet
    for event, el in ET.iterparse(path, events=("start", "end")):
        if event == "start":
            open_.append(el)
            continue
        open_.pop()
        if len(open_) == 1:  # a section, or the environment, has ended
            if el.tag == "environment" and environment is None:
                environment = dict(el.attrib)
            del open_[0][-1]
        elif len(open_) == 2:  # an event has ended
            if open_[1].tag in _IDE_SECTIONS:
                kind, detail = _IDE_SECTIONS[open_[1].tag]
                a = el.attrib
                times.append(int(a["timestamp"]))
                for name, value in (
                    ("kind", kind),
                    ("id", a.get("id", "")),
                    ("path", a.get("path") or a.get("new_path") or ""),
                    ("detail", detail(a)),
                ):
                    texts[name].append(kept.setdefault(value, value))
            del open_[1][-1]
    events = pd.DataFrame(
        {
            "kind": np.array(texts.pop("kind"), dtype=object),
            "id": np.array(texts.pop("id"), dtype=object),
            "unix_ms": np.frombuffer(times, dtype=np.int64),
            "path": np.array(texts.pop("path"), dtype=object),
            "detail": np.array(texts.pop("detail"), dtype=object),
        }
    )
    events = events.sort_values("unix_ms", kind="stable").reset_index(drop=True)
    return IdeTracking(environment=environment or {}, events=events)


# The innermost enclosing function, else the innermost block or class, from the element names in ast_structure's
# levels: Kotlin's PSI writes bare names (FUN), Java's writes "PsiMethod:name", so only the part before ":" is compared.
_FUNCTIONS = {"FUN", "FUNCTION", "METHOD", "LAMBDA_EXPRESSION", "PsiMethod", "PsiLambdaExpression"}
_BLOCKS = {"BLOCK", "BLOCK_EXPRESSION", "CLASS_BODY", "CLASS", "PsiClass"}
_NUMBERS = ("left_x", "left_y", "right_x", "right_y", "line", "column", "editor_y")
_TEXTS = ("path", "token", "token_type", "scope", "remark")
_FLAGS = ("left_valid", "right_valid")
_EYE_COLUMNS = [
    "unix_ms",
    "left_x",
    "left_y",
    "left_valid",
    "right_x",
    "right_y",
    "right_valid",
    "path",
    "line",
    "column",
    "editor_y",
    "token",
    "token_type",
    "scope",
    "remark",
]


def _scope(ast) -> str:
    if ast is None:
        return ""
    levels = [level.attrib.get("tag", "") for level in ast.iterfind("level")]
    for names in (_FUNCTIONS, _BLOCKS):
        for tag in levels:
            if tag.partition(":")[0] in names:
                return tag
    return ""


def parse_eye_tracking(path: Path) -> pd.DataFrame:
    """CodeGRITS's gaze samples, one row each, in the file's order. ``editor_y`` is where CodeGRITS placed the gaze in
    the editor's document, in screen points from its top: the height it turned into a line number. ``token_type`` is
    the type IntelliJ's parser gives the token (``IDENTIFIER``, ``END_OF_LINE_COMMENT``, ``WHITE_SPACE``, ...), which
    tells code from comments (Tang et al., 2024, compared time on each).

    The file is read as a stream and each sample leaves the tree once read. Numbers go into typed arrays and a string
    that repeats (a file path, a token, a remark) is kept once, so an 8-hour file (about 0.7 GB at 60 Hz, from
    P44's 68.8 MB for 45.8 minutes) is held neither as a tree nor as a list of rows.
    """
    times = array("q")
    numbers = {name: array("d") for name in _NUMBERS}
    flags = {name: bytearray() for name in _FLAGS}
    texts = {name: [] for name in _TEXTS}
    kept = {}
    open_ = []  # the elements whose end has not been read yet, innermost last
    nan = math.nan
    for event, el in ET.iterparse(path, events=("start", "end")):
        if event == "start":
            open_.append(el)
            continue
        open_.pop()
        if el.tag != "gaze":
            continue
        times.append(int(el.attrib["timestamp"]))
        for side in ("left", "right"):
            eye = el.find(f"{side}_eye")
            a = eye.attrib if eye is not None else {}
            numbers[f"{side}_x"].append(float(a.get("gaze_point_x", "nan")))
            numbers[f"{side}_y"].append(float(a.get("gaze_point_y", "nan")))
            flags[f"{side}_valid"].append(a.get("gaze_validity") == "1")
        loc, ast = el.find("location"), el.find("ast_structure")
        place = loc.attrib if loc is not None else {}
        numbers["line"].append(float(place["line"]) if "line" in place else nan)
        numbers["column"].append(float(place["column"]) if "column" in place else nan)
        numbers["editor_y"].append(float(place["y"]) if "y" in place else nan)
        for name, value in (
            ("path", place.get("path", "")),
            ("token", ast.attrib.get("token", "") if ast is not None else ""),
            (
                "token_type",
                ast.attrib.get("type", "") if ast is not None else "",
            ),  # IntelliJ's, e.g. END_OF_LINE_COMMENT
            ("scope", _scope(ast)),
            ("remark", el.attrib.get("remark", "")),
        ):
            texts[name].append(kept.setdefault(value, value))
        if open_:
            del open_[-1][-1]  # a sample that has ended is its parent's last child
    columns = {"unix_ms": np.frombuffer(times, dtype=np.int64)}
    columns |= {name: np.frombuffer(values, dtype=np.float64) for name, values in numbers.items()}
    columns |= {name: np.frombuffer(values, dtype=np.bool_) for name, values in flags.items()}
    for name in _TEXTS:
        columns[name] = np.array(texts.pop(name), dtype=object)  # each list is let go as soon as it is copied
    return pd.DataFrame({name: columns[name] for name in _EYE_COLUMNS}, copy=False)


def read_codegrits_settings(config_json: Path) -> CodegritsSettings:
    raw = json.loads(Path(config_json).read_text(encoding="utf-8"))
    boxes = raw["checkBoxes"]
    if isinstance(boxes, str):  # the plugin stores the list as a JSON string, e.g. "[true, true, false]"
        boxes = json.loads(boxes)
    ide, eye, screen = (bool(b) for b in boxes)  # dialog order: IDE Tracking, Eye Tracking, Screen Recording
    return CodegritsSettings(
        python_interpreter=raw.get("pythonInterpreter", ""),
        ide_tracking=ide,
        eye_tracking=eye,
        screen_recording=screen,
        output_path=raw.get("dataOutputPath", ""),
        eye_tracker_device=int(raw.get("eyeTrackerDevice", 0)),
        sample_freq=_positive(raw.get("sampleFreq")),
    )


def _positive(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def check_codegrits_setup(settings: CodegritsSettings, interpreter_dir: Path, output_root: Path) -> list:
    """What differs from the intended setup (empty list = fine). The intended interpreter is the one running this StudyTrace install
    (any ``python``/``python3`` in its directory); the intended output folder is ``codegrits.output_root`` from config.toml."""
    problems = []
    # Compare resolved folders, so a linked environment or output folder counts as the same place.
    configured = Path(settings.python_interpreter)
    if configured.name not in ("python", "python3", "python.exe") or os.path.realpath(
        configured.parent
    ) != os.path.realpath(interpreter_dir):
        problems.append(
            f"CodeGRITS’s Python interpreter is not StudyTrace’s own ({Path(interpreter_dir) / 'python3'}); "
            "set it in CodeGRITS's Configuration dialog."
        )
    if not settings.ide_tracking:
        problems.append("IDE Tracking is OFF in CodeGRITS (it must be ON).")
    if not settings.eye_tracking:
        problems.append("Eye Tracking is OFF in CodeGRITS (it must be ON for the rough code mapping).")
    if settings.screen_recording:
        problems.append("Screen Recording is ON in CodeGRITS (it must be OFF: the separate screen recording is used).")
    if settings.eye_tracker_device == 0:
        problems.append("CodeGRITS eye tracker device is Mouse (index 0), not the Tobii tracker.")
    if not settings.output_path or os.path.realpath(settings.output_path) != os.path.realpath(output_root):
        problems.append(f"CodeGRITS data output path is not {output_root}.")
    return problems


def jetbrains_config_dir() -> Path:
    """Where JetBrains IDEs keep their per-version settings on this operating system."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "JetBrains"
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "JetBrains"
    return Path.home() / ".config" / "JetBrains"


def find_plugin_config(jetbrains_dir: Path | None = None) -> Path | None:
    """CodeGRITS's settings file: the most recently written ``plugins/config.json`` of any JetBrains IDE."""
    candidates = list((jetbrains_dir or jetbrains_config_dir()).glob("*/plugins/config.json"))
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def find_codegrits_runs(root: Path, start_unix_ms: int, end_unix_ms: int, lead_ms: int) -> list:
    """Find runs started near the session and older runs with timestamped events during it."""
    root = Path(root)
    if not root.is_dir():
        return []

    def overlaps(run):
        for name in ("ide_tracking.xml", "eye_tracking.xml"):
            path = run / name
            if not path.is_file():
                continue
            try:
                for _, element in ET.iterparse(path, events=("end",)):
                    value = element.get("timestamp", "")
                    if value.isdigit() and start_unix_ms <= int(value) <= end_unix_ms:
                        return True
                    element.clear()
            except (ET.ParseError, OSError):
                continue  # an active run may not have finished writing its XML
        return False

    runs = [
        c
        for c in root.iterdir()
        if c.is_dir()
        and c.name.isdigit()
        and int(c.name) <= end_unix_ms
        and (int(c.name) >= start_unix_ms - lead_ms or overlaps(c))
    ]
    return sorted(runs, key=lambda c: int(c.name))


def ide_environment(ide_xml: Path) -> dict:
    """The environment that opens CodeGRITS's IDE file (IDE, project name and folder, screen size), read without the
    rest of the file; empty if it does not open with one."""
    with open(ide_xml, "rb") as source:
        for _, el in ET.iterparse(source, events=("end",)):
            return dict(el.attrib) if el.tag == "environment" else {}  # the environment comes first, or there is none
    return {}


def screen_points(ide_xml: Path) -> list | None:
    """CodeGRITS's screen size in points, ``[width, height]``, from the environment that opens its IDE file: the
    unit of ``editor_y`` (it subtracts the editor's place on the screen from gaze scaled to this size)."""
    numbers = [int(n) for n in re.findall(r"\d+", ide_environment(ide_xml).get("screen_size", ""))]
    return numbers if len(numbers) == 2 and all(numbers) else None


STRETCHES = 3000  # at most this many stretches are tried, spread over the session


def code_line_height(frame: pd.DataFrame) -> dict | None:
    """The height of a code line in screen points, from where CodeGRITS placed gaze and the line it named.

    CodeGRITS takes the line from the gaze's height in the editor's document, so within a stretch where nothing above
    it changes size, ``editor_y - line * height`` stays inside one line for the true height. The height is the one for
    which that holds in the most one-second stretches of at least three lines in one file; the rest are stretches
    where a fold, an inlay or the font changed, or gaze left the editor. CodeGRITS writes whole points, so a range of
    heights holds equally often, reaching further above the true one than below it, the less a stretch spans; its
    middle is taken. On P44, whose stretches span eight lines (median), 24.01 points held in 93% of 899 stretches, and
    23.5 or 24.5 in 58%. None with fewer than 20 stretches, or when no height holds in half of them.
    """
    if frame.empty:
        return None
    y, line = frame["editor_y"].to_numpy(dtype=float), frame["line"].to_numpy(dtype=float)
    ok = np.isfinite(y) & np.isfinite(line)
    y, line = y[ok], line[ok]
    second = frame["unix_ms"].to_numpy()[ok] // 1000
    path = frame["path"].to_numpy()[ok]
    cuts = np.flatnonzero((second[1:] != second[:-1]) | (path[1:] != path[:-1])) + 1
    stretches = [
        (a, b)
        for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(y)], strict=True)
        if b - a >= 10 and len(np.unique(line[a:b])) >= 3
    ]
    if len(stretches) < 20:
        return None
    if len(stretches) > STRETCHES:  # an 8-hour session has about 28,000
        stretches = [stretches[i] for i in np.linspace(0, len(stretches) - 1, STRETCHES).astype(int)]

    def share(heights: np.ndarray) -> np.ndarray:
        held = np.zeros(heights.size)
        for a, b in stretches:
            rest = y[a:b, None] - line[a:b, None] * heights[None, :]
            held += np.ptp(rest, axis=0) < heights
        return held / len(stretches)

    coarse = np.arange(6.0, 80.0, 0.25)
    near = coarse[np.argmax(share(coarse))]
    fine = np.arange(near - 0.5, near + 0.5, 0.01)
    shares = share(fine)
    if shares.max() < 0.5:
        return None
    top = fine[shares == shares.max()]  # the heights that hold equally often: their middle
    return {
        "height_pt": round(float(top.min() + top.max()) / 2, 2),
        "share": round(float(shares.max()), 3),
        "stretches": len(stretches),
    }


def line_degrees(code_lines: dict, area_height_mm, distance_mm) -> float | None:
    """The height of a code line in degrees at the eyes, from ``code_lines`` in the alignment report (the height in
    points and CodeGRITS's screen size in points), the height of the tracker's display area in millimetres and the
    eyes' distance to the screen in millimetres. None when any of them is missing."""
    try:
        height, points = float(code_lines["height_pt"]), float(code_lines["screen_pt"][1])
        area, distance = float(area_height_mm), float(distance_mm)
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and v > 0 for v in (height, points, area, distance)):
        return None
    return math.degrees(2 * math.atan(height * area / points / 2 / distance))
