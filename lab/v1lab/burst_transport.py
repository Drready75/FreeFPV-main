"""Track a Vista data burst across two slots from its grant-slot pilot.

All FFT windows are drawn from one raw snapshot. The next slot's pilot is
not required: it can belong to a different burst than the preceding data.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from . import iq, lte
from .codeword_map import DataRow, LATE, WIDE_BINS, inverse_wide_channel, read_windows, resource_slots
from .comb_reference import reference
from .grant_transport import (block_coverage, decode_transport, erasure_fragments, gold_bits, grant,
                              profile_sizes, side_observations)
from .pilot_transport import DATA_SYMBOLS, _pilot_channel, _slot_cfo
from .probe import notch_dc
from .timing_validation import balanced_origin


def verified_starts(path: Path, fmt: str, masks: np.ndarray):
    """Two disjoint timing fits, plus the slot crossing the artificial half-file split."""
    raw = iq.load(path, fmt)
    mid = len(raw) // 2
    grants = {}
    for half, window, phase in read_windows(path, fmt):
        base = 0 if half == 'first' else mid
        for slot, rows in resource_slots(window, phase):
            info = grant(rows, masks)
            if info is not None:
                grants[base + slot] = info
    lo, hi = mid - 2*lte.SLOT, mid + 2*lte.SLOT
    if lo >= lte.SLOT + lte.N + max(lte.CP) and hi <= len(raw):
        phase = (balanced_origin(notch_dc(raw[:lo], lte.FS)) - lo) % lte.SLOT
        for slot, rows in resource_slots(notch_dc(raw[lo:hi], lte.FS), phase):
            start = lo + slot
            if start < mid < start + lte.SLOT:
                info = grant(rows, masks)
                if info is not None:
                    grants[start] = info
    return notch_dc(raw, lte.FS), grants


def burst_rows(x: np.ndarray, slot: int):
    """Hold one measured carrier offset and channel over at most ten data rows."""
    starts = slot + lte.SYM_START + lte.CP
    omega = _slot_cfo(x, starts)
    if omega is None:
        return None
    anchor = starts[3]
    ticks = np.arange(lte.N)

    def fft(t, offset):
        correction = np.exp(-1j * (omega + 2*np.pi*offset/lte.N) * (ticks + t - anchor))
        return np.fft.fftshift(np.fft.fft(x[t:t+lte.N] * correction))

    pilot = fft(anchor, 0)
    match = _pilot_channel(pilot, reference(np.arange(600) + .5))
    if match is None:
        return None
    offset, _ = match
    inverse = inverse_wide_channel(np.roll(pilot, -offset))
    rows = []
    for t in np.r_[starts[list(LATE)], lte.SLOT + starts[list(DATA_SYMBOLS)]]:
        if t + lte.N <= len(x):
            points = fft(t, offset)[lte.N//2 + WIDE_BINS] * inverse
            rows.append(DataRow(points, 0, False, 0.))
        else:
            rows.append(None)
    return rows


def analyze(path, fmt, sizes, seed=0x30000a18):
    masks = np.array(gold_bits(seed, 3840), dtype=np.uint8).reshape(2, 1920)
    signal, starts = verified_starts(path, fmt, masks)
    records = []
    for start, info in starts.items():
        rows = burst_rows(signal, start)
        if rows is None:
            continue
        for side, field in ((-1, 0), (1, 5)):
            mcs = int(info[field:field+5] @ [1, 2, 4, 8, 16])
            if mcs not in sizes:
                continue
            qm, tbs = sizes[mcs]
            metrics, observed = side_observations(rows, side, qm, seed, local_noise=True)
            margin = block_coverage(metrics, tbs, qm)
            record = dict(start=int(start), side=side, mcs=mcs, tbs=tbs, rows=observed, parts=[])
            records.append(record)
            payload = None
            if len(margin) == 1 and margin[0] >= 0:
                payload = decode_transport(metrics, tbs, qm, 0, n_ir=None, iterations=8).payload
            elif len(margin) > 1 and max(margin) >= 0:
                record['parts'], payload = erasure_fragments(metrics, tbs, qm)
            if payload and any(payload):
                record['payload'] = payload.hex()
    return dict(path=str(path), grants=len(starts), records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b', 'cf32'), default='ci16')
    parser.add_argument('--cp', type=Path, default=Path('work/fw/cp_RTOS.bin'))
    args = parser.parse_args()
    sizes = {mcs: (qm, tbs) for (sel, qm), rows in profile_sizes(args.cp, max_mcs=30).items()
             if sel == 2 for mcs, tbs in rows}
    for path in args.files:
        print(json.dumps(analyze(path, args.fmt, sizes)), flush=True)


if __name__ == '__main__':
    main()
