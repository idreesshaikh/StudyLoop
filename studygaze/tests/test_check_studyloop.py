import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless((ROOT.parent / ".venv/bin/python").is_file(), "StudyLoop has no .venv yet: uv sync --all-packages")
class StudyLoopReaderTests(unittest.TestCase):
    def test_studyloop_reads_a_studytrace_export(self):
        # StudyLoop's own reader, on what `studytrace studyloop-export` writes: the two drift apart unnoticed otherwise.
        run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/check_studyloop.py")],
            capture_output=True,
            text=True,
            timeout=300,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Passed:", run.stdout)


if __name__ == "__main__":
    unittest.main()
