"""Study configuration from ``config.toml``.

Every threshold, timeout and device-specific value lives in the file StudyTrace comes with and nowhere else: the code
has no defaults, so a key missing there is an error. A study's own file only has to say what it changes, and so keeps
working when a later StudyTrace adds a value.
"""

from dataclasses import MISSING, dataclass, fields, replace
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


# Beside this module once installed, at the top of the project in a checkout and in StudyGaze.
SHIPPED = next(
    path
    for path in (Path(__file__).with_name("config.toml"), Path(__file__).resolve().parents[2] / "config.toml")
    if path.is_file()
)

TITTA_GREY = (128, 128, 128)  # PsychoPy's default window colour, which Titta calibrates on: "#808080"


def relative_luminance(rgb) -> float:
    """WCAG 2.2's relative luminance of an sRGB colour given as three 0-255 values."""
    linear = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def background_rgb(text: str) -> tuple[int, int, int] | None:
    """The calibration background as 0-255 values, or None for Titta's grey. A pupil-based tracker reports gaze
    shifted when the pupil changes size, so calibrating at the task's brightness is recommended (Culemann et al.,
    2026, doi:10.3758/s13428-025-02912-y). Titta writes some of its instructions in white whatever its settings say
    (``Tobii._show_validation_screen``), so no colour lighter than its own grey is allowed."""
    if text == "":
        return None
    digits = text[1:] if isinstance(text, str) and len(text) == 7 and text[0] == "#" else ""
    if not digits or any(c not in "0123456789abcdefABCDEF" for c in digits):
        raise ValueError('calibration_background must be a colour like "#1E1F22", or empty for grey')
    rgb = (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
    if relative_luminance(rgb) > relative_luminance(TITTA_GREY):
        raise ValueError(
            f"calibration_background {text} is lighter than Titta's grey (#808080), and Titta writes some of its "
            "instructions in white: leave it empty for a light editor theme"
        )
    return rgb


@dataclass(frozen=True)
class DisplayConfig:
    name: str = ""  # part of the participant monitor's name; empty = the main display
    width_mm: float | None = None  # measured visible width/height; empty = what the display reports (approximate)
    height_mm: float | None = None
    # The colour behind the calibration and validation targets, as "#RRGGBB": the editor's background, so the pupil
    # has the size it has during the task. Empty = Titta's grey. No lighter than that grey.
    calibration_background: str = ""

    def __post_init__(self):
        background_rgb(self.calibration_background)


@dataclass(frozen=True)
class QualityConfig:
    max_accuracy_deg: float  # recalibrate above this mean accuracy
    max_data_loss_pct: float  # recalibrate above this validation data loss
    max_calibration_attempts: int
    display_tolerance_mm: float  # allowed difference between the tracker's stored display area and the screen
    reported_size_tolerance_mm: float  # the same, when the size is the display's own (approximate) report
    max_gap_ms: float  # never draw gaze across a tracking gap longer than this
    max_drift_ms: float  # flag the clock map when the device/wall offset moves more than this
    max_stream_offset_ms: float  # tolerated offset between the recorder's and CodeGRITS's gaze timestamps
    max_marker_mismatch_ms: float  # allowed difference between the flashes' spacing in the video and on the wall clock
    max_aspect_mismatch: float  # allowed relative difference between the video's and the display's aspect ratio
    marker_edge_search_s: float  # look for the start/end flash in this much of the video's beginning/end
    flush_interval_s: float  # the gaze recorder writes a chunk (and its status) this often
    recorder_stale_s: float  # `studytrace status` reports the recorder as dead/stalled after this long without news
    ready_timeout_s: float  # how long `studytrace start` waits for the first gaze chunk
    stop_timeout_s: float  # how long `studytrace stop` waits for the recorder to finish writing
    min_free_gb: float  # refuse to start a session below this much free disk
    foreground_poll_hz: float
    foreground_heartbeat_s: float
    foreground_stale_s: float  # a foreground reading older than this no longer proves which app was in front


@dataclass(frozen=True)
class CodegritsConfig:
    output_root: Path  # CodeGRITS "data output path"; relative paths are relative to config.toml
    start_lead_s: float  # a CodeGRITS run may have been started this long before the session
    ide_bundle_id: str = ""  # the IDE for CodeGRITS runs started by hand; otherwise the recorder finds it itself


@dataclass(frozen=True)
class CaptureConfig:
    """Optional section for compatibility with existing study folders."""

    gaze: str = "tobii"
    # Tobii sampling rate in Hz. 0 keeps the rate Titta sets for the tracker's model when it calibrates
    # (Spark and Nano 60, Fusion 120, Spectrum 600).
    gaze_rate_hz: int = 0
    video: str = "1080p"
    segment_seconds: int = 15
    vscode: bool = False
    # Folder participants run coding agents in (Claude Code, Codex). After stop, their conversations from the recording
    # window are imported into agent/. Empty: off. agent_content: metadata-only, redacted or full (StudyLoop's
    # agent-capture policies); model reasoning is never exported. agent_logs: more folders holding agent logs, besides
    # ~/.claude, ~/.codex, $CLAUDE_CONFIG_DIR and $CODEX_HOME. agent_keep_raw: also copy the raw logs into the session,
    # only with the participant's consent.
    agent_project: str = ""
    agent_content: str = "metadata-only"
    agent_logs: tuple = ()
    agent_keep_raw: bool = False
    # Import ActivityWatch's record of the session at stop, keeping text as metadata-only, redacted or full. Empty: off.
    activitywatch: str = ""

    def __post_init__(self):
        if self.video not in ("720p", "1080p", "native"):
            raise ValueError("Video must be 720p, 1080p or native")
        if type(self.segment_seconds) is not int or not 1 <= self.segment_seconds <= 300:
            raise ValueError("Checkpoint interval must be 1–300 whole seconds")
        if self.gaze not in ("none", "tobii"):
            raise ValueError("Unknown gaze provider")
        if type(self.gaze_rate_hz) is not int or not 0 <= self.gaze_rate_hz <= 2000:
            raise ValueError("gaze_rate_hz must be 0 (the model's rate) or a whole number of Hz the tracker offers")
        if not isinstance(self.vscode, bool):
            raise ValueError("vscode must be true or false")
        if not isinstance(self.agent_project, str):
            raise ValueError("agent_project must be a folder path")
        if not isinstance(self.agent_logs, (list, tuple)) or not all(isinstance(x, str) for x in self.agent_logs):
            raise ValueError("agent_logs must be a list of folder paths")
        object.__setattr__(self, "agent_logs", tuple(self.agent_logs))
        if not isinstance(self.agent_keep_raw, bool):
            raise ValueError("agent_keep_raw must be true or false")
        if self.agent_content not in ("metadata-only", "redacted", "full"):
            raise ValueError("agent_content must be metadata-only, redacted or full")
        if self.activitywatch not in ("", "metadata-only", "redacted", "full"):
            raise ValueError("activitywatch must be metadata-only, redacted, full or empty")

    @property
    def agents(self) -> bool:
        return bool(self.agent_project)


@dataclass(frozen=True)
class Config:
    display: DisplayConfig
    quality: QualityConfig
    codegrits: CodegritsConfig
    capture: CaptureConfig = CaptureConfig()


def _section(cls, name: str, raw: dict):
    unknown = set(raw) - {f.name for f in fields(cls)}
    if unknown:
        raise ValueError(f"config.toml [{name}]: unknown keys {sorted(unknown)}")
    missing = [f.name for f in fields(cls) if f.default is MISSING and f.name not in raw]
    if missing:
        raise ValueError(f"config.toml [{name}]: missing keys {missing}")
    return cls(**raw)


def load_config(path: Path | None = None) -> Config:
    """StudyTrace's own values, changed by the file at ``path``. Folders in it are relative to that file, or without
    one to the current folder."""
    raw = tomllib.loads(SHIPPED.read_text(encoding="utf-8"))
    folder = Path.cwd()
    if path is not None:
        folder = Path(path).resolve().parent
        for section, values in tomllib.loads(Path(path).read_text(encoding="utf-8")).items():
            raw[section] = {**raw.get(section, {}), **values}
    codegrits = dict(raw.get("codegrits", {}))
    if "output_root" in codegrits:
        out = Path(codegrits["output_root"])
        codegrits["output_root"] = out if out.is_absolute() else folder / out
    capture = dict(raw.get("capture", {}))
    if capture.get("agent_project"):
        project = Path(capture["agent_project"]).expanduser()
        capture["agent_project"] = str(project if project.is_absolute() else folder / project)
    return Config(
        display=_section(DisplayConfig, "display", raw.get("display", {})),
        quality=_section(QualityConfig, "quality", raw.get("quality", {})),
        codegrits=_section(CodegritsConfig, "codegrits", codegrits),
        capture=_section(CaptureConfig, "capture", capture),
    )


def capture_args(parser):
    import argparse

    parser.add_argument("--gaze", choices=["tobii", "none"])
    parser.add_argument("--gaze-rate", dest="gaze_rate_hz", type=int, metavar="HZ", help="Tobii sampling rate")
    parser.add_argument("--video-quality", dest="video", choices=["720p", "1080p", "native"])
    parser.add_argument("--segment-seconds", type=int)
    parser.add_argument("--vscode", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--agent-project", metavar="FOLDER", help="record the coding agents run in this folder")
    parser.add_argument("--agent-content", choices=["metadata-only", "redacted", "full"])


def capture_config(cfg, args):
    options = {k: getattr(args, k) for k in CaptureConfig.__dataclass_fields__ if getattr(args, k, None) is not None}
    if options.get("agent_project"):
        options["agent_project"] = str(Path(options["agent_project"]).expanduser().absolute())
    capture = replace(cfg.capture, **options)
    if capture.gaze != "tobii" and getattr(args, "codegrits", False):
        raise ValueError("CodeGRITS eye tracking requires Tobii. Disable CodeGRITS for this provider.")
    return replace(cfg, capture=capture)
