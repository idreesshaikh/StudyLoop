#!/usr/bin/env python3
"""Write the repository that holds only the recorders, from the last commit of this one.

    uv run --no-sync python scripts/mirror_studygaze.py FOLDER

FOLDER is a checkout of that repository. Its files are replaced and nothing is
committed: look through the changes there, then commit and push them.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("studygaze", "studytrace", "studyagent")
SHARED = ("LICENSE", "CITATION.cff", ".gitignore", ".gitattributes")
HOME = "https://github.com/idreesshaikh/StudyLoop"
CONTRIBUTING = f"""# Contributing

StudyGaze, StudyTrace and StudyAgent are developed in the
[StudyLoop repository]({HOME}), and this one follows it. Please
[open issues]({HOME}/issues/new/choose) and pull requests there. Its
[contributing guide]({HOME}/blob/main/CONTRIBUTING.md) says how to set up and
test the tools. Never attach a recording, a participant's screen or a coding agent's
transcript.
"""


def front_page(readme: str) -> str:
    """StudyGaze's README, one folder further up, with the picture GitLab shows."""

    def up(match: re.Match[str]) -> str:
        link = match[2]
        if re.match(r"[a-z]+:|#", link):
            return match[0]
        return match[1] + (link[3:] if link.startswith("../") else f"studygaze/{link}")

    # GitLab aligns every paragraph and heading to the left; what stands alone in a
    # div stays centred.
    top = re.search(
        r"<p[^>]*>\s*(<img[^>]*>)\s*</p>\s*<h1[^>]*>(.*?)</h1>\s*"
        r"<p[^>]*>(.*?)</p>\s*<p[^>]*>\s*(.*?)\s*</p>",
        readme,
        re.S,
    )
    if not top:
        raise SystemExit("StudyGaze's README has a new top; change this script")
    logo, name, line, links = top.groups()
    centred = (
        f'<div align="center">\n{logo}<br><br>\n<strong>{name}</strong><br>\n'
        f"{line}<br><br>\n{links}\n</div>"
    )
    readme = readme.replace(top[0], centred)
    readme = readme.replace('src="assets/icon.svg"', 'src="logo.png"')
    return re.sub(r"""(\]\(|href=")([^)\s"]+)""", up, readme)


def main() -> None:
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / ".git").exists():
        raise SystemExit(__doc__)
    out = Path(sys.argv[1]).resolve()
    if out == ROOT:
        raise SystemExit("FOLDER is this repository; name the other one")
    git = shutil.which("git") or "git"
    for path in subprocess.run(
        [git, "-C", str(out), "ls-files", "-z"], check=True, capture_output=True
    ).stdout.split(b"\0"):
        if path:
            (out / path.decode()).unlink(missing_ok=True)
    archive = subprocess.run(
        [
            git,
            "-C",
            str(ROOT),
            "archive",
            "HEAD",
            *TOOLS,
            *SHARED,
            "brand/studygaze.png",
        ],
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(out, filter="data")
    (out / "brand/studygaze.png").rename(out / "logo.png")
    (out / "brand").rmdir()
    readme = out / "studygaze/README.md"
    (out / "README.md").write_text(front_page(readme.read_text("utf-8")), "utf-8")
    readme.unlink()
    (out / "CONTRIBUTING.md").write_text(CONTRIBUTING, "utf-8")
    print(f"Written to {out}. Look through the changes, then commit them.")


if __name__ == "__main__":
    main()
