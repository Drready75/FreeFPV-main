"""Synthetic checks for held-out DMRS cross-capture validation."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from v1lab import dmrs_cross_validate, pusch_dmrs


def _capture(seed: int, *, n_fft: int = 256, m_sc: int = 96, offset: int = 4) -> dmrs_cross_validate.CaptureReference:
    rng = np.random.default_rng(seed)
    bins = pusch_dmrs.shifted_allocation_bins(n_fft, m_sc, offset)
    sequence = pusch_dmrs.modeled_reference_sequence(m_sc, 20, 1)
    impulse = np.zeros(n_fft, dtype=np.complex128)
    impulse[[3, 8, 15]] = np.array([1.0, 0.25, 0.12]) * np.exp(1j * rng.uniform(-np.pi, np.pi, 3))
    response = np.fft.fftshift(np.fft.fft(impulse))[bins]
    rows = []
    for _ in range(4):
        grid = np.zeros(n_fft, dtype=np.complex128)
        noise = 0.01 * (rng.standard_normal(m_sc) + 1j * rng.standard_normal(m_sc))
        grid[bins] = response * sequence * np.exp(1j * rng.uniform(-0.5, 0.5)) + noise
        rows.append(grid)
    return dmrs_cross_validate.CaptureReference(
        Path(f"synthetic-{seed}.iq"), np.asarray(rows), 0, 0, 0.0, (0, 1, 2, 3), 1.0
    )


def test_phase_selection_uses_repetition_not_root_score():
    rng = np.random.default_rng(5)
    phases = []
    for phase in range(7):
        if phase == 4:
            base = np.exp(1j * rng.uniform(-np.pi, np.pi, 32))
            rows = np.array([base * np.exp(1j * angle) for angle in (0.0, 0.2, -0.3, 0.5, -0.1)])
        else:
            rows = np.exp(1j * rng.uniform(-np.pi, np.pi, (5, 32)))
        phases.append(rows)
    phase, rows, component, quality = dmrs_cross_validate.select_reference_phase(
        phases, np.arange(32), 0.8
    )
    assert phase == 4
    assert rows.shape[0] == 5
    assert component.size == 5
    assert quality > 0.99


def test_train_selection_recovers_width_and_offset_on_held_out_captures():
    train = [_capture(seed) for seed in (1, 2, 3)]
    heldout = [_capture(seed) for seed in (11, 12, 13)]
    result = dmrs_cross_validate.run_experiment(
        train,
        heldout,
        (84, 96, 108),
        (-4, 0, 4),
        models=("frequency",),
        n_fft=256,
        window=20,
    )[0]
    assert result.selected.hypothesis.m_sc == 96
    assert result.selected.hypothesis.subcarrier_offset == 4
    assert result.heldout_refit.hypothesis.m_sc == 96
    assert result.heldout_refit.hypothesis.subcarrier_offset == 4
    assert result.selected.heldout_score > 0.9


def test_frozen_hypothesis_beats_phase_randomized_held_out_null():
    train = [_capture(seed) for seed in (1, 2)]
    heldout = [_capture(seed) for seed in (11, 12, 13)]
    result = dmrs_cross_validate.run_experiment(
        train,
        heldout,
        (96,),
        (4,),
        models=("frequency",),
        n_fft=256,
        window=20,
    )[0]
    calibration = dmrs_cross_validate.calibrate_null(
        heldout,
        result.selected.hypothesis,
        trials=24,
        seed=9,
        n_fft=256,
        window=20,
    )
    assert calibration.observed > calibration.p95 + 0.2
    assert calibration.empirical_p == 1 / 25


def test_paired_interval_preserves_difference_direction():
    median, low, high = dmrs_cross_validate.paired_median_interval(
        (0.8, 0.7, 0.9, 0.75), (0.2, 0.3, 0.4, 0.25), trials=500, seed=4
    )
    assert median > 0
    assert low > 0
    assert high > 0
