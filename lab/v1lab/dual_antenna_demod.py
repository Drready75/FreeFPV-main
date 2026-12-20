"""Offline dual-antenna constellation experiment for accepted S2 captures.

The experiment places both interleaved lanes on one shared OFDM timeline,
freezes a bounded reference hypothesis on split rows from a separate center
capture, selects channel models only through excluded-reference prediction, and
scores distinct data rows from the simultaneous pair. Residual-CFO correction,
shared delay support, and time interpolation fail closed to the raw channel
unless their held-out reference control improves.

This module reads regular local ``.iq`` files only. It is a hypothesis test,
not a decoder and not evidence that the generated reference is standard ZC.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from . import capture_quality, dmrs_cross_validate, iq, lte, pusch_dmrs, pusch_phase
from .probe import notch_dc

# A frequency-domain interpretation and one predeclared SC-FDMA-style inverse-DFT
# alternative.  Testing both transform directions would add an unevidenced degree
# of freedom to the multiple-hypothesis search.
TRANSFORMS = ("frequency", "despread-idft")
MODULATION_LEVELS = {
    "QPSK": (-1, 1),
    "16-QAM": (-3, -1, 1, 3),
    "64-QAM": (-7, -5, -3, -1, 1, 3, 5, 7),
}
DEFAULT_CHANNEL_WINDOWS: tuple[int | None, ...] = (
    16,
    32,
    64,
    96,
    128,
    160,
    256,
    384,
    512,
    768,
    None,
)


@dataclass(frozen=True)
class ChannelControl:
    """Held-out prediction error for one channel-estimator choice."""

    window: int | None
    median_nrmse: float
    per_row_nrmse: tuple[float, ...]


@dataclass(frozen=True)
class ResidualCfoEstimate:
    """Bounded cross-reference residual-CFO estimate for two receive lanes."""

    cfo_hz: float
    timing_samples: float
    coherence: float
    lane_disagreement_hz: float
    accepted: bool


@dataclass(frozen=True)
class PairedChannelControl:
    """Excluded-reference error for one paired channel-model candidate."""

    model: str
    window: int | None
    median_nrmse: float
    per_target_nrmse: tuple[float, ...]


@dataclass(frozen=True)
class ReferenceLocation:
    """One reference row on an independently synchronized lane."""

    reference_index: int
    slot: int
    useful_start: int


@dataclass
class LaneGrid:
    """CFO-corrected rows and timing metadata for one S2 lane."""

    capture: dmrs_cross_validate.CaptureReference
    rows: dict[tuple[int, int], np.ndarray]
    row_starts: dict[tuple[int, int], int]
    references: tuple[ReferenceLocation, ...]
    noise_power: float


@dataclass(frozen=True)
class MatchedReference:
    """Nearest simultaneous reference rows from the two lane timelines."""

    lane0: ReferenceLocation
    lane1: ReferenceLocation

    @property
    def sample_delta(self) -> int:
        return self.lane0.useful_start - self.lane1.useful_start


@dataclass(frozen=True)
class DataSymbol:
    """One equalized allocation row, kept separate for blockwise scoring."""

    reference_index: int
    symbol: int
    values: np.ndarray


@dataclass(frozen=True)
class PreparedSymbol:
    """One row after nuisance fitting on, but not scoring on, fit bins."""

    values: np.ndarray
    score_mask: np.ndarray
    timing_samples: float
    fit_r4: float


@dataclass(frozen=True)
class HypothesisScore:
    """Median held-out-bin EVM across independently scored data rows."""

    transform: str
    modulation: str
    evm2: float
    median_timing_samples: float
    timing_boundary_fraction: float
    median_fit_r4: float


@dataclass(frozen=True)
class NullResult:
    """Lower-tail calibration because smaller squared EVM is better."""

    observed: float
    median: float
    p05: float
    empirical_p: float


@dataclass(frozen=True)
class FrozenChannelModel:
    """Channel-estimation choices frozen before any data-row scoring."""

    channel_window: int | None
    shared_channel_window: int | None = None
    interpolate: bool = False
    residual_cfo: bool = False


@dataclass(frozen=True)
class PairedBootstrapResult:
    """Capture-paired interval for first-minus-second frozen-model EVM2."""

    median_difference: float
    low: float
    high: float


@dataclass(frozen=True)
class LlrReadiness:
    """Fail-closed status for labelled-bit LLR use."""

    ready: bool
    reason: str


def _constellation(levels: Sequence[int]) -> np.ndarray:
    axis = np.asarray(levels, dtype=np.float64)
    points = (axis[:, None] + 1j * axis[None, :]).ravel()
    return points / np.sqrt(np.mean(np.abs(points) ** 2))


CONSTELLATIONS = {
    name: _constellation(levels) for name, levels in MODULATION_LEVELS.items()
}


def grouped_fit_mask(size: int) -> np.ndarray:
    """Use two bins, skip two bins, so nuisance fit and score bins differ."""
    if size < 4:
        raise ValueError("at least four bins are required")
    return np.arange(size) % 4 < 2


def chronological_reference_rows(
    capture: dmrs_cross_validate.CaptureReference,
) -> tuple[np.ndarray, np.ndarray]:
    """Undo graph-traversal ordering and return selected rows in time order."""
    component = np.asarray(capture.component, dtype=np.int64)
    if component.size != capture.rows.shape[0]:
        raise ValueError("component metadata must identify every selected row")
    order = np.argsort(component)
    return capture.rows[order], component[order]


def split_center_references(
    capture: dmrs_cross_validate.CaptureReference,
) -> tuple[dmrs_cross_validate.CaptureReference, dmrs_cross_validate.CaptureReference]:
    """Interleave chronological rows into disjoint mapping-fit/control sets."""
    rows, _ = chronological_reference_rows(capture)
    if rows.shape[0] < 6:
        raise ValueError("at least six selected references are required")

    def subset(name: str, selected: np.ndarray) -> dmrs_cross_validate.CaptureReference:
        return dmrs_cross_validate.CaptureReference(
            Path(name),
            selected,
            capture.phase,
            capture.offset,
            capture.cfo_hz,
            tuple(range(selected.shape[0])),
            capture.component_coherence,
        )

    return subset("center-mapping-fit", rows[::2]), subset("center-channel-control", rows[1::2])


def fit_bounded_reference(
    center: dmrs_cross_validate.CaptureReference,
    m_values: Iterable[int],
    offsets: Iterable[int],
    *,
    window: int = 160,
) -> tuple[
    dmrs_cross_validate.ModelExperiment,
    dmrs_cross_validate.CaptureReference,
    dmrs_cross_validate.CaptureReference,
]:
    """Select the frequency-domain candidate on center fit rows only."""
    fit, control = split_center_references(center)
    result = dmrs_cross_validate.run_experiment(
        [fit],
        [control],
        m_values,
        offsets,
        models=("frequency",),
        window=window,
    )[0]
    return result, fit, control


def truncate_channel(
    channel: np.ndarray,
    bins: np.ndarray,
    n_fft: int,
    window: int | None,
) -> np.ndarray:
    """Keep the strongest circular delay window, or return the raw estimate."""
    channel = np.asarray(channel)
    bins = np.asarray(bins)
    if channel.ndim != 1 or channel.size != bins.size:
        raise ValueError("channel and bins must be equally sized vectors")
    if window is None:
        return channel.copy()
    if not 1 <= window < n_fft:
        raise ValueError("channel window must fit inside the FFT")
    full = np.zeros(n_fft, dtype=np.complex128)
    full[bins] = channel
    impulse = np.fft.ifft(np.fft.ifftshift(full))
    power = np.abs(impulse) ** 2
    cumulative = np.concatenate(([0.0], np.cumsum(np.concatenate((power, power)))))
    start = int(np.argmax(cumulative[window:] - cumulative[:-window])) % n_fft
    mask = np.zeros(n_fft, dtype=np.float64)
    mask[(start + np.arange(window)) % n_fft] = 1.0
    return np.fft.fftshift(np.fft.fft(impulse * mask))[bins]


def shared_truncate_channels(
    channels: Sequence[np.ndarray],
    bins: np.ndarray,
    n_fft: int,
    window: int | None,
    *,
    noise_powers: Sequence[float] | None = None,
    lane_delays: Sequence[int] | None = None,
) -> tuple[tuple[np.ndarray, ...], int | None]:
    """Apply one noise-weighted circular delay support to every receive lane.

    ``lane_delays`` aligns fixed receive-chain delays only while selecting and
    applying the common support. The returned channels remain in their original
    per-lane timing coordinates.
    """
    vectors = tuple(np.asarray(channel) for channel in channels)
    bins = np.asarray(bins)
    if not vectors or any(
        channel.ndim != 1 or channel.size != bins.size for channel in vectors
    ):
        raise ValueError("channels and bins must be nonempty aligned vectors")
    if window is None:
        return tuple(channel.copy() for channel in vectors), None
    if not 1 <= window < n_fft:
        raise ValueError("shared channel window must fit inside the FFT")
    if noise_powers is None:
        noise_powers = (1.0,) * len(vectors)
    if lane_delays is None:
        lane_delays = (0,) * len(vectors)
    if len(noise_powers) != len(vectors) or len(lane_delays) != len(vectors):
        raise ValueError("one noise power and delay are required per lane")
    if any(value <= 0 for value in noise_powers):
        raise ValueError("noise powers must be positive")

    aligned_impulses = []
    joint_power = np.zeros(n_fft, dtype=np.float64)
    for channel, noise, delay in zip(vectors, noise_powers, lane_delays):
        full = np.zeros(n_fft, dtype=np.complex128)
        full[bins] = channel
        impulse = np.fft.ifft(np.fft.ifftshift(full))
        aligned = np.roll(impulse, int(delay))
        aligned_impulses.append(aligned)
        joint_power += np.abs(aligned) ** 2 / float(noise)
    doubled = np.concatenate((joint_power, joint_power))
    cumulative = np.concatenate(([0.0], np.cumsum(doubled)))
    start = int(np.argmax(cumulative[window:] - cumulative[:-window])) % n_fft
    mask = np.zeros(n_fft, dtype=np.float64)
    mask[(start + np.arange(window)) % n_fft] = 1.0

    filtered = []
    for aligned, delay in zip(aligned_impulses, lane_delays):
        impulse = np.roll(aligned * mask, -int(delay))
        filtered.append(np.fft.fftshift(np.fft.fft(impulse))[bins])
    return tuple(filtered), start


def _nearest_frequency_branch(
    phase: float,
    delta_samples: int,
    *,
    prior_hz: float,
    max_abs_hz: float,
) -> float:
    """Resolve phase-wrap ambiguity to the bounded branch nearest a prior."""
    if delta_samples <= 0 or max_abs_hz <= 0:
        raise ValueError("delta_samples and max_abs_hz must be positive")
    base = phase * lte.FS / (2.0 * np.pi * delta_samples)
    spacing = lte.FS / delta_samples
    limit = int(np.ceil((max_abs_hz + abs(base)) / spacing)) + 1
    candidates = np.asarray([base + index * spacing for index in range(-limit, limit + 1)])
    candidates = candidates[np.abs(candidates) <= max_abs_hz]
    if not candidates.size:
        return float(base)
    return float(candidates[np.argmin(np.abs(candidates - prior_hz))])


def estimate_residual_cfo(
    previous: Sequence[np.ndarray],
    following: Sequence[np.ndarray],
    bins: np.ndarray,
    delta_samples: int,
    *,
    timing_values: np.ndarray | None = None,
    prior_hz: float = 0.0,
    max_abs_hz: float = 2_000.0,
    min_coherence: float = 0.2,
    max_lane_disagreement_hz: float = 500.0,
) -> ResidualCfoEstimate:
    """Estimate bounded residual CFO between two verified reference anchors.

    Timing slope and complex gain are fitted only on grouped fit bins. Lane
    phases are combined as unit phasors, so a high-gain lane cannot dominate by
    amplitude alone. Low-coherence or lane-inconsistent estimates fail closed.
    """
    left = tuple(np.asarray(value) for value in previous)
    right = tuple(np.asarray(value) for value in following)
    bins = np.asarray(bins)
    if len(left) != len(right) or not left:
        raise ValueError("previous/following must contain the same receive lanes")
    if any(
        a.ndim != 1 or b.ndim != 1 or a.shape != b.shape or a.size != bins.size
        for a, b in zip(left, right)
    ):
        raise ValueError("reference channels and bins must be aligned vectors")
    if not 0 <= min_coherence <= 1:
        raise ValueError("minimum coherence must lie in [0, 1]")
    if max_lane_disagreement_hz < 0:
        raise ValueError("lane disagreement bound must be non-negative")
    timing_values = (
        np.arange(-4.0, 4.01, 0.25)
        if timing_values is None
        else np.asarray(timing_values, dtype=np.float64)
    )
    if timing_values.size == 0:
        raise ValueError("timing grid must not be empty")

    fit = grouped_fit_mask(bins.size)
    relative = bins - int(np.rint(np.mean(bins)))
    lane_gains: list[complex] = []
    lane_coherence: list[float] = []
    lane_timing: list[float] = []
    lane_hz: list[float] = []
    for source, target in zip(left, right):
        best: tuple[float, complex, float, float] | None = None
        for timing in timing_values:
            shifted = source * np.exp(-2j * np.pi * relative * timing / lte.N)
            denominator = np.vdot(shifted[fit], shifted[fit]).real + 1e-18
            gain = np.vdot(shifted[fit], target[fit]) / denominator
            residual = target[fit] - gain * shifted[fit]
            error = float(
                np.vdot(residual, residual).real
                / (np.vdot(target[fit], target[fit]).real + 1e-18)
            )
            coherence = float(
                abs(np.vdot(shifted[fit], target[fit]))
                / np.sqrt(
                    (np.vdot(shifted[fit], shifted[fit]).real + 1e-18)
                    * (np.vdot(target[fit], target[fit]).real + 1e-18)
                )
            )
            candidate = (error, gain, coherence, float(timing))
            if best is None or candidate[0] < best[0]:
                best = candidate
        assert best is not None
        _, gain, coherence, timing = best
        lane_gains.append(gain)
        lane_coherence.append(coherence)
        lane_timing.append(timing)
        lane_hz.append(
            _nearest_frequency_branch(
                float(np.angle(gain)),
                delta_samples,
                prior_hz=prior_hz,
                max_abs_hz=max_abs_hz,
            )
        )

    weights = np.asarray(lane_coherence, dtype=np.float64)
    unit = np.asarray(lane_gains) / (np.abs(lane_gains) + 1e-18)
    combined = np.sum(weights * unit) / (np.sum(weights) + 1e-18)
    combined_hz = _nearest_frequency_branch(
        float(np.angle(combined)),
        delta_samples,
        prior_hz=prior_hz,
        max_abs_hz=max_abs_hz,
    )
    disagreement = float(max(abs(value - combined_hz) for value in lane_hz))
    coherence = float(np.average(lane_coherence, weights=weights + 1e-18))
    accepted = (
        coherence >= min_coherence
        and disagreement <= max_lane_disagreement_hz
        and abs(combined_hz) <= max_abs_hz
    )
    return ResidualCfoEstimate(
        combined_hz if accepted else 0.0,
        float(np.average(lane_timing, weights=weights + 1e-18)),
        coherence,
        disagreement,
        accepted,
    )


def interpolate_channel_pair(
    previous: Sequence[np.ndarray],
    following: Sequence[np.ndarray],
    alpha: float,
    bins: np.ndarray,
    n_fft: int,
) -> tuple[np.ndarray, ...]:
    """Interpolate two-lane channel anchors in the impulse domain."""
    if not 0.0 <= alpha <= 1.0:
        raise ValueError("interpolation alpha must lie in [0, 1]")
    left = tuple(np.asarray(value) for value in previous)
    right = tuple(np.asarray(value) for value in following)
    bins = np.asarray(bins)
    if len(left) != len(right) or not left:
        raise ValueError("channel anchors must contain the same receive lanes")
    output = []
    for first, second in zip(left, right):
        if first.ndim != 1 or first.shape != second.shape or first.size != bins.size:
            raise ValueError("channel anchors and bins must be aligned vectors")
        full0 = np.zeros(n_fft, dtype=np.complex128)
        full1 = np.zeros(n_fft, dtype=np.complex128)
        full0[bins] = first
        full1[bins] = second
        impulse0 = np.fft.ifft(np.fft.ifftshift(full0))
        impulse1 = np.fft.ifft(np.fft.ifftshift(full1))
        impulse = (1.0 - alpha) * impulse0 + alpha * impulse1
        output.append(np.fft.fftshift(np.fft.fft(impulse))[bins])
    return tuple(output)


def _prediction_nrmse(
    prediction: np.ndarray,
    target: np.ndarray,
    bins: np.ndarray,
    timing_values: np.ndarray,
) -> float:
    """Fit gain/slope on grouped fit bins and score the complementary bins."""
    fit = grouped_fit_mask(prediction.size)
    score = ~fit
    relative = bins - int(np.rint(np.mean(bins)))
    best_error = float("inf")
    best_prediction: np.ndarray | None = None
    best_gain = 0j
    for timing in timing_values:
        shifted = prediction * np.exp(-2j * np.pi * relative * timing / lte.N)
        gain = np.vdot(shifted[fit], target[fit]) / (
            np.vdot(shifted[fit], shifted[fit]) + 1e-18
        )
        error = float(
            np.mean(np.abs(target[fit] - gain * shifted[fit]) ** 2)
            / (np.mean(np.abs(target[fit]) ** 2) + 1e-18)
        )
        if error < best_error:
            best_error = error
            best_prediction = shifted
            best_gain = gain
    assert best_prediction is not None
    return float(
        np.mean(np.abs(target[score] - best_gain * best_prediction[score]) ** 2)
        / (np.mean(np.abs(target[score]) ** 2) + 1e-18)
    )


def evaluate_channel_controls(
    fit_rows: np.ndarray,
    control_rows: np.ndarray,
    sequence: np.ndarray,
    bins: np.ndarray,
    *,
    windows: Sequence[int | None] = DEFAULT_CHANNEL_WINDOWS,
    timing_values: np.ndarray | None = None,
) -> tuple[ChannelControl, ...]:
    """Choose denoising by prediction of disjoint center-control rows.

    Chronological interleaving can leave one extra fit row when the selected
    reference count is odd. Channel-control scoring uses only complete
    fit/control pairs; the extra row remains available to mapping selection.
    """
    if fit_rows.ndim != 2 or control_rows.ndim != 2:
        raise ValueError("fit and control rows must be matrices")
    if fit_rows.shape[1] != control_rows.shape[1] or fit_rows.shape[1] != sequence.size:
        raise ValueError("fit/control row widths and sequence must align")
    pair_count = min(fit_rows.shape[0], control_rows.shape[0])
    if pair_count == 0:
        raise ValueError("at least one interleaved fit/control pair is required")
    timing_values = (
        np.arange(-16.0, 16.01, 0.25)
        if timing_values is None
        else np.asarray(timing_values, dtype=np.float64)
    )
    if timing_values.size == 0:
        raise ValueError("timing grid must not be empty")
    fit_channels = fit_rows[:pair_count] / sequence[None, :]
    control_channels = control_rows[:pair_count] / sequence[None, :]
    results = []
    for window in windows:
        errors = tuple(
            _prediction_nrmse(
                truncate_channel(source, bins, lte.N, window),
                target,
                bins,
                timing_values,
            )
            for source, target in zip(fit_channels, control_channels)
        )
        results.append(ChannelControl(window, float(np.median(errors)), errors))
    return tuple(results)


def _off_allocation_noise(rows: dict[tuple[int, int], np.ndarray]) -> float:
    """Estimate complex noise power from two fixed distant guard regions."""
    noise_bins = np.concatenate((np.arange(64, 320), np.arange(1728, 1984)))
    power = np.concatenate([np.abs(row[noise_bins]) ** 2 for row in rows.values()])
    return float(np.median(power) / np.log(2.0))


def _build_lane_grid(
    path: Path,
    samples: np.ndarray,
    capture: dmrs_cross_validate.CaptureReference,
) -> LaneGrid:
    """Build one lane on an already selected shared slot timeline."""
    sample_number = np.arange(samples.size)
    corrected = samples * np.exp(
        -2j * np.pi * capture.cfo_hz * sample_number / lte.FS
    )
    rows: dict[tuple[int, int], np.ndarray] = {}
    row_starts: dict[tuple[int, int], int] = {}
    references: list[ReferenceLocation] = []
    reference_index = 0
    for slot, slot_start in enumerate(
        range(capture.offset - lte.SLOT, samples.size, lte.SLOT)
    ):
        for symbol in range(7):
            useful_start = int(slot_start + lte.SYM_START[symbol] + lte.CP[symbol])
            if useful_start < 0 or useful_start + lte.N > samples.size:
                continue
            key = (slot, symbol)
            rows[key] = np.fft.fftshift(
                np.fft.fft(corrected[useful_start : useful_start + lte.N])
            )
            row_starts[key] = useful_start
            if symbol == 3:
                references.append(
                    ReferenceLocation(reference_index, slot, useful_start)
                )
                reference_index += 1
    return LaneGrid(
        capture,
        rows,
        row_starts,
        tuple(references),
        _off_allocation_noise(rows),
    )


def load_lane_grid(path: Path, fmt: str) -> LaneGrid:
    """Synchronize one lane independently for a baseline diagnostic."""
    capture = dmrs_cross_validate.load_reference_capture(path, fmt)
    samples = notch_dc(iq.load(path, fmt), lte.FS)
    return _build_lane_grid(path, samples, capture)


def _coherent_component_quality(
    rows: np.ndarray,
    selection_bins: np.ndarray,
    threshold: float,
) -> tuple[np.ndarray, float]:
    component, coherence = pusch_dmrs.largest_coherent_component(
        rows[:, selection_bins], threshold
    )
    if component.size < 2:
        return component, 0.0
    block = coherence[np.ix_(component, component)]
    values = block[~np.eye(component.size, dtype=bool)]
    return component, float(np.median(values)) if values.size else 0.0


def load_paired_grids(
    path: Path,
    formats: tuple[str, str] = ("s2", "s2b"),
    *,
    coherence_threshold: float = 0.25,
    phase_margin: int = 256,
) -> tuple[LaneGrid, LaneGrid]:
    """Resolve both interleaved receive lanes on one OFDM sample timeline.

    Timing and slot phase are chosen from both lanes without consulting a root
    or constellation candidate. Each lane retains its own bounded fractional
    CFO correction and coherent reference component.
    """
    if len(formats) != 2:
        raise ValueError("exactly two interleaved lane formats are required")
    if not 0 <= phase_margin < lte.N // 2:
        raise ValueError("phase margin must leave bins on both sides of DC")
    samples = tuple(notch_dc(iq.load(path, fmt), lte.FS) for fmt in formats)
    if samples[0].size != samples[1].size:
        raise ValueError("interleaved lanes must have equal sample counts")
    timing_scores = [lte.slot_timing(values)[1] for values in samples]
    normalized = [score / (np.median(score) + 1e-18) for score in timing_scores]
    base = int(np.argmax(normalized[0] + normalized[1]))
    dc = lte.N // 2
    selection_bins = np.concatenate(
        (np.arange(phase_margin, dc), np.arange(dc + 1, lte.N - phase_margin))
    )

    candidates = []
    for phase, offset in enumerate(pusch_phase.candidate_offsets(base)):
        lane_records = []
        for values in samples:
            cfo = lte.cfo_fractional(values, offset)
            grid, symbol_index = lte.grid(values, offset, cfo)
            rows = grid[symbol_index == 3]
            component, quality = _coherent_component_quality(
                rows, selection_bins, coherence_threshold
            )
            lane_records.append((cfo, rows, component, quality))
        sizes = [record[2].size for record in lane_records]
        qualities = [record[3] for record in lane_records]
        rank = (
            min(sizes),
            sum(sizes),
            min(qualities),
            sum(qualities),
            -phase,
        )
        candidates.append((rank, phase, offset, lane_records))
    _, phase, offset, selected = max(candidates, key=lambda item: item[0])

    output = []
    for cfo, rows, component, quality in selected:
        chosen = rows[component] if component.size >= 3 else rows
        capture = dmrs_cross_validate.CaptureReference(
            path,
            chosen,
            phase,
            offset,
            cfo,
            tuple(int(value) for value in component),
            quality,
        )
        output.append(capture)
    return (
        _build_lane_grid(path, samples[0], output[0]),
        _build_lane_grid(path, samples[1], output[1]),
    )


def match_references(
    lane0: LaneGrid,
    lane1: LaneGrid,
    *,
    tolerance_samples: int = 8,
) -> tuple[MatchedReference, ...]:
    """Match selected reference classes on shared or diagnostic timelines."""
    if tolerance_samples < 0:
        raise ValueError("reference tolerance must be non-negative")
    selected0 = [lane0.references[index] for index in sorted(lane0.capture.component)]
    selected1 = [lane1.references[index] for index in sorted(lane1.capture.component)]

    if lane0.capture.offset == lane1.capture.offset:
        by_index0 = {item.reference_index: item for item in selected0}
        by_index1 = {item.reference_index: item for item in selected1}
        common = sorted(set(by_index0) & set(by_index1))
        matches = tuple(MatchedReference(by_index0[index], by_index1[index]) for index in common)
        if len(matches) < 3:
            raise ValueError("fewer than three shared-timeline references match")
        if any(item.sample_delta for item in matches):
            raise ValueError("shared-timeline references disagree on sample time")
        return matches

    unused = set(range(len(selected1)))
    matches = []
    for first in selected0:
        if not unused:
            break
        second_index = min(
            unused,
            key=lambda index: abs(first.useful_start - selected1[index].useful_start),
        )
        second = selected1[second_index]
        if abs(first.useful_start - second.useful_start) <= tolerance_samples:
            unused.remove(second_index)
            matches.append(MatchedReference(first, second))
    if len(matches) < 3:
        raise ValueError("fewer than three independently aligned references match")
    return tuple(matches)


def _matched_channel_pair(
    lane0: LaneGrid,
    lane1: LaneGrid,
    matched: MatchedReference,
    bins: np.ndarray,
    sequence: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Return raw per-lane channels for one verified shared reference."""
    return (
        lane0.rows[(matched.lane0.slot, 3)][bins] / sequence,
        lane1.rows[(matched.lane1.slot, 3)][bins] / sequence,
    )


def _channel_pair_at_time(
    previous: Sequence[np.ndarray],
    following: Sequence[np.ndarray],
    previous_time: int,
    following_time: int,
    target_time: int,
    bins: np.ndarray,
    *,
    shared_window: int | None,
    noise_powers: Sequence[float],
    residual_cfo: bool,
) -> tuple[np.ndarray, ...]:
    """Predict a channel between two anchors without consulting the target."""
    if not previous_time <= target_time <= following_time or following_time <= previous_time:
        raise ValueError("target time must be bracketed by distinct anchors")
    left, _ = shared_truncate_channels(
        previous,
        bins,
        lte.N,
        shared_window,
        noise_powers=noise_powers,
    )
    right, _ = shared_truncate_channels(
        following,
        bins,
        lte.N,
        shared_window,
        noise_powers=noise_powers,
    )
    estimate = (
        estimate_residual_cfo(
            left,
            right,
            bins,
            following_time - previous_time,
        )
        if residual_cfo
        else ResidualCfoEstimate(0.0, 0.0, 1.0, 0.0, True)
    )
    frequency = estimate.cfo_hz if estimate.accepted else 0.0
    anchor_rotation = np.exp(
        -2j * np.pi * frequency * (following_time - previous_time) / lte.FS
    )
    aligned_right = tuple(channel * anchor_rotation for channel in right)
    alpha = (target_time - previous_time) / (following_time - previous_time)
    predicted = interpolate_channel_pair(left, aligned_right, alpha, bins, lte.N)
    target_rotation = np.exp(
        2j * np.pi * frequency * (target_time - previous_time) / lte.FS
    )
    return tuple(channel * target_rotation for channel in predicted)


def evaluate_paired_channel_controls(
    lane0: LaneGrid,
    lane1: LaneGrid,
    matches: Sequence[MatchedReference],
    hypothesis: dmrs_cross_validate.Hypothesis,
    *,
    shared_windows: Sequence[int | None] = (None, 32, 64, 128, 256),
    timing_values: np.ndarray | None = None,
) -> tuple[PairedChannelControl, ...]:
    """Score channel models on references excluded from their prediction.

    Every interior target reference is predicted only from its bracketing
    neighbors. The target contributes solely to complementary-bin NRMSE.
    """
    if len(matches) < 3:
        raise ValueError("three matched references are required for interpolation controls")
    bins = pusch_dmrs.shifted_allocation_bins(
        lte.N, hypothesis.m_sc, hypothesis.subcarrier_offset
    )
    root = hypothesis.root
    sequence = pusch_dmrs.modeled_reference_sequence(
        hypothesis.m_sc, root.u, root.v, root.orientation, root.model
    )
    anchors = [
        _matched_channel_pair(lane0, lane1, item, bins, sequence) for item in matches
    ]
    times = [item.lane0.useful_start for item in matches]
    timing_values = (
        np.arange(-16.0, 16.01, 0.25)
        if timing_values is None
        else np.asarray(timing_values, dtype=np.float64)
    )
    noise = (lane0.noise_power, lane1.noise_power)
    results: list[PairedChannelControl] = []

    nearest_errors = []
    for index in range(1, len(matches) - 1):
        source_index = (
            index - 1
            if times[index] - times[index - 1] <= times[index + 1] - times[index]
            else index + 1
        )
        errors = [
            _prediction_nrmse(
                anchors[source_index][lane],
                anchors[index][lane],
                bins,
                timing_values,
            )
            for lane in range(2)
        ]
        nearest_errors.append(float(np.mean(errors)))
    results.append(
        PairedChannelControl(
            "raw-nearest",
            None,
            float(np.median(nearest_errors)),
            tuple(nearest_errors),
        )
    )

    for residual in (False, True):
        for window in shared_windows:
            errors = []
            for index in range(1, len(matches) - 1):
                predicted = _channel_pair_at_time(
                    anchors[index - 1],
                    anchors[index + 1],
                    times[index - 1],
                    times[index + 1],
                    times[index],
                    bins,
                    shared_window=window,
                    noise_powers=noise,
                    residual_cfo=residual,
                )
                lane_errors = [
                    _prediction_nrmse(
                        predicted[lane],
                        anchors[index][lane],
                        bins,
                        timing_values,
                    )
                    for lane in range(2)
                ]
                errors.append(float(np.mean(lane_errors)))
            results.append(
                PairedChannelControl(
                    "interpolate-cfo" if residual else "interpolate",
                    window,
                    float(np.median(errors)),
                    tuple(errors),
                )
            )
    return tuple(results)


def mrc_combine(
    received0: np.ndarray,
    received1: np.ndarray,
    channel0: np.ndarray,
    channel1: np.ndarray,
    noise0: float,
    noise1: float,
) -> np.ndarray:
    """Combine two equal-time rows with noise-weighted maximum-ratio weights."""
    arrays = tuple(np.asarray(value) for value in (received0, received1, channel0, channel1))
    if any(value.ndim != 1 or value.shape != arrays[0].shape for value in arrays):
        raise ValueError("received rows and channels must be equally sized vectors")
    if noise0 <= 0 or noise1 <= 0:
        raise ValueError("noise powers must be positive")
    denominator = np.abs(channel0) ** 2 / noise0 + np.abs(channel1) ** 2 / noise1
    return (
        np.conj(channel0) * received0 / noise0
        + np.conj(channel1) * received1 / noise1
    ) / (denominator + 1e-18)


def mrc_data_symbols(
    lane0: LaneGrid,
    lane1: LaneGrid,
    matches: Sequence[MatchedReference],
    hypothesis: dmrs_cross_validate.Hypothesis,
    *,
    channel_window: int | None,
    shared_channel_window: int | None = None,
    interpolate: bool = False,
    residual_cfo: bool = False,
) -> dict[str, tuple[DataSymbol, ...]]:
    """Estimate per-lane channels and combine equal-time rows by MRC."""
    bins = pusch_dmrs.shifted_allocation_bins(
        lte.N, hypothesis.m_sc, hypothesis.subcarrier_offset
    )
    root = hypothesis.root
    sequence = pusch_dmrs.modeled_reference_sequence(
        hypothesis.m_sc, root.u, root.v, root.orientation, root.model
    )
    raw_anchors = [
        _matched_channel_pair(lane0, lane1, matched, bins, sequence)
        for matched in matches
    ]
    anchor_times = [matched.lane0.useful_start for matched in matches]
    if shared_channel_window is not None:
        anchors = [
            shared_truncate_channels(
                pair,
                bins,
                lte.N,
                shared_channel_window,
                noise_powers=(lane0.noise_power, lane1.noise_power),
            )[0]
            for pair in raw_anchors
        ]
    else:
        anchors = [
            (
                truncate_channel(pair[0], bins, lte.N, channel_window),
                truncate_channel(pair[1], bins, lte.N, channel_window),
            )
            for pair in raw_anchors
        ]

    streams: dict[str, list[DataSymbol]] = {"lane0": [], "lane1": [], "mrc": []}
    for match_index, matched in enumerate(matches):
        slot0 = matched.lane0.slot
        slot1 = matched.lane1.slot
        for symbol in range(7):
            if symbol == 3:
                continue
            key0 = (slot0, symbol)
            key1 = (slot1, symbol)
            if key0 not in lane0.rows or key1 not in lane1.rows:
                continue
            channel0, channel1 = anchors[match_index]
            if interpolate:
                target_time = lane0.row_starts[key0]
                if target_time < anchor_times[match_index] and match_index > 0:
                    channel0, channel1 = _channel_pair_at_time(
                        raw_anchors[match_index - 1],
                        raw_anchors[match_index],
                        anchor_times[match_index - 1],
                        anchor_times[match_index],
                        target_time,
                        bins,
                        shared_window=shared_channel_window,
                        noise_powers=(lane0.noise_power, lane1.noise_power),
                        residual_cfo=residual_cfo,
                    )
                elif (
                    target_time > anchor_times[match_index]
                    and match_index + 1 < len(matches)
                ):
                    channel0, channel1 = _channel_pair_at_time(
                        raw_anchors[match_index],
                        raw_anchors[match_index + 1],
                        anchor_times[match_index],
                        anchor_times[match_index + 1],
                        target_time,
                        bins,
                        shared_window=shared_channel_window,
                        noise_powers=(lane0.noise_power, lane1.noise_power),
                        residual_cfo=residual_cfo,
                    )
            received0 = lane0.rows[key0][bins]
            received1 = lane1.rows[key1][bins]
            equalized0 = received0 * np.conj(channel0) / (
                np.abs(channel0) ** 2 + 1e-18
            )
            equalized1 = received1 * np.conj(channel1) / (
                np.abs(channel1) ** 2 + 1e-18
            )
            combined = mrc_combine(
                received0,
                received1,
                channel0,
                channel1,
                lane0.noise_power,
                lane1.noise_power,
            )
            label = matched.lane0.reference_index
            streams["lane0"].append(DataSymbol(label, symbol, equalized0))
            streams["lane1"].append(DataSymbol(label, symbol, equalized1))
            streams["mrc"].append(DataSymbol(label, symbol, combined))
    return {name: tuple(rows) for name, rows in streams.items()}


def paired_randomized_grids(
    lane0: LaneGrid,
    lane1: LaneGrid,
    rng: np.random.Generator,
    kind: str,
) -> tuple[LaneGrid, LaneGrid]:
    """Randomize simultaneous data rows before MRC with one paired operation.

    Phase nulls multiply both receive lanes by the same independent unit phasor
    in every bin. Polar nulls first apply one shared bin permutation to both
    lanes, then apply the shared phasor. Thus each lane keeps its magnitudes
    (per bin for phase, as a multiset for polar), and the RX0/ANT2 relative phase
    of every pair is retained. Reference rows stay unchanged so every trial
    reruns the same frozen channel estimator rather than fitting a null-specific
    channel model.
    """
    if kind not in ("phase", "polar"):
        raise ValueError("null kind must be 'phase' or 'polar'")
    rows0 = {key: np.asarray(value).copy() for key, value in lane0.rows.items()}
    rows1 = {key: np.asarray(value).copy() for key, value in lane1.rows.items()}
    for key in sorted(set(rows0) & set(rows1)):
        if key[1] == 3:
            continue
        first = rows0[key]
        second = rows1[key]
        if first.ndim != 1 or first.shape != second.shape:
            raise ValueError("paired data rows must be equally sized vectors")
        if kind == "polar":
            permutation = rng.permutation(first.size)
            first = first[permutation]
            second = second[permutation]
        rotation = np.exp(1j * rng.uniform(-np.pi, np.pi, first.size))
        rows0[key] = first * rotation
        rows1[key] = second * rotation

    def replaced(grid: LaneGrid, rows: dict[tuple[int, int], np.ndarray]) -> LaneGrid:
        return LaneGrid(
            grid.capture,
            rows,
            dict(grid.row_starts),
            grid.references,
            grid.noise_power,
        )

    return replaced(lane0, rows0), replaced(lane1, rows1)


def run_frozen_mrc_pipeline(
    lane0: LaneGrid,
    lane1: LaneGrid,
    matches: Sequence[MatchedReference],
    hypothesis: dmrs_cross_validate.Hypothesis,
    channel_model: FrozenChannelModel,
    timing_values: np.ndarray,
) -> tuple[tuple[DataSymbol, ...], tuple[HypothesisScore, ...]]:
    """Rerun a frozen channel/MRC pipeline and all fixed nuisance models."""
    if channel_model.residual_cfo and not channel_model.interpolate:
        raise ValueError("residual CFO requires interpolation")
    streams = mrc_data_symbols(
        lane0,
        lane1,
        matches,
        hypothesis,
        channel_window=channel_model.channel_window,
        shared_channel_window=channel_model.shared_channel_window,
        interpolate=channel_model.interpolate,
        residual_cfo=channel_model.residual_cfo,
    )
    bins = pusch_dmrs.shifted_allocation_bins(
        lte.N, hypothesis.m_sc, hypothesis.subcarrier_offset
    )
    rows = streams["mrc"]
    return rows, score_hypotheses(rows, bins, timing_values)


def _nuisance_candidates(
    values: np.ndarray,
    bins: np.ndarray,
    transform: str,
    timing_values: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply every bounded timing correction and optional despreading transform."""
    if transform not in TRANSFORMS:
        raise ValueError(f"transform must be one of {TRANSFORMS}")
    values = np.asarray(values)
    bins = np.asarray(bins)
    if values.ndim != 1 or values.size != bins.size:
        raise ValueError("values and bins must be equally sized vectors")
    if timing_values.size == 0:
        raise ValueError("timing grid must not be empty")
    fit = grouped_fit_mask(values.size)
    relative = bins - int(np.rint(np.mean(bins)))
    candidates = values[None, :] * np.exp(
        -2j * np.pi * timing_values[:, None] * relative[None, :] / lte.N
    )
    if transform == "despread-idft":
        candidates = np.fft.ifft(candidates, axis=1, norm="ortho")
    return candidates, fit


def _fit_constellation(
    candidates: np.ndarray,
    fit: np.ndarray,
    constellation: np.ndarray,
    timing_values: np.ndarray,
) -> PreparedSymbol:
    """Select timing and complex scale by fit-bin decision-directed EVM."""
    unit = candidates[:, fit] / (np.abs(candidates[:, fit]) + 1e-18)
    fourth = np.mean(unit**4, axis=1)
    errors = []
    gains = []
    for index, candidate in enumerate(candidates):
        fit_values = candidate[fit]
        phase = np.angle(-fourth[index]) / 4.0
        gain = (
            np.sqrt(np.mean(np.abs(fit_values) ** 2)) * np.exp(1j * phase)
            + 1e-18
        )
        for _ in range(3):
            normalized = fit_values / gain
            distance = np.abs(normalized[:, None] - constellation[None, :]) ** 2
            decisions = constellation[np.argmin(distance, axis=1)]
            gain = np.vdot(decisions, fit_values) / (
                np.vdot(decisions, decisions) + 1e-18
            )
        normalized = fit_values / (gain + 1e-18)
        distance = np.abs(normalized[:, None] - constellation[None, :]) ** 2
        errors.append(float(np.mean(np.min(distance, axis=1))))
        gains.append(gain)
    selected = int(np.argmin(errors))
    return PreparedSymbol(
        candidates[selected] / (gains[selected] + 1e-18),
        ~fit,
        float(timing_values[selected]),
        float(np.abs(fourth[selected])),
    )


def prepare_symbol(
    values: np.ndarray,
    bins: np.ndarray,
    transform: str,
    timing_values: np.ndarray,
    modulation: str,
) -> PreparedSymbol:
    """Fit one candidate's timing/complex scale without using score bins."""
    if modulation not in CONSTELLATIONS:
        raise ValueError(f"unknown modulation {modulation}")
    timing_values = np.asarray(timing_values, dtype=np.float64)
    candidates, fit = _nuisance_candidates(values, bins, transform, timing_values)
    return _fit_constellation(
        candidates, fit, CONSTELLATIONS[modulation], timing_values
    )


def _evm2(prepared: PreparedSymbol, constellation: np.ndarray) -> float:
    distance = np.abs(
        prepared.values[prepared.score_mask, None] - constellation[None, :]
    ) ** 2
    return float(np.mean(np.min(distance, axis=1)))


def score_hypotheses(
    rows: Sequence[DataSymbol],
    bins: np.ndarray,
    timing_values: np.ndarray,
) -> tuple[HypothesisScore, ...]:
    """Score each direct/despread square-QAM hypothesis on held-out bins."""
    if not rows:
        raise ValueError("at least one data row is required")
    timing_values = np.asarray(timing_values, dtype=np.float64)
    records: dict[tuple[str, str], list[float]] = {
        (transform, modulation): []
        for transform in TRANSFORMS
        for modulation in CONSTELLATIONS
    }
    diagnostics: dict[tuple[str, str], list[tuple[float, float]]] = {
        key: [] for key in records
    }
    for row in rows:
        for transform in TRANSFORMS:
            candidates, fit = _nuisance_candidates(
                row.values, bins, transform, timing_values
            )
            for modulation, constellation in CONSTELLATIONS.items():
                prepared = _fit_constellation(
                    candidates, fit, constellation, timing_values
                )
                key = (transform, modulation)
                diagnostics[key].append(
                    (prepared.timing_samples, prepared.fit_r4)
                )
                records[key].append(_evm2(prepared, constellation))
    limit = float(np.max(np.abs(timing_values)))
    results = []
    for transform in TRANSFORMS:
        for modulation in CONSTELLATIONS:
            key = (transform, modulation)
            timing = np.asarray([item[0] for item in diagnostics[key]])
            r4 = np.asarray([item[1] for item in diagnostics[key]])
            at_boundary = (
                np.isclose(np.abs(timing), limit)
                if limit
                else np.zeros_like(timing, dtype=bool)
            )
            results.append(
                HypothesisScore(
                    transform,
                    modulation,
                    float(np.median(records[key])),
                    float(np.median(timing)),
                    float(np.mean(at_boundary)),
                    float(np.median(r4)),
                )
            )
    return tuple(results)


def score_frozen_model(
    rows: Sequence[DataSymbol],
    bins: np.ndarray,
    timing_values: np.ndarray,
    transform: str,
    modulation: str,
) -> HypothesisScore:
    """Score one fixed transform/modulation without evaluating alternatives."""
    if not rows:
        raise ValueError("at least one data row is required")
    if transform not in TRANSFORMS:
        raise ValueError(f"transform must be one of {TRANSFORMS}")
    if modulation not in CONSTELLATIONS:
        raise ValueError(f"unknown modulation {modulation}")
    timing_values = np.asarray(timing_values, dtype=np.float64)
    constellation = CONSTELLATIONS[modulation]
    evm = []
    diagnostics = []
    for row in rows:
        candidates, fit = _nuisance_candidates(
            row.values, bins, transform, timing_values
        )
        prepared = _fit_constellation(
            candidates, fit, constellation, timing_values
        )
        evm.append(_evm2(prepared, constellation))
        diagnostics.append((prepared.timing_samples, prepared.fit_r4))
    timing = np.asarray([item[0] for item in diagnostics])
    r4 = np.asarray([item[1] for item in diagnostics])
    limit = float(np.max(np.abs(timing_values)))
    at_boundary = (
        np.isclose(np.abs(timing), limit)
        if limit
        else np.zeros_like(timing, dtype=bool)
    )
    return HypothesisScore(
        transform,
        modulation,
        float(np.median(evm)),
        float(np.median(timing)),
        float(np.mean(at_boundary)),
        float(np.median(r4)),
    )


def frozen_model_capture_scores(
    captures: Sequence[Sequence[DataSymbol]],
    bins: np.ndarray,
    timing_values: np.ndarray,
    transform: str,
    modulation: str,
) -> tuple[float, ...]:
    """Score one preselected nuisance model separately for every capture.

    The same transform and modulation are used for every capture. This function
    deliberately has no per-capture model-selection path.
    """
    if transform not in TRANSFORMS:
        raise ValueError(f"transform must be one of {TRANSFORMS}")
    if modulation not in CONSTELLATIONS:
        raise ValueError(f"unknown modulation {modulation}")
    if not captures:
        raise ValueError("at least one capture is required")
    return tuple(
        score_frozen_model(
            rows, bins, timing_values, transform, modulation
        ).evm2
        for rows in captures
    )


def paired_capture_bootstrap(
    first: Sequence[float],
    second: Sequence[float],
    *,
    trials: int = 4_000,
    seed: int = 23,
) -> PairedBootstrapResult:
    """Bootstrap a median frozen-model difference with shared capture indices."""
    a = np.asarray(first, dtype=np.float64)
    b = np.asarray(second, dtype=np.float64)
    if a.ndim != 1 or a.shape != b.shape or a.size == 0:
        raise ValueError("paired capture scores must be nonempty and equally shaped")
    if trials < 1:
        raise ValueError("bootstrap trial count must be positive")
    difference = a - b
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, difference.size, size=(trials, difference.size))
    boot = np.median(difference[indices], axis=1)
    return PairedBootstrapResult(
        float(np.median(difference)),
        float(np.quantile(boot, 0.025)),
        float(np.quantile(boot, 0.975)),
    )


def assess_llr_readiness() -> LlrReadiness:
    """Fail closed because this experiment has no labelled-bit calibration."""
    return LlrReadiness(
        False,
        "bit order, scrambling, labelled bits, and LLR calibration are unverified",
    )


def calibrate_paired_nulls(
    lane0: LaneGrid,
    lane1: LaneGrid,
    matches: Sequence[MatchedReference],
    hypothesis: dmrs_cross_validate.Hypothesis,
    channel_model: FrozenChannelModel,
    timing_values: np.ndarray,
    *,
    trials: int,
    seed: int,
    kinds: Sequence[str] = ("phase", "polar"),
) -> tuple[
    dict[tuple[str, str], HypothesisScore],
    dict[str, dict[tuple[str, str], NullResult]],
]:
    """Calibrate paired pre-MRC nulls through the full frozen pipeline."""
    if trials < 1:
        raise ValueError("null trial count must be positive")
    _, observed_scores = run_frozen_mrc_pipeline(
        lane0, lane1, matches, hypothesis, channel_model, timing_values
    )
    observed = {(item.transform, item.modulation): item for item in observed_scores}
    output: dict[str, dict[tuple[str, str], NullResult]] = {}
    for kind_index, kind in enumerate(kinds):
        rng = np.random.default_rng(seed + 10_000 * kind_index)
        null_values = {key: [] for key in observed}
        for _ in range(trials):
            randomized0, randomized1 = paired_randomized_grids(
                lane0, lane1, rng, kind
            )
            _, trial_scores = run_frozen_mrc_pipeline(
                randomized0,
                randomized1,
                matches,
                hypothesis,
                channel_model,
                timing_values,
            )
            for item in trial_scores:
                null_values[(item.transform, item.modulation)].append(item.evm2)
        calibrated = {}
        for key, item in observed.items():
            values = np.asarray(null_values[key])
            calibrated[key] = NullResult(
                item.evm2,
                float(np.median(values)),
                float(np.quantile(values, 0.05)),
                (1.0 + float(np.count_nonzero(values <= item.evm2)))
                / (trials + 1.0),
            )
        output[kind] = calibrated
    return observed, output


def _integer_grid(start: int, stop: int, step: int, label: str) -> tuple[int, ...]:
    if step <= 0 or stop < start:
        raise ValueError(f"invalid {label} range")
    values = tuple(range(start, stop + 1, step))
    if values[-1] != stop:
        raise ValueError(f"{label} range must land on its maximum")
    return values


def _window_text(window: int | None) -> str:
    return "raw" if window is None else str(window)


def _root_text(root: pusch_dmrs.RootCandidate) -> str:
    return f"u={root.u} v={root.v} q={root.q} {root.orientation} {root.model}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--center", type=Path, required=True, help="single-lane center control")
    parser.add_argument("--pair", type=Path, required=True, help="simultaneous two-lane S2 capture")
    parser.add_argument("--m-min", type=int, default=1068)
    parser.add_argument("--m-max", type=int, default=1092)
    parser.add_argument("--m-step", type=int, default=2)
    parser.add_argument("--offset-min", type=int, default=-8)
    parser.add_argument("--offset-max", type=int, default=8)
    parser.add_argument("--offset-step", type=int, default=1)
    parser.add_argument("--timing-limit", type=float, default=8.0)
    parser.add_argument("--timing-step", type=float, default=0.5)
    parser.add_argument("--null-trials", type=int, default=256)
    parser.add_argument("--seed", type=int, default=73)
    parser.add_argument(
        "--independent-lane-timing",
        action="store_true",
        help="retain the historical per-lane synchronization as a diagnostic",
    )
    args = parser.parse_args(argv)
    widths = _integer_grid(args.m_min, args.m_max, args.m_step, "M")
    if any(value <= 0 or value & 1 for value in widths):
        parser.error("every M candidate must be positive and even")
    offsets = _integer_grid(
        args.offset_min, args.offset_max, args.offset_step, "offset"
    )
    if args.timing_limit < 0 or args.timing_step <= 0:
        parser.error("timing limit/step must be non-negative/positive")
    timing_values = np.arange(
        -args.timing_limit,
        args.timing_limit + args.timing_step / 2.0,
        args.timing_step,
    )

    quality = (
        capture_quality.assess_s2_lane(args.center, 0),
        capture_quality.assess_s2_lane(args.pair, 0),
        capture_quality.assess_s2_lane(args.pair, 1),
    )
    clipping_limited = any(item.hard_clipping_detected for item in quality)
    print("capture quality:")
    for item in quality:
        print("  " + capture_quality.format_lane_quality(item))

    center = dmrs_cross_validate.load_reference_capture(args.center, "s2")
    experiment, fit, control = fit_bounded_reference(center, widths, offsets)
    selected = experiment.selected
    hypothesis = selected.hypothesis
    center_rows, center_ids = chronological_reference_rows(center)
    print(
        f"center: phase={center.phase} offset={center.offset} cfo={center.cfo_hz:.1f}Hz "
        f"references={center_ids.tolist()} fit={center_ids[::2].tolist()} "
        f"control={center_ids[1::2].tolist()}"
    )
    print(
        f"mapping search: M={widths[0]}..{widths[-1]} step={args.m_step} "
        f"offset={offsets[0]:+d}..{offsets[-1]:+d} step={args.offset_step}"
    )
    print(
        f"fit-selected: M={hypothesis.m_sc} offset={hypothesis.subcarrier_offset:+d} "
        f"{_root_text(hypothesis.root)} fit={selected.train_score:.6f} "
        f"control={selected.heldout_score:.6f} rank={experiment.heldout_rank}/{experiment.mapping_count}"
    )
    refit = experiment.heldout_refit
    print(
        f"control-refit diagnostic: M={refit.hypothesis.m_sc} "
        f"offset={refit.hypothesis.subcarrier_offset:+d} "
        f"{_root_text(refit.hypothesis.root)} score={refit.heldout_score:.6f}"
    )

    bins = pusch_dmrs.shifted_allocation_bins(
        lte.N, hypothesis.m_sc, hypothesis.subcarrier_offset
    )
    root = hypothesis.root
    sequence = pusch_dmrs.modeled_reference_sequence(
        hypothesis.m_sc, root.u, root.v, root.orientation, root.model
    )
    controls = evaluate_channel_controls(
        fit.rows[:, bins], control.rows[:, bins], sequence, bins
    )
    best_control = min(controls, key=lambda item: item.median_nrmse)
    print("channel controls (held-out center-row NRMSE):")
    for item in controls:
        print(
            f"  window={_window_text(item.window):>3s} median={item.median_nrmse:.6f} "
            + "rows="
            + ",".join(f"{value:.4f}" for value in item.per_row_nrmse)
        )
    print(f"channel estimator frozen for pair: window={_window_text(best_control.window)}")

    if args.independent_lane_timing:
        lane0 = load_lane_grid(args.pair, "s2")
        lane1 = load_lane_grid(args.pair, "s2b")
        timing_mode = "independent-diagnostic"
    else:
        lane0, lane1 = load_paired_grids(args.pair)
        timing_mode = "shared"
    matches = match_references(lane0, lane1)
    print(f"lane timing mode: {timing_mode}")
    print(
        f"lane0: phase={lane0.capture.phase} offset={lane0.capture.offset} "
        f"cfo={lane0.capture.cfo_hz:.1f}Hz noise={lane0.noise_power:.6g}"
    )
    print(
        f"lane1: phase={lane1.capture.phase} offset={lane1.capture.offset} "
        f"cfo={lane1.capture.cfo_hz:.1f}Hz noise={lane1.noise_power:.6g}"
    )
    print(
        "matched references: "
        + ",".join(
            f"{item.lane0.reference_index}/{item.lane1.reference_index}"
            f"(delta={item.sample_delta:+d})"
            for item in matches
        )
    )
    lane0_reference = dmrs_cross_validate.CaptureReference(
        args.pair,
        np.asarray([lane0.rows[(item.lane0.slot, 3)] for item in matches]),
        lane0.capture.phase,
        lane0.capture.offset,
        lane0.capture.cfo_hz,
        tuple(range(len(matches))),
        lane0.capture.component_coherence,
    )
    lane1_reference = dmrs_cross_validate.CaptureReference(
        args.pair,
        np.asarray([lane1.rows[(item.lane1.slot, 3)] for item in matches]),
        lane1.capture.phase,
        lane1.capture.offset,
        lane1.capture.cfo_hz,
        tuple(range(len(matches))),
        lane1.capture.component_coherence,
    )
    for name, capture in (("lane0", lane0_reference), ("lane1", lane1_reference)):
        score, _ = dmrs_cross_validate.score_hypothesis([capture], hypothesis)
        print(f"frozen reference score {name}: {score:.6f}")

    pair_diagnostic = dmrs_cross_validate.run_experiment(
        [fit],
        [lane0_reference, lane1_reference],
        widths,
        offsets,
        models=("frequency",),
    )[0]
    pair_refit = pair_diagnostic.heldout_refit
    print(
        f"pair refit diagnostic: M={pair_refit.hypothesis.m_sc} "
        f"offset={pair_refit.hypothesis.subcarrier_offset:+d} "
        f"{_root_text(pair_refit.hypothesis.root)} score={pair_refit.heldout_score:.6f}; "
        f"frozen rank={pair_diagnostic.heldout_rank}/{pair_diagnostic.mapping_count}"
    )
    reference_null = dmrs_cross_validate.calibrate_null(
        [lane0_reference, lane1_reference],
        hypothesis,
        trials=args.null_trials,
        seed=args.seed + 50_000,
    )
    print(
        f"frozen pair reference null median/p95/p={reference_null.median:.6f}/"
        f"{reference_null.p95:.6f}/{reference_null.empirical_p:.4f}"
    )

    pair_controls = evaluate_paired_channel_controls(
        lane0,
        lane1,
        matches,
        hypothesis,
    )
    raw_pair_control = pair_controls[0]
    best_pair_control = min(pair_controls, key=lambda item: item.median_nrmse)
    print("paired channel controls (excluded-reference NRMSE):")
    for item in pair_controls:
        print(
            f"  model={item.model:15s} window={_window_text(item.window):>3s} "
            f"median={item.median_nrmse:.6f} targets="
            + ",".join(f"{value:.4f}" for value in item.per_target_nrmse)
        )
    use_interpolation = (
        best_pair_control.model != "raw-nearest"
        and best_pair_control.median_nrmse < raw_pair_control.median_nrmse
    )
    selected_shared_window = best_pair_control.window if use_interpolation else None
    selected_residual_cfo = use_interpolation and best_pair_control.model == "interpolate-cfo"
    print(
        "paired channel model frozen for data: "
        + (
            f"{best_pair_control.model} window={_window_text(selected_shared_window)}"
            if use_interpolation
            else "raw current-reference channel"
        )
    )

    channel_model = FrozenChannelModel(
        channel_window=best_control.window,
        shared_channel_window=selected_shared_window,
        interpolate=use_interpolation,
        residual_cfo=selected_residual_cfo,
    )
    streams = mrc_data_symbols(
        lane0,
        lane1,
        matches,
        hypothesis,
        channel_window=channel_model.channel_window,
        shared_channel_window=channel_model.shared_channel_window,
        interpolate=channel_model.interpolate,
        residual_cfo=channel_model.residual_cfo,
    )
    print(
        f"data rows: {len(streams['mrc'])}; symbol counts="
        + ",".join(
            f"{symbol}:{sum(row.symbol == symbol for row in streams['mrc'])}"
            for symbol in range(7)
            if symbol != 3
        )
    )
    for stream in ("lane0", "lane1", "mrc"):
        print(f"observed {stream}:")
        for item in score_hypotheses(streams[stream], bins, timing_values):
            print(
                f"  {item.transform:14s} {item.modulation:6s} EVM2={item.evm2:.6f} "
                f"tau50={item.median_timing_samples:+.2f} "
                f"tau_boundary={item.timing_boundary_fraction:.3f} "
                f"fit_R4={item.median_fit_r4:.4f}"
            )

    observed, nulls = calibrate_paired_nulls(
        lane0,
        lane1,
        matches,
        hypothesis,
        channel_model,
        timing_values,
        trials=args.null_trials,
        seed=args.seed,
    )
    print(f"MRC paired pre-combining nulls: trials={args.null_trials} seed={args.seed}")
    separated = []
    for key, item in observed.items():
        phase = nulls["phase"][key]
        polar = nulls["polar"][key]
        print(
            f"  {item.transform:14s} {item.modulation:6s} obs={item.evm2:.6f}; "
            f"phase median/p05/p={phase.median:.6f}/{phase.p05:.6f}/{phase.empirical_p:.4f}; "
            f"polar median/p05/p={polar.median:.6f}/{polar.p05:.6f}/{polar.empirical_p:.4f}"
        )
        if (
            item.evm2 < phase.p05
            and item.evm2 < polar.p05
            and phase.empirical_p <= 0.05 / len(observed)
            and polar.empirical_p <= 0.05 / len(observed)
        ):
            separated.append(key)
    if separated:
        print(
            "verdict: objective constellation separation exists for "
            + ", ".join(f"{a}/{b}" for a, b in separated)
            + "; bit order, scrambling, and labelled-bit LLR calibration remain untested"
        )
    else:
        if clipping_limited:
            print(
                "verdict: no tested constellation separates from both matched nulls, "
                "but hard-clipped IQ makes this a capture-limited negative result; "
                "it does not exclude the tested waveform or modulation families"
            )
        else:
            print(
                "verdict: no tested constellation separates from both matched nulls; "
                "there is no coding-ready LLR evidence"
            )
    readiness = assess_llr_readiness()
    print(f"LLR readiness: false; {readiness.reason}")
    print(
        "interpretation: bounded correlation basis only; no standard-ZC, exact-allocation, "
        "coding, or decoder claim"
    )


if __name__ == "__main__":
    main()
