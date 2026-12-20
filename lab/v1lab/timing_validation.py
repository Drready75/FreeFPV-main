"""Check the 2048-sample prefix and seven-symbol clock on disjoint raw IQ windows.

The format is an input hypothesis. A fit cannot identify an antenna, verify a
recorder clock, or detect dropped samples between the two windows.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import numpy as np

from . import iq, lte
from .probe import notch_dc


@dataclass(frozen=True)
class WindowResult:
    first_origin: int
    predicted_origin: int
    second_origin: int
    slot_error_samples: int
    prefix_coherence: float
    early_lag_control: float
    late_lag_control: float
    half_symbol_control: float


def balanced_origin(x: np.ndarray) -> int:
    """Give every slot origin the same number of normalized prefix comparisons."""
    a, b = x[:-lte.N], x[lte.N:]
    # Overlapping window sums can be much smaller than their prefix sums.
    # Accumulate in double precision, including when the input is complex64.
    def integral(values: np.ndarray) -> np.ndarray:
        dtype = np.complex128 if np.iscomplexobj(values) else np.float64
        return np.concatenate(([0], np.cumsum(values, dtype=dtype)))

    cross = integral(a.conj() * b)
    energy_a = integral(np.abs(a) ** 2)
    energy_b = integral(np.abs(b) ** 2)
    usable = (len(a) - int(max(lte.CP)) + 1) // lte.SLOT * lte.SLOT
    if usable < lte.SLOT:
        raise ValueError("need a complete slot at every candidate origin")
    folded = {}
    for length in np.unique(lte.CP):
        start, end = slice(0, usable), slice(length, length + usable)
        power = (energy_a[end] - energy_a[start]) * (energy_b[end] - energy_b[start])
        denom = np.sqrt(np.maximum(power, 0))
        corr = np.abs(cross[end] - cross[start])
        coherence = np.divide(corr, denom, out=np.zeros_like(corr), where=denom > 0)
        folded[length] = coherence.reshape(-1, lte.SLOT).mean(axis=0)
    score = sum(np.roll(folded[length], -int(pos)) for pos, length in zip(lte.SYM_START, lte.CP))
    return int(np.argmax(score))


def compare_windows(first: np.ndarray, second: np.ndarray, separation: int, *, baseline: bool = False) -> WindowResult:
    """Predict prefix positions without access to the second window during the fit."""
    minimum = lte.SLOT + lte.N + max(lte.CP)
    if min(first.size, second.size) < minimum or separation < first.size:
        raise ValueError("need two disjoint windows with at least one complete candidate slot each")
    for window in (first, second):
        if not np.isfinite(window).all() or not np.any(window != window[0]):
            raise ValueError("window contains non-finite or constant samples")
    first = notch_dc(first, lte.FS)
    second = notch_dc(second, lte.FS)
    if baseline:
        first_origin = lte.slot_timing(first)[0]
        second_origin = lte.slot_timing(second)[0]
    else:
        first_origin = balanced_origin(first)
        second_origin = balanced_origin(second)
    predicted = (first_origin - separation) % lte.SLOT
    error = (second_origin - predicted + lte.SLOT // 2) % lte.SLOT - lte.SLOT // 2
    # Use identical symbols and the inner 128 samples of each prefix in all
    # four comparisons. The cyclic shift and the two lag offsets are fixed.
    slots = np.arange(predicted - lte.SLOT, second.size, lte.SLOT)
    starts = (slots[:, None] + lte.SYM_START).ravel()
    starts = starts[(starts >= 0) & (starts + 144 + 1096 + lte.N <= second.size)]
    indices = starts[:, None] + np.arange(16, 144)

    def coherence(lag: int, shift: int = 0) -> float:
        prefix = second[indices + shift]
        tail = second[indices + shift + lag]
        denom = np.linalg.norm(prefix, axis=1) * np.linalg.norm(tail, axis=1)
        corr = np.abs(np.sum(prefix.conj() * tail, axis=1))
        normalized = np.divide(corr, denom, out=np.zeros_like(corr), where=denom > 0)
        return float(np.median(normalized))

    return WindowResult(first_origin, predicted, second_origin, error, coherence(lte.N),
                        coherence(lte.N - 48), coherence(lte.N + 48), coherence(lte.N, 1096))


def check_file(path: Path, fmt: str, window_samples: int | None, *, baseline: bool = False) -> dict:
    """Read two disjoint windows. Offsets and duration refer to the selected format."""
    stride = {"ci16": 4, "cf32": 8, "s2": 8, "s2b": 8}[fmt]
    samples, remainder = divmod(path.stat().st_size, stride)
    if remainder:
        raise ValueError(f"incomplete {fmt} sample at end of {path}")
    width = min(10 * lte.SLOT, samples // 2) if window_samples is None else window_samples
    if width <= 0 or 2 * width > samples:
        raise ValueError(f"cannot read two disjoint windows of {width} samples from {path}")
    start = samples - width
    first = iq.load(path, fmt, count=width)
    last = iq.load(path, fmt, offset=start, count=width)
    if min(first.size, last.size) != width:
        raise ValueError(f"short read from {path}")
    result = compare_windows(first, last, start, baseline=baseline)
    return dict(path=str(path), format=fmt, samples=samples, window_samples=width,
                second_start=start, detector="baseline" if baseline else "balanced", **asdict(result))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--fmt", required=True, choices=("ci16", "cf32", "s2", "s2b"),
                        help="single-channel raw IQ or one slot of a two-slot Sparrow2 dump")
    parser.add_argument("--window-samples", type=int, help="width of the first and last windows at 30.72 MS/s")
    parser.add_argument("--baseline", action="store_true", help="use the original lte.slot_timing estimator unchanged")
    args = parser.parse_args()
    for path in args.files:
        print(json.dumps(check_file(path, args.fmt, args.window_samples, baseline=args.baseline), allow_nan=False))


if __name__ == "__main__":
    main()
