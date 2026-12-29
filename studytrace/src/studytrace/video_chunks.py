"""One continuous H.264 stream, durable checkpoints, no re-encoding at stop."""

import contextlib
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .storage import write_json


def encoder() -> str:
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        return get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError("StudyTrace needs imageio-ffmpeg. Run setup again.") from exc


def check_encoder() -> None:
    """Raises when FFmpeg can't record the screen."""
    executable = encoder()
    for flag, feature in [("-devices", "avfoundation"), ("-encoders", "libx264")]:
        try:
            result = subprocess.run([executable, "-hide_banner", flag], capture_output=True, timeout=5, text=True)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Cannot run the StudyTrace FFmpeg binary. Run setup again.") from exc
        if result.returncode or feature not in (result.stdout + result.stderr).split():
            raise RuntimeError(f"FFmpeg is missing {feature}. Run setup again.")


def expected_dimensions(width: int, height: int, quality: str) -> tuple[int, int]:
    if min(width, height) < 2:
        raise ValueError("Invalid source dimensions")
    if quality == "native":
        return width // 2 * 2, height // 2 * 2
    if quality not in ("720p", "1080p"):
        raise ValueError(f"Unknown video quality {quality!r}")
    w, h = (1280, 720) if quality == "720p" else (1920, 1080)
    if height > width:
        w, h = h, w
    scale = min(1, w / width, h / height)
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def capture_input(index: int) -> list[str]:
    return [
        "-f",
        "avfoundation",
        "-capture_cursor",
        "1",
        "-framerate",
        "30",
        "-i",
        f"Capture screen {index}:none",
    ]


def encode_command(source: list[str], dimensions: tuple[int, int]) -> list[str]:
    width, height = dimensions
    # One second per fragment. The writer groups these into the configured checkpoints.
    return [
        encoder(),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        *source,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        f"fps=30,scale={width}:{height}:flags=bicubic,setsar=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-tune",
        "zerolatency",
        "-crf",
        "22",
        "-g",
        "30",
        "-bf",
        "0",
        "-sc_threshold",
        "0",
        "-movflags",
        "+empty_moov+default_base_moof+frag_keyframe+skip_trailer",
        "-f",
        "mp4",
        "pipe:1",
    ]


class Checkpoints:
    """Parse only the top-level boxes emitted by encode_command.

    A chunk is visible to recovery only after its data and digest reach disk.
    The first checkpoint includes the stream initialization and is committed
    immediately, so readiness proves actual frames have reached storage.
    """

    def __init__(self, folder: Path, seconds: int):
        if not 1 <= seconds <= 300:
            raise ValueError("Checkpoint interval must be between 1 and 300 seconds")
        folder.mkdir(mode=0o700)
        self.folder = folder
        self.seconds = seconds
        self.buffer = bytearray()
        self.pending = folder / ".pending"
        self.count = self.fragments = 0
        self.digest = hashlib.sha256()
        self.expected = b"ftyp"

    def feed(self, data: bytes):
        self.buffer.extend(data)
        while len(self.buffer) >= 8:
            size = int.from_bytes(self.buffer[:4], "big")
            kind = bytes(self.buffer[4:8])
            if not 8 <= size <= 128 * 1024 * 1024 or kind != self.expected:
                raise RuntimeError(f"Unexpected video fragment {kind!r}, size {size}")
            if len(self.buffer) < size:
                break
            block = self.buffer[:size]
            del self.buffer[:size]
            with self.pending.open("ab") as out:
                out.write(block)
            self.digest.update(block)
            self.expected = {b"ftyp": b"moov", b"moov": b"moof", b"moof": b"mdat", b"mdat": b"moof"}[kind]
            if kind == b"mdat":
                self.fragments += 1
                if not self.count or self.fragments >= self.seconds:
                    self.commit()

    def commit(self):
        if self.fragments:
            with self.pending.open("ab") as out:
                os.fsync(out.fileno())
            self.pending.rename(self.folder / f"{self.count:08d}-{self.digest.hexdigest()}.m4s")
            self.count += 1
            self.fragments = 0
            self.digest = hashlib.sha256()
            write_json(self.folder / "progress.json", {"chunks": self.count}, overwrite=True)

    def finish(self):
        if self.buffer or self.expected != b"moof":
            raise RuntimeError("Video ended during a fragment")
        self.commit()
        write_json(self.folder / "complete.json", {"chunks": self.count})


def _movie_frames(path: Path) -> int:
    """Validate that a published movie decodes at both ends and return its frame count."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if frames < 1 or not capture.read()[0]:
            raise RuntimeError("Cannot decode finalized screen video")
        capture.set(cv2.CAP_PROP_POS_FRAMES, frames - 1)
        if not capture.read()[0]:
            raise RuntimeError("Cannot decode the last screen frame")
        return frames
    finally:
        capture.release()


def movie_seconds(path: Path) -> float | None:
    """How long a video is; None when it can't be read."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        rate = capture.get(cv2.CAP_PROP_FPS)
        return capture.get(cv2.CAP_PROP_FRAME_COUNT) / rate if rate > 0 else None
    finally:
        capture.release()


def _boxes(data: bytes):
    """(kind, contents) of each box in ``data``, one level deep."""
    at = 0
    while at + 8 <= len(data):
        size = int.from_bytes(data[at : at + 4], "big")
        if size < 8:
            return
        yield data[at + 4 : at + 8], data[at + 8 : at + size]
        at += size


def _checkpoint_frames(chunks: list) -> int | None:
    """Frames in the checkpoints, summed from each fragment's track runs (``moof/traf/trun``) without decoding.
    None when a checkpoint is missing or damaged: its name carries its index and its digest."""
    frames = 0
    for i, chunk in enumerate(chunks):
        if chunk.is_symlink() or not chunk.is_file():
            return None
        digest = hashlib.sha256()
        with chunk.open("rb") as stream:
            while header := stream.read(8):
                size = int.from_bytes(header[:4], "big")
                if len(header) < 8 or size < 8:
                    return None
                digest.update(header)
                if header[4:] == b"moof":
                    moof = stream.read(size - 8)
                    digest.update(moof)
                    frames += sum(
                        int.from_bytes(run[4:8], "big")  # trun: version and flags, then sample_count
                        for kind, track in _boxes(moof)
                        if kind == b"traf"
                        for inner, run in _boxes(track)
                        if inner == b"trun"
                    )
                    continue
                left = size - 8
                while left and (block := stream.read(min(left, 1024 * 1024))):
                    digest.update(block)
                    left -= len(block)
        if chunk.name != f"{i:08d}-{digest.hexdigest()}.m4s":
            return None
    return frames


def _sync_folder(path: Path) -> None:
    """Put the folder's names on disk (fsync on the directory), where the filesystem supports it."""
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:  # as in storage.write_json: not every filesystem syncs a directory
        pass


def _drop_checkpoints(session_dir: Path, chunks: list) -> None:
    """Delete published checkpoints once screen.mov's name is on disk: a power cut must not lose both."""
    if chunks:
        _sync_folder(session_dir)
    for chunk in chunks:
        chunk.unlink(missing_ok=True)


def _adopt_movie(session_dir: Path, folder: Path, movie: Path, chunks: list) -> Path:
    """Finish a publication that linked screen.mov but never wrote published.json (earlier versions linked the movie
    first). The checkpoints are deleted only when the movie has as many frames as they hold. Otherwise everything is
    kept and ``unverified.json`` says why: raising here would stop the recovery of the whole session."""
    expected = _checkpoint_frames(chunks) if chunks else None
    frames, problem = 0, ""
    if expected is None:
        problem = "one is missing or damaged" if chunks else "none remain"
    else:
        try:
            frames = _movie_frames(movie)
        except RuntimeError as exc:
            problem = f"screen.mov does not decode ({exc})"
        else:
            if frames != expected:
                problem = f"screen.mov has {frames} frames and they hold {expected}"
    if problem:
        reason = f"screen.mov has no published.json and could not be checked against its checkpoints: {problem}"
        write_json(folder / "unverified.json", {"reason": reason, "checkpoints_kept": len(chunks)}, overwrite=True)
        return movie
    write_json(
        folder / "published.json",
        {"chunks": len(chunks), "frames": frames, "bytes": movie.stat().st_size},
        overwrite=True,
    )
    (folder / "unverified.json").unlink(missing_ok=True)
    _drop_checkpoints(session_dir, chunks)
    return movie


def finalize_segments(session_dir: Path) -> Path | None:
    """Remux the complete prefix only. Preserve every checkpoint if publication fails.

    Publication writes published.json, links screen.mov, puts that name on disk and then deletes the checkpoints.
    Running this again after a failure or a crash at any of these steps completes it.
    """
    folder = session_dir / "video_chunks"
    movie = session_dir / "screen.mov"
    published = folder / "published.json"
    if not folder.exists():
        return movie if movie.exists() else None
    if folder.is_symlink():
        raise RuntimeError("Invalid checkpoint directory")
    chunks = sorted(folder.glob("*.m4s"))
    if movie.exists():
        if not published.exists():
            return _adopt_movie(session_dir, folder, movie, chunks)
        _drop_checkpoints(session_dir, chunks)  # a run stopped while deleting them
        return movie
    if not chunks:
        raise RuntimeError("Screen capture ended before its first video checkpoint")
    completed = folder / "complete.json"
    progress = folder / "progress.json"
    if completed.exists() or progress.exists():
        try:
            count = json.loads((completed if completed.exists() else progress).read_text())["chunks"]
            if not isinstance(count, int) or count < 1:
                raise ValueError("Invalid checkpoint count")
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("Invalid video checkpoint manifest") from exc
        # A crash can land between the chunk rename and progress.json update.
        if len(chunks) < count or completed.exists() and len(chunks) != count:
            raise RuntimeError("Missing video checkpoint")

    # Publish only after every checksum matches. A damaged or missing middle
    # checkpoint must never silently shift later frames relative to gaze.
    with tempfile.TemporaryDirectory(dir=session_dir, prefix=".remux-") as work:
        tmp = Path(work) / "screen.mov"
        cmd = [
            encoder(),
            "-nostdin",
            "-loglevel",
            "error",
            "-xerror",
            "-f",
            "mp4",
            "-i",
            "pipe:0",
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "copy",
            str(tmp),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            try:
                for i, chunk in enumerate(chunks):
                    if chunk.is_symlink() or not chunk.is_file():
                        raise RuntimeError("Invalid video checkpoint")
                    digest = hashlib.sha256()
                    with chunk.open("rb") as stream:
                        while block := stream.read(1024 * 1024):
                            digest.update(block)
                            proc.stdin.write(block)
                    if chunk.name != f"{i:08d}-{digest.hexdigest()}.m4s":
                        raise RuntimeError(f"Missing or damaged video checkpoint {i}")
                proc.stdin.close()
                if proc.wait() or not tmp.stat().st_size:
                    raise RuntimeError("Could not finalize screen.mov. Check disk space and retry recovery.")
            except BaseException:
                proc.kill()
                # Popen's exit would flush input still buffered into the killed encoder, and its BrokenPipeError
                # would replace the error that stopped the remux (e.g. a damaged checkpoint).
                with contextlib.suppress(BrokenPipeError):
                    proc.stdin.close()
                raise
        frames = _movie_frames(tmp)
        with tmp.open("rb") as stream:
            os.fsync(stream.fileno())
        # Write the manifest before exposing the movie. If this write fails, no movie is published and every
        # checkpoint remains available for the next retry. overwrite=True also covers a prior link failure.
        write_json(
            published,
            {"chunks": len(chunks), "frames": frames, "bytes": tmp.stat().st_size},
            overwrite=True,
        )
        os.link(tmp, movie)
    _drop_checkpoints(session_dir, chunks)
    return movie
