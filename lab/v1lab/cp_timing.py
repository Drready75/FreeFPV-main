"""Cyclic-prefix timing test for the firmware 2048-point normal-CP pattern.

This does not demap, equalize, or score a constellation.  A capture passes
only when its CP coherence beats complex noise and a synthetic signal with
this same pattern is recovered at a known delay.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .lte import CP, FS, N, SLOT, SYM_START, _cp_sums, cfo_fractional, slot_timing


def synthesize_normal_cp(offset: int, cfo_hz: float, slots: int = 4, seed: int = 0) -> np.ndarray:
    """Build a delayed OFDM signal that uses the firmware CP lengths and nothing else."""
    if offset < 0 or slots < 1:
        raise ValueError("offset and slots must be positive")
    generator = np.random.default_rng(seed)
    pieces: list[np.ndarray] = []
    for _ in range(slots):
        for length in CP:
            spectrum = generator.normal(size=N) + 1j * generator.normal(size=N)
            symbol = np.fft.ifft(spectrum)
            pieces.append(symbol[-int(length) :])
            pieces.append(symbol)
    body = np.concatenate(pieces)
    delayed = np.concatenate((np.zeros(offset, dtype=np.complex128), body))
    sample = np.arange(delayed.size)
    rotated = delayed * np.exp(2j * np.pi * cfo_hz * sample / FS)
    return rotated.astype(np.complex64)


def symbol_coherence(samples: np.ndarray, offset: int) -> np.ndarray:
    """CP-to-body coherence for every firmware symbol that fits.

    Each value is ``|sum x[n] conj(x[n+N])| / sum |x[n]|^2`` over that symbol's
    cyclic prefix.  One means the prefix is a copy of the symbol tail.
    """
    if not 0 <= offset < SLOT:
        raise ValueError("offset must lie inside one slot")
    prefix = _cp_sums(samples)
    last = prefix.size - 1
    values: list[complex] = []
    energies: list[float] = []
    for slot in range(offset, samples.size, SLOT):
        for index, length in enumerate(CP):
            start = slot + int(SYM_START[index])
            if start < 0 or start + int(length) > last:
                continue
            values.append(prefix[start + int(length)] - prefix[start])
            energies.append(float(np.sum(np.abs(samples[start : start + int(length)]) ** 2)))
    if not values:
        raise ValueError("capture is shorter than one cyclic prefix")
    coherence = np.abs(np.array(values)) / (np.array(energies) + 1e-18)
    return coherence.astype(np.float64)


@dataclass(frozen=True)
class TimingReport:
    offset: int
    peak_to_median: float
    half_offset_delta: int
    cfo_hz: float
    half_cfo_delta_hz: float
    median_coherence: float
    noise_median_coherence: float


def measure(samples: np.ndarray, noise_seed: int = 1) -> TimingReport:
    """Time one capture and compare its CP coherence with equal-length noise."""
    data = np.asarray(samples, dtype=np.complex64)
    if data.size < SLOT + N:
        raise ValueError("need at least one slot plus one FFT")
    offset, score = slot_timing(data)
    order = np.argsort(score)
    peak = float(score[order[-1]])
    median = float(np.median(score))
    mid = data.size // 2
    first, _first_score = slot_timing(data[:mid])
    second, _second_score = slot_timing(data[mid:])
    predicted = (first - (mid % SLOT)) % SLOT
    delta = (second - predicted) % SLOT
    delta = min(int(delta), SLOT - int(delta))
    cfo = cfo_fractional(data, offset)
    cfo_first = cfo_fractional(data[:mid], first)
    cfo_second = cfo_fractional(data[mid:], second)
    coherence = symbol_coherence(data, offset)
    generator = np.random.default_rng(noise_seed)
    noise = (generator.normal(size=data.size) + 1j * generator.normal(size=data.size)).astype(np.complex64)
    noise_coherence = symbol_coherence(noise, offset)
    return TimingReport(
        offset=offset,
        peak_to_median=peak / (median + 1e-18),
        half_offset_delta=int(delta),
        cfo_hz=cfo,
        half_cfo_delta_hz=float(cfo_second - cfo_first),
        median_coherence=float(np.median(coherence)),
        noise_median_coherence=float(np.median(noise_coherence)),
    )
