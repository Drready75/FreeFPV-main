"""Check a center or upper-offset IQ snapshot for a complete Vista MCS-22 burst.

A pass requires all six block CRCs and the transport CRC. Page-edge peaks
are acquisition diagnostics only; their absence cannot prove continuity.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
from scipy.signal import fftconvolve, firwin

from v1lab import iq, lte


def page_peaks(highpass, start, end, offset, step=512):
    first = ((max(start, 220)-offset+step-1)//step)*step + offset
    pages = np.arange(first, min(end, len(highpass)-220), step)
    if not pages.size:
        return []
    flank = np.arange(32, 220)
    floor = np.maximum(np.median(highpass[pages[:, None]-flank], axis=1),
                       np.median(highpass[pages[:, None]+flank], axis=1))
    peak = np.max(highpass[pages[:, None]+np.arange(-7, 8)], axis=1)
    ratios = peak / np.maximum(floor, 1e-12)
    return [{'sample': int(t), 'ratio': round(float(r), 2)} for t, r in zip(pages, ratios) if r > 8]


def check(path, binary, fmt='ci16', *, upper8=False):
    mode = '--upper8' if upper8 else '--grant-window'
    replay = subprocess.run([binary, '--fmt', fmt, mode, '--block-status', path], text=True, capture_output=True)
    if replay.returncode not in (0, 1):
        raise RuntimeError(replay.stderr.strip())
    packets = [json.loads(line) for line in replay.stdout.splitlines()]
    full = {(p['sample'], p['side']) for p in packets
            if p['mcs'] == 22 and p['crc24a'] and p['bytes'] == 4347}
    signal = iq.load(path, fmt)
    page_samples = 512 if fmt == 'ci16' else 256  # 2,048 file bytes
    highpass = abs(fftconvolve(signal, firwin(129, .84, pass_zero=False), 'same'))
    grants = []
    for line in replay.stderr.splitlines():
        if not line.startswith('{'):
            continue
        block = json.loads(line)
        if block['mcs'] != 22:
            continue
        slot = block['sample']
        end = slot + 2*lte.SLOT
        start = slot + int(lte.SYM_START[2] + lte.CP[2])
        grants.append(dict(**block, whole_window=end <= len(signal),
                           page_peaks=page_peaks(highpass, start, end, 0, page_samples),
                           half_page_controls=page_peaks(highpass, start, end, page_samples//2, page_samples),
                           accepted=end <= len(signal) and block['crc24b_mask'] == 63 and (slot, block['side']) in full))
    return {'path': str(path), 'format': fmt, 'samples_per_lane': len(signal), 'receiver_offset_mhz': 8 if upper8 else 0,
            'freshness_verified': False, 'producer_continuity_verified': False,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'grants': grants}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b'), default='ci16')
    parser.add_argument('--upper8', action='store_true', help='G3 receiver tuned 8 MHz above the Vista channel center')
    parser.add_argument('--binary', type=Path, default=Path('work/native-vista/vista_iq_replay_host'))
    args = parser.parse_args()
    result = check(args.snapshot, args.binary, args.fmt, upper8=args.upper8)
    print(json.dumps(result))
    raise SystemExit(0 if any(r['accepted'] for r in result['grants']) else 1)


if __name__ == '__main__':
    main()
