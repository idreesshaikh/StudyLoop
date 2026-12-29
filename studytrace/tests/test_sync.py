from pathlib import Path

import cv2
import numpy as np
import pytest

from studytrace.sync import (
    MARKER_PATTERN,
    MarkerDetection,
    MarkerMismatch,
    MarkerNotFound,
    NoCorrelation,
    VideoClock,
    estimate_stream_offset,
    find_markers,
    fit_video_clock,
    pair_markers,
    single_marker,
    windowed_stream_offsets,
)

FPS = 30.0
DARK_IDE, WHITE_PAGE = 40, 255


def write_video(path: Path, seconds: float, level_at, fps: float = FPS, size=(160, 90)) -> Path:
    """level_at(t) -> gray level 0..255 of the whole frame at time t."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    for k in range(int(round(seconds * fps))):
        writer.write(np.full((size[1], size[0], 3), level_at(k / fps), dtype=np.uint8))
    writer.release()
    return path


def marker_level(t: float, marker_times, base: int = DARK_IDE) -> int:
    for m in marker_times:
        for offset_ms, color in MARKER_PATTERN:
            start = m + offset_ms / 1000.0
            if start <= t < start + 0.1:
                return 255 if color == "white" else 0
    return base


# ---- marker pattern ------------------------------------------------------------------------


def test_marker_pattern_shape():
    assert len(MARKER_PATTERN) == 6
    assert [c for _, c in MARKER_PATTERN] == ["white", "black"] * 3
    assert [t for t, _ in MARKER_PATTERN] == [0, 100, 200, 300, 400, 500]


# ---- find_markers: every candidate, nothing chosen -----------------------------------------


def test_marker_found_within_one_frame_at_the_start(tmp_path: Path):
    video = write_video(tmp_path / "v.mp4", 12.0, lambda t: marker_level(t, [2.0]))
    starts, ends = find_markers(video, edge_search_s=6.0)
    assert len(starts) == 1 and ends == []
    assert starts[0].video_s == pytest.approx(2.0, abs=1 / FPS)
    assert starts[0].frame_index == pytest.approx(60, abs=1)
    assert 0.0 <= starts[0].confidence <= 1.0


def test_start_and_end_markers_found_at_the_two_ends(tmp_path: Path):
    video = write_video(tmp_path / "v.mp4", 20.0, lambda t: marker_level(t, [3.0, 16.0]))
    starts, ends = find_markers(video, edge_search_s=6.0)
    assert [m.video_s for m in starts] == [pytest.approx(3.0, abs=1 / FPS)]
    assert [m.video_s for m in ends] == [pytest.approx(16.0, abs=1 / FPS)]


def test_white_page_is_not_a_marker(tmp_path: Path):
    def level(t):  # a white document page, then the dark editor, then white again: no alternating flashes
        return WHITE_PAGE if (2 <= t < 6 or 8 <= t < 11) else DARK_IDE

    video = write_video(tmp_path / "v.mp4", 12.0, level)
    assert find_markers(video, edge_search_s=12.0) == ([], [])


def test_slow_black_white_alternation_is_not_a_marker(tmp_path: Path):
    video = write_video(tmp_path / "v.mp4", 12.0, lambda t: WHITE_PAGE if int(t // 2) % 2 == 0 else 0)
    assert find_markers(video, edge_search_s=12.0) == ([], [])


def test_no_marker_means_empty_lists(tmp_path: Path):
    video = write_video(tmp_path / "v.mp4", 8.0, lambda t: DARK_IDE)
    assert find_markers(video, edge_search_s=8.0) == ([], [])


@pytest.mark.parametrize(
    "surrounding_grey", [235, 3], ids=["very bright content (light theme / white page)", "near-black content"]
)
def test_marker_is_found_inside_very_bright_or_very_dark_content(tmp_path: Path, surrounding_grey):
    video = write_video(tmp_path / "v.mp4", 12.0, lambda t: marker_level(t, [2.0], base=surrounding_grey))
    starts, _ = find_markers(video, edge_search_s=6.0)
    assert len(starts) == 1 and starts[0].video_s == pytest.approx(2.0, abs=1.5 / FPS)


def test_every_flash_of_an_aborted_and_restarted_session_is_a_candidate(tmp_path: Path):
    video = write_video(tmp_path / "v.mp4", 30.0, lambda t: marker_level(t, [3.0, 9.0, 26.0]))
    starts, ends = find_markers(video, edge_search_s=40.0)
    assert [round(m.video_s) for m in starts] == [3, 9, 26] and [round(m.video_s) for m in ends] == [3, 9, 26]


# ---- pair_markers: the wall clock decides which flashes belong together ---------------------


def det(video_s):
    return MarkerDetection(video_s=video_s, frame_index=int(video_s * 30), confidence=1.0)


def test_the_pair_whose_spacing_matches_the_wall_clock_is_chosen():
    # S01 was aborted after its flash, S02 started in the same recording (the reviewer's reproduction)
    start, end = pair_markers([det(3.0), det(9.0)], [det(26.0)], wall_spacing_s=17.0, max_mismatch_ms=500.0)
    assert (start.video_s, end.video_s) == (9.0, 26.0)


def test_a_pair_that_contradicts_the_wall_clock_is_refused():
    with pytest.raises(MarkerMismatch, match="wall clock"):
        pair_markers([det(3.0)], [det(26.0)], wall_spacing_s=13.0, max_mismatch_ms=500.0)


def test_small_disagreement_within_the_limit_is_accepted():
    start, end = pair_markers([det(3.0)], [det(16.2)], wall_spacing_s=13.0, max_mismatch_ms=500.0)
    assert end.video_s - start.video_s == pytest.approx(13.2)


@pytest.mark.parametrize("starts,ends", [([], [det(5.0)]), ([det(1.0)], []), ([det(9.0)], [det(3.0)])])
def test_missing_or_misordered_flashes_are_refused(starts, ends):
    with pytest.raises(MarkerNotFound):
        pair_markers(starts, ends, wall_spacing_s=5.0, max_mismatch_ms=500.0)


def test_single_marker_only_when_unambiguous():
    assert single_marker([det(4.0)]).video_s == 4.0
    for bad in ([], [det(1.0), det(2.0)]):
        with pytest.raises(MarkerNotFound):
            single_marker(bad)


# ---- VideoClock and fit_video_clock --------------------------------------------------------


def test_video_clock_applies_offset_and_drift():
    clock = VideoClock(offset_s=1_794_569_000.25, drift_ppm=30.0)
    assert clock.video_s_to_unix_ms(0.0) == 1_794_569_000_250
    assert clock.video_s_to_unix_ms(3600.0) - clock.video_s_to_unix_ms(0.0) == pytest.approx(3_600_108, abs=1e-3)


def test_single_marker_gives_offset_only():
    clock = fit_video_clock([1_794_569_010_000.0], [10.0])
    assert clock.drift_ppm == 0.0
    assert clock.video_s_to_unix_ms(10.0) == pytest.approx(1_794_569_010_000.0)
    assert clock.video_s_to_unix_ms(0.0) == pytest.approx(1_794_569_000_000.0)


def test_fit_recovers_drift():
    true = VideoClock(offset_s=1_794_569_000.0, drift_ppm=30.0)
    video_s = [10.0, 3610.0]  # start and end flash an hour apart
    clock = fit_video_clock([true.video_s_to_unix_ms(v) for v in video_s], video_s)
    assert clock.drift_ppm == pytest.approx(30.0, abs=2.0)
    assert clock.video_s_to_unix_ms(1800.0) == pytest.approx(true.video_s_to_unix_ms(1800.0), abs=1.0)


def test_fit_rejects_empty_and_mismatched_input():
    with pytest.raises(ValueError):
        fit_video_clock([], [])
    with pytest.raises(ValueError):
        fit_video_clock([1.0, 2.0], [1.0])


# ---- estimate_stream_offset ----------------------------------------------------------------


def gaze_like(t_s):
    rng = np.random.default_rng(1)
    knots_t = np.arange(-2.0, 40.0, 0.25)
    knots = np.cumsum(rng.normal(size=knots_t.size))  # smooth-ish random walk breaks periodic ambiguity
    return (
        np.interp(t_s, knots_t, knots) * 0.15
        + np.sin(2 * np.pi * 0.3 * t_s)
        + 0.6 * np.sin(2 * np.pi * 1.3 * t_s)
        + 0.4 * np.sin(2 * np.pi * 2.9 * t_s)
    )


def make_streams(shift_ms, noise=0.05, seed=3):
    rng = np.random.default_rng(seed)
    t_a = np.arange(0, 30_000, 1000 / 60.0) + rng.normal(0, 0.7, 1800)
    t_b = np.arange(0, 30_000, 1000 / 58.0) + rng.normal(0, 0.7, 1740)
    x_a = gaze_like(t_a / 1000.0)
    x_b = gaze_like((t_b - shift_ms) / 1000.0) + rng.normal(0, noise, t_b.size)  # B reports the same event later
    return t_a, x_a, t_b, x_b


def test_stream_offset_recovers_80ms_shift():
    est = estimate_stream_offset(*make_streams(80.0))
    assert est.offset_ms == pytest.approx(80.0, abs=10.0)
    assert est.peak_corr > 0.9


def test_stream_offset_sign_convention_b_earlier_is_negative():
    est = estimate_stream_offset(*make_streams(-50.0))
    assert est.offset_ms == pytest.approx(-50.0, abs=10.0)


def test_uncorrelated_streams_raise_no_correlation():
    rng = np.random.default_rng(5)
    t = np.arange(0, 30_000, 1000 / 60.0)
    with pytest.raises(NoCorrelation):
        estimate_stream_offset(t, rng.normal(size=t.size), t, rng.normal(size=t.size))


def test_too_little_overlap_raises():
    t = np.arange(0, 1_500, 1000 / 60.0)
    x = np.sin(t / 100.0)
    with pytest.raises(NoCorrelation):
        estimate_stream_offset(t, x, t, x)


def test_missing_samples_nan_are_ignored():
    t_a, x_a, t_b, x_b = make_streams(80.0)
    x_b = x_b.copy()
    x_b[100:160] = np.nan  # a 1 s dropout in B
    est = estimate_stream_offset(t_a, x_a, t_b, x_b)
    assert est.offset_ms == pytest.approx(80.0, abs=10.0)


def fixations(duration_ms, shift_ms, seed=7):
    """Gaze that holds still for 150-600 ms and then jumps, like fixations and saccades, sampled near 60 Hz."""
    rng = np.random.default_rng(seed)
    edges = np.cumsum(rng.uniform(150, 600, int(duration_ms / 150)))
    levels = rng.uniform(0, 1, edges.size + 1)
    t_a = np.arange(0, duration_ms, 1000 / 60.0)
    t_b = np.arange(0, duration_ms, 1000 / 59.0)
    x_a = levels[np.searchsorted(edges, t_a)] + rng.normal(0, 0.003, t_a.size)
    x_b = levels[np.searchsorted(edges, t_b - shift_ms)] + rng.normal(0, 0.003, t_b.size)
    return t_a, x_a, t_b, x_b


def test_velocity_correlation_gives_a_narrow_peak_where_position_gives_a_broad_one():
    streams = fixations(60_000, 40.0)
    position = estimate_stream_offset(*streams)
    velocity = estimate_stream_offset(*streams, velocity=True)
    assert velocity.offset_ms == pytest.approx(40.0, abs=5.0)
    assert velocity.peak_half_width_ms < 30 < 100 < position.peak_half_width_ms


def test_window_offsets_agree_when_the_offset_is_constant():
    offsets = windowed_stream_offsets(*fixations(610_000, 25.0), velocity=True)
    assert len(offsets) == 5
    assert all(o == pytest.approx(25.0, abs=5.0) for o in offsets)


def test_repeated_times_are_ordered_as_a_sort_orders_them():
    # CodeGRITS stamps whole milliseconds, so times repeat while never going back (220 of P44's 160,416). Skipping
    # the sort for them changed P44's measured offset in its fourth decimal; only strictly increasing times skip it.
    from studytrace.sync import _clean

    rng = np.random.default_rng(3)
    t = np.repeat(np.arange(400.0), 3)
    x = rng.normal(size=t.size)
    order = np.argsort(t)
    got_t, got_x = _clean(t, x)
    assert np.array_equal(got_t, t[order]) and np.array_equal(got_x, x[order])
    strictly = np.arange(10.0)
    assert np.shares_memory(_clean(strictly, strictly)[0], strictly)  # in order already: not copied
