import json
from pathlib import Path

import pytest

from studytrace import storage
from studytrace.storage import write_json


def test_exclusive_json_write_never_overwrites_existing_data(tmp_path):
    path = tmp_path / "state.json"
    write_json(path, {"state": "first"})

    with pytest.raises(FileExistsError):
        write_json(path, {"state": "replacement"})

    assert json.loads(path.read_text()) == {"state": "first"}
    assert not list(tmp_path.glob("*.tmp"))


def test_overwrite_replaces_the_whole_json_document(tmp_path):
    path = tmp_path / "state.json"
    write_json(path, {"old": True})
    write_json(path, {"new": [1, 2, 3]}, overwrite=True)

    assert json.loads(path.read_text()) == {"new": [1, 2, 3]}
    assert not list(tmp_path.glob("*.tmp"))


def test_failed_overwrite_preserves_the_previous_file_and_cleans_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_json(path, {"state": "good"})

    def partial_dump(data, output, **kwargs):
        output.write('{"partial":')
        raise OSError("disk full")

    monkeypatch.setattr(storage.json, "dump", partial_dump)
    with pytest.raises(OSError, match="disk full"):
        write_json(path, {"state": "new"}, overwrite=True)

    assert json.loads(path.read_text()) == {"state": "good"}
    assert list(tmp_path.iterdir()) == [path]


def test_failed_first_write_does_not_leave_a_final_file(tmp_path, monkeypatch):
    path = tmp_path / "state.json"

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(storage.json, "dump", fail)
    with pytest.raises(OSError):
        write_json(path, {"state": "new"})

    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_filesystem_without_directory_fsync_still_writes(tmp_path, monkeypatch):
    from studytrace import storage

    target = tmp_path / "state.json"
    real_open = storage.os.open

    def open_but_reject_directories(path, flags, *args, **kwargs):
        if Path(path) == tmp_path:
            raise OSError("directory fsync is not supported here")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(storage.os, "open", open_but_reject_directories)

    storage.write_json(target, {"ok": True})

    assert json.loads(target.read_text()) == {"ok": True}
    assert not list(tmp_path.glob(".state.json.*.tmp"))


def test_non_finite_json_is_rejected_without_replacing_existing_file(tmp_path):
    path = tmp_path / "state.json"
    write_json(path, {"state": "good"})
    with pytest.raises(ValueError):
        write_json(path, {"state": float("nan")}, overwrite=True)
    assert json.loads(path.read_text()) == {"state": "good"}
    assert list(tmp_path.iterdir()) == [path]
