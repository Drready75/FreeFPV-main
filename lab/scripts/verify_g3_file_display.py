"""Check the stock LCD file player with a clear synthetic clip reconstructed on G3.

The only media input sent to G3 is the indexed synthetic IQ file. This experiment
does not use a transmitter or claim that the optical display is visible.
"""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from lab.scripts.verify_g3_iq_replay import push_verified, staged_g3_replay
from lab.scripts.verify_multigrant_frame import (build_timeline, write_records, GRANTS, GRANT_SAMPLES,
                                                 FRAGMENT_BYTES, SEQUENCE)


ARCHIVE = Path('work/native-vista/seven-grants-lcd-control.g3rx')
ARCHIVE_SHA256 = '698ff45ef8049f0dc6eebcd26a025ab22f158c2c9bf5c6112544e0ae87fe2965'
ARCHIVED_AVC_SHA256 = '74304ae8e8d70e001606ac401cd8ca11deabb7ff5d1cc06bcbc668705bab8f47'


def clip():
    data = subprocess.check_output([
        'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=24', '-frames:v', '60',
        '-c:v', 'libx264', '-profile:v', 'baseline', '-pix_fmt', 'yuv420p', '-preset', 'veryfast',
        '-threads', '1', '-b:v', '84k', '-maxrate', '84k', '-bufsize', '84k', '-g', '24',
        '-bf', '0', '-f', 'h264', 'pipe:1'])
    if not (GRANTS - 1) * FRAGMENT_BYTES < len(data) <= GRANTS * FRAGMENT_BYTES:
        raise ValueError('synthetic clip must occupy exactly seven fragments')
    return data


def lcd_planes(adb):
    text = adb('shell', 'cat', '/proc/display/status', '/proc/display/plane').stdout
    blocks = re.split(r'(?m)^VOP [01] - vop_lcdc[01]:', text)
    if len(blocks) != 5:
        raise ValueError('unknown display status layout')
    planes = []
    for status, details in zip(blocks[1:3], blocks[3:], strict=True):
        plane = details.split('plane 4 - video:', 1)[1].split('plane 5', 1)[0]
        owner = re.search(r'plane 4 - video:.*used by pid (\d+)', status)
        port = re.search(r'out port:\s*([^\n]+)', status)
        count = re.search(r'frame cnt: (\d+)', plane)
        frame = re.search(r'frame\s+: res: (\d+x\d+), fmt: ([\w-]+)', plane)
        planes.append({'unused': 'plane 4 - video: unused' in status, 'owner_pid': int(owner[1]) if owner else None,
                       'enabled': 'actually enabled' in plane, 'port': port[1].strip() if port else None,
                       'frame_count': int(count[1]) if count else None, 'frame': frame.groups() if frame else None})
    return planes


def play(adb, transport, path, player_pid):
    before = lcd_planes(adb)
    if any(not p['unused'] or p['enabled'] for p in before):
        raise RuntimeError(f'LCD video plane is not available: {before}')
    command = ['adb', '-t', str(transport), 'shell', '-T', 'timeout', '8', 'dji_plus_media_player_test',
               '-i', path, '-o', '0']
    samples = []
    with tempfile.TemporaryFile() as log, subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log,
                                                          stderr=subprocess.STDOUT, text=True) as client:
        start = time.monotonic()
        try:
            # The client prepares the source at startup. Its interactive 'r'
            # command invokes player_start; 'x' below releases this client.
            client.stdin.write('r\n')
            client.stdin.flush()
            while client.poll() is None and time.monotonic() - start < 4.5:
                samples.append({'t': round(time.monotonic() - start, 3), 'controllers': lcd_planes(adb)})
                time.sleep(0.15)
        finally:
            try:
                client.communicate(input='x\n', timeout=10)
            except subprocess.TimeoutExpired:
                client.kill()
                client.communicate()
        log.seek(0)
        messages = log.read(65536).decode(errors='replace')
        messages = re.sub(r'\x1b\[[;\d]*m', '', messages)
    after = lcd_planes(adb)
    advanced = []
    for index in range(len(before)):
        active = [s['controllers'][index] for s in samples]
        counts = [p['frame_count'] for p in active if p['owner_pid'] == player_pid and p['enabled'] and
                  re.fullmatch(r'(?:MIPI-DSI|DSI2DSI)\(on:[1-9]\d*\)', p['port'] or '') and
                  p['frame_count'] is not None]
        # The driver reports on:1 at rest and on:2 with the player attached.
        # The value does not identify how many eyepieces show the picture.
        if counts and counts[-1] == 60 and any(b > a for a, b in zip(counts, counts[1:])):
            advanced.append(index)
    events = [line.strip() for line in messages.splitlines() if re.search(
        r'MEDIA_[A-Z_]+|error!|video render \(|failed|status =|invalid display|input file name', line, re.I)]
    return {'client_exit': client.returncode, 'events': events, 'client_output': messages[:4096],
            'before': before, 'samples': samples,
            'after': after, 'player_pid': player_pid, 'playback_complete': 'MEDIA_PLAYBACK_COMPLETE' in messages,
            'lcd_plane_advanced': bool(advanced), 'advanced_controllers': advanced,
            'lcd_plane_released': all(p['unused'] and not p['enabled'] for p in after), 'optical_confirmation': False}


def run(args):
    with tempfile.TemporaryDirectory(dir='work', prefix='lcd-clear-') as tmp:
        if args.libturbofec:
            data = clip()
            iq = Path(tmp) / 'seven.iq'
            build_timeline(iq, ctypes.CDLL(str(args.libturbofec.resolve(strict=True))), data)
            indexed = iq.with_suffix('.g3rx')
            chunks = write_records(iq, indexed)
            digest = hashlib.sha256(data).hexdigest()
        else:
            indexed = ARCHIVE
            if hashlib.sha256(indexed.read_bytes()).hexdigest() != ARCHIVE_SHA256:
                raise ValueError('archived synthetic IQ differs from the verified control')
            chunks = 27
            digest = ARCHIVED_AVC_SHA256
        timeline = [(i * GRANT_SAMPLES, 1 if i % 2 == 0 else -1, 22) for i in range(GRANTS)]
        with staged_g3_replay(args.g3_transport, ffmpeg=args.g3_remux) as (adb, directory):
            player_pid = int(adb('shell', 'pidof', 'dji_media_player').stdout.strip())
            source, record, mp4 = (directory + '/' + name for name in ('snapshot.iq', 'record.bin', 'clip.mp4'))
            push_verified(adb, indexed, source)
            result = adb('shell', directory+'/receiver', '--fmt', 's2', '--grant-window', '--g3rx',
                         '--block-status', '--media-record', str(SEQUENCE), source, '>', record)
            rows = [json.loads(s) for s in (result.stdout+'\n'+result.stderr).splitlines() if s.startswith('{')]
            if ([(r['sample'], r['side'], r['mcs']) for r in rows] != timeline or
                    any((r['blocks'], r['crc24b_mask'], r['complete'], r['rv']) != (6, 63, True, 0) for r in rows)):
                raise RuntimeError('incomplete transport or grant timeline')
            if adb('shell', 'sha256sum', record).stdout.split()[0] != digest:
                raise RuntimeError('on-device compressed bytes differ from the synthetic clip')
            record_bytes = int(adb('shell', 'wc', '-c', '<', record).stdout)
            try:
                adb('shell', directory+'/ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-r', '24', '-f', 'h264',
                    '-i', record, '-map', '0:v:0', '-c:v', 'copy', mp4)
                display = play(adb, args.g3_transport, mp4, player_pid)
            finally:
                adb('shell', 'rm', '-f', mp4)
    return {'source': 'synthetic clear channel-1 record', 'frames_encoded': 60, 'chunk_count': chunks,
            'h264_sha256': digest, 'h264_bytes': record_bytes, 'crc24b_passed': 6 * len(rows),
            'crc24a_passed': len(rows), 'samples': [r['sample'] for r in rows], 'display': display}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', type=Path, help='regenerate the synthetic IQ instead of using the pinned fixture')
    parser.add_argument('--g3-transport', type=int, required=True)
    parser.add_argument('--g3-remux', type=Path, default=Path('work/native-vista/ffmpeg-g3-remux'),
                        help='Android FFmpeg with H.264 input and MP4 muxer')
    report = run(parser.parse_args())
    print(json.dumps(report, indent=2))
    display = report['display']
    if display['client_exit'] or not all(display[k] for k in ('playback_complete', 'lcd_plane_advanced', 'lcd_plane_released')):
        raise SystemExit(1)
