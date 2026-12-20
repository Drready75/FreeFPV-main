"""Keep the native receiver independent of Python slot hints and decoded bits."""
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.fixture(scope='module')
def native_receiver(tmp_path_factory):
    if not shutil.which('cc') or not shutil.which('make'):
        pytest.skip('native replay test requires a host C compiler and make')
    out = tmp_path_factory.mktemp('native-vista')
    subprocess.run(['make', '-C', 'lab/native', f'OUT={out}', 'host'], check=True)
    return out / 'vista_iq_replay_host'


@pytest.mark.parametrize(('capture', 'packet_hash'), [
    ('g3-vista-live16-accepted-20261211T000132Z/rx1.iq',
     '1fa6f1d1d1aa826a8cba483c51048e8c3a96d896535cfd686a5d7bee5a1ccd8e'),
    ('g3-vista-final01-accepted-20261211T000249Z/rx0.iq',
     'caf3dd0f3aa7df890628918e6944cd7d8b1b898701123c62db09a4c04e51f013'),
    ('g3-vista-heldbatch01-accepted-20261211T000638Z/01_pair05.iq',
     '72a32d4e880e331ffbc36acf992c46d2b403d29a4b66fcc327f69adaed96b92a'),
    ('g3-vista-heldbatch01-accepted-20261211T000638Z/06_pair05.iq',
     '89f8eb07b5cad0e28038b849851d354cb25fdcae8820d88b13c58ee6c5ce53ea'),
    ('g3-vista-live18-rejected-20261211T000050Z/rx1.iq',
     '51749d1df2f98f5cceea40c7246a8ef7519223bc2b8daea0524426be42f006cd'),
])
def test_decode_raw_capture(native_receiver, capture, packet_hash):
    path = Path('work') / capture
    if not path.is_file():
        pytest.skip('requires the archived G3 IQ')
    result = subprocess.run([native_receiver, path], check=True, text=True, capture_output=True)
    record = json.loads(result.stdout)
    payload = bytes.fromhex(record['payload_hex'])
    assert record['crc24a'] is True and record['bytes'] == len(payload)
    assert hashlib.sha256(payload).hexdigest() == packet_hash


def test_no_payload_for_constant_or_partial_input(native_receiver, tmp_path):
    path = tmp_path / 'capture.iq'
    path.write_bytes(bytes(200_000))
    for code in (1, 2):
        result = subprocess.run([native_receiver, path], capture_output=True)
        assert result.returncode == code and result.stdout == b''
        if code == 1:
            with path.open('ab') as out:
                out.write(b'\xff')


@pytest.mark.parametrize('fmt', ['ci16', 's2', 's2b'])
def test_complete_grant_without_outside_timing_samples(native_receiver, tmp_path, fmt):
    # A known recorded MCS-4 grant; the two-lane cases exercise packing only.
    source = Path('work/g3-vista-heldbatch01-accepted-20261211T000638Z/06_pair05.iq')
    if not source.is_file():
        pytest.skip('requires the archived G3 IQ')
    data = source.read_bytes()[235290*4:(235290+30720)*4]
    if fmt != 'ci16':
        import numpy as np
        words = np.frombuffer(data, dtype='<i2').reshape(-1, 2)
        paired = np.zeros((len(words), 2, 2), dtype='<i2')
        paired[:, int(fmt == 's2b')] = words
        data = paired.tobytes()
    path = tmp_path / 'grant.iq'
    path.write_bytes(data)
    args = [native_receiver, '--grant-window', '--fmt']
    proc = subprocess.run([*args, fmt, path], check=True, capture_output=True, text=True)
    packet = json.loads(proc.stdout)
    assert packet['sample'] == 0 and packet['mcs'] == 4
    assert hashlib.sha256(bytes.fromhex(packet['payload_hex'])).hexdigest() == (
        '89f8eb07b5cad0e28038b849851d354cb25fdcae8820d88b13c58ee6c5ce53ea')
    if fmt != 'ci16':
        other = 's2' if fmt == 's2b' else 's2b'
        result = subprocess.run([*args, other, path], capture_output=True)
        assert result.returncode == 1 and not result.stdout
    stride = len(data)//30720
    path.write_bytes(data[:-stride])  # one complete sample time missing
    result = subprocess.run([*args, fmt, path], capture_output=True)
    assert result.returncode == 2 and not result.stdout


def test_real_mcs22_reports_crc_blocks_without_publishing_partial_payload(native_receiver):
    path = Path('work/g3-vista-live16-accepted-20261211T000132Z/ant2.iq')
    if not path.is_file():
        pytest.skip('requires archived G3 IQ')
    result = subprocess.run([native_receiver, '--block-status', path], text=True, capture_output=True)
    rows = [json.loads(line) for line in result.stderr.splitlines() if line.startswith('{')]
    assert result.returncode == 1 and result.stdout == ''
    assert any(r['mcs'] == 22 and r['side'] == -1 and r['blocks'] == 6
               and r['crc24b_mask'] == 7 and not r['complete'] for r in rows)


def test_upper_view_decodes_real_mcs22_from_exact_windows(native_receiver, tmp_path):
    source = Path('work/g3-upper8-k5565lmp/01.iq')
    if not source.is_file():
        pytest.skip('requires the archived upper-offset G3 IQ')
    raw = source.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == 'ee73d25f061146bdf54557a10e5e884b6da96c49c096042794f6f88fa909f60a'
    path = tmp_path / 'grant.iq'
    for start, digest in [(12170, 'c17d601290ffa18abcd67804fad1f4129248913118cd55b1fec27712669b715f'),
                          (104329, 'db467d9f416a35330eaaf7d72c73fa8d7f3d99995ff53fc0351ae9c7f0cf13c4')]:
        path.write_bytes(raw[start*8:(start+30720)*8])
        result = subprocess.run([native_receiver, '--upper8', '--fmt', 's2', '--block-status', path],
                                check=True, capture_output=True, text=True)
        packet = json.loads(result.stdout)
        assert (packet['sample'], packet['mcs'], packet['bytes'], packet['crc24a']) == (0, 22, 4347, True)
        assert hashlib.sha256(bytes.fromhex(packet['payload_hex'])).hexdigest() == digest
        blocks = [json.loads(s) for s in result.stderr.splitlines() if s.startswith('{')]
        assert len(blocks) == 1 and blocks[0]['blocks'] == 6 and blocks[0]['crc24b_mask'] == 63


def test_upper_retransmission_decodes_distinct_packet_and_repeat(native_receiver):
    path = Path('work/g3-upper8-k5565lmp/02.iq')
    if not path.is_file():
        pytest.skip('requires the upper-offset G3 IQ with retransmissions')
    result = subprocess.run([native_receiver, '--upper8', '--fmt', 's2', '--block-status', path],
                            check=True, capture_output=True, text=True)
    blocks = [json.loads(s) for s in result.stderr.splitlines() if s.startswith('{')]
    assert [(b['mcs'], b['rv'], b['crc24b_mask']) for b in blocks] == [(20,0,31),(16,2,15),(20,2,31)]
    packets = [json.loads(s) for s in result.stdout.splitlines()]
    assert all(p['crc24a'] for p in packets)
    assert [p['bytes'] for p in packets] == [3622, 2833, 3622]
    assert packets[0]['payload_hex'] == packets[2]['payload_hex']
    assert hashlib.sha256(bytes.fromhex(packets[1]['payload_hex'])).hexdigest() == (
        'f24b6039bef8c68842ae55be24926ceb344467cbd7d184b7f7a75d221f10bc40')


def test_binary_media_output_requires_whole_record_after_retries(native_receiver):
    source = Path('work/g3-upper8-k5565lmp/02.iq')
    if not source.is_file():
        pytest.skip('requires upper-offset RF record 44774')
    args = [native_receiver, '--upper8', '--fmt', 's2', '--media-record']
    ok = subprocess.run([*args, '44774', source], capture_output=True, check=True)
    assert len(ok.stdout) == 2530
    assert hashlib.sha256(ok.stdout).hexdigest() == 'a8d3db328dfae383f2d547b3c55794f3d978cbc44746ad0d7dc414c61ca6909a'
    incomplete = subprocess.run([*args, '44772', source], capture_output=True)
    assert incomplete.returncode == 1 and not incomplete.stdout


def test_native_record_conflicts_publish_no_prefix(tmp_path):
    import ctypes as ct
    import struct

    if not shutil.which('cc'):
        pytest.skip('requires a C compiler')
    so = tmp_path/'mac.so'
    subprocess.run(['cc','-shared','-fPIC','lab/native/vista_mac.c','-o',so], check=True)
    mac = ct.CDLL(str(so))
    libc = ct.CDLL(None)
    class Record(ct.Structure):
        _fields_ = [('sequence', ct.c_int), ('last', ct.c_int), ('invalid', ct.c_int),
                    ('parts', ct.c_void_p*128), ('sizes', ct.c_uint16*128)]
    mac.vista_record_collect.argtypes = [ct.POINTER(Record), ct.c_char_p, ct.c_int]
    mac.vista_record_write.argtypes = [ct.POINTER(Record), ct.c_void_p]
    mac.vista_record_release.argtypes = [ct.POINTER(Record)]
    libc.fopen.argtypes = [ct.c_char_p, ct.c_char_p]
    libc.fopen.restype = ct.c_void_p
    libc.fclose.argtypes = [ct.c_void_p]
    reverse = bytes(int(f'{i:08b}'[::-1],2) for i in range(256))
    first, end = (0,b'one'), (129,b'two')
    for parts, status in [([end,first,end],1), ([end],0), ([first,end,(129,b'bad')],-1),
                          ([first,end,(1,b'two')],-1), ([(2,b'extra'),end,first],-1)]:
        record = Record(sequence=100,last=-1)
        path = tmp_path/'record.bin'
        stream = libc.fopen(os.fsencode(path),b'wb')
        assert stream
        try:
            for flag, body in parts:
                head = struct.pack('<HHBB',len(body),100,flag,1)
                raw = (b'\0'+head+body).translate(reverse)
                mac.vista_record_collect(ct.byref(record),raw,len(raw))
            assert mac.vista_record_write(ct.byref(record),stream) == status
        finally:
            libc.fclose(stream)
            mac.vista_record_release(ct.byref(record))
        assert path.read_bytes() == (b'onetwo' if status==1 else b'')


def test_indexed_s2_accumulates_records_and_rejects_gaps_before_decode(native_receiver, tmp_path):
    from v1lab.data_plane import ProductKind, RecordFlags, S2ReplaySource

    source = Path('work/g3-upper8-k5565lmp/01.iq')
    if not source.is_file():
        pytest.skip('requires the archived upper-offset G3 IQ')
    chunks = list(S2ReplaySource(source).chunks(4093))
    origin = (1 << 34) + 7
    headers = [replace(c.header, sample_index=origin+c.header.sample_index,
                       sequence=(1 << 33)+c.header.sequence, stream_id=42) for c in chunks]
    wire = [h.pack()+c.payload for h,c in zip(headers, chunks)]
    path = tmp_path/'capture.g3rx'
    args = [native_receiver, '--fmt', 's2', '--upper8', '--mac', '--block-status']
    path.write_bytes(b''.join(wire))
    indexed = subprocess.run([*args, '--g3rx', path], capture_output=True, check=True)
    flat = subprocess.run([*args, source], capture_output=True, check=True)
    assert indexed.stdout == flat.stdout
    assert indexed.stderr.splitlines()[1:] == flat.stderr.splitlines()
    assert str(origin).encode() in indexed.stderr.splitlines()[0]

    # The final record comes after both complete MCS-22 grants. A bad tail must
    # invalidate the span before the receiver publishes even the first packet.
    last = headers[-1]
    bad_headers = [replace(last, sample_index=last.sample_index+1), replace(last, sequence=last.sequence-1),
                   replace(last, stream_id=43), replace(last, sample_rate_hz=15_360_000),
                   replace(last, flags=last.flags | RecordFlags.DISCONTINUITY),
                   replace(last, flags=RecordFlags.REPLAY), replace(last, kind=ProductKind.TRANSPORT_BLOCK),
                   replace(last, unit_count=last.unit_count+1)]
    bad_last_records = [h.pack()+chunks[-1].payload for h in bad_headers]
    bad_last_records.extend([wire[-1][:-1], wire[-1]+b'G', wire[-1][:-1]+bytes([wire[-1][-1]^1])])
    for bad in bad_last_records:
        path.write_bytes(b''.join(wire[:-1])+bad)
        result = subprocess.run([*args, '--g3rx', path], capture_output=True)
        assert result.returncode == 2 and result.stdout == b''


def test_center_grant_rv_on_independent_negative_side_capture(native_receiver):
    source = Path('work/g3-vista-heldbatch01-accepted-20261211T000638Z/05_pair05.iq')
    if not source.is_file():
        pytest.skip('requires the archived G3 center capture')
    result = subprocess.run([native_receiver, '--grant-window', '--grant-rv', source],
                            check=True, capture_output=True, text=True)
    packet, = [json.loads(line) for line in result.stdout.splitlines()]
    assert (packet['side'], packet['mcs'], packet['bytes'], packet['crc24a']) == (-1, 4, 501, True)
    assert hashlib.sha256(bytes.fromhex(packet['payload_hex'])).hexdigest() == (
        'ec5f5fb22fb994d083871469fc1ed73680c3345e12816046a35c279a9238b78f')


def test_center_second_pilot_uses_both_first_slot_controls(native_receiver, tmp_path):
    source = Path('captures/vista_mcs22/s_12.iq')
    if not source.is_file():
        pytest.skip('requires the archived center capture')
    raw = source.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == 'bcf8a320af81c5d6fcbfa2dc493fbc51607586e5e27283ae92243d0505594f10'
    window = raw[70158*8:(70158+30720)*8]
    path = tmp_path / 'grant.iq'
    args = [native_receiver, '--grant-window', '--grant-rv', '--fmt', 's2', '--block-status', '--mac']
    path.write_bytes(window)
    decoded = subprocess.run([*args, '--second-slot-pilot', path], capture_output=True, text=True, check=True)
    rows = list(map(json.loads, decoded.stdout.splitlines()))
    assert [(p['sample'], p['side'], p['mcs'], p['bytes'], hashlib.sha256(bytes.fromhex(p['payload_hex'])).hexdigest())
            for p in rows if p.get('crc24a')] == [
        (0, -1, 6, 791, 'f3247ada3a8653b6ecaf3c934f00e93fcc33202a9ff03cfa5a8479a5aa60088c'),
        (0, 1, 0, 91, 'a2c1caed7f66a5a38e91ab7db2f33d7e02504601415be5a3d21f91e67c323704'),
    ]
    blocks = [json.loads(s) for s in decoded.stderr.splitlines() if s.startswith('{')]
    assert len(blocks) == 1 and blocks[0]['complete'] and (blocks[0]['blocks'], blocks[0]['crc24b_mask']) == (2, 3)
    fragment, = [r for r in rows if r.get('kind') == 'mac_fragment']
    assert (fragment['sequence'], fragment['channel'], fragment['fragment'], fragment['final'],
            fragment['available'], fragment['declared'], fragment['transport_verified']) == (6055, 0, 0, True, 29, 29, True)

    # Change only the indicated CP + symbol, always starting with the same exact grant.
    for start, end, keep in [(0, 2208, False), (2208, 4400, False), (6592, 8784, True), (21952, 24144, False)]:
        path.write_bytes(window[:start*8] + bytes((end-start)*8) + window[end*8:])
        result = subprocess.run([*args, '--second-slot-pilot', path], capture_output=True, text=True)
        assert result.returncode == (0 if keep else 1)
        assert result.stdout == (decoded.stdout if keep else '')

    path.write_bytes(window[:-8])
    short = subprocess.run([*args, '--second-slot-pilot', path], capture_output=True)
    assert short.returncode == 2 and not short.stdout


@pytest.mark.parametrize('flags', [[], ['--grant-window', '--slot-pilots']])
def test_center_second_pilot_requires_whole_grant_and_one_estimate(native_receiver, flags):
    result = subprocess.run([native_receiver, *flags, '--second-slot-pilot', 'unused.iq'], capture_output=True)
    assert result.returncode == 2 and not result.stdout and b'--second-slot-pilot' in result.stderr


@pytest.mark.parametrize('extra', [[], ['--grant-window', '--fmt', 's2b']])
def test_native_mcs22_independent_reference(extra):
    lib = os.environ.get('TURBOFEC_LIBRARY')
    if not lib:
        pytest.skip('set TURBOFEC_LIBRARY for the independent IQ-to-video control')
    import sys
    cmd = [sys.executable, '-m', 'lab.scripts.verify_native_video_transport', '--libturbofec', lib, *extra]
    subprocess.run(cmd, check=True, env=dict(os.environ, PYTHONPATH='.:lab'))


@pytest.mark.parametrize(('name', 'start', 'digest'), [
    ('s_01.iq', 100928, '212df720e8f75e9b23bdbd306571a4bad726be8c71b497a2eacab5196bc1ee51'),
    ('s_06.iq', 70181, 'fab0fd6e3bafba845ad5ff29c7ea7698ddeddedb333d01d3f5e4a625f10034de'),
])
def test_paired_grant_needs_corroboration_on_the_asymmetric_channel(native_receiver, tmp_path, name, start, digest):
    source = Path('captures/vista_mcs22') / name
    if not source.is_file():
        pytest.skip('requires the archived G3 two-word snapshots')
    raw = source.read_bytes()[start*8:(start+30720)*8]
    path = tmp_path / name
    path.write_bytes(raw)
    argv = [native_receiver, '--grant-window', '--slot-pilots', '--fmt', 's2', '--block-status', path]
    result = subprocess.run(argv, text=True, capture_output=True, check=True)
    pkt = json.loads(result.stdout)
    assert (pkt['sample'], pkt['side'], pkt['mcs'], pkt['bytes'], pkt['crc24a']) == (0, -1, 6, 791, True)
    assert hashlib.sha256(bytes.fromhex(pkt['payload_hex'])).hexdigest() == digest
    assert any(b['mcs'] == 6 and b['blocks'] == 2 and b['crc24b_mask'] == 3
               for b in map(json.loads, (s for s in result.stderr.splitlines() if s.startswith('{'))))
    first_symbol_bytes = (160+2048)*8
    path.write_bytes(bytes(first_symbol_bytes) + raw[first_symbol_bytes:])
    result = subprocess.run(argv, text=True, capture_output=True)
    assert result.returncode == 1 and not result.stdout


def test_native_application_frames_from_checked_run(native_receiver):
    path = Path('work/g3-vista-live12-accepted-20261211T000157Z/ant2.iq')
    if not path.is_file():
        pytest.skip('requires archived G3 IQ')
    result = subprocess.run([native_receiver, '--mac', '--slot-pilots', path], capture_output=True, text=True)
    assert result.returncode == 1  # No complete transport packet.
    frames = [r for r in map(json.loads, result.stdout.splitlines()) if r.get('kind') == 'duml']
    assert [(r['sequence'], r['bytes'], r['offset']) for r in frames] == [(13758, 50, 3186), (13759, 771, 3238)]
    assert all(r['crc8'] and r['crc16'] and not r['transport_verified'] for r in frames)
    assert [hashlib.sha256(bytes.fromhex(r['frame_hex'])).hexdigest() for r in frames] == [
        '18f23a0ff477c707ca23e7ff6f8efabc80a66f61df82af856e65445c72dc8692',
        '6f7ccd1d9e28e2d299310f529385400debf593411bbc2f643f59fa270f62d6a5',
    ]


def test_media_header_is_tied_to_both_fragment_sequence_and_available_bytes(native_receiver):
    path = Path('work/g3-vista-live12-accepted-20261211T000157Z/pair05.iq')
    if not path.is_file():
        pytest.skip('requires archived G3 IQ')
    result = subprocess.run([native_receiver, '--mac', '--slot-pilots', path], capture_output=True, text=True)
    same_grant = [r for r in map(json.loads, result.stdout.splitlines()) if r.get('sequence') == 20329]
    parts = [r for r in same_grant if r['kind'] == 'mac_fragment']
    media = [r for r in same_grant if r['kind'] == 'media_header']
    assert [(r['side'], r['fragment'], r['final'], r['declared'], r['available']) for r in parts] == [
        (-1, 0, False, 2538, 630), (1, 1, True, 2322, 630)]
    assert [(r['tag'], r['counter24'], r['transport_verified']) for r in media] == [('G', 17173, False)]


def test_compact_envelope_rejects_corrupt_duml_and_missing_bytes(tmp_path, capfd):
    import ctypes as ct
    if not shutil.which('cc'):
        pytest.skip('requires a host C compiler')
    so = tmp_path / 'parser.so'
    subprocess.run(['cc', '-O2', '-shared', '-fPIC', 'lab/native/vista_mac.c', '-o', so], check=True)
    report = ct.CDLL(str(so)).vista_mac_report
    report.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_int, ct.c_int, ct.c_int, ct.c_int]
    report.restype = None
    context = (ct.c_int*3)(0, 1, 21)
    reverse = bytes(int(f'{n:08b}'[::-1], 2) for n in range(256))
    frame = bytes.fromhex('55320406090ebe350003a2') + bytes(37) + bytes.fromhex('9f92')
    valid = b'\x40\x32\xa8' + frame
    for pos in (None, 6, 19, len(valid)-1, len(valid)):
        data = bytearray(valid)
        if pos == len(valid):
            data.pop()
        elif pos is not None:
            data[pos] ^= 1
        report(context, bytes(data).translate(reverse), len(data), 0, len(valid), 0)
        ct.CDLL(None).fflush(None)
        output = capfd.readouterr().out
        if pos is None:
            assert json.loads(output)['frame_hex'] == frame.hex()
        else:
            assert output == ''
