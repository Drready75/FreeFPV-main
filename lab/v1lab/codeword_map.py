"""CRC-blind tests of temporal and frequency allocation on saved Vista IQ.

The center tones determine the data order and gain. The outer tones never
enter that decision. Check the late-symbol order and a wrapped pilot against
data in different capture sessions before trying any transport decoder.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from . import iq, lte
from .comb_reference import reference, square_distances
from .pilot_transport import BINS, CALIBRATION, DATA_SYMBOLS, _classify, pilot_grids
from .probe import notch_dc
from .timing_validation import balanced_origin

WIDE_BINS = np.r_[np.arange(-760, 0), np.arange(1, 761)]
CENTER = abs(WIDE_BINS) <= 600
LATE = (2, 4, 5, 6)


def inverse_wide_channel(pilot_grid: np.ndarray, *, wrap: bool = True) -> np.ndarray:
    """Extend the 600 pilot indices on either side; keep physical DC punctured."""
    comb = WIDE_BINS[::2]
    n = np.arange(-80, 680)
    pilot = reference((n % 600 if wrap else n) + 0.5)
    channel = pilot_grid[lte.N // 2 + comb] * pilot.conj()
    unit = channel / np.maximum(abs(channel), 1e-15)
    difference = unit[1:] * unit[:-1].conj()
    # Same negative-frequency fit tones as the central pilot detector.
    slope = np.angle(np.mean(difference[80+28:80+155]))
    base = channel * np.exp(-0.5j * slope * comb)
    smooth = np.convolve(np.pad(base, 4, mode='edge'), np.ones(9) / 9, mode='valid')
    channel = np.interp(WIDE_BINS, comb, smooth) * np.exp(0.5j * slope * WIDE_BINS)
    power = abs(channel) ** 2
    return channel.conj() / (power + 1e-5 * power[CENTER].mean() + 1e-25)


@dataclass
class DataRow:
    points: np.ndarray
    order: int
    accepted: bool
    center_error: float


def read_windows(path: Path, fmt: str):
    stride = {'ci16': 4, 's2': 8, 's2b': 8, 'cf32': 8}[fmt]
    if path.stat().st_size % stride:
        raise ValueError('partial IQ sample')
    x = iq.load(path, fmt)
    mid = x.size // 2
    if mid < lte.SLOT + lte.N + max(lte.CP) or not np.isfinite(x).all():
        raise ValueError('need two finite timing windows')
    a, b = notch_dc(x[:mid], lte.FS), notch_dc(x[mid:], lte.FS)
    for name, train, test, delta in [('first', b, a, mid), ('last', a, b, -mid)]:
        phase = (balanced_origin(train) + delta) % lte.SLOT
        yield name, test, phase


def resource_slots(x: np.ndarray, phase: int):
    root = reference(np.arange(600) + 0.5)
    for slot, grid, inverse in pilot_grids(x, phase, root):
        wide = inverse_wide_channel(grid[3])
        rows = {}
        for i in DATA_SYMBOLS:
            central = grid[i, lte.N // 2 + BINS] * inverse
            amplitude = np.sqrt(np.mean(abs(central[CALIBRATION]) ** 2))
            if amplitude == 0:
                continue
            fit, order, held, gain = _classify(central / amplitude, CALIBRATION, True)
            z = grid[i, lte.N // 2 + WIDE_BINS] * wide
            scale = np.sqrt(np.mean(abs(z[CENTER][CALIBRATION]) ** 2)) * gain
            if scale > 0:
                rows[i] = DataRow(z / scale, order, max(fit, held) <= .01, held)
        yield slot, rows


def schedule_counts(slots: dict[int, dict[int, DataRow]]) -> Counter:
    counts = Counter()
    for slot, rows in slots.items():
        previous = slots.get(slot-lte.SLOT, {}).get(6)
        for index in DATA_SYMBOLS:
            current = rows.get(index)
            if previous and current and previous.accepted and current.accepted:
                counts[f'pairs_to_{index}'] += 1
                if previous.order != current.order:
                    counts[f'changes_to_{index}'] += 1
                    counts[f'change_{previous.order}_to_{current.order}'] += 1
            previous = current
        # Per-slot prediction: first accepted late row selects the order for
        # later observed rows. No target can be its own prediction.
        observed = [rows[i].order for i in LATE if i in rows and rows[i].accepted]
        if len(observed) >= 2:
            counts['late_slots_tested'] += 1
            counts['late_predictions'] += len(observed) - 1
            counts['late_correct'] += sum(o == observed[0] for o in observed[1:])
        next_rows = slots.get(slot + lte.SLOT, {})
        early = [next_rows[i].order for i in (0, 1) if i in next_rows and next_rows[i].accepted]
        if observed and early:
            counts['cross_slot_tested'] += 1
            counts['cross_slot_same'] += int(set(observed) == set(early))
    return counts


def edge_scores(rows: list[DataRow]) -> dict:
    """Report held-out edge errors and copy controls, not an inferred TB width."""
    if not rows:
        return {'rows': 0}
    rng = np.random.default_rng(128)
    medians = {}
    all_points = np.stack([r.points for r in rows])
    for name, mask in [('interior', (abs(WIDE_BINS) > 400) & (abs(WIDE_BINS) <= 440)),
                       ('shoulder', (abs(WIDE_BINS) > 608) & (abs(WIDE_BINS) <= 648)),
                       ('outer', (abs(WIDE_BINS) > 700) & (abs(WIDE_BINS) <= 740))]:
        observed, null = [], []
        for row in rows:
            z = row.points[mask]
            randomized = abs(z) * np.exp(2j * np.pi * rng.random(z.size))
            observed.append(np.sqrt(square_distances(z, row.order).mean()))
            null.append(np.sqrt(square_distances(randomized, row.order).mean()))
        medians[name] = {'evm': float(np.median(observed)), 'random_phase': float(np.median(null)),
                         'accepted': int(np.sum(np.array(observed) <= .1)),
                         'null_accepted': int(np.sum(np.array(null) <= .1))}
    copies = {}
    for side in (-1, 1):
        k = side * np.arange(609, 649)
        a = all_points[:, np.searchsorted(WIDE_BINS, k)]
        scores = []
        for spacing in (600, 601, 1024, 1081, 1201):
            for direction in (-1, 1):
                mate = direction * (k - side * spacing)
                b = all_points[:, np.searchsorted(WIDE_BINS, mate)]
                norm = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
                for target in (b, b.conj()):
                    correlation = abs(np.sum(a * target, axis=1)) / np.maximum(norm, 1e-25)
                    scores.append(float(np.median(correlation)))
        copies[str(side)] = max(scores)
    return {'rows': len(rows), 'bands': medians, 'max_median_copy_correlation': copies}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', required=True, choices=('ci16', 'cf32', 's2', 's2b'))
    args = parser.parse_args()
    counts = Counter()
    accepted = []
    for path in args.files:
        for _, signal, phase in read_windows(path, args.fmt):
            slots = dict(resource_slots(signal, phase))
            counts.update(schedule_counts(slots))
            accepted.extend(r for rows in slots.values() for r in rows.values() if r.accepted)
    print(json.dumps({'files': len(args.files), 'schedule': counts, 'edge': edge_scores(accepted)}, allow_nan=False))


if __name__ == '__main__':
    main()
