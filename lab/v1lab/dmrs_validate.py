"""Validate competing Vista DMRS tests with synthetic ground truth and capture nulls.

Two existing observations need reconciliation:

* a direct Zadoff--Chu second-difference test was weak on captured reference
  rows; and
* a PUSCH-root compactness search consistently prefers one root family.

The two tests answer different questions and both can be distorted by channel,
noise, allocation, and multiple-hypothesis effects.  This module makes those
limits measurable with controlled synthetic signals and phase-randomized capture
nulls.  It never reads session material and never contacts hardware.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import iq, lte, pusch_dmrs
from .probe import notch_dc


@dataclass(frozen=True)
class ValidationResult:
    phase_ratio: float
    correct_score: float
    runner_up_score: float
    random_best_median: float
    random_best_p95: float


def zc_second_difference_coherence(values: np.ndarray) -> float:
    """Measure the constant second phase difference expected from a ZC sequence.

    This deliberately works on received values, not a deconvolved sequence.  A
    low score therefore proves neither that ZC is absent nor that the result is
    a bad measurement; the synthetic fixture quantifies that limitation.
    """
    values = np.asarray(values, dtype=np.complex128)
    if values.size < 3:
        return 0.0
    ratio = values[2:] * values[:-2] / (values[1:-1] ** 2 + 1e-18)
    unit = ratio / (np.abs(ratio) + 1e-18)
    return float(np.abs(np.mean(unit)))


def short_channel(n_fft: int, rng: np.random.Generator, taps: int = 24) -> np.ndarray:
    """Return an FFT-shifted frequency response for a normalized short channel."""
    impulse = np.zeros(n_fft, dtype=np.complex128)
    delays = np.array([0, 3, 9, 17, taps - 1])
    gains = np.array([1.0, 0.42, 0.28, 0.17, 0.10]) * np.exp(1j * rng.uniform(-np.pi, np.pi, 5))
    impulse[delays] = gains
    impulse /= np.sqrt(np.sum(np.abs(impulse) ** 2))
    return np.fft.fftshift(np.fft.fft(impulse))


def noisy_reference(
    sequence: np.ndarray,
    bins: np.ndarray,
    *,
    snr_db: float,
    rng: np.random.Generator,
    n_fft: int = lte.N,
) -> np.ndarray:
    """Pass a known reference through a short channel and complex Gaussian noise."""
    response = short_channel(n_fft, rng)[bins]
    signal = response * sequence
    noise_power = np.mean(np.abs(signal) ** 2) / (10.0 ** (snr_db / 10.0))
    noise = np.sqrt(noise_power / 2.0) * (rng.standard_normal(signal.size) + 1j * rng.standard_normal(signal.size))
    return signal + noise


def root_score(rows: np.ndarray, bins: np.ndarray, n_fft: int = lte.N) -> tuple[float, float]:
    """Return the best and second-best PUSCH-root compactness score."""
    scores = pusch_dmrs.search_standard_roots(rows, bins, n_fft, 160)
    return scores[0].median, scores[1].median


def synthetic_validation(
    *,
    m_sc: int = 1200,
    u: int = 20,
    v: int = 1,
    snr_db: float = 16.0,
    trials: int = 48,
    seed: int = 7,
) -> ValidationResult:
    """Compare a true-root score with phase-randomized null references."""
    rng = np.random.default_rng(seed)
    bins = pusch_dmrs.centered_allocation_bins(lte.N, m_sc)
    sequence = pusch_dmrs.pusch_zc_sequence(m_sc, u, v)
    rows = np.array([noisy_reference(sequence, bins, snr_db=snr_db, rng=rng) for _ in range(7)])
    correct, runner_up = root_score(rows, bins)
    null_scores = []
    for _ in range(trials):
        # Preserve the received magnitudes but destroy every sequence/channel
        # phase relationship.  This is stricter than simply adding noise.
        null = np.abs(rows) * np.exp(1j * rng.uniform(-np.pi, np.pi, rows.shape))
        null_scores.append(root_score(null, bins)[0])
    return ValidationResult(
        zc_second_difference_coherence(rows[0]),
        correct,
        runner_up,
        float(np.median(null_scores)),
        float(np.quantile(null_scores, 0.95)),
    )


def capture_root_and_null(path: Path, fmt: str, m_sc: int, phase: int, trials: int, seed: int) -> dict[str, float]:
    """Run one captured reference class against an empirical phase-randomized null."""
    samples = notch_dc(iq.load(path, fmt), lte.FS)
    base, _ = lte.slot_timing(samples)
    offset = (base + int(lte.SYM_START[phase])) % lte.SLOT
    cfo = lte.cfo_fractional(samples, offset)
    grid, index = lte.grid(samples, offset, cfo)
    bins = pusch_dmrs.centered_allocation_bins(lte.N, m_sc)
    references = grid[index == 3][:, bins]
    component, _ = pusch_dmrs.largest_coherent_component(references, 0.25)
    rows = references[component] if component.size >= 3 else references
    observed, runner_up = root_score(rows, bins)
    rng = np.random.default_rng(seed)
    null = []
    for _ in range(trials):
        phase_randomized = np.abs(rows) * np.exp(1j * rng.uniform(-np.pi, np.pi, rows.shape))
        null.append(root_score(phase_randomized, bins)[0])
    return {
        "offset": float(offset),
        "cfo_fractional_hz": float(cfo),
        "references": float(rows.shape[0]),
        "phase_ratio": zc_second_difference_coherence(rows[0]),
        "observed_best": observed,
        "observed_runner_up": runner_up,
        "null_median": float(np.median(null)),
        "null_p95": float(np.quantile(null, 0.95)),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--fmt", default="s2", choices=iq.FORMATS)
    parser.add_argument("--m-sc", type=int, default=1200, help="candidate width for this controlled test; not a final allocation")
    parser.add_argument("--phase", type=int, default=0, choices=range(7))
    parser.add_argument("--trials", type=int, default=48)
    args = parser.parse_args(argv)

    synthetic = synthetic_validation(m_sc=args.m_sc, trials=args.trials)
    print("synthetic:")
    print(f"  received ZC phase-ratio coherence: {synthetic.phase_ratio:.4f}")
    print(f"  correct compactness: {synthetic.correct_score:.4f}; runner-up: {synthetic.runner_up_score:.4f}")
    print(f"  phase-null best-root median/p95: {synthetic.random_best_median:.4f}/{synthetic.random_best_p95:.4f}")
    if args.capture:
        got = capture_root_and_null(args.capture, args.fmt, args.m_sc, args.phase, args.trials, 11)
        print(f"capture: {args.capture.name}")
        for key, value in got.items():
            print(f"  {key}: {value:.4f}")


if __name__ == "__main__":
    main()
