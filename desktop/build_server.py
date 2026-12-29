"""Puts together the server the app carries, in server/: a Python with StudyLoop's
wheel and everything it needs.

    uv run --no-project --python '>=3.11' build_server.py      (npm run dist does it)

Needs uv, and the wheel from scripts/build_release.py. The versions are uv.lock's.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "studygaze" / "scripts"))
from build_recorder import carry_python, compile_all, requirements, run, size_mb  # noqa: E402

VERSION = "3.12"


def main():
    (wheel,) = (ROOT / "dist").glob("studyloop-*.whl")
    packages = requirements("--no-emit-workspace", project=ROOT)
    python = carry_python(HERE / "server", VERSION, packages)
    install = ("uv", "pip", "install", "--quiet", "--no-deps", "--link-mode", "copy")
    run(*install, "--python", python, wheel)
    compile_all(python, HERE / "server" / "python" / "lib")
    size = size_mb(HERE / "server")
    print(f"server/ is ready: {len(packages)} packages, {size:.0f} MB.")


if __name__ == "__main__":
    main()
