"""Ground-truth checks for competing DMRS metrics."""
from __future__ import annotations

import numpy as np

from v1lab import dmrs_validate, pusch_dmrs


def test_zc_second_difference_is_unity_without_channel_or_noise():
    sequence = pusch_dmrs.pusch_zc_sequence(1200, 20, 1)
    assert dmrs_validate.zc_second_difference_coherence(sequence) > 0.999


def test_compactness_search_beats_phase_randomized_null():
    result = dmrs_validate.synthetic_validation(m_sc=1200, snr_db=18.0, trials=24, seed=17)
    # The first two candidates can be the same physical ZC root under a
    # conjugate FFT/sign convention, so only compare against an independent
    # phase-randomized null here.
    assert result.correct_score > result.random_best_p95 + 0.10


def test_phase_ratio_is_channel_sensitive():
    rng = np.random.default_rng(3)
    bins = pusch_dmrs.centered_allocation_bins(2048, 1200)
    sequence = pusch_dmrs.pusch_zc_sequence(1200, 20, 1)
    received = dmrs_validate.noisy_reference(sequence, bins, snr_db=12.0, rng=rng)
    # A received reference is not the bare ZC sequence.  The metric must not be
    # used as an all-or-nothing detector of the transmitted family.
    assert dmrs_validate.zc_second_difference_coherence(received) < 0.999
