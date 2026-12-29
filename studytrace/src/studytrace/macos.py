"""Everything that needs macOS. This is the only module that imports AppKit or Quartz.

On another operating system these functions are what has to be re-implemented; until then they fail with a
clear message instead of an obscure import error.
"""

import sys
import time

SCREEN_ACCESS = (
    "Allow it under System Settings > Privacy & Security > Screen & System Audio Recording, then open the app again."
)


def screen_access() -> bool:
    """Whether the app this runs in may record the screen. macOS shows its own dialog the first time."""
    _require_macos("recording the screen")
    from Quartz import CGPreflightScreenCaptureAccess, CGRequestScreenCaptureAccess

    return bool(CGPreflightScreenCaptureAccess() or CGRequestScreenCaptureAccess())


def _require_macos(what: str) -> None:
    if sys.platform != "darwin":
        raise NotImplementedError(
            f"{what} is implemented for macOS only (this is {sys.platform}); implement it in studytrace/macos.py"
        )


def screens() -> list:
    """One dict per display: name, width_px/height_px (rendered pixels = points x scale), scale, is_main, physical_mm."""
    _require_macos("listing displays")
    from AppKit import NSScreen
    from Quartz import CGDisplayScreenSize, CGMainDisplayID

    main_id = CGMainDisplayID()
    out = []
    for screen in NSScreen.screens():
        display_id = int(screen.deviceDescription()["NSScreenNumber"])
        scale = float(screen.backingScaleFactor())
        frame = screen.frame()
        size = CGDisplayScreenSize(display_id)
        out.append(
            {
                "name": str(screen.localizedName()),
                "width_px": int(round(frame.size.width * scale)),
                "height_px": int(round(frame.size.height * scale)),
                "scale": scale,
                "is_main": display_id == main_id,
                "physical_mm": (float(size.width), float(size.height)) if size.width > 0 and size.height > 0 else None,
            }
        )
    return out


def frontmost_app(with_pid: bool = False) -> tuple:
    """(app name, bundle id) of the frontmost application, and its process ID with ``with_pid`` (None when there is
    no front app); needs no permissions."""
    _require_macos("reading the frontmost application")
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    found = ("", "") if app is None else (str(app.localizedName() or ""), str(app.bundleIdentifier() or ""))
    return (*found, None if app is None else int(app.processIdentifier())) if with_pid else found


def bundle_id(pid: int) -> str:
    """The bundle id of the application a process belongs to, "" when it is not one; needs no permissions."""
    _require_macos("naming an application")
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return "" if app is None else str(app.bundleIdentifier() or "")


def display_of_point(x: float, y: float, main: tuple, others: list) -> bool | None:
    """True when (x, y) lies on the main display, False when it lies on another connected display, None when it lies
    on none of them: a window sliding between Spaces or apps is briefly off every screen, which is not another screen.
    Displays are (x, y, width, height) in global coordinates."""

    def inside(d: tuple) -> bool:
        return d[0] <= x < d[0] + d[2] and d[1] <= y < d[1] + d[3]

    if inside(main):
        return True
    return False if any(inside(d) for d in others) else None


def displays(display_name: str = "") -> tuple[tuple | None, list]:
    """The participant display's bounds ``(x, y, width, height)`` in global points, and the other displays', with the
    participant display chosen as ``device.participant_display`` chooses it: the one whose name contains
    ``display_name``, else the main display. None for it when it is not connected or the name fits more than one."""
    _require_macos("listing displays")
    import Quartz
    from AppKit import NSScreen

    main_id, needle = Quartz.CGMainDisplayID(), display_name.lower()
    found, others = [], []
    for screen in NSScreen.screens():
        display_id = int(screen.deviceDescription()["NSScreenNumber"])
        b = Quartz.CGDisplayBounds(display_id)
        bounds = (b.origin.x, b.origin.y, b.size.width, b.size.height)
        if bounds[2] <= 0 or bounds[3] <= 0:  # a display that has gone, still listed
            continue
        chosen = needle in str(screen.localizedName()).lower() if needle else display_id == main_id
        (found if chosen else others).append(bounds)
    return (found[0], others) if len(found) == 1 else (None, others + found)


_BUNDLES: dict[tuple, str] = {}


def windows() -> list[dict]:
    """The apps' windows on screen, front to back: ``{"pid", "app", "bundle_id", "layer", "box"}``, ``box`` as
    ``[x, y, width, height]`` in global points. Ordinary windows, and those kept above them: floating panels (such as
    Picture in Picture), modal and utility panels, and open menus and popups. The Dock, the menu bar and the system's
    overlays are left out, and so are windows drawn fully transparent. Reads only owners and bounds, never titles or
    contents."""
    _require_macos("reading window positions")
    import Quartz
    from AppKit import NSRunningApplication

    dock, menus = (
        Quartz.CGWindowLevelForKey(k) for k in (Quartz.kCGDockWindowLevelKey, Quartz.kCGPopUpMenuWindowLevelKey)
    )
    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    found = []
    for window in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []:  # front to back
        layer = int(window.get(Quartz.kCGWindowLayer, -1))
        if not (0 <= layer < dock or layer == menus) or float(window.get(Quartz.kCGWindowAlpha, 1.0)) <= 0:
            continue
        b = window.get(Quartz.kCGWindowBounds) or {}
        box = [int(round(b.get(key, 0))) for key in ("X", "Y", "Width", "Height")]
        if box[2] <= 0 or box[3] <= 0:
            continue
        pid, app = int(window.get(Quartz.kCGWindowOwnerPID, -1)), str(window.get(Quartz.kCGWindowOwnerName) or "")
        if (pid, app) not in _BUNDLES:  # keyed by name too: a process ID can be reused over hours
            running = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if running is None:  # not cached: asked again at the next read
                found.append({"pid": pid, "app": app, "bundle_id": "", "layer": layer, "box": box})
                continue
            _BUNDLES[pid, app] = str(running.bundleIdentifier() or "")
        found.append({"pid": pid, "app": app, "bundle_id": _BUNDLES[pid, app], "layer": layer, "box": box})
    return found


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
    leave out another app's floating overlay). Left out: a window wholly inside one in front of it, which no point can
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
        kept.append({"app": w["app"], "bundle_id": w["bundle_id"], "box": w["box"], "layer": w.get("layer", 0)})
    return kept


def pump(seconds: float) -> None:
    """Sleep while running the main run loop (NSWorkspace only reports changes to a run loop that is running)."""
    _require_macos("running the run loop")
    from AppKit import NSRunLoop
    from Foundation import NSDate

    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


def show_flash_marker(display_index: int, pattern: tuple) -> list:
    """Show ``pattern`` ((offset_ms, "white"|"black"), ...) full-screen on display ``display_index``.

    Returns the wall-clock ns of every transition. The window is borderless, click-through and does not
    activate the app, so keyboard focus stays where it was. The last colour is held for as long as the one before it.
    """
    _require_macos("the flash marker")
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSBackingStoreBuffered,
        NSColor,
        NSScreen,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowStyleMaskBorderless,
    )
    from Foundation import NSMakeRect
    from Quartz import CGShieldingWindowLevel

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    screens_ = NSScreen.screens()
    if not 0 <= display_index < len(screens_):
        raise IndexError(f"no display {display_index}; {len(screens_)} connected")
    screen = screens_[display_index]
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_screen_(
        NSMakeRect(0, 0, screen.frame().size.width, screen.frame().size.height),
        NSWindowStyleMaskBorderless,
        NSBackingStoreBuffered,
        False,
        screen,
    )
    window.setFrame_display_(screen.frame(), True)  # global coordinates: cover exactly that display
    window.setLevel_(CGShieldingWindowLevel())
    window.setOpaque_(True)
    window.setHasShadow_(False)
    window.setIgnoresMouseEvents_(True)
    window.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    colors = {"white": NSColor.whiteColor(), "black": NSColor.blackColor()}
    hold_s = (pattern[-1][0] - pattern[-2][0]) / 1000.0 if len(pattern) > 1 else 0.1
    transitions_ns = []
    t0 = time.perf_counter()
    try:
        for offset_ms, color in pattern:
            remaining = t0 + offset_ms / 1000.0 - time.perf_counter()
            if remaining > 0:
                pump(remaining)
            window.setBackgroundColor_(colors[color])
            if offset_ms == pattern[0][0]:
                window.orderFrontRegardless()
            window.display()
            transitions_ns.append(time.time_ns())
        pump(hold_s)
    finally:
        window.orderOut_(None)
        window.close()
    pump(0.05)
    return transitions_ns


NOTICE_S = 2.5
TARGET_PX, TARGET_INNER_PX = 30, 5  # Titta's validation target, in the display's pixels (its TARGET_SIZE and a sixth)


def _target_window(screen):
    """A borderless, click-through, transparent window over ``screen`` holding Titta's target: a black disc crossed
    by a white cross, with a black dot at the centre. The participant's screen stays visible around it, so the pupil
    keeps the size it has while they work: a pupil-based tracker reports gaze shifted with pupil size (Culemann et
    al., 2026, doi:10.3758/s13428-025-02912-y), and a check on a different background would measure another
    pupil. The disc shows on light screens, the cross on dark ones. Returns (window, target layer)."""
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSBackingStoreBuffered,
        NSColor,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowStyleMaskBorderless,
    )
    from Foundation import NSMakeRect
    from Quartz import CALayer, CGShieldingWindowLevel

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    size = screen.frame().size
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_screen_(
        NSMakeRect(0, 0, size.width, size.height), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False, screen
    )
    window.setFrame_display_(screen.frame(), False)
    window.setLevel_(CGShieldingWindowLevel())
    window.setOpaque_(False)
    window.setHasShadow_(False)
    window.setIgnoresMouseEvents_(True)
    window.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    window.setBackgroundColor_(NSColor.clearColor())
    view = window.contentView()
    view.setWantsLayer_(True)
    view.layer().setBackgroundColor_(NSColor.clearColor().CGColor())
    scale = screen.backingScaleFactor() or 1.0
    outer, inner = TARGET_PX / scale, TARGET_INNER_PX / scale
    black, white = NSColor.blackColor().CGColor(), NSColor.whiteColor().CGColor()
    target = CALayer.layer()
    target.setBounds_(((0, 0), (outer, outer)))
    for frame, color, round_ in (
        (((0, 0), (outer, outer)), black, True),
        ((((outer - inner) / 2, 0), (inner, outer)), white, False),
        (((0, (outer - inner) / 2), (outer, inner)), white, False),
        ((((outer - inner) / 2, (outer - inner) / 2), (inner, inner)), black, True),
    ):
        part = CALayer.layer()
        part.setFrame_(frame)
        part.setBackgroundColor_(color)
        if round_:
            part.setCornerRadius_(frame[1][0] / 2)
        target.addSublayer_(part)
    view.layer().addSublayer_(target)
    return window, target


def _notice(window, size):
    """A dark label in the middle of the window that says what is coming. A participant in the middle of their work
    otherwise misses the first targets."""
    from AppKit import NSColor
    from Quartz import CALayer, CATextLayer

    width, height, text = 520, 64, CATextLayer.layer()
    label = CALayer.layer()
    label.setFrame_((((size.width - width) / 2, (size.height - height) / 2), (width, height)))
    label.setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.0, 0.85).CGColor())
    label.setCornerRadius_(12)
    text.setFrame_(((0, 14), (width, 34)))
    text.setString_("Look at each dot until it moves")
    text.setFontSize_(26)
    text.setAlignmentMode_("center")
    text.setForegroundColor_(NSColor.whiteColor().CGColor())
    text.setContentsScale_(window.backingScaleFactor() or 1.0)
    label.addSublayer_(text)
    window.contentView().layer().addSublayer_(label)
    return label


def _place(target, size, x: float, y: float) -> None:
    """Move the target to display-area position (x, y), (0, 0) the top left, without animating."""
    from Quartz import CATransaction

    CATransaction.begin()
    CATransaction.setDisableActions_(True)
    target.setPosition_((x * size.width, (1 - y) * size.height))  # the layer's origin is the bottom left
    CATransaction.commit()
    CATransaction.flush()


def show_targets(display_index: int, positions, seconds) -> list:
    """Show Titta's validation target at each display-area position ((0, 0) the top left) on display
    ``display_index`` for the matching ``seconds``, after a notice of ``NOTICE_S``. Returns each target's (shown,
    hidden) wall-clock ns. Like the flash, the window is click-through and does not activate the app, so keyboard focus stays where it was."""
    _require_macos("the accuracy check")
    from AppKit import NSScreen

    screens_ = NSScreen.screens()
    if not 0 <= display_index < len(screens_):
        raise RuntimeError(f"display {display_index} is not connected ({len(screens_)} are)")
    screen = screens_[display_index]
    window, target = _target_window(screen)
    size = screen.frame().size
    times = []
    try:
        target.setHidden_(True)
        label = _notice(window, size)
        window.orderFrontRegardless()
        window.display()
        pump(NOTICE_S)
        label.removeFromSuperlayer()
        target.setHidden_(False)
        for (x, y), hold in zip(positions, seconds, strict=True):
            _place(target, size, x, y)
            window.display()
            pump(0)
            shown = time.time_ns()
            if times:
                times[-1] = (times[-1][0], shown)
            times.append((shown, None))
            pump(hold)
        times[-1] = (times[-1][0], time.time_ns())
    finally:
        window.orderOut_(None)
        window.close()
    pump(0.05)
    return times


def capture_display(display: int) -> tuple[int, int, int]:
    """Translate a one-based NSScreen index to FFmpeg's CGGetActiveDisplayList index."""
    _require_macos("capturing a display")
    from AppKit import NSScreen
    from Quartz import CGGetActiveDisplayList

    if not screen_access():
        raise RuntimeError(f"This app may not record the screen. {SCREEN_ACCESS}")
    monitors = NSScreen.screens()
    if not 1 <= display <= len(monitors):
        raise ValueError(f"No display {display} connected")
    screen = monitors[display - 1]
    display_id = int(screen.deviceDescription()["NSScreenNumber"])
    error, active, count = CGGetActiveDisplayList(64, None, None)
    if error or display_id not in active[:count]:
        raise RuntimeError("Participant display changed or is inactive")
    frame, scale = screen.frame(), screen.backingScaleFactor()
    return (
        list(active[:count]).index(display_id),
        round(frame.size.width * scale),
        round(frame.size.height * scale),
    )
