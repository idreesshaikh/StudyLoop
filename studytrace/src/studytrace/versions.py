"""The versions of everything that produced a recording, for the metadata."""

import os
import platform
from importlib.metadata import PackageNotFoundError, version

_DISTRIBUTIONS = (
    ("TittaPy", "tittapy"),
    ("titta", "titta"),
    ("psychopy", "psychopy"),
    ("tobii_research", "tobii-research"),
    ("numpy", "numpy"),
    ("pandas", "pandas"),
    ("h5py", "h5py"),
    ("opencv", "opencv-python"),
)


def software_versions() -> dict:
    from . import __version__

    versions = {"python": platform.python_version(), "studytrace": __version__}
    if studygaze := os.environ.get("STUDYGAZE_VERSION"):  # the app that runs this recorder
        versions["studygaze"] = studygaze
    for key, dist in _DISTRIBUTIONS:
        try:
            versions[key] = version(dist)
        except PackageNotFoundError:
            pass
    return versions
