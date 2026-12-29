"""Small durable file-writing helpers for session state and summaries."""

import json
import os
import tempfile
from pathlib import Path


def write_json(path: Path, data: dict, *, overwrite: bool = False, allow_nan: bool = False) -> None:
    """Write complete standards-compliant JSON atomically; optionally replace an existing destination."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, allow_nan=allow_nan)
            f.flush()
            os.fsync(f.fileno())
        if overwrite:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
            tmp.unlink()
        try:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:  # directory syncing is not supported by every filesystem
            pass
    finally:
        tmp.unlink(missing_ok=True)
