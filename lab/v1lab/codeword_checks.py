"""Check candidate resource/bit orders with LTE constituent parity, before computing any CRC.

For received systematic bits x and parity p, a 36.212 constituent satisfies
(1+D²+D³)p = (1+D+D³)x. The second constituent uses QPP-permuted x.
The tests below omit punctures, erasures, filler and tail bits. A chance-level
result cannot distinguish the wrong schedule from post-FEC scrambling.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

from . import lte
from .codeword_map import LATE, WIDE_BINS, DataRow, read_windows, resource_slots
from .lte_fec import qpp_indices
from .lte_transport import decode_transport, qam_llrs, rate_match_cycle, segmentation
from .pilot_transport import DATA_SYMBOLS
from .vista_rx import qam_demap
from tools.verify_tbs_map import (CP_SHA256, MCS_RECORDS, SCATTER_DESTINATION, TBS_SOURCES,
                                  RawArmImage, decompress_scatter, sha256)


def profile_sizes(image_path: Path, *, max_mcs: int = 22) -> dict[tuple[int, int], list[tuple[int, int]]]:
    """Profile 0, bandwidth row 2. The pre-grant geometry screen capped MCS at 22."""
    if not 0 <= max_mcs <= 30:
        raise ValueError('MCS is outside the 31-record firmware table')
    image = RawArmImage(image_path)
    if sha256(image.data) != CP_SHA256:
        raise ValueError('unexpected Pigeon CP image')
    ram = decompress_scatter(image)
    result = {}
    for selector, (table, _, _) in TBS_SOURCES.items():
        for mcs in range(max_mcs + 1):
            pos = MCS_RECORDS - SCATTER_DESTINATION + 3 * mcs
            _, cls, column = ram[pos:pos + 3]
            tbs = image.u32(table + 4 * (58 + column))
            result.setdefault((selector, 2 * (cls + 1)), []).append((mcs, tbs))
    return result


# Multiply both polynomials by the same GF(2) polynomial. The extra two
# equations suit parity streams punctured on alternating or four-tone grids.
def _taps(stride: int) -> tuple[list[int], list[int]]:
    parity = 1 | (1 << (2 * stride)) | (1 << (3 * stride))
    rem, systematic = parity, 0
    while rem.bit_length() >= 4:
        shift = rem.bit_length() - 4
        rem ^= 0b1101 << shift
        systematic ^= 0b1011 << shift
    if rem:
        raise ValueError('not a multiple of the feedback polynomial')
    return ([i for i in range(systematic.bit_length()) if systematic >> i & 1],
            [i for i in range(parity.bit_length()) if parity >> i & 1])


@lru_cache(maxsize=256)
def equations(tbs: int, qm: int, e_total: int, rv: int) -> tuple[tuple[np.ndarray, ...], ...]:
    """Indices into the transmitted bit vector. Selection depends on layout only."""
    if e_total % qm:
        raise ValueError('incomplete modulation symbol')
    blocks, filler = segmentation(tbs)
    lo, extra = divmod(e_total // qm, len(blocks))
    branches = [[], []]
    offset = 0
    for cb, k in enumerate(blocks):
        d = k + 4
        nulls = filler if cb == 0 else 0
        e = qm * (lo + int(cb >= len(blocks)-extra))
        cycle = rate_match_cycle(k, rv, nulls, 96 * ((d + 31) // 32))
        # Each first visit is unique. Repetitions are not additional checks.
        visits = cycle[:e]
        loc = np.full(3 * d, -1, dtype=np.int32)
        loc[visits] = offset + np.arange(visits.size)
        offset += e
        systematic = loc[:k]
        for branch, x in enumerate((systematic, systematic[qpp_indices(k)])):
            p = loc[(1+branch)*d:(1+branch)*d+k]
            for stride in (1, 2, 4):
                xt, pt = _taps(stride)
                t = np.arange(max(xt + pt), k)
                indices = np.stack([x[t-j] for j in xt] + [p[t-j] for j in pt], axis=1)
                known = indices[np.all(indices >= 0, axis=1)]
                if known.size:
                    # Bound runtime and avoid letting one densely observed CB
                    # dominate the result. Endpoints from all parts of the block.
                    choose = np.linspace(0, len(known)-1, min(64, len(known)), dtype=int)
                    branches[branch].append(known[choose])
    # Same-width checks can be gathered in one NumPy operation.
    return tuple(tuple(np.concatenate([a for a in group if a.shape[1] == width])
                       for width in sorted({a.shape[1] for a in group})) for group in branches)


def syndromes(hard: np.ndarray, checks: tuple[np.ndarray, ...]) -> np.ndarray:
    """Return 0 for satisfied, 1 for violated, -1 for a check with erased input."""
    values = []
    for indices in checks:
        obs = hard[indices]
        parity = np.bitwise_xor.reduce(obs, axis=1)
        values.append(np.where(np.any(obs < 0, axis=1), -1, parity).astype(np.int8))
    return np.concatenate(values) if values else np.empty(0, dtype=np.int8)


@dataclass(frozen=True)
class Window:
    start: int
    slot_count: int
    order: int
    rows: tuple[DataRow | None, ...]


def windows(slots: dict[int, dict[int, DataRow]], prefix: str):
    """Late-symbol anchor must correctly predict another observed row in every slot."""
    if prefix not in ('two', 'observed'):
        raise ValueError('unknown control prefix')
    usable = {}
    for slot, rows in slots.items():
        orders = [rows[i].order for i in LATE if i in rows and rows[i].accepted]
        if len(orders) < 2 or len(set(orders)) != 1:
            continue
        order = orders[0]
        indices = LATE
        if prefix == 'observed':
            early = {rows[i].order for i in (0, 1) if i in rows and rows[i].accepted}
            if early == {order}:
                indices = DATA_SYMBOLS
            elif early != {4} or order == 4:
                continue  # the early class is not independently identified
        data = tuple(rows[i] if i in rows and rows[i].accepted and rows[i].order == order else None for i in indices)
        usable[slot] = Window(slot, 1, order, data)
    for start, first in usable.items():
        yield first
        second = usable.get(start + lte.SLOT)
        if second is not None and second.order == first.order:
            yield Window(start, 2, first.order, first.rows + second.rows)


def ordering(window: Window, tones: int, quarter: int, alternate: bool, reverse: bool,
             rb_major: bool, *, soft: bool = False) -> np.ndarray:
    qm = window.order.bit_length() - 1
    mask = abs(WIDE_BINS) <= tones // 2
    if mask.sum() != tones or tones % 12:
        raise ValueError('need whole resource blocks inside the scored band')
    result = np.full((len(window.rows), tones, qm), 0. if soft else -1, dtype=float if soft else np.int8)
    for i, row in enumerate(window.rows):
        if row is None:
            continue
        z = row.points[mask] * (1j ** quarter)
        if alternate:
            # Single-dominant-channel limit of the adjacent-tone SFBC candidate.
            z[1::2] = -z[1::2].conj()
        bits = qam_llrs(z, qm, max(row.center_error, .0001)).clip(-32, 32) if soft else qam_demap(z, qm)
        result[i] = bits.reshape(tones, qm)
    if reverse:
        result = result[:, :, ::-1]
    if rb_major:
        result = result.reshape(len(window.rows), -1, 12, qm).transpose(1, 0, 2, 3)
    return result.ravel()


def check_window(window: Window, sizes: dict, totals: Counter, survivors: list, *, half: str) -> None:
    qm = window.order.bit_length() - 1
    for tones, selectors in ((1080, (2,)), (1200, (1,)), (1296, (1, 2))):
        available = sum(r is not None for r in window.rows) * tones * qm
        layouts = [(sel, mcs, tbs, rv) for sel in selectors for mcs, tbs in sizes[sel, qm]
                   if tbs + 24 <= available for rv in (0, 1, 2, 3)]
        if not layouts:
            continue
        # Compute geometry-independent hard-bit order variants once per window.
        variants = [(q, a, r, b) for q in range(4) for a in (False, True)
                    for r in (False, True) for b in (False, True)]
        hard = np.stack([ordering(window, tones, *v) for v in variants])
        for sel, mcs, tbs, rv in layouts:
            checks = equations(tbs, qm, hard.shape[1], rv)
            totals['maps_considered'] += len(variants)
            votes = []
            evidence = []
            for branch in checks:
                eligible = np.zeros(len(variants), dtype=int)
                good = eligible.copy()
                for indices in branch:
                    obs = hard[:, indices]
                    ok = np.all(obs >= 0, axis=2)
                    eligible += ok.sum(axis=1)
                    good += (ok & (np.bitwise_xor.reduce(obs, axis=2) == 0)).sum(axis=1)
                evidence.append(eligible)
                votes.append(good / np.maximum(eligible, 1))
            enough = (evidence[0] >= 96) & (evidence[1] >= 96)
            totals['maps_with_both_branches'] += int(enough.sum())
            # Fixed before RF scoring. Correlated checks are a diagnostic, not
            # an independent-trials p-value. A CRC is never a map selector.
            passed = enough & (votes[0] >= .65) & (votes[1] >= .65)
            for index in np.flatnonzero(passed):
                variant = variants[index]
                soft = ordering(window, tones, *variant, soft=True)
                decoded = decode_transport(soft, tbs, qm, rv, n_ir=None)
                survivors.append(dict(half=half, start=window.start, slots=window.slot_count,
                                      order=window.order, tones=tones, selector=sel, mcs=mcs, tbs=tbs, rv=rv,
                                      variant=variant, agreement=[float(v[index]) for v in votes],
                                      checked=[int(e[index]) for e in evidence],
                                      block_crc=decoded.block_crc, transport_crc=decoded.transport_crc,
                                      nonzero_payload=bool(decoded.payload and any(decoded.payload))))


def analyze(path: Path, fmt: str, sizes: dict, prefixes: tuple[str, ...]) -> dict:
    totals = Counter()
    survivors = []
    for half, signal, phase in read_windows(path, fmt):
        slots = dict(resource_slots(signal, phase))
        for prefix in prefixes:
            for window in windows(slots, prefix):
                totals['windows'] += 1
                before = len(survivors)
                check_window(window, sizes, totals, survivors, half=half)
                for r in survivors[before:]:
                    r['prefix'] = prefix
    return dict(path=str(path), totals=dict(totals), candidates=survivors)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b', 'cf32'), required=True)
    parser.add_argument('--cp', type=Path, default=Path('work/fw/cp_RTOS.bin'))
    parser.add_argument('--prefix', choices=('two', 'observed', 'both'), default='both')
    args = parser.parse_args()
    sizes = profile_sizes(args.cp)
    prefixes = ('two', 'observed') if args.prefix == 'both' else (args.prefix,)
    for path in args.files:
        print(json.dumps(analyze(path, args.fmt, sizes, prefixes), allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
