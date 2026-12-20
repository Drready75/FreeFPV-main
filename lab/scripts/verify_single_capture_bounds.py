"""Verify the four-grant 03_pair05 candidate and the separate 02 media bound.

Run from the repository root with PYTHONPATH=.:lab. Requires the local host
receiver (make -C lab/native host). Prints metadata and measurements as JSON.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.signal import correlate, fftconvolve, firwin

from lab.scripts.check_mcs22_snapshot import page_peaks
from lab.scripts.inspect_vista_media import channel_records
from v1lab import iq, lte
from v1lab.probe import notch_dc


CENTER = Path('work/g3-vista-heldbatch01-accepted-20261211T000638Z/03_pair05.iq')
UPPER = Path('work/g3-upper8-k5565lmp/02.iq')
GRANTS = Path('work/grant-tb-v1-accepted.jsonl')
GRIDS = Path('work/control-guided-windows-v1.npz')
MEDIA = UPPER.with_name('physical-g3-media-rv.json')
BINARY = Path('work/native-vista/vista_iq_replay_host')
PINS = {
    CENTER: 'acc6f4750e916d4d8c79cff7673a1c94615bc5477fcbab66c93b975f4135cefc',
    UPPER: '4e3af6c3d6c52588e75b8b9ef5b1f9d77a6a2ae515e04fc570de9ecffed17d3d',
    GRANTS: '1b105bf3d8ca546d148f86ffa87dd0cb3c856c58d4dd59e1b585fc67c3e2837a',
    GRIDS: '7a79852c0905bc1ed66d3eb558a3939abadb77eaf5a236cd9e38644d581cf4fc',
    MEDIA: '996ac74d486d0bcd2bf777df485c025d7dd1fe4dc867c69eed2e80b5d231d6f5',
}
GRANT_WORDS = 2 * lte.SLOT
CP_OFFSET, CP_WORDS = 24, 112


def replay(path, fmt, *options):
    args = [str(BINARY), '--fmt', fmt, '--block-status', *options, str(path)]
    run = subprocess.run(args, capture_output=True, text=True)
    summary = re.search(r'^verified grants: (\d+); complete nonzero packets: (\d+)$', run.stderr, re.M)
    if run.returncode not in (0, 1) or not summary:
        raise RuntimeError(f'{path} ({fmt}): {run.stderr[-1000:]}')
    messages = [json.loads(line) for line in run.stdout.splitlines()]
    blocks = [json.loads(line) for line in run.stderr.splitlines() if line.startswith('{')]
    return messages, blocks, dict(verified_controls=int(summary[1]), complete_packets=int(summary[2]))


def reference_search(x, norms, source, expected):
    """Normalized, mean-subtracted complex correlation at every serial-word start."""
    query = x[source:source+CP_WORDS]
    query = query - query.mean()
    # The zero-mean query removes the candidate mean from the numerator too.
    numerator = abs(correlate(x, query, mode='valid', method='fft'))
    denominator = norms * np.linalg.norm(query)
    scores = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator > 0)
    scores[max(0, source-CP_WORDS):source+CP_WORDS+1] = -1
    best = int(np.argmax(scores))
    return dict(query_start=source, expected_start=expected, at_expected=round(float(scores[expected]), 6),
                best_other_start=best, best_other_score=round(float(scores[best]), 6))


def examined_symbol(x, norms, start, index):
    slot, symbol = divmod(index, len(lte.CP))
    cp = start + slot*lte.SLOT + int(lte.SYM_START[symbol])
    prefix = cp + CP_OFFSET
    tail = prefix + lte.N
    return dict(slot_in_grant=slot, symbol_in_slot=symbol, cp_start=cp, cp_length=int(lte.CP[symbol]),
                prefix_to_tail=reference_search(x, norms, prefix, tail),
                tail_to_prefix=reference_search(x, norms, tail, prefix))


def cp_checks(raw, windows):
    high = abs(fftconvolve(raw, firwin(129, .84, pass_zero=False), 'same'))
    x = notch_dc(raw, lte.FS).astype(np.complex128)
    sums = np.r_[0j, np.cumsum(x)]
    energy = np.r_[0., np.cumsum(abs(x)**2)]
    # ||w-mean(w)||² = sum(|w|²) - |sum(w)|² / length, for every candidate.
    norms = np.sqrt(np.maximum(0., energy[CP_WORDS:] - energy[:-CP_WORDS] -
                               abs(sums[CP_WORDS:] - sums[:-CP_WORDS])**2 / CP_WORDS))
    checks = []
    # These are the previously identified boundaries/symbols, not a search for
    # the weakest adjacent pair in the file. Index 7 is symbol 0 of slot 1.
    for grant, index, boundary in [(1, 7, 128512), (3, 8, 193024)]:
        archive, native = windows[grant]['archive_window'], windows[grant]['native_window']
        peaks = page_peaks(high, *archive, offset=0)
        peak, = [p for p in peaks if p['sample'] == boundary]
        before, crossing, after = [examined_symbol(x, norms, archive[0], j) for j in (index-1, index, index+1)]
        ref = crossing['prefix_to_tail']
        inside = all(lo <= boundary < hi for lo, hi in (archive, native))
        between = ref['query_start'] + CP_WORDS <= boundary <= ref['expected_start']
        if not (inside and between and ref['at_expected'] < .11):
            raise ValueError(f'crossing at {boundary} does not reproduce')
        for direction in ('prefix_to_tail', 'tail_to_prefix'):
            if crossing[direction]['best_other_score'] >= .55:
                raise ValueError(f'unexpected reference match at {boundary}')
            for neighbor in (before, after):
                r = neighbor[direction]
                if r['best_other_start'] != r['expected_start'] or r['at_expected'] <= .995:
                    raise ValueError(f'neighbor control failed at {boundary}')
        checks.append(dict(grant_number=grant+1, page_boundary_ci16_word=boundary, byte_offset=4*boundary,
                           page_peak_to_flank_ratio=peak['ratio'], inside_both_grant_windows=inside,
                           between_reference_windows=between, before=before, crossing=crossing, after=after))
    return checks


def center_result():
    raw = iq.load(CENTER, 'ci16')
    _, blocks, serial = replay(CENTER, 'ci16', '--grant-window', '--grant-rv')
    if serial != dict(verified_controls=4, complete_packets=0) or len(blocks) != 8:
        raise ValueError(f'unexpected serial replay: {serial}')
    with GRANTS.open() as stream:
        source, = (d for d in map(json.loads, stream) if d['path'] == str(CENTER))
    if source['sha256'] != PINS[CENTER]:
        raise ValueError('grant manifest refers to different IQ')
    windows = []
    with np.load(GRIDS, allow_pickle=False) as archive:
        tags, bins = archive['tags'], archive['bins']
        selected = tags['file'] == str(CENTER)
        grids = archive['grids'][selected]
        for tag, fields, grid in zip(tags[selected], archive['fields'][selected], grids, strict=True):
            half, slot = str(tag['half']), int(tag['slot'])
            start = slot + (len(raw)//2 if half == 'last' else 0)
            records = [r for r in source['records'] if (r['half'], r['slot']) == (half, slot)]
            allocations = []
            for side, field_offset in [(-1, 0), (1, 5)]:
                r, = [r for r in records if r['side'] == side]
                block, = [b for b in blocks if b['side'] == side and abs(b['sample']-start) <= 3]
                mcs = int(fields[field_offset:field_offset+5] @ [1, 2, 4, 8, 16])
                if mcs != r['mcs'] or mcs != block['mcs'] or r['info'] != ''.join(map(str, fields)):
                    raise ValueError(f'control mismatch at {start}, side {side}')
                allocations.append(dict(side=side, mcs=mcs, tbs_bits=r['tbs'], gross_bytes=r['tbs']//8,
                                        manifest_accepted_data_rows=r['observed'], native=block))
            native, = {a['native']['sample'] for a in allocations}
            windows.append(dict(archive_half=half, half_relative_start=slot,
                                archive_window=[start, start+GRANT_WORDS], native_window=[native, native+GRANT_WORDS],
                                grid_all_zero_row_indices=np.flatnonzero(~np.any(grid, axis=1)).tolist(),
                                allocations=allocations, gross_bytes=sum(a['gross_bytes'] for a in allocations)))
    windows.sort(key=lambda w: w['archive_window'][0])
    gross = sum(w['gross_bytes'] for w in windows)
    if len(windows) != 4 or gross != 32030:
        raise ValueError(f'unexpected four-grant capacity: {gross}')
    by_format = {'ci16': serial}
    for fmt in ('s2', 's2b'):
        _, _, by_format[fmt] = replay(CENTER, fmt, '--grant-window', '--grant-rv')
        if by_format[fmt] != dict(verified_controls=0, complete_packets=0):
            raise ValueError(f'unexpected paired-lane result for {fmt}: {by_format[fmt]}')
    return dict(source=str(CENTER), ci16_words=len(raw), paired_sample_times=len(raw)//2,
                coordinates='Zero-based serial ci16 words; windows are half-open. s2/s2b instead select '
                            'even/odd words in 8-byte paired frames at the same tuning.',
                replay_by_format=by_format, grants=windows, gross_scheduled_transport_bytes=gross,
                gross_assumptions='Both sides; all scheduled TBs new. Includes MAC overhead. Not received bytes.',
                stored_grid=dict(shape_for_this_file=list(grids.shape), bin_min=int(bins.min()), bin_max=int(bins.max()),
                                 negative_tones=int(np.count_nonzero(bins < 0)), positive_tones=int(np.count_nonzero(bins > 0))),
                center_erasure_model='Per allocation: at most 700 tones per accepted data row out of 1200; '
                                     '500 other positions have zero likelihood. Rejected rows contribute none. '
                                     'The 760 stored bins per side are a grid extent, not a physical RF cutoff.',
                cp_reference=f'20 kHz DC notch, {CP_WORDS} words at CP+{CP_OFFSET}, tail lag {lte.N}. '
                             'Absolute mean-subtracted complex correlation normalized by both window norms. '
                             'Search all serial starts except within ±112 words of the query.',
                cp_checks=cp_checks(raw, windows), producer_continuity_verified=False,
                interpretation='The selected prefixes are impaired in the serial view. This does not prove a '
                               'physical sample drop, its duration, or continuous acquisition under either layout.')


def media_result():
    messages, blocks, summary = replay(UPPER, 's2', '--upper8', '--mac')
    by_key = {(b['sample'], b['side'], b['mcs']): b for b in blocks}
    reports = [report for report, _ in channel_records(messages, by_key)]
    packets = []
    for p in messages:
        if p.get('crc24a') is True:
            b = by_key[p['sample'], p['side'], p['mcs']]
            packets.append(dict(sample=p['sample'], mcs=p['mcs'], rv=b['rv'], bytes=p['bytes'],
                                sha256=hashlib.sha256(bytes.fromhex(p['payload_hex'])).hexdigest(),
                                block_crc24b_mask=b['crc24b_mask'], crc24a=True))
    physical = json.loads(MEDIA.read_text())
    if physical['input_sha256'] != PINS[UPPER] or packets != physical['packets'] or reports != physical['media']:
        raise ValueError('media replay differs from pinned over-the-air payloads in physical G3 replay receipt')

    # channel_records validated each MAC header and compared (final flag, bytes)
    # across copies. Include even incomplete records, once per fragment identity.
    fragments = {}
    for m in messages:
        if m.get('kind') == 'mac_fragment' and m['channel'] == 1 and m['transport_verified']:
            key = m['sequence'], m['fragment']
            part = fragments.setdefault(key, dict(sequence=key[0], fragment=key[1], bytes=m['available'], samples=[]))
            part['samples'].append(m['sample'])
    tail_record, = [r for r in reports if r['complete_record']]
    layout = tail_record['layout']
    tail = layout['frame_tail_candidate']
    trailer_bytes = layout['bytes'] - tail['bytes_in_this_record']  # untagged record 44774
    unique = sum(part['bytes'] for part in fragments.values())
    upper = unique - trailer_bytes
    missing = tail['declared_frame_bytes'] - upper
    if (unique, trailer_bytes, upper, missing) != (5167, 8, 5159, 24318):
        raise ValueError('verified fragment bound changed')
    return dict(source=str(UPPER), format='s2 lane 0, upper allocation', producer_continuity_verified=False,
                replay=summary, packets=packets,
                unique_channel1_fragments=[fragments[k] for k in sorted(fragments)], unique_channel1_bytes=unique,
                tail_record=tail_record['sequence'], tail_record_sha256=layout['sha256'], trailer_bytes=trailer_bytes,
                declared_frame_bytes=tail['declared_frame_bytes'], frame_sum_verified=tail['frame_sum_verified'],
                max_frame_bytes_in_verified_fragments=upper, min_frame_bytes_outside_verified_fragments=missing,
                assumption='Credit every unique channel-1 byte other than the known trailer to this frame, '
                           'including both incomplete records. Applies only to the verified transports in this file.')


if __name__ == '__main__':
    for path, expected in PINS.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'SHA-256 mismatch: {path}')
    receipt = dict(input_sha256={str(p): h for p, h in PINS.items()},
                   host_receiver_sha256=hashlib.sha256(BINARY.read_bytes()).hexdigest(),
                   center=center_result(), upper=media_result())
    print(json.dumps(receipt, indent=2, allow_nan=False))
