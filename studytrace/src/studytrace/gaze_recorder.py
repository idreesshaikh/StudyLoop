"""Continuous raw gaze recorder (TittaPy), built to survive a crash during a 90-minute session.

Samples are drained from the tracker buffer every ``flush_interval_s`` and written as numbered
``chunk_NNNNNN.npz`` files (temp file + atomic rename), so a crash loses seconds, not the session.
``consolidate`` merges the chunks into ``gaze.h5`` and also works on the chunks of a crashed run.
Invalid and missing samples are never dropped. TittaPy is imported lazily by the real source only;
``tobii_research`` is never imported here.
"""

import json
import math
import os
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from .storage import write_json


class TrackerLost(RuntimeError):
    """The eye tracker stopped delivering samples (unplugged, crashed, runtime gone)."""


QUIET_S = 10.0  # a tracker streams samples even with no eyes in view, so this long without any is an outage
RECONNECT_AFTER_S = 30.0  # ... and after this long, the connection is opened again
OUTAGES = "outages.jsonl"
CLOCK_PAIRS = "clock_pairs.jsonl"  # one tracker/wall clock pair a minute: drift over hours, and a crash keeps them
CLOCK_EVERY_S = 60.0
AWAY_S = 60.0  # this long with samples but no eyes in them: the participant left the desk or looked off the screen
# Eyes found for less than RETURN_S between two gaps of LONG_GAP_S or more (a reflection, or someone passing, taken
# for an eye) do not end an absence. Time the tracker sent nothing (an outage) does not count towards one.
LONG_GAP_S = 5.0
RETURN_S = 1.0
ABSENCES = "absences.jsonl"


class GazeSource(Protocol):
    def start(self) -> None: ...

    def consume(self) -> dict: ...  # all pending samples as equal-length arrays keyed like GAZE_FIELDS

    def stop(self) -> None: ...


@dataclass(frozen=True)
class RecordingSummary:
    n_samples: int
    n_missing: int  # both eyes invalid
    missing_pct: float
    effective_rate_hz: float
    duration_s: float  # first to last sample timestamp
    n_chunks: int
    status: str  # "complete" | "interrupted" | "failed" | "recovered"
    n_unsaved: int = 0
    max_gap_ms: float = 0.0
    n_dropped_est: int = 0  # samples the tracker never delivered, estimated from timestamp gaps


class GazeDiskError(OSError):
    """Samples could not be written to disk; ``summary`` says how much was saved."""

    def __init__(self, message: str, summary: RecordingSummary):
        super().__init__(message)
        self.summary = summary


class _Stats:
    def __init__(self):
        self.n = self.missing = self.chunks = self.dropped = 0
        self.first_us: int | None = None
        self.last_us: int | None = None
        self.max_gap_us = 0
        self._nominal_us: float | None = None
        # Samples are kept as (tracker time, index, samples without eyes up to it). The last with an eye in it (the
        # first sample before any); while an absence may be running, the eye before its first long gap and the first
        # eye after its latest; and the outages since then, as (from_us, to_us) between their samples.
        self._eyes: tuple[int, int, int] | None = None
        self._away: tuple[int, int, int] | None = None
        self._back: tuple[int, int, int] | None = None
        self._blind: list[tuple[int, int]] = []
        self.away_samples = self.away_missing = 0  # inside the absences, all of them without eyes but stray ones

    def add(self, arrays: dict) -> list:
        """Count the samples; return the absences that ended in them: ``(from_us, to_us)`` pairs of tracker time
        between samples with an eye in them, at least ``AWAY_S`` apart."""
        ts = np.asarray(arrays["system_time_stamp"], dtype=np.int64)
        if len(ts) == 0:
            return []
        either = np.asarray(arrays["left_gaze_point_valid"], dtype=bool) | np.asarray(
            arrays["right_gaze_point_valid"], dtype=bool
        )
        lost = np.cumsum(~either)
        if self._eyes is None:
            self._eyes = (int(ts[0]), self.n, self.missing + int(lost[0]))
        at = np.flatnonzero(either)
        seen_t = np.concatenate([[self._eyes[0]], ts[at]])
        seen_i = np.concatenate([[self._eyes[1]], self.n + at])
        seen_m = np.concatenate([[self._eyes[2]], self.missing + lost[at]])

        def eye(k):
            return int(seen_t[k]), int(seen_i[k]), int(seen_m[k])

        absences = []
        for k in np.flatnonzero(np.diff(seen_t) >= LONG_GAP_S * 1e6):
            gap_from, gap_to = eye(k), eye(k + 1)
            if self._without_outages(gap_from[0], gap_to[0]) < LONG_GAP_S * 1e6:
                continue
            if self._away is not None and gap_from[0] - self._back[0] >= RETURN_S * 1e6:
                absences += self._close()  # the eyes before this gap stayed: the absence ended where they came back
            if self._away is None:
                self._away = gap_from
            self._back = gap_to
        self._eyes = eye(len(seen_t) - 1)
        if self._away is not None and self._eyes[0] - self._back[0] >= RETURN_S * 1e6:
            absences += self._close()
        self._blind = [span for span in self._blind if span[1] > (self._away or self._eyes)[0]]
        self.n += len(ts)
        self.missing += int(len(ts) - either.sum())
        gaps = np.diff(ts)
        if self.last_us is not None:
            gaps = np.append(gaps, ts[0] - self.last_us)
        if gaps.size:
            self.max_gap_us = max(self.max_gap_us, int(gaps.max()))
            if len(ts) > 2:
                self._nominal_us = float(np.median(np.diff(ts)))  # this chunk's sample interval
            if self._nominal_us:
                late = gaps[gaps > 1.5 * self._nominal_us]
                self.dropped += int(np.round(late / self._nominal_us).sum() - len(late))
        self.first_us = int(ts[0]) if self.first_us is None else self.first_us
        self.last_us = int(ts[-1])
        self.chunks += 1
        return absences

    def _without_outages(self, from_us: int, to_us: int) -> int:
        """Microseconds from ``from_us`` to ``to_us`` that samples arrived in."""
        blind = sum(max(0, min(b, to_us) - max(a, from_us)) for a, b in self._blind)
        return to_us - from_us - blind

    def _close(self) -> list:
        (from_us, from_i, from_m), (to_us, to_i, to_m) = self._away, self._back
        self._away = self._back = None
        if self._without_outages(from_us, to_us) < AWAY_S * 1e6:
            return []
        self.away_samples += to_i - from_i - 1
        self.away_missing += to_m - from_m
        return [(from_us, to_us)]

    def outage(self, from_us: int, to_us: int) -> None:
        """No samples arrived between these two: that time is the outage's, never the participant's."""
        if to_us > from_us:
            self._blind.append((from_us, to_us))

    def finish(self) -> tuple[list, tuple[int, int] | None]:
        """At the stop: the absences the last samples ended, and the one still running at the last sample (from the
        last eye to the last sample), if any."""
        if self._eyes is None or self.last_us is None:
            return [], None
        if self._away is not None and self._without_outages(self._eyes[0], self.last_us) < LONG_GAP_S * 1e6:
            return self._close(), None  # the eyes were back at the stop
        (from_us, from_i, from_m) = self._away or self._eyes
        self._away = self._back = None
        self._eyes = (self.last_us, self.n - 1, self.missing)
        if self._without_outages(from_us, self.last_us) < AWAY_S * 1e6:
            return [], None
        self.away_samples += self.n - 2 - from_i  # strictly inside, as for the others: the last sample is the end
        self.away_missing += self.missing - 1 - from_m
        return [], (from_us, self.last_us)

    def eyes_absent_s(self) -> float | None:
        """How long the participant has been away (no eyes, or only stray ones, in the newest samples), in seconds;
        None before any sample."""
        if self._eyes is None or self.last_us is None:
            return None
        since = (self._away or self._eyes)[0]
        return max(0.0, self._without_outages(since, self.last_us) / 1e6)

    def summary(self, status: str, n_unsaved: int = 0) -> RecordingSummary:
        span_s = (self.last_us - self.first_us) / 1e6 if self.n > 1 else 0.0
        return RecordingSummary(
            n_samples=self.n,
            n_missing=self.missing,
            missing_pct=100.0 * self.missing / self.n if self.n else 0.0,
            effective_rate_hz=(self.n - 1) / span_s if span_s > 0 else 0.0,
            duration_s=span_s,
            n_chunks=self.chunks,
            status=status,
            n_unsaved=n_unsaved,
            max_gap_ms=self.max_gap_us / 1000.0,
            n_dropped_est=self.dropped,
        )


def _normalize(batch: dict) -> dict | None:
    if not batch:
        return None
    arrays = {k: np.asarray(v) for k, v in batch.items()}
    if "system_time_stamp" not in arrays:
        raise ValueError("gaze batch has no system_time_stamp")
    n = len(arrays["system_time_stamp"])
    if n == 0:
        return None
    if any(len(v) != n for v in arrays.values()):
        raise ValueError("gaze batch arrays have different lengths")
    return arrays


def _concat(batches: list) -> dict:
    keys = list(batches[0])
    if any(set(b) != set(keys) for b in batches):
        raise ValueError("gaze batches have different fields")
    return {k: np.concatenate([b[k] for b in batches]) for k in keys}


def _write_chunk(path: Path, arrays: dict) -> None:
    tmp = path.parent / (path.name + ".tmp")
    with open(tmp, "wb") as f:
        np.savez(f, **arrays)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:  # make the rename itself durable (directory fsync is not supported everywhere)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _chunk_files(out_dir: Path) -> list:
    return sorted(Path(out_dir).glob("chunk_*.npz"))


class GazeRecorder:
    def __init__(
        self,
        source: GazeSource,
        out_dir: Path,
        flush_interval_s: float,
        metadata: dict | None = None,
        restore: Callable[[], dict] | None = None,
        clock: Callable[[], dict] | None = None,
    ):
        """``restore`` puts the session's calibration back on the tracker and returns ``{"reapplied": bool}``;
        it runs whenever samples return after an outage, because a tracker that lost power lost its calibration."""
        self._out = Path(out_dir)
        if _chunk_files(self._out):
            raise FileExistsError(f"{self._out} already holds gaze chunks; refusing to overwrite")
        self._out.mkdir(parents=True, exist_ok=True)
        self._source = source
        self._interval = flush_interval_s
        self._metadata = metadata
        self._stats = _Stats()
        self._recent = deque(maxlen=2)
        self._pending: list = []
        self._schema_keys: set[str] | None = None
        self._next_chunk = 1
        self._last_error: OSError | None = None
        self._schema_error: ValueError | None = None
        self._lost: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._summary: RecordingSummary | None = None
        self._last_batch_ms: int | None = None
        self._failure: GazeDiskError | None = None
        self._restore = restore
        self._clock = clock
        self._clock_due: float | None = None
        self._started_ms: int | None = None
        self._outages = 0
        self._outage_ms = 0
        self._calibration_problem: str | None = None
        self._away_n = 0
        self._away_s = 0.0
        self._away_last: list | None = None  # [from_unix_ms, to_unix_ms] of the newest absence

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("recorder already started")
        if self._metadata is not None:
            write_json(self._out / "recording_meta.json", self._metadata)
        self._source.start()
        self._started_ms = time.time_ns() // 1_000_000
        self._write_status()
        self._thread = threading.Thread(target=self._loop, name="gaze-writer", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.wait(self._interval):
            self._drain()
            self._write_status()
            self._pair_clocks()

    def _pair_clocks(self) -> None:
        if self._clock is None:
            return
        now = time.monotonic()
        if self._clock_due is None:
            self._clock_due = now + CLOCK_EVERY_S
        if now < self._clock_due:
            return
        self._clock_due = now + CLOCK_EVERY_S
        try:
            pair = self._clock()
            with open(self._out / CLOCK_PAIRS, "a", encoding="utf-8") as f:
                f.write(json.dumps(pair) + "\n")
        except Exception:
            pass  # a missed pair costs resolution, never the recording

    def _drain(self, reconnect: bool = True) -> None:
        """Save what the tracker has. A lost tracker is opened again at every later drain until it answers: an
        unplugged cable must cost the minutes it was out, not the rest of a session that runs for hours."""
        if self._schema_error is not None:
            return
        now = time.time_ns() // 1_000_000
        last = self._last_batch_ms if self._last_batch_ms is not None else self._started_ms
        try:
            if self._lost is None and last is not None and now - last >= RECONNECT_AFTER_S * 1000:
                self._lost = f"no samples for {(now - last) / 1000:.0f} s"
            if self._lost is not None and reconnect and hasattr(self._source, "reconnect"):
                self._source.reconnect()
            arrays = _normalize(self._source.consume())
        except Exception as exc:  # TrackerLost or a malformed batch: keep what is on disk and try again
            self._lost = f"{type(exc).__name__}: {exc}"
            return
        if arrays is not None and self._schema_keys is not None and set(arrays) == self._schema_keys:
            if self._lost is not None or (last is not None and now - last >= QUIET_S * 1000):
                self._resumed(last if last is not None else now, now, arrays)
        if arrays is not None:
            keys = set(arrays)
            if self._schema_keys is None:
                self._schema_keys = keys
            elif keys != self._schema_keys:
                self._pending.append(arrays)
                self._schema_error = ValueError("tracker batches have different fields")
                self._lost = f"malformed gaze batches: {self._schema_error}"
                return
            self._pending.append(arrays)
            self._last_batch_ms = time.time_ns() // 1_000_000
        self._flush_pending()

    def _resumed(self, from_ms: int, to_ms: int, arrays: dict) -> None:
        """Samples are back after an outage: put the calibration back before trusting them, and log the outage."""
        record = {
            "from_unix_ms": from_ms,
            "to_unix_ms": to_ms,
            "reason": self._lost or "no samples",
            "first_sample_system_time_us": int(arrays["system_time_stamp"][0]),
        }
        self._lost = None
        self._outages += 1
        self._outage_ms += to_ms - from_ms
        before = self._pending[-1]["system_time_stamp"][-1] if self._pending else self._stats.last_us
        if before is not None:  # time without samples is the outage's, not the participant's
            self._stats.outage(int(before), int(arrays["system_time_stamp"][0]))
        if self._restore is None:
            record["calibration"] = "not checked"
        else:
            self._write_status()  # restoring can take seconds; keep the heartbeat fresh
            try:
                reapplied = bool(self._restore().get("reapplied"))
            except Exception as exc:
                record["calibration"] = f"not restored: {type(exc).__name__}: {exc}"
                self._calibration_problem = (
                    "The tracker came back without the session's calibration, and restoring it failed. "
                    "Gaze from now on is not calibrated: stop and recalibrate."
                )
            else:
                record["calibration"] = "restored" if reapplied else "kept"
                self._calibration_problem = None
                if reapplied and hasattr(self._source, "now_us"):  # samples before this used the tracker's default
                    record["calibration_restored_system_time_us"] = int(self._source.now_us())
        try:
            with open(self._out / OUTAGES, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            pass

    def _write_status(self) -> None:
        """A heartbeat used by ``studytrace status``: is gaze still arriving and being saved?"""
        recent_n = sum(n for n, _ in self._recent)
        status = {
            "unix_ms": time.time_ns() // 1_000_000,
            "n_samples_saved": self._stats.n,
            "n_missing": self._stats.missing,
            "recent_loss_pct": 100 * sum(m for _, m in self._recent) / recent_n if recent_n else None,
            "n_unsaved": int(sum(len(b["system_time_stamp"]) for b in self._pending)),
            "last_samples_unix_ms": self._last_batch_ms,
            "lost": self._lost,
            "n_outages": self._outages,
            "outage_s": self._outage_ms / 1000,
            "calibration_problem": self._calibration_problem,
            "away": {
                "n": self._away_n,
                "s": round(self._away_s, 1),
                "last": self._away_last,
                "n_samples": self._stats.away_samples,  # inside every absence, the one running at a stop included
                "n_missing": self._stats.away_missing,
            },
            "eyes_absent_s": None if (absent := self._stats.eyes_absent_s()) is None else round(absent, 1),
        }
        try:  # a full disk must never kill the writer thread
            write_json(self._out / "status.json", status, overwrite=True)
        except OSError:
            pass

    def _flush_pending(self) -> None:
        if not self._pending or self._schema_error is not None:
            return
        try:
            merged = _concat(self._pending)
        except (KeyError, ValueError) as exc:
            # A tracker/API schema change must not kill the writer thread. Keep prior chunks and
            # report these buffered samples as unsaved so the session is visibly incomplete.
            self._schema_error = exc if isinstance(exc, ValueError) else ValueError(str(exc))
            self._lost = f"malformed gaze batches: {exc}"
            return
        path = self._out / f"chunk_{self._next_chunk:06d}.npz"
        try:
            _write_chunk(path, merged)
        except OSError as exc:  # keep the samples in memory and retry at the next flush
            self._last_error = exc
            return
        self._next_chunk += 1
        self._pending.clear()
        self._last_error = None
        try:  # the samples are on disk: counting them must never stop the recording
            before = self._stats.missing
            absences = self._stats.add(merged)
            self._recent.append((len(merged["system_time_stamp"]), self._stats.missing - before))
        except Exception:
            return
        if absences:
            self._log_absences(absences)

    def _log_absences(self, absences: list, until_stop: bool = False) -> None:
        """Count each absence and append it to ``absences.jsonl`` with tracker and approximate wall-clock times (the
        clock pairs convert the tracker's exactly). One still running at the stop is marked ``until_stop`` and not
        counted. Never raises: an absence is a note, the samples are what matter."""
        try:
            if hasattr(self._source, "now_us"):  # the two clocks read back to back
                offset_ms = time.time_ns() / 1e6 - self._source.now_us() / 1e3
            else:
                offset_ms = time.time_ns() / 1e6 - self._stats.last_us / 1e3
        except Exception:
            offset_ms = time.time_ns() / 1e6 - self._stats.last_us / 1e3
        rows = []
        for from_us, to_us in absences:
            span = [round(from_us / 1e3 + offset_ms), round(to_us / 1e3 + offset_ms)]
            seconds = (to_us - from_us) / 1e6
            row = {
                "from_system_us": from_us,
                "to_system_us": to_us,
                "from_unix_ms": span[0],
                "to_unix_ms": span[1],
                "s": round(seconds, 1),
            }
            if until_stop:
                row["until_stop"] = True
            else:
                self._away_n += 1
                self._away_s += seconds
                self._away_last = span
            rows.append(row)
        try:
            with open(self._out / ABSENCES, "a", encoding="utf-8") as f:
                f.writelines(json.dumps(row) + "\n" for row in rows)
        except OSError:
            pass

    def stop(self) -> RecordingSummary:
        if self._failure is not None:
            raise self._failure
        if self._summary is not None:
            return self._summary
        if self._thread is None:
            raise RuntimeError("recorder was never started")
        self._stop_event.set()
        self._thread.join()
        try:
            self._source.stop()
        except Exception as exc:
            self._lost = self._lost or f"tracker stop failed: {type(exc).__name__}: {exc}"
        self._drain(reconnect=False)  # collect samples left in the SDK buffer when the stream stopped
        self._flush_pending()
        try:
            ended, running = self._stats.finish()
        except Exception:
            ended, running = [], None
        if ended:
            self._log_absences(ended)
        if running:
            self._log_absences([running], until_stop=True)
        self._write_status()
        unsaved = int(sum(len(b["system_time_stamp"]) for b in self._pending))
        status = "failed" if unsaved else ("interrupted" if self._lost else "complete")
        self._summary = self._stats.summary(status, unsaved)
        try:
            write_json(self._out / "summary.json", asdict(self._summary), overwrite=True)
        except OSError:
            pass
        if unsaved:
            lost = np.concatenate([np.asarray(batch["system_time_stamp"]) for batch in self._pending])
            reason = self._last_error or self._schema_error
            self._failure = GazeDiskError(
                f"{unsaved} gaze samples (system timestamps {int(lost[0])}..{int(lost[-1])} us) were not saved: "
                f"{reason}",
                self._summary,
            )
            raise self._failure
        return self._summary


def stopped_early(recorder: str, kept: str, seconds: float) -> list[str]:
    """That a recorder stopped before its session did. Nothing below half a minute: what it held is saved."""
    if seconds < 30:
        return []
    span = f"{seconds / 60:.0f} minutes have" if seconds >= 90 else "minute has"
    return [f"The {recorder} recorder stopped early: the session's last {span} no {kept}"]


def early_end_warnings(out_dir: Path, ended_unix_ms: int | None) -> list[str]:
    """That the gaze recorder stopped before the session did."""

    def read(name: str) -> dict:
        try:
            found = json.loads((Path(out_dir) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    summary, last = read("summary.json"), read("status.json").get("last_samples_unix_ms")
    if summary.get("status") == "complete" and not summary.get("n_unsaved"):
        return []
    if not isinstance(last, (int, float)) or not ended_unix_ms:
        return ["The gaze recorder stopped early: gaze may be missing at the end"]
    return stopped_early("gaze", "gaze", (ended_unix_ms - last) / 1000)


def outage_warnings(out_dir: Path) -> list[str]:
    """What the session's tracker outages mean for its data, from ``outages.jsonl``."""
    rows = []
    try:
        for line in (Path(out_dir) / OUTAGES).read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(row, dict)
                and isinstance(row.get("from_unix_ms"), int)
                and isinstance(row.get("to_unix_ms"), int)
            ):
                rows.append(row)
    except OSError:
        return []
    if not rows:
        return []
    seconds = sum(row["to_unix_ms"] - row["from_unix_ms"] for row in rows) / 1000
    span = f"{seconds / 60:.1f} min" if seconds >= 60 else f"{seconds:.0f} s"
    times = "once" if len(rows) == 1 else f"{len(rows)} times"
    warnings = [f"The tracker stream stopped {times} ({span} without gaze in all); see gaze/{OUTAGES}."]
    restored = sum(row.get("calibration") == "restored" for row in rows)
    if restored:
        warnings.append(
            f"The tracker came back without its calibration {'once' if restored == 1 else f'{restored} times'} and it "
            f"was restored: drop the samples between first_sample_system_time_us and "
            f"calibration_restored_system_time_us in gaze/{OUTAGES}."
        )
    if any(str(row.get("calibration", "")).startswith("not restored") for row in rows):
        warnings.append(
            "The tracker came back without its calibration and it could not be restored: gaze after that outage is "
            "not calibrated. Do not use it."
        )
    return warnings


def absences(out_dir: Path, until_stop: bool = False) -> list[dict]:
    """The session's absences from ``absences.jsonl``, each with ``from_unix_ms`` and ``to_unix_ms``; a torn line is
    skipped. One still running at the stop, which no check could follow, only with ``until_stop`` (for data loss)."""
    rows = []
    try:
        lines = (Path(out_dir) / ABSENCES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and all(
                isinstance(row.get(key), int) and not isinstance(row.get(key), bool)
                for key in ("from_unix_ms", "to_unix_ms")
            )
            and (until_stop or row.get("until_stop") is not True)
        ):
            rows.append(row)
    return rows


def _measured(check: dict) -> bool:
    """Whether an accuracy check found gaze to measure in either eye."""
    values = [side.get("accuracy_deg") for side in (check.get("left"), check.get("right")) if isinstance(side, dict)]
    return any(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) for value in values
    )


def checked_after(rows: list[dict], checks: list[dict]) -> int:
    """How many absences an accuracy check followed before the next absence began. A check counts if it measured an
    eye and ended after the eyes came back: the participant may sit down during its first target."""
    shown = [
        c["shown_unix_ms"]
        for c in checks
        if isinstance(c.get("shown_unix_ms"), list)
        and len(c["shown_unix_ms"]) == 2
        and all(isinstance(t, int) for t in c["shown_unix_ms"])
        and _measured(c)
    ]
    if not rows:
        return 0
    rows = sorted(rows, key=lambda row: row["to_unix_ms"])
    nexts = [row["from_unix_ms"] for row in rows[1:]] + [float("inf")]
    return sum(
        any(start < upto and end > row["to_unix_ms"] for start, end in shown)
        for row, upto in zip(rows, nexts, strict=True)
    )


def absence_warnings(out_dir: Path) -> list[str]:
    """What the session's absences mean for its gaze: accuracy after each can differ from the validation's."""
    rows = absences(out_dir)
    if not rows:
        return []
    from .accuracy_check import checks  # here, so the recorder process does not load calibration code

    seconds = sum(row["to_unix_ms"] - row["from_unix_ms"] for row in rows) / 1000
    times = "once" if len(rows) == 1 else f"{len(rows)} times"
    followed = checked_after(rows, checks(Path(out_dir).parent))
    checked = (
        "an accuracy check followed it"
        if len(rows) == 1 and followed
        else "no accuracy check followed it"
        if len(rows) == 1
        else f"an accuracy check followed {followed} of them"
    )
    return [
        f"The tracker found no eyes for a minute or more {times} ({seconds / 60:.1f} min in all; see gaze/{ABSENCES}), "
        f"while the participant was away or looked off the recorded screen: accuracy after a break can differ, and "
        f"{checked}."
    ]


def _chunk_fields(chunk: Path) -> dict:
    """``{field: (dtype, shape)}`` of a chunk, read from its .npy headers without reading the samples."""
    fields = {}
    with zipfile.ZipFile(chunk) as z:
        for name in z.namelist():
            with z.open(name) as f:
                version = np.lib.format.read_magic(f)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(f)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(f)
                else:
                    raise ValueError(f"{name} is in .npy format {version}, which StudyTrace does not write")
            fields[name.removesuffix(".npy")] = (dtype, shape)
    return fields


def _validate_chunks(chunks: list) -> None:
    """Refuse, before any HDF5 file exists, chunks that cannot be merged into datasets of one length.

    Reads only the .npy headers. Chunks may hold any number of samples, but each field of a chunk must hold that
    many, and every chunk must have the first chunk's fields with the same trailing shape. A field's dtype may
    change between chunks: ``consolidate`` promotes it as ``np.concatenate`` does.
    """
    required = {"system_time_stamp", "left_gaze_point_valid", "right_gaze_point_valid"}
    first = None
    for chunk in chunks:
        fields = _chunk_fields(chunk)
        shapes = {key: shape for key, (_, shape) in fields.items()}
        if not required <= shapes.keys():
            problem = "required gaze fields are missing"
        elif any(len(shape) == 0 for shape in shapes.values()):
            problem = "a field holds one value, not samples"
        elif len({shape[0] for shape in shapes.values()}) != 1:
            problem = "its gaze fields have different lengths"
        elif first is not None and {key: shape[1:] for key, shape in shapes.items()} != first:
            problem = "its fields differ from those of the first chunk"
        else:
            first = first or {key: shape[1:] for key, shape in shapes.items()}
            continue
        raise ValueError(
            f"gaze/{chunk.name}: {problem}. Move it out of gaze/, then recover the session to merge the rest."
        )


def summarize_chunks(out_dir: Path, status: str = "recovered") -> RecordingSummary:
    """Rebuild the recording summary from the chunk files alone (crash recovery)."""
    chunks = _chunk_files(out_dir)
    _validate_chunks(chunks)
    stats = _Stats()
    for chunk in chunks:
        with np.load(chunk) as data:
            stats.add({k: data[k] for k in ("system_time_stamp", "left_gaze_point_valid", "right_gaze_point_valid")})
    return stats.summary(status)


# Measured on synthetic 8 h at 60 Hz and 1 h at 1200 Hz: 16 MiB blocks were at most 1.4% faster; HDF5 2.0's default
# 8 MiB cache per dataset held about 200 MiB across the 38 fields. h5py's automatic chunks stay under 1 MiB, so one fits.
_BLOCK_BYTES = 4 * 2**20  # samples gathered per dataset write
_CACHE_BYTES = 2**20  # HDF5 chunk cache per open dataset


class _Misfit(ValueError):
    """A chunk's arrays do not fit the datasets laid out for them."""


def _layout(chunks: list) -> dict:
    """``{field: (dtype, shape)}`` as ``np.concatenate`` of the field's arrays in every chunk gives it (and raises),
    from the chunks' .npy headers."""
    like: dict = {}
    total: dict = {}
    for chunk in chunks:
        for key, (dtype, shape) in _chunk_fields(chunk).items():
            empty = np.empty((0, *shape[1:]) if shape else (), dtype)
            like.setdefault(key, {}).setdefault((dtype, len(shape), shape[1:]), empty)
            total[key] = total.get(key, 0) + (shape[0] if shape else 0)
    layout = {}
    for key, empties in like.items():
        joined = np.concatenate(list(empties.values()))
        layout[key] = (joined.dtype, (total[key], *joined.shape[1:]))
    return layout


def _write_h5(path: Path, chunks: list, layout: dict, attrs: dict, cast: bool) -> None:
    """Write the chunks into ``path``, one gzip dataset per field as ``layout`` gives it, with about ``_BLOCK_BYTES``
    of samples in memory. Raises ``_Misfit`` when a chunk does not fit; another dtype fits only with ``cast``."""
    import h5py

    with h5py.File(path, "w", rdcc_nbytes=_CACHE_BYTES) as f:
        out = {
            key: f.create_dataset(key, shape=shape, dtype=dtype, compression="gzip", compression_opts=4)
            for key, (dtype, shape) in layout.items()
        }
        done = dict.fromkeys(out, 0)
        block: dict = {}
        size = 0
        for i, chunk in enumerate(chunks, 1):
            with np.load(chunk) as data:
                for key in data.files:
                    part = data[key]
                    if (
                        key not in layout
                        or part.ndim == 0
                        or part.shape[1:] != layout[key][1][1:]
                        or (part.dtype != layout[key][0] and not cast)
                    ):
                        raise _Misfit(f"{chunk.name}: {key} does not fit the merged datasets")
                    block.setdefault(key, []).append(part)
                    size += part.nbytes
            if size < _BLOCK_BYTES and i < len(chunks):
                continue
            for key, parts in block.items():
                end = done[key] + sum(len(part) for part in parts)
                if end > len(out[key]):
                    raise _Misfit(f"{key} has more samples than its dataset")
                out[key][done[key] : end] = np.concatenate(parts, dtype=layout[key][0])
                done[key] = end
            block, size = {}, 0
        if any(done[key] != len(dataset) for key, dataset in out.items()):
            raise _Misfit("the fields have different lengths")
        for name, value in attrs.items():
            f.attrs[name] = value


def consolidate(out_dir: Path, overwrite: bool = False) -> Path:
    """Merge all chunks into ``gaze.h5`` (one dataset per field, time order), one block of chunks in memory at a time,
    so memory does not grow with the session. Works on a crashed run."""
    out_dir = Path(out_dir)
    chunks = _chunk_files(out_dir)
    if not chunks:
        raise FileNotFoundError(f"no gaze chunks in {out_dir}")
    h5_path = out_dir / "gaze.h5"
    if h5_path.exists() and not overwrite:
        raise FileExistsError(f"{h5_path} already exists")
    rebuilt = summarize_chunks(out_dir, status="recovered")
    meta_file, summary_file = out_dir / "recording_meta.json", out_dir / "summary.json"
    metadata = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    try:
        summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.exists() else None
    except (OSError, json.JSONDecodeError):
        summary = None
    if not isinstance(summary, dict) or summary.get("n_samples") != rebuilt.n_samples:
        summary = asdict(rebuilt)
    attrs = {"metadata": json.dumps(metadata), "summary": json.dumps(summary), "n_chunks": len(chunks)}
    with np.load(chunks[0]) as data:  # the recorder gives every chunk the same fields and dtypes
        layout = {key: (part.dtype, (rebuilt.n_samples, *part.shape[1:])) for key, part in data.items()}
    tmp = out_dir / "gaze.h5.tmp"
    try:
        try:
            _write_h5(tmp, chunks, layout, attrs, cast=False)
        except _Misfit:  # a field's dtype changed between chunks: promote it as np.concatenate did before streaming
            _write_h5(tmp, chunks, _layout(chunks), attrs, cast=True)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    with tmp.open("rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, h5_path)
    try:
        fd = os.open(out_dir, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    return h5_path


def run(
    out_dir: Path,
    source: GazeSource,
    metadata: dict | None,
    stop_event: threading.Event,
    flush_interval_s: float,
    after_stop=None,
    restore: Callable[[], dict] | None = None,
    clock: Callable[[], dict] | None = None,
) -> RecordingSummary:
    """Record until ``stop_event`` is set, then stop and consolidate. ``after_stop`` runs right after the recording
    stopped and BEFORE the slow consolidation (the end clock pair must be taken at the stop, and must survive a kill
    during consolidation). Re-raises ``GazeDiskError`` after consolidating whatever did reach the disk."""
    recorder = GazeRecorder(source, out_dir, flush_interval_s, metadata, restore=restore, clock=clock)
    recorder.start()
    stop_event.wait()
    try:
        summary = recorder.stop()
    except GazeDiskError:
        if after_stop is not None:
            after_stop()
        if _chunk_files(Path(out_dir)):
            consolidate(Path(out_dir), overwrite=True)
        raise
    if after_stop is not None:
        after_stop()
    if _chunk_files(Path(out_dir)):
        consolidate(Path(out_dir))
    return summary


def _set_rate(et, rate_hz: int) -> None:
    """Run the tracker at ``rate_hz``, which must be one of the rates it offers."""
    offered = sorted(float(rate) for rate in et.supported_frequencies)
    match = next((rate for rate in offered if abs(rate - rate_hz) < 0.5), None)
    if match is None:
        rates = ", ".join(f"{rate:g}" for rate in offered)
        raise ValueError(f"The {et.model} does not record at {rate_hz} Hz. It offers {rates} Hz.")
    if abs(float(et.frequency) - match) >= 0.5:
        et.frequency = match


def _include_eye_openness(et, titta) -> bool:
    """Save eye openness with the gaze where the tracker measures it, as Titta does: it tells a closed eye from one the
    tracker lost, so blinks can be found from it (Nystrom et al., 2024, doi:10.3758/s13428-023-02333-9). Tobii gives
    it on the Pro Spectrum and the Pro Fusion, the Fusion at 120 Hz or lower. Whether it is on; never raises."""
    try:
        if titta.capability.has_eye_openness_data not in et.capabilities:
            return False
        if "Fusion" in str(et.model) and float(et.frequency) > 120.5:
            return False
        et.set_include_eye_openness_in_gaze(True)
        return True
    except Exception:
        return False


class TittaPyGazeSource:
    """The real source: TittaPy's low-level ``EyeTracker`` gaze buffer. ``rate_hz`` 0 keeps the tracker's rate."""

    def __init__(self, address: str | None = None, rate_hz: int = 0):
        self._address = address
        self._rate_hz = rate_hz
        self._et = None
        self._eye_openness = False

    def _tracker(self):
        if self._et is None:
            import TittaPy_v2 as T  # lazy: never imported together with tobii_research

            address = self._address
            if address is None:
                found = T.find_all_eye_trackers()
                if not found:
                    raise TrackerLost("no Tobii eye tracker found")
                address = found[0]["address"]
            et = T.EyeTracker(address)
            if self._rate_hz:  # set on every connection: a tracker that lost power comes back at its default rate
                _set_rate(et, self._rate_hz)
            self._eye_openness = _include_eye_openness(et, T)
            self._et = et
        return self._et

    def _start_gaze(self) -> None:
        et = self._tracker()
        try:
            et.start("gaze")
        except Exception:
            if not self._eye_openness:
                raise
            et.set_include_eye_openness_in_gaze(False)  # it claimed eye openness it does not give: gaze comes first
            self._eye_openness = False
            et.start("gaze")

    def device_info(self) -> dict:
        et = self._tracker()
        area = et.display_area
        return {
            "model": et.model,
            "serial": et.serial_number,
            "firmware": et.firmware_version,
            "frequency_hz": float(et.frequency),
            "display_area_mm": [float(area["width"]), float(area["height"])],
            "address": et.address,
        }

    def now_us(self) -> int:
        """The SDK's own system clock (the clock of every sample's ``system_time_stamp``), in microseconds."""
        import TittaPy_v2 as T

        return int(T.get_system_timestamp())

    def start(self) -> None:
        self._start_gaze()

    def reconnect(self) -> None:
        """Open the tracker again (it may have been unplugged, or lost power) and restart its gaze stream."""
        old, self._et = self._et, None
        if old is not None:
            try:
                old.stop("gaze", True)
            except Exception:
                pass
        try:
            self._start_gaze()
        except TrackerLost:
            raise
        except Exception as exc:
            raise TrackerLost(f"{type(exc).__name__}: {exc}") from exc

    def consume(self) -> dict:
        try:
            return self._tracker().consume_N("gaze")
        except Exception as exc:
            raise TrackerLost(f"{type(exc).__name__}: {exc}") from exc

    def stop(self) -> None:
        self._tracker().stop("gaze", True)
