"""Environment smoke tests: each SDK must import cleanly, alone, in a fresh process."""

import subprocess
import sys

import pytest


def run_isolated(code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_titta_imports_alone():
    result = run_isolated(
        "import sys, TittaPy_v2, titta; "  # the TittaPy 2.x wheel imports as TittaPy_v2
        "assert 'tobii_research' not in sys.modules, 'tobii_research leaked into the TittaPy process'"
    )
    assert result.returncode == 0, result.stderr


def test_tobii_research_imports_alone():
    result = run_isolated(
        "import sys, tobii_research; "
        "assert 'TittaPy_v2' not in sys.modules, 'TittaPy leaked into the tobii_research process'"
    )
    assert result.returncode == 0, result.stderr


def test_psychopy_imports():
    result = run_isolated("import psychopy; print(psychopy.__version__)")
    assert result.returncode == 0, result.stderr


def test_legacy_deps_still_import():
    result = run_isolated("import pyautogui, screeninfo")
    assert result.returncode == 0, result.stderr


def test_scipy_sparse_linalg_loads_on_this_macos():
    # scipy 1.15.3's _propack extension is rejected by macOS 27's dyld ("__thread_bss ... zero-fill"),
    # which breaks scipy.linalg/special/optimize/stats and with them PsychoPy. pyproject pins scipy<1.15.
    result = run_isolated("import scipy.sparse.linalg, scipy.special, scipy.optimize, scipy.stats")
    assert result.returncode == 0, result.stderr


def test_titta_calibration_stack_imports():
    # titta.Tobii imports psychopy.visual (and through it scipy); no window is opened by importing
    result = run_isolated("import titta.Titta, titta.Tobii")
    if result.returncode != 0 and "pyglet" in result.stderr and "list index out of range" in result.stderr:
        pytest.skip("pyglet found no active screen (clamshell/headless); calibration needs a display")
    assert result.returncode == 0, result.stderr
