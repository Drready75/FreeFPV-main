import numpy as np
import pytest

from v1lab import lte
from v1lab.comb_reference import BAND_SIZE, BAND_STARTS, central_grid, comb_fit, evaluate, fit_qam, reference


def test_prediction_uses_unseen_pilot_tones():
    rng = np.random.default_rng(11)
    band = np.exp(2j * np.pi * rng.random(BAND_SIZE))
    n = np.arange(BAND_SIZE // 2)
    band[1::2] = reference(n) * np.exp(1j * (1.1 + 0.13 * n))
    parity, fit, predicted, _ = comb_fit(band)
    assert parity == 1 and fit > 0.99 and predicted > 0.99
    band[BAND_SIZE // 2:] *= np.exp(2j * np.pi * rng.random(BAND_SIZE // 2))
    parity, fit, predicted, _ = comb_fit(band)
    assert parity == 1 and fit > 0.99 and abs(predicted) < 0.25


def test_qam_fit_is_independent_of_validation_points():
    k = np.arange(BAND_SIZE)
    rng = np.random.default_rng(12)
    fit = (k // 8) % 2 == 0
    values = (rng.choice([-1, 1], k.size) + 1j * rng.choice([-1, 1], k.size)) * np.exp(1j * (0.2 + k * .048))
    aligned, errors = fit_qam(values)
    assert max(errors[4]) < 0.001
    values[~fit] *= np.exp(2j * np.pi * rng.random(np.sum(~fit)))
    other, noisy_errors = fit_qam(values)
    assert np.allclose(other[fit], aligned[fit])
    assert errors[4][0] == noisy_errors[4][0] and noisy_errors[4][1] > 0.1


def test_valid_symbol_export_and_timestamp_on_a_known_waveform(tmp_path):
    rng = np.random.default_rng(13)
    parts = []
    pilot = reference(np.arange(BAND_SIZE // 2))
    for _ in range(18):
        for index, prefix in enumerate(lte.CP):
            spectrum = np.zeros(lte.N, dtype=np.complex64)
            for start in BAND_STARTS:
                left = start + lte.N // 2
                if index == 3:
                    spectrum[left:left+BAND_SIZE:2] = pilot
                else:
                    spectrum[left:left+BAND_SIZE] = (rng.choice([-1, 1], BAND_SIZE) +
                                                     1j * rng.choice([-1, 1], BAND_SIZE)) / np.sqrt(2)
            time = np.fft.ifft(np.fft.ifftshift(spectrum))
            parts.extend((time[-prefix:], time))
    path, output = tmp_path / 'test.cf32', tmp_path / 'symbols.npz'
    np.concatenate(parts).astype('<c8').tofile(path)
    report = evaluate(path, 'cf32', symbols_out=output)
    assert report['low_error_counts']['observed'][4] > 80
    counts = report['low_error_counts']
    assert sum(counts['noise'].values()) == sum(counts['random_phase'].values()) == 0
    # For a flat noiseless QPSK channel, permuting its four discrete phases
    # still produces valid QPSK. This particular control preserves the signal.
    assert counts['permuted_phase'][4] > 80
    with np.load(output, allow_pickle=False) as data:
        records = data['records']
        assert data['points'].shape == (len(records), BAND_SIZE)
        assert set(records['ref_fft_start'] % lte.SLOT) == {lte.SYM_START[3] + lte.CP[3]}
        assert set(records['qam_order']) == {4}
        assert np.all(records['fft_start'] >= 9 * lte.SLOT)
    with pytest.raises(FileExistsError):
        evaluate(path, 'cf32', symbols_out=output)


def test_central_grid_predicts_the_unfitted_side_of_dc():
    rng = np.random.default_rng(14)
    bins = lte.N // 2 + np.r_[np.arange(-600, 0), np.arange(1, 601)]
    grid = np.zeros((7, lte.N), dtype=np.complex64)
    indices = np.arange(7)
    times = lte.SYM_START + lte.CP
    grid[:, bins] = rng.choice([-1, 1], (7, 1200)) + 1j * rng.choice([-1, 1], (7, 1200))
    grid[3] = 0
    grid[3, bins[::2]] = reference(np.arange(600))
    report = central_grid(grid, indices, times, 1)
    assert report['tested_symbols'] == len(report['accepted']['observed']) == 6
    assert {r['qam_order'] for r in report['accepted']['observed']} == {4}
    assert report['next_symbol'] == {'tested': 4, 'passed': 4, 'random_phase_passed': 0}
    grid[np.ix_(indices != 3, bins[600:])] *= np.exp(2j * np.pi * rng.random((6, 600)))
    broken = central_grid(grid, indices, times, 1)
    assert broken['tested_symbols'] == 6 and not broken['accepted']['observed']
