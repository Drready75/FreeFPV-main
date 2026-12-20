"""Held-out cross-capture tests for reference width, offset, and mapping model.

The training captures select allocation width, subcarrier offset, root-family
candidate, and reference model. Held-out captures score that frozen hypothesis.
Only after the frozen score is recorded does the tool fit the held-out set for a
stability diagnostic. Phase-randomized held-out rows provide a matched null.

This is an offline bounded-hypothesis experiment. It does not identify a decoder
or establish that the generated root family is the transmitted standard.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from . import iq, lte, pusch_dmrs, pusch_phase
from .probe import notch_dc


@dataclass(frozen=True)
class CaptureReference:
    """One independently phase-resolved reference class from a capture."""

    path: Path
    rows: np.ndarray
    phase: int
    offset: int
    cfo_hz: float
    component: tuple[int, ...]
    component_coherence: float


@dataclass(frozen=True)
class Hypothesis:
    """Parameters frozen after training."""

    m_sc: int
    subcarrier_offset: int
    root: pusch_dmrs.RootCandidate


@dataclass(frozen=True)
class Evaluation:
    hypothesis: Hypothesis
    train_score: float
    heldout_score: float
    train_per_capture: tuple[float, ...]
    heldout_per_capture: tuple[float, ...]


@dataclass(frozen=True)
class ModelExperiment:
    model: str
    selected: Evaluation
    heldout_refit: Evaluation
    heldout_rank: int
    mapping_count: int


@dataclass(frozen=True)
class NullCalibration:
    observed: float
    median: float
    p95: float
    empirical_p: float


def _component_median(coherence: np.ndarray, component: np.ndarray) -> float:
    """Median off-diagonal coherence inside one graph component."""
    if component.size < 2:
        return 0.0
    block = coherence[np.ix_(component, component)]
    values = block[~np.eye(component.size, dtype=bool)]
    return float(np.median(values)) if values.size else 0.0


def select_reference_phase(
    phase_rows: Sequence[np.ndarray],
    selection_bins: np.ndarray,
    coherence_threshold: float = 0.25,
) -> tuple[int, np.ndarray, np.ndarray, float]:
    """Select a repeated row class without consulting a root candidate.

    The phase with the largest coherence-graph component wins. Median
    within-component coherence breaks ties. The returned rows keep all FFT bins;
    allocation width and offset are still unknown at this stage.
    """
    if len(phase_rows) != len(lte.SYM_START):
        raise ValueError("phase_rows must contain all seven normal-CP phases")
    ranked: list[tuple[int, float, int, np.ndarray]] = []
    for phase, rows in enumerate(phase_rows):
        rows = np.asarray(rows)
        if rows.ndim != 2 or rows.shape[0] == 0:
            raise ValueError("every phase must contain a nonempty row matrix")
        component, coherence = pusch_dmrs.largest_coherent_component(
            rows[:, selection_bins], coherence_threshold
        )
        ranked.append((int(component.size), _component_median(coherence, component), phase, component))
    size, quality, phase, component = max(ranked, key=lambda item: (item[0], item[1], -item[2]))
    rows = np.asarray(phase_rows[phase])
    selected = rows[component] if size >= 3 else rows
    return phase, selected, component, quality


def load_reference_capture(
    path: Path,
    fmt: str,
    *,
    symbol: int = 3,
    coherence_threshold: float = 0.25,
    phase_margin: int = 256,
) -> CaptureReference:
    """Load one capture and resolve its repeated class independently of M/root."""
    samples = notch_dc(iq.load(path, fmt), lte.FS)
    base, _ = lte.slot_timing(samples)
    if not 0 <= phase_margin < lte.N // 2:
        raise ValueError("phase_margin must leave bins on both sides of DC")
    dc = lte.N // 2
    selection_bins = np.concatenate(
        (np.arange(phase_margin, dc), np.arange(dc + 1, lte.N - phase_margin))
    )
    rows_by_phase: list[np.ndarray] = []
    metadata: list[tuple[int, float]] = []
    for offset in pusch_phase.candidate_offsets(base):
        cfo = lte.cfo_fractional(samples, offset)
        grid, index = lte.grid(samples, offset, cfo)
        rows_by_phase.append(grid[index == symbol])
        metadata.append((offset, cfo))
    phase, rows, component, quality = select_reference_phase(
        rows_by_phase, selection_bins, coherence_threshold
    )
    offset, cfo = metadata[phase]
    return CaptureReference(
        path,
        rows,
        phase,
        offset,
        cfo,
        tuple(int(value) for value in component),
        quality,
    )


def _candidate_scores(
    captures: Sequence[CaptureReference],
    bins: np.ndarray,
    sequences: np.ndarray,
    n_fft: int,
    window: int,
) -> np.ndarray:
    """Return median row score for each capture and candidate sequence."""
    per_capture = []
    for capture in captures:
        values = pusch_dmrs.compactness_matrix(
            capture.rows[:, bins], sequences, bins, n_fft, window
        )
        per_capture.append(np.median(values, axis=0))
    return np.asarray(per_capture)


def _evaluation(
    hypothesis: Hypothesis,
    train: np.ndarray,
    heldout: np.ndarray,
    candidate_index: int,
) -> Evaluation:
    train_values = train[:, candidate_index]
    heldout_values = heldout[:, candidate_index]
    return Evaluation(
        hypothesis,
        float(np.median(train_values)),
        float(np.median(heldout_values)),
        tuple(float(value) for value in train_values),
        tuple(float(value) for value in heldout_values),
    )


def run_experiment(
    train_captures: Sequence[CaptureReference],
    heldout_captures: Sequence[CaptureReference],
    m_values: Iterable[int],
    subcarrier_offsets: Iterable[int],
    *,
    models: Iterable[str] = pusch_dmrs.REFERENCE_MODELS,
    n_fft: int = lte.N,
    window: int = 160,
) -> tuple[ModelExperiment, ...]:
    """Fit each model on training captures, then score frozen held-out data."""
    if not train_captures or not heldout_captures:
        raise ValueError("training and held-out capture sets must both be nonempty")
    widths = tuple(int(value) for value in m_values)
    offsets = tuple(int(value) for value in subcarrier_offsets)
    model_names = tuple(models)
    if not widths or not offsets or not model_names:
        raise ValueError("width, offset, and model candidate sets must be nonempty")

    records: dict[str, list[Evaluation]] = {model: [] for model in model_names}
    refits: dict[str, list[Evaluation]] = {model: [] for model in model_names}
    for m_sc in widths:
        for model in model_names:
            labels, sequences = pusch_dmrs.standard_root_candidates(m_sc, (model,))
            for subcarrier_offset in offsets:
                bins = pusch_dmrs.shifted_allocation_bins(n_fft, m_sc, subcarrier_offset)
                train = _candidate_scores(train_captures, bins, sequences, n_fft, window)
                heldout = _candidate_scores(heldout_captures, bins, sequences, n_fft, window)
                train_aggregate = np.median(train, axis=0)
                heldout_aggregate = np.median(heldout, axis=0)

                train_index = int(np.argmax(train_aggregate))
                train_hypothesis = Hypothesis(m_sc, subcarrier_offset, labels[train_index])
                records[model].append(_evaluation(train_hypothesis, train, heldout, train_index))

                heldout_index = int(np.argmax(heldout_aggregate))
                heldout_hypothesis = Hypothesis(m_sc, subcarrier_offset, labels[heldout_index])
                refits[model].append(_evaluation(heldout_hypothesis, train, heldout, heldout_index))

    results = []
    for model in model_names:
        selected = max(records[model], key=lambda item: item.train_score)
        heldout_refit = max(refits[model], key=lambda item: item.heldout_score)
        heldout_rank = 1 + sum(
            item.heldout_score > selected.heldout_score for item in records[model]
        )
        results.append(
            ModelExperiment(model, selected, heldout_refit, heldout_rank, len(records[model]))
        )
    return tuple(results)


def score_hypothesis(
    captures: Sequence[CaptureReference],
    hypothesis: Hypothesis,
    *,
    n_fft: int = lte.N,
    window: int = 160,
) -> tuple[float, tuple[float, ...]]:
    """Score one frozen hypothesis by capture, then aggregate by median."""
    root = hypothesis.root
    sequence = pusch_dmrs.modeled_reference_sequence(
        hypothesis.m_sc, root.u, root.v, root.orientation, root.model
    )[None, :]
    bins = pusch_dmrs.shifted_allocation_bins(
        n_fft, hypothesis.m_sc, hypothesis.subcarrier_offset
    )
    values = _candidate_scores(captures, bins, sequence, n_fft, window)[:, 0]
    return float(np.median(values)), tuple(float(value) for value in values)


def calibrate_null(
    captures: Sequence[CaptureReference],
    hypothesis: Hypothesis,
    *,
    trials: int = 128,
    seed: int = 11,
    n_fft: int = lte.N,
    window: int = 160,
) -> NullCalibration:
    """Calibrate one frozen hypothesis with phase-randomized held-out rows."""
    if trials < 1:
        raise ValueError("trials must be positive")
    observed, _ = score_hypothesis(captures, hypothesis, n_fft=n_fft, window=window)
    rng = np.random.default_rng(seed)
    null_scores = []
    for _ in range(trials):
        randomized = [
            CaptureReference(
                capture.path,
                np.abs(capture.rows)
                * np.exp(1j * rng.uniform(-np.pi, np.pi, capture.rows.shape)),
                capture.phase,
                capture.offset,
                capture.cfo_hz,
                capture.component,
                capture.component_coherence,
            )
            for capture in captures
        ]
        value, _ = score_hypothesis(randomized, hypothesis, n_fft=n_fft, window=window)
        null_scores.append(value)
    null = np.asarray(null_scores)
    empirical_p = (1.0 + float(np.count_nonzero(null >= observed))) / (trials + 1.0)
    return NullCalibration(
        observed,
        float(np.median(null)),
        float(np.quantile(null, 0.95)),
        empirical_p,
    )


def paired_median_interval(
    first: Sequence[float],
    second: Sequence[float],
    *,
    trials: int = 4000,
    seed: int = 23,
) -> tuple[float, float, float]:
    """Bootstrap a paired median score difference over held-out captures."""
    a = np.asarray(first, dtype=np.float64)
    b = np.asarray(second, dtype=np.float64)
    if a.shape != b.shape or a.ndim != 1 or a.size == 0:
        raise ValueError("paired score vectors must be nonempty and equally shaped")
    difference = a - b
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, difference.size, size=(trials, difference.size))
    boot = np.median(difference[indices], axis=1)
    return (
        float(np.median(difference)),
        float(np.quantile(boot, 0.025)),
        float(np.quantile(boot, 0.975)),
    )


def _expand_paths(values: Sequence[str]) -> list[Path]:
    paths: list[Path] = []
    for value in values:
        candidate = Path(value)
        paths.extend(sorted(candidate.glob("*.iq")) if candidate.is_dir() else [candidate])
    unique = list(dict.fromkeys(paths))
    if not unique:
        raise ValueError("capture selection did not contain any IQ files")
    return unique


def _integer_grid(start: int, stop: int, step: int, label: str) -> tuple[int, ...]:
    if step <= 0 or stop < start:
        raise ValueError(f"invalid {label} range")
    values = tuple(range(start, stop + 1, step))
    if values[-1] != stop:
        raise ValueError(f"{label} range must land exactly on its maximum")
    return values


def _root_text(root: pusch_dmrs.RootCandidate) -> str:
    return f"u={root.u} v={root.v} q={root.q} {root.orientation}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--train", nargs="+", required=True, help="training IQ files or directories")
    parser.add_argument("--held-out", nargs="+", required=True, help="held-out IQ files or directories")
    parser.add_argument("--fmt", default="s2", choices=iq.FORMATS)
    parser.add_argument("--m-min", type=int, default=960)
    parser.add_argument("--m-max", type=int, default=1440)
    parser.add_argument("--m-step", type=int, default=12)
    parser.add_argument("--offset-min", type=int, default=-48)
    parser.add_argument("--offset-max", type=int, default=48)
    parser.add_argument("--offset-step", type=int, default=6)
    parser.add_argument("--models", default=",".join(pusch_dmrs.REFERENCE_MODELS))
    parser.add_argument("--symbol", type=int, default=3, choices=range(7))
    parser.add_argument("--coherence", type=float, default=0.25)
    parser.add_argument("--phase-margin", type=int, default=256)
    parser.add_argument("--window", type=int, default=160)
    parser.add_argument("--null-trials", type=int, default=128)
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args(argv)

    widths = _integer_grid(args.m_min, args.m_max, args.m_step, "M")
    if any(value <= 0 or value & 1 for value in widths):
        parser.error("every candidate M must be positive and even")
    offsets = _integer_grid(args.offset_min, args.offset_max, args.offset_step, "offset")
    models = tuple(value.strip() for value in args.models.split(",") if value.strip())
    invalid = set(models) - set(pusch_dmrs.REFERENCE_MODELS)
    if invalid:
        parser.error(f"unknown models: {', '.join(sorted(invalid))}")

    train_paths = _expand_paths(args.train)
    heldout_paths = _expand_paths(args.held_out)
    overlap = set(train_paths) & set(heldout_paths)
    if overlap:
        parser.error("training and held-out capture paths must not overlap")

    def load(paths: Sequence[Path]) -> list[CaptureReference]:
        captures = []
        for path in paths:
            capture = load_reference_capture(
                path,
                args.fmt,
                symbol=args.symbol,
                coherence_threshold=args.coherence,
                phase_margin=args.phase_margin,
            )
            captures.append(capture)
            print(
                f"class {path}: phase={capture.phase} offset={capture.offset} "
                f"rows={capture.rows.shape[0]} coherence={capture.component_coherence:.3f}"
            )
        return captures

    train = load(train_paths)
    heldout = load(heldout_paths)
    print(
        f"search: train={len(train)} held-out={len(heldout)} "
        f"M={widths[0]}..{widths[-1]} step {args.m_step} "
        f"offset={offsets[0]}..{offsets[-1]} step {args.offset_step}"
    )
    results = run_experiment(
        train,
        heldout,
        widths,
        offsets,
        models=models,
        window=args.window,
    )

    for model_index, result in enumerate(results):
        selected = result.selected
        refit = result.heldout_refit
        hypothesis = selected.hypothesis
        calibration = calibrate_null(
            heldout,
            hypothesis,
            trials=args.null_trials,
            seed=args.seed + model_index,
            window=args.window,
        )
        print(f"\nmodel {result.model}:")
        print(
            f"  train-selected M={hypothesis.m_sc} offset={hypothesis.subcarrier_offset:+d} "
            f"{_root_text(hypothesis.root)}"
        )
        print(
            f"  train median={selected.train_score:.4f}; frozen held-out median={selected.heldout_score:.4f}; "
            f"held-out rank={result.heldout_rank}/{result.mapping_count}"
        )
        print(
            "  train per-capture="
            + ",".join(f"{value:.4f}" for value in selected.train_per_capture)
        )
        print(
            "  held-out per-capture="
            + ",".join(f"{value:.4f}" for value in selected.heldout_per_capture)
        )
        width_delta = refit.hypothesis.m_sc - hypothesis.m_sc
        offset_delta = refit.hypothesis.subcarrier_offset - hypothesis.subcarrier_offset
        allocation_stable = abs(width_delta) <= args.m_step and abs(offset_delta) <= args.offset_step
        print(
            f"  held-out refit M={refit.hypothesis.m_sc} "
            f"offset={refit.hypothesis.subcarrier_offset:+d} "
            f"{_root_text(refit.hypothesis.root)} median={refit.heldout_score:.4f}"
        )
        print(
            f"  allocation stability: delta_M={width_delta:+d} "
            f"delta_offset={offset_delta:+d}; within one grid step={allocation_stable}"
        )
        print(
            f"  null median/p95={calibration.median:.4f}/{calibration.p95:.4f}; "
            f"empirical p={calibration.empirical_p:.4f}"
        )

    by_model = {result.model: result for result in results}
    if "frequency" in by_model:
        transformed = [result for result in results if result.model != "frequency"]
        if transformed:
            # Choose between transform directions on training data only.
            competitor = max(transformed, key=lambda item: item.selected.train_score)
            direct = by_model["frequency"].selected
            alternate = competitor.selected
            delta, low, high = paired_median_interval(
                direct.heldout_per_capture,
                alternate.heldout_per_capture,
                seed=args.seed + 100,
            )
            if low > 0:
                verdict = "frequency-domain candidate is better on held-out captures"
            elif high < 0:
                verdict = f"{competitor.model} candidate is better on held-out captures"
            else:
                verdict = "unresolved; paired held-out interval includes zero"
            print("\nmodel comparison:")
            print(
                f"  frequency minus {competitor.model} paired median={delta:.4f} "
                f"bootstrap95=[{low:.4f},{high:.4f}]"
            )
            print(f"  verdict: {verdict}")


if __name__ == "__main__":
    main()
