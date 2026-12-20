"""Synthetic checks for clipping-matched waveform screening."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from v1lab import capture_quality, pusch_dmrs, waveform_screen


def _quality() -> capture_quality.LaneQuality:
    return capture_quality.assess_lane_components(
        np.zeros((128, 2), dtype=np.int16), path="synthetic.iq"
    )


def _grid(seed: int, *, spread: bool, n_fft: int = 128, m_sc: int = 64) -> waveform_screen.CaptureGrid:
    rng = np.random.default_rng(seed)
    bins = pusch_dmrs.shifted_allocation_bins(n_fft, m_sc, 0)
    rows = []
    qpsk = np.array([-1 - 1j, -1 + 1j, 1 - 1j, 1 + 1j]) / np.sqrt(2.0)
    for _ in range(96):
        symbols = rng.choice(qpsk, size=m_sc)
        values = np.fft.fft(symbols, norm="ortho") if spread else symbols
        row = np.zeros(n_fft, dtype=np.complex128)
        row[bins] = 0.1 * values
        rows.append(row)
    return waveform_screen.CaptureGrid(Path(f"synthetic-{seed}.iq"), np.asarray(rows), _quality())


def test_envelope_kurtosis_distinguishes_constant_envelope_values():
    qpsk = np.array([1 + 1j, 1 - 1j, -1 + 1j, -1 - 1j])
    assert np.allclose(waveform_screen.envelope_kurtosis(qpsk), 1.0)


def test_dft_spread_rows_separate_from_random_phase_null():
    result = waveform_screen.calibrate(
        [_grid(1, spread=True), _grid(2, spread=True)],
        64,
        trials=24,
        seed=7,
        n_fft=128,
    )
    assert result.observed < 1.01
    assert result.effect > 0.7
    assert result.observed < result.null_p05
    assert result.empirical_p == 1 / 25


def test_direct_ofdm_rows_do_not_show_large_dft_spread_effect():
    result = waveform_screen.calibrate(
        [_grid(3, spread=False), _grid(4, spread=False)],
        64,
        trials=24,
        seed=11,
        n_fft=128,
    )
    assert abs(result.effect) < 0.12


def test_clipping_matched_null_returns_one_value_per_row():
    grid = _grid(5, spread=False)
    bins = pusch_dmrs.shifted_allocation_bins(128, 64, 0)
    values = waveform_screen.clipping_matched_null_kurtosis(
        grid.rows[:5], bins, np.random.default_rng(9), rail=0.001
    )
    assert values.shape == (5,)
    assert np.all(np.isfinite(values))
