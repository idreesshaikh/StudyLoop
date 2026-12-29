"""Start, stop, monitor and recover a recording session.

``start_session`` checks disk space and the participant monitor, creates the session folder (never over existing data),
shows the start flash, starts the gaze recorder and the foreground logger as separate processes and waits until gaze is
really on disk. ``stop_session`` shows the end flash (if it fails, the recorders are stopped anyway), stops the processes
and can be re-run after a failure.
``recover_session`` rebuilds ``gaze.h5`` from the chunks after a crash. ``gaze_status`` says whether gaze is still arriving.

Screen capture is started and stopped with the session.
"""

import hashlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import Config, QualityConfig
from .events import EventLog
from .foreground import currently_off_display, off_display_seconds
from .gaze_recorder import (
    AWAY_S,
    absence_warnings,
    absences,
    consolidate,
    early_end_warnings,
    outage_warnings,
    stopped_early,
    summarize_chunks,
)
from .paths import VIDEO_NAMES, create_session_dir, validate_ids
from .storage import write_json
from .versions import software_versions

_POLL_S = 0.05  # how often `studytrace start` looks for the first gaze chunk


class InsufficientDiskError(RuntimeError):
    """Not enough free disk space to start a recording."""


class RecorderNotReady(RuntimeError):
    """No gaze reached the disk in time (recorder died, tracker unplugged, or tracker not streaming)."""


@dataclass
class SessionServices:
    """Everything that touches the outside world, so tests can replace it."""

    spawn: Callable  # (argv: list, log_path: Path, on_spawn: callable) -> pid
    terminate: Callable  # (pid: int, timeout_s: float) -> bool (True = exited on SIGTERM)
    flash: Callable  # (display_index: int) -> list of wall-clock ns, one per transition
    is_alive: Callable  # (pid: int) -> bool
    free_bytes: Callable  # (path: Path) -> int
    now_ms: Callable  # () -> int
    display: Callable  # (cfg: Config) -> (index, width_px, height_px) of the participant monitor
    start_screen: Callable | None = None  # (session_dir, display_index, timeout) -> pid
    prepare_calibration: Callable | None = (
        None  # (session_dir, cfg) -> provenance dict: put the calibration on the tracker
    )
    check_calibration: Callable | None = None  # (session_dir, cfg) -> {"sha256", "bytes", "matches"}: still the same?
    check_codegrits: Callable | None = None
    start_codegrits: Callable | None = None
    stop_codegrits: Callable | None = None
    keep_awake: Callable | None = None  # (pids: list) -> None: no sleep of the Mac or its displays while they run
    codegrits_memory: Callable | None = None  # () -> (live, limit) bytes of IntelliJ's heap, or None
    codegrits_ide: Callable | None = None  # () -> bundle id of the IDE CodeGRITS runs in, "" when unknown
    codegrits_rate: Callable | None = None  # () -> gaze samples a second CodeGRITS records, or None


@dataclass
class SessionHandle:
    session_dir: Path
    participant: str
    session: str
    start_unix_ms: int
    codegrits_minutes: int | None = None  # how much CodeGRITS gaze IntelliJ's heap holds, when the bridge can say


@dataclass
class SessionSummary:
    session_dir: Path
    gaze: dict
    codegrits_runs: list
    warnings: list = field(default_factory=list)
    recovered: bool = False


# ---- real implementations of the services (process control is POSIX: macOS, Linux) ---------


def _require_posix() -> None:
    if os.name != "posix":
        raise NotImplementedError(
            "process control is implemented for POSIX systems (macOS, Linux) only: "
            "adapt _spawn_process, _is_alive and _terminate_process in session.py"
        )


def _spawn_process(argv: list, log_path: Path, on_spawn=None) -> int:
    _require_posix()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
    if on_spawn is not None:
        try:
            on_spawn(proc.pid)
        except BaseException:
            _terminate_process(proc.pid, 10)
            raise
    return proc.pid


def _keep_awake(pids: list) -> None:
    """A session that runs for hours must not be cut by sleep: macOS's ``caffeinate`` holds the Mac and its
    displays awake until each recorder exits, whoever started the session (StudyGaze holds its own as well)."""
    if not shutil.which("caffeinate"):
        return
    for pid in pids:
        subprocess.Popen(
            ["caffeinate", "-dims", "-w", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def _is_alive(pid: int) -> bool:
    """True only for a live studytrace process: not gone, and not a recycled pid that now belongs to an
    unrelated program (after a crash a stale pid in session.json can be reused). A zombie's command line
    is empty in ``ps``, so it counts as gone too."""
    _require_posix()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # exists but belongs to another user: the command check below decides
    command = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    return " -m studytrace." in command


def _group_members(pgid: int) -> list[tuple[int, str]] | None:
    """Non-zombie members of ``pgid``, or ``None`` when ``ps`` cannot answer.

    A process-group leader can exit while its recorder children continue. Looking only at the leader therefore
    reports a false successful stop. ``ps`` also lets us ignore zombies, which have no running work left to stop.
    """
    try:
        result = subprocess.run(["ps", "-axo", "pid=,pgid=,stat=,command="], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    members = []
    for line in result.stdout.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 3:
            continue
        try:
            member_pid, member_pgid = int(fields[0]), int(fields[1])
        except ValueError:
            continue
        if member_pgid != pgid or fields[2].startswith("Z"):
            continue
        members.append((member_pid, fields[3] if len(fields) > 3 else ""))
    return members


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # macOS can return EPERM for a group containing a zombie. The process table is authoritative here:
        # zombies have no running work and must not keep the termination loop alive forever.
        pass
    members = _group_members(pgid)
    # If ps is unavailable, killpg(0) is the best available liveness check. Do not mistake it for a successful stop.
    return True if members is None else bool(members)


def _pid_free_or_zombie(pid: int) -> bool:
    """No live process holds ``pid``: it is free, or held only by a zombie that has not been reaped."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass  # exists but belongs to another user: ps decides
    stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return not stat or stat.startswith("Z")


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass


def _running(pid: int) -> bool:
    """Anything of this recorder still running: a member of its process group, or the recorder itself."""
    return _group_alive(pid) or _is_alive(pid)


def _terminate_process(pid: int, timeout_s: float) -> bool:
    """Stop one recorder and every process it started.

    ``_spawn_process`` makes each recorder the leader of its own process group. Only the recorder gets SIGTERM:
    it stops its own children the way they need (the screen recorder lets its encoder write the last fragment).
    Children still running once their recorder has gone get SIGINT, on which screencapture and FFmpeg finish
    their files. Whatever is left at the deadline is killed with the whole group, so no child keeps recording
    after a stop.

    ``True``: everything exited without SIGKILL. ``False``: SIGKILL was needed and nothing is left. Raises when
    something is still running after SIGKILL; the caller keeps the session state for a safe retry.
    """
    _require_posix()
    if _is_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        interrupted = False
    else:
        if not _group_alive(pid):
            return True
        # POSIX never reuses a process ID while a process group with that ID still has members, so a group whose
        # leader pid is free (or a zombie) holds children our recorder left behind. A live process holding the pid
        # is a stranger that recycled it after our group ended: its group is not ours to signal.
        if not _pid_free_or_zombie(pid):
            return True
        _signal_group(pid, signal.SIGINT)
        interrupted = True
    deadline = time.monotonic() + timeout_s
    while _running(pid):
        if time.monotonic() >= deadline:
            break
        if not interrupted and not _is_alive(pid):
            _signal_group(pid, signal.SIGINT)  # the recorder exited but left children running: stop them as it would
            interrupted = True
        time.sleep(0.1)
    else:
        return True
    _signal_group(pid, signal.SIGKILL)
    if _is_alive(pid):  # a recorder that leads no group of its own
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    kill_deadline = time.monotonic() + max(1.0, min(timeout_s, 5.0))
    while _running(pid):
        if time.monotonic() >= kill_deadline:
            raise RuntimeError(
                f"process group {pid} is still running after SIGKILL; session state was kept for a safe retry"
            )
        time.sleep(0.05)
    return False


def _free_bytes(path: Path) -> int:
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def _display(cfg: Config) -> tuple:
    from .device import list_displays, participant_display

    displays = list_displays()
    target = participant_display(displays, cfg)
    return displays.index(target), target.width_px, target.height_px


def _flash(display_index: int) -> list:
    from . import macos
    from .sync import MARKER_PATTERN

    return macos.show_flash_marker(display_index, MARKER_PATTERN)


def _start_screen(
    session_dir: Path, display_index: int, timeout_s: float, *, quality="1080p", segment_seconds=15
) -> int:
    out, ready = session_dir / "screen.mov", session_dir / "logs" / "screen.ready"
    if any((session_dir / name).exists() for name in VIDEO_NAMES):
        raise FileExistsError("a screen recording already exists in this session")
    ready.unlink(missing_ok=True)
    pid = _spawn_process(
        [
            sys.executable,
            "-m",
            "studytrace.screen_recorder",
            "--display",
            str(display_index + 1),
            "--out",
            str(out),
            "--ready",
            str(ready),
            "--quality",
            quality,
            "--segment-seconds",
            str(segment_seconds),
            "--defer-finalization",
        ],
        session_dir / "logs" / "screen.log",
        on_spawn=lambda pid: _persist_pid(session_dir, "screen", pid),
    )
    deadline = time.monotonic() + timeout_s
    while not ready.exists():
        if not _is_alive(pid) or time.monotonic() >= deadline:
            _terminate_process(pid, 10)
            raise RecorderNotReady(
                f"screen recording did not start; check Screen Recording permission and {session_dir / 'logs' / 'screen.log'}"
            )
        time.sleep(_POLL_S)
    return pid


def _prepare_calibration(session_dir: Path, cfg: Config, *, displays=None, run=None) -> dict:
    """Refuse a calibration that cannot be trusted, put it back on the tracker if something reset it, and say which it is."""
    from .calibration import _check_display_area
    from .device import area_tolerance_mm, expected_area_mm, list_displays, participant_display
    from .tracker_calibration import load_session_calibration, run_tool

    saved = load_session_calibration(session_dir)
    if not saved.accepted:
        raise RuntimeError("the session calibration did not pass the quality limits; recalibrate before starting")
    stored = _read_json(session_dir / "calibration.json")["device"]["display_area_mm"]
    expected = expected_area_mm(participant_display((displays or list_displays)(), cfg), cfg)
    _check_display_area(stored, expected, area_tolerance_mm(cfg))
    ensured = (run or run_tool)(["ensure", "--blob", str(saved.file)], cfg.quality.ready_timeout_s)
    return {**ensured, "accepted": saved.accepted}


def _check_calibration(session_dir: Path, cfg: Config, *, run=None) -> dict:
    from .tracker_calibration import load_session_calibration, run_tool

    saved = load_session_calibration(session_dir)
    return (run or run_tool)(["check", "--sha256", saved.sha256], cfg.quality.stop_timeout_s)


def default_services() -> SessionServices:
    from . import simulator
    from .codegrits_control import change_tracking, check_ready, hosting_ide, ide_memory

    simulated = simulator.active() is not None
    return SessionServices(
        spawn=_spawn_process,
        terminate=_terminate_process,
        flash=_flash,
        is_alive=_is_alive,
        free_bytes=_free_bytes,
        now_ms=lambda: time.time_ns() // 1_000_000,
        display=_display,
        start_screen=_start_screen,
        prepare_calibration=simulator.prepare_calibration if simulated else _prepare_calibration,
        check_calibration=simulator.check_calibration if simulated else _check_calibration,
        check_codegrits=check_ready,
        start_codegrits=lambda cfg: change_tracking("start"),
        stop_codegrits=lambda cfg: change_tracking("stop"),
        keep_awake=_keep_awake,
        codegrits_memory=ide_memory,
        codegrits_ide=hosting_ide,
        codegrits_rate=_codegrits_rate,
    )


def _codegrits_rate() -> float | None:
    from .codegrits_io import find_plugin_config, read_codegrits_settings

    path = find_plugin_config()
    try:
        return read_codegrits_settings(path).sample_freq if path else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ---- helpers -------------------------------------------------------------------------------


def _write_json(path: Path, data: dict, overwrite: bool = False) -> None:
    write_json(path, data, overwrite=overwrite)


def _persist_pid(session_dir: Path, name: str, pid: int) -> None:
    state_file = Path(session_dir) / "session.json"
    state = _read_json(state_file)
    state.setdefault("pids", {})[name] = pid
    _write_json(state_file, state, overwrite=True)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _last_line(path: Path, limit: int = 300) -> str:
    """The last line a process wrote to its log, usually the error that stopped it ('' if there is none)."""
    try:
        with open(path, "rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 4096))
            lines = log.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    last = next((line.strip() for line in reversed(lines) if line.strip()), "")
    return last if len(last) <= limit else last[: limit - 1] + "…"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy_file_atomically(src: Path, dest: Path) -> None:
    """Copy one archive member without leaving a partial file at its final name."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as output, Path(src).open("rb") as source:
            shutil.copyfileobj(source, output, length=1 << 20)
            output.flush()
            os.fsync(output.fileno())
        shutil.copystat(src, tmp)
        try:
            os.link(tmp, dest)  # no overwrite if a previous session already has this file
        except FileExistsError:
            pass
        try:
            dir_fd = os.open(dest.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        tmp.unlink(missing_ok=True)


def _archive_codegrits(session_dir: Path, cfg: Config, start_ms: int, end_ms: int) -> list:
    """Copy every CodeGRITS run of this session into ``codegrits_raw/`` with a sha256 manifest.

    Re-runnable: missing files are copied, files already there must be identical to the original (otherwise nothing
    is trusted or overwritten and an error is raised). The originals are never touched.
    """
    from .codegrits_io import find_codegrits_runs  # pandas: too slow to load for every status check

    runs = find_codegrits_runs(cfg.codegrits.output_root, start_ms, end_ms, int(cfg.codegrits.start_lead_s * 1000))
    raw = session_dir / "codegrits_raw"
    raw.mkdir(exist_ok=True)
    manifest = {}
    for run in runs:
        for src in sorted(p for p in run.rglob("*") if p.is_file()):
            rel = src.relative_to(run)
            copied = raw / run.name / rel
            if not copied.exists():
                _copy_file_atomically(src, copied)
            digest = _sha256(src)
            if _sha256(copied) != digest:
                raise FileExistsError(f"{copied} differs from the original {src}: refusing to overwrite or trust it")
            manifest[f"{run.name}/{rel.as_posix()}"] = digest
    if runs:
        _write_json(raw / "manifest.json", manifest, overwrite=True)
    return [r.name for r in runs]


def import_codegrits(session_dir: Path, cfg: Config) -> tuple[list, list[str]]:
    """Import completed CodeGRITS output after the session has ended: the runs, and what is wrong with them."""
    session_dir = Path(session_dir)
    if (session_dir / "session.json").exists():
        raise RuntimeError("stop StudyTrace session before importing CodeGRITS output")
    meta = _read_json(session_dir / "metadata.json")
    if "ended_unix_ms" not in meta:
        raise RuntimeError("session end time is missing; cannot identify overlapping CodeGRITS runs")
    runs = _archive_codegrits(session_dir, cfg, meta["created_unix_ms"], meta["ended_unix_ms"])
    meta["codegrits_runs"] = runs
    _write_json(session_dir / "metadata.json", meta, overwrite=True)
    alignment_file = session_dir / "derived" / "alignment_report.json"
    alignment_file.unlink(missing_ok=True)  # imported data may differ from the stream measured earlier
    warnings: list[str] = []
    _align_or_warn(session_dir, cfg, runs, warnings)
    _write_session_timeline(session_dir, cfg)
    return runs, warnings


def _write_session_timeline(session_dir: Path, cfg: Config) -> None:
    """Write CodeGRITS and foreground data as a separate CSV, never as a video overlay."""
    from .timeline import build_timeline

    build_timeline(session_dir, cfg.codegrits.ide_bundle_id, cfg.quality.foreground_stale_s)


def _align_codegrits(session_dir: Path, cfg: Config) -> dict | None:
    """Measure CodeGRITS/gaze clock offset when both streams are available."""
    if not list((Path(session_dir) / "codegrits_raw").glob("*/eye_tracking.xml")):
        return None
    from .align import cross_stream_offset

    return cross_stream_offset(session_dir, cfg.quality, overwrite=True)


def _align_or_warn(session_dir: Path, cfg: Config, runs: list, warnings: list[str]) -> None:
    try:
        alignment = _align_codegrits(session_dir, cfg)
        aligned = alignment is None or alignment["within_tolerance"]
    except Exception:  # `studytrace align` says why
        aligned = not runs
    if not aligned:
        from .codegrits_io import NOT_ALIGNED

        warnings.append(NOT_ALIGNED)


def _wait_for_codegrits_output(root: Path, start_ms: int, timeout_s: float, end_ms: int | None = None) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        candidates = (
            [
                p
                for p in root.iterdir()
                if p.is_dir()
                and p.name.isdigit()
                and int(p.name) >= start_ms
                and (end_ms is None or int(p.name) <= end_ms)
            ]
            if root.exists()
            else []
        )
        all_complete = bool(candidates)
        for run in candidates:
            for name, ending in (("ide_tracking.xml", b"</ide_tracking>"), ("eye_tracking.xml", b"</eye_tracking>")):
                try:
                    with (run / name).open("rb") as f:
                        f.seek(0, os.SEEK_END)
                        f.seek(max(0, f.tell() - 512))
                        all_complete = all_complete and f.read().rstrip().endswith(ending)
                except OSError:
                    all_complete = False
        if all_complete:
            return
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    raise RuntimeError(
        "CodeGRITS did not save both tracking files; inspect the JetBrains IDE and retry studytrace stop"
    )


def _stop_codegrits_during_recovery(state: dict, cfg: Config, end_ms: int, services: SessionServices) -> bool:
    """Stop an interrupted CodeGRITS start; wait for files only when a run actually exists."""
    from .codegrits_io import find_codegrits_runs  # pandas: too slow to load for every status check

    if services.stop_codegrits is None:
        raise RuntimeError("CodeGRITS control is unavailable; session remains open for recovery")
    services.stop_codegrits(cfg)
    if state.get("codegrits_start_pending"):
        runs = find_codegrits_runs(
            cfg.codegrits.output_root,
            state["start_unix_ms"],
            end_ms,
            int(cfg.codegrits.start_lead_s * 1000),
        )
        if not runs:
            return False
    _wait_for_codegrits_output(cfg.codegrits.output_root, state["start_unix_ms"], cfg.quality.stop_timeout_s, end_ms)
    return True


def _gaze_summary(gaze_dir: Path, recovered: bool = False) -> dict:
    summary_file = gaze_dir / "summary.json"
    if summary_file.exists() and not recovered:
        try:
            summary = _read_json(summary_file)
            rebuilt = summarize_chunks(gaze_dir, status="recovered")
            if isinstance(summary, dict) and summary.get("n_samples") == rebuilt.n_samples:
                return summary
        except (OSError, ValueError, TypeError):
            pass  # a torn summary is rebuilt from the durable chunks below
    return asdict(summarize_chunks(gaze_dir, status="recovered"))


def _saved_flash(session_dir: Path, name: str) -> list | None:
    """Recover a durable flash marker if its metadata update was interrupted."""
    path = Path(session_dir) / "events.jsonl"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("name") != name:
                continue
            payload = json.loads(row.get("note", ""))
            samples = payload.get("flash_ns")
            if isinstance(samples, list) and len(samples) == 6 and all(isinstance(v, int) for v in samples):
                return samples
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return None


def _session_metadata(session_dir: Path, state: dict) -> tuple[dict, list[str]]:
    """Load metadata or retain the damaged file and rebuild only recoverable fields."""
    path = Path(session_dir) / "metadata.json"
    try:
        meta = _read_json(path)
        if not isinstance(meta, dict):
            raise ValueError("metadata must be an object")
        return meta, []
    except (OSError, ValueError, TypeError) as exc:
        warnings = [
            f"session metadata was unreadable ({type(exc).__name__}); restored only session IDs, start time and saved flashes"
        ]
        backup = path.with_name("metadata.corrupt.json")
        if path.exists() and not backup.exists():
            try:
                _copy_file_atomically(path, backup)
            except OSError as backup_exc:
                warnings.append(f"the damaged metadata could not be preserved ({backup_exc})")
        meta = {
            "schema": 1,
            "participant": state.get("participant", ""),
            "session": state.get("session", ""),
            "created_unix_ms": state.get("start_unix_ms"),
            "metadata_rebuilt": True,
        }
        start_flash = _saved_flash(session_dir, "SYNC_MARKER_START")
        if start_flash is not None:
            meta["flash_start_ns"] = start_flash
        return meta, warnings


# ---- start / stop / recover / status -------------------------------------------------------


def _has_session_output(session_dir: Path, cfg: Config, start_ms: int, end_ms: int) -> bool:
    from .codegrits_io import find_codegrits_runs  # pandas: too slow to load for every status check

    if (session_dir / "video_chunks").exists():
        return True
    gaze = session_dir / "gaze"
    if (gaze / "gaze.h5").is_file() or any(gaze.glob("chunk_*.npz")):
        return True
    if any((session_dir / name).is_file() and (session_dir / name).stat().st_size for name in VIDEO_NAMES):
        return True
    foreground = session_dir / "foreground.jsonl"
    if foreground.is_file() and foreground.stat().st_size:
        return True
    try:
        return bool(
            find_codegrits_runs(
                cfg.codegrits.output_root,
                start_ms,
                end_ms,
                int(cfg.codegrits.start_lead_s * 1000),
            )
        )
    except Exception:
        return True  # uncertain output is preserved for recovery rather than deleted


def _wait_for_browser():
    """Electron owns Chrome. A failed or abandoned handshake must never signal readiness."""
    print("STUDYGAZE_ARM_BROWSER", flush=True)
    if not select.select([sys.stdin], [], [], 75)[0] or sys.stdin.readline().strip() != "BROWSER_READY":
        raise RuntimeError("Chrome capture could not start. Check the extension and the selected tab.")


def start_session(
    participant: str,
    session: str,
    cfg: Config,
    viewing_distance_cm: float,
    *,
    root: Path,
    with_codegrits: bool = False,
    services: SessionServices | None = None,
) -> SessionHandle:
    services = services or default_services()
    root = Path(root)
    if cfg.capture.gaze != "none":
        from .calibration import _validate_distance

        viewing_distance_cm = _validate_distance(viewing_distance_cm, required=True)
    free = services.free_bytes(root)
    if free < cfg.quality.min_free_gb * 1e9:
        raise InsufficientDiskError(
            f"only {free / 1e9:.1f} GB free; at least {cfg.quality.min_free_gb:g} GB is required to start "
            "a session (free up space or use another drive)"
        )
    display_index, width_px, height_px = services.display(cfg)  # fails here, before anything exists or runs
    rate_hz, ide = None, ""
    if cfg.capture.gaze == "tobii":
        from . import simulator

        validate_ids(participant, session)
        if simulator.active():
            simulator.keep_apart(root)
        rate_hz = _session_rate(cfg, root / participant / session)
    if with_codegrits:
        if cfg.capture.gaze != "tobii":
            raise ValueError("CodeGRITS requires Tobii")
        if not all((services.check_codegrits, services.start_codegrits, services.stop_codegrits)):
            raise RuntimeError("CodeGRITS control is unavailable")
        services.check_codegrits(cfg)
        _check_codegrits_rate(rate_hz, services)
        ide = services.codegrits_ide() if services.codegrits_ide else ""
    session_dir = create_session_dir(root, participant, session, allow_calibration_only=True)
    capture = cfg.capture
    calibration = None
    if capture.gaze == "tobii" and services.prepare_calibration:
        calibration = services.prepare_calibration(session_dir, cfg)
    public_settings = {**asdict(capture), "agents": capture.agents}
    public_settings.pop("agent_project")
    public_settings.pop("agent_logs")
    plugins = {"capture": public_settings, "vscode_enabled": capture.vscode, "agents_enabled": capture.agents}
    from . import simulator

    if capture.gaze == "tobii" and simulator.active():
        plugins["simulated"] = simulator.label()  # in session.json and metadata.json: never participant data
    start_ms = services.now_ms()
    gaze_dir, logs = session_dir / "gaze", session_dir / "logs"
    metadata_file, events_file = session_dir / "metadata.json", session_dir / "events.jsonl"
    state_file = session_dir / "session.json"
    created = [
        metadata_file,
        events_file,
        session_dir / "foreground.jsonl",
        session_dir / "ide_layout.jsonl",
        session_dir / "suggestions.jsonl",
        session_dir / "windows.jsonl",
    ]
    pids: dict = {}
    state = {
        **plugins,
        "participant": participant,
        "session": session,
        "pids": pids,
        "start_unix_ms": start_ms,
        "gaze_hz": rate_hz,  # the Tobii rate the recorder holds (None: the tracker's own); sets its stop timeout
        "codegrits_started": False,
        "startup_in_progress": True,
        "agent_project": capture.agent_project,
        "agent_logs": list(capture.agent_logs),
    }

    def record_pid(name: str, pid: int) -> None:
        pids[name] = pid
        state["pids"] = dict(pids)
        _write_json(state_file, state, overwrite=True)

    try:
        # Persist recovery coordinates before launching anything that can outlive this process.
        _write_json(state_file, state)
        _write_json(
            metadata_file,
            {
                "schema": 1,
                "participant": participant,
                "session": session,
                "created_unix_ms": start_ms,
                **plugins,
                "viewing_distance_cm": viewing_distance_cm if capture.gaze != "none" else None,
                "display_px": [width_px, height_px],
                "config": {
                    "display": {
                        "name": cfg.display.name,
                        "width_mm": cfg.display.width_mm,
                        "height_mm": cfg.display.height_mm,
                    },
                    "quality": {k: getattr(cfg.quality, k) for k in cfg.quality.__dataclass_fields__},
                    "ide_bundle_id": cfg.codegrits.ide_bundle_id,
                },
                "software_versions": software_versions(),
                "codegrits_enabled": with_codegrits,
                **({"ide": ide} if ide else {}),  # where CodeGRITS runs; config.toml's id is only the fallback
                **({"calibration": calibration} if calibration else {}),
            },
        )
        if services.start_screen is not None:
            opts = (
                dict(quality=capture.video, segment_seconds=capture.segment_seconds)
                if services.start_screen is _start_screen
                else {}
            )
            pid = services.start_screen(session_dir, display_index, cfg.quality.ready_timeout_s, **opts)
            record_pid("screen", pid)
        if os.environ.get("STUDYGAZE_ARM_BROWSER") == "1":
            _wait_for_browser()
            if "screen" in pids and not services.is_alive(pids["screen"]):
                raise RecorderNotReady("Screen recorder stopped while waiting for Chrome.")
        flash_ns = services.flash(display_index)
        EventLog(events_file).log("SYNC_MARKER_START", json.dumps({"flash_ns": flash_ns}))
        meta = _read_json(metadata_file)
        meta["flash_start_ns"] = flash_ns
        _write_json(metadata_file, meta, overwrite=True)
        if capture.gaze != "none":
            services.spawn(
                [
                    sys.executable,
                    "-m",
                    "studytrace.recorder_main",
                    "--out",
                    str(gaze_dir),
                    "--flush-interval",
                    str(cfg.quality.flush_interval_s),
                    *(["--gaze-rate", str(round(rate_hz))] if rate_hz else []),
                ],
                logs / "recorder.log",
                on_spawn=lambda pid: record_pid("recorder", pid),
            )
        services.spawn(
            [
                sys.executable,
                "-m",
                "studytrace.foreground",
                "--out",
                str(session_dir / "foreground.jsonl"),
                "--poll-hz",
                str(cfg.quality.foreground_poll_hz),
                "--heartbeat-s",
                str(cfg.quality.foreground_heartbeat_s),
                "--display-name",
                cfg.display.name,
                "--windows",
                str(session_dir / "windows.jsonl"),
                *(  # where IntelliJ's panels were, and its inline suggestions, from the bridge that starts CodeGRITS
                    [
                        "--ide-bundle",
                        ide or cfg.codegrits.ide_bundle_id,
                        "--ide-layout",
                        str(session_dir / "ide_layout.jsonl"),
                        "--suggestions",
                        str(session_dir / "suggestions.jsonl"),
                    ]
                    if with_codegrits and (ide or cfg.codegrits.ide_bundle_id)
                    else []
                ),
            ],
            logs / "foreground.log",
            on_spawn=lambda pid: record_pid("foreground", pid),
        )
        deadline = time.monotonic() + cfg.quality.ready_timeout_s
        while capture.gaze != "none" and not any(
            gaze_dir.glob("chunk_*.npz")
        ):  # ready = gaze has reached the disk, not "the process started"
            if not services.is_alive(pids["recorder"]):
                reason = _last_line(logs / "recorder.log")
                raise RecorderNotReady(
                    f"the gaze recorder exited while starting{f' ({reason})' if reason else ''}; "
                    f"see {logs / 'recorder.log'}"
                )
            if time.monotonic() >= deadline:
                raise RecorderNotReady(
                    f"no gaze reached the disk within {cfg.quality.ready_timeout_s:g} s (is the tracker connected and "
                    f"streaming?); see {logs / 'recorder.log'}"
                )
            time.sleep(_POLL_S)
        if with_codegrits:
            # Record stop intent before asking IntelliJ to start; recovery's stop is idempotent.
            state["codegrits_started"] = True
            state["codegrits_start_pending"] = True
            _write_json(state_file, state, overwrite=True)
            services.start_codegrits(cfg)
            state["codegrits_start_pending"] = False
            try:
                room = _codegrits_room(services, rate_hz)
            except Exception:
                room = None  # a heap reading is advice, never a reason to fail the start
            if room:
                state["codegrits_memory"] = room
        if os.environ.get("STUDYGAZE_ARM_BROWSER") == "1":
            meta = _read_json(metadata_file)
            meta["recorders_ready_unix_ms"] = services.now_ms()
            _write_json(metadata_file, meta, overwrite=True)
        state["startup_in_progress"] = False
        _write_json(state_file, state, overwrite=True)
        if services.keep_awake is not None:
            try:
                services.keep_awake(list(pids.values()))
            except OSError:
                pass  # recording goes on; only sleep is no longer held off
    except BaseException as exc:
        cleanup_errors = []
        latest = _read_json(state_file) if state_file.exists() else {}
        latest.update(state)  # includes a PID even when its durable write was the failing operation
        latest["pids"] = {**latest.get("pids", {}), **pids}
        if latest.get("codegrits_started"):
            try:
                services.stop_codegrits(cfg)
            except Exception as cleanup_error:
                cleanup_errors.append(f"could not stop CodeGRITS: {cleanup_error}")
        for pid in reversed(list(latest.get("pids", {}).values())):
            try:
                services.terminate(pid, cfg.quality.stop_timeout_s)
                if services.is_alive(pid):
                    cleanup_errors.append(f"process {pid} is still running")
            except Exception as cleanup_error:
                cleanup_errors.append(f"could not stop process {pid}: {cleanup_error}")

        end_ms = services.now_ms()
        preserve = _has_session_output(session_dir, cfg, start_ms, end_ms) or bool(cleanup_errors)
        if preserve:
            latest.update(
                {
                    "startup_failed": True,
                    "startup_in_progress": False,
                    "startup_error": type(exc).__name__,
                    "failed_unix_ms": end_ms,
                }
            )
            _write_json(state_file, latest, overwrite=True)
            if metadata_file.exists():
                meta = _read_json(metadata_file)
                meta.update({"startup_failed": True, "ended_unix_ms": end_ms})
                _write_json(metadata_file, meta, overwrite=True)
            print(
                f"WARNING: partial session data was preserved in {session_dir}; after checking processes, "
                "run `studytrace recover` for this participant and session.",
                file=sys.stderr,
            )
            for problem in cleanup_errors:
                print(f"WARNING: {problem}", file=sys.stderr)
        else:
            for path in created:
                path.unlink(missing_ok=True)
            state_file.unlink(missing_ok=True)
            for name in ("recording_meta.json", "summary.json", "status.json"):
                (gaze_dir / name).unlink(missing_ok=True)
            for name in VIDEO_NAMES:
                path = session_dir / name
                if path.is_file() and not path.stat().st_size:
                    path.unlink()
        raise
    room = state.get("codegrits_memory") or {}
    return SessionHandle(session_dir, participant, session, start_ms, room.get("minutes_at_start"))


def _finish_video(session_dir, state, meta, warnings):
    from .screen_recorder import finalize_segments
    from .simulator import marked_simulated

    if marked_simulated(state, meta):
        meta["simulated"] = state.get("simulated") or meta.get("simulated") or True
    for key in ("capture", "agents_enabled", "vscode_enabled"):
        if key in state:
            meta.setdefault(key, state[key])
    folder = session_dir / "video_chunks"
    if (
        folder.exists()
        and not any(folder.glob("*.m4s"))
        and not (session_dir / "screen.mov").exists()
        and not (folder / "progress.json").exists()
        and not (folder / "complete.json").exists()
    ):
        warnings.append("The screen video is missing")
    elif folder.exists():
        finalize_segments(session_dir)
        if (session_dir / "video_chunks" / "unverified.json").exists():
            warnings.append(
                "screen.mov could not be checked against its video checkpoints, so they are kept. "
                "See video_chunks/unverified.json."
            )
    return meta.get("capture", {}).get("gaze", "tobii")


def stop_session(session_dir: Path, cfg: Config, *, services: SessionServices | None = None) -> SessionSummary:
    """Stop a running session. Safe to run again after a failure: every step skips what is already done."""
    services = services or default_services()
    session_dir = Path(session_dir)
    state_file = session_dir / "session.json"
    if not state_file.exists():
        raise FileNotFoundError(f"no running session in {session_dir}; after a crash use `studytrace recover` instead")
    state = _read_json(state_file)
    metadata_file = session_dir / "metadata.json"
    if not (state.get("end_flash_attempted") or _stop_began(metadata_file)) and not _alive(state, services):
        # A crash, not a stop: flashing now and taking now as the end would misdate the session.
        raise RuntimeError("the session's processes have exited; use `studytrace recover` to save what was recorded")
    meta, warnings = _session_metadata(session_dir, state)
    if "flash_end_ns" not in meta:
        flash_ns = _saved_flash(session_dir, "SYNC_MARKER_END")
        if flash_ns is not None:
            meta["flash_end_ns"] = flash_ns
        elif not state.get("end_flash_attempted"):  # never on a stopped recording
            # Persist the at-most-once intent before showing the flash. This prevents a retry from
            # flashing after its video recorder has already stopped.
            state["end_flash_attempted"] = True
            screen_pid = state.get("pids", {}).get("screen")
            try:
                _write_json(state_file, state, overwrite=True)
                if screen_pid is None or services.is_alive(screen_pid):
                    flash_ns = services.flash(services.display(cfg)[0])
                    EventLog(session_dir / "events.jsonl").log("SYNC_MARKER_END", json.dumps({"flash_ns": flash_ns}))
                    meta["flash_end_ns"] = flash_ns
                    _write_json(metadata_file, meta, overwrite=True)
            except Exception:
                pass  # whatever happens to the flash, the recorders must be stopped below
    end_ms = services.now_ms()
    if "ended_unix_ms" not in meta:
        meta["ended_unix_ms"] = end_ms
        try:
            _write_json(metadata_file, meta, overwrite=True)
        except OSError as exc:
            warnings.append(f"the session end time could not be saved before stopping ({exc})")
    else:
        end_ms = meta["ended_unix_ms"]
    clean = {}
    still_running = []
    for name, pid in state["pids"].items():
        try:
            timeout_s = _recorder_timeout(cfg, state, end_ms) if name == "recorder" else cfg.quality.stop_timeout_s
            clean[name] = services.terminate(pid, timeout_s)
        except Exception as exc:
            still_running.append(f"{name}: stop failed ({exc})")
            continue
        try:
            if services.is_alive(pid):
                still_running.append(f"{name}: process {pid} is still running")
        except Exception as exc:
            still_running.append(f"{name}: process state could not be checked ({exc})")
    if still_running:
        raise RuntimeError(
            "could not confirm every recorder stopped; session state was kept for a safe retry: "
            + "; ".join(still_running)
        )
    if state.get("codegrits_started"):
        if services.stop_codegrits is None:
            raise RuntimeError("CodeGRITS control is unavailable; session remains open for recovery")
        services.stop_codegrits(cfg)
        _wait_for_codegrits_output(
            cfg.codegrits.output_root, state["start_unix_ms"], cfg.quality.stop_timeout_s, end_ms
        )
    provider = _finish_video(session_dir, state, meta, warnings)
    if "calibration" in meta and provider != "none":
        if "calibration_end" not in meta and services.check_calibration is not None:
            try:
                if meta.get("simulated"):
                    from . import simulator

                    meta["calibration_end"] = simulator.check_calibration(session_dir, cfg)
                else:
                    from . import simulator

                    if services.check_calibration is simulator.check_calibration:
                        raise RuntimeError("Reopen in hardware mode to check a real calibration")
                    meta["calibration_end"] = services.check_calibration(session_dir, cfg)
            except Exception as exc:  # the recorders are stopped; a failing check must not keep the session open
                warnings.append(f"the tracker's calibration could not be checked at the end of the session ({exc})")
            else:
                _write_json(metadata_file, meta, overwrite=True)  # saved at once: a re-run must not check again
        end = meta.get("calibration_end")
        if end is not None and not end["matches"]:
            warnings.append(
                "the tracker's calibration changed during the session: gaze may have been recorded with another "
                "calibration than the one validated; do not use this session without inspecting it"
            )
    if not clean.get("screen", True):
        warnings.append("The screen recorder didn't stop by itself: the video may lack its last seconds")
    gaze_dir = session_dir / "gaze"
    if not (gaze_dir / "gaze.h5").exists() and list(gaze_dir.glob("chunk_*.npz")):
        consolidate(gaze_dir)
    gaze = {"status": "disabled"} if provider == "none" else _gaze_summary(gaze_dir)
    if provider != "none":
        warnings.extend(early_end_warnings(gaze_dir, end_ms))
    warnings.extend(outage_warnings(gaze_dir))
    warnings.extend(absence_warnings(gaze_dir))
    if gaze.get("missing_pct", 0) > cfg.quality.max_data_loss_pct:
        at_desk = _loss_at_desk(gaze_dir)
        warnings.append(
            f"{gaze['missing_pct']:.1f}% of gaze samples have neither eye valid"
            + (f" ({at_desk:.1f}% leaving out the minutes without eyes)" if at_desk is not None else "")
            + f", over the {cfg.quality.max_data_loss_pct:g}% limit"
        )
    off_display_s = off_display_seconds(
        session_dir / "foreground.jsonl", end_ms, cfg.quality.foreground_heartbeat_s * 1500
    )
    if off_display_s is not None and off_display_s >= 60:
        warnings.append(
            f"the app in front was on another display for {off_display_s / 60:.1f} min, where the eye tracker cannot "
            "see gaze; keep study windows on the participant display"
        )
    runs = (
        _archive_codegrits(session_dir, cfg, state["start_unix_ms"], end_ms) if state.get("codegrits_started") else []
    )
    if state.get("codegrits_started") and not runs:
        warnings.append("CodeGRITS's files are missing")
    if not any((session_dir / n).is_file() and (session_dir / n).stat().st_size > 0 for n in VIDEO_NAMES):
        warnings.append("The screen video is missing")
    meta.update({"ended_unix_ms": end_ms, "gaze_summary": gaze, "codegrits_runs": runs})
    warnings.extend(video_warnings(session_dir, meta))
    recording_meta = gaze_dir / "recording_meta.json"
    if recording_meta.exists():
        meta["device"] = _read_json(recording_meta).get("device")
    _write_json(metadata_file, meta, overwrite=True)
    _align_or_warn(session_dir, cfg, runs, warnings)
    _import_agents(session_dir, state, warnings)
    _import_activitywatch(session_dir, state, warnings)
    try:
        from .plugins import plugin_warnings

        _write_session_timeline(session_dir, cfg)
        warnings.extend(plugin_warnings(session_dir))
    except Exception as exc:
        warnings.append(f"the session timeline could not be verified ({exc})")
    state_file.unlink()  # last: until here a re-run can finish the job
    return SessionSummary(session_dir, gaze, runs, _without_paths(warnings, session_dir))


def _import_agents(session_dir: Path, state: dict, warnings: list) -> None:
    """Import the coding-agent logs of the recording window into agent/, when a folder was chosen for them."""
    capture = state.get("capture") or {}
    if state.get("agent_project"):
        from .agent_transcripts import write_session

        try:
            write_session(
                session_dir,
                state["agent_project"],
                capture.get("agent_content", "metadata-only"),
                logs=state.get("agent_logs") or (),
                keep_raw=bool(capture.get("agent_keep_raw")),
            )
        except Exception as exc:
            warnings.append(
                f"agent conversations could not be imported ({exc}); run `studytrace agent-transcripts` on this session"
            )


def _import_activitywatch(session_dir: Path, state: dict, warnings: list) -> None:
    """Import ActivityWatch's record of the recording window into activitywatch/, when the import is on."""
    content = (state.get("capture") or {}).get("activitywatch")
    if not content:
        return
    from .activitywatch import import_session

    try:
        _, _, problems = import_session(session_dir, content=content, stopping=True)
        warnings.extend(f"ActivityWatch: {problem}" for problem in problems)
    except Exception as exc:
        warnings.append(
            f"ActivityWatch could not be imported ({exc}); run `studytrace activitywatch "
            f"{session_dir.parent.name} {session_dir.name}` once it answers"
        )


def _stop_began(metadata_file: Path) -> bool:
    """Whether an earlier stop already saved the session's end (so this is a retry, not a crash)."""
    try:
        return bool(_read_json(metadata_file).get("ended_unix_ms"))
    except (OSError, ValueError, AttributeError):
        return False


def _alive(state: dict, services: SessionServices) -> list[str]:
    """The session's processes that are still running."""
    return [name for name, pid in (state.get("pids") or {}).items() if services.is_alive(pid)]


# What the session's own processes write while it records: the newest of these dates an interrupted session's end.
_LIVE_DATA = (
    "gaze/chunk_*.npz",
    "gaze/status.json",
    "foreground.jsonl",
    "ide_layout.jsonl",
    "suggestions.jsonl",
    "windows.jsonl",
    "events.jsonl",
    "video_chunks/*",
    "logs/*",
)


def _last_data_ms(session_dir: Path, state: dict) -> int | None:
    start = state.get("start_unix_ms") or 0
    stamps = [
        round(path.stat().st_mtime * 1000)
        for pattern in _LIVE_DATA
        for path in session_dir.glob(pattern)
        if path.is_file() and not path.is_symlink()
    ]
    return max((stamp for stamp in stamps if stamp >= start), default=None)


def recover_session(session_dir: Path, cfg: Config, *, services: SessionServices | None = None) -> SessionSummary:
    services = services or default_services()
    session_dir = Path(session_dir)
    state_file = session_dir / "session.json"
    if not state_file.exists():
        raise FileNotFoundError(f"{state_file} not found: nothing to recover")
    state = _read_json(state_file)
    alive = _alive(state, services)
    if alive:
        raise RuntimeError(f"session processes are still running ({', '.join(alive)}); use `studytrace stop`")
    last_data = _last_data_ms(session_dir, state)  # before recovery writes anything
    meta, warnings = _session_metadata(session_dir, state)
    provider = _finish_video(session_dir, state, meta, warnings)
    meta_file = session_dir / "metadata.json"
    end_ms = meta.get("ended_unix_ms")
    if not end_ms:
        # Never the time of recovery, which can be days later: it would stretch the session and the windows of
        # everything imported for it. With no data at all, nothing was recorded after the start.
        end_ms = min(last_data or state.get("start_unix_ms") or services.now_ms(), services.now_ms())
    if "flash_end_ns" not in meta:
        saved_flash = _saved_flash(session_dir, "SYNC_MARKER_END")
        if saved_flash is not None:
            meta["flash_end_ns"] = saved_flash
    warnings.append(RECOVERED)
    if state.get("codegrits_started"):
        if not _stop_codegrits_during_recovery(state, cfg, end_ms, services):
            warnings.append("CodeGRITS produced no complete run during the interrupted start.")
    gaze_dir = session_dir / "gaze"
    if not (gaze_dir / "gaze.h5").exists() and list(gaze_dir.glob("chunk_*.npz")):
        consolidate(gaze_dir)
    gaze = (
        {"status": "disabled"}
        if provider == "none"
        else _gaze_summary(gaze_dir, recovered=not (gaze_dir / "summary.json").exists())
    )
    if provider != "none" and not gaze.get("n_samples"):
        warnings.append("No gaze samples were saved")
    elif provider != "none":
        warnings.extend(early_end_warnings(gaze_dir, end_ms))
    warnings.extend(outage_warnings(gaze_dir))
    warnings.extend(absence_warnings(gaze_dir))
    runs = (
        _archive_codegrits(session_dir, cfg, state["start_unix_ms"], end_ms) if state.get("codegrits_started") else []
    )
    meta.update(
        {
            "participant": meta.get("participant", state.get("participant", "")),
            "session": meta.get("session", state.get("session", "")),
            "created_unix_ms": meta.get("created_unix_ms", state["start_unix_ms"]),
            "recovered": True,
            "ended_unix_ms": end_ms,
            "gaze_summary": gaze,
            "codegrits_runs": runs,
        }
    )
    warnings.extend(video_warnings(session_dir, meta))
    _write_json(meta_file, meta, overwrite=True)
    _import_agents(session_dir, state, warnings)
    _import_activitywatch(session_dir, state, warnings)
    _align_or_warn(session_dir, cfg, runs, warnings)
    try:
        from .plugins import plugin_warnings

        _write_session_timeline(session_dir, cfg)
        warnings.extend(plugin_warnings(session_dir))
    except Exception as exc:
        warnings.append(f"the session timeline could not be verified ({exc})")
    state_file.unlink()
    return SessionSummary(session_dir, gaze, runs, _without_paths(warnings, session_dir), recovered=True)


def _recorder_timeout(cfg: Config, state: dict, end_ms: int) -> float:
    """How long stop waits for the gaze recorder: the configured time plus twice its merge into gaze.h5 as measured on
    an M4 Mac (11 s for 8 hours at 60 Hz, about 8 s an hour at 1200 Hz), so a long session at a high rate is not
    killed while it merges."""
    hours = max(0.0, (end_ms - state.get("start_unix_ms", end_ms)) / 3_600_000)
    rate = state.get("gaze_hz") or 60.0
    return cfg.quality.stop_timeout_s + hours * (2.0 + 16.0 * rate / 1200)


def _without_paths(warnings: list, session_dir: Path) -> list:
    """The warnings, each once, with no absolute path in them (an error's text often holds one): StudyGaze keeps them in the
    session folder, which is shared with the data. Files in the session folder are named relative to it, and the
    home folder is written ~."""
    folders = sorted({str(session_dir), str(Path(session_dir).resolve())}, key=len, reverse=True)
    home = str(Path.home())

    def clean(text: str) -> str:
        for folder in folders:
            text = text.replace(folder + os.sep, "").replace(folder, ".")
        return text.replace(home + os.sep, "~" + os.sep) if home != os.sep else text

    return list(dict.fromkeys(clean(str(warning)) for warning in warnings))


# CodeGRITS 0.3.3 keeps every gaze sample of a run in IntelliJ's heap, as DOM elements without whitespace, until tracking
# stops and writes them out (its EyeTracker and XMLWriter classes). P44's 160,416 samples rebuilt that way on
# IntelliJ's own JDK (25.0.2, measured 12-24) took 1,482 bytes a sample off code and 2,822 on code, where each sample
# also carries its location and syntax tree. The projection takes the larger, so a warning comes early rather than
# late: at 60 Hz a 2 GB heap (IntelliJ's default here) then holds at most about 3 hours, less what IntelliJ itself uses.
CODEGRITS_BYTES_PER_SAMPLE = 2822
CODEGRITS_HEAP_FULL = 0.9  # past this share of its limit the JVM mostly collects garbage, then fails
CODEGRITS_WARN_MINUTES = 30


def codegrits_minutes_left(live: int, limit: int, bytes_per_s: float) -> int:
    return max(0, int((CODEGRITS_HEAP_FULL * limit - live) / bytes_per_s // 60))


def _session_rate(cfg: Config, folder: Path) -> float | None:
    """The rate a Tobii session records at: the rate chosen, else the rate it was calibrated at (None: unknown).

    The recorder holds the tracker at this rate for the whole session, also after the tracker lost power and came
    back at its own default. A chosen rate must be the one the session was calibrated at, so that the accuracy and
    precision reported for the session were measured at the rate it recorded."""
    try:
        calibrated = json.loads((folder / "calibration.json").read_text(encoding="utf-8"))["device"]["frequency_hz"]
    except (OSError, ValueError, KeyError, TypeError):
        calibrated = None
    if isinstance(calibrated, bool) or not isinstance(calibrated, (int, float)) or not 0 < calibrated <= 2000:
        calibrated = None
    chosen = cfg.capture.gaze_rate_hz
    if chosen and calibrated and round(calibrated) != chosen:
        raise ValueError(
            f"This session was calibrated at {calibrated:g} Hz but is set to record at {chosen} Hz. Calibrate it again "
            f"at {chosen} Hz, so that its accuracy and precision are measured at the rate it records."
        )
    return float(chosen) if chosen else calibrated and float(calibrated)


def _check_codegrits_rate(session_hz: float | None, services: SessionServices) -> None:
    """CodeGRITS sets the tracker's rate when it starts, and a Tobii tracker runs at one rate for every program.
    Refuse a session whose own rate differs, rather than let CodeGRITS change it mid-session."""
    asked = services.codegrits_rate() if services.codegrits_rate else None
    if asked and session_hz and round(asked) != round(session_hz):
        raise ValueError(
            f"CodeGRITS is set to record at {asked:g} Hz, but this session records at {session_hz:g} Hz. A Tobii "
            "tracker runs at one rate for every program, so CodeGRITS would change it during the session. Set "
            f"CodeGRITS's sample frequency to {session_hz:g} Hz in its settings, or calibrate the session at "
            f"{asked:g} Hz."
        )


def _codegrits_room(services: SessionServices, session_hz: float | None = None) -> dict | None:
    """IntelliJ's heap limit and how fast CodeGRITS fills it, kept for the health check."""
    reading = services.codegrits_memory() if services.codegrits_memory else None
    if not reading:
        return None
    live, limit = reading
    # CodeGRITS records at its own sample frequency (it sets the tracker to it); 60 Hz is the Pro Spark's only rate.
    rate = (services.codegrits_rate() if services.codegrits_rate else None) or session_hz or 60.0
    bytes_per_s = CODEGRITS_BYTES_PER_SAMPLE * rate
    return {
        "limit_bytes": limit,
        "bytes_per_s": bytes_per_s,
        "minutes_at_start": codegrits_minutes_left(live, limit, bytes_per_s),
    }


DISK_RESERVE = 1e9  # bytes kept free after the video is saved
DISK_WARN_MINUTES = 30
DISK_RATE_AFTER_S = 120  # the first minutes say little about the video's data rate


def disk_minutes_left(free: int, staged: int, elapsed_ms: int) -> int | None:
    """Minutes of recording until stopping could no longer save the video, or None before the rate is known.

    The video grows by its rate r while it records, and saving it at stop copies it once more, so after t more
    seconds a stop needs ``staged + r*t`` bytes on top of the ``r*t`` already spent: t = (free - staged - reserve)/2r.
    """
    if staged <= 0 or elapsed_ms < DISK_RATE_AFTER_S * 1000:
        return None
    rate = staged / (elapsed_ms / 1000)
    return max(0, int((free - staged - DISK_RESERVE) / (2 * rate) // 60))


def count_minutes(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} minute" + ("" if rest == 1 else "s")
    return f"{hours} h {rest:02d} min"


def _loss_at_desk(gaze_dir: Path) -> float | None:
    """Data loss leaving out the absences (the one running at the stop included), for the stop's warning; None without
    absences or on any read problem."""
    from .gaze_io import loss_outside

    spans = [
        (row["from_system_us"], row["to_system_us"])
        for row in absences(gaze_dir, until_stop=True)
        if isinstance(row.get("from_system_us"), int) and isinstance(row.get("to_system_us"), int)
    ]
    try:
        result = loss_outside(gaze_dir / "gaze.h5", spans) if spans and (gaze_dir / "gaze.h5").is_file() else None
    except (OSError, ValueError):
        return None
    return result["missing_pct"] if result else None


# What went wrong in a recording, in the words `studytrace audit` and StudyGaze use for it too.
NO_END_FLASH = "The flash at the end wasn't recorded: the video is matched with the gaze by its start alone"
RECOVERED = "The recording was interrupted and recovered: look through it before you use it"
START_AGAIN = "Stop, and record the rest as a new session."


def video_warnings(session_dir: Path, meta: dict) -> list[str]:
    """What the video lacks at its end. A recorder that stopped early missed the flash too, which then isn't said as well."""
    from .video_chunks import movie_seconds

    video = next((session_dir / name for name in VIDEO_NAMES if (session_dir / name).is_file()), None)
    seconds = movie_seconds(video) if video else None
    if seconds is not None and meta.get("ended_unix_ms") and meta.get("created_unix_ms"):
        early = stopped_early("screen", "video", (meta["ended_unix_ms"] - meta["created_unix_ms"]) / 1000 - seconds)
        if early:
            return early
    return [] if meta.get("flash_end_ns") or meta.get("recovered") else [NO_END_FLASH]


def _gaze_problems(status: dict | None, now: int, quality: QualityConfig) -> list[str]:
    """What is wrong with the gaze right now: of several things with one cause only the cause."""

    def quiet(stamp) -> bool:
        return not isinstance(stamp, (int, float)) or (now - stamp) / 1000 > quality.recorder_stale_s

    if status is None:
        return ["The gaze recorder has not reported yet."]
    if quiet(heartbeat := status.get("unix_ms")):
        since = f" for {(now - heartbeat) / 1000:.0f} s" if isinstance(heartbeat, (int, float)) else ""
        return [
            f"The gaze recorder has not reported{since}. If it stays silent, stop and record the rest as a new session."
        ]
    problems = [str(status["calibration_problem"])] if status.get("calibration_problem") else []
    if status.get("n_unsaved"):
        problems.append(f"{status['n_unsaved']} gaze samples are not reaching the disk. {START_AGAIN}")
    if status.get("lost"):
        return [*problems, "The eye tracker is disconnected. Check its cable and power: it reconnects by itself."]
    if quiet(status.get("last_samples_unix_ms")):
        return [*problems, "No gaze is arriving. Check the eye tracker's cable and power."]
    limit, recent, absent = quality.max_data_loss_pct, status.get("recent_loss_pct"), status.get("eyes_absent_s")
    if isinstance(absent, (float, int)) and absent >= AWAY_S:
        return [
            *problems,
            f"No eyes in view for {absent / 60:.0f} min. If the participant left the desk, check the accuracy when "
            "they are back.",
        ]
    if isinstance(recent, (float, int)) and recent > limit:
        return [*problems, f"{recent:.0f}% of the gaze is being lost right now. Check how the participant sits."]
    saved, missing = status.get("n_samples_saved"), status.get("n_missing")
    away = status.get("away") if isinstance(status.get("away"), dict) else {}
    out, out_missing = away.get("n_samples"), away.get("n_missing")
    at_desk = isinstance(out, int) and isinstance(out_missing, int) and out > 0
    if at_desk and isinstance(saved, int) and isinstance(missing, int):  # a break is not lost gaze
        saved, missing = saved - out, missing - out_missing
    if isinstance(saved, int) and saved > 0 and isinstance(missing, int) and (loss := 100 * missing / saved) > limit:
        apart = ", leaving out the minutes without eyes" if at_desk else ""
        problems.append(f"{loss:.0f}% of the gaze was lost so far{apart}. The limit is {limit:g}%.")
    return problems


def gaze_status(session_dir: Path, cfg: Config, *, services: SessionServices | None = None) -> dict:
    """Is gaze still arriving and being saved? ``{"ok": bool, "problems": [...], ...}`` from the recorder's heartbeat."""
    services = services or default_services()
    session_dir = Path(session_dir)
    state_file, status_file = session_dir / "session.json", session_dir / "gaze" / "status.json"
    if not state_file.exists():
        return {"ok": False, "problems": ["no running session"]}
    problems = []
    state = _read_json(state_file)
    pids = state.get("pids", {})
    recorder_pid, screen_pid = pids.get("recorder"), pids.get("screen")
    checkpoint_dir = session_dir / "video_chunks"
    staged = 0
    for checkpoint in checkpoint_dir.glob("*.m4s"):
        try:
            staged += checkpoint.stat().st_size
        except FileNotFoundError:
            pass  # The screen supervisor can finish publishing during a health check.
    now = services.now_ms()
    free = services.free_bytes(session_dir)
    started = state.get("start_unix_ms")
    minutes_left = disk_minutes_left(free, staged, now - started if isinstance(started, int) else 0)
    if free < staged + DISK_RESERVE:
        problems.append("Low disk space. Stop now: saving the video needs as much space again as it has used.")
    elif minutes_left is not None and minutes_left < DISK_WARN_MINUTES:
        left = f"about {count_minutes(minutes_left)}" if minutes_left else "less than a minute"
        problems.append(f"Room on disk for {left} more recording. Stop by then or free space.")
    elif minutes_left is None and free < cfg.quality.min_free_gb * 1e9:
        problems.append("Low disk space. Stop soon to leave space for video finalization.")
    screen_stopped = screen_pid is not None and not services.is_alive(screen_pid)
    apps_stopped = pids.get("foreground") and not services.is_alive(pids["foreground"])
    if not state.get("startup_in_progress") and not state.get("end_flash_attempted"):

        def stale_file(path, grace):
            try:
                stamp = path.stat().st_mtime * 1000
            except FileNotFoundError:
                stamp = state.get("start_unix_ms", now)
            return now - stamp > grace * 1000

        if pids.get("foreground") and stale_file(
            session_dir / "foreground.jsonl", cfg.quality.foreground_heartbeat_s * 2 + 5
        ):
            apps_stopped = True
        elif currently_off_display(session_dir / "foreground.jsonl", now, cfg.quality.foreground_heartbeat_s * 1500):
            problems.append("The window in front is on another display. Move it to the recorded one.")
        if (
            screen_pid
            and checkpoint_dir.exists()
            and stale_file(checkpoint_dir / "progress.json", state.get("capture", {}).get("segment_seconds", 15) + 15)
        ):
            screen_stopped = True
        room = state.get("codegrits_memory")
        rate = room.get("bytes_per_s") if isinstance(room, dict) else None
        try:
            reading = (
                services.codegrits_memory() if services.codegrits_memory and isinstance(rate, (int, float)) else None
            )
        except Exception:
            reading = None
        if reading and rate > 0:
            left = codegrits_minutes_left(*reading, rate)
            if not left:
                problems.append(
                    "The JetBrains IDE's memory is nearly full. CodeGRITS keeps its gaze there until the session stops: "
                    "stop now to save it."
                )
            elif left < CODEGRITS_WARN_MINUTES:
                problems.append(
                    f"CodeGRITS will fill the JetBrains IDE's memory in about {count_minutes(left)}. "
                    "Stop the session by then to save its gaze."
                )
        if (
            state.get("vscode_enabled")
            and now - state.get("start_unix_ms", now) > 15000
            and not (session_dir / "vscode/events.jsonl").is_file()
        ):
            problems.append(
                "VS Code has not joined. Choose Start there, or run StudyCode: Follow a StudyGaze or StudyTrace Recording."
            )
    if screen_stopped:
        problems.append(f"The screen video is no longer saved. {START_AGAIN}")
    if apps_stopped:
        problems.append("Which app is in front is no longer recorded, so looks can't be told apart by app.")
    exited = not _alive(state, services)
    if state.get("capture", {}).get("gaze") == "none":
        return {
            "ok": not problems,
            "problems": problems,
            "n_samples_saved": None,
            "exited": exited,
            "disk_minutes_left": minutes_left,
        }
    try:
        status = _read_json(status_file)
    except (OSError, ValueError, TypeError):
        status = None
    status = status if isinstance(status, dict) else None
    if recorder_pid is None or not services.is_alive(recorder_pid):
        problems.append(f"Gaze is no longer recorded. {START_AGAIN}")
    else:
        problems += _gaze_problems(status, services.now_ms(), cfg.quality)
    saved = status.get("n_samples_saved", 0) if status is not None else 0
    away = status.get("away") if status is not None and isinstance(status.get("away"), dict) else None
    return {
        "ok": not problems,
        "problems": problems,
        "n_samples_saved": saved,
        "exited": exited,
        "disk_minutes_left": minutes_left,
        "away": away,
    }
