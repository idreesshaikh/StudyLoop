#!/usr/bin/env python3
"""Build the wheel that researchers install, and try it where nothing else is.

    uv run --no-sync --group docs python scripts/build_release.py

Needs Node.js for the web app. Leaves dist/studyloop-VERSION-py3-none-any.whl.
"""

from __future__ import annotations

import json
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("/", "/settings", "/guide/", "/health")


def run(*command: str) -> None:
    print("$", *command, flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def build() -> Path:
    run("npm", "--prefix", "platform", "run", "build")
    run(sys.executable, "-m", "mkdocs", "build", "--strict", "--quiet")
    shutil.rmtree(ROOT / "dist", ignore_errors=True)
    run("uv", "build", "--wheel", "--out-dir", "dist")
    (wheel,) = (ROOT / "dist").glob("*.whl")
    return wheel


def ask(url: str):
    with urllib.request.urlopen(url, timeout=20) as answer:
        return json.load(answer)


def attempt(wheel: Path) -> None:
    """Open the example study from the wheel alone, away from the repository."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as elsewhere:
        run("uv", "venv", "--quiet", elsewhere)
        run("uv", "pip", "install", "--quiet", "--python", elsewhere, str(wheel))
        scripts = Path(elsewhere, "Scripts" if sys.platform == "win32" else "bin")
        command = [scripts / "studyloop", "example", "--no-browser"]
        server = subprocess.Popen([*command, "--port", str(port)], cwd=elsewhere)
        try:
            for _ in range(240):
                try:
                    urllib.request.urlopen(f"{base}/health", timeout=2).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise SystemExit("The installed StudyLoop stopped.") from None
                    time.sleep(0.5)
            for page in PAGES:
                with urllib.request.urlopen(base + page, timeout=20) as answer:
                    if not answer.read():
                        raise SystemExit(f"{page} is empty")
            if not ask(f"{base}/templates"):
                raise SystemExit("The installed StudyLoop has no templates.")
            if len(ask(f"{base}/studies")) != 1:
                raise SystemExit("The installed StudyLoop has no example study.")
        finally:
            server.send_signal(signal.SIGINT)  # as Ctrl+C, which deletes the example
            server.wait()
    print(f"{wheel.relative_to(ROOT)} works ({wheel.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    attempt(build())
