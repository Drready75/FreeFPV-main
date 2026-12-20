"""Synthetic checks for the leakage-controlled dual-antenna experiment."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from v1lab import dmrs_cross_validate, dual_antenna_demod, lte, pusch_dmrs


def _capture(rows: int = 8) -> dmrs_cross_validate.CaptureReference:
    values = np.arange(rows * 16).reshape(rows, 16).astype(np.complex128)
    # Deliberately use graph-traversal rather than chronological ordering.
    component = tuple(reversed(range(rows)))
    return dmrs_cross_validate.CaptureReference(
        Path("synthetic.iq"), values, 0, 10, 20.0, component, 0.9
    )


def test_center_split_is_chronological_disjoint_and_interleaved():
    capture = _capture()
    ordered, component = dual_antenna_demod.chronological_reference_rows(capture)
    fit, control = dual_antenna_demod.split_center_references(capture)
    assert component.tolist() == list(range(8))
    assert np.array_equal(fit.rows, ordered[::2])
    assert np.array_equal(control.rows, ordered[1::2])
    assert not {tuple(row) for row in fit.rows} & {tuple(row) for row in control.rows}


def test_channel_control_pairs_odd_reference_split_without_leakage():
    capture = _capture(rows=7)
    fit, control = dual_antenna_demod.split_center_references(capture)
    assert fit.rows.shape[0] == 4
    assert control.rows.shape[0] == 3
    sequence = np.ones(fit.rows.shape[1], dtype=np.complex128)
    bins = np.arange(fit.rows.shape[1])
    # Use identical paired channels so only the unmatched fourth fit row is
    # excluded from control scoring.
    paired_fit = np.ones_like(fit.rows)
    paired_control = np.ones_like(control.rows)
    result = dual_antenna_demod.evaluate_channel_controls(
        paired_fit,
        paired_control,
        sequence,
        bins,
        windows=(None,),
        timing_values=np.array([0.0]),
    )
    assert len(result) == 1
    assert len(result[0].per_row_nrmse) == 3
    assert result[0].median_nrmse == pytest.approx(0.0)


def test_channel_control_rejects_mismatched_widths():
    with pytest.raises(ValueError, match="widths"):
        dual_antenna_demod.evaluate_channel_controls(
            np.ones((2, 8)),
            np.ones((2, 7)),
            np.ones(8),
            np.arange(8),
        )


def test_mrc_recovers_common_symbols_from_distinct_channels():
    rng = np.random.default_rng(4)
    symbols = rng.standard_normal(64) + 1j * rng.standard_normal(64)
    h0 = 0.8 * np.exp(0.4j * np.arange(64))
    h1 = 1.3 * np.exp(-0.2j * np.arange(64))
    combined = dual_antenna_demod.mrc_combine(
        h0 * symbols, h1 * symbols, h0, h1, 0.4, 1.7
    )
    assert np.allclose(combined, symbols)
    with pytest.raises(ValueError, match="positive"):
        dual_antenna_demod.mrc_combine(h0, h1, h0, h1, 0.0, 1.0)


def _impaired_qam(
    modulation: str,
    *,
    m_sc: int = 128,
    timing: float = 1.5,
    transform: str = "frequency",
) -> tuple[np.ndarray, np.ndarray]:
    constellation = dual_antenna_demod.CONSTELLATIONS[modulation]
    symbols = np.resize(constellation, m_sc)
    if transform == "despread-idft":
        values = np.fft.fft(symbols, norm="ortho")
    else:
        values = symbols.copy()
    bins = pusch_dmrs.shifted_allocation_bins(lte.N, m_sc, -3)
    relative = bins - int(np.rint(np.mean(bins)))
    values *= 2.3 * np.exp(0.71j + 2j * np.pi * relative * timing / lte.N)
    return values, bins


@pytest.mark.parametrize(
    ("modulation", "transform"),
    (("16-QAM", "frequency"), ("64-QAM", "despread-idft")),
)
def test_nuisance_fit_recovers_square_qam_on_disjoint_score_bins(modulation, transform):
    values, bins = _impaired_qam(modulation, transform=transform)
    timing_values = np.arange(-3.0, 3.01, 0.5)
    prepared = dual_antenna_demod.prepare_symbol(
        values, bins, transform, timing_values, modulation
    )
    score = dual_antenna_demod.score_hypotheses(
        (dual_antenna_demod.DataSymbol(0, 0, values),), bins, timing_values
    )
    selected = next(
        item
        for item in score
        if item.transform == transform and item.modulation == modulation
    )
    if transform == "frequency":
        assert prepared.timing_samples == pytest.approx(1.5)
    assert not np.any(dual_antenna_demod.grouped_fit_mask(values.size) & prepared.score_mask)
    assert selected.evm2 < 1e-10


def test_unplanned_transform_is_rejected():
    values, bins = _impaired_qam("QPSK")
    with pytest.raises(ValueError, match="transform must be one of"):
        dual_antenna_demod.prepare_symbol(
            values,
            bins,
            "despread-dft",
            np.arange(-3.0, 3.01, 0.5),
            "QPSK",
        )


def test_delay_truncation_rejects_invalid_window():
    bins = pusch_dmrs.shifted_allocation_bins(lte.N, 96, 0)
    channel = np.ones(96, dtype=np.complex128)
    assert np.array_equal(
        dual_antenna_demod.truncate_channel(channel, bins, lte.N, None), channel
    )
    with pytest.raises(ValueError, match="fit"):
        dual_antenna_demod.truncate_channel(channel, bins, lte.N, lte.N)


def test_shared_delay_support_uses_both_lanes_and_wraps():
    bins = np.arange(lte.N)
    impulse0 = np.zeros(lte.N, dtype=np.complex128)
    impulse1 = np.zeros(lte.N, dtype=np.complex128)
    support = np.array([lte.N - 2, lte.N - 1, 0, 1])
    impulse0[support] = np.array([1.0, 2.0, 3.0, 1.5])
    impulse1[support] = np.array([2.0j, 1.0j, 4.0j, 0.5j])
    channels = tuple(
        np.fft.fftshift(np.fft.fft(value)) for value in (impulse0, impulse1)
    )
    filtered, start = dual_antenna_demod.shared_truncate_channels(
        channels,
        bins,
        lte.N,
        4,
        noise_powers=(1.0, 2.0),
    )
    assert start == lte.N - 2
    assert np.allclose(filtered[0], channels[0])
    assert np.allclose(filtered[1], channels[1])


def test_residual_cfo_recovers_shared_phase_and_rejects_lane_disagreement():
    rng = np.random.default_rng(17)
    bins = np.arange(896, 1152)
    relative = bins - int(np.rint(np.mean(bins)))
    source0 = rng.standard_normal(bins.size) + 1j * rng.standard_normal(bins.size)
    source1 = rng.standard_normal(bins.size) + 1j * rng.standard_normal(bins.size)
    delta_samples = lte.SLOT
    cfo_hz = 300.0
    timing = 1.25
    rotation = np.exp(2j * np.pi * cfo_hz * delta_samples / lte.FS)
    slope = np.exp(-2j * np.pi * relative * timing / lte.N)
    following = (source0 * slope * rotation, source1 * slope * rotation)
    estimate = dual_antenna_demod.estimate_residual_cfo(
        (source0, source1),
        following,
        bins,
        delta_samples,
        timing_values=np.arange(-2.0, 2.01, 0.25),
        max_abs_hz=900.0,
    )
    assert estimate.accepted
    assert estimate.cfo_hz == pytest.approx(cfo_hz, abs=1e-6)
    assert estimate.timing_samples == pytest.approx(timing, abs=1e-6)

    disagreeing = (following[0], source1 * slope * np.exp(-1j * np.angle(rotation)))
    rejected = dual_antenna_demod.estimate_residual_cfo(
        (source0, source1),
        disagreeing,
        bins,
        delta_samples,
        timing_values=np.arange(-2.0, 2.01, 0.25),
        max_abs_hz=900.0,
        max_lane_disagreement_hz=100.0,
    )
    assert not rejected.accepted
    assert rejected.cfo_hz == 0.0


def test_impulse_domain_channel_interpolation_is_exact_for_linear_taps():
    bins = np.arange(lte.N)
    left_impulse = np.zeros(lte.N, dtype=np.complex128)
    right_impulse = np.zeros(lte.N, dtype=np.complex128)
    left_impulse[[2, 9]] = (1.0, 2.0j)
    right_impulse[[2, 9]] = (3.0, 4.0j)
    left = np.fft.fftshift(np.fft.fft(left_impulse))
    right = np.fft.fftshift(np.fft.fft(right_impulse))
    predicted = dual_antenna_demod.interpolate_channel_pair(
        (left, 2 * left),
        (right, 2 * right),
        0.25,
        bins,
        lte.N,
    )
    expected = np.fft.fftshift(
        np.fft.fft(0.75 * left_impulse + 0.25 * right_impulse)
    )
    assert np.allclose(predicted[0], expected)
    assert np.allclose(predicted[1], 2 * expected)
    with pytest.raises(ValueError, match="alpha"):
        dual_antenna_demod.interpolate_channel_pair(
            (left,), (right,), 1.1, bins, lte.N
        )


def test_shared_timeline_matching_uses_reference_identity_not_greedy_time():
    references = tuple(
        dual_antenna_demod.ReferenceLocation(index, index, 1000 + index * lte.SLOT)
        for index in range(5)
    )
    capture0 = dmrs_cross_validate.CaptureReference(
        Path("pair.iq"), np.ones((4, 8)), 2, 77, 10.0, (0, 1, 2, 4), 0.8
    )
    capture1 = dmrs_cross_validate.CaptureReference(
        Path("pair.iq"), np.ones((4, 8)), 2, 77, 12.0, (0, 1, 3, 4), 0.8
    )
    lane0 = dual_antenna_demod.LaneGrid(capture0, {}, {}, references, 1.0)
    lane1 = dual_antenna_demod.LaneGrid(capture1, {}, {}, references, 1.0)
    matches = dual_antenna_demod.match_references(lane0, lane1)
    assert [item.lane0.reference_index for item in matches] == [0, 1, 4]
    assert all(item.sample_delta == 0 for item in matches)


def _paired_grids_for_nulls() -> tuple[
    dual_antenna_demod.LaneGrid, dual_antenna_demod.LaneGrid
]:
    size = 16
    phase = np.linspace(-0.7, 0.9, size)
    first = np.arange(1, size + 1) * np.exp(1j * phase)
    relative = np.exp(1j * np.linspace(0.2, 1.1, size))
    second = (100 + np.arange(size)) * np.exp(1j * phase) * relative
    reference0 = (2 + np.arange(size)) * np.exp(0.1j * np.arange(size))
    reference1 = (3 + np.arange(size)) * np.exp(-0.2j * np.arange(size))
    capture0 = dmrs_cross_validate.CaptureReference(
        Path("pair.iq"), np.asarray([reference0]), 0, 0, 0.0, (0,), 1.0
    )
    capture1 = dmrs_cross_validate.CaptureReference(
        Path("pair.iq"), np.asarray([reference1]), 0, 0, 0.0, (0,), 1.0
    )
    references = (dual_antenna_demod.ReferenceLocation(0, 0, 100),)
    lane0 = dual_antenna_demod.LaneGrid(
        capture0, {(0, 0): first, (0, 3): reference0}, {(0, 0): 0}, references, 1.0
    )
    lane1 = dual_antenna_demod.LaneGrid(
        capture1, {(0, 0): second, (0, 3): reference1}, {(0, 0): 0}, references, 2.0
    )
    return lane0, lane1


@pytest.mark.parametrize("kind", ("phase", "polar"))
def test_paired_pre_mrc_null_preserves_lane_magnitudes_and_relative_phase(kind):
    lane0, lane1 = _paired_grids_for_nulls()
    randomized0, randomized1 = dual_antenna_demod.paired_randomized_grids(
        lane0, lane1, np.random.default_rng(91), kind
    )
    original0 = lane0.rows[(0, 0)]
    original1 = lane1.rows[(0, 0)]
    output0 = randomized0.rows[(0, 0)]
    output1 = randomized1.rows[(0, 0)]

    if kind == "phase":
        assert np.allclose(np.abs(output0), np.abs(original0))
        assert np.allclose(np.abs(output1), np.abs(original1))
        assert np.allclose(output1 / output0, original1 / original0)
    else:
        # Unique RX0 magnitudes reveal the permutation. ANT2 must use exactly
        # the same permutation, including its relative phase to RX0.
        permutation = np.asarray(
            [int(np.flatnonzero(np.isclose(np.abs(original0), value))[0]) for value in np.abs(output0)]
        )
        assert np.array_equal(np.sort(permutation), np.arange(original0.size))
        assert np.allclose(np.abs(output1), np.abs(original1)[permutation])
        assert np.allclose(output1 / output0, (original1 / original0)[permutation])

    assert np.array_equal(randomized0.rows[(0, 3)], lane0.rows[(0, 3)])
    assert np.array_equal(randomized1.rows[(0, 3)], lane1.rows[(0, 3)])
    assert np.array_equal(lane0.rows[(0, 0)], original0)
    assert np.array_equal(lane1.rows[(0, 0)], original1)


def test_paired_null_calibration_reruns_frozen_pipeline_each_trial(monkeypatch):
    lane0, lane1 = _paired_grids_for_nulls()
    calls = []

    def fake_mrc(first, second, matches, hypothesis, **kwargs):
        calls.append((first, second, kwargs))
        row = dual_antenna_demod.DataSymbol(0, 0, first.rows[(0, 0)])
        return {"lane0": (), "lane1": (), "mrc": (row,)}

    monkeypatch.setattr(dual_antenna_demod, "mrc_data_symbols", fake_mrc)
    root = pusch_dmrs.RootCandidate(0, 0, 0, "direct", "frequency")
    hypothesis = dmrs_cross_validate.Hypothesis(16, 0, root)
    model = dual_antenna_demod.FrozenChannelModel(None)
    dual_antenna_demod.calibrate_paired_nulls(
        lane0,
        lane1,
        (),
        hypothesis,
        model,
        np.array([0.0]),
        trials=3,
        seed=7,
    )
    assert len(calls) == 1 + 2 * 3
    assert calls[0][0] is lane0 and calls[0][1] is lane1
    assert all(call[2]["channel_window"] is None for call in calls)
    assert all(call[0] is not lane0 and call[1] is not lane1 for call in calls[1:])


def test_residual_cfo_branch_follows_frozen_prior():
    delta_samples = lte.SLOT
    spacing_hz = lte.FS / delta_samples
    base_hz = -700.0
    phase = 2.0 * np.pi * base_hz * delta_samples / lte.FS
    low = dual_antenna_demod._nearest_frequency_branch(
        phase, delta_samples, prior_hz=-600.0, max_abs_hz=1_500.0
    )
    high = dual_antenna_demod._nearest_frequency_branch(
        phase, delta_samples, prior_hz=1_200.0, max_abs_hz=1_500.0
    )
    assert spacing_hz == pytest.approx(2_000.0)
    assert low == pytest.approx(-700.0)
    assert high == pytest.approx(1_300.0)


def test_interpolated_channel_inputs_do_not_include_target_data(monkeypatch):
    width = 16
    root = pusch_dmrs.RootCandidate(0, 0, 0, "direct", "frequency")
    hypothesis = dmrs_cross_validate.Hypothesis(width, 0, root)
    bins = pusch_dmrs.shifted_allocation_bins(lte.N, width, 0)
    anchor0 = (np.full(width, 2 + 1j), np.full(width, 3 - 1j))
    anchor1 = (np.full(width, 4 + 2j), np.full(width, 5 - 2j))
    matches = (
        dual_antenna_demod.MatchedReference(
            dual_antenna_demod.ReferenceLocation(0, 0, 100),
            dual_antenna_demod.ReferenceLocation(0, 0, 100),
        ),
        dual_antenna_demod.MatchedReference(
            dual_antenna_demod.ReferenceLocation(1, 1, 300),
            dual_antenna_demod.ReferenceLocation(1, 1, 300),
        ),
    )
    capture = dmrs_cross_validate.CaptureReference(
        Path("pair.iq"), np.ones((2, width)), 0, 0, 0.0, (0, 1), 1.0
    )

    def make_lane(scale):
        data = np.zeros(lte.N, dtype=np.complex128)
        data[bins] = scale
        return dual_antenna_demod.LaneGrid(
            capture,
            {(0, 4): data},
            {(0, 4): 200},
            tuple(item.lane0 for item in matches),
            1.0,
        )

    monkeypatch.setattr(
        dual_antenna_demod,
        "_matched_channel_pair",
        lambda lane0, lane1, matched, bins, sequence: anchor0
        if matched.lane0.reference_index == 0
        else anchor1,
    )
    seen = []

    def fake_interpolate(previous, following, *args, **kwargs):
        seen.append(tuple(np.asarray(value).copy() for value in (*previous, *following)))
        return previous

    monkeypatch.setattr(dual_antenna_demod, "_channel_pair_at_time", fake_interpolate)
    dual_antenna_demod.mrc_data_symbols(
        make_lane(7 + 8j),
        make_lane(-2 + 9j),
        matches,
        hypothesis,
        channel_window=None,
        interpolate=True,
    )
    first_seen = seen[0]
    seen.clear()
    dual_antenna_demod.mrc_data_symbols(
        make_lane(700 - 800j),
        make_lane(-200 - 900j),
        matches,
        hypothesis,
        channel_window=None,
        interpolate=True,
    )
    assert len(seen) == 1
    assert all(np.array_equal(a, b) for a, b in zip(first_seen, seen[0]))


def test_capture_scores_keep_one_frozen_model_without_per_capture_selection(monkeypatch):
    captures = (
        (dual_antenna_demod.DataSymbol(0, 0, np.ones(4)),),
        (dual_antenna_demod.DataSymbol(1, 0, np.ones(4)),),
    )

    def fake_score(rows, bins, timing_values, transform, modulation):
        if rows[0].reference_index == 0:
            qpsk, qam16 = 0.1, 4.0
        else:
            qpsk, qam16 = 5.0, 0.2
        values = {"QPSK": qpsk, "16-QAM": qam16}
        return dual_antenna_demod.HypothesisScore(
            transform, modulation, values[modulation], 0.0, 0.0, 0.0
        )

    monkeypatch.setattr(dual_antenna_demod, "score_frozen_model", fake_score)
    scores = dual_antenna_demod.frozen_model_capture_scores(
        captures, np.arange(4), np.array([0.0]), "frequency", "QPSK"
    )
    assert scores == (0.1, 5.0)
    assert scores != (0.1, 0.2)


def test_paired_capture_bootstrap_uses_shared_capture_permutation():
    first = np.array([1.0, 4.0, 9.0, 16.0])
    second = np.array([0.5, 2.0, 6.0, 12.0])
    trials = 128
    seed = 44
    result = dual_antenna_demod.paired_capture_bootstrap(
        first, second, trials=trials, seed=seed
    )
    difference = first - second
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, difference.size, size=(trials, difference.size))
    expected = np.median(difference[indices], axis=1)
    assert result.median_difference == pytest.approx(np.median(difference))
    assert result.low == pytest.approx(np.quantile(expected, 0.025))
    assert result.high == pytest.approx(np.quantile(expected, 0.975))


def test_llr_readiness_fails_closed():
    status = dual_antenna_demod.assess_llr_readiness()
    assert status.ready is False
    assert "unverified" in status.reason
