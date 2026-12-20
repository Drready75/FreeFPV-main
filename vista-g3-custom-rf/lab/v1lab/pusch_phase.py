"""Resolve the ambiguous LTE slot phase with a PUSCH-style reference hypothesis.

``lte.slot_timing`` correctly finds the cyclic-prefix lattice but may choose any
of several symbol-aligned maxima.  For the Vista captures, this can put the
same physical reference into a different symbol index and make a repeated
reference look like a changed sequence.

This module tests all seven normal-CP symbol phases. For each phase it runs the
bounded PUSCH-style root search from :mod:`v1lab.pusch_dmrs` and selects the
phase/root pair with the most compact inferred channel. Its default width 1200
is a historical candidate, not a fixed allocation; held-out fits are broad and
unstable around 1068..1092. It is an offline hypothesis test and does not prove
a standard transmitted ZC sequence.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from . import iq, lte, pusch_dmrs
from .probe import notch_dc


@dataclass(frozen=True)
class PhaseResult:
    phase: int
    offset: int
    cfo_hz: float
    component: tuple[int, ...]
    root: pusch_dmrs.RootScore


def candidate_offsets(base_offset: int) -> list[int]:
    """Return the seven symbol-aligned slot origins implied by a CP lattice."""
    return [int((base_offset + start) % lte.SLOT) for start in lte.SYM_START]


def resolve(
    samples: np.ndarray,
    *,
    symbol: int = 3,
    m_sc: int = 1200,
    coherence: float = 0.25,
    window: int = 160,
) -> tuple[PhaseResult, list[PhaseResult]]:
    """Find the strongest joint slot-phase and standard-root hypothesis."""
    base_offset, _ = lte.slot_timing(samples)
    bins = pusch_dmrs.centered_allocation_bins(lte.N, m_sc)
    results: list[PhaseResult] = []
    for phase, offset in enumerate(candidate_offsets(base_offset)):
        cfo_hz = lte.cfo_fractional(samples, offset)
        grid, index = lte.grid(samples, offset, cfo_hz)
        rows = grid[index == symbol][:, bins]
        component, _ = pusch_dmrs.largest_coherent_component(rows, coherence)
        selected = rows[component] if component.size >= 3 else rows
        ranked = pusch_dmrs.search_standard_roots(selected, bins, lte.N, window)
        results.append(PhaseResult(phase, offset, cfo_hz, tuple(int(x) for x in component), ranked[0]))
    return max(results, key=lambda result: result.root.median), results


def _paths(path: str) -> Iterable[Path]:
    candidate = Path(path)
    return sorted(candidate.glob("*.iq")) if candidate.is_dir() else [candidate]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", help="one IQ file or a directory of IQ files")
    parser.add_argument("--fmt", default="s2", choices=iq.FORMATS)
    parser.add_argument("--symbol", type=int, default=3, choices=range(7))
    parser.add_argument("--m-sc", type=int, default=1200, help="historical candidate width; not a final allocation")
    parser.add_argument("--coherence", type=float, default=0.25)
    parser.add_argument("--window", type=int, default=160)
    args = parser.parse_args(argv)
    for path in _paths(args.path):
        samples = notch_dc(iq.load(path, args.fmt), lte.FS)
        best, all_results = resolve(samples, symbol=args.symbol, m_sc=args.m_sc,
                                    coherence=args.coherence, window=args.window)
        roots = best.root.candidate
        scores = ", ".join(f"{item.root.median:.3f}" for item in all_results)
        print(
            f"{path.name}: phase={best.phase} offset={best.offset} "
            f"cfo_fractional={best.cfo_hz:.1f}Hz class={list(best.component)} "
            f"u={roots.u} v={roots.v} q={roots.q} {roots.orientation} "
            f"score={best.root.median:.4f}; phase-scores=[{scores}]"
        )


if __name__ == "__main__":
    main()
