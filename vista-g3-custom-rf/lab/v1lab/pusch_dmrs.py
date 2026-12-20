"""Search LTE PUSCH-style Zadoff--Chu reference candidates in Vista IQ captures.

This is an offline hypothesis test, not a claim that the Pigeon waveform is stock LTE.
It tests a useful alternative to the earlier "frequency-domain ZC is absent" conclusion:
for every LTE PUSCH root candidate, divide a candidate reference symbol by the
sequence and ask whether the resulting channel has a compact impulse response.

A correct reference turns ``Y[k] / S[k]`` into a physical channel.  A wrong
reference randomizes the phase, producing an impulse response spread across the
whole FFT.  The score is the largest circular energy window divided by total
channel energy.  Candidate cyclic shifts are intentionally omitted from the
score: they only translate the impulse response and do not change compactness.

The tool separates coherent reference classes before scoring.  This avoids
averaging together special slots or a different reference class.

Usage:
    PYTHONPATH=lab python -m v1lab.pusch_dmrs captures/rosetta1 --fmt s2

The output is evidence for or against a standard PUSCH-style family.  It does
not solve allocation, cyclic shift, scrambling, FEC, or video framing.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from . import iq, lte
from .probe import notch_dc


REFERENCE_MODELS = ("frequency", "extra-dft", "extra-idft")


@dataclass(frozen=True)
class RootCandidate:
    """One bounded root-family candidate and its mapping convention."""

    u: int
    v: int
    q: int
    orientation: str
    model: str = "frequency"


@dataclass(frozen=True)
class RootScore:
    candidate: RootCandidate
    median: float
    mean: float
    per_reference: tuple[float, ...]


def largest_prime_below(n: int) -> int:
    """Return the largest prime strictly smaller than *n*."""
    if n <= 3:
        raise ValueError("allocation must exceed three subcarriers")
    for candidate in range(n - 1, 1, -1):
        for divisor in range(2, int(candidate**0.5) + 1):
            if candidate % divisor == 0:
                break
        else:
            return candidate
    raise AssertionError("prime search failed")


def pusch_root_number(n_zc: int, u: int, v: int) -> int:
    """LTE 36.211-style root mapping for group *u* and sequence *v*.

    The caller deliberately searches these inputs directly instead of assuming a
    cell ID or hopping law.  This makes the routine useful for a customized LTE
    derivative while keeping the hypothesis explicit.
    """
    q_bar = n_zc * (u + 1) / 31.0
    sign = -1 if int(np.floor(2.0 * q_bar)) & 1 else 1
    return int(np.floor(q_bar + 0.5) + v * sign) % n_zc


def pusch_zc_sequence(m_sc: int, u: int, v: int, orientation: str = "direct") -> np.ndarray:
    """Generate a repeated PUSCH-style ZC sequence for *m_sc* subcarriers.

    ``orientation`` accepts ``direct`` or ``conjugate``.  The latter covers an
    FFT/sign convention ambiguity without turning the search into arbitrary
    waveform fitting.
    """
    if m_sc <= 0 or m_sc & 1:
        raise ValueError("m_sc must be positive and even")
    if not (0 <= u < 30 and v in (0, 1)):
        raise ValueError("u must be 0..29 and v must be 0 or 1")
    n_zc = largest_prime_below(m_sc)
    q = pusch_root_number(n_zc, u, v)
    n = np.arange(n_zc, dtype=np.float64)
    sequence = np.exp(-1j * np.pi * q * n * (n + 1.0) / n_zc)
    sequence = np.resize(sequence, m_sc).astype(np.complex64)
    if orientation == "conjugate":
        return np.conj(sequence)
    if orientation != "direct":
        raise ValueError("orientation must be direct or conjugate")
    return sequence


def modeled_reference_sequence(
    m_sc: int,
    u: int,
    v: int,
    orientation: str = "direct",
    model: str = "frequency",
) -> np.ndarray:
    """Return one candidate under a direct or extra-transform mapping.

    ``frequency`` uses the generated sequence directly on the candidate
    subcarriers. ``extra-dft`` and ``extra-idft`` apply one unitary transform
    before mapping. All variants are RMS-normalized so compactness scores remain
    on the same scale; their non-constant transformed magnitudes are retained.
    These are bounded hypotheses, not declarations about the transmitter.
    """
    sequence = pusch_zc_sequence(m_sc, u, v, orientation).astype(np.complex128)
    if model == "extra-dft":
        sequence = np.fft.fft(sequence, norm="ortho")
    elif model == "extra-idft":
        sequence = np.fft.ifft(sequence, norm="ortho")
    elif model != "frequency":
        raise ValueError(f"model must be one of {REFERENCE_MODELS}")
    rms = np.sqrt(np.mean(np.abs(sequence) ** 2))
    return (sequence / (rms + 1e-18)).astype(np.complex64)


def shifted_allocation_bins(n_fft: int, m_sc: int, subcarrier_offset: int = 0) -> np.ndarray:
    """Return a translated contiguous allocation with one center puncture.

    ``subcarrier_offset`` translates both allocation edges and the puncture on
    the FFT-shifted grid. A zero offset is the historical centered hypothesis.
    """
    if m_sc <= 0 or m_sc & 1 or m_sc >= n_fft:
        raise ValueError("m_sc must be even, positive, and smaller than n_fft")
    dc = n_fft // 2
    half = m_sc // 2
    bins = np.concatenate((np.arange(dc - half, dc), np.arange(dc + 1, dc + 1 + half)))
    bins += int(subcarrier_offset)
    if bins[0] < 0 or bins[-1] >= n_fft:
        raise ValueError("shifted allocation must fit inside the FFT")
    return bins


def centered_allocation_bins(n_fft: int, m_sc: int) -> np.ndarray:
    """Return the zero-offset allocation kept for compatibility."""
    return shifted_allocation_bins(n_fft, m_sc, 0)


def reference_coherence(rows: np.ndarray) -> np.ndarray:
    """Return phase-only pairwise coherence for reference rows."""
    if rows.ndim != 2 or rows.shape[0] == 0:
        raise ValueError("rows must be a nonempty matrix")
    unit = rows / (np.abs(rows) + 1e-12)
    out = np.abs(unit @ np.conj(unit.T)) / rows.shape[1]
    np.fill_diagonal(out, 0.0)
    return out


def largest_coherent_component(rows: np.ndarray, threshold: float = 0.25) -> tuple[np.ndarray, np.ndarray]:
    """Return indices of the largest phase-coherent reference class.

    A threshold is intentionally explicit.  It is a class-separation tool, not
    a claim that all rows with lower coherence are unrelated RF transmissions.
    """
    if not 0.0 < threshold < 1.0:
        raise ValueError("threshold must be between zero and one")
    coherence = reference_coherence(rows)
    seen: set[int] = set()
    components: list[list[int]] = []
    for root in range(rows.shape[0]):
        if root in seen:
            continue
        pending = [root]
        seen.add(root)
        component: list[int] = []
        while pending:
            current = pending.pop()
            component.append(current)
            for neighbor in np.flatnonzero(coherence[current] >= threshold):
                item = int(neighbor)
                if item not in seen:
                    seen.add(item)
                    pending.append(item)
        components.append(component)
    return np.array(max(components, key=len), dtype=np.int32), coherence


def circular_channel_compactness(
    received: np.ndarray,
    sequence: np.ndarray,
    bins: np.ndarray,
    n_fft: int,
    window: int = 160,
) -> float:
    """Score how compact the inferred channel impulse response is.

    A circular window makes the score independent of unknown FFT timing and
    cyclic shift.  This is important because those parameters are unresolved in
    the captured Vista waveform.
    """
    if received.size != sequence.size or received.size != bins.size:
        raise ValueError("received, sequence, and bins must have equal length")
    if not 1 <= window < n_fft:
        raise ValueError("window must fit inside the FFT")
    full = np.zeros(n_fft, dtype=np.complex64)
    full[bins] = received * np.conj(sequence) / (np.abs(sequence) ** 2 + 1e-12)
    impulse = np.fft.ifft(np.fft.ifftshift(full))
    power = np.abs(impulse) ** 2
    doubled = np.concatenate((power, power))
    csum = np.concatenate(([0.0], np.cumsum(doubled)))
    peak = np.max(csum[window:] - csum[:-window])
    return float(peak / (power.sum() + 1e-12))


def compactness_matrix(
    rows: np.ndarray,
    sequences: np.ndarray,
    bins: np.ndarray,
    n_fft: int,
    window: int = 160,
) -> np.ndarray:
    """Vectorized compactness scores with shape ``(rows, sequences)``."""
    rows = np.asarray(rows)
    sequences = np.asarray(sequences)
    bins = np.asarray(bins)
    if rows.ndim != 2 or sequences.ndim != 2:
        raise ValueError("rows and sequences must be matrices")
    if rows.shape[1] != bins.size or sequences.shape[1] != bins.size:
        raise ValueError("rows, sequences, and bins must have equal widths")
    if bins.size == 0 or np.unique(bins).size != bins.size:
        raise ValueError("bins must be nonempty and unique")
    if bins[0] < 0 or bins[-1] >= n_fft:
        raise ValueError("bins must fit inside the FFT")
    if not 1 <= window < n_fft:
        raise ValueError("window must fit inside the FFT")

    out = np.empty((rows.shape[0], sequences.shape[0]), dtype=np.float64)
    inverse = np.conj(sequences) / (np.abs(sequences) ** 2 + 1e-12)
    for row_index, row in enumerate(rows):
        # Match the scalar path's complex64 resource grid. Captured FFT rows do
        # not carry meaningful precision beyond their complex64 IQ source.
        full = np.zeros((sequences.shape[0], n_fft), dtype=np.complex64)
        full[:, bins] = inverse * row[None, :]
        impulse = np.fft.ifft(np.fft.ifftshift(full, axes=1), axis=1)
        power = np.abs(impulse) ** 2
        doubled = np.concatenate((power, power), axis=1)
        csum = np.concatenate((np.zeros((power.shape[0], 1)), np.cumsum(doubled, axis=1)), axis=1)
        peak = np.max(csum[:, window:] - csum[:, :-window], axis=1)
        out[row_index] = peak / (np.sum(power, axis=1) + 1e-12)
    return out


def standard_root_candidates(
    m_sc: int,
    models: Iterable[str] = ("frequency",),
) -> tuple[list[RootCandidate], np.ndarray]:
    """Return candidate labels and their modeled reference sequences."""
    labels: list[RootCandidate] = []
    sequences: list[np.ndarray] = []
    n_zc = largest_prime_below(m_sc)
    for model in models:
        if model not in REFERENCE_MODELS:
            raise ValueError(f"model must be one of {REFERENCE_MODELS}")
        for u in range(30):
            for v in (0, 1):
                q = pusch_root_number(n_zc, u, v)
                for orientation in ("direct", "conjugate"):
                    labels.append(RootCandidate(u, v, q, orientation, model))
                    sequences.append(modeled_reference_sequence(m_sc, u, v, orientation, model))
    return labels, np.asarray(sequences)


def search_standard_roots(
    rows: np.ndarray,
    bins: np.ndarray,
    n_fft: int = lte.N,
    window: int = 160,
    models: Iterable[str] = ("frequency",),
) -> list[RootScore]:
    """Score bounded root-family candidates against reference rows."""
    labels, sequences = standard_root_candidates(int(bins.size), models)
    values = compactness_matrix(rows, sequences, bins, n_fft, window)
    scores = [
        RootScore(
            candidate,
            float(np.median(values[:, index])),
            float(np.mean(values[:, index])),
            tuple(float(value) for value in values[:, index]),
        )
        for index, candidate in enumerate(labels)
    ]
    return sorted(scores, key=lambda item: item.median, reverse=True)


def resource_grid(path: Path, fmt: str) -> tuple[np.ndarray, np.ndarray, int, float]:
    """Load one Sparrow2 capture and return a CFO-corrected grid."""
    samples = notch_dc(iq.load(path, fmt), lte.FS)
    offset, _ = lte.slot_timing(samples)
    cfo = lte.cfo_fractional(samples, offset)
    grid, symbol_index = lte.grid(samples, offset, cfo)
    return grid, symbol_index, offset, cfo


def report_capture(
    path: Path,
    fmt: str,
    symbol: int,
    m_sc: int,
    threshold: float,
    window: int,
    top: int,
) -> tuple[list[RootScore], np.ndarray, int, float]:
    """Run the root search for one capture and return its ranked result."""
    grid, symbol_index, offset, cfo = resource_grid(path, fmt)
    bins = centered_allocation_bins(lte.N, m_sc)
    rows = grid[symbol_index == symbol][:, bins]
    component, _ = largest_coherent_component(rows, threshold)
    selected = rows[component]
    # A singleton cannot reject a root.  Keep the capture visible but score all
    # rows so callers can distinguish a weak result from a coherent class.
    if selected.shape[0] < 3:
        selected = rows
    return search_standard_roots(selected, bins, lte.N, window), component, offset, cfo


def _paths(path: str) -> Iterable[Path]:
    candidate = Path(path)
    return sorted(candidate.glob("*.iq")) if candidate.is_dir() else [candidate]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", help="one IQ file or a directory of IQ files")
    parser.add_argument("--fmt", default="s2", choices=iq.FORMATS)
    parser.add_argument("--symbol", type=int, default=3, choices=range(7))
    parser.add_argument("--m-sc", type=int, default=1200, help="historical candidate width; use cross-validation for allocation")
    parser.add_argument("--coherence", type=float, default=0.25)
    parser.add_argument("--window", type=int, default=160)
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args(argv)

    for path in _paths(args.path):
        scores, component, offset, cfo = report_capture(
            path, args.fmt, args.symbol, args.m_sc, args.coherence, args.window, args.top
        )
        values = np.array([item.median for item in scores])
        print(
            f"{path.name}: offset={offset} cfo_fractional={cfo:.1f}Hz "
            f"class={component.tolist()} score_p50={np.median(values):.4f} "
            f"score_p95={np.quantile(values, 0.95):.4f}"
        )
        for item in scores[: args.top]:
            candidate = item.candidate
            print(
                f"  u={candidate.u:2d} v={candidate.v} q={candidate.q:4d} "
                f"{candidate.orientation:9s} median={item.median:.4f} mean={item.mean:.4f}"
            )


if __name__ == "__main__":
    main()
