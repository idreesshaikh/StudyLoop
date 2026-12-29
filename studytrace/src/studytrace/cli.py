"""``studytrace``: one command for the whole study procedure (``studytrace --help``).

Commands that open a window (calibrate, smoke, start) must be run from a normal Terminal window.
"""

import argparse
import os
import signal
import sys
from pathlib import Path

from . import calibration, simulator
from .align import cross_stream_offset
from .config import capture_args, capture_config, load_config
from .doctor import exit_code, render, run_doctor
from .paths import create_session_dir, validate_ids
from .replay import generate_replay, parse_color
from .session import count_minutes, gaze_status, import_codegrits, recover_session, start_session, stop_session
from .sync import MarkerNotFound

REPO = Path(__file__).resolve().parents[2]
# Where config.toml and recordings/ are unless a command says otherwise: a checkout's own folder, or the current one.
HOME = REPO if (REPO / "config.toml").is_file() else Path.cwd()


def _cfg(args):
    own = HOME / "config.toml"
    cfg = load_config(args.config or (own if own.is_file() else None))
    return capture_config(cfg, args) if hasattr(args, "gaze") else cfg


def _session(args) -> tuple:
    validate_ids(args.participant, args.session)
    root = Path(args.root) if args.root else HOME / "recordings"
    return root, root / args.participant / args.session


def cmd_doctor(args) -> int:
    checks = run_doctor(_cfg(args), Path(args.root) if args.root else HOME / "recordings", args.codegrits)
    print(render(checks), end="")
    return exit_code(checks)


def cmd_smoke(args) -> int:
    calibration.corner_smoke_test(_cfg(args), screen_index=args.screen, seconds=args.seconds)
    return 0


def cmd_calibrate(args) -> int:
    root, session_dir = _session(args)
    cfg = _cfg(args)
    if cfg.capture.gaze == "none":
        raise ValueError("Screen only does not require calibration")
    if args.name is not None:
        calibration._check_result_name(args.name)
    if args.distance is not None:
        calibration._validate_distance(args.distance)
    elif not args.validate_only:
        print("studytrace calibrate: --distance is required (the measured viewing distance in cm)", file=sys.stderr)
        raise SystemExit(2)
    if simulator.active():
        if not args.validate_only:
            simulator.keep_apart(root)
            session_dir = create_session_dir(root, args.participant, args.session, allow_calibration_only=True)
        name = args.name or ("validation_post.json" if args.validate_only else "calibration.json")
        record = simulator.calibrate(session_dir, cfg, args.distance, name)
        print(f"Simulated tracker ({simulator.label()}): accepted without a participant. Not participant data.")
    elif args.validate_only:
        record = calibration.run_validation_only(
            session_dir,
            cfg,
            name=args.name or "validation_post.json",
            viewing_distance_cm=args.distance,
            screen_index=args.screen,
        )
    else:
        session_dir = create_session_dir(root, args.participant, args.session, allow_calibration_only=True)
        record = calibration.run_calibration_and_validation(
            session_dir, cfg, args.distance, screen_index=args.screen, name=args.name or "calibration.json"
        )
    print(f"accepted={record.accepted} attempts={record.attempts}")
    standard = (record.settings or {}).get("precision") == calibration.PRECISION
    for eye, m in (("left", record.left), ("right", record.right)):
        spread = (
            f"RMS-S2S {m.precision_rms_s2s_deg:.2f} | STD {m.precision_std_deg:.2f}"
            if standard
            else "RMS-S2S and STD not measured"
        )
        print(f"  {eye:5s} accuracy {m.accuracy_deg:.2f} deg | {spread} | data loss {m.data_loss_pct:.1f}%")
    for region, acc in sorted(calibration.accuracy_by_region(record.targets).items()):
        print(f"  region {region:13s} accuracy {acc:.2f} deg")
    return 0 if record.accepted else 1


def cmd_start(args) -> int:
    root, session_dir = _session(args)
    print(
        "Starting session recording...",
        file=sys.stderr,
        flush=True,
    )
    options = {"with_codegrits": True} if args.codegrits else {}
    cfg = _cfg(args)
    if cfg.capture.gaze != "none":
        if args.distance is None:
            raise ValueError("--distance is required with gaze (the measured viewing distance in cm)")
        calibration._validate_distance(args.distance)
    handle = start_session(args.participant, args.session, cfg, args.distance, root=root, **options)
    print(f"Recording into {handle.session_dir}")
    print(f"To end it: studytrace stop {args.participant} {args.session}{f' --root {args.root}' if args.root else ''}")
    if handle.codegrits_minutes is not None:
        print(
            f"The JetBrains IDE has memory for about {count_minutes(handle.codegrits_minutes)} of CodeGRITS gaze. For a longer "
            "session, raise it under Help > Change Memory Settings and restart the IDE before starting."
        )
    return 0


def cmd_audit(args) -> int:
    from .check_capture import audit

    _, session_dir = _session(args)
    counts, issues = audit(session_dir)
    for name, count in counts.items():
        print(f"{count:,} {name}")
    for issue in issues:
        print(f"WARNING: {issue}")
    return 2 if issues else 0


def cmd_status(args) -> int:
    _, session_dir = _session(args)
    status = gaze_status(session_dir, _cfg(args))
    if status["ok"]:
        print(
            "OK: screen only"
            if status["n_samples_saved"] is None
            else f"OK: gaze is arriving; {status['n_samples_saved']} samples saved"
        )
        if status.get("disk_minutes_left") is not None:
            print(f"Room on disk for about {count_minutes(status['disk_minutes_left'])} more recording")
        return 0
    if status.get("exited"):
        print(f"The session's processes have exited: run `studytrace recover {args.participant} {args.session}`")
    for problem in status["problems"]:
        print(f"PROBLEM: {problem}")
    return 1


def cmd_check_accuracy(args) -> int:
    from . import desktop
    from .accuracy_check import describe, refusal, run_check
    from .replay import load_clock_map
    from .session import _display

    cfg = _cfg(args)
    _, session_dir = _session(args)
    if reason := refusal(session_dir):
        print(f"STOPPED: {reason}")
        return 1
    clock = load_clock_map(session_dir / "gaze", cfg.quality.max_drift_ms)
    print("Ask the participant to look at each target until it moves.", flush=True)
    record = run_check(
        session_dir,
        _display(cfg)[0],
        show=desktop.show_targets,
        to_unix_ms=clock.device_us_to_unix_ms,
        wait_s=3 * cfg.quality.flush_interval_s + 2,
    )
    lines = describe(record, session_dir, cfg.quality.max_accuracy_deg, cfg.quality.max_data_loss_pct)
    print("\n".join(lines))
    return 2 if any(line.startswith("WARNING: ") for line in lines) else 0


def _window_spread(report: dict) -> str:
    windows = report.get("window_offsets_ms") or []
    if not windows:
        return "no per-window estimates"
    return f"{len(windows)} two-minute windows {min(windows):+.1f} to {max(windows):+.1f} ms"


def cmd_align(args) -> int:
    _, session_dir = _session(args)
    cfg = _cfg(args)
    report = cross_stream_offset(session_dir, cfg.quality, overwrite=True)
    print(
        f"CodeGRITS's gaze timestamps are {report['offset_ms']:+.0f} ms from the recorder's "
        f"(correlation {report['peak_corr']:.2f}, {_window_spread(report)}; tolerance {report['tolerance_ms']:g} ms)"
    )
    if not report["within_tolerance"]:
        print(
            "WARNING: beyond the tolerance: the CodeGRITS timestamps cannot be used against the gaze without a correction"
        )
    try:
        from .timeline import build_timeline

        build_timeline(session_dir, cfg.codegrits.ide_bundle_id, cfg.quality.foreground_stale_s)
    except Exception as exc:
        print(f"WARNING: the separate timeline could not be refreshed ({exc})")
        return 2
    return 0 if report["within_tolerance"] else 2


def cmd_timeline(args) -> int:
    """Rebuild a stopped session's timeline, e.g. after a recorder folder was added to it."""
    from .plugins import plugin_warnings
    from .timeline import build_timeline

    _, session_dir = _session(args)
    if not (session_dir / "metadata.json").is_file() or (session_dir / "session.json").exists():
        print("Stop or recover the session before rebuilding its timeline")
        return 1
    cfg = _cfg(args)
    timeline = build_timeline(session_dir, cfg.codegrits.ide_bundle_id, cfg.quality.foreground_stale_s)
    rows = len(timeline)
    print(f"{rows:,} timeline row{'' if rows == 1 else 's'} saved to {session_dir / 'derived' / 'timeline.csv'}")
    issues = plugin_warnings(session_dir)
    for issue in issues:
        print(f"WARNING: {issue}")
    return 2 if issues else 0


def cmd_fixations(args) -> int:
    """Classify the fixations in a stopped session's gaze with I2MC; without IDs, in every session that lacks them."""
    from .fixations import lacking

    cfg = _cfg(args)
    if args.participant is None:
        waiting = lacking(Path(args.root) if args.root else HOME / "recordings")
        if not waiting:
            print("Every stopped session with gaze has its fixations")
        codes = [0]
        for i, folder in enumerate(waiting, 1):
            print(f"{folder.parent.name} {folder.name}, {i} of {len(waiting)}", flush=True)
            codes.append(_fixations(folder, cfg, args.workers))
        return 1 if 1 in codes else max(codes)
    if args.session is None:
        raise ValueError("give both IDs, or neither for every session that lacks its fixations")
    _, session_dir = _session(args)
    if not (session_dir / "metadata.json").is_file() or (session_dir / "session.json").exists():
        print("Stop or recover the session before classifying its fixations")
        return 1
    return _fixations(session_dir, cfg, args.workers)


def _fixations(session_dir: Path, cfg, workers: int | None) -> int:
    from .fixations import classify

    try:
        report = classify(
            session_dir,
            cfg.quality.max_drift_ms,
            workers=workers,
            ide_bundle_id=cfg.codegrits.ide_bundle_id,
            foreground_stale_s=cfg.quality.foreground_stale_s,
        )
    except (ValueError, OSError, KeyError, RuntimeError) as exc:  # one damaged session doesn't stop the rest
        print(f"Fixations not classified: {exc}")
        return 1
    n = report["fixations"]
    median = f" (median {report['median_duration_ms']:.0f} ms)" if n else ""
    print(f"{n:,} fixation{'' if n == 1 else 's'}{median} saved to {session_dir / 'derived' / 'fixations.csv'}")
    if code := report.get("code"):
        counts = code["fixations"]
        share = (
            f", a median {code['median_share']:.0%} of CodeGRITS's samples on their line" if counts["on_code"] else ""
        )
        on, off = (
            ("with the IDE's window under them", "on another app's window or none")
            if code.get("gate") == "window"
            else ("with the IDE in front", "while another app was in front")
        )
        covered = counts.get("line_covered", 0)
        covered = (
            f"; {covered:,} on a tool window, popup, dialog, sticky line or suggestion over the editor"
            if covered
            else ""
        )
        print(
            f"{counts['on_code']:,} of them on a code line {on}{share}; {counts['other_app_in_front']:,} {off}{covered}"
        )
    if apps := report.get("apps"):
        top = ", ".join(  # app names are the system's: kept ASCII, as all of this output
            f"{name.encode('ascii', 'backslashreplace').decode()} {seconds:,.0f} s"
            for name, seconds in list(apps["seconds"].items())[:3]
        )
        print(f"Fixation time by the app looked at: {top or 'none known'}; {sum(apps['switches'].values()):,} switches")
    print(f"Settings and the citation for the methods are in {session_dir / 'derived' / 'fixations.json'}")
    problems = [f"WARNING: {note}" for note in report["warnings"]]
    if report["stretches_given_up"]:
        reasons = "; ".join(report["given_up_because"])
        problems.append(
            f"WARNING: I2MC gave up on {report['stretches_given_up']} of {report['stretches']} stretches of gaze "
            f"({reasons}); they have no fixations"
        )
    for problem in problems:
        print(problem)
    return 2 if problems else 0


def cmd_activitywatch(args) -> int:
    """Import ActivityWatch's record of a stopped session into activitywatch/, then rebuild the timeline."""
    from .activitywatch import import_session

    _, session_dir = _session(args)
    if not (session_dir / "metadata.json").is_file() or (session_dir / "session.json").exists():
        print("Stop or recover the session before importing ActivityWatch")
        return 1
    count, watchers, problems = import_session(session_dir, args.url, args.content)
    print(f"{count:,} ActivityWatch event{'' if count == 1 else 's'} from {', '.join(watchers)} saved")
    for problem in problems:
        print(f"WARNING: ActivityWatch: {problem}")
    return max(cmd_timeline(args), 2 if problems else 0)


def _print_summary(session_dir: Path, summary) -> None:
    print(f"Saved in {session_dir}")
    if n := summary.gaze.get("n_samples"):
        print(f"Gaze: {n:,} samples, {summary.gaze.get('missing_pct', 0):.1f}% of them without eyes")
    for warning in summary.warnings:
        print(f"WARNING: {warning}")


def cmd_stop(args) -> int:
    _, session_dir = _session(args)
    print("Stopping session recording...", file=sys.stderr, flush=True)
    summary = stop_session(session_dir, _cfg(args))
    _print_summary(session_dir, summary)
    return 2 if summary.warnings else 0


def cmd_recover(args) -> int:
    _, session_dir = _session(args)
    _print_summary(session_dir, recover_session(session_dir, _cfg(args)))
    return 0


def cmd_import_codegrits(args) -> int:
    _, session_dir = _session(args)
    cfg = _cfg(args)
    runs, warnings = import_codegrits(session_dir, cfg)
    if not runs:
        print(f"ERROR: CodeGRITS recorded nothing during this session in {cfg.codegrits.output_root}")
        return 1
    print(f"Imported from CodeGRITS: {', '.join(runs)}")
    for warning in warnings:
        print(f"WARNING: {warning}")
    return 0


def cmd_replay(args) -> int:
    _, session_dir = _session(args)
    cfg = _cfg(args)
    print(
        "This can take several minutes.",
        file=sys.stderr,
        flush=True,
    )
    try:
        report = generate_replay(
            session_dir,
            cfg.quality,
            video=Path(args.video) if args.video else None,
            dot_radius_px=args.dot_radius,
            opacity=args.opacity,
            color_bgr=parse_color(args.color),
            trail_ms=args.trail_ms,
            smooth_ms=args.smooth_ms,
            out_name=args.output,
            max_gap_ms=args.max_gap_ms,
        )
    except MarkerNotFound as exc:
        print(f"STOPPED: {exc}\nNo replay was written: the video cannot be aligned reliably.")
        return 1
    print(f"Saved in {session_dir / 'derived' / args.output}")
    for warning in report["warnings"]:
        print(f"WARNING: {warning}")
    return 2 if report["warnings"] else 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="recordings folder (default: recordings/ in this folder)")
    common.add_argument("--config", help="config file (default: config.toml in this folder, if there is one)")
    ids = argparse.ArgumentParser(add_help=False, parents=[common])
    ids.add_argument("participant", help="pseudonymous participant id, e.g. P01")
    ids.add_argument("session", help="session id, e.g. S01")

    parser = argparse.ArgumentParser(
        prog="studytrace",
        usage="studytrace COMMAND ...",
        description="Records the screen, the gaze and the work of a person taking part in a study.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND", help=argparse.SUPPRESS)

    def add(name, func, help_text, *parents):
        p = sub.add_parser(name, prog=f"studytrace {name}", description=help_text, parents=list(parents))
        p.set_defaults(func=func)
        return p

    p = add("doctor", cmd_doctor, "what this computer still needs", common)
    p.add_argument("--codegrits", action="store_true", help="also check CodeGRITS in the JetBrains IDE")
    p = add("smoke", cmd_smoke, "show a red square in each corner of the recorded monitor", common)
    p.add_argument("--screen", type=int, default=None)
    p.add_argument("--seconds", type=float, default=15.0)
    add("audit", cmd_audit, "check the saved files, without changing them", ids)
    add("timeline", cmd_timeline, "build the timeline again, after adding a recorder's folder", ids)
    p = add(
        "fixations",
        cmd_fixations,
        "find the fixations (without IDs: in every session)",
        common,
    )
    p.add_argument("participant", nargs="?", help="pseudonymous participant id, e.g. P01")
    p.add_argument("session", nargs="?", help="session id, e.g. S01")
    p.add_argument("--workers", type=int, default=None, help="processes to use (default: all cores but one)")
    p = add("activitywatch", cmd_activitywatch, "import what ActivityWatch recorded meanwhile", ids)
    p.add_argument("--content", choices=["metadata-only", "redacted", "full"], default="metadata-only")
    p.add_argument("--url", default="http://localhost:5600", help="the ActivityWatch server")
    add("status", cmd_status, "is gaze arriving and being saved?", ids)
    add(
        "check-accuracy",
        cmd_check_accuracy,
        "measure the accuracy at a break, from the recorded gaze",
        ids,
    )
    add("align", cmd_align, "compare the gaze times of StudyTrace and CodeGRITS", ids)
    p = add("calibrate", cmd_calibrate, "calibrate and validate the eye tracker", ids)
    capture_args(p)
    p.add_argument(
        "--distance",
        type=float,
        default=None,
        help="viewing distance in cm (required with calibration)",
    )
    p.add_argument(
        "--validate-only", action="store_true", help="validate the current calibration without recalibrating"
    )
    p.add_argument("--name", default=None, help="result file name (default calibration.json / validation_post.json)")
    p.add_argument("--screen", type=int, default=None)
    p = add("start", cmd_start, "start recording", ids)
    capture_args(p)
    p.add_argument("--distance", type=float, help="viewing distance in cm")
    p.add_argument(
        "--codegrits", action="store_true", help="automatically start and stop CodeGRITS in the JetBrains IDE"
    )
    add("stop", cmd_stop, "stop and save the session", ids)
    add("recover", cmd_recover, "save a session that was interrupted", ids)
    add("import-codegrits", cmd_import_codegrits, "import what CodeGRITS recorded meanwhile", ids)
    p = add("replay", cmd_replay, "make a video with the gaze on it", ids)
    p.add_argument("--video", default=None, help="screen recording (default: screen.mov in the session folder)")
    p.add_argument("--dot-radius", type=int, help="gaze dot radius in video pixels (5 inside the error ring, else 18)")
    p.add_argument("--opacity", type=float, default=0.5)
    p.add_argument("--color", default="red", help="name or R,G,B")
    p.add_argument("--trail-ms", type=int, default=0, help="draw a fading trail of the last N ms of gaze")
    p.add_argument(
        "--smooth-ms", type=float, default=80.0, help="replay-only smoothing time constant in ms (0 disables)"
    )
    p.add_argument("--output", default="gaze-replay.mp4", help="new output filename in derived/")
    p.add_argument(
        "--max-gap-ms",
        type=float,
        default=None,
        help="never draw across a tracking gap longer than this (default: config.toml)",
    )

    def line(name):
        return f"  {name:<20}{TOOLS[name][1] if name in TOOLS else sub.choices[name].description}"

    groups = (f"{title}\n" + "\n".join(map(line, names)) for title, names in LISTED.items())
    parser.epilog = "\n\n".join([*groups, "studytrace COMMAND --help explains one command."])
    return parser


# Commands with parsers of their own, run as `studytrace <command> ...`.
TOOLS = {
    "agent-transcripts": ("agent_transcripts", "import the coding agents' conversations"),
    "export": ("study_tables", "all tables, with a codebook and a draft of the methods"),
    "prompts": ("prompts", "every prompt to an AI and its answer in one table"),
    "studyloop-export": ("studyloop_export", "the sessions as a StudyLoop dataset"),
    "bids-export": ("bids_export", "the gaze as a BIDS eye-tracking dataset"),
    "trials": ("trials", "add the trials an experiment's script wrote down"),
    "areas": ("areas", "time and fixations on the areas drawn on the video"),
    "session-overview": ("overview", "summarise a session as JSON: apps, gaze, typing and prompts over time"),
    "methods-report": ("methods_report", "only the draft of the methods"),
}

# `studytrace --help`, in the order a study needs them. session-overview isn't here: StudyGaze runs it.
LISTED = {
    "Before a session": ("doctor", "smoke", "calibrate"),
    "During a session": ("start", "status", "check-accuracy", "stop", "recover"),
    "After a session": (
        *("audit", "replay", "fixations", "areas", "trials"),
        *("import-codegrits", "align", "agent-transcripts", "activitywatch", "timeline"),
    ),
    "The whole study": ("export", "prompts", "methods-report", "bids-export", "studyloop-export"),
}


def run_tool(name: str, argv: list[str]) -> int:
    import importlib

    module = importlib.import_module(f".{TOOLS[name][0]}", __package__)
    saved = sys.argv
    sys.argv = [f"studytrace {name}", *argv]
    try:
        return module.main() or 0
    finally:
        sys.argv = saved


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in TOOLS:
        return run_tool(argv[0], argv[1:])
    args = build_parser().parse_args(argv or ["--help"])
    previous_tstp = None
    if args.command in {"calibrate", "smoke", "start", "stop"} and hasattr(signal, "SIGTSTP"):
        previous_tstp = signal.getsignal(signal.SIGTSTP)

        def cancel_instead_of_suspending(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTSTP, cancel_instead_of_suspending)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("interrupted")
        return 130
    except (ValueError, OSError, RuntimeError) as exc:
        if os.environ.get("STUDYTRACE_DEBUG"):
            raise
        print(f"ERROR: {exc}")
        return 1
    finally:
        if previous_tstp is not None:
            signal.signal(signal.SIGTSTP, previous_tstp)


if __name__ == "__main__":
    sys.exit(main())
