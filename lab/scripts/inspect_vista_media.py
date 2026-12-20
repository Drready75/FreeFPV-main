"""Inspect channel-1 records from CRC-verified packets in one Vista IQ snapshot at a time."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

from v1lab.lte_transport import publish_payload

REVERSE = bytes(int(f'{i:08b}'[::-1], 2) for i in range(256))
FRAME_TAGS = (b'P', b'G', b'I', b'O')


def record_layout(body, sequence):
    """Describe the counter form observed on RF. Never treat protected bytes as a clear frame."""
    result = {'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
    tagged = body[:1] in FRAME_TAGS
    prefix = 8 if tagged else 0
    if len(body) < prefix + 4:
        return result
    data_offset = prefix + 4
    aligned = (len(body) - data_offset) // 16 * 16
    if body[prefix:prefix+4] == b'\0\0\0\1':
        # At sequence zero the LE counter 0x010000 looks exactly like a start code.
        result['prefix'] = 'ambiguous start code and counter' if sequence == 0 and aligned else 'Annex-B'
        return result
    if body[prefix] != 0 or int.from_bytes(body[prefix+1:prefix+3], 'little') != sequence:
        return result
    if not aligned:  # The stock path does not write a counter for a sub-block record.
        return result
    clear_tail = len(body) - data_offset - aligned
    result.update(prefix='sequence-matched counter', counter24=int.from_bytes(body[prefix+1:data_offset], 'little'),
                  processed_offset=data_offset, processed_bytes=aligned, unprocessed_suffix_bytes=clear_tail)
    if tagged:
        result.update(frame_tag=chr(body[0]), frame_counter24=int.from_bytes(body[1:4], 'little'))
    # The zero marker and all three length bytes must be outside the transformed span.
    if clear_tail < 4 or body[-1] != 0:
        return result
    frame_bytes = int.from_bytes(body[-4:-1], 'little')
    contribution = len(body) - prefix - 8  # The counter replaces three bytes of a four-byte start code.
    if contribution > frame_bytes or frame_bytes == 0:
        return result
    tail = {'declared_frame_bytes': frame_bytes, 'bytes_in_this_record': contribution,
            'bytes_outside_this_record': frame_bytes-contribution, 'frame_sum_verified': False}
    if clear_tail >= 8:
        byte_sum = int.from_bytes(body[-8:-4], 'little')
        if byte_sum > frame_bytes*255:
            return result
        tail['declared_byte_sum'] = byte_sum
    result['frame_tail_candidate'] = tail
    return result


def channel_records(messages, block_reports, *, source_order=False):
    """Group verified fragments by MAC sequence within this snapshot."""
    packets = {}
    for p in messages:
        if p.get('crc24a') is not True:
            continue
        key = p['sample'], p['side'], p['mcs']
        block = block_reports.get(key)
        # All supported MCS >= 6 are segmented in the verified selector-2 profile.
        if p['mcs'] >= 6 and (not block or not block['complete'] or
                              block['crc24b_mask'] != (1 << block['blocks']) - 1):
            raise ValueError('segmented payload lacks complete block evidence')
        raw = bytes.fromhex(p['payload_hex'])
        if not raw or len(raw) != p['bytes'] or key in packets:
            raise ValueError('ambiguous packet or incorrect transport length')
        packets[key] = raw.translate(REVERSE)

    streams = {}
    for h in messages:
        if h.get('kind') != 'mac_fragment' or h['channel'] != 1 or not h['transport_verified']:
            continue
        key = h['sample'], h['side'], h['mcs']
        data = packets[key]
        pos = h['header_offset']
        if pos < 1 or pos+6 > len(data):
            raise ValueError('MAC header outside verified packet')
        length, seq, flags, channel = struct.unpack_from('<HHBB', data, pos)
        length &= 0x3fff
        index = flags & 127
        final = bool(flags & 128)
        if (seq, index, final, channel & 7, length, length) != (
                h['sequence'], h['fragment'], h['final'], h['channel'], h['declared'], h['available']):
            raise ValueError('MAC output does not match transport bytes')
        value = data[pos+6:pos+6+length]
        if not length or len(value) != length:
            raise ValueError('incomplete MAC record inside verified transport')
        values, sources = streams.setdefault(seq, ({}, []))
        source = dict(sample=key[0], side=key[1], mcs=key[2], fragment=index)
        if source_order:
            source['header_offset'] = pos
        sources.append(source)
        values.setdefault(index, set()).add((final, value))

    for seq, (values, sources) in (streams.items() if source_order else sorted(streams.items())):
        indices = sorted(values)
        summary = dict(sequence=seq, fragments=indices, sources=sources, complete_record=False)
        if any(len(copies) != 1 for copies in values.values()):
            summary['reason'] = 'conflicting copies'
        else:
            pieces = {i: next(iter(values[i])) for i in indices}
            ends = [i for i in indices if pieces[i][0]]
            if not ends:
                summary['reason'] = 'no final fragment'
            elif ends != [indices[-1]]:
                summary['reason'] = 'inconsistent final fragment'
            elif indices != list(range(ends[0]+1)):
                summary['reason'] = 'missing fragment'
            else:
                body = b''.join(pieces[i][1] for i in indices)
                summary.update(complete_record=True, layout=record_layout(body, seq))
                yield summary, body
                continue
        yield summary, None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshots', type=Path, nargs='+')
    p.add_argument('--upper8', action='store_true')
    p.add_argument('--second-slot-pilot', action='store_true', help='use the second pilot for the entire two-slot grant')
    p.add_argument('--g3rx', action='store_true', help='require one contiguous span of indexed raw S2 replay records')
    p.add_argument('--grant-rv', action='store_true', help='use the RV2 grant-bit hypothesis on center captures')
    p.add_argument('--fmt', choices=('s2', 's2b', 'ci16'), required=True)
    p.add_argument('--binary', type=Path, default=Path('work/native-vista/vista_iq_replay_host'))
    p.add_argument('--output-dir', type=Path, help='save complete MAC records by SHA-256')
    p.add_argument('--source-order', action='store_true', help='keep records in first-seen order and include MAC header offsets')
    args = p.parse_args()
    for path in args.snapshots:
        mode = '--upper8' if args.upper8 else '--grant-window'
        flags = ['--grant-rv'] if args.grant_rv else []
        if args.second_slot_pilot:
            flags.append('--second-slot-pilot')
        if args.g3rx:
            flags.append('--g3rx')
        run = subprocess.run([args.binary, mode, *flags, '--fmt', args.fmt, '--mac', '--block-status', path],
                             capture_output=True, text=True)
        if run.returncode not in (0, 1):
            raise RuntimeError(run.stderr)
        messages = [json.loads(s) for s in run.stdout.splitlines()]
        checks = [json.loads(s) for s in run.stderr.splitlines() if s.startswith('{')]
        blocks = {(b['sample'], b['side'], b['mcs']): b for b in checks}
        records = []
        for summary, body in channel_records(messages, blocks, source_order=args.source_order):
            records.append(summary)
            if body is not None and args.output_dir:
                args.output_dir.mkdir(parents=True, exist_ok=True)
                out = args.output_dir / (summary['layout']['sha256'] + '.bin')
                try:
                    publish_payload(out, body)
                except FileExistsError:
                    if out.read_bytes() != body:
                        raise ValueError(f'output differs: {out}')
        print(json.dumps(dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), records=records)))


if __name__ == '__main__':
    main()
