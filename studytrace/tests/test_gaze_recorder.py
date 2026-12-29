import json
import struct
import subprocess
import sys
import threading
import time
import tracemalloc
import zipfile
from pathlib import Path

import h5py
import numpy as np
import pytest

from studytrace import gaze_recorder
from studytrace.gaze_recorder import (
    GazeDiskError,
    GazeRecorder,
    TrackerLost,
    consolidate,
    run,
    summarize_chunks,
)

SRC = str(Path(__file__).resolve().parents[1] / "src")
SIDE = (
    "gaze_point_on_display_area_x",
    "gaze_point_on_display_area_y",
    "gaze_point_in_user_coordinates_x",
    "gaze_point_in_user_coordinates_y",
    "gaze_point_in_user_coordinates_z",
    "gaze_point_valid",
    "gaze_point_available",
    "pupil_diameter",
    "pupil_valid",
    "pupil_available",
    "gaze_origin_in_user_coordinates_x",
    "gaze_origin_in_user_coordinates_y",
    "gaze_origin_in_user_coordinates_z",
    "gaze_origin_valid",
    "gaze_origin_available",
    "eye_openness_diameter",
    "eye_openness_valid",
    "eye_openness_available",
)


def make_batch(n, start_us=1_000_000, rate_hz=60.0, valid=True):
    ts = (start_us + np.arange(n) * (1e6 / rate_hz)).astype(np.int64)
    batch = {"device_time_stamp": ts + 5_000_000_000, "system_time_stamp": ts}
    for side in ("left", "right"):
        for name in SIDE:
            if name.endswith(("_valid", "_available")):
                batch[f"{side}_{name}"] = np.full(n, valid, dtype=bool)
            else:
                batch[f"{side}_{name}"] = np.full(n, 0.5 if valid else np.nan, dtype=np.float32)
    return batch


class FakeSource:
    def __init__(self, batches, lose_tracker_after=None):
        self._batches = list(batches)
        self._lose_after = lose_tracker_after
        self.consumed = 0
        self.started = self.stopped = False
        self.exhausted = threading.Event()

    def start(self):
        self.started = True

    def consume(self):
        if self._lose_after is not None and self.consumed >= self._lose_after:
            self.exhausted.set()
            raise TrackerLost("tracker unplugged")
        if not self._batches:
            return {}
        batch = self._batches.pop(0)
        self.consumed += 1
        if not self._batches and self._lose_after is None:
            self.exhausted.set()
        return batch

    def stop(self):
        self.stopped = True


def record(source, out_dir, **kw):
    rec = GazeRecorder(source, out_dir, flush_interval_s=0.01, **kw)
    rec.start()
    assert source.exhausted.wait(10), "fake source never ran dry"
    return rec.stop()


def sequential_batches(n_batches, per_batch=60, **kw):
    return [make_batch(per_batch, start_us=1_000_000 + i * per_batch * 16_667, **kw) for i in range(n_batches)]


# ---- chunks, counting, rate ----------------------------------------------------------------


def test_chunks_written_each_flush(tmp_path: Path):
    summary = record(FakeSource(sequential_batches(5)), tmp_path / "gaze")
    chunks = sorted((tmp_path / "gaze").glob("chunk_*.npz"))
    assert len(chunks) == 5 == summary.n_chunks
    assert [c.name for c in chunks] == [f"chunk_{i:06d}.npz" for i in range(1, 6)]
    assert summary.n_samples == 300 and summary.status == "complete"


def test_invalid_samples_preserved_and_counted(tmp_path: Path):
    summary = record(FakeSource(sequential_batches(3, valid=False)), tmp_path / "gaze")
    assert summary.n_samples == 180
    assert summary.n_missing == 180 and summary.missing_pct == pytest.approx(100.0)
    h5 = consolidate(tmp_path / "gaze")
    with h5py.File(h5) as f:
        assert f["left_gaze_point_on_display_area_x"].shape == (180,)
        assert np.isnan(f["left_gaze_point_on_display_area_x"][:]).all()
        assert not f["left_gaze_point_valid"][:].any()


def test_partially_missing_samples_counted_when_both_eyes_invalid(tmp_path: Path):
    good, bad = make_batch(60, valid=True), make_batch(40, start_us=2_000_000, valid=False)
    one_eye = make_batch(20, start_us=3_000_000, valid=True)
    one_eye["right_gaze_point_valid"] = np.zeros(20, dtype=bool)  # right eye lost, left fine: NOT missing
    summary = record(FakeSource([good, bad, one_eye]), tmp_path / "gaze")
    assert summary.n_samples == 120 and summary.n_missing == 40


def test_effective_rate_and_duration_from_sample_timestamps(tmp_path: Path):
    summary = record(FakeSource(sequential_batches(5)), tmp_path / "gaze")
    assert summary.effective_rate_hz == pytest.approx(60.0, abs=0.5)
    assert summary.duration_s == pytest.approx(299 / 60.0, abs=0.05)


def test_max_gap_reports_dropouts(tmp_path: Path):
    a = make_batch(60, start_us=1_000_000)
    b = make_batch(60, start_us=1_000_000 + 60 * 16_667 + 500_000)  # 0.5 s hole between the batches
    summary = record(FakeSource([a, b]), tmp_path / "gaze")
    assert summary.max_gap_ms == pytest.approx(500 + 16.7, abs=1.0)


def test_dropped_samples_estimated_from_timestamp_gaps(tmp_path: Path):
    a = make_batch(60, start_us=1_000_000)
    last_a = int(a["system_time_stamp"][-1])
    b = make_batch(60, start_us=last_a + 11 * 16_667)  # 10 samples never delivered between the batches
    summary = record(FakeSource([a, b]), tmp_path / "gaze")
    assert summary.n_samples == 120
    assert summary.n_dropped_est == 10
    assert summary.n_missing == 0  # delivered samples were all valid: "dropped" is a separate count


def test_no_dropped_samples_in_a_clean_stream(tmp_path: Path):
    summary = record(FakeSource(sequential_batches(4)), tmp_path / "gaze")
    assert summary.n_dropped_est == 0


def test_empty_batches_are_skipped(tmp_path: Path):
    empty = {k: np.array([], dtype=np.int64) for k in ("system_time_stamp", "device_time_stamp")}
    summary = record(FakeSource([{}, empty, make_batch(10)]), tmp_path / "gaze")
    assert summary.n_samples == 10 and summary.n_chunks == 1


# ---- crash safety and failures -------------------------------------------------------------


def test_crash_leaves_recoverable_chunks(tmp_path: Path):
    source = FakeSource(sequential_batches(4))
    rec = GazeRecorder(source, tmp_path / "gaze", flush_interval_s=0.01)
    rec.start()
    assert source.exhausted.wait(10)
    for _ in range(200):  # wait until the writer has flushed everything (no stop() = a crash)
        if len(list((tmp_path / "gaze").glob("chunk_*.npz"))) == 4:
            break
        threading.Event().wait(0.01)
    h5 = consolidate(tmp_path / "gaze")  # recovery path: chunks only, no summary, recorder still "running"
    with h5py.File(h5) as f:
        assert f["system_time_stamp"].shape == (240,)
        assert np.all(np.diff(f["system_time_stamp"][:]) > 0)
    rec.stop()


def test_tracker_lost_keeps_earlier_data(tmp_path: Path):
    source = FakeSource(sequential_batches(5), lose_tracker_after=2)
    summary = record(source, tmp_path / "gaze")
    assert summary.status == "interrupted"
    assert summary.n_samples == 120
    with h5py.File(consolidate(tmp_path / "gaze")) as f:
        assert f["system_time_stamp"].shape == (120,)


def test_flush_failure_reports_failed_not_silent(tmp_path: Path, monkeypatch):
    def disk_full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gaze_recorder, "_write_chunk", disk_full)
    source = FakeSource(sequential_batches(2))
    rec = GazeRecorder(source, tmp_path / "gaze", flush_interval_s=0.01)
    rec.start()
    assert source.exhausted.wait(10)
    with pytest.raises(GazeDiskError) as excinfo:
        rec.stop()
    err = excinfo.value
    assert err.summary.status == "failed"
    assert err.summary.n_unsaved == 120
    message = str(err)
    assert "120" in message and "1000000" in message  # how many samples, from which timestamp
    assert "No space left" in message


def test_transient_flush_failure_recovers_without_losing_samples(tmp_path: Path, monkeypatch):
    real_write = gaze_recorder._write_chunk
    calls = {"n": 0}

    def flaky(path, arrays):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(28, "No space left on device")
        return real_write(path, arrays)

    monkeypatch.setattr(gaze_recorder, "_write_chunk", flaky)
    summary = record(FakeSource(sequential_batches(3)), tmp_path / "gaze")
    assert summary.status == "complete" and summary.n_samples == 180 and summary.n_unsaved == 0


def test_refuses_existing_chunks(tmp_path: Path):
    out = tmp_path / "gaze"
    out.mkdir()
    (out / "chunk_000001.npz").write_bytes(b"existing raw data")
    with pytest.raises(FileExistsError):
        GazeRecorder(FakeSource([]), out, 1.0)
    assert (out / "chunk_000001.npz").read_bytes() == b"existing raw data"


def test_stop_is_idempotent_and_start_twice_is_an_error(tmp_path: Path):
    source = FakeSource(sequential_batches(1))
    rec = GazeRecorder(source, tmp_path / "gaze", flush_interval_s=0.01)
    rec.start()
    with pytest.raises(RuntimeError):
        rec.start()
    assert source.exhausted.wait(10)
    first = rec.stop()
    assert rec.stop() == first
    assert source.stopped


def test_stop_drains_samples_left_in_the_tracker_buffer(tmp_path: Path):
    class BufferedUntilStop(FakeSource):
        def __init__(self):
            super().__init__([])
            self.ready = False
            self.sent = False

        def consume(self):
            if self.ready and not self.sent:
                self.sent = True
                return make_batch(7)
            return {}

        def stop(self):
            self.ready = True
            self.stopped = True

    source = BufferedUntilStop()
    recorder = GazeRecorder(source, tmp_path / "gaze", flush_interval_s=1.0)
    recorder.start()

    summary = recorder.stop()

    assert source.stopped and summary.n_samples == 7 and summary.status == "complete"
    assert len(list((tmp_path / "gaze").glob("chunk_*.npz"))) == 1


def test_changed_tracker_batch_schema_is_reported_without_killing_writer_thread(tmp_path: Path):
    first, second = make_batch(3), make_batch(3, start_us=2_000_000)
    second.pop("device_time_stamp")
    source = FakeSource([first, second])
    recorder = GazeRecorder(source, tmp_path / "gaze", flush_interval_s=0.01)
    recorder.start()
    assert source.exhausted.wait(10)

    with pytest.raises(GazeDiskError, match="gaze samples") as excinfo:
        recorder.stop()

    assert excinfo.value.summary.n_samples == 3
    assert excinfo.value.summary.n_unsaved == 3
    assert excinfo.value.summary.status == "failed"
    assert len(list((tmp_path / "gaze").glob("chunk_*.npz"))) == 1


# ---- summary file, consolidation, metadata -------------------------------------------------


def test_summary_json_written_at_stop(tmp_path: Path):
    summary = record(FakeSource(sequential_batches(2)), tmp_path / "gaze")
    on_disk = json.loads((tmp_path / "gaze" / "summary.json").read_text())
    assert on_disk["n_samples"] == summary.n_samples == 120
    assert on_disk["status"] == "complete"


def test_summarize_chunks_matches_live_summary(tmp_path: Path):
    live = record(FakeSource(sequential_batches(3)), tmp_path / "gaze")
    recovered = summarize_chunks(tmp_path / "gaze", status="recovered")
    assert recovered.n_samples == live.n_samples and recovered.n_missing == live.n_missing
    assert recovered.status == "recovered"
    assert recovered.effective_rate_hz == pytest.approx(live.effective_rate_hz)


def test_consolidate_stores_metadata_and_refuses_overwrite(tmp_path: Path):
    meta = {"device": {"model": "Tobii Pro Spark", "serial": "TPE01-TEST"}, "software_versions": {"TittaPy": "2.1.0"}}
    record(FakeSource(sequential_batches(2)), tmp_path / "gaze", metadata=meta)
    h5 = consolidate(tmp_path / "gaze")
    with h5py.File(h5) as f:
        stored = json.loads(f.attrs["metadata"])
        assert stored["device"]["model"] == "Tobii Pro Spark"
        assert json.loads(f.attrs["summary"])["n_samples"] == 120
    with pytest.raises(FileExistsError):
        consolidate(tmp_path / "gaze")
    assert consolidate(tmp_path / "gaze", overwrite=True) == h5


def test_consolidate_rebuilds_a_corrupt_summary_from_durable_chunks(tmp_path: Path):
    out = tmp_path / "gaze"
    record(FakeSource(sequential_batches(2)), out)
    (out / "summary.json").write_text("{partial")

    with h5py.File(consolidate(out, overwrite=True)) as f:
        summary = json.loads(f.attrs["summary"])

    assert summary["n_samples"] == 120 and summary["status"] == "recovered"


def test_consolidate_keeps_dtypes_and_time_order(tmp_path: Path):
    record(FakeSource(sequential_batches(3)), tmp_path / "gaze")
    with h5py.File(consolidate(tmp_path / "gaze")) as f:
        assert f["system_time_stamp"].dtype == np.int64
        assert f["left_gaze_point_valid"].dtype == np.bool_
        assert f["left_gaze_point_on_display_area_x"].dtype == np.float32
        assert np.all(np.diff(f["system_time_stamp"][:]) > 0)


def test_consolidate_with_no_chunks_raises(tmp_path: Path):
    (tmp_path / "gaze").mkdir()
    with pytest.raises(FileNotFoundError):
        consolidate(tmp_path / "gaze")


# ---- consolidation one block at a time -----------------------------------------------------


def varied_batches(n_batches, per_batch, seed=0):
    """Like ``sequential_batches``, with a different value in every sample, so a misplaced block would show."""
    rng = np.random.default_rng(seed)
    batches = sequential_batches(n_batches, per_batch=per_batch)
    for batch in batches:
        for key, value in batch.items():
            if value.dtype == np.float32:
                batch[key] = rng.random(per_batch, dtype=np.float32)
            elif value.dtype == bool:
                batch[key] = rng.random(per_batch) < 0.9
    return batches


def merged_like_before(out_dir: Path, path: Path) -> None:
    """The datasets as consolidate wrote them before it streamed: every chunk in memory, one concatenate per field."""
    columns: dict = {}
    for chunk in sorted(out_dir.glob("chunk_*.npz")):
        with np.load(chunk) as data:
            for key in data.files:
                columns.setdefault(key, []).append(data[key])
    with h5py.File(path, "w") as f:
        for key, parts in columns.items():
            f.create_dataset(key, data=np.concatenate(parts), compression="gzip", compression_opts=4)


def assert_same_datasets(expected: Path, actual: Path) -> None:
    with h5py.File(expected) as old, h5py.File(actual) as new:
        assert sorted(old) == sorted(new)
        for key in old:
            for prop in ("dtype", "shape", "maxshape", "chunks", "compression", "compression_opts", "fillvalue"):
                assert getattr(old[key], prop) == getattr(new[key], prop), (key, prop)
            assert old[key][()].tobytes() == new[key][()].tobytes(), key


def test_consolidate_writes_what_it_wrote_before_it_streamed(tmp_path: Path, monkeypatch):
    out = tmp_path / "gaze"
    record(FakeSource(varied_batches(7, 1500)), out, metadata={"device": {"model": "fake"}})
    (out / "chunk_000008.npz.tmp").write_bytes(b"PK\x03\x04")  # a chunk write cut off by a crash: never merged
    monkeypatch.setattr(gaze_recorder, "_BLOCK_BYTES", 200_000)  # 3000-sample blocks; HDF5 chunks 1313, 2625, 10500
    merged_like_before(out, tmp_path / "before.h5")

    h5 = consolidate(out)

    assert_same_datasets(tmp_path / "before.h5", h5)
    with h5py.File(h5) as f:
        assert json.loads(f.attrs["metadata"]) == {"device": {"model": "fake"}}
        assert json.loads(f.attrs["summary"]) == json.loads((out / "summary.json").read_text())
        assert f.attrs["n_chunks"] == 7


def test_ragged_chunks_are_rejected_without_creating_h5(tmp_path: Path):
    out = tmp_path / "gaze"
    out.mkdir()
    batches = varied_batches(4, 50)
    batches[2]["extra"] = np.arange(50)
    del batches[3]["device_time_stamp"]
    for i, batch in enumerate(batches, 1):
        np.savez(out / f"chunk_{i:06d}.npz", **batch)

    with pytest.raises(ValueError, match="schema|fields"):
        consolidate(out)
    assert not (out / "gaze.h5").exists()
    assert not (out / "gaze.h5.tmp").exists()


def test_a_dtype_that_changes_between_chunks_is_promoted_as_before(tmp_path: Path):
    out = tmp_path / "gaze"
    out.mkdir()
    batches = varied_batches(3, 50)
    batches[1]["left_pupil_diameter"] = batches[1]["left_pupil_diameter"].astype(np.float64)
    for i, batch in enumerate(batches, 1):
        np.savez(out / f"chunk_{i:06d}.npz", **batch)
    merged_like_before(out, tmp_path / "before.h5")

    h5 = consolidate(out)

    assert_same_datasets(tmp_path / "before.h5", h5)
    with h5py.File(h5) as f:
        assert f["left_pupil_diameter"].dtype == np.float64


def test_chunk_with_ragged_field_lengths_is_rejected(tmp_path: Path):
    out = tmp_path / "gaze"
    out.mkdir()
    batch = make_batch(3)
    batch["left_pupil_diameter"] = np.arange(2, dtype=np.float32)
    np.savez(out / "chunk_000001.npz", **batch)
    with pytest.raises(ValueError, match="chunk_000001.npz: its gaze fields have different lengths. Move it out"):
        consolidate(out)
    assert not (out / "gaze.h5").exists()


def truncate(chunk: Path) -> None:  # torn by a power loss: the zip directory at its end is gone
    chunk.write_bytes(chunk.read_bytes()[:10_000])


def flip_a_sample(chunk: Path) -> None:  # damaged in a field the summary never reads: found only while merging
    with zipfile.ZipFile(chunk) as z:
        info = z.getinfo("right_pupil_diameter.npy")
    with open(chunk, "r+b") as f:
        f.seek(info.header_offset + 26)
        name_length, extra_length = struct.unpack("<HH", f.read(4))
        f.seek(info.header_offset + 30 + name_length + extra_length + info.file_size - 1)
        last = f.read(1)[0]
        f.seek(-1, 1)
        f.write(bytes([last ^ 0xFF]))


def add_a_column(chunk: Path) -> None:  # a field whose shape differs from the other chunks'
    with np.load(chunk) as data:
        arrays = dict(data)
    arrays["left_pupil_diameter"] = np.stack([arrays["left_pupil_diameter"]] * 2, axis=1)
    np.savez(chunk, **arrays)


@pytest.mark.parametrize(
    ("damage", "error"),
    [(truncate, zipfile.BadZipFile), (flip_a_sample, zipfile.BadZipFile), (add_a_column, ValueError)],
)
def test_an_unusable_chunk_fails_as_before_and_leaves_no_file(tmp_path: Path, monkeypatch, damage, error):
    out = tmp_path / "gaze"
    record(FakeSource(varied_batches(4, 1500)), out)
    damage(out / "chunk_000003.npz")
    monkeypatch.setattr(gaze_recorder, "_BLOCK_BYTES", 200_000)  # chunks 1 and 2 are written before 3 is read
    with pytest.raises(error):
        merged_like_before(out, tmp_path / "before.h5")

    with pytest.raises(error):
        consolidate(out)

    assert not (out / "gaze.h5").exists() and not (out / "gaze.h5.tmp").exists()
    (out / "chunk_000003.npz").unlink()  # set aside, the rest still merges
    with h5py.File(consolidate(out)) as f:
        assert f["system_time_stamp"].shape == (4500,)


def test_consolidation_memory_does_not_grow_with_the_session(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(gaze_recorder, "_BLOCK_BYTES", 200_000)

    def peak(n_chunks: int) -> int:
        out = tmp_path / f"{n_chunks}_chunks"
        out.mkdir()
        for i, batch in enumerate(varied_batches(n_chunks, 1000), 1):
            np.savez(out / f"chunk_{i:06d}.npz", **batch)
        tracemalloc.start()
        try:
            consolidate(out)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(2)  # first-call allocations
    short, long = peak(10), peak(60)
    assert long - short < 560_000  # a tenth of the 5.6 MB in the 50 more chunks (1000 samples of 112 bytes each)


# ---- run() and import isolation ------------------------------------------------------------


def test_run_records_until_stop_event_then_consolidates(tmp_path: Path):
    source = FakeSource(sequential_batches(3))
    stop = threading.Event()
    threading.Thread(target=lambda: (source.exhausted.wait(10), stop.set()), daemon=True).start()
    summary = run(tmp_path / "gaze", source, {"device": {"model": "fake"}}, stop, flush_interval_s=0.01)
    assert summary.n_samples == 180 and summary.status == "complete"
    assert (tmp_path / "gaze" / "gaze.h5").exists()


def test_importing_recorder_pulls_in_no_tobii_research():
    code = (
        f"import sys; sys.path.insert(0, {SRC!r}); import studytrace.gaze_recorder; "
        "assert 'tobii_research' not in sys.modules, 'tobii_research imported by the recorder'; "
        "assert 'TittaPy_v2' not in sys.modules, 'TittaPy must be imported lazily by the real source only'"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_recent_loss_recovers_independently_of_lifetime_total(tmp_path):
    recorder = GazeRecorder(FakeSource([]), tmp_path, 5)
    for i, expected in enumerate([100, 50, 0]):
        recorder._pending.append(make_batch(60, start_us=(i + 1) * 1_000_000, valid=i > 0))
        recorder._flush_pending()
        recorder._write_status()
        status = json.loads((tmp_path / "status.json").read_text())
        assert status["recent_loss_pct"] == expected
        assert status["n_missing"] == 60


def test_a_minute_without_eyes_is_logged_as_an_absence_and_a_glance_away_is_not(tmp_path):
    recorder = GazeRecorder(FakeSource([]), tmp_path, 5)

    def flush(n, start_s, valid):
        recorder._pending.append(make_batch(n, start_us=int(start_s * 1e6), valid=valid))
        recorder._flush_pending()
        recorder._write_status()
        return json.loads((tmp_path / "status.json").read_text())

    flush(60, 1, True)
    assert flush(30 * 60, 2, False)["eyes_absent_s"] == 30  # half a minute looking at notes
    assert flush(120, 32, True)["away"] == {"n": 0, "s": 0.0, "last": None, "n_samples": 0, "n_missing": 0}
    away = flush(70 * 60, 34, False)  # then gone for 70 s
    assert away["eyes_absent_s"] == 70 and away["away"]["n"] == 0
    back = flush(120, 104, True)
    assert back["away"]["n"] == 1 and back["away"]["s"] == pytest.approx(70.02, abs=0.05)
    assert (back["away"]["n_samples"], back["away"]["n_missing"]) == (4200, 4200)  # for the loss at the desk
    assert back["eyes_absent_s"] == 0
    (row,) = [json.loads(line) for line in (tmp_path / "absences.jsonl").read_text().splitlines()]
    assert (row["from_system_us"], row["to_system_us"]) == (int(32e6 + 119 * 1e6 / 60), int(104e6))
    assert back["away"]["last"] == [row["from_unix_ms"], row["to_unix_ms"]]
    assert row["to_unix_ms"] - row["from_unix_ms"] == pytest.approx(70_017, abs=1)


def test_a_moment_of_eyes_in_a_break_does_not_end_it_and_poor_tracking_is_no_break(tmp_path):
    recorder = GazeRecorder(FakeSource([]), tmp_path, 5)

    def flush(*batches):
        recorder._pending.extend(batches)
        recorder._flush_pending()
        recorder._write_status()
        return json.loads((tmp_path / "status.json").read_text())

    # As in the pilot P44: 55 s without eyes, 4 samples with them over 0.45 s, then 25 s more.
    away = flush(
        make_batch(120, start_us=1_000_000),
        make_batch(55 * 60, start_us=3_000_000, valid=False),
        make_batch(4, start_us=58_200_000, rate_hz=4 / 0.6),
        make_batch(25 * 60, start_us=59_000_000, valid=False),
    )
    assert away["eyes_absent_s"] == 81 and away["away"]["n"] == 0
    back = flush(make_batch(120, start_us=84_000_000))
    assert back["away"]["n"] == 1 and back["away"]["last"] is not None
    assert (back["away"]["n_samples"], back["away"]["n_missing"]) == (3300 + 4 + 1500, 3300 + 1500)
    # Two minutes of eyes found for half a second in every 3.5: the tracker struggles, the participant is there.
    for k in range(35):
        start = 90_000_000 + k * 3_500_000
        flush(make_batch(30, start_us=start), make_batch(180, start_us=start + 500_000, valid=False))
    assert flush(make_batch(120, start_us=213_000_000))["away"]["n"] == 1


def test_an_absence_inside_one_saved_chunk_is_found_too(tmp_path):
    recorder = GazeRecorder(FakeSource([]), tmp_path, 5)  # chunks merge while the disk refuses writes
    for start_s, n, valid in ((1, 60, True), (2, 90 * 60, False), (92, 120, True)):
        recorder._pending.append(make_batch(n, start_us=int(start_s * 1e6), valid=valid))
    recorder._flush_pending()
    recorder._write_status()
    assert json.loads((tmp_path / "status.json").read_text())["away"]["n"] == 1


def test_the_stop_warns_of_absences_and_says_which_a_check_followed(tmp_path):
    gaze = tmp_path / "S01" / "gaze"
    gaze.mkdir(parents=True)
    assert gaze_recorder.absence_warnings(gaze) == [] and gaze_recorder.checked_after([], [{"shown_unix_ms": [5]}]) == 0
    spans = [(1_000_000, 1_120_000), (2_000_000, 2_300_000), (3_000_000, 3_090_000)]
    (gaze / "absences.jsonl").write_text(
        "".join(json.dumps({"from_unix_ms": a, "to_unix_ms": b}) + "\n" for a, b in spans) + "{torn"
    )
    checks = [
        {"shown_unix_ms": [1_200_000, 1_210_000], "left": {"accuracy_deg": 0.6}},  # after the 1st
        {"shown_unix_ms": [2_900_000, 2_910_000], "left": None, "right": {"accuracy_deg": 0.9}},  # after the 2nd
        {"shown_unix_ms": [3_100_000, 3_110_000], "left": None, "right": None},  # after the 3rd, but found no eyes
    ]
    (gaze.parent / "accuracy_checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks))
    assert gaze_recorder.absence_warnings(gaze) == [
        "The tracker found no eyes for a minute or more 3 times (8.5 min in all; see gaze/absences.jsonl), while the "
        "participant was away or looked off the recorded screen: accuracy after a break can differ, and an accuracy "
        "check followed 2 of them."
    ]
    (gaze / "absences.jsonl").write_text(json.dumps({"from_unix_ms": 3_000_000, "to_unix_ms": 3_090_000}) + "\n")
    assert gaze_recorder.absence_warnings(gaze)[0].endswith("and no accuracy check followed it.")


# ---- tracker outages in a session that runs for hours ---------------------------------------


class Outage:
    """A scripted tracker on a fake clock (one second per drain): batches, "lost" (an error), "quiet" (no samples)."""

    def __init__(self, script, clock):
        self.script, self.clock = list(script), clock
        self.reconnects, self.stopped = 0, False
        self.exhausted = threading.Event()

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def now_us(self):
        return 9_000_000

    def reconnect(self):
        self.reconnects += 1

    def consume(self):
        self.clock[0] += 1_000_000_000
        if not self.script:
            self.exhausted.set()
            return {}
        item = self.script.pop(0)
        if item == "lost":
            raise TrackerLost("USB device disconnected")
        return {} if item == "quiet" else item


def outage_rows(folder):
    return [json.loads(line) for line in (folder / "outages.jsonl").read_text().splitlines()]


@pytest.fixture
def clock(monkeypatch):
    now = [1_700_000_000_000_000_000]
    monkeypatch.setattr(gaze_recorder, "time", type("Clock", (), {"time_ns": staticmethod(lambda: now[0])}))
    return now


def test_an_unplugged_tracker_is_reconnected_and_its_calibration_restored(tmp_path, clock):
    batches = sequential_batches(4)
    source = Outage([batches[0], batches[1], *["lost"] * 90, batches[2], batches[3]], clock)
    restored = []
    summary = record(source, tmp_path / "gaze", restore=lambda: restored.append(1) or {"reapplied": True})
    assert summary.status == "complete" and summary.n_samples == 240  # before and after the outage
    assert source.reconnects >= 90 and restored == [1]
    (row,) = outage_rows(tmp_path / "gaze")
    assert row["reason"] == "TrackerLost: USB device disconnected"
    assert row["to_unix_ms"] - row["from_unix_ms"] == 90_000
    assert row["calibration"] == "restored"
    assert row["first_sample_system_time_us"] == int(batches[2]["system_time_stamp"][0])
    assert row["calibration_restored_system_time_us"] == 9_000_000
    status = json.loads((tmp_path / "gaze" / "status.json").read_text())
    assert status["lost"] is None and status["n_outages"] == 1 and status["calibration_problem"] is None
    warnings = gaze_recorder.outage_warnings(tmp_path / "gaze")
    assert warnings[0] == "The tracker stream stopped once (1.5 min without gaze in all); see gaze/outages.jsonl."
    assert "drop the samples between" in warnings[1]


def test_a_stream_that_goes_quiet_is_reopened_and_a_short_gap_only_checks_the_calibration(tmp_path, clock):
    batches = sequential_batches(5)
    source = Outage([batches[0], *["quiet"] * 12, batches[1], batches[2], *["quiet"] * 35, batches[3]], clock)
    summary = record(source, tmp_path / "gaze", restore=lambda: {"reapplied": False})
    assert summary.status == "complete" and summary.n_samples == 240
    short, long = outage_rows(tmp_path / "gaze")
    assert short["reason"] == "no samples" and short["calibration"] == "kept"
    assert long["reason"].startswith("no samples for 30 s") and long["calibration"] == "kept"
    assert source.reconnects >= 1  # reopened only in the long one
    assert gaze_recorder.outage_warnings(tmp_path / "gaze") == [
        "The tracker stream stopped 2 times (47 s without gaze in all); see gaze/outages.jsonl."
    ]


def test_a_calibration_that_cannot_be_restored_is_reported_until_the_end(tmp_path, clock):
    batches = sequential_batches(3)

    def fails():
        raise RuntimeError("the tracker does not hold it")

    source = Outage([batches[0], "lost", "lost", batches[1], batches[2]], clock)
    summary = record(source, tmp_path / "gaze", restore=fails)
    assert summary.n_samples == 180  # kept: the analyst decides, warned
    (row,) = outage_rows(tmp_path / "gaze")
    assert row["calibration"] == "not restored: RuntimeError: the tracker does not hold it"
    status = json.loads((tmp_path / "gaze" / "status.json").read_text())
    assert "stop and recalibrate" in status["calibration_problem"]
    assert "could not be restored" in gaze_recorder.outage_warnings(tmp_path / "gaze")[-1]


def test_an_outage_is_not_counted_as_the_participant_away(tmp_path, clock):
    before, after = make_batch(60, start_us=1_000_000), make_batch(60, start_us=200_000_000)  # 3 min apart
    record(Outage([before, *["lost"] * 5, after], clock), tmp_path / "gaze")
    assert len(outage_rows(tmp_path / "gaze")) == 1
    assert not (tmp_path / "gaze" / "absences.jsonl").exists()
    assert json.loads((tmp_path / "gaze" / "status.json").read_text())["away"]["n"] == 0


def test_an_outage_in_a_break_neither_ends_it_nor_counts_towards_it(tmp_path, clock):
    script = [
        make_batch(300, start_us=1_000_000),  # eyes until 6 s
        make_batch(45 * 60, start_us=6_000_000, valid=False),  # none until 51 s
        *["lost"] * 15,  # nothing from the tracker until 66 s
        make_batch(40 * 60, start_us=66_000_000, valid=False),  # none until 106 s
        make_batch(120, start_us=106_000_000),
    ]
    record(Outage(script, clock), tmp_path / "gaze")
    (row,) = gaze_recorder.absences(tmp_path / "gaze")  # 85 s without eyes in the 100 s
    assert (row["from_system_us"], row["to_system_us"]) == (int(1e6 + 299 * 1e6 / 60), 106_000_000)
    script[17:] = [make_batch(10 * 60, start_us=66_000_000, valid=False), make_batch(120, start_us=76_000_000)]
    record(Outage(script, clock), tmp_path / "short")  # 70 s, but 55 s of them without eyes
    assert gaze_recorder.absences(tmp_path / "short") == []


def test_an_outage_while_the_disk_refuses_writes_is_not_counted_as_the_participant_away(tmp_path, clock, monkeypatch):
    refusals = [OSError("disk full")]
    write = gaze_recorder._write_chunk

    def flaky(path, arrays):
        if refusals:
            raise refusals.pop()
        write(path, arrays)

    monkeypatch.setattr(gaze_recorder, "_write_chunk", flaky)
    before, after = make_batch(60, start_us=1_000_000), make_batch(120, start_us=200_000_000)
    record(Outage([before, *["lost"] * 5, after], clock), tmp_path / "gaze")
    assert not refusals and not (tmp_path / "gaze" / "absences.jsonl").exists()


def test_an_absence_still_running_at_the_stop_is_logged_for_the_loss_but_not_counted(tmp_path):
    eyes, gone = make_batch(600, start_us=1_000_000), make_batch(300 * 60, start_us=11_000_000, valid=False)
    record(FakeSource([eyes, gone]), tmp_path / "gaze")
    assert gaze_recorder.absences(tmp_path / "gaze") == [] and gaze_recorder.absence_warnings(tmp_path / "gaze") == []
    (row,) = gaze_recorder.absences(tmp_path / "gaze", until_stop=True)
    assert row["until_stop"] is True and row["s"] == 300.0
    away = json.loads((tmp_path / "gaze" / "status.json").read_text())["away"]
    assert away["n"] == 0 and (away["n_samples"], away["n_missing"]) == (17_999, 17_999)


def test_a_counting_error_never_stops_the_recording(tmp_path, monkeypatch):
    recorder = GazeRecorder(FakeSource([]), tmp_path, 5)
    monkeypatch.setattr(recorder._stats, "add", lambda arrays: 1 / 0)
    recorder._pending.append(make_batch(60))
    recorder._flush_pending()
    assert recorder._next_chunk == 2 and recorder._pending == [] and (tmp_path / "chunk_000001.npz").exists()


def test_a_tracker_that_never_returns_ends_interrupted_with_its_samples(tmp_path, clock):
    source = Outage([*sequential_batches(2), *["lost"] * 5], clock)
    summary = record(source, tmp_path / "gaze")
    assert summary.status == "interrupted" and summary.n_samples == 120
    assert not (tmp_path / "gaze" / "outages.jsonl").exists()  # an outage is logged when it ends


def test_the_recorder_saves_a_clock_pair_each_minute(tmp_path, monkeypatch):
    monkeypatch.setattr(gaze_recorder, "CLOCK_EVERY_S", 0.02)
    pairs = iter(range(1000))
    rec = GazeRecorder(
        FakeSource(sequential_batches(40)), tmp_path / "gaze", 0.01, clock=lambda: {"wall_ns": next(pairs)}
    )
    rec.start()
    time.sleep(0.3)
    rec.stop()
    rows = [json.loads(line) for line in (tmp_path / "gaze" / "clock_pairs.jsonl").read_text().splitlines()]
    assert len(rows) >= 3 and [row["wall_ns"] for row in rows] == list(range(len(rows)))


# ---- the tracker's sampling rate -----------------------------------------------------------


class FakeEyeTracker:
    """TittaPy's ``EyeTracker``: ``frequency`` can be set, to one of ``supported_frequencies``."""

    def __init__(self, address, rate=120.0, offered=(60.0, 120.0, 250.0), model="Tobii Pro Fusion", openness=True):
        self.address, self.model, self.frequency, self.supported_frequencies = (address, model, rate, offered)
        self.set_to = []
        self.capabilities = ["has_gaze_data", "has_eye_openness_data"] if openness else ["has_gaze_data"]
        self.openness = False
        self.refuse_openness = False  # starting gaze fails while eye openness is on

    def set_include_eye_openness_in_gaze(self, include):
        self.openness = include
        return True

    def __setattr__(self, name, value):
        if name == "frequency" and "frequency" in self.__dict__:
            self.set_to.append(value)
        super().__setattr__(name, value)

    def start(self, stream):
        if self.openness and self.refuse_openness:
            raise RuntimeError("no eye openness stream")

    def stop(self, stream, clear=False):
        pass


def fake_titta(monkeypatch, *, rate=120.0, **tracker):
    import types

    connections = []

    def connect(address):  # a tracker that lost power comes back at its default rate
        connections.append(FakeEyeTracker(address, rate, **tracker))
        return connections[-1]

    module = types.SimpleNamespace(
        EyeTracker=connect,
        find_all_eye_trackers=lambda: [{"address": "tet-tcp://1"}],
        capability=types.SimpleNamespace(has_eye_openness_data="has_eye_openness_data"),
    )
    monkeypatch.setitem(sys.modules, "TittaPy_v2", module)
    return connections


def test_the_real_source_holds_the_chosen_rate_after_every_reconnect(monkeypatch):
    connections = fake_titta(monkeypatch)
    source = gaze_recorder.TittaPyGazeSource(rate_hz=250)
    source.start()
    source.reconnect()
    assert [(et.set_to, et.frequency) for et in connections] == [([250.0], 250.0), ([250.0], 250.0)]


def test_the_real_source_keeps_a_rate_that_is_already_set_and_by_default_the_trackers_own(monkeypatch):
    connections = fake_titta(monkeypatch, rate=60.0)
    gaze_recorder.TittaPyGazeSource(rate_hz=60).start()
    gaze_recorder.TittaPyGazeSource().start()
    assert [et.set_to for et in connections] == [[], []]


def test_eye_openness_is_saved_where_the_tracker_gives_it(monkeypatch):
    connections = fake_titta(monkeypatch)
    source = gaze_recorder.TittaPyGazeSource()
    source.start()
    source.reconnect()
    assert [et.openness for et in connections] == [True, True]
    # The Fusion gives it at 120 Hz or lower only; the Spark not at all.
    for kw in ({"rate": 250.0}, {"model": "Tobii Pro Spark", "openness": False, "rate": 60.0}):
        connections = fake_titta(monkeypatch, **kw)
        gaze_recorder.TittaPyGazeSource().start()
        assert connections[0].openness is False


def test_a_tracker_that_claims_eye_openness_it_does_not_give_still_records_gaze(monkeypatch):
    connections = fake_titta(monkeypatch)
    original = FakeEyeTracker.__init__

    def refusing(self, *args, **kw):
        original(self, *args, **kw)
        self.refuse_openness = True

    monkeypatch.setattr(FakeEyeTracker, "__init__", refusing)
    gaze_recorder.TittaPyGazeSource().start()
    assert connections[0].openness is False


def test_a_rate_the_tracker_does_not_offer_is_refused_with_the_rates_it_does(monkeypatch):
    connections = fake_titta(monkeypatch)
    with pytest.raises(ValueError, match="The Tobii Pro Fusion does not record at 90 Hz. It offers 60, 120, 250 Hz."):
        gaze_recorder.TittaPyGazeSource(rate_hz=90).device_info()
    assert connections[0].set_to == []
