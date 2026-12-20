"""The blind estimators must recover known parameters from synthetic bursty OFDM."""
import numpy as np
import pytest

from v1lab import iq, probe
from v1lab.synth import OfdmParams, bursty_ofdm

CASES = [
    OfdmParams(),                                                        # LTE-20-like numerology
    OfdmParams(n_fft=512, n_cp=36, used=300, qam=4, cfo_hz=12e3, snr_db=12),
    OfdmParams(fs=15.36e6, n_fft=256, n_cp=32, used=200, qam=64, burst_period_s=0.5e-3),
]


@pytest.mark.parametrize("p", CASES, ids=lambda p: f"N{p.n_fft}cp{p.n_cp}")
def test_recovers_numerology(p):
    x = bursty_ofdm(p, 0.03)
    r = probe.analyse(x, p.fs)
    assert r.n_fft == p.n_fft
    assert r.n_cp == p.n_cp
    assert r.cp_lag_contrast > 5
    assert abs(r.cfo_hz - p.cfo_hz) < 0.02 * p.fs / p.n_fft
    assert abs(r.used_subcarriers - p.used) <= 0.02 * p.used
    burst_samples = p.symbols_per_burst * (p.n_fft + p.n_cp)
    assert r.burst_period_us_median == pytest.approx(p.burst_period_s * 1e6, rel=0.02)
    assert r.burst_len_us_median == pytest.approx(burst_samples / p.fs * 1e6, rel=0.05)
    assert r.occupied_bw_hz == pytest.approx(p.used * p.fs / p.n_fft, rel=0.08)


def test_noise_only_says_so():
    rng = np.random.default_rng(0)
    x = (rng.standard_normal(200_000) + 1j * rng.standard_normal(200_000)).astype(np.complex64)
    r = probe.analyse(x, 30.72e6)
    assert r.n_cp == 0 and r.notes


def test_demod_rejects_negative_cp_without_empty_fft():
    x = np.ones(4096, dtype=np.complex64)
    rows = probe.demod_symbols(x, 30.72e6, [(0, x.size)], 2048, -1, 0.0)
    assert rows.shape == (0, 2048)


@pytest.mark.parametrize("fmt", ["cf32", "ci16", "ci8", "npy"])
def test_iq_roundtrip(tmp_path, fmt):
    x = (np.exp(1j * np.linspace(0, 20, 1000)) * 0.5).astype(np.complex64)
    f = tmp_path / f"c.{fmt}"
    iq.save(f, x)
    y = iq.load(f)
    assert np.max(np.abs(y - x)) < {"cf32": 1e-7, "npy": 1e-7, "ci16": 1e-4, "ci8": 1e-2}[fmt]
    assert np.allclose(iq.load(f, count=10, offset=100), y[100:110])
