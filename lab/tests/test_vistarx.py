"""Host-only integration through the normal VistaRX CLI."""
import ctypes as ct
from dataclasses import replace
import json
import os
import shutil
import struct
import subprocess
import zlib

import numpy as np
import pytest

from lab.scripts.inspect_vista_media import REVERSE
from lab.tests.test_native_packed_llr import FLAGS, META, capture, export, receiver as legacy_receiver, run, seal
from v1lab.data_plane import DataPlaneHeader, ProductKind, S2ReplaySource


@pytest.fixture(scope='module')
def vistarx(tmp_path_factory):
    if not shutil.which('make') or not shutil.which('cc'):
        pytest.skip('requires make and a host C compiler')
    out = tmp_path_factory.mktemp('vistarx')
    run('make', '-C', 'lab/native', f'OUT={out}', 'vistarx-host', check=True)
    return out / 'vistarx_host'


def events(result):
    # Parse every stdout line: the replay CLI publishes diagnostics, not media bytes.
    return [json.loads(line) for line in result.stdout.splitlines()]


def test_live_has_no_internal_source(vistarx):
    result = run(vistarx, 'live')
    assert result.returncode == 3
    status, = events(result)
    assert (status['mode'], status['status'], status['clear_frames']) == ('live', 'no_internal_source', 0)


def check_archived_replay(rows, origin):
    transports = [r for r in rows if r['event'] == 'verified_transport']
    assert all(r['source'] == 'file_replay' and r['crc24a'] is True for r in transports)
    assert [(r['sample'] - origin, r['first_identical_sample'] - origin, r['mcs'], r['rv'],
             r['bytes'], r['block_mask'], r['payload_crc32']) for r in transports] == [
        (12121, 12121, 20, 0, 3622, 31, '2ce22b44'),
        (42842, 42842, 16, 2, 2833, 15, '5e7677d6'),
        (73562, 73562, 17, 0, 3142, 31, '9870c04a'),
        (104281, 12121, 20, 2, 3622, 31, '2ce22b44'),
    ]
    record, = [r for r in rows if r['event'] == 'channel_1_record' and r['status'] == 'complete']
    assert (record['sequence'], record['bytes'], record['record_crc32']) == (44774, 2530, '438a9578')
    assert record['first_sample'] == record['last_new_sample'] == origin + 12121
    assert (record['fragment_observations'], record['unique_fragments']) == (2, 1)
    summary, = [r for r in rows if r['event'] == 'replay_complete']
    assert (summary['verified_transports'], summary['distinct_payloads'], summary['complete_records']) == (4, 3, 1)
    assert (summary['media_source'], summary['clear_frames']) == ('no_trusted_clear_provider', 0)
    assert all(r['event'] != 'verified_frame' for r in rows)


def test_archived_replay_matches_legacy_compact_product(vistarx, legacy_receiver, tmp_path):
    source = capture('02')
    raw = events(run(vistarx, 'replay', source, check=True))
    check_archived_replay(raw, 0)
    packed = tmp_path / 'compact.g3rx'
    export(legacy_receiver, source, packed, '--second-slot-pilot').check_returncode()
    assert events(run(vistarx, 'replay', '--packed', packed, check=True)) == raw


def test_indexed_replay_coordinates_and_bad_tail(vistarx, tmp_path):
    origin = (1 << 35) + 13
    chunks = []
    for chunk in S2ReplaySource(capture('02')).chunks(4093):
        header = replace(chunk.header, sample_index=origin + chunk.header.sample_index, stream_id=42)
        chunks.append(header.pack() + chunk.payload)
    path = tmp_path / 'indexed.g3rx'
    args = (vistarx, 'replay', '--g3rx', path)
    path.write_bytes(b''.join(chunks))
    check_archived_replay(events(run(*args, check=True)), origin)

    # Both faults are beyond the complete record. Neither may publish even that prefix.
    corrupt_last = chunks[-1][:-1] + bytes([chunks[-1][-1] ^ 1])
    for bad in (chunks[:-2] + chunks[-1:], chunks[:-1] + [corrupt_last]):
        path.write_bytes(b''.join(bad))
        result = run(*args)
        assert result.returncode != 0 and not result.stdout


@pytest.fixture(scope='module')
def clear_picture():
    library = os.environ.get('TURBOFEC_LIBRARY')
    if not library:
        pytest.skip('set TURBOFEC_LIBRARY to run the independent transport encoder')
    if not shutil.which('ffmpeg') or b' libx264 ' not in run('ffmpeg', '-encoders', check=True).stdout:
        pytest.skip('requires FFmpeg with libx264')
    ffmpeg = ['ffmpeg', '-v', 'error', '-xerror']
    raw = ['-pix_fmt', 'yuv420p', '-f', 'rawvideo']
    pixels = subprocess.check_output([*ffmpeg, '-f', 'lavfi', '-i', 'testsrc2=size=32x32',
                                      '-frames:v', '1', *raw, 'pipe:1'])
    video = subprocess.check_output([*ffmpeg, *raw, '-s', '32x32', '-i', 'pipe:0', '-frames:v', '1',
                                     '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast', '-qp', '0',
                                     '-f', 'h264', 'pipe:1'], input=pixels)
    assert len(pixels) == 32 * 32 * 3 // 2
    return ct.CDLL(library), video, pixels


def write_packed_grants(path, lib, fragments):
    from lab.scripts.verify_transport_video import encode

    grant_samples = 30720
    previous_crc = 0
    transport_crcs = []
    with path.open('wb') as out:
        for i, (flags, body) in enumerate(fragments):
            mac = b'\0' + struct.pack('<HHBB', len(body), 321, flags, 1) + body
            assert len(mac) <= 4347
            payload = mac.ljust(4347, b'\0').translate(REVERSE)
            coded = encode(lib, payload, k=5824, count=6, rv=0, coded_symbols=12000)
            # G3RX strong LLR labels: bit zero -> 01, bit one -> 11; low pair first.
            pairs = (1 + 2 * coded.astype(np.uint8)).reshape(-1, 4)
            labels = (pairs[:, 0] | pairs[:, 1] << 2 | pairs[:, 2] << 4 | pairs[:, 3] << 6).tobytes()
            header = DataPlaneHeader(ProductKind.LLR_PACKED, FLAGS, META.size + len(labels), i,
                                     i * grant_samples, 30_720_000, len(coded))
            meta = (1, 1, 22, 0, 1, 0, 0, i == len(fragments) - 1, 0, len(fragments) * grant_samples,
                    0, previous_crc, 0x3ff)
            wire = seal(header, meta, labels)
            out.write(wire)
            previous_crc = zlib.crc32(wire[DataPlaneHeader.size():])
            transport_crcs.append(f'{zlib.crc32(payload):08x}')
    return transport_crcs


def test_early_block_success_still_needs_complete_transport_crc(vistarx, tmp_path):
    library = os.environ.get('TURBOFEC_LIBRARY')
    if not library:
        pytest.skip('set TURBOFEC_LIBRARY to run the independent transport encoder')
    lib = ct.CDLL(library)
    a, b = tmp_path / 'a.g3rx', tmp_path / 'b.g3rx'
    for path, value in ((a, b'A'), (b, b'B')):
        write_packed_grants(path, lib, [(0x80, value * 4000)])
        assert events(run(vistarx, 'replay', '--packed', path, check=True))[-1]['verified_transports'] == 1
    wire = a.read_bytes()
    header_size = DataPlaneHeader.size()
    header = DataPlaneHeader.unpack(wire[:header_size])
    meta = META.unpack_from(wire, header_size)
    offset = header_size + META.size
    labels = bytearray(wire[offset:])
    stride = len(labels) // 6  # one complete CRC24B-valid encoded block
    labels[stride:2 * stride] = b.read_bytes()[offset + stride:offset + 2 * stride]
    mixed = tmp_path / 'mixed.g3rx'
    mixed.write_bytes(seal(header, meta, labels))
    summary, = events(run(vistarx, 'replay', '--packed', mixed, check=True))
    assert summary['grants'] == 1 and summary['verified_transports'] == summary['clear_frames'] == 0


@pytest.mark.parametrize('case', ['matching', 'wrong-header', 'wrong-media', 'missing-fragment', 'bad-trailer'])
def test_clear_frame_from_packed_transports(vistarx, clear_picture, tmp_path, case):
    lib, video, pixels = clear_picture
    frame_header = bytes.fromhex('47 34 12 00 08 00 00 01')  # G, frame counter 0x1234
    trailer = struct.pack('<II', sum(video) + int(case == 'bad-trailer'), len(video))
    body = frame_header + video + trailer
    refs = tmp_path / 'references'
    refs.mkdir()
    reference = bytearray(body)
    if case == 'wrong-header':
        reference[1] ^= 1  # Valid header, different frame counter, identical media.
    elif case == 'wrong-media':
        # Keep the PGIO header, start code, length and sum; only the media differs.
        pos = len(frame_header) + next(i for i in range(len(video) // 2, len(video) - 1)
                                       if video[i] != video[i + 1])
        reference[pos:pos + 2] = reference[pos:pos + 2][::-1]
    (refs / '321.bin').write_bytes(reference)

    split = len(body) // 2
    fragments = [(0, body[:split]), (0x81, body[split:])]
    if case == 'missing-fragment':
        fragments = fragments[1:]  # A valid final grant, lacking fragment zero of the MAC record.
    packed = tmp_path / 'pattern.g3rx'
    expected_crcs = write_packed_grants(packed, lib, fragments)
    args = (vistarx, 'replay', '--packed')
    rows = events(run(*args, packed, check=True))
    transports = [r for r in rows if r['event'] == 'verified_transport']
    assert [r['payload_crc32'] for r in transports] == expected_crcs
    assert all(r['block_mask'] == 63 and r['crc24a'] is True for r in transports)
    record, = [r for r in rows if r['event'] == 'channel_1_record']
    assert record['sequence'] == 321
    if case == 'missing-fragment':
        assert record['status'] == 'incomplete'
    else:
        assert (record['status'], record['record_crc32']) == ('complete', f'{zlib.crc32(body):08x}')
    assert all(r['event'] != 'verified_frame' for r in rows)

    output = tmp_path / 'verified.h264'
    command = (*args, '--verify-frame', '321', '321', refs, '--output-annexb', output, packed)
    result = run(*command)
    checked = events(result)
    frames = [r for r in checked if r['event'] == 'verified_frame']
    summary, = [r for r in checked if r['event'] == 'replay_complete']
    if case == 'matching':
        result.check_returncode()
        frame, = frames
        assert (frame['source'], frame['first_sequence'], frame['last_sequence']) == ('reference_checked_replay', 321, 321)
        assert (frame['bytes'], frame['byte_sum'], frame['frame_crc32']) == (
            len(video), sum(video), f'{zlib.crc32(video):08x}')
        assert summary['clear_frames'] == 1
        assert video.hex().encode() not in result.stdout
        assert output.read_bytes() == video
        decoded = run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-f', 'h264', '-i', output,
                      '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1', check=True)
        assert decoded.stdout == pixels
        output.write_bytes(b'already in use')
        assert run(*command).returncode != 0 and output.read_bytes() == b'already in use'
    else:
        assert result.returncode != 0 and not frames and summary['clear_frames'] == 0 and not output.exists()
