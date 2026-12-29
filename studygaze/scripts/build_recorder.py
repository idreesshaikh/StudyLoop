"""Puts together the recorder a build carries, in recorder/: a Python with everything that records the screen, the
editors, the browser and agents; StudyTrace's source; and the exact list of packages the eye-tracking part adds.

    uv run --no-project --python '>=3.11' scripts/build_recorder.py      (npm run dist does it)

Needs uv. The versions are those of StudyTrace's uv.lock.
"""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import tomllib

HERE = Path(__file__).resolve().parents[1]
TRACE = HERE.parent / "studytrace"
OUT = HERE / "recorder"
VERSION = "3.10"  # the only one Tobii's SDK has macOS wheels for
UNUSED = shutil.ignore_patterns(
    "test",
    "idlelib",
    "tkinter",
    "turtledemo",
    "ensurepip",
    "config-3*",
    "include",
    "share",
    "pkgconfig",
    "__pycache__",
    "EXTERNALLY-MANAGED",
    "tcl8*",
    "tcl9*",
    "tk8*",
    "tk9*",
    "itcl4*",
    "thread2*",
    "thread3*",
    "_tkinter*",
    "libtcl*",
    "libtk*",
)


def run(*command, **options):
    return subprocess.run([str(part) for part in command], check=True, text=True, **options)


def requirements(*extra, project=TRACE):
    """A project's locked packages for this system with their hashes, one block of lines per package."""
    text = run(
        "uv",
        "export",
        "--project",
        project,
        "--frozen",
        "--no-dev",
        "--no-emit-project",
        "--no-annotate",
        "--no-header",
        *extra,
        stdout=subprocess.PIPE,
    ).stdout
    blocks = []
    for line in text.splitlines():
        if line.startswith(" "):
            blocks[-1] += "\n" + line
        else:
            blocks.append(line)
    # Only the other system's are left out here. Some also ask for a version of macOS, which only the researcher's Mac knows.
    other = "linux" if sys.platform == "darwin" else "darwin"
    return {block.split("==")[0]: block for block in blocks if other not in block or f"'{sys.platform}'" in block}


def carry_python(out, version, packages):
    """A Python of its own in out/python, with these packages in it. Returns its program."""
    shutil.rmtree(out, ignore_errors=True)
    # --system: never the Python of a project's .venv, which may be the computer's own and can't be moved.
    find = ("uv", "python", "find", "--managed-python", "--system", version)
    managed = Path(run(*find, stdout=subprocess.PIPE).stdout.strip()).resolve()
    shutil.copytree(managed.parents[1], out / "python", symlinks=True, ignore=UNUSED)
    python = out / "python" / "bin" / f"python{version}"
    listed = out / "base.txt"
    listed.write_text("\n".join(packages.values()) + "\n")
    run(
        "uv",
        "pip",
        "install",
        "--quiet",
        "--python",
        python,
        "--no-deps",
        "--require-hashes",
        "--link-mode",
        "copy",
        "-r",
        listed,
    )
    listed.unlink()
    for script in (out / "python" / "bin").iterdir():  # pip and others, which name this folder in their first line
        if not script.name.startswith("python") or script.name.endswith("-config"):
            script.unlink()
    return python


def compile_all(python, *folders):
    """The app is read-only once signed, so Python can't keep its compiled files there itself."""
    run(python, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", *folders)


def size_mb(folder):
    return sum(path.lstat().st_size for path in folder.rglob("*")) / 1e6


def main():
    base = requirements()
    python = carry_python(OUT, VERSION, base)
    shutil.rmtree(next((OUT / "python" / "lib").glob("python3*")) / "site-packages" / "PyObjCTest", ignore_errors=True)

    # A package that PyPI has only as source is built here, so adding eye tracking never runs a build on the researcher's computer.
    wheels = OUT / "wheels"
    added = {name: block for name, block in requirements("--extra", "eye-tracking").items() if name not in base}
    for name, block in added.items():
        version = block.split("==")[1].split()[0]
        if name in only_source():
            run(
                python,
                "-m",
                "pip",
                "wheel",
                "--quiet",
                "--disable-pip-version-check",
                "--no-deps",
                "--wheel-dir",
                wheels,
                f"{name}=={version}",
            )
            built = max(wheels.iterdir(), key=lambda path: path.stat().st_mtime_ns)
            added[name] = f"{name}=={version} \\\n    --hash=sha256:{hashlib.sha256(built.read_bytes()).hexdigest()}"
    (OUT / "eye-tracking.txt").write_text("\n".join(added.values()) + "\n")

    source = OUT / "studytrace"
    shutil.copytree(
        TRACE / "src" / "studytrace",
        source / "src" / "studytrace",
        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
    )
    shutil.copy(TRACE / "config.toml", source)
    compile_all(python, OUT / "python" / "lib", source / "src")
    print(f"recorder/ is ready: {len(base)} packages, {size_mb(OUT):.0f} MB. Eye tracking adds {len(added)} more.")


def only_source():
    lock = tomllib.loads((TRACE / "uv.lock").read_text())
    return {
        package["name"] for package in lock["package"] if not package.get("wheels") and "registry" in package["source"]
    }


if __name__ == "__main__":
    main()
