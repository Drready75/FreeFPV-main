"""File-only upper8 producer/consumer, including independently constructed G3RX records."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
import shutil
import struct
import subprocess
import zlib

import pytest

from v1lab.data_plane import DataPlaneHeader, ProductKind, RecordFlags, ReplayChunk, S2ReplaySource


ARCHIVE = Path('work/g3-upper8-k5565lmp')
HEADER = DataPlaneHeader.size()
META = struct.Struct('<8BQIIII')
FLAGS = RecordFlags.REPLAY | RecordFlags.CRC_VALID
# CP-based native locator coordinates, not the Python pilot's FFT time.
GRANTS = {
    '01': [(12178, 22, 0, 63, 'c17d601290ffa18abcd67804fad1f4129248913118cd55b1fec27712669b715f'),
           (104338, 22, 0, 63, 'db467d9f416a35330eaaf7d72c73fa8d7f3d99995ff53fc0351ae9c7f0cf13c4')],
    '02': [(12121, 20, 0, 31, 'efdb309180f35389b43db99f04badbeb85491f6cc02a662970fc235556c33ee2'),
           (42842, 16, 2, 15, 'f24b6039bef8c68842ae55be24926ceb344467cbd7d184b7f7a75d221f10bc40'),
           (104281, 20, 2, 31, 'efdb309180f35389b43db99f04badbeb85491f6cc02a662970fc235556c33ee2')],
}


def run(*args, check=False):
    return subprocess.run(args, capture_output=True, check=check)


@pytest.fixture(scope='module')
def receiver(tmp_path_factory):
    if not shutil.which('cc') or not shutil.which('make'):
        pytest.skip('requires cc and make')
    out = tmp_path_factory.mktemp('native-packed')
    run('make', '-C', 'lab/native', f'OUT={out}', 'host', check=True)
    return out / 'vista_iq_replay_host'


def capture(name):
    path = ARCHIVE / f'{name}.iq'
    if not path.is_file():
        pytest.skip('requires archived upper-offset G3 IQ')
    return path


def export(exe, source, dest, *args, fmt='s2'):
    r = run(exe, '--upper8', '--fmt', fmt, *args, '--pack-llr', dest, source)
    assert not r.stdout
    return r


def records(path):
    wire = path.read_bytes()
    at = 0
    while at < len(wire):
        h = DataPlaneHeader.unpack(wire[at:at + HEADER])
        at += HEADER
        payload = wire[at:at + h.payload_bytes]
        ReplayChunk(h, payload).validate()
        yield h, META.unpack_from(payload), payload[META.size:]
        at += h.payload_bytes
    assert at == len(wire)


@pytest.mark.parametrize('name', ['01', '02'])
def test_raw_to_compact_to_checked_transport_and_mac(receiver, tmp_path, name):
    source, dest = capture(name), tmp_path / 'packed.g3rx'
    expected = GRANTS[name]
    assert export(receiver, source, dest).returncode == 0
    assert dest.stat().st_size == {'01': 36160, '02': 48240}[name]
    exported = list(records(dest))
    assert len(exported) == len(expected)
    previous = 0
    for i, ((h, meta, labels), (sample, mcs, rv, _, _)) in enumerate(zip(exported, expected)):
        assert h.kind == ProductKind.LLR_PACKED and h.flags == FLAGS
        assert (h.sequence, h.sample_index, h.stream_id, h.sample_rate_hz) == (i, sample, 0, 30720000)
        assert h.unit_count == 4 * len(labels) == 12000 * (4 if mcs == 16 else 6)
        assert meta == (1, 1, mcs, rv, 1, 0, 0, i == len(expected)-1, 0, source.stat().st_size//8,
                        zlib.crc32(h.pack()[:44]), previous, 0x3ff)
        previous = h.payload_crc32

    flat = run(receiver, '--upper8', '--fmt', 's2', '--mac', '--block-status', source, check=True)
    packed = run(receiver, '--read-llr', '--mac', '--block-status', dest, check=True)
    assert packed.stdout == flat.stdout
    assert b'acquisition continuity unknown' in packed.stderr
    blocks = [json.loads(s) for s in packed.stderr.splitlines() if s.startswith(b'{')]
    assert [(b['sample'], b['mcs'], b['rv'], b['crc24b_mask']) for b in blocks] == [g[:4] for g in expected]
    assert all(b['complete'] and b['side'] == 1 for b in blocks)
    packets = [p for p in map(json.loads, packed.stdout.splitlines()) if 'payload_hex' in p]
    assert all(p['crc24a'] and p['bytes'] == len(bytes.fromhex(p['payload_hex'])) for p in packets)
    assert [hashlib.sha256(bytes.fromhex(p['payload_hex'])).hexdigest() for p in packets] == [g[4] for g in expected]

    if name == '02':
        media = run(receiver, '--read-llr', '--media-record', '44774', dest, check=True)
        assert len(media.stdout) == 2530
        assert hashlib.sha256(media.stdout).hexdigest() == 'a8d3db328dfae383f2d547b3c55794f3d978cbc44746ad0d7dc414c61ca6909a'
        missing = run(receiver, '--read-llr', '--media-record', '44772', dest)
        assert missing.returncode == 1 and not missing.stdout
        # 44774 is already complete before the last retransmission. The
        # integrity check on the compact file must still suppress that output.
        last, _, _ = exported[-1]
        dest.write_bytes(dest.read_bytes()[:-(HEADER+last.payload_bytes)])
        truncated = run(receiver, '--read-llr', '--media-record', '44774', dest)
        assert truncated.returncode == 2 and not truncated.stdout


def test_second_pilot_recovers_additional_upper_grant(receiver, tmp_path):
    source = capture('02')
    args = ('--upper8', '--fmt', 's2', '--second-slot-pilot')
    reports = ('--mac', '--block-status')
    flat = run(receiver, *args, *reports, source, check=True)
    packed = tmp_path / 'second.g3rx'
    assert export(receiver, source, packed, '--second-slot-pilot').returncode == 0
    restored = run(receiver, '--read-llr', *reports, packed, check=True)
    assert flat.stdout == restored.stdout
    blocks = [json.loads(s) for s in flat.stderr.splitlines() if s.startswith(b'{')]
    assert [(b['sample'], b['mcs'], b['rv'], b['crc24b_mask']) for b in blocks] == [
        GRANTS['02'][0][:4], GRANTS['02'][1][:4], (73562, 17, 0, 31), GRANTS['02'][2][:4]]
    rows = list(map(json.loads, flat.stdout.splitlines()))
    packet, = [p for p in rows if p.get('crc24a') and p['sample'] == 73562]
    assert packet['bytes'] == 3142 and hashlib.sha256(bytes.fromhex(packet['payload_hex'])).hexdigest() == (
        '484e774e5ae4588ffc0fd5678a7952f65654abf8045a8034d44dcfdbbb69a699')
    fragment, = [p for p in rows if p.get('sequence') == 44775 and p.get('kind') == 'mac_fragment']
    assert (fragment['fragment'], fragment['final'], fragment['available']) == (1, True, 3085)
    missing = run(receiver, *args, '--media-record', '44775', source)
    assert missing.returncode == 1 and not missing.stdout

    # Neither the preceding nor the subsequent grant is needed. Destroying
    # the second pilot alone must prevent this path from publishing a TB.
    raw = source.read_bytes()
    window = bytearray(raw[73553*8:(73553+30720)*8])
    one = tmp_path / 'one.iq'
    one.write_bytes(window)
    result = run(receiver, *args, one, check=True)
    assert json.loads(result.stdout)['payload_hex'] == packet['payload_hex']
    pilot = 15360 + 6736
    window[pilot*8:(pilot+2048)*8] = bytes(2048*8)
    one.write_bytes(window)
    absent = run(receiver, *args, one)
    assert absent.returncode == 1 and not absent.stdout


def test_indexed_source_coordinates_and_bad_raw_tail(receiver, tmp_path):
    source, indexed = capture('01'), tmp_path / 'raw.g3rx'
    origin = (1 << 39) + 91
    raw_records = []
    for chunk in S2ReplaySource(source).chunks(4093):
        # Neither the starting index nor the number of raw records is a grant ordinal.
        h = replace(chunk.header, sequence=(1 << 33) + chunk.header.sequence, stream_id=42,
                    sample_index=origin + chunk.header.sample_index)
        raw_records.append(h.pack() + chunk.payload)
    indexed.write_bytes(b''.join(raw_records))
    dest, flat = tmp_path/'indexed-llrs', tmp_path/'flat-llrs'
    assert export(receiver, source, flat).returncode == 0
    assert export(receiver, indexed, dest, '--g3rx').returncode == 0
    a, b = list(records(dest)), list(records(flat))
    assert len(a) == len(b) == 2
    for (h, m, labels), (fh, _, flabels) in zip(a, b):
        assert h.stream_id == 42 and h.sequence == fh.sequence and h.sample_index == origin + fh.sample_index
        assert (m[4], m[5], m[6], m[8]) == (1, 1, 0, origin)
        assert labels == flabels
    indexed_result = run(receiver, '--read-llr', dest, check=True)
    assert indexed_result.stdout == run(receiver, '--read-llr', flat, check=True).stdout
    assert f'stream 42, sample offsets relative to {origin}'.encode() in indexed_result.stderr

    # Missing and explicitly discontinuous raw chunks invalidate all grants, including good prefixes.
    last = DataPlaneHeader.unpack(raw_records[-1][:HEADER])
    boundary = replace(last, flags=last.flags | RecordFlags.DISCONTINUITY)
    for bad_raw in (raw_records[:-2] + raw_records[-1:],
                    raw_records[:-1] + [boundary.pack() + raw_records[-1][HEADER:]]):
        indexed.write_bytes(b''.join(bad_raw))
        bad = tmp_path / 'bad-llrs'
        assert export(receiver, indexed, bad, '--g3rx').returncode == 2
        assert not bad.exists()


def seal(header, meta, labels):
    """Produce an independent valid outer envelope, including the protected header fields."""
    meta = list(meta)
    meta[10] = zlib.crc32(header.pack()[:44])
    payload = META.pack(*meta) + labels
    return replace(header, payload_crc32=zlib.crc32(payload)).pack() + payload


def test_wrong_code_block_with_valid_wire_and_block_crcs(receiver, tmp_path):
    source, dest = capture('01'), tmp_path / 'packed'
    assert export(receiver, source, dest).returncode == 0
    (h, meta, a), (_, _, b) = records(dest)
    # Replace one whole MCS-22 rate-matched block. All six CRC24Bs still pass.
    mixed = tmp_path / 'mixed'
    meta = list(meta)
    meta[7] = 1
    mixed.write_bytes(seal(h, meta, b[:3000] + a[3000:]))
    for args in ([], ['--media-record', '43546']):
        r = run(receiver, '--read-llr', '--block-status', *args, mixed)
        assert r.returncode == 1 and not r.stdout
        block = json.loads(r.stderr.splitlines()[0])
        assert block['crc24b_mask'] == 63 and not block['complete']


def test_producer_runs_without_transport_decoder(receiver, tmp_path):
    # Trap the FEC entry point at the call site; leave the real modulation and
    # segmentation table available to the control receiver and wire validator.
    source = capture('01')
    native = Path('lab/native')
    guard = tmp_path / 'guard.c'
    guard.write_text('#include <stdlib.h>\n#include "vista_turbo.h"\n'
                     '#define vista_decode_observed_rv(...) (exit(77), -1)\n'
                     '#include "vista_iq_replay.c"\n')
    guarded = tmp_path / 'guarded'
    sources = sorted(p for p in native.glob('vista_*.c') if p.name != 'vista_iq_replay.c')
    run('cc', '-O2', '-std=c11', '-I', native, guard, *sources, '-lm', '-lz', '-o', guarded, check=True)
    dest, window = tmp_path/'packed', tmp_path/'one-grant.iq'
    # Only a complete two-slot grant is present. Move the active word to lane 1.
    raw = source.read_bytes()[12170*8:(12170+30720)*8]
    window.write_bytes(b''.join(raw[i+4:i+8]+raw[i:i+4] for i in range(0, len(raw), 8)))
    assert export(guarded, window, dest, fmt='s2b').returncode == 0
    assert run(guarded, '--read-llr', dest).returncode == 77
    packet = json.loads(run(receiver, '--read-llr', dest, check=True).stdout)
    assert packet['sample'] == 0 and hashlib.sha256(bytes.fromhex(packet['payload_hex'])).hexdigest() == GRANTS['01'][0][4]


def test_incomplete_and_invalid_products_publish_no_prefix(receiver, tmp_path):
    # Three independently constructed, zero-evidence records also exercise the row erasure bitmap.
    units = 72000
    labels = bytes(units//4)
    base = DataPlaneHeader(ProductKind.LLR_PACKED, FLAGS, META.size+len(labels), 0, 0, 30720000, units)
    metadata = [1, 1, 22, 0, 1, 0, 0, 0, 0, 150000, 0, 0, 0]
    wire = []
    for i, sample in enumerate([11, 30800, 100000]):
        h = replace(base, sequence=i, sample_index=sample)
        metadata[7] = int(i == 2)
        metadata[11] = zlib.crc32(wire[-1][HEADER:]) if wire else 0
        wire.append(seal(h, metadata, labels))
    dest = tmp_path / 'packed'
    dest.write_bytes(b''.join(wire))
    empty = run(receiver, '--read-llr', '--block-status', dest)
    assert empty.returncode == 1 and not empty.stdout
    assert [json.loads(s)['crc24b_mask'] for s in empty.stderr.splitlines() if s.startswith(b'{')] == [0]*3

    prefix = b''.join(wire[:2])
    corrupt = [b'', prefix, prefix + wire[-1][:-1], b''.join(wire)+b'!', wire[0]+wire[2],
               wire[1]+wire[2], wire[0]*2+wire[2], prefix+wire[-1][:-1]+b'\xff']
    # Valid lengths/CRC, but unsupported fields, source change, gaps, or overflow.
    for bad_h in [replace(h, flags=FLAGS | RecordFlags.DISCONTINUITY), replace(h, unit_count=48000),
                  replace(h, kind=ProductKind.RAW_S2_REPLAY), replace(h, sequence=3), replace(h, stream_id=42),
                  replace(h, sample_rate_hz=15360000), replace(h, sample_index=100),
                  replace(h, sample_index=119281), replace(h, sample_index=2**64-1), replace(h, payload_bytes=2**32-1)]:
        corrupt.append(prefix + seal(bad_h, metadata, labels))
    for field, bad_value in [(0, 2), (1, 255), (2, 31), (3, 3), (4, 2), (5, 1), (6, 1),
                             (7, 0), (8, 2**64-1), (9, 150001), (11, 3), (12, 1024)]:
        bad_meta = metadata.copy()
        bad_meta[field] = bad_value
        corrupt.append(prefix + seal(h, bad_meta, labels))
    corrupt.append(prefix + seal(h, metadata, labels[:-1]+b'\x01'))  # nonzero label in erased row
    header_bitflip = bytearray(wire[-1])
    header_bitflip[24] ^= 1  # still an in-span sample; payload CRC intact
    corrupt.append(prefix + header_bitflip)
    for stream in corrupt:
        dest.write_bytes(stream)
        r = run(receiver, '--read-llr', '--block-status', '--mac', dest)
        # No FEC or diagnostics even for the first structurally valid records.
        assert r.returncode == 2 and not r.stdout and b'crc24b_mask' not in r.stderr
    with dest.open('wb') as f:
        f.truncate(16*1024*1024+1)
    assert run(receiver, '--read-llr', dest).returncode == 2


def test_no_compact_output_for_wrong_lane_truncation_or_overwrite(receiver, tmp_path):
    source, dest = capture('01'), tmp_path / 'packed'
    assert export(receiver, source, dest, fmt='s2b').returncode == 1
    assert not dest.exists()
    short = tmp_path / 'short.iq'
    short.write_bytes(source.read_bytes()[:30719*8])
    assert export(receiver, short, dest).returncode == 2 and not dest.exists()
    dest.write_bytes(b'previous run')
    assert export(receiver, source, dest).returncode == 2 and dest.read_bytes() == b'previous run'
