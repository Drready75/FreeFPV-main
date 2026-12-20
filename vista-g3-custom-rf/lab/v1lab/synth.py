"""Synthetic bursty OFDM with known parameters, to validate the blind estimators before real captures."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class OfdmParams:
    fs: float = 30.72e6          # sample rate
    n_fft: int = 1024
    n_cp: int = 72
    used: int = 600              # occupied subcarriers, split around DC (DC left empty)
    qam: int = 16                # 4, 16, 64
    symbols_per_burst: int = 14
    burst_period_s: float = 1e-3  # start-to-start; gap is silence
    snr_db: float = 20.0
    cfo_hz: float = 0.0


def qam_points(m: int) -> np.ndarray:
    k = int(round(np.sqrt(m)))
    if k * k != m:
        raise ValueError("square QAM only")
    lv = np.arange(-(k - 1), k, 2, dtype=np.float32)
    pts = (lv[:, None] + 1j * lv[None, :]).ravel()
    return (pts / np.sqrt(np.mean(np.abs(pts) ** 2))).astype(np.complex64)


def subcarrier_bins(n_fft: int, used: int) -> np.ndarray:
    half = used // 2
    return np.r_[np.arange(1, half + 1), np.arange(n_fft - half, n_fft)]


def ofdm_symbols(p: OfdmParams, count: int, rng: np.random.Generator) -> np.ndarray:
    pts = qam_points(p.qam)
    bins = subcarrier_bins(p.n_fft, p.used)
    freq = np.zeros((count, p.n_fft), np.complex64)
    freq[:, bins] = pts[rng.integers(0, pts.size, size=(count, bins.size))]
    t = np.fft.ifft(freq, axis=1) * (p.n_fft / np.sqrt(p.used))  # unit average power
    t = np.concatenate([t[:, -p.n_cp:], t], axis=1)  # cyclic prefix
    return t.ravel().astype(np.complex64)


def bursty_ofdm(p: OfdmParams, duration_s: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(duration_s * p.fs)
    period = int(p.burst_period_s * p.fs)
    x = np.zeros(n, np.complex64)
    for start in range(int(0.1 * period), n, period):
        b = ofdm_symbols(p, p.symbols_per_burst, rng)
        end = min(n, start + b.size)
        x[start:end] = b[: end - start]
    if p.cfo_hz:
        x *= np.exp(2j * np.pi * p.cfo_hz * np.arange(n) / p.fs).astype(np.complex64)
    noise_pow = 10 ** (-p.snr_db / 10)
    x += (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64) * np.sqrt(noise_pow / 2)
    return x.astype(np.complex64)
