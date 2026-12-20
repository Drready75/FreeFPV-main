"""Validate an alternating-bin reference and a single-stream QAM hypothesis on Vista IQ.

The candidate curvature is 128/601 turns per step in the first phase difference.
It came from the differential spectrum of Vista MCS22 s_02, not an LTE cell ID.
This test covers two interior bands. It does not assume their edges are allocation
boundaries or that the two combs represent separate antennas.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from . import iq, lte
from .probe import notch_dc
from .timing_validation import balanced_origin

ROOT = 128
PERIOD = 601
BAND_STARTS = (-544, 32)  # FFT bins relative to DC
BAND_SIZE = 512


def reference(n: np.ndarray, root: int = ROOT) -> np.ndarray:
    n = n % PERIOD
    return np.exp(-1j * np.pi * ((root * n * (n + 1)) % (2 * PERIOD)) / PERIOD)


def comb_fit(band: np.ndarray, root: int = ROOT) -> tuple[int, float, float, np.ndarray]:
    """Select parity and a phase slope on the first half, predict the second half."""
    n = np.arange(BAND_SIZE // 2)
    dechirped = band.reshape(-1, 2) * reference(n, root).conj()[:, None]
    unit = dechirped / np.maximum(abs(dechirped), 1e-15)
    differences = unit[1:] * unit[:-1].conj()
    split = n.size // 2
    fit = differences[:split - 1].mean(axis=0)
    parity = int(np.argmax(abs(fit)))
    step = np.angle(fit[parity])
    # No adjacent difference in the validation set uses a calibration tone.
    prediction = np.real(differences[split:, parity].mean() * np.exp(-1j * step))
    channel = dechirped[:, parity] * np.exp(-1j * step * n)
    # Smooth and interpolate only on the reference symbol. The data symbol can
    # still have an unknown linear phase and an unknown scalar on this band.
    smoothed = np.convolve(np.pad(channel, 4, mode='edge'), np.ones(9) / 9, mode='valid')
    interpolated = np.interp(np.arange(BAND_SIZE), 2 * n + parity, smoothed)
    return parity, float(abs(fit[parity])), float(prediction), interpolated


def square_distances(data: np.ndarray, order: int) -> np.ndarray:
    width = int(np.sqrt(order))
    levels = np.arange(1 - width, width, 2) / np.sqrt(2 * (order - 1) / 3)
    i_error = np.min((data.real[:, None] - levels) ** 2, axis=1)
    q_error = np.min((data.imag[:, None] - levels) ** 2, axis=1)
    return i_error + q_error


def fit_qam(values: np.ndarray, fit: np.ndarray | None = None) -> tuple[np.ndarray, dict[int, tuple[float, float]]]:
    """Return aligned points and fit/test MSE. Quarter-turn ambiguities remain."""
    k = np.arange(values.size)
    if fit is None:
        fit = (k // 8) % 2 == 0
    scale = np.sqrt(np.mean(abs(values[fit]) ** 2))
    if scale == 0:
        raise ValueError('zero energy on calibration bins')
    z = values / scale
    # The fourth power of a rotated square constellation contains a line.
    # Find it using only the calibration bins. Padding interpolates the slope.
    fourth = np.zeros(z.size, dtype=np.complex128)
    fourth[fit] = z[fit] ** 4
    spectrum = np.fft.fft(fourth, 16 * z.size)
    peak = int(np.argmax(abs(spectrum)))
    phase = (np.angle(-spectrum[peak]) + 2 * np.pi * np.fft.fftfreq(spectrum.size)[peak] * k) / 4
    data = z * np.exp(-1j * phase)
    errors = {}
    for order in (4, 16, 64):
        distance = square_distances(data, order)
        errors[order] = float(distance[fit].mean()), float(distance[~fit].mean())
    return data, errors


def central_grid(grid: np.ndarray, ids: np.ndarray, fft_starts: np.ndarray, seed: int,
                 accepted_points: list[np.ndarray] | None = None) -> dict:
    """Test a punctured 1,200-tone hypothesis. Fit data phase only below DC.

    Both pilot combs must predict the held-out pilot tones on their own band.
    One common channel phase slope then spans the center puncture. Both
    negative controls repeat the complete data calibration.
    """
    bins = np.r_[np.arange(-600, 0), np.arange(1, 601)]
    k = np.arange(bins.size)
    calibration = (bins >= -544) & (bins < -32) & ((k // 8) % 2 == 0)
    n = np.arange(600)
    rng = np.random.default_rng(seed)
    forecast_rng = np.random.default_rng(seed + 1)
    hits = {'observed': [], 'random_phase': [], 'permuted_phase': []}
    next_symbol = dict(tested=0, passed=0, random_phase_passed=0)
    tested = 0
    for anchor in np.flatnonzero(ids == 3):
        checks = [comb_fit(grid[anchor, lte.N//2+s:lte.N//2+s+BAND_SIZE]) for s in BAND_STARTS]
        parity = checks[0][0]
        if min(check[2] for check in checks) <= 0.6 or parity == checks[1][0]:
            continue
        raw = grid[anchor, lte.N // 2 + bins[parity::2]] * reference(n).conj()
        unit = raw / np.maximum(abs(raw), 1e-15)
        step = np.angle(np.mean(unit[1:] * unit[:-1].conj()))
        taps = raw * np.exp(-1j * step * n)
        taps = np.convolve(np.pad(taps, 4, mode='edge'), np.ones(9) / 9, mode='valid')
        channel = np.interp(k, 2 * n + parity, taps)
        power = abs(channel) ** 2
        inverse_channel = channel.conj() / (power + .01 * power.mean() + 1e-25)
        for index in range(max(0, anchor - 3), min(len(ids), anchor + 4)):
            if anchor == index:
                continue
            values = grid[index, lte.N // 2 + bins] * inverse_channel
            if not np.any(values[calibration]):
                continue
            tested += 1
            candidates = {'observed': values,
                          'random_phase': abs(values) * np.exp(1j * rng.uniform(-np.pi, np.pi, values.size)),
                          'permuted_phase': abs(values) * np.exp(1j * rng.permutation(np.angle(values)))}
            for name, candidate in candidates.items():
                points, errors = fit_qam(candidate, calibration)
                order = min(errors, key=lambda m: errors[m][0])
                if max(errors[order]) <= 0.10 ** 2:
                    hits[name].append(dict(fft_start=int(fft_starts[index]), ref_fft_start=int(fft_starts[anchor]),
                                           qam_order=order, heldout_rms=float(np.sqrt(errors[order][1]))))
                    if name == 'observed' and accepted_points is not None:
                        accepted_points.append(points.astype(np.complex64))
                    if (name == 'observed' and index + 1 != anchor and index + 1 < min(len(ids), anchor + 4)
                            and np.all(abs(values) > 1e-12)):
                        # Carry both order and the entire affine correction to the next
                        # data symbol. No part of that symbol enters the forecast fit.
                        forecast = grid[index + 1, lte.N // 2 + bins] * inverse_channel * (points / values)
                        null = abs(forecast) * np.exp(2j * np.pi * forecast_rng.random(forecast.size))
                        next_symbol['tested'] += 1
                        next_symbol['passed'] += int(square_distances(forecast, order).mean() <= .01)
                        next_symbol['random_phase_passed'] += int(square_distances(null, order).mean() <= .01)
    return dict(tested_symbols=tested, accepted=hits, next_symbol=next_symbol)


def evaluate(path: Path, fmt: str, seed: int = 128, *, symbols_out: Path | None = None) -> dict:
    if path.stat().st_size % {'ci16': 4, 'cf32': 8, 's2': 8, 's2b': 8}[fmt]:
        raise ValueError(f'incomplete {fmt} sample at end of {path}')
    x = iq.load(path, fmt)
    mid = x.size // 2
    if mid < lte.SLOT + lte.N + max(lte.CP) or not np.isfinite(x).all():
        raise ValueError('need two finite windows of at least one complete candidate slot each')
    first = notch_dc(x[:mid], lte.FS)
    test = notch_dc(x[mid:], lte.FS)
    origin = balanced_origin(first)
    cfo = lte.cfo_fractional(first, origin)
    grid, ids = lte.grid(test, (origin - mid) % lte.SLOT, cfo)
    phase = (origin - mid) % lte.SLOT
    # lte.grid includes complete FFT windows even when part of their CP
    # precedes the file. Use its same origin and completeness bounds.
    slots = np.arange(phase - lte.SLOT, test.size, lte.SLOT)
    starts = (slots[:, None] + lte.SYM_START + lte.CP).ravel()
    fft_starts = mid + starts[(starts >= 0) & (starts + lte.N <= test.size)]
    rng = np.random.default_rng(seed)
    rows = {order: [] for order in (4, 16, 64)}
    names = ('observed', 'random_phase', 'permuted_phase', 'noise')
    low_error_counts = {name: {4: 0, 16: 0, 64: 0} for name in names}
    point_rows, metadata = [], []
    reports = []
    for start in BAND_STARTS:
        left = lte.N // 2 + start
        band = grid[:, left:left + BAND_SIZE]
        fits = [comb_fit(row) for row in band]
        scores = np.array([item[2] for item in fits])
        good = np.flatnonzero((ids == 3) & (scores > 0.6))
        controls = ids != 3
        reports.append(dict(first_bin=start, ref_rows=int(np.sum(~controls)),
                            validated=int(good.size), other_rows=int(np.sum(controls)),
                            other_above_threshold=int(np.sum(scores[controls] > 0.6)),
                            ref_best=float(np.max(scores[~controls]))))
        for anchor in good:
            channel = fits[anchor][3]
            for index in range(max(0, anchor - 3), min(ids.size, anchor + 4)):
                if index == anchor:
                    continue
                # Mild regularization keeps one deep notch from dominating RMS.
                power = abs(channel) ** 2
                equalized = band[index] * channel.conj() / (power + 0.01 * power.mean() + 1e-25)
                if not np.any(equalized[(np.arange(BAND_SIZE) // 8) % 2 == 0]):
                    continue
                phase = np.angle(equalized)
                amplitude = abs(equalized)
                controls_iq = (amplitude * np.exp(1j * rng.uniform(-np.pi, np.pi, phase.size)),
                               amplitude * np.exp(1j * rng.permutation(phase)),
                               rng.normal(size=phase.size) + 1j * rng.normal(size=phase.size))
                fits_by_input = [fit_qam(z) for z in (equalized, *controls_iq)]
                for name, (points, errors) in zip(names, fits_by_input):
                    # Choose order on calibration bins; apply the same absolute
                    # 10% RMS limit and order selection on every negative control.
                    order = min(errors, key=lambda m: errors[m][0])
                    if max(errors[order]) <= 0.10 ** 2:
                        low_error_counts[name][order] += 1
                        if name == 'observed' and symbols_out is not None:
                            calibration, validation = errors[order]
                            metadata.append((fft_starts[index], fft_starts[anchor], start,
                                             order, calibration, validation))
                            point_rows.append(points.astype(np.complex64))
                for order in rows:
                    rows[order].append([errors[order][1] for _, errors in fits_by_input])
    central_points = [] if symbols_out is not None else None
    full = central_grid(grid, ids, fft_starts, seed, central_points)
    if symbols_out is not None:
        record_type = [('fft_start', '<i8'), ('ref_fft_start', '<i8'), ('first_bin', '<i4'),
                       ('qam_order', '<i4'), ('fit_evm2', '<f8'), ('test_evm2', '<f8')]
        # Exclusive creation prevents a failed or repeated run from replacing
        # someone else's result. A failure during this write removes only ours.
        with symbols_out.open('xb') as out:
            try:
                center_records = [(r['fft_start'], r['ref_fft_start'], r['qam_order'], r['heldout_rms'])
                                  for r in full['accepted']['observed']]
                center_type = [('fft_start', '<i8'), ('ref_fft_start', '<i8'), ('qam_order', '<i4'), ('heldout_rms', '<f8')]
                np.savez(out, source=str(path), format=fmt, records=np.array(metadata, dtype=record_type),
                         points=np.array(point_rows, dtype=np.complex64).reshape(-1, BAND_SIZE),
                         calibration_mask=(np.arange(BAND_SIZE) // 8) % 2 == 0,
                         central_points=np.array(central_points, dtype=np.complex64).reshape(-1, 1200),
                         central_records=np.array(center_records, dtype=center_type),
                         central_bins=np.r_[np.arange(-600, 0), np.arange(1, 601)])
            except BaseException:
                symbols_out.unlink()
                raise
    evm = {}
    for order, measurements in rows.items():
        if measurements:
            evm[order] = dict(zip(names, np.median(measurements, axis=0).tolist()))
    return dict(path=str(path), format=fmt, first_origin=origin, cfo_hz=cfo, bands=reports,
                data_symbol_bands=len(rows[64]), low_error_counts=low_error_counts, median_squared_evm=evm,
                central_1200=full)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', required=True, choices=('ci16', 'cf32', 's2', 's2b'))
    parser.add_argument('--symbols-out', type=Path, help='new NPZ for accepted complex symbol bands from one input')
    args = parser.parse_args()
    if args.symbols_out is not None and len(args.files) != 1:
        parser.error('--symbols-out requires one input')
    for path in args.files:
        print(json.dumps(evaluate(path, args.fmt, symbols_out=args.symbols_out), allow_nan=False))


if __name__ == '__main__':
    main()
