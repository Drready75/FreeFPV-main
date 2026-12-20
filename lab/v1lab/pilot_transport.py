"""Test a frozen half-index pilot on recorded Vista IQ and screen candidate codewords.

The second-order curvature alone leaves a linear phase and constant unknown.
The half-index hypothesis predicts both without fitting a phase to data tones.
Geometry does not select an absolute quadrant. The optional transport screen
tests four common quadrants, ascending tones, LTE labeling, no descrambling,
a specified redundancy version and a full circular buffer. A negative result
applies only to that model.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np

from . import iq, lte
from .comb_reference import reference, square_distances
from .lte_transport import decode_transport, qam_llrs
from .probe import notch_dc
from .timing_validation import balanced_origin

BINS = np.r_[np.arange(-600, 0), np.arange(1, 601)]
COMB = BINS[::2]
CALIBRATION = (BINS >= -544) & (BINS < -32) & ((np.arange(1200) // 8) % 2 == 0)
DATA_SYMBOLS = (0, 1, 2, 4, 5, 6)
BLOCK_SIZES = (34776, 39232)


@dataclass(frozen=True)
class Symbol:
    index: int
    order: int
    points: np.ndarray
    heldout_evm2: float


def _slot_cfo(x: np.ndarray, starts: np.ndarray) -> float | None:
    repeated = []
    for t in starts:
        if t < 128 or t + lte.N > x.size:
            continue
        prefix = x[t-128:t]
        tail = x[t+lte.N-128:t+lte.N]
        norm = np.linalg.norm(prefix) * np.linalg.norm(tail)
        if norm > 0:
            correlation = np.vdot(prefix, tail) / norm
            if abs(correlation) > 0.6:
                repeated.append(correlation)
    if not repeated:
        return None
    return float(np.angle(sum(repeated)) / lte.N)


def _pilot_channel(grid: np.ndarray, pilot: np.ndarray) -> tuple[int, np.ndarray] | None:
    """Select an integer carrier offset on one set of differences; validate on two others."""
    candidates = []
    for offset in (-1, 0, 1):
        samples = grid[lte.N // 2 + COMB + offset] * pilot.conj()
        unit = samples / np.maximum(abs(samples), 1e-15)
        differences = unit[1:] * unit[:-1].conj()
        fit = differences[28:155].mean()
        candidates.append((fit.real, offset, samples, differences, np.angle(fit)))
    best, offset, samples, differences, slope = max(candidates, key=lambda item: item[0])
    control = differences * np.exp(-1j * slope)
    # Difference 155 would share a tone with calibration difference 154.
    if abs(slope) > 0.4 or min(best, control[156:283].real.mean(), control[320:558].real.mean()) <= 0.6:
        return None
    # Interpolate on physical bins: the spacing across the DC puncture differs
    # from the spacing elsewhere. Preserve the pilot's measured phase slope.
    residual = samples * np.exp(-0.5j * slope * COMB)
    smooth = np.convolve(np.pad(residual, 4, mode='edge'), np.ones(9) / 9, mode='valid')
    channel = np.interp(BINS, COMB, smooth) * np.exp(0.5j * slope * BINS)
    power = abs(channel) ** 2
    return offset, channel.conj() / (power + 0.01 * power.mean() + 1e-25)


def _classify(z: np.ndarray, calibration_bins: np.ndarray, fit_gain: bool) -> tuple[float, int, float, float]:
    """Use calibration bins for order and optional scalar gain. Never fit data phase."""
    options = []
    training = z[calibration_bins]
    components = np.r_[training.real, training.imag]
    for order in (4, 16, 64):
        gain = 1.0
        if fit_gain:
            # RMS assumes uniform level occupancy. A short or non-uniform
            # codeword can violate this even on a noiseless synthetic channel.
            peak = int(np.sqrt(order)) - 1
            norm = np.sqrt(2 * (order - 1) / 3)
            candidates = []
            for initial in (0.8, 1.0, 1.25):
                estimate = initial
                for _ in range(4):
                    odd = 2 * np.rint((components * norm / estimate - 1) / 2) + 1
                    levels = np.clip(odd, -peak, peak) / norm
                    estimate = float(np.clip(np.dot(components, levels) / np.dot(levels, levels), .5, 2))
                candidates.append((np.mean((components - estimate * levels) ** 2), estimate))
            gain = min(candidates)[1]
            # A QPSK ring is also a subset of a rescaled 64-QAM grid. Require
            # support for every claimed signed PAM level on calibration tones.
            level_index = np.rint((components * norm / gain + peak) / 2).astype(int)
            support = np.bincount(level_index.clip(0, peak), minlength=peak + 1)
            if support.min() < max(2, components.size // 100):
                continue
        distance = square_distances(z / gain, order)
        options.append((float(distance[calibration_bins].mean()), order, float(distance[~calibration_bins].mean()), gain))
    return min(options, key=lambda x: x[0] * x[3]**2, default=(np.inf, 4, np.inf, 1.0))


def pilot_grids(x: np.ndarray, phase: int, pilot: np.ndarray):
    """Yield whole, pilot-qualified slots. Frequency bins are relative to the selected carrier."""
    for slot in range(phase % lte.SLOT, x.size - lte.SLOT + 1, lte.SLOT):
        starts = slot + lte.SYM_START + lte.CP
        omega = _slot_cfo(x, starts)
        if omega is None:
            continue
        anchor = starts[3]

        def spectrum(t: int) -> np.ndarray:
            waveform = x[t:t+lte.N] * np.exp(-1j * omega * (np.arange(lte.N) + t - anchor))
            return np.fft.fftshift(np.fft.fft(waveform))

        pilot_grid = spectrum(anchor)
        fit = _pilot_channel(pilot_grid, pilot)
        if fit is None:
            continue
        offset, inverse_channel = fit
        grid = np.empty((7, lte.N), dtype=np.complex128)
        grid[3] = np.roll(pilot_grid, -offset)
        for i in DATA_SYMBOLS:
            t = starts[i]
            rotation = np.exp(-2j * np.pi * offset * (t - anchor) / lte.N)
            grid[i] = np.roll(spectrum(t), -offset) * rotation
        yield slot, grid, inverse_channel


def recover_slots(x: np.ndarray, phase: int, *, root: int = 128, origin: float = 0.5,
                  tones: int = 1200, fit_gain: bool = False) -> tuple[dict, dict[int, list[Symbol]]]:
    """Analyze whole slots only. Keys are CP-start sample offsets within this window."""
    pilot = reference(np.arange(600) + origin, root)
    if tones not in (1080, 1200):
        raise ValueError('supported candidate data allocations: 1080 or 1200 tones')
    allocation = abs(BINS) <= tones // 2
    calibration_bins = CALIBRATION[allocation]
    rng = np.random.default_rng(128)
    slots: dict[int, list[Symbol]] = {}
    counts = Counter()
    whole = len(range(phase % lte.SLOT, x.size - lte.SLOT + 1, lte.SLOT))
    if whole:
        counts['whole_slots'] = whole
    for slot, grid, inverse_channel in pilot_grids(x, phase, pilot):
        counts['pilot_slots'] += 1
        slots[slot] = []
        for i in DATA_SYMBOLS:
            values = grid[i, lte.N // 2 + BINS] * inverse_channel
            values = values[allocation]
            scale = np.sqrt(np.mean(abs(values[calibration_bins]) ** 2))
            if scale == 0:
                continue
            points = values / scale
            counts['tested_symbols'] += 1
            for name, z in (('observed', points),
                            ('random_phase', abs(points) * np.exp(2j * np.pi * rng.random(points.size))),
                            ('permuted_phase', abs(points) * np.exp(1j * rng.permutation(np.angle(points))))):
                calibration, order, heldout, gain = _classify(z, calibration_bins, fit_gain)
                if max(calibration, heldout) <= 0.10**2:
                    counts[name] += 1
                    if name == 'observed':
                        counts[f'order_{order}'] += 1
                        slots[slot].append(Symbol(i, order, points / gain, heldout))
                    else:
                        counts[f'{name}_order_{order}'] += 1
    return dict(counts), slots


def screen_slots(slots: dict[int, list[Symbol]], *, decode: bool, rv: int = 0,
                 tones: int = 1200, leading_control: bool = False, iterations: int = 2,
                 complete_only: bool = False) -> dict:
    """Preserve chronology; rejected data positions become zero LLR erasures.

    One- and two-slot windows are alternative scheduling hypotheses. No
    positive test joins captures or bridges missing pilots. Only explicitly
    accepted 64-QAM rows contribute evidence to the MCS-22 experiment.
    """
    counts = Counter()
    passed = []
    max_run = run = 0
    previous_slot = None
    coded_per_row = 6 * tones
    for slot, symbols in sorted(slots.items()):
        if previous_slot is None or slot != previous_slot + lte.SLOT:
            run = 0
        indices = {s.index for s in symbols if s.order == 64}
        for i in DATA_SYMBOLS:
            run = run + 1 if i in indices else 0
            max_run = max(run, max_run)
        previous_slot = slot
        for length in (1, 2):
            if length == 2 and slot + lte.SLOT not in slots:
                continue
            # Optional alternate layout: omit symbol zero of the first slot as
            # control. In the baseline layout, failed data positions are erasures.
            parts = [slots[slot + i * lte.SLOT] for i in range(length)]
            if leading_control:
                parts[0] = [s for s in parts[0] if s.index != 0]
            present = sum(s.order == 64 for group in parts for s in group)
            if complete_only and present != 6 * length - int(leading_control):
                continue
            # Necessary count for unassisted recovery, not a sufficient codeword.
            for tbs in (BLOCK_SIZES if tones == 1200 else (34776,)):
                if present * coded_per_row < tbs + 24:
                    continue
                counts[f'eligible_{length}slot_{tbs}'] += 1
                if not decode:
                    continue
                for quarter in range(4):
                    observations = np.zeros((length, 6, coded_per_row))
                    for block, group in enumerate(parts):
                        for s in group:
                            if s.order == 64:
                                z = s.points * (1j ** quarter)
                                observations[block, DATA_SYMBOLS.index(s.index)] = qam_llrs(
                                    z, 6, max(1e-4, s.heldout_evm2)).clip(-32, 32)
                    ordered = observations.reshape(-1, coded_per_row)[int(leading_control):].ravel()
                    result = decode_transport(ordered, tbs, 6, rv, n_ir=None, iterations=iterations)
                    counts['fec_trials'] += 1
                    counts['passing_cb_checks'] += sum(result.block_crc)
                    counts['passing_nonzero_cb_checks'] += sum(
                        ok and ones > 0 for ok, ones in zip(result.block_crc, result.block_ones))
                    counts['cb_checks'] += len(result.block_crc)
                    if result.payload is not None:
                        passed.append(dict(slot_sample=slot, slots=length, tbs=tbs, quarter=quarter,
                                           sha256=hashlib.sha256(result.payload).hexdigest()))
    return {'max_consecutive_64qam_rows': max_run, **counts, 'accepted_blocks': passed}


def analyze(path: Path, fmt: str, window: str, root: int, origin: float, decode: bool,
            rv: int = 0, tones: int = 1200, leading_control: bool = False, iterations: int = 2,
            fit_gain: bool = False, complete_only: bool = False) -> dict:
    if window not in ('first', 'last') or not np.isfinite(origin) or not 1 <= root < 601:
        raise ValueError('expected first/last window, a finite pilot origin and root 1..600')
    stride = {'ci16': 4, 'cf32': 8, 's2': 8, 's2b': 8}[fmt]
    if path.stat().st_size % stride:
        raise ValueError('partial sample at end of file')
    x = iq.load(path, fmt)
    mid = len(x) // 2
    if mid < lte.SLOT + lte.N + max(lte.CP) or not np.isfinite(x).all():
        raise ValueError('need two complete finite timing windows')
    first, last = notch_dc(x[:mid], lte.FS), notch_dc(x[mid:], lte.FS)
    if window == 'first':
        signal, phase, start = first, (balanced_origin(last) + mid) % lte.SLOT, 0
    else:
        signal, phase, start = last, (balanced_origin(first) - mid) % lte.SLOT, mid
    counts, slots = recover_slots(signal, phase, root=root, origin=origin, tones=tones, fit_gain=fit_gain)
    return dict(path=str(path), format=fmt, window=window, window_start=start,
                root=root, pilot_origin=origin, rv=rv, data_tones=tones, leading_control=leading_control,
                iterations=iterations, fit_gain=fit_gain, complete_only=complete_only, geometry=counts,
                transport=screen_slots(slots, decode=decode, rv=rv, tones=tones, leading_control=leading_control,
                                       iterations=iterations, complete_only=complete_only))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', required=True, choices=('ci16', 'cf32', 's2', 's2b'))
    parser.add_argument('--window', choices=('first', 'last', 'both'), default='last')
    parser.add_argument('--root', type=int, default=128)
    parser.add_argument('--pilot-origin', type=float, default=0.5)
    parser.add_argument('--decode', action='store_true', help='run fixed LTE screen on eligible windows')
    parser.add_argument('--rv', type=int, choices=range(4), default=0)
    parser.add_argument('--tones', type=int, choices=(1080, 1200), default=1200,
                        help='test centered data tones; 1080 tests the 90-PRB size only')
    parser.add_argument('--leading-control', action='store_true', help='exclude the first OFDM symbol in each candidate codeword')
    parser.add_argument('--iterations', type=int, default=2, help='turbo iterations per trial')
    parser.add_argument('--fit-gain', action='store_true', help='refine amplitude on calibration tones only')
    parser.add_argument('--complete-only', action='store_true', help='require every scheduled row to pass the 64-QAM geometry test')
    args = parser.parse_args()
    for p in args.files:
        for window in (('first', 'last') if args.window == 'both' else (args.window,)):
            result = analyze(p, args.fmt, window, args.root, args.pilot_origin, args.decode,
                             args.rv, args.tones, args.leading_control, args.iterations, args.fit_gain, args.complete_only)
            print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
