"""Check one normal V1 frame in an independently known clear, single-session snapshot.

Use one inspect_vista_media report (--source-order --output-dir DIR) and its
SHA-named complete record bodies. The report must describe the clear bytes;
substituting transformed files under a protected snapshot's hashes is invalid.
Do not include the stock ring's local eight-byte prefix in a MAC record body.
"""
import argparse
import json
from pathlib import Path
import re

from lab.scripts.inspect_vista_media import FRAME_TAGS, record_layout


def verify_clear_frame(snapshot, directory, sequences=None):
    """Check the inclusive record range (default: the entire snapshot) in the supplied order."""
    if not snapshot['path'] or not re.fullmatch('[0-9a-f]{64}', snapshot['sha256']):
        raise ValueError('missing snapshot identity')
    records = snapshot['records']
    numbers = [r['sequence'] for r in records]
    if any(type(n) is not int or not 0 <= n <= 65535 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError('invalid or repeated MAC sequence in snapshot')
    if sequences is not None:
        first, last = sequences
        records = records[numbers.index(first):numbers.index(last) + 1]
    if not records:
        raise ValueError('empty or reversed frame range')

    length = byte_sum = 0
    for index, (seq, body) in enumerate(clear_records(records, directory)):
        # V1 0x10135694/0x10135744: consume the optional PGIO header.
        tagged = body[:1] in FRAME_TAGS
        if tagged != (index == 0):
            raise ValueError(f'missing initial tag or additional frame start at {seq}')
        if tagged:
            tag = body[:1].decode('ascii')
            frame_counter = int.from_bytes(body[1:4], 'little')
            body = body[8:]
        # 0x10135800/0x1013588c: last byte zero marks an eight-byte trailer.
        # A MAC final-fragment flag ends a record, not necessarily the frame.
        terminal = body[-1] == 0
        if terminal != (index == len(records) - 1):
            raise ValueError(f'missing or premature frame trailer at {seq}')
        if terminal:
            declared_sum = int.from_bytes(body[-8:-4], 'little')
            declared_length = int.from_bytes(body[-4:-1], 'little')
            body = body[:-8]
        # Normal clear record predicate at 0x101359ac (also 0x10135abc/0x10135df0).
        if len(body) < 5 or not body.startswith(b'\x00\x00\x00\x01') or body[4] & 0xe0 != 0x60:
            raise ValueError(f'invalid normal clear media prefix at {seq}')
        length += len(body)
        byte_sum += sum(body)

    # 0x10133cc8 resets both accumulators on the tag; 0x10133e28 compares both.
    if (length, byte_sum) != (declared_length, declared_sum):
        raise ValueError(f'frame length/sum {length}/{byte_sum} differs from trailer {declared_length}/{declared_sum}')
    return dict(source=snapshot['path'], source_sha256=snapshot['sha256'], tag=tag, frame_counter24=frame_counter,
                first_sequence=records[0]['sequence'], last_sequence=seq, records=len(records),
                verified_frame_bytes=length, verified_byte_sum=byte_sum)


def clear_records(records, directory):
    """Read only digest-bound complete records and require an unambiguous observation order."""
    previous_end = []
    for index, record in enumerate(records):
        seq = record['sequence']
        if record['complete_record'] is not True:
            raise ValueError(f'incomplete record {seq}: {record.get("reason", "no completion evidence")}')
        sources = record['sources']
        fragments = record['fragments']
        if (not 1 <= len(fragments) <= 128 or fragments != list(range(len(fragments))) or
                set(fragments) != {s['fragment'] for s in sources}):
            raise ValueError(f'missing fragment evidence for {seq}')
        if any(b['sample'] < a['sample'] for a, b in zip(sources, sources[1:])):
            raise ValueError('out-of-order source observations')
        # Only late identical retransmissions may overlap the next record.
        # The MAC assembler has already refused conflicting copies.
        first_copies = {}
        for source in sources:
            first_copies.setdefault(source['fragment'], source)
        if previous_end:
            if seq != (records[index - 1]['sequence'] + 1) % 65536:
                raise ValueError(f'nonconsecutive MAC sequence at {seq}')
            start = sources[0]['sample']
            if previous_end[0]['sample'] > start:
                raise ValueError('overlapping records or records out of source order')
            if previous_end[0]['sample'] == start:
                # Never guess an order between simultaneous allocations. Within
                # one TB the observed MAC header offsets give the original order.
                at_start = [s for s in first_copies.values() if s['sample'] == start]
                if any((a['side'], a['mcs']) != (b['side'], b['mcs']) or
                       not 0 < a.get('header_offset', 0) < b.get('header_offset', 0)
                       for a in previous_end for b in at_start):
                    raise ValueError('ambiguous record order within grant')
        end = max(s['sample'] for s in first_copies.values())
        previous_end = [s for s in first_copies.values() if s['sample'] == end]

        layout = record['layout']
        digest = layout['sha256']
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError(f'invalid record digest at {seq}')
        body = (directory / (digest + '.bin')).read_bytes()
        actual = record_layout(body, seq)
        if actual != layout:
            raise ValueError(f'record {seq} differs from snapshot')
        if actual.get('prefix') != 'Annex-B':
            raise ValueError(f'no unambiguous clear prefix at {seq}')
        yield seq, body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clear-snapshot', type=Path, required=True, help='one report object from a known clear source')
    parser.add_argument('--sequences', nargs=2, type=int, metavar=('FIRST', 'LAST'), help='inclusive MAC sequence range')
    parser.add_argument('record_directory', type=Path)
    args = parser.parse_args()
    try:
        snapshot = json.loads(args.clear_snapshot.read_bytes())
        result = verify_clear_frame(snapshot, args.record_directory, args.sequences)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.exit(1, f'frame not verified: {exc}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
