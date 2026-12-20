"""Recover one clear synthetic H.264 test picture from seven consecutive 1 ms grants.

File replay only. The channel-1 body is unprotected Annex B by construction;
there is no captured traffic, decryption, or device display in this experiment.
"""
import argparse
import ctypes as ct
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import numpy as np

from lab.scripts.inspect_vista_media import REVERSE, channel_records
from lab.scripts.verify_g3_iq_replay import g3_replay, push_verified, staged_g3_replay
from lab.scripts.verify_native_video_transport import frame_hashes, save_fixture, waveform
from lab.scripts.verify_transport_video import encode
from v1lab import lte
from v1lab.data_plane import S2ReplaySource


GRANTS = 7
GRANT_SAMPLES = 2 * lte.SLOT
TB_BYTES = 4347  # MCS 22: six K=5824 blocks, after removing block and transport CRCs
HEADER = struct.Struct('<HHBB')
FRAGMENT_BYTES = TB_BYTES - 1 - HEADER.size
SEQUENCE = 321
PICTURE_SIZE = '688x368'


def test_picture():
    """Keep the uncompressed source as an independent oracle for FFmpeg's decoded pixels."""
    ffmpeg = ['ffmpeg', '-v', 'error']
    pixels = subprocess.check_output([
        *ffmpeg, '-f', 'lavfi', '-i', f'testsrc2=size={PICTURE_SIZE}', '-frames:v', '1',
        '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1',
    ])
    video = subprocess.check_output([
        *ffmpeg, '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-s', PICTURE_SIZE, '-i', 'pipe:0',
        '-frames:v', '1', '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast', '-qp', '0',
        '-f', 'h264', 'pipe:1',
    ], input=pixels)
    if not (GRANTS - 1) * TB_BYTES < len(video) <= GRANTS * FRAGMENT_BYTES:
        raise ValueError(f'{len(video)} encoded bytes must exceed six whole transports and fit seven MAC fragments')
    return video, hashlib.md5(pixels).hexdigest()


def build_timeline(path, lib, video):
    # waveform() places the two modulated slots after a 379-sample lead and
    # one timing slot. Only those two slots enter the common sample timeline.
    first = 379 + lte.SLOT
    windows = []
    payloads = {}
    for index in range(GRANTS):
        fragment = video[index * FRAGMENT_BYTES:(index + 1) * FRAGMENT_BYTES]
        flags = index | (0x80 if index == GRANTS - 1 else 0)
        header = HEADER.pack(len(fragment), SEQUENCE, flags, 1)
        payload = (b'\0' + header + fragment).ljust(TB_BYTES, b'\0').translate(REVERSE)
        coded = encode(lib, payload, 5824, 6, 0, coded_symbols=12000)
        side = 1 if index % 2 == 0 else -1
        start = index * GRANT_SAMPLES
        window = waveform(coded, side)[first:first + GRANT_SAMPLES]
        # Advance the helper's 500 Hz carrier to this grant's absolute sample.
        windows.append(window * np.exp(2j * np.pi * 500 * start / lte.FS))
        payloads[start, side, 22] = payload
    save_fixture(path, np.concatenate(windows), 's2')
    return payloads


def write_records(iq_path, record_path):
    # 8192 does not divide a grant: records cut across OFDM and MAC boundaries.
    chunks = S2ReplaySource(iq_path).chunks(8192)
    count = 0
    with record_path.open('wb') as out:
        for chunk in chunks:
            out.write(chunk.header.pack())
            out.write(chunk.payload)
            count += 1
    return count


def verify(result, payloads, video, source_md5):
    if result.returncode:
        raise RuntimeError(f'receiver exited {result.returncode}: {result.stderr[-1000:]}')
    # The G3 shell can forward the native block reports on stdout.
    rows = [json.loads(s) for s in (result.stdout + '\n' + result.stderr).splitlines() if s.startswith('{')]
    packets = [r for r in rows if 'payload_hex' in r]
    checks = [r for r in rows if 'crc24b_mask' in r]

    def key(row):
        return row['sample'], row['side'], row['mcs']

    for name, reports in [('packet', packets), ('block', checks)]:
        observed = [key(r) for r in reports]
        if observed != list(payloads):
            raise ValueError(f'unexpected native {name} timeline: {observed}')
    for packet, check in zip(packets, checks):
        if (check['blocks'], check['crc24b_mask'], check['complete'], check['rv']) != (6, 63, True, 0):
            raise ValueError(f'incomplete code blocks: {check}')
        if packet['crc24a'] is not True or bytes.fromhex(packet['payload_hex']) != payloads[key(packet)]:
            raise ValueError(f'transport CRC or payload mismatch at sample {packet["sample"]}')

    records = list(channel_records(rows, {key(r): r for r in checks}))
    if len(records) != 1:
        raise ValueError(f'expected one channel-1 record, got {len(records)}')
    summary, body = records[0]
    sources = [(key(r), r['fragment']) for r in summary['sources']]
    if sources != [(k, i) for i, k in enumerate(payloads)] or summary['sequence'] != SEQUENCE:
        raise ValueError(f'MAC fragments do not follow the grant timeline: {summary}')
    if not summary['complete_record'] or body != video:
        raise ValueError('channel-1 reassembly did not recover the exact encoded bytes')
    decoded = frame_hashes(body)
    if decoded != [source_md5]:
        raise ValueError('expected exactly one decoded picture matching the lossless YUV source')

    return dict(grant_starts=[p['sample'] for p in packets], transport_bytes=TB_BYTES,
                crc24a_passed=len(packets), crc24b_passed=sum(r['blocks'] for r in checks),
                mac_sequence=SEQUENCE, fragments=summary['fragments'], h264_bytes=len(body),
                h264_sha256=hashlib.sha256(body).hexdigest(), picture_size=PICTURE_SIZE,
                 host_framemd5=decoded)


def g3_pixels(transport, ffmpeg, path, indexed, expected_record_hash, expected_pixel_md5):
    """Send only IQ and the two executables. The record and decoded pixels stay on the G3."""
    with staged_g3_replay(transport, ffmpeg=ffmpeg) as (adb, directory):
        capture = directory+'/snapshot.iq'
        record = directory+'/record.bin'
        picture = directory+'/picture.yuv'
        push_verified(adb, path, capture)
        flags = ['--fmt', 's2', '--grant-window', '--media-record', str(SEQUENCE)]
        if indexed:
            flags.append('--g3rx')
        adb('shell', directory+'/receiver', *flags, capture, '>', record)
        record_hash = adb('shell', 'sha256sum', record).stdout.split()[0]
        if record_hash != expected_record_hash:
            raise ValueError('G3 reassembled record differs from the encoded test picture')
        adb('shell', directory+'/ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-f', 'h264', '-threads', '1', '-i', record,
            '-pix_fmt', 'yuv420p', '-f', 'rawvideo', picture)
        size = int(adb('shell', 'wc', '-c', '<', picture).stdout.strip())
        digest = adb('shell', 'md5sum', picture).stdout.split()[0]
        width, height = map(int, PICTURE_SIZE.split('x'))
        if size != width*height*3//2 or digest != expected_pixel_md5:
            raise ValueError('G3 YUV output does not match the single source picture')
        pixel_sha256 = adb('shell', 'sha256sum', picture).stdout.split()[0]
        return dict(g3_record_sha256=record_hash, g3_yuv420p_bytes=size, g3_pixel_md5=digest, g3_pixel_sha256=pixel_sha256,
                    g3_ffmpeg_sha256=hashlib.sha256(ffmpeg.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', type=Path, required=True)
    parser.add_argument('--g3rx', action='store_true', help='wrap the identical S2 samples in indexed replay records')
    parser.add_argument('--g3-transport', type=int, help='use g3_replay for file replay on this ADB transport')
    parser.add_argument('--g3-ffmpeg', type=Path, help='also verify on-device record assembly and YUV output with an Android arm64 FFmpeg')
    args = parser.parse_args()
    if args.g3_ffmpeg and args.g3_transport is None:
        parser.error('--g3-ffmpeg requires --g3-transport')
    root = Path(__file__).resolve().parents[2]
    work = root / 'work'
    work.mkdir(exist_ok=True)
    lib = ct.CDLL(str(args.libturbofec.resolve(strict=True)))
    video, source_md5 = test_picture()
    with tempfile.TemporaryDirectory(prefix='synthetic-multigrant-', dir=work) as tmp:
        iq_path = Path(tmp) / 'seven-grants.iq'
        payloads = build_timeline(iq_path, lib, video)
        path = iq_path
        report = dict(source='synthetic clear lab control', decryption=False, display=False,
                      decoder='host' if args.g3_transport is None else 'G3',
                      samples=S2ReplaySource(iq_path).frame_count,
                      s2_sha256=hashlib.sha256(iq_path.read_bytes()).hexdigest(),
                      input='RAW_S2_REPLAY' if args.g3rx else 's2')
        if report['samples'] != GRANTS * GRANT_SAMPLES:
            raise ValueError('IQ timeline does not span exactly seven grants')
        if args.g3rx:
            path = iq_path.with_suffix('.g3rx')
            report['records'] = write_records(iq_path, path)
        if args.g3_transport is None:
            subprocess.run(['make', '-C', root / 'lab/native', f'OUT={tmp}', 'host'], check=True)
            flags = ['--fmt', 's2', '--grant-window', '--block-status', '--mac']
            if args.g3rx:
                flags.append('--g3rx')
            result = subprocess.run([Path(tmp) / 'vista_iq_replay_host', *flags, path],
                                    capture_output=True, text=True, timeout=60)
        else:
            with g3_replay(args.g3_transport) as run:
                result = run(path, fmt='s2', grant_window=True, block_status=True, mac=True, g3rx=args.g3rx)
        report.update(verify(result, payloads, video, source_md5))
        if args.g3_ffmpeg:
            report.update(g3_pixels(args.g3_transport, args.g3_ffmpeg, path, args.g3rx,
                                    report['h264_sha256'], source_md5))
        print(json.dumps(report))


if __name__ == '__main__':
    main()
