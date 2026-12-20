"""LTE-numerology helpers for the V1 downlink: 30.72 MSPS, N=2048, normal CP (160 then 6×144) per 0.5 ms slot.

Established on captures/vista_2584 (see research/findings.md). Everything here is a hypothesis-test tool:
it assumes the numerology and measures how well the capture fits it.
"""
from __future__ import annotations

import numpy as np

FS = 30.72e6
N = 2048
SLOT = 15360
CP = np.array([160, 144, 144, 144, 144, 144, 144])
SYM_START = np.concatenate([[0], np.cumsum(CP + N)[:-1]])  # CP start of each symbol within a slot


def _cp_sums(x: np.ndarray) -> np.ndarray:
    c = x[:-N] * np.conj(x[N:])
    return np.concatenate([[0], np.cumsum(c)])


def slot_timing(x: np.ndarray) -> tuple[int, np.ndarray]:
    """Offset (0..SLOT-1) of a slot start that maximises the summed CP correlation over every
    symbol in the capture, using the exact 160/144 CP layout. Returns (offset, score per offset)."""
    C = _cp_sums(x)
    last = C.size - 1
    score = np.zeros(SLOT)
    for o in range(SLOT):
        t = (o + np.arange(0, x.size, SLOT)[:, None] + SYM_START[None, :]).ravel()
        L = np.tile(CP, t.size // CP.size)
        # ``offset - SLOT`` intentionally includes the preceding slot when it
        # exists.  Do not let negative NumPy indices wrap to the tail of C:
        # that would blend unrelated symbols into the timing score.
        ok = (t >= 0) & (t + L <= last)
        score[o] = np.abs(C[t[ok] + L[ok]] - C[t[ok]]).sum()
    return int(np.argmax(score)), score


def cfo_fractional(x: np.ndarray, offset: int) -> float:
    """Carrier offset modulo ±7.5 kHz from the phase of the CP correlations at known positions."""
    C = _cp_sums(x)
    acc = 0j
    for s in range(offset - SLOT, x.size, SLOT):
        for k in range(7):
            t = s + SYM_START[k]
            if t >= 0 and t + CP[k] < C.size:
                acc += C[t + CP[k]] - C[t]
    return float(-np.angle(acc) * FS / (2 * np.pi * N))


def grid(x: np.ndarray, offset: int, cfo_hz: float = 0.0, fft_shift: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """FFT of every whole symbol: returns (Y[nsym, N] fftshifted so DC is at N//2, symbol index 0..6 in slot).
    `fft_shift` moves the FFT window that many samples earlier into the CP (avoids ISI from late timing)."""
    n = np.arange(x.size)
    y = x * np.exp(-2j * np.pi * cfo_hz * n / FS).astype(np.complex64)
    rows, idx = [], []
    for s in range(offset - SLOT, x.size, SLOT):
        for k in range(7):
            a = s + SYM_START[k] + CP[k] - fft_shift
            if a >= 0 and a + N <= x.size:
                rows.append(np.fft.fftshift(np.fft.fft(y[a:a + N])))
                idx.append(k)
    return np.array(rows), np.array(idx)
