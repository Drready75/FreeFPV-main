from pathlib import Path

import numpy as np
import pytest

from v1lab.cp_timing import synthesize_normal_cp
from v1lab.lte import SLOT
from v1lab.timing_validation import check_file, compare_windows


def test_phase_tracks_non_slot_aligned_separation():
    waveform = synthesize_normal_cp(1932, 460, slots=24, seed=1)
    width = 8 * SLOT
    start = 15 * SLOT + 1267
    report = compare_windows(waveform[:width], waveform[start:start + width], start)
    assert report.first_origin == 1932
    assert report.second_origin == report.predicted_origin == 665
    assert report.slot_error_samples == 0
    assert report.prefix_coherence > 0.99
    assert max(report.early_lag_control, report.late_lag_control, report.half_symbol_control) < 0.2


def test_ci16_and_legacy_lane_are_distinct_sample_clocks(tmp_path: Path):
    waveform = synthesize_normal_cp(431, 300, slots=20, seed=2)
    components = np.rint(waveform.view(np.float32) * 4096).astype('<i2').reshape(-1, 2)
    legacy = tmp_path / 'legacy.iq'
    np.column_stack((components, np.zeros_like(components))).tofile(legacy)
    flat = tmp_path / 'single.ci16'
    components.tofile(flat)
    single = check_file(flat, 'ci16', 8 * SLOT)
    lane = check_file(legacy, 's2', 8 * SLOT)
    assert single['samples'] == lane['samples'] == waveform.size
    assert single['second_origin'] == lane['second_origin']
    assert single['slot_error_samples'] == lane['slot_error_samples'] == 0
    with pytest.raises(ValueError, match='constant'):
        check_file(legacy, 's2b', 8 * SLOT)
    with pytest.raises(ValueError, match='disjoint'):
        check_file(flat, 'ci16', waveform.size)
    with flat.open('ab') as fp:
        fp.write(b'\0')
    with pytest.raises(ValueError, match='incomplete'):
        check_file(flat, 'ci16', 8 * SLOT)


def test_noise_does_not_predict_a_prefix():
    rng = np.random.default_rng(3)
    x = rng.standard_normal(20 * SLOT) + 1j * rng.standard_normal(20 * SLOT)
    report = compare_windows(x[:8*SLOT], x[-8*SLOT:], 12*SLOT)
    assert report.prefix_coherence < 0.18
