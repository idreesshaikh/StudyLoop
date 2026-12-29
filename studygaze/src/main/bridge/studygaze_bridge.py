"""StudyGaze checks that run in the same Python environment as StudyTrace."""

import argparse
import json
import math
import os
import shutil
import sys
from dataclasses import asdict, replace
from pathlib import Path

from studytrace.config import capture_args, capture_config, load_config


def recordings_drive(root, minimum_gb):
    if not math.isfinite(minimum_gb) or minimum_gb < 0:
        raise ValueError("quality.min_free_gb must be a finite, non-negative number")
    parent = next(path for path in (root, *root.parents) if path.exists())
    free_gb = shutil.disk_usage(parent).free / 1e9
    if free_gb < minimum_gb:
        raise RuntimeError(
            f"Only {free_gb:.1f} GB is free, and a recording needs {minimum_gb:g} GB. "
            "Free some space, or move the study to another disk and open it there."
        )
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise RuntimeError(f"StudyGaze cannot write to {root}. Check who may change this folder.")
    from studytrace.doctor import recording_rate, room

    return f"{room(free_gb * 1e9, recording_rate(root))}."  # from the sessions already in that folder


def screen_permission():
    from studytrace.desktop import SCREEN_ACCESS, screen_access

    if not screen_access():
        raise RuntimeError(f"StudyGaze may not record the screen. {SCREEN_ACCESS}")


def participant_display_config(cfg, displays, display_index=None):
    """Use the chosen connected screen and keep measurements attached to their original display."""

    def matches(name):
        return [display for display in displays if name.lower() in display.name.lower()]

    if display_index is None:
        display = next((item for item in displays if item.is_main), None)
        if display is None:
            raise RuntimeError("No connected displays detected. Connect the participant display and try again.")
    elif not isinstance(display_index, int) or not 0 <= display_index < len(displays):
        raise ValueError("The selected display is no longer connected. Choose a connected display and try again.")
    else:
        display = displays[display_index]

    profile = cfg.display
    same_display = bool(profile.name and matches(profile.name) == [display])
    selected = replace(
        profile,
        name=display.name,
        width_mm=profile.width_mm if same_display else None,
        height_mm=profile.height_mm if same_display else None,
    )
    return replace(cfg, display=selected), display


def tracker_setup(cfg, displays):
    from studytrace.device import evaluate_setup, read_device_info

    tracker = read_device_info()
    report = evaluate_setup(tracker, displays, cfg)
    if not report.ok:
        raise RuntimeError(" ".join(report.problems))
    return tracker


def studytrace_config_file(cfg, path):
    """Write StudyTrace's settings with its paths already resolved."""

    def toml_value(value):
        if isinstance(value, (str, Path)):
            return json.dumps(str(value), ensure_ascii=False).replace("\x7f", r"\u007f")
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (list, tuple)):
            return "[" + ", ".join(toml_value(item) for item in value) + "]"
        return str(value)

    with path.open("x", encoding="utf-8") as config_file:
        for section, values in asdict(cfg).items():
            config_file.write(f"[{section}]\n")
            for key, value in values.items():
                if value is not None:
                    config_file.write(f"{key} = {toml_value(value)}\n")
            config_file.write("\n")


def read_report(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def recording_display(directory, displays):
    """Find the recorded screen for the end flash, even if the main screen changed."""
    calibration = read_report(directory / "calibration.json")
    metadata = read_report(directory / "metadata.json")
    name = (calibration.get("display") or {}).get("name")
    if name:
        candidates = [display for display in displays if display.name == name]
    else:
        name = ((metadata.get("config") or {}).get("display") or {}).get("name")
        candidates = [display for display in displays if name and name.lower() in display.name.lower()]
    if len(candidates) > 1:
        candidates = [
            display for display in candidates if [display.width_px, display.height_px] == metadata.get("display_px")
        ]
    if len(candidates) != 1:
        raise RuntimeError("could not identify the original participant display")
    display = candidates[0]
    return displays.index(display), display.width_px, display.height_px


def stop_recording(directory, cfg):
    from studytrace.device import list_displays
    from studytrace.session import default_services, stop_session

    def display_for_flash(_cfg):
        try:
            return recording_display(directory, list_displays())
        except Exception as exc:
            # The end flash is optional; stopping the recorders is not. Let stop_session turn this into a warning.
            raise RuntimeError(f"could not identify the original participant display for the end flash: {exc}") from exc

    print("Stopping recording…", flush=True)
    services = replace(default_services(), display=display_for_flash)
    result = stop_session(directory, cfg, services=services)
    if result.gaze.get("status") != "disabled":
        print(f"Gaze samples saved: {result.gaze.get('n_samples', 0)}")
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    return 2 if result.warnings else 0


def check_accuracy(directory, cfg):
    """Show the validation targets on the recorded screen and measure accuracy from the gaze being recorded."""
    from studytrace import desktop
    from studytrace.accuracy_check import describe, refusal, run_check
    from studytrace.device import list_displays
    from studytrace.replay import load_clock_map

    if reason := refusal(directory):
        raise RuntimeError(reason)
    index = recording_display(directory, list_displays())[0]
    clock = load_clock_map(directory / "gaze", cfg.quality.max_drift_ms)
    print("Showing the targets. The participant looks at each one until it moves.", flush=True)
    record = run_check(
        directory,
        index,
        show=desktop.show_targets,
        to_unix_ms=clock.device_us_to_unix_ms,
        wait_s=3 * cfg.quality.flush_interval_s + 2,
    )
    lines = describe(record, directory, cfg.quality.max_accuracy_deg, cfg.quality.max_data_loss_pct)
    print("\n".join(lines))
    return 2 if any(line.startswith("WARNING: ") for line in lines) else 0


def check_session_calibration(directory, cfg, tracker, display):
    from studytrace.device import compare_display_area
    from studytrace.tracker_calibration import load_session_calibration

    saved = load_session_calibration(directory)
    report = json.loads((directory / "calibration.json").read_text(encoding="utf-8"))
    if not saved.accepted or report.get("device", {}).get("serial") != tracker.serial:
        raise RuntimeError("Use a new session ID and calibrate with the connected tracker.")
    if report.get("display", {}).get("name") != display.name:
        raise RuntimeError(
            "The participant display changed. Use a new session ID and calibrate on the current display."
        )
    recorded_display = report.get("display", {})
    recorded_size = (recorded_display.get("width_mm"), recorded_display.get("height_mm"))
    if all(isinstance(value, (int, float)) and math.isfinite(value) for value in recorded_size):
        from studytrace.device import area_tolerance_mm, expected_area_mm

        if not compare_display_area(expected_area_mm(display, cfg), recorded_size, area_tolerance_mm(cfg)).ok:
            raise RuntimeError("The participant display dimensions changed. Use a new session ID and calibrate again.")
    saved_area = report.get("device", {}).get("display_area_mm", [])
    if (
        len(saved_area) != 2
        or not compare_display_area(tracker.display_area_mm, saved_area, cfg.quality.display_tolerance_mm).ok
    ):
        raise RuntimeError("The tracker display setup changed. Use a new session ID and calibrate again.")
    for side in ("left", "right"):
        eye = report.get(side, {})
        for key, limit in (
            ("accuracy_deg", cfg.quality.max_accuracy_deg),
            ("data_loss_pct", cfg.quality.max_data_loss_pct),
        ):
            if not math.isfinite(limit) or limit < 0:
                raise ValueError(f"Invalid calibration quality limit for {key} in config.toml.")
            value = eye.get(key)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value > limit:
                raise RuntimeError(
                    "The saved calibration exceeds the current quality limits. Use a new session ID and calibrate again."
                )


def stream_check(tracker, sdk, *, timeout=2.0):
    """Check that the tracker produces fresh timestamps without storing any gaze."""
    import threading

    ready = threading.Event()
    times = set()

    def sample(data):
        times.add(data["system_time_stamp"])
        if len(times) >= 5:
            ready.set()

    tracker.subscribe_to(sdk.EYETRACKER_GAZE_DATA, sample, as_dictionary=True)
    try:
        if not ready.wait(timeout):
            raise RuntimeError(
                "The eye tracker responded but did not stream five fresh samples. Check its USB connection."
            )
    finally:
        tracker.unsubscribe_from(sdk.EYETRACKER_GAZE_DATA, sample)


def tracker_report(simulated=None, find=None, titta_rate=None):
    """The first eye tracker the Tobii Pro SDK finds, read without changing it: model, serial, the rate it runs at and
    the rates it offers, and the rate Titta calibrates that model at. Never raises: the app shows ``message``."""
    from studytrace import simulator

    report = {
        "status": "missing",
        "model": None,
        "serial": None,
        "frequencyHz": None,
        "frequencies": [],
        "defaultHz": None,
        "message": None,
    }
    label = simulator.label() if simulated is None and simulator.active() else simulated
    if label:
        rate = float(simulator.RATE_HZ)
        return {
            **report,
            "status": "simulated",
            "model": f"Simulated tracker ({label})",
            "frequencyHz": rate,
            "frequencies": [rate],
            "defaultHz": rate,
        }
    try:
        if find is None:
            import tobii_research as tr

            find = tr.find_all_eyetrackers
        found = find()
        if not found:
            return {**report, "message": "No eye tracker found. Connect it, wait for its light, then check again."}
        tracker = found[0]
        report.update(
            status="found",
            model=str(tracker.model),
            serial=str(tracker.serial_number),
            frequencyHz=float(tracker.get_gaze_output_frequency()),
            frequencies=sorted({float(rate) for rate in tracker.get_all_gaze_output_frequencies()}),
        )
    except Exception as exc:
        return {**report, "status": "error", "message": f"The eye tracker could not be read: {exc}"}
    try:
        if titta_rate is None:
            from titta import Titta

            titta_rate = lambda model: Titta.get_defaults(model).SAMPLING_RATE  # noqa: E731
        report["defaultHz"] = float(titta_rate(report["model"]))
    except Exception:
        report["message"] = (
            f"Titta has no calibration settings for the {report['model']}, so StudyTrace cannot calibrate it."
        )
    return report


def check_rate(tracker, rate_hz):
    """Refuse a configured sampling rate the tracker does not offer, naming the rates it does."""
    if not rate_hz:
        return
    offered = sorted({int(round(float(rate))) for rate in tracker.get_all_gaze_output_frequencies()})
    if rate_hz not in offered:
        rates = ", ".join(str(rate) for rate in offered)
        raise RuntimeError(f"The {tracker.model} does not record at {rate_hz} Hz. It offers {rates} Hz.")


def preflight(cfg, args):
    from studytrace.codegrits_control import check_ready
    from studytrace.device import list_displays
    from studytrace.screen_recorder import check_encoder, expected_dimensions

    def check_tracker():
        displays = list_displays()
        selected, display = participant_display_config(cfg, displays, args.display_index)
        if not display.is_main:
            raise RuntimeError("Make the participant screen the main display in macOS before starting.")
        width, height = expected_dimensions(display.width_px, display.height_px, selected.capture.video)
        print(f"{display.name}, recorded at {width} × {height}.", flush=True)
        if selected.capture.gaze == "none":
            return None
        from studytrace import simulator

        if simulator.active():
            return f"Simulated eye tracker ({simulator.label()}). Its sessions don't count as participant data."
        import tobii_research as tr
        from studytrace.device import evaluate_setup, find_tracker, read_device_info

        device = find_tracker()
        tracker = read_device_info(device)
        check_rate(device, selected.capture.gaze_rate_hz)
        try:
            stream_check(device, tr)
        except Exception as exc:
            raise RuntimeError(f"Tracker stream check failed: {exc}") from exc
        report = evaluate_setup(tracker, displays, selected)
        if not report.ok:
            raise RuntimeError(" ".join(report.problems))
        return f"{tracker.model} at {selected.capture.gaze_rate_hz or tracker.frequency_hz:g} Hz."

    def check_codegrits():
        check_ready(cfg)
        return "CodeGRITS in the JetBrains IDE."

    checks = [
        lambda: recordings_drive(args.root, cfg.quality.min_free_gb),
        screen_permission,
        check_encoder,
        check_tracker,
    ]
    if args.codegrits:
        checks.append(check_codegrits)
    failures = 0
    for check in checks:
        try:
            if found := check():
                print(found, flush=True)
        except (OSError, ValueError, RuntimeError, ImportError) as error:
            print(f"Check failed: {error}", flush=True)
            failures += 1
    return int(failures > 0)


def main(argv=None):
    from studytrace.paths import validate_ids

    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="studygaze")
    parser.add_argument(
        "command",
        choices=(
            "preflight",
            "displays",
            "tracker",
            "start",
            "stop",
            "calibrate",
            "health",
            "smoke",
            "check-accuracy",
        ),
    )
    parser.add_argument("participant", nargs="?")
    parser.add_argument("session", nargs="?")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--runtime-config", type=Path)
    parser.add_argument("--display-index", type=int)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--distance", type=float)
    parser.add_argument("--codegrits", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    capture_args(parser)
    args = parser.parse_args(argv)

    try:
        if args.command == "tracker":
            print(json.dumps(tracker_report()))
            return 0
        cfg = load_config(args.config)
        if args.command == "displays":
            from studytrace.device import list_displays

            print(
                json.dumps(
                    [
                        {
                            "index": index,
                            "name": display.name,
                            "width": display.width_px,
                            "height": display.height_px,
                            "isMain": display.is_main,
                            "physicalMm": display.physical_mm,
                        }
                        for index, display in enumerate(list_displays())
                    ]
                )
            )
            return 0
        if args.command in ("preflight", "calibrate", "start"):
            cfg = capture_config(cfg, args)
        if args.command == "preflight":
            return preflight(cfg, args)
        directory = None
        if args.command != "smoke":
            validate_ids(args.participant or "", args.session or "")
            directory = args.root / args.participant / args.session
        if args.command == "health":
            from studytrace.session import gaze_status

            if not (directory / "session.json").is_file():
                print(
                    json.dumps({"running": False, "ok": False, "problems": [], "samplesSaved": None, "exited": False})
                )
                return 0
            health = gaze_status(directory, cfg)
            away = health.get("away") if isinstance(health.get("away"), dict) else {}
            last = away.get("last") if isinstance(away.get("last"), list) and len(away["last"]) == 2 else [None, None]
            print(
                json.dumps(
                    {
                        "running": (directory / "session.json").is_file(),
                        "ok": health["ok"],
                        "problems": health["problems"],
                        "samplesSaved": health.get("n_samples_saved"),
                        "exited": bool(health.get("exited")),
                        "diskMinutesLeft": health.get("disk_minutes_left"),
                        "away": {"count": away["n"], "lastFrom": last[0], "lastTo": last[1]}
                        if isinstance(away.get("n"), int) and away["n"] > 0
                        else None,
                    }
                )
            )
            return 0

        if args.command == "stop":
            return stop_recording(directory, cfg)
        if args.command == "check-accuracy":
            return check_accuracy(directory, cfg)
        if args.command == "start":
            print(recordings_drive(args.root, cfg.quality.min_free_gb), flush=True)
            screen_permission()

        from studytrace.device import list_displays

        displays = list_displays()
        cfg, display = participant_display_config(cfg, displays, args.display_index)
        if args.command in ("calibrate", "start"):
            if not display.is_main:
                raise RuntimeError("Make the participant screen the main display before starting.")
            if cfg.capture.gaze == "none":
                if args.command == "calibrate":
                    raise ValueError("Screen-only sessions do not use gaze calibration.")
                if (directory / "calibration.json").exists():
                    raise ValueError("This session already has a gaze calibration. Choose a new ID for screen only.")
            else:
                from studytrace import simulator

                if simulator.active():
                    if args.command == "start" or args.validate_only:
                        simulator.prepare_calibration(directory, cfg)
                else:
                    tracker = tracker_setup(cfg, displays)
                    if args.command == "start" or args.validate_only:
                        check_session_calibration(directory, cfg, tracker, display)

        if args.runtime_config is None:
            raise ValueError("StudyGaze could not prepare the display configuration.")
        studytrace_config_file(cfg, args.runtime_config)
        config_index = argv.index("--config")
        argv[config_index + 1] = str(args.runtime_config)
        runtime_index = argv.index("--runtime-config")
        del argv[runtime_index : runtime_index + 2]
        if "--display-index" in argv:
            display_index = argv.index("--display-index")
            del argv[display_index : display_index + 2]
        # StudyTrace isolates the vendor SDKs. Replace this process so Tobii Research is unloaded
        # before the CLI starts its own recorder and calibration children.
        os.execv(sys.executable, [sys.executable, "-u", "-m", "studytrace.cli", *argv])
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        print(f"Check failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
