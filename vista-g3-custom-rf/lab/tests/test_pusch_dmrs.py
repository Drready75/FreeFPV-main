"""Tests for the offline PUSCH-style DMRS hypothesis search."""
from __future__ import annotations

import numpy as np
import pytest

from v1lab import pusch_dmrs


def _synthetic_reference(m_sc: int, u: int, v: int, delay: int, phase: float) -> tuple[np.ndarray, np.ndarray]:
    """Make one shifted-grid reference symbol through a short physical channel."""
    bins = pusch_dmrs.centered_allocation_bins(2048, m_sc)
    sequence = pusch_dmrs.pusch_zc_sequence(m_sc, u, v)
    impulse = np.zeros(2048, dtype=np.complex64)
    impulse[delay] = np.exp(1j * phase)
    impulse[(delay + 7) % 2048] = 0.25 * np.exp(-0.7j)
    channel = np.fft.fftshift(np.fft.fft(impulse))[bins]
    return channel * sequence, bins


def test_standard_root_search_recovers_synthetic_reference():
    rows, bins = zip(*[_synthetic_reference(1200, 20, 1, 29, phase) for phase in (0.0, 0.3, -0.5, 0.8)])
    scores = pusch_dmrs.search_standard_roots(np.array(rows), bins[0])
    best = scores[0].candidate
    # q and N_zc-q under conjugation are physically equivalent for this
    # compactness metric.  Preserve that ambiguity instead of pretending the
    # search can distinguish an FFT/sign convention by itself.
    assert (best.q, best.orientation) in {(809, "direct"), (384, "conjugate")}
    assert scores[0].median > 0.95


def test_coherent_component_separates_an_unrelated_reference_class():
    first, bins = _synthetic_reference(1200, 20, 1, 11, 0.0)
    related = [_synthetic_reference(1200, 20, 1, 11, phase)[0] for phase in (0.1, -0.2, 0.4)]
    unrelated, _ = _synthetic_reference(1200, 3, 0, 11, 0.0)
    component, coherence = pusch_dmrs.largest_coherent_component(np.array([first, *related, unrelated]), 0.8)
    assert component.tolist() == [0, 3, 2, 1] or set(component.tolist()) == {0, 1, 2, 3}
    assert coherence[0, 4] < 0.8


def test_centered_bins_skip_dc():
    bins = pusch_dmrs.centered_allocation_bins(2048, 1200)
    assert bins.size == 1200
    assert 1024 not in bins
    assert bins[0] == 424
    assert bins[-1] == 1624


def test_shifted_bins_translate_edges_and_puncture():
    centered = pusch_dmrs.centered_allocation_bins(2048, 1080)
    shifted = pusch_dmrs.shifted_allocation_bins(2048, 1080, -7)
    assert np.array_equal(shifted, centered - 7)
    assert 1024 - 7 not in shifted


def test_vectorized_compactness_matches_scalar_metric():
    first, bins = _synthetic_reference(1080, 20, 1, 11, 0.2)
    second, _ = _synthetic_reference(1080, 20, 1, 19, -0.4)
    sequences = np.array([
        pusch_dmrs.modeled_reference_sequence(1080, 20, 1),
        pusch_dmrs.modeled_reference_sequence(1080, 3, 0),
    ])
    rows = np.array([first, second])
    got = pusch_dmrs.compactness_matrix(rows, sequences, bins, 2048, 160)
    for row_index, row in enumerate(rows):
        for sequence_index, sequence in enumerate(sequences):
            expected = pusch_dmrs.circular_channel_compactness(row, sequence, bins, 2048, 160)
            assert got[row_index, sequence_index] == pytest.approx(expected, abs=2e-6)


def test_reference_models_are_rms_normalized():
    for model in pusch_dmrs.REFERENCE_MODELS:
        sequence = pusch_dmrs.modeled_reference_sequence(1068, 20, 1, model=model)
        assert np.mean(np.abs(sequence) ** 2) == pytest.approx(1.0, abs=1e-6)
