import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import cv2
import pytest

from studytrace.screen_recorder import check_encoder, expected_dimensions, finalize_segments
from studytrace.sync import find_markers, pair_markers
from studytrace.video_chunks import Checkpoints, capture_input, encode_command


def test_sizes_and_source():
    assert expected_dimensions(2560, 1440, "1080p") == (1920, 1080)
    assert expected_dimensions(2560, 1440, "720p") == (1280, 720)
    assert expected_dimensions(2560, 1440, "native") == (2560, 1440)
    assert expected_dimensions(2940, 1912, "1080p") == (1660, 1080)
    assert expected_dimensions(600, 800, "1080p") == (600, 800)
    assert capture_input(0)[-1] == "Capture screen 0:none"
    if sys.platform == "darwin":
        check_encoder()


@pytest.fixture
def stream():
    source = ["-f", "lavfi", "-i", "testsrc2=size=480x270:rate=30:duration=5.1"]
    return subprocess.check_output(encode_command(source, (320, 180)))


def frames(movie):
    cap = cv2.VideoCapture(str(movie))
    try:
        count = 0
        while True:
            ok, image = cap.read()
            if not ok:
                return count
            assert image.shape[:2] == (180, 320)
            count += 1
    finally:
        cap.release()


def test_remux_no_frame_loss(tmp_path, stream):
    writer = Checkpoints(tmp_path / "video_chunks", 2)
    for start in range(0, len(stream), 257):
        writer.feed(stream[start : start + 257])
    assert writer.count == 3
    writer.finish()
    assert writer.count == 4
    movie = finalize_segments(tmp_path)
    assert frames(movie) == 153
    assert not list(writer.folder.glob("*.m4s"))
    assert finalize_segments(tmp_path) == movie


def test_recover_unfinished_tail(tmp_path, stream):
    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream[:-400])
    assert writer.count == 3
    assert frames(finalize_segments(tmp_path)) == 150


def test_missing_middle_refuses_silent_shift(tmp_path, stream):
    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream)
    sorted(writer.folder.glob("*.m4s"))[1].unlink()
    with pytest.raises(RuntimeError, match="Missing video checkpoint"):
        finalize_segments(tmp_path)
    assert not (tmp_path / "screen.mov").exists()
    assert len(list(writer.folder.glob("*.m4s"))) == 2


@pytest.mark.parametrize("defer", [False, True])
def test_real_supervisor_stop(tmp_path, defer):
    runner = """
from pathlib import Path
import sys
from studytrace.screen_recorder import _record, encode_command
session = Path(sys.argv[1])
source = ['-re', '-f', 'lavfi', '-i', 'testsrc2=size=480x270:rate=30']
_record(encode_command(source, (320,180)), session/'screen.mov', session/'ready', 2,
        defer_finalization=sys.argv[2] == 'True')
"""
    with subprocess.Popen(
        [sys.executable, "-c", runner, str(tmp_path), str(defer)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    ) as process:
        try:
            deadline = time.monotonic() + 8
            while not (tmp_path / "ready").exists() and time.monotonic() < deadline and process.poll() is None:
                time.sleep(0.1)
            assert (tmp_path / "ready").exists()
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=12) == 0
        finally:
            if process.poll() is None:
                process.kill()
    if defer:
        assert not (tmp_path / "screen.mov").exists()
        finalize_segments(tmp_path)
    assert frames(tmp_path / "screen.mov") >= 30
    assert not (tmp_path / "ready").exists()


def test_real_2k_downscale_retains_flash_timing_across_checkpoints(tmp_path):
    # The first and last flashes cross fragment boundaries. Keep the fixture
    # compact by generating the 1440p source directly in the FFmpeg process.
    source = "color=gray:size=2560x1440:rate=30:duration=4"
    for first in (21, 81):
        for offset in range(0, 18, 3):
            start = first + offset
            color = "black" if offset % 6 else "white"
            source += f",drawbox=color={color}:t=fill:enable='between(n,{start},{start + 2})'"
    cmd = encode_command(["-f", "lavfi", "-i", source], expected_dimensions(2560, 1440, "1080p"))
    writer = Checkpoints(tmp_path / "video_chunks", 1)
    writer.feed(subprocess.check_output(cmd))
    writer.finish()
    movie = finalize_segments(tmp_path)
    cap = cv2.VideoCapture(str(movie))
    assert cap.read()[1].shape == (1080, 1920, 3)
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == 120
    cap.release()
    pair = pair_markers(*find_markers(movie, 1.5), wall_spacing_s=2, max_mismatch_ms=35)
    assert [m.video_s for m in pair] == pytest.approx([0.7, 2.7], abs=1 / 30)


def test_tampering_blocks_publication(tmp_path, stream):
    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    chunk = sorted(writer.folder.glob("*.m4s"))[-1]
    chunk.rename(chunk.with_name("00000003-bad.m4s"))
    with pytest.raises(RuntimeError, match="damaged"):
        finalize_segments(tmp_path)
    assert not (tmp_path / "screen.mov").exists()
    assert len(list(writer.folder.glob("*.m4s"))) == 4


def test_new_recording_uses_checkpoint_defaults(tmp_path, monkeypatch):
    from studytrace import screen_recorder as recorder

    out, ready = tmp_path / "screen.mov", tmp_path / "ready"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["recorder", "--out", str(out), "--display", "1", "--ready", str(ready)])
    monkeypatch.setattr(recorder, "check_encoder", lambda: None)
    monkeypatch.setattr(recorder.macos, "capture_display", lambda display: (display - 1, 2560, 1440))
    monkeypatch.setattr(recorder, "_record", lambda *args, **kwargs: (args, kwargs))
    (cmd, output, signal_file, interval), options = recorder.main()
    assert options == {"defer_finalization": False}
    assert (output, signal_file, interval) == (out, ready, 15)
    assert "Capture screen 0:none" in cmd and "-an" in cmd
    assert "scale=1920:1080" in cmd[cmd.index("-vf") + 1]


def test_manifest_write_failure_preserves_checkpoints_for_retry(tmp_path, stream, monkeypatch):
    from studytrace import video_chunks

    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    chunks = sorted(writer.folder.glob("*.m4s"))
    real_write = video_chunks.write_json
    failed = False

    def fail_manifest(path, data, **kwargs):
        nonlocal failed
        if path.name == "published.json" and not failed:
            failed = True
            raise OSError("injected manifest failure")
        return real_write(path, data, **kwargs)

    monkeypatch.setattr(video_chunks, "write_json", fail_manifest)
    with pytest.raises(OSError, match="injected manifest failure"):
        finalize_segments(tmp_path)
    assert sorted(writer.folder.glob("*.m4s")) == chunks
    assert not (tmp_path / "screen.mov").exists()

    monkeypatch.setattr(video_chunks, "write_json", real_write)
    movie = finalize_segments(tmp_path)
    assert movie.is_file()
    assert (writer.folder / "published.json").is_file()
    assert not list(writer.folder.glob("*.m4s"))


def test_movie_without_manifest_is_verified_and_completed(tmp_path, stream):
    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    saved = {path.name: path.read_bytes() for path in writer.folder.glob("*.m4s")}
    movie = finalize_segments(tmp_path)
    (writer.folder / "published.json").unlink()
    for name, data in saved.items():
        (writer.folder / name).write_bytes(data)

    assert finalize_segments(tmp_path) == movie
    assert (writer.folder / "published.json").is_file()
    assert not list(writer.folder.glob("*.m4s"))


def manifest_matches(movie):
    """published.json describes the movie on disk, as check_capture compares them."""
    cap = cv2.VideoCapture(str(movie))
    try:
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        cap.release()
    report = json.loads((movie.parent / "video_chunks" / "published.json").read_text())
    return report == {"chunks": 4, "frames": count, "bytes": movie.stat().st_size} and count == 153


def checkpoints_then_movie(session, stream):
    """Publish the 153-frame stream; return the movie and copies of its four checkpoints."""
    writer = Checkpoints(session / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    saved = {chunk.name: chunk.read_bytes() for chunk in writer.folder.glob("*.m4s")}
    return finalize_segments(session), saved


def test_a_run_stopped_while_deleting_checkpoints_is_completed(tmp_path, stream):
    movie, saved = checkpoints_then_movie(tmp_path, stream)
    for name in sorted(saved)[2:]:  # the first two were deleted before the stop
        (tmp_path / "video_chunks" / name).write_bytes(saved[name])
    assert finalize_segments(tmp_path) == movie and manifest_matches(movie)
    assert not list((tmp_path / "video_chunks").glob("*.m4s"))


def test_a_movie_without_manifest_or_checkpoints_is_returned_and_marked_unverified(tmp_path, stream):
    movie, _ = checkpoints_then_movie(tmp_path, stream)
    (tmp_path / "video_chunks" / "published.json").unlink()
    assert finalize_segments(tmp_path) == movie  # recovery goes on: no error
    marker = json.loads((tmp_path / "video_chunks" / "unverified.json").read_text())
    assert marker == {
        "reason": "screen.mov has no published.json and could not be checked against its checkpoints: none remain",
        "checkpoints_kept": 0,
    }
    assert not (tmp_path / "video_chunks" / "published.json").exists()


def test_a_movie_that_does_not_match_its_checkpoints_keeps_them(tmp_path, stream):
    other = tmp_path / "other"
    other.mkdir()
    writer = Checkpoints(other / "video_chunks", 2)
    writer.feed(stream[:-400])  # an interrupted recording: 150 frames
    short = finalize_segments(other)
    session = tmp_path / "session"
    session.mkdir()
    writer = Checkpoints(session / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    shutil.copy(short, session / "screen.mov")  # beside 153 frames of checkpoints, and no published.json
    assert finalize_segments(session) == session / "screen.mov"
    assert len(list(writer.folder.glob("*.m4s"))) == 4 and not (writer.folder / "published.json").exists()
    reason = json.loads((writer.folder / "unverified.json").read_text())["reason"]
    assert reason.endswith("screen.mov has 150 frames and they hold 153")


def test_screen_mov_is_on_disk_before_any_checkpoint_is_deleted(tmp_path, stream, monkeypatch):
    from studytrace import video_chunks

    writer = Checkpoints(tmp_path / "video_chunks", 2)
    writer.feed(stream)
    writer.finish()
    synced = []

    def sync(path):
        synced.append((path, (tmp_path / "screen.mov").is_file(), len(list(writer.folder.glob("*.m4s")))))

    monkeypatch.setattr(video_chunks, "_sync_folder", sync)
    finalize_segments(tmp_path)
    assert synced == [(tmp_path, True, 4)] and not list(writer.folder.glob("*.m4s"))
