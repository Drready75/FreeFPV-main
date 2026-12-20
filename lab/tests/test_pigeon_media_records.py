import hashlib
import struct

import pytest

from lab.scripts.inspect_vista_media import REVERSE, channel_records, record_layout


def fragment(sample, sequence, index, final, body):
    header = struct.pack('<HHBB', len(body), sequence, index | (128 if final else 0), 1)
    packet = (b'\0'+header+body).translate(REVERSE)
    identity = dict(sample=sample, side=1, mcs=16)
    return [dict(**identity, crc24a=True, bytes=len(packet), payload_hex=packet.hex()),
            dict(**identity, kind='mac_fragment', header_offset=1, channel=1, sequence=sequence,
                 fragment=index, final=final, declared=len(body), available=len(body), transport_verified=True)]


def assemble(*parts):
    blocks = {(part[0]['sample'],1,16): dict(complete=True, blocks=4, crc24b_mask=15) for part in parts}
    return list(channel_records([row for part in parts for row in part], blocks))


def test_reassembly_accepts_out_of_order_and_identical_retransmissions():
    (record, body), = assemble(fragment(100, 5, 1, True, b'c'), fragment(200, 5, 0, False, b'ab'),
                               fragment(300, 5, 1, True, b'c'))
    assert body == b'abc' and record['layout']['sha256'] == hashlib.sha256(body).hexdigest()


def test_reassembly_rejects_conflicts_gaps_and_inconsistent_end():
    first = fragment(100, 5, 0, False, b'a')
    for other, reason in [(fragment(200, 5, 0, False, b'b'), 'conflicting copies'),
                          (fragment(200, 5, 2, True, b'c'), 'missing fragment'),
                          (fragment(200, 5, 1, False, b'b'), 'no final fragment')]:
        (record, body), = assemble(first, other)
        assert body is None and record['reason'] == reason
    (record, body), = assemble(fragment(100,5,0,True,b'a'), fragment(200,5,1,True,b'b'))
    assert body is None and record['reason'] == 'inconsistent final fragment'


def test_requires_block_checks_and_mac_header_agreement():
    records = fragment(100, 5, 0, True, b'example')
    with pytest.raises(ValueError, match='block evidence'):
        list(channel_records(records, {}))
    records[1]['sequence'] += 1
    with pytest.raises(ValueError, match='MAC output'):
        assemble(records)


@pytest.mark.parametrize('header',[b'', b'G\x01\0\0\0\0\0\0'])
def test_frame_length_and_sum_respect_the_processed_boundary(header):
    prefix = header + b'\x00\x01\x02\x03'
    footer = struct.pack('<II', 12345, 500)
    for n in (18, 20, 24):
        body = prefix + bytes(n-8) + footer
        layout = record_layout(body, 513)
        assert (layout['counter24'], layout['processed_bytes']) == (0x030201, 16)
        assert ('frame_tag' in layout) == bool(header)
        if n == 18:
            assert 'frame_tail_candidate' not in layout
        else:
            tail = layout['frame_tail_candidate']
            assert tail['declared_frame_bytes'] == 500 and not tail['frame_sum_verified']
            assert tail['bytes_in_this_record'] == n+4-8
            assert ('declared_byte_sum' in tail) == (n == 24)
    assert 'counter24' not in record_layout(body, 514)


@pytest.mark.parametrize('tag', [b'', b'P'+bytes(7)])
def test_counter_can_coincide_with_annex_b_at_sequence_wrap(tag):
    prefix = tag + bytes.fromhex('00000001')
    assert record_layout(prefix + bytes(16), 0)['prefix'] == 'ambiguous start code and counter'
    assert record_layout(prefix + bytes(15), 0)['prefix'] == 'Annex-B'
    assert record_layout(prefix + bytes(16), 1)['prefix'] == 'Annex-B'
