"""``studyloop``: StudyLoop on this computer, opened in the browser.

One researcher, no accounts: the server answers this computer only, and the studies are
kept in one folder. A server for others is ``python -m middleware`` with the settings
in docs/reference/configuration.md.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import socket
import sys
import tempfile
import threading
import urllib.request
import webbrowser
from pathlib import Path

from protocol.versioning import studyloop_version

from middleware.settings import Settings, literature_setting

HOST = "127.0.0.1"
FOLDER = Path("~/StudyLoop")
#: Says where StudyLoop is open, so that a second start finds the first.
_OPEN = ".open"
#: How many ports after the first are tried when others are taken.
_PORTS = 20


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="studyloop",
        description="Plan, run and analyse studies with people, in your browser.",
    )
    parser.add_argument(
        "what",
        nargs="?",
        choices=["example"],
        help="open a finished example study instead; everybody in it is simulated, "
        "and it is deleted when you stop",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        default=FOLDER,
        help=f"where your studies are kept (default: {FOLDER})",
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="the first port to try (default: 8000)"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="only print the address"
    )
    parser.add_argument("--version", action="version", version=studyloop_version())
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("the port must be between 1 and 65535")
    show = (lambda _url: None) if args.no_browser else webbrowser.open
    # A computer checks new programs once: on a Mac, nothing happens for 40 seconds.
    slow = threading.Timer(
        3, print, ["StudyLoop is opening. The first time can take a minute."]
    )
    slow.daemon = True
    slow.start()

    if args.what == "example":
        with tempfile.TemporaryDirectory(prefix="studyloop-example-") as folder:
            from middleware.example_study import seed_example

            door = _door(args.port)
            settings = _settings(Path(folder), door, library=False)
            logging.disable(logging.WARNING)  # the example has its odd sessions
            seed_example(settings)
            logging.disable(logging.NOTSET)
            return _serve(
                settings,
                door,
                show,
                slow,
                "It holds an example study. Everybody in it is simulated, and it is "
                "deleted when you stop.",
            )

    folder = args.folder.expanduser().resolve()
    if already := _open_at(folder):
        print(f"StudyLoop is already open at {already}")
        show(already)
        return 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / _OPEN).touch()
    except OSError as problem:
        print(f"{folder} can’t be used: {problem.strerror}", file=sys.stderr)
        return 1
    door = _door(args.port)
    settings = _settings(folder, door, library=literature_setting() is not False)
    return _serve(settings, door, show, slow, f"Your studies are kept in {folder}.")


def _settings(folder: Path, door: socket.socket, *, library: bool) -> Settings:
    """Everything that decides where data go is said here, so that a variable meant for
    another server can't lead this one to its participants."""
    return Settings(
        database_url=None,
        db_path=folder / "studies.sqlite3",
        data_dir=folder,
        protocol_path=None,
        host=HOST,
        port=door.getsockname()[1],
        auth="none",
        token=None,
        library=library,
    )


def _door(first: int) -> socket.socket:
    """The first free port, held from here on so that nothing else gets it."""
    for port in range(first, min(first + _PORTS, 65536)):
        door = socket.socket()
        if sys.platform != "win32":  # there it would share a port in use
            door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            door.bind((HOST, port))
            door.listen()
        except OSError:
            door.close()
            continue
        return door
    raise SystemExit(f"No free port from {first} on. Choose another with --port.")


def _open_at(folder: Path) -> str | None:
    """The address of the StudyLoop that already has this folder open. The note stays
    behind when a terminal is closed, and another StudyLoop may have its port by now."""
    try:
        port, instance = (folder / _OPEN).read_text("utf-8").split()
        url = f"http://{HOST}:{int(port)}"
        with urllib.request.urlopen(f"{url}/health", timeout=3) as answer:
            return url if json.load(answer).get("instance") == instance else None
    except (OSError, ValueError):
        return None


def _serve(
    settings: Settings, door: socket.socket, show, slow: threading.Timer, about: str
) -> int:
    import uvicorn

    from middleware.app import create_app

    if not (settings.spa_dist / "index.html").is_file():
        print(
            "The web app isn’t built yet. Run: npm --prefix platform ci, then "
            "npm --prefix platform run build",
            file=sys.stderr,
        )
        return 1
    url = f"http://{settings.host}:{settings.port}"

    class Server(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets)
            if self.started:
                slow.cancel()
                note.write_text(f"{settings.port} {app.state.instance}", "utf-8")
                print(
                    f"StudyLoop is open at {url}\n{about}\nPress Ctrl+C to stop.",
                    flush=True,
                )
                show(url)

    app = create_app(settings)
    note = settings.data_dir / _OPEN
    with contextlib.suppress(KeyboardInterrupt):
        Server(uvicorn.Config(app, log_level="warning")).run(sockets=[door])
    return 0


if __name__ == "__main__":
    sys.exit(main())
