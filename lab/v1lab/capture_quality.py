"""Detect hard clipping and other integrity limits in Sparrow2 IQ captures.

Sparrow2 stores each complex sample lane as signed int16 values, but the live
RXDFE output observed in the G3 captures is bounded to ``[-2047, 2047]``. A
large pile-up at either endpoint is hard clipping, not ordinary quantization.
Even a small scalar rail fraction can affect most 2048-sample FFT windows and
spread nonlinear distortion across every subcarrier.

This module reports the measurements. It does not try to repair clipped IQ or
claim that a capture becomes decoder-ready below an arbitrary threshold.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Iterable

import numpy as np

S2_FRAME_COMPONENTS = 4
S2_LANES = 2
S2_RAIL = 2047
S2_NEAR_RAIL = 2000
S2_ADJACENT_START = 2032


@dataclass(frozen=True)
class LaneQuality:
    """Measured integrity statistics for one Sparrow2 complex-sample lane."""

    path: str
    lane: int
    samples: int
    minimum: int
    maximum: int
    rms_counts: float
    zero_sample_fraction: float
    rail_components: int
    rail_component_fraction: float
    near_rail_component_fraction: float
    rail_pileup_ratio: float
    expected_rail_components_per_2048_fft: float
    envelope_kurtosis: float
    papr: float
    hard_clipping_detected: bool
    sample_width_violation: bool

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _safe_ratio(numerator: float, denominator: float) -> float:
    if denominator > 0:
        return float(numerator / denominator)
    return float("inf") if numerator > 0 else 0.0


def assess_lane_components(
    components: np.ndarray,
    *,
    path: str = "<array>",
    lane: int = 0,
    n_fft: int = 2048,
) -> LaneQuality:
    """Assess an ``(samples, 2)`` integer I/Q lane without modifying it."""
    values = np.asarray(components)
    if values.ndim != 2 or values.shape[1] != 2 or values.shape[0] == 0:
        raise ValueError("components must have shape (nonzero samples, 2)")
    if not np.issubdtype(values.dtype, np.integer):
        raise ValueError("components must retain their integer capture codes")
    if lane not in range(S2_LANES):
        raise ValueError("lane must be 0 or 1")
    if n_fft <= 0:
        raise ValueError("n_fft must be positive")

    signed = values.astype(np.int32, copy=False)
    flat = signed.ravel()
    absolute = np.abs(flat)
    rail_components = int(np.count_nonzero(absolute == S2_RAIL))
    rail_fraction = rail_components / flat.size
    near_fraction = float(np.mean(absolute >= S2_NEAR_RAIL))
    counts = np.bincount(
        np.minimum(absolute, S2_RAIL), minlength=S2_RAIL + 1
    )
    adjacent_mean = float(np.mean(counts[S2_ADJACENT_START:S2_RAIL]))
    pileup = _safe_ratio(float(counts[S2_RAIL]), adjacent_mean)
    # Require both enough endpoint observations and a clear discontinuity over
    # neighboring codes. This avoids calling one accidental endpoint sample a
    # clipping process while detecting the 60x-100x piles in the RF captures.
    hard_clipping = rail_components >= 32 and pileup >= 8.0
    width_violation = bool(np.any(absolute > S2_RAIL))

    complex_values = signed[:, 0].astype(np.float64) + 1j * signed[:, 1]
    power = np.abs(complex_values) ** 2
    mean_power = float(np.mean(power))
    if mean_power > 0:
        envelope_kurtosis = float(np.mean(power**2) / mean_power**2)
        papr = float(np.max(power) / mean_power)
    else:
        envelope_kurtosis = 0.0
        papr = 0.0

    return LaneQuality(
        str(path),
        lane,
        int(values.shape[0]),
        int(np.min(signed)),
        int(np.max(signed)),
        float(np.sqrt(np.mean(flat.astype(np.float64) ** 2))),
        float(np.mean(np.all(signed == 0, axis=1))),
        rail_components,
        float(rail_fraction),
        near_fraction,
        pileup,
        float(2 * n_fft * rail_fraction),
        envelope_kurtosis,
        papr,
        hard_clipping,
        width_violation,
    )


def load_s2_frames(path: str | Path) -> np.ndarray:
    """Load complete Sparrow2 frames while preserving raw int16 codes."""
    capture = Path(path)
    raw = np.fromfile(capture, dtype=np.int16)
    complete = raw.size // S2_FRAME_COMPONENTS
    if complete == 0:
        raise ValueError(f"{capture} does not contain a complete S2 frame")
    return raw[: complete * S2_FRAME_COMPONENTS].reshape(-1, S2_FRAME_COMPONENTS)


def assess_s2_lane(path: str | Path, lane: int = 0, *, n_fft: int = 2048) -> LaneQuality:
    """Assess one lane from an on-disk two-lane Sparrow2 capture."""
    if lane not in range(S2_LANES):
        raise ValueError("lane must be 0 or 1")
    frames = load_s2_frames(path)
    start = lane * 2
    return assess_lane_components(
        frames[:, start : start + 2], path=str(path), lane=lane, n_fft=n_fft
    )


def assess_paths(paths: Iterable[Path], lanes: Iterable[int]) -> list[LaneQuality]:
    """Assess selected lanes in path order."""
    lane_values = tuple(dict.fromkeys(int(lane) for lane in lanes))
    if not lane_values or any(lane not in range(S2_LANES) for lane in lane_values):
        raise ValueError("lanes must contain only 0 and/or 1")
    return [assess_s2_lane(path, lane) for path in paths for lane in lane_values]


def _expand_paths(values: Iterable[str]) -> list[Path]:
    paths: list[Path] = []
    for value in values:
        candidate = Path(value)
        paths.extend(sorted(candidate.glob("*.iq")) if candidate.is_dir() else [candidate])
    if not paths:
        raise ValueError("capture selection did not contain any IQ files")
    return list(dict.fromkeys(paths))


def format_lane_quality(result: LaneQuality) -> str:
    clip = "CLIPPED" if result.hard_clipping_detected else "no-rail-pileup"
    if result.sample_width_violation:
        clip = "WIDTH-VIOLATION"
    return (
        f"{result.path} lane={result.lane} {clip} "
        f"rail={100.0 * result.rail_component_fraction:.4f}% "
        f"near={100.0 * result.near_rail_component_fraction:.4f}% "
        f"pileup={result.rail_pileup_ratio:.1f}x "
        f"rails/FFT={result.expected_rail_components_per_2048_fft:.2f} "
        f"rms={result.rms_counts:.1f} kurtosis={result.envelope_kurtosis:.3f} "
        f"papr={result.papr:.2f}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", help="S2 IQ files or directories")
    parser.add_argument(
        "--lanes",
        default="0",
        help="comma-separated lanes to inspect (default: 0; pair capture: 0,1)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        lanes = tuple(int(value) for value in args.lanes.split(",") if value != "")
        results = assess_paths(_expand_paths(args.paths), lanes)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps([result.as_dict() for result in results], indent=2))
    else:
        for result in results:
            print(format_lane_quality(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
