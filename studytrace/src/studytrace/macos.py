"""What desktop.py asks of macOS. This is the only module that imports AppKit or Quartz."""

import contextlib
import sys

CAPTURE = "avfoundation"  # FFmpeg's name for what records the screen
NOTICE_S = 2.5
SCREEN_ACCESS = (
    "The screen may not be recorded. Allow it under System Settings > Privacy & Security > Screen & System Audio "
    "Recording, then open the app again."
)


def screen_problem() -> str | None:
    """Why the app this runs in can't record the screen and what to do about it, None when it can. macOS shows its own
    dialog the first time."""
    _require_macos("recording the screen")
    from Quartz import CGPreflightScreenCaptureAccess, CGRequestScreenCaptureAccess

    return None if CGPreflightScreenCaptureAccess() or CGRequestScreenCaptureAccess() else SCREEN_ACCESS


def _require_macos(what: str) -> None:
    if sys.platform != "darwin":
        raise NotImplementedError(
            f"{what} works on macOS and Linux only (this is {sys.platform}); another system needs its own macos.py"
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


def pump(seconds: float) -> None:
    """Sleep while running the main run loop (NSWorkspace only reports changes to a run loop that is running)."""
    _require_macos("running the run loop")
    from AppKit import NSRunLoop
    from Foundation import NSDate

    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


def _overlay(screen, color):
    """A borderless window over a whole screen and above everything on it, which takes neither clicks nor the
    keyboard and doesn't activate the app."""
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSBackingStoreBuffered,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowStyleMaskBorderless,
    )
    from Foundation import NSMakeRect
    from Quartz import CGShieldingWindowLevel

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    size = screen.frame().size
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_screen_(
        NSMakeRect(0, 0, size.width, size.height), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False, screen
    )
    window.setFrame_display_(screen.frame(), False)  # global coordinates: cover exactly that display
    window.setLevel_(CGShieldingWindowLevel())
    window.setOpaque_(color.alphaComponent() == 1)
    window.setBackgroundColor_(color)
    window.setHasShadow_(False)
    window.setIgnoresMouseEvents_(True)
    window.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    return window


@contextlib.contextmanager
def cover(display_index: int):
    """A window over the whole display. Gives what fills it with "white" or "black"; the first colour shows it."""
    _require_macos("the flash marker")
    from AppKit import NSColor, NSScreen

    colors = {"white": NSColor.whiteColor(), "black": NSColor.blackColor()}
    window = _overlay(NSScreen.screens()[display_index], colors["black"])

    def fill(color: str) -> None:
        window.setBackgroundColor_(colors[color])
        if not window.isVisible():
            window.orderFrontRegardless()
        window.display()

    try:
        yield fill
    finally:
        window.orderOut_(None)
        window.close()


TARGET_PX, TARGET_INNER_PX = 30, 5  # Titta's validation target, in the display's pixels (its TARGET_SIZE and a sixth)


def _target_window(screen):
    """A transparent window over ``screen`` holding Titta's target: a black disc crossed by a white cross, with a
    black dot at the centre. Returns (window, target layer)."""
    from AppKit import NSColor
    from Quartz import CALayer

    window = _overlay(screen, NSColor.clearColor())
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


@contextlib.contextmanager
def target(display_index: int):
    """The participant is told what is coming for ``NOTICE_S``. Then gives what puts Titta's validation target at a
    display-area position ((0, 0) the top left)."""
    _require_macos("the accuracy check")
    from AppKit import NSScreen

    screen = NSScreen.screens()[display_index]
    window, dot = _target_window(screen)
    size = screen.frame().size

    def place(x: float, y: float) -> None:
        _place(dot, size, x, y)
        window.display()
        pump(0)

    try:
        dot.setHidden_(True)
        label = _notice(window, size)
        window.orderFrontRegardless()
        window.display()
        pump(NOTICE_S)
        label.removeFromSuperlayer()
        dot.setHidden_(False)
        yield place
    finally:
        window.orderOut_(None)
        window.close()


def capture_input(display: int) -> tuple[list[str], int, int]:
    """FFmpeg's input for a display, counted from one as in ``screens``, and its size in pixels. FFmpeg counts them as
    CGGetActiveDisplayList does."""
    _require_macos("capturing a display")
    from AppKit import NSScreen
    from Quartz import CGGetActiveDisplayList

    if problem := screen_problem():
        raise RuntimeError(problem)
    monitors = NSScreen.screens()
    if not 1 <= display <= len(monitors):
        raise ValueError(f"No display {display} connected")
    screen = monitors[display - 1]
    display_id = int(screen.deviceDescription()["NSScreenNumber"])
    error, active, count = CGGetActiveDisplayList(64, None, None)
    if error or display_id not in active[:count]:
        raise RuntimeError("Participant display changed or is inactive")
    frame, scale = screen.frame(), screen.backingScaleFactor()
    source = f"Capture screen {list(active[:count]).index(display_id)}:none"
    return (
        ["-f", CAPTURE, "-capture_cursor", "1", "-framerate", "30", "-i", source],
        round(frame.size.width * scale),
        round(frame.size.height * scale),
    )


def keep_awake(pid: int) -> list[str]:
    """The command that keeps the Mac and its displays from sleeping until a process ends."""
    return ["caffeinate", "-dims", "-w", str(pid)]
