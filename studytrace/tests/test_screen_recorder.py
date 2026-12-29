import pytest

from studytrace import screen_recorder


def test_screen_recorder_refuses_to_overwrite_an_existing_recording(monkeypatch, tmp_path):
    out, ready = tmp_path / "screen.mov", tmp_path / "logs" / "screen.ready"
    ready.parent.mkdir(parents=True)
    out.write_bytes(b"earlier recording")
    argv = ["screen_recorder", "--display", "1", "--out", str(out), "--ready", str(ready)]
    monkeypatch.setattr(screen_recorder.sys, "argv", argv)

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        screen_recorder.main()
    assert out.read_bytes() == b"earlier recording"
