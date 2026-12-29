import time

import pytest

from studytrace.clocks import ClockMap, ClockPair, paired_clock_reads

MS = 1_000_000  # ns per ms
START = ClockPair(
    wall_ns=1_000_000 * MS, device_us=500_000_000, uncertainty_ns=0
)  # wall 1_000_000 ms, device 500_000 ms


def test_conversion_exact():
    # 100 ms after the pair: device 500_100_000 us -> wall 1_000_100 ms
    assert ClockMap.from_pairs(START, None, 5.0).device_us_to_unix_ms(500_100_000) == pytest.approx(1_000_100.0)


def test_conversion_works_on_arrays():
    import numpy as np

    out = ClockMap.from_pairs(START, None, 5.0).device_us_to_unix_ms(
        np.array([500_000_000, 500_001_000], dtype=np.int64)
    )
    assert out == pytest.approx([1_000_000.0, 1_000_001.0])


def test_no_end_pair_means_no_drift_and_not_flagged():
    cmap = ClockMap.from_pairs(START, None, 5.0)
    assert cmap.drift_ms is None and cmap.flagged is False


def end_pair(step_ms):
    hour = 3_600_000
    return ClockPair(
        wall_ns=START.wall_ns + (hour + step_ms) * MS, device_us=START.device_us + hour * 1000, uncertainty_ns=0
    )


def test_drift_computed_between_pairs():
    cmap = ClockMap.from_pairs(START, end_pair(2), 5.0)
    assert cmap.drift_ms == pytest.approx(2.0) and cmap.flagged is False


def test_conversion_is_exact_at_the_start_pair_and_follows_the_end_pair_at_the_end():
    cmap = ClockMap.from_pairs(START, end_pair(3), 5.0)
    assert cmap.device_us_to_unix_ms(START.device_us) == pytest.approx(1_000_000.0)
    end = end_pair(3)
    assert cmap.device_us_to_unix_ms(end.device_us) == pytest.approx(end.wall_ns / MS)


def test_drift_is_removed_linearly_between_the_two_pairs():
    cmap = ClockMap.from_pairs(START, end_pair(4), 5.0)  # the wall clock gained 4 ms over the hour
    half = START.device_us + 1_800_000_000  # half an hour in
    assert cmap.device_us_to_unix_ms(half) == pytest.approx(1_000_000.0 + 1_800_000 + 2.0)  # half the 4 ms


def test_without_an_end_pair_the_start_offset_applies_unchanged():
    cmap = ClockMap.from_pairs(START, None, 5.0)
    assert cmap.device_us_to_unix_ms(START.device_us + 3_600_000_000) == pytest.approx(1_000_000.0 + 3_600_000)


def test_the_map_reports_the_worse_pair_bracket():
    start = ClockPair(START.wall_ns, START.device_us, 2_000)
    end = ClockPair(START.wall_ns + 10_000 * MS, START.device_us + 10_000_000, 9_000)
    assert ClockMap.from_pairs(start, end, 5.0).uncertainty_ns == 9_000


@pytest.mark.parametrize("step_ms", [10, -10])
def test_step_change_flags_clock_map(step_ms):
    cmap = ClockMap.from_pairs(START, end_pair(step_ms), max_drift_ms=5.0)
    assert cmap.drift_ms == pytest.approx(step_ms) and cmap.flagged is True


def test_end_pair_before_start_pair_is_rejected():
    earlier = ClockPair(wall_ns=START.wall_ns - 1000 * MS, device_us=START.device_us - 1_000_000, uncertainty_ns=0)
    with pytest.raises(ValueError):
        ClockMap.from_pairs(START, earlier, 5.0)


def test_paired_reads_use_whatever_device_clock_is_given():
    # any monotonic microsecond clock works: nothing assumes which OS clock the tracker uses
    pair = paired_clock_reads(lambda: time.monotonic_ns() // 1000)
    assert 0 <= pair.uncertainty_ns < 5 * MS
    assert abs(pair.wall_ns - time.time_ns()) < 2_000_000_000
    assert abs(pair.device_us - time.monotonic_ns() // 1000) < 2_000_000


def test_paired_reads_keep_the_tightest_bracket():
    ticks = iter([0, 900, 1_000, 1_010, 2_000, 2_300])  # brackets: 900 us, 10 us, 300 us -> the 10 us one wins
    pair = paired_clock_reads(lambda: next(ticks), n=3)
    assert pair.uncertainty_ns == 10_000 and pair.device_us == 1_005


def test_paired_reads_needs_at_least_one_read():
    with pytest.raises(ValueError):
        paired_clock_reads(lambda: 0, 0)


# ---- a pair a minute, for sessions that run for hours ----------------------------------------


def pair_at(minute, gained_ms):
    """The pair ``minute`` minutes in, when the wall clock has gained ``gained_ms`` on the tracker's clock."""
    return ClockPair(
        wall_ns=START.wall_ns + (minute * 60_000 + gained_ms) * MS, device_us=START.device_us + minute * 60_000_000
    )


def test_a_clock_step_is_followed_at_the_minute_it_happened_not_smeared_over_hours():
    middle = [pair_at(m, 0 if m < 120 else 500) for m in range(1, 240)]  # NTP stepped the wall clock 2 h in
    cmap = ClockMap.from_pairs(START, pair_at(240, 500), 5.0, middle)
    assert cmap.n_pairs == 241 and cmap.drift_ms == pytest.approx(500) and cmap.max_step_ms == pytest.approx(500)
    one_hour, three_hours = START.device_us + 3_600_000_000, START.device_us + 10_800_000_000
    assert cmap.device_us_to_unix_ms(one_hour) == pytest.approx(START.wall_ns / MS + 3_600_000)  # before: untouched
    assert cmap.device_us_to_unix_ms(three_hours) == pytest.approx(START.wall_ns / MS + 10_800_000 + 500)
    two_pairs = ClockMap.from_pairs(START, pair_at(240, 500), 5.0)
    assert two_pairs.device_us_to_unix_ms(one_hour) == pytest.approx(START.wall_ns / MS + 3_600_000 + 125)  # smeared


def test_a_step_inside_the_limit_overall_is_still_flagged_when_it_happened_in_one_minute():
    middle = [pair_at(1, 0), pair_at(2, 40), pair_at(3, 0)]  # 40 ms out and back: nothing left at the end
    cmap = ClockMap.from_pairs(START, pair_at(4, 0), 5.0, middle)
    assert cmap.drift_ms == pytest.approx(0) and cmap.max_step_ms == pytest.approx(40) and cmap.flagged


def test_after_a_crash_the_last_minute_pair_stands_in_for_the_end():
    import numpy as np

    cmap = ClockMap.from_pairs(START, None, 5.0, [pair_at(m, m * 0.1) for m in range(1, 31)])
    assert cmap.drift_ms == pytest.approx(3.0) and not cmap.flagged
    later = START.device_us + np.array([0, 60 * 60_000_000], dtype=np.int64)  # an hour in: extends the last slope
    assert cmap.device_us_to_unix_ms(later) == pytest.approx([START.wall_ns / MS, START.wall_ns / MS + 3_600_006.0])


def test_minute_pairs_are_read_and_a_torn_line_is_skipped(tmp_path):
    import json

    from studytrace.clocks import clock_pairs

    rows = [json.dumps({"wall_ns": 5, "device_us": 7}), '{"wall_ns": 9', json.dumps([1]), json.dumps({"wall_ns": 6})]
    (tmp_path / "clock_pairs.jsonl").write_text("\n".join(rows))
    assert clock_pairs(tmp_path) == [ClockPair(5, 7, 0)]
    assert clock_pairs(tmp_path / "missing") == []


def test_a_read_where_the_device_clock_went_back_is_not_a_bracket():
    # 0 -> 900 us brackets the wall read. 1000 -> 900 us brackets nothing, however tight it looks: it must neither win
    # as a 100 us bracket nor give a negative uncertainty.
    ticks = iter([0, 900, 1_000, 900])
    pair = paired_clock_reads(lambda: next(ticks), n=2)
    assert pair.uncertainty_ns == 900_000 and pair.device_us == 450


def test_paired_reads_fail_when_the_device_clock_went_back_in_every_read():
    ticks = iter([1_000, 900, 950, 940])
    with pytest.raises(RuntimeError, match="went back in all 2 paired reads"):
        paired_clock_reads(lambda: next(ticks), n=2)


def test_saved_negative_uncertainty_is_clamped(tmp_path):
    import json

    from studytrace.clocks import clock_pairs

    (tmp_path / "clock_pairs.jsonl").write_text(
        json.dumps({"wall_ns": 5, "device_us": 7, "uncertainty_ns": -100}) + "\n"
    )
    assert clock_pairs(tmp_path)[0].uncertainty_ns == 0
