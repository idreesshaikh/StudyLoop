"""The computer a session is recorded on: its screens, its windows, and what is shown to the participant over them.

What the system itself has to do is in macos.py and linux.py, which have the same functions. The rest is here."""

import sys
import time

if sys.platform == "linux":
    from . import linux as system
else:
    from . import macos as system

CAPTURE = system.CAPTURE
screen_problem, screens, displays = system.screen_problem, system.screens, system.displays
frontmost_app, bundle_id, windows = system.frontmost_app, system.bundle_id, system.windows
pump, capture_input, keep_awake = system.pump, system.capture_input, system.keep_awake


def display_of_point(x: float, y: float, main: tuple, others: list) -> bool | None:
    """True when (x, y) lies on the main display, False when it lies on another connected display, None when it lies
    on none of them: a window sliding between Spaces or apps is briefly off every screen, which is not another screen.
    Displays are (x, y, width, height) in global coordinates."""

    def inside(d: tuple) -> bool:
        return d[0] <= x < d[0] + d[2] and d[1] <= y < d[1] + d[3]

    if inside(main):
        return True
    return False if any(inside(d) for d in others) else None


def front_window_on(pid: int, participant: tuple, others: list, found: list) -> bool | None:
    """Whether the front ordinary window of the app ``pid`` is centred on the participant display, False when on
    another display, None when that cannot be told. Windows under 50 points a side are skipped: panels and tooltips."""
    for window in found:
        x, y, width, height = window["box"]
        if window["pid"] == pid and window.get("layer", 0) == 0 and width >= 50 and height >= 50:
            return display_of_point(x + width / 2, y + height / 2, participant, others)
    return None


def on_display(participant: tuple, found: list) -> list[dict]:
    """The windows that show on the participant display, front to back, as ``{"app", "bundle_id", "box", "layer"}``
    (``layer``: the window's level, 0 for an ordinary window, more for one kept above them, so that an analysis can
    leave out another app's floating overlay), and ``adrift`` on Wayland (see ``linux.windows``). Left out: a window wholly inside one in front of it, which no point can
    reach, and a window kept above the others that covers nine tenths of the display or more, which is taken to be a
    transparent overlay."""
    px, py, pw, ph = participant

    def inside(inner: list, outer: list) -> bool:
        return (
            outer[0] <= inner[0]
            and outer[1] <= inner[1]
            and inner[0] + inner[2] <= outer[0] + outer[2]
            and inner[1] + inner[3] <= outer[1] + outer[3]
        )

    kept: list[dict] = []
    for w in found:
        x, y, width, height = w["box"]
        if not (x < px + pw and px < x + width and y < py + ph and py < y + height):
            continue
        if w.get("layer", 0) != 0 and width >= 0.9 * pw and height >= 0.9 * ph:
            continue
        if any(inside(w["box"], front["box"]) for front in kept):
            continue
        adrift = {"adrift": True} if w.get("adrift") else {}
        kept.append(
            {"app": w["app"], "bundle_id": w["bundle_id"], "box": w["box"], "layer": w.get("layer", 0), **adrift}
        )
    return kept


def _connected(display_index: int) -> None:
    if not 0 <= display_index < (n := len(screens())):
        raise RuntimeError(f"display {display_index} is not connected ({n} are)")


def show_flash_marker(display_index: int, pattern: tuple) -> list:
    """Show ``pattern`` ((offset_ms, "white"|"black"), ...) full-screen on display ``display_index``.

    Returns the wall-clock ns of every transition. The window takes neither clicks nor the keyboard. The last colour is
    held for as long as the one before it.
    """
    _connected(display_index)
    hold_s = (pattern[-1][0] - pattern[-2][0]) / 1000.0 if len(pattern) > 1 else 0.1
    transitions_ns = []
    with system.cover(display_index) as fill:
        t0 = time.perf_counter()
        for offset_ms, color in pattern:
            remaining = t0 + offset_ms / 1000.0 - time.perf_counter()
            if remaining > 0:
                pump(remaining)
            fill(color)
            transitions_ns.append(time.time_ns())
        pump(hold_s)
    pump(0.05)
    return transitions_ns


def show_targets(display_index: int, positions, seconds) -> list:
    """Show Titta's validation target at each display-area position ((0, 0) the top left) on display
    ``display_index`` for the matching ``seconds``, after a notice of what is coming. Returns each target's (shown,
    hidden) wall-clock ns.

    The participant's screen stays visible around the target, so the pupil keeps the size it has while they work: a
    pupil-based tracker reports gaze shifted with pupil size (Culemann et al., 2026, doi:10.3758/s13428-025-02912-y),
    and a check on a different background would measure another pupil. The target's disc shows on light screens, its
    cross on dark ones."""
    _connected(display_index)
    times = []
    with system.target(display_index) as place:
        for (x, y), hold in zip(positions, seconds, strict=True):
            place(x, y)
            shown = time.time_ns()
            if times:
                times[-1] = (times[-1][0], shown)
            times.append((shown, None))
            pump(hold)
        times[-1] = (times[-1][0], time.time_ns())
    pump(0.05)
    return times
