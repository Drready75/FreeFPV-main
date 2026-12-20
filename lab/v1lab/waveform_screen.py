"""Test DFT-spread phase structure against a clipping-matched OFDM null.

For each non-reference grid row, the observed statistic is the envelope
kurtosis after an inverse DFT over a declared contiguous allocation. The null
preserves every full-grid bin magnitude, randomizes its phase, transforms back
to time, applies the observed Sparrow2 component rails, returns to frequency,
and repeats the same allocation inverse DFT.

A significantly smaller observed kurtosis rejects independent random
subcarrier phases under this null. It is consistent with DFT spreading or some
other cross-subcarrier phase constraint. It does not prove SC-FDMA, QAM, the
allocation width, or a decoder.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from . import capture_quality, dmrs_cross_validate, iq, lte, pusch_dmrs


@dataclass(frozen=True)
class CaptureGrid:
    path: Path
    rows: np.ndarray
    clipping: capture_quality.LaneQuality
    clip_rotations: np.ndarray | None = None


@dataclass(frozen=True)
class WaveformCalibration:
    m_sc: int
    subcarrier_offset: int
    observed: float
    observed_per_capture: tuple[float, ...]
    null_median: float
    null_p05: float
    empirical_p: float
    effect: float


def envelope_kurtosis(values: np.ndarray, *, axis: int = -1) -> np.ndarray:
    """Return normalized complex-envelope fourth moment along *axis*."""
    power = np.abs(np.asarray(values)) ** 2
    mean = np.mean(power, axis=axis)
    return np.mean(power**2, axis=axis) / (mean**2 + 1e-30)


def allocation_kurtosis(rows: np.ndarray, bins: np.ndarray) -> np.ndarray:
    """Measure inverse-DFT envelope kurtosis for every frequency-grid row."""
    rows = np.asarray(rows)
    bins = np.asarray(bins)
    if rows.ndim != 2 or bins.ndim != 1 or bins.size == 0:
        raise ValueError("rows must be a matrix and bins a nonempty vector")
    if bins[0] < 0 or bins[-1] >= rows.shape[1]:
        raise ValueError("allocation bins must fit inside the grid")
    despread = np.fft.ifft(rows[:, bins], axis=1, norm="ortho")
    return envelope_kurtosis(despread, axis=1)


def clipping_matched_null_kurtosis(
    rows: np.ndarray,
    bins: np.ndarray,
    rng: np.random.Generator,
    *,
    rail: float = capture_quality.S2_RAIL / 32768.0,
    clip_rotations: np.ndarray | None = None,
) -> np.ndarray:
    """Randomize phases, clip in raw I/Q coordinates, and rescore rows."""
    rows = np.asarray(rows)
    bins = np.asarray(bins)
    if rows.ndim != 2 or bins.ndim != 1 or bins.size == 0:
        raise ValueError("rows must be a matrix and bins a nonempty vector")
    if not rail > 0:
        raise ValueError("rail must be positive")
    if clip_rotations is None:
        rotations = 1.0
    else:
        rotations = np.asarray(clip_rotations)
        if rotations.shape != rows.shape:
            raise ValueError("clip rotations must match the grid rows")
    phases = rng.uniform(-np.pi, np.pi, size=rows.shape)
    randomized = np.abs(rows) * np.exp(1j * phases)
    corrected_time = np.fft.ifft(np.fft.ifftshift(randomized, axes=1), axis=1)
    raw_time = corrected_time * rotations
    clipped_raw = np.clip(raw_time.real, -rail, rail) + 1j * np.clip(
        raw_time.imag, -rail, rail
    )
    clipped_corrected = clipped_raw * np.conj(rotations)
    clipped_grid = np.fft.fftshift(
        np.fft.fft(clipped_corrected, axis=1), axes=1
    )
    return allocation_kurtosis(clipped_grid, bins)


def load_capture_grid(
    path: Path,
    fmt: str = "s2",
    *,
    reference_symbol: int = 3,
) -> CaptureGrid:
    """Synchronize with the established grid and retain non-reference rows."""
    if fmt not in ("s2", "s2b"):
        raise ValueError("waveform screen currently requires an integer S2 lane")
    lane = 1 if fmt == "s2b" else 0
    reference = dmrs_cross_validate.load_reference_capture(path, fmt)
    # Use raw samples here. The synchronization helper uses a narrow DC notch,
    # but applying that notch before an envelope/null test would add another
    # time-domain filter to both the clipping and waveform statistics.
    samples = iq.load(path, fmt)
    grid, symbols = lte.grid(samples, reference.offset, reference.cfo_hz)
    starts: list[int] = []
    rebuilt_symbols: list[int] = []
    for slot_start in range(reference.offset - lte.SLOT, samples.size, lte.SLOT):
        for symbol in range(7):
            useful_start = int(slot_start + lte.SYM_START[symbol] + lte.CP[symbol])
            if useful_start >= 0 and useful_start + lte.N <= samples.size:
                starts.append(useful_start)
                rebuilt_symbols.append(symbol)
    if not np.array_equal(symbols, np.asarray(rebuilt_symbols)):
        raise AssertionError("grid timing metadata diverged from lte.grid")
    selected = symbols != reference_symbol
    rows = grid[selected]
    selected_starts = np.asarray(starts, dtype=np.float64)[selected]
    sample_numbers = selected_starts[:, None] + np.arange(lte.N)[None, :]
    # lte.grid removes CFO before the FFT. Rotate randomized corrected-time
    # nulls back into raw ADC I/Q coordinates for clipping, then remove the
    # same rotation before returning to the grid.
    clip_rotations = np.exp(
        2j * np.pi * reference.cfo_hz * sample_numbers / lte.FS
    )
    if rows.shape[0] == 0:
        raise ValueError(f"{path} has no complete non-reference rows")
    return CaptureGrid(
        path,
        rows,
        capture_quality.assess_s2_lane(path, lane),
        clip_rotations,
    )


def calibrate(
    captures: Sequence[CaptureGrid],
    m_sc: int,
    subcarrier_offset: int = 0,
    *,
    trials: int = 64,
    seed: int = 101,
    n_fft: int = lte.N,
) -> WaveformCalibration:
    """Compare observed capture medians with matched randomized trials."""
    if not captures:
        raise ValueError("at least one capture is required")
    if trials < 1:
        raise ValueError("trials must be positive")
    if any(capture.rows.shape[1] != n_fft for capture in captures):
        raise ValueError("every capture grid must match n_fft")
    bins = pusch_dmrs.shifted_allocation_bins(n_fft, m_sc, subcarrier_offset)
    observed_per_capture = tuple(
        float(np.median(allocation_kurtosis(capture.rows, bins)))
        for capture in captures
    )
    observed = float(np.median(observed_per_capture))
    rng = np.random.default_rng(seed)
    null = []
    for _ in range(trials):
        per_capture = [
            float(
                np.median(
                    clipping_matched_null_kurtosis(
                        capture.rows,
                        bins,
                        rng,
                        clip_rotations=capture.clip_rotations,
                    )
                )
            )
            for capture in captures
        ]
        null.append(float(np.median(per_capture)))
    null_values = np.asarray(null)
    return WaveformCalibration(
        m_sc,
        subcarrier_offset,
        observed,
        observed_per_capture,
        float(np.median(null_values)),
        float(np.quantile(null_values, 0.05)),
        (1.0 + float(np.count_nonzero(null_values <= observed))) / (trials + 1.0),
        float(np.median(null_values) - observed),
    )


def _expand_paths(values: Iterable[str]) -> list[Path]:
    paths: list[Path] = []
    for value in values:
        candidate = Path(value)
        paths.extend(sorted(candidate.glob("*.iq")) if candidate.is_dir() else [candidate])
    if not paths:
        raise ValueError("capture selection did not contain any IQ files")
    return list(dict.fromkeys(paths))


def _integer_list(value: str, label: str) -> tuple[int, ...]:
    try:
        values = tuple(int(item, 0) for item in value.split(",") if item)
    except ValueError as exc:
        raise ValueError(f"invalid {label} list") from exc
    if not values:
        raise ValueError(f"{label} list must not be empty")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", help="S2 IQ files or directories")
    parser.add_argument("--fmt", choices=("s2", "s2b"), default="s2")
    parser.add_argument(
        "--widths",
        default="1068,1092,1200,1356,1440",
        help="comma-separated even allocation widths",
    )
    parser.add_argument(
        "--offsets", default="0", help="comma-separated subcarrier offsets"
    )
    parser.add_argument("--trials", type=int, default=64)
    parser.add_argument("--seed", type=int, default=101)
    args = parser.parse_args(argv)
    try:
        widths = _integer_list(args.widths, "width")
        offsets = _integer_list(args.offsets, "offset")
        if any(width <= 0 or width & 1 or width >= lte.N for width in widths):
            raise ValueError("every width must be positive, even, and below 2048")
        captures = [load_capture_grid(path, args.fmt) for path in _expand_paths(args.paths)]
        results = [
            calibrate(
                captures,
                width,
                offset,
                trials=args.trials,
                seed=args.seed + 1000 * width + offset,
            )
            for width in widths
            for offset in offsets
        ]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    for capture in captures:
        quality = capture.clipping
        print(
            f"capture {capture.path}: rows={capture.rows.shape[0]} "
            f"rail={100.0 * quality.rail_component_fraction:.4f}% "
            f"rails/FFT={quality.expected_rail_components_per_2048_fft:.2f}"
        )
    print(
        "metric: lower observed inverse-DFT envelope kurtosis than the "
        "clipping-matched random-phase null"
    )
    for result in results:
        print(
            f"M={result.m_sc:4d} offset={result.subcarrier_offset:+4d} "
            f"observed={result.observed:.6f} null50/p05={result.null_median:.6f}/"
            f"{result.null_p05:.6f} effect={result.effect:+.6f} "
            f"empirical_p={result.empirical_p:.6f}"
        )
    print(
        "interpretation: separation supports cross-subcarrier phase structure only; "
        "it does not establish SC-FDMA, QAM, exact allocation, or LLRs"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
