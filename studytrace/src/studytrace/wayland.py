"""What linux.py asks of a desktop that runs on Wayland, where no program sees the screen or the others' windows by itself.

The screen comes from the desktop's own screen sharing (its "portal"): it asks once which screen to share, and gives the
video through PipeWire, which GStreamer reads. The windows come from an extension of ours in GNOME (gnome/). Everything
else in linux.py works as on X11, through the X server that every such desktop runs for older apps."""

import json
import os
import secrets
import shutil
import subprocess
import time
from functools import cache
from pathlib import Path

from jeepney import DBusAddress, DBusErrorResponse, MatchRule, message_bus, new_method_call
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import unwrap_msg

ASK_S = 180  # how long the desktop's question may stay open
MONITOR, WITH_POINTER, UNTIL_REVOKED = 1, 2, 2  # the portal's numbers for them
EXTENSION = Path(__file__).with_name("gnome")
WINDOWS = DBusAddress("/org/studytrace/Windows", "org.gnome.Shell", "org.studytrace.Windows")
PROPERTIES = DBusAddress("/org/gnome/Shell", "org.gnome.Shell", "org.freedesktop.DBus.Properties")
OLDEST_GNOME = 45  # the first whose extensions are written as ours is


class NotShared(RuntimeError):
    """The screen can't be recorded, and what to do about it."""


@cache
def _bus():
    return open_dbus_connection(enable_fds=True)


def _call(address: DBusAddress, method: str, signature: str | None = None, body: tuple = ()) -> tuple:
    return unwrap_msg(_bus().send_and_get_reply(new_method_call(address, method, signature, body), timeout=10))


# The windows


def _extension() -> str:
    return json.loads((EXTENSION / "metadata.json").read_text())["uuid"]


def add_extension() -> None:
    """Puts our extension among the user's own and turns it on. GNOME starts it at the next login."""
    folder = (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gnome-shell/extensions" / _extension()
    )
    shutil.copytree(EXTENSION, folder, dirs_exist_ok=True)
    key = ("org.gnome.shell", "enabled-extensions")
    listed = system(["gsettings", "get", *key]).removeprefix("@as").strip()
    enabled = json.loads(listed.replace("'", '"'))
    if _extension() not in enabled:
        system(["gsettings", "set", *key, json.dumps([*enabled, _extension()])])


def desktop() -> dict:
    """The screens and windows as the desktop places them: ``{"screens": [{"box", "main"}], "windows": [{"class",
    "pid", "layer", "front", "wayland", "box"}]}``, the windows front to back."""
    return json.loads(_call(WINDOWS, "Get")[0])


# The screen


def system(command: list[str]) -> str:
    """What a program of the system says, run without the libraries that an app's bundle brings for itself."""
    return subprocess.run(command, env=environment(), check=True, capture_output=True, text=True, timeout=20).stdout


def environment() -> dict:
    return {key: value for key, value in os.environ.items() if key not in ("LD_LIBRARY_PATH", "PYTHONPATH")}


def _token() -> Path:
    """Where the desktop's permission to share the same screen again is kept."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "studytrace/screen-sharing"


PORTAL = DBusAddress(
    "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Desktop", "org.freedesktop.portal.ScreenCast"
)


def _ask(method: str, signature: str, *body, **options) -> dict:
    """A request to the portal and the answer, for which it may ask the user."""
    bus, token = _bus(), f"studytrace{secrets.token_hex(8)}"
    sender = bus.unique_name[1:].replace(".", "_")
    answer = MatchRule(
        type="signal",
        interface="org.freedesktop.portal.Request",
        member="Response",
        path=f"/org/freedesktop/portal/desktop/request/{sender}/{token}",
    )
    unwrap_msg(bus.send_and_get_reply(message_bus.AddMatch(answer), timeout=10))
    with bus.filter(answer) as answers:
        _call(PORTAL, method, signature, (*body, {"handle_token": ("s", token), **options}))
        try:
            code, results = bus.recv_until_filtered(answers, timeout=ASK_S).body
        except TimeoutError:
            code, results = 2, {}
    if code:
        raise NotShared("The screen wasn't shared. Start again, choose the participant's screen and then Share.")
    return {name: value for name, (_, value) in results.items()}


def share() -> tuple[int, int]:
    """Has the desktop share the participant's screen, which is the main one, for as long as this process runs. It asks
    the user the first time. Returns PipeWire's file descriptor and the number of the video in it."""
    if (
        not shutil.which("gst-launch-1.0")
        or subprocess.run(["gst-inspect-1.0", "--exists", "pipewiresrc"], env=environment(), check=False).returncode
    ):
        raise NotShared("Install the packages gstreamer1.0-tools and gstreamer1.0-pipewire, then start again.")
    kept = _token()
    before = {"restore_token": ("s", kept.read_text())} if kept.exists() else {}
    session = _ask("CreateSession", "a{sv}", session_handle_token=("s", f"studytrace{secrets.token_hex(8)}"))
    handle = session["session_handle"]
    _ask(
        "SelectSources",
        "oa{sv}",
        handle,
        types=("u", MONITOR),
        cursor_mode=("u", WITH_POINTER),
        persist_mode=("u", UNTIL_REVOKED),
        **before,
    )
    shared = _ask("Start", "osa{sv}", handle, "")
    ((node, about),) = shared["streams"]
    main = next(screen["box"] for screen in desktop()["screens"] if screen["main"])
    if "position" in about and list(about["position"][1]) != main[:2]:
        kept.unlink(missing_ok=True)
        raise NotShared("Another screen was shared. Start again and choose the participant's, which is the main one.")
    if "restore_token" in shared:
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.touch(mode=0o600)
        kept.write_text(shared["restore_token"])
    (remote,) = _call(PORTAL, "OpenPipeWireRemote", "oa{sv}", (handle, {}))
    return remote.to_raw_fd(), node


def _answers() -> bool:
    try:
        return bool(desktop())
    except (DBusErrorResponse, TimeoutError):
        return False


def problem() -> str | None:
    """Why a session can't be recorded on this desktop and what to do about it, None when it can. Asks for the screen
    the first time."""
    if not _answers():
        try:
            version = _call(PROPERTIES, "Get", "ss", ("org.gnome.Shell", "ShellVersion"))[0][1]
        except (DBusErrorResponse, TimeoutError):
            version = "0"
        if int(version.partition(".")[0]) < OLDEST_GNOME:
            return (
                f"StudyGaze and StudyTrace need GNOME {OLDEST_GNOME} or later, or a desktop that runs on X11. Log out, "
                "choose the session named X11 or Xorg on the login screen, and log in again."
            )
        add_extension()
        time.sleep(1)  # one that was only turned off starts at once
        if not _answers():
            return (
                "GNOME tells only its extensions which app is in front, so a small one named StudyTrace was added. Log "
                "out and in again once, then start again."
            )
    try:
        if not _token().exists():
            share()
    except NotShared as why:
        return str(why)
    return None


def video(width: int, height: int) -> int:
    """Starts the video of the participant's screen, 30 pictures a second also while nothing moves. Returns the file
    descriptor it comes from, as raw BGRx pictures, for a child process to read."""
    source, node = share()
    size = f"width={width},height={height},pixel-aspect-ratio=1/1"
    # The desktop sends a picture when something changed. "compositor" holds the last one until then; repeating it with
    # pipewiresrc's own keepalive-time brought back older pictures with PipeWire 1.0.
    pipeline = [
        *("pipewiresrc", f"fd={source}", f"path={node}", "do-timestamp=true", "always-copy=true", "!", "queue", "!"),
        *("videoconvert", "!", "videoscale", "!", f"video/x-raw,format=BGRx,{size}", "!"),
        *("compositor", "background=black", "start-time-selection=first", "!"),
        *(f"video/x-raw,format=BGRx,{size},framerate=30/1", "!", "fdsink", "fd=1", "sync=false"),
    ]
    pictures, into = os.pipe()
    subprocess.Popen(["gst-launch-1.0", "-q", *pipeline], stdout=into, pass_fds=(source,), env=environment())
    os.close(into)
    os.set_inheritable(pictures, True)
    return pictures
