"""Let StudyLoop's own analysis read a temporary three-session StudyTrace dataset."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOOP = ROOT.parent
TRACE = LOOP / "studytrace"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--python", type=Path, default=LOOP / ".venv/bin/python", help="StudyLoop's interpreter"
    )
    args = parser.parse_args()
    python = args.python
    analysis = LOOP / "analysis/src"
    if not python.is_file():
        parser.error("Run `uv sync --all-packages` in the repository first")
    sys.path.insert(0, str(TRACE / "src"))
    sys.path.insert(0, str(TRACE / "tests"))
    from test_studyloop_export import _session

    with tempfile.TemporaryDirectory() as tmp:
        recordings = Path(tmp) / "recordings"
        destination = Path(tmp) / "dataset.json"
        for pid in ("P001", "P002", "P003"):
            _session(
                recordings,
                pid,
                simulated=pid == "P001",
                replies=["absent", "present", "present"],
            )
        subprocess.run(
            [
                TRACE / "studytrace",
                "studyloop-export",
                "--root",
                recordings,
                "--pilot",
                "P002",
                "--out",
                destination,
            ],
            check=True,
        )
        check = """
from analysis.dataset import Dataset
import sys
from pathlib import Path
path = Path(sys.argv[1])
data = Dataset.from_json(path)
assert data.study_id == "s1" and len(data.rows) == 12
assert data.exclusions == {"P01-S01": ["synthetic"], "P02-S01": ["pilot"]}  # StudyLoop spells IDs P01
assert set(data.events.sessionId) == {"P03-S01"} and len(data.events) == 3
assert list(data.metrics.sessionId) == ["P03-S01"]
assert data.metrics.iloc[0].calibrationAccuracyDeg == 0.5
assert data.metrics.iloc[0].gazeRateHz == 59.9
assert "participant words" not in path.read_text()
print("Passed: 12 rows, synthetic and pilot excluded, 3 events and 1 metrics row retained.")
"""
        subprocess.run(
            [python.absolute(), "-B", "-c", check, destination],
            cwd=tmp,
            env={**os.environ, "PYTHONPATH": str(analysis), "PYTHONOPTIMIZE": "0"},
            check=True,
        )


if __name__ == "__main__":
    main()
