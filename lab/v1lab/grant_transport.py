"""Decode Vista transport from a verified control word and a single spectral side.

The first four data rows suffice for the verified MCS-0 packets. The longer
window is an explicit hypothesis for segmented video-sized blocks. It must
stay in one timing window and must not join separate snapshots.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import lte
from .codeword_checks import profile_sizes
from .codeword_map import LATE, WIDE_BINS, read_windows, resource_slots
from .control_allocation import MODEL, decode_word, fold, primary_bits
from .lte_transport import decode_transport, publish_payload, qam_llrs, recover_streams, segmentation
from .pilot_transport import DATA_SYMBOLS, _classify
from .vista_rx import CRC24A_POLY, CRC24B_POLY, crc24_ok, qam_demap, qam_symbol
from .vista_gold import gold_bits


@lru_cache(maxsize=3)
def gold_signs(seed: int, length: int) -> np.ndarray:
    return 1 - 2 * np.array(gold_bits(seed, length), dtype=np.int8)


def grant(rows, masks):
    copies = []
    for i in (0, 1):
        if i not in rows:
            continue
        word, agreement = fold(primary_bits(rows[i].points), masks[i])
        info, errors, crc = decode_word(np.roll(word, MODEL['symbol_word_roll'][i]))
        if agreement >= MODEL['min_positive_agreement'] and errors == crc == 0 and info[:29].any():
            copies.append(info)
    if not copies or any(not np.array_equal(x, copies[0]) for x in copies[1:]):
        return None
    return copies[0]


def side_observations(rows, side: int, qm: int, seed: int, *, local_noise=False) -> tuple[np.ndarray, int]:
    select = (WIDE_BINS * side > 0) & (WIDE_BINS * side <= 700)
    start = 0 if side == 1 else 500
    llrs = np.zeros((len(rows), 1200, qm))
    observed = 0
    for j, row in enumerate(rows):
        if row is None:
            continue
        z = row.points[select]
        if qm == 2 and j < 4:
            # Soft signs require no amplitude fit. Limit the weight of an edge fade.
            soft = 4 * np.column_stack((z.real, z.imag)).clip(-1.5, 1.5)
        else:
            fit = (abs(WIDE_BINS[select]) <= 550) & (np.arange(z.size) % 2 == 0)
            central = abs(WIDE_BINS[select]) <= 550
            gain = np.sqrt(np.mean(abs(z[fit]) ** 2))
            if not gain:
                continue
            z = z / gain
            train, order, held, scale = _classify(z[central], fit[central], True)
            if order != 1 << qm or max(train, held) > .04:
                continue
            z = z / scale
            if local_noise:
                nearest = qam_symbol(qam_demap(z, qm), qm)
                residual = np.pad(abs(z - nearest)**2, 12, mode='edge')
                noise = np.convolve(residual, np.ones(25)/25, mode='valid') + .0005
                soft = (qam_llrs(z, qm, 1.).reshape(-1, qm) / noise[:, None]).clip(-2500, 2500)
            else:
                soft = qam_llrs(z, qm, max(.01, held)).reshape(-1, qm).clip(-16, 16)
        llrs[j, start:start + z.size] = soft
        observed += 1
    return llrs.ravel() * gold_signs(seed, llrs.size), observed


def block_coverage(llrs, tbs, qm):
    """Check distinct rate-recovered observations before an expensive iterative decode."""
    blocks, filler = segmentation(tbs)
    low, extra = divmod(llrs.size // qm, len(blocks))
    offset = 0
    counts = []
    for i, k in enumerate(blocks):
        e = qm * (low + int(i >= len(blocks) - extra))
        nulls = filler if i == 0 else 0
        v = recover_streams(llrs[offset:offset+e], k, 0, nulls, 96*((k+35)//32))
        counts.append(int(np.count_nonzero(v)) - (k - nulls))
        offset += e
    return counts


def erasure_fragments(metrics, tbs, qm):
    """Retain only nonzero CRC24B blocks. Publish a TB only with its own CRC24A."""
    from .turbo_erasure import solve_block

    blocks, filler = segmentation(tbs)
    if len(blocks) == 1:
        raise ValueError('this comparison requires segmented transport')
    low, extra = divmod(metrics.size // qm, len(blocks))
    offset = 0
    fragments = []
    bits_by_block = []
    for i, k in enumerate(blocks):
        e = qm * (low + int(i >= len(blocks)-extra))
        nulls = filler if i == 0 else 0
        st = recover_streams(metrics[offset:offset+e], k, 0, nulls, 96*((k+35)//32))
        offset += e
        if np.count_nonzero(st[:, :k]) < k - nulls:
            continue
        bits = solve_block(st, nulls)
        if bits is not None and crc24_ok(bits, CRC24B_POLY) and bits[nulls:-24].any():
            part = bits[nulls:-24]
            bits_by_block.append(part)
            fragments.append(dict(index=i, hex=np.packbits(part).tobytes().hex(), length_bits=len(part)))
    payload = None
    if len(bits_by_block) == len(blocks):
        tb = np.concatenate(bits_by_block)
        if crc24_ok(tb, CRC24A_POLY):
            payload = np.packbits(tb[:-24]).tobytes()
    return fragments, payload


def analyze(path, fmt, seed, sizes, *, include_large=False, erasure=False):
    masks = np.array(gold_bits(seed, 3840), dtype=np.uint8).reshape(2, 1920)
    result = []
    for half, x, phase in read_windows(path, fmt):
        slots = dict(resource_slots(x, phase))
        for slot, rows in slots.items():
            info = grant(rows, masks)
            if info is None:
                continue
            for side, index in ((-1, 0), (1, 5)):
                mcs = int(info[index:index+5] @ [1, 2, 4, 8, 16])
                if mcs not in sizes:
                    continue
                qm, tbs = sizes[mcs]
                selected = [rows.get(i) for i in LATE]
                if tbs > 4 * 700 * qm or len(segmentation(tbs)[0]) > 1:
                    if not include_large:
                        continue
                    following = slots.get(slot + lte.SLOT, {})
                    selected.extend(following.get(i) for i in DATA_SYMBOLS)
                metrics, observed = side_observations(selected, side, qm, seed)
                margin = block_coverage(metrics, tbs, qm)
                record = dict(half=half, slot=slot, info=''.join(map(str, info)), side=side, mcs=mcs,
                              qm=qm, tbs=tbs, rv=0, rows=len(selected), observed=observed,
                              cb_evidence_minus_information=margin, decoded=False)
                if min(margin) >= 0:
                    decoded = decode_transport(metrics, tbs, qm, 0, n_ir=None, iterations=8)
                    record.update(decoded=True, crc24a=decoded.transport_crc, cb_crc24b=decoded.block_crc,
                                  cb_ones=decoded.block_ones)
                    if decoded.payload and any(decoded.payload):
                        record.update(payload_hex=decoded.payload.hex(),
                                      payload_sha256=hashlib.sha256(decoded.payload).hexdigest())
                if erasure and len(margin) > 1 and max(margin) >= 0:
                    weighted, _ = side_observations(selected, side, qm, seed, local_noise=True)
                    fragments, payload = erasure_fragments(weighted, tbs, qm)
                    record['crc24b_fragments'] = fragments
                    if payload is not None:
                        record.update(erasure_crc24a=True, payload_hex=payload.hex(),
                                      payload_sha256=hashlib.sha256(payload).hexdigest())
                result.append(record)
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), records=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--model', type=Path, default=Path('research/vista_control_v1.json'))
    parser.add_argument('--cp', type=Path, default=Path('work/fw/cp_RTOS.bin'))
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b', 'cf32'), default='ci16')
    parser.add_argument('--include-large', action='store_true')
    parser.add_argument('--erasure', action='store_true', help='also solve segmented blocks over GF(2)')
    parser.add_argument('--output-dir', type=Path, help='write each verified payload under its SHA-256')
    args = parser.parse_args()
    model = json.loads(args.model.read_text())
    if model['model'] != MODEL:
        raise ValueError('unsupported control model')
    sizes = {mcs: (qm, tbs) for (selector, qm), entries in profile_sizes(args.cp, max_mcs=30).items()
             if selector == 2 for mcs, tbs in entries}
    for path in args.files:
        report = analyze(path, args.fmt, int(model['gold_seed'], 16), sizes,
                         include_large=args.include_large or args.erasure, erasure=args.erasure)
        if args.output_dir is not None:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            for record in report['records']:
                if 'payload_hex' not in record:
                    continue
                payload = bytes.fromhex(record['payload_hex'])
                target = args.output_dir / (record['payload_sha256'] + '.bin')
                try:
                    publish_payload(target, payload)
                except FileExistsError:
                    if target.read_bytes() != payload:
                        raise
        print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
