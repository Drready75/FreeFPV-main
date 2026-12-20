"""The CP timer has to recover a known delay before it is used on a capture."""

import numpy as np

from lab.v1lab.cp_timing import measure, synthesize_normal_cp
from lab.v1lab.lte import SLOT


def test_known_delay_and_coherence_beat_noise():
    delay = 1000
    signal = synthesize_normal_cp(delay, cfo_hz=400.0, slots=6, seed=2)
    report = measure(signal, noise_seed=3)
    assert report.offset == delay
    assert report.half_offset_delta == 0
    assert report.median_coherence > 0.9
    assert report.noise_median_coherence < 0.25
    assert report.median_coherence > 4.0 * report.noise_median_coherence
    assert abs(report.cfo_hz - 400.0) < 50.0
    assert 0 <= report.offset < SLOT
    assert np.isfinite(report.peak_to_median)
