"""Verify actual G3 application-processor replay using two archived RF snapshots."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import uuid


FIXTURES = (
    ('g3-vista-live16-accepted-20261211T000132Z/rx1.iq',
     '5499334e8d7e03cbb75c954b5507dc7bde5d24765e7265090cc25b21deae20ce',
     '1fa6f1d1d1aa826a8cba483c51048e8c3a96d896535cfd686a5d7bee5a1ccd8e'),
    ('g3-vista-heldbatch01-accepted-20261211T000638Z/01_pair05.iq',
     '11f941c5d260dfe9d460e4dd3aa49b6b76b58826832f574cffa48fb2d6424450',
     '72a32d4e880e331ffbc36acf992c46d2b403d29a4b66fcc327f69adaed96b92a'),
)


def push_verified(adb, path, destination):
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    adb('push', str(path), destination)
    if adb('shell', 'sha256sum', destination).stdout.split()[0] != expected:
        raise RuntimeError(f'device copy differs from {path}')


@contextmanager
def staged_g3_replay(transport, *, ffmpeg=None):
    """Stage only file replay tools in a new directory on the identified G3."""
    root = Path(__file__).resolve().parents[2]
    work = root / 'work'
    binary = work / 'native-vista/vista_iq_replay_g3'
    subprocess.run(['make', '-C', root/'lab/native', 'g3'], check=True)
    def adb(*command, check=True):
        return subprocess.run(['adb', '-t', str(transport), *command],
                              text=True, capture_output=True, check=check, timeout=60)

    product = adb('shell', 'getprop', 'ro.product.device').stdout.strip()
    if product != 'e3t_zv902':
        raise SystemExit(f'expected e3t_zv902, found {product!r}')
    directory = f'/data/local/tmp/vista-replay-{uuid.uuid4().hex}'
    remote = directory + '/receiver'
    adb('shell', 'mkdir', directory)
    try:
        push_verified(adb, binary, remote)
        adb('shell', 'chmod', '700', remote)
        if ffmpeg is not None:
            push_verified(adb, ffmpeg, directory+'/ffmpeg')
            adb('shell', 'chmod', '700', directory+'/ffmpeg')
        yield adb, directory
    finally:
        names = ['receiver', 'snapshot.iq']
        if ffmpeg is not None:
            names.extend(['ffmpeg','record.bin','picture.yuv'])
        removed = adb('shell', 'rm', '-f', *(directory+'/'+name for name in names), check=False)
        empty = adb('shell', 'rmdir', directory, check=False)
        if removed.returncode or empty.returncode:
            raise RuntimeError(f'temporary replay files may remain at {directory}')


@contextmanager
def g3_replay(transport):
    """Run regular-file snapshots and return the receiver's JSON diagnostics."""
    with staged_g3_replay(transport) as (adb, directory):
        remote = directory + '/receiver'
        capture = directory + '/snapshot.iq'
        def run(path, *, block_status=False, slot_pilots=False, mac=False, grant_window=False,
                upper8=False, g3rx=False, fmt='ci16', second_slot_pilot=False):
            if fmt not in ('ci16', 's2', 's2b'):
                raise ValueError(f'unknown sample format: {fmt}')
            push_verified(adb, path, capture)
            flags = ['--fmt', fmt]
            if block_status:
                flags.append('--block-status')
            if slot_pilots:
                flags.append('--slot-pilots')
            if mac:
                flags.append('--mac')
            if grant_window:
                flags.append('--grant-window')
            if upper8:
                flags.append('--upper8')
            if second_slot_pilot:
                flags.append('--second-slot-pilot')
            if g3rx:
                flags.append('--g3rx')
            return adb('shell', remote, *flags, capture, check=False)
        yield run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--g3-transport', required=True, type=int)
    parser.add_argument('--mac', action='store_true', help='also verify real DUML frames and a media header')
    parser.add_argument('--s2-grants', action='store_true', help='also verify two exact 30,720-sample RF windows')
    args = parser.parse_args()
    work = Path(__file__).resolve().parents[2] / 'work'
    for filename, expected, _ in FIXTURES:
        if hashlib.sha256((work/filename).read_bytes()).hexdigest() != expected:
            raise ValueError(f'capture hash mismatch: {filename}')
    with g3_replay(args.g3_transport) as run:
        for filename, _, expected_output in FIXTURES:
            result = run(work/filename)
            records = [json.loads(s) for s in result.stdout.splitlines() if s.startswith('{')]
            if result.returncode or len(records) != 1:
                raise RuntimeError(f'replay failed ({result.returncode}): {result.stderr.strip()}')
            record = records[0]
            payload = bytes.fromhex(record['payload_hex'])
            digest = hashlib.sha256(payload).hexdigest()
            if record['crc24a'] is not True or digest != expected_output or record['bytes'] != len(payload):
                raise RuntimeError('G3 replay did not reproduce the verified RF packet')
            print(json.dumps({'device': 'e3t_zv902', 'capture': filename, 'sample': record['sample'],
                              'mcs': record['mcs'], 'bytes': len(payload), 'sha256': digest}))
        if args.s2_grants:
            with tempfile.TemporaryDirectory(prefix='s2-grant-', dir=work) as tmp:
                for name, start, input_hash, expected in (
                    ('s_01.iq', 100928, 'fa9474d1aa2977ece76a62ea79a3a7aac2d577f1d4566b4f38f5fd3d85fc1925',
                     '212df720e8f75e9b23bdbd306571a4bad726be8c71b497a2eacab5196bc1ee51'),
                    ('s_06.iq', 70181, '4694045ecb4f6e3ab5abe0c25b30a01e913400620bf642f46929c76ccdd261b4',
                     'fab0fd6e3bafba845ad5ff29c7ea7698ddeddedb333d01d3f5e4a625f10034de'),
                ):
                    raw = (work.parent/'captures/vista_mcs22'/name).read_bytes()
                    if hashlib.sha256(raw).hexdigest() != input_hash:
                        raise ValueError(f'capture hash mismatch: {name}')
                    path = Path(tmp)/name
                    path.write_bytes(raw[start*8:(start+30720)*8])
                    result = run(path, grant_window=True, slot_pilots=True, block_status=True, fmt='s2')
                    rows = [json.loads(s) for s in (result.stdout+'\n'+result.stderr).splitlines() if s.startswith('{')]
                    packets = [r for r in rows if r.get('crc24a') and r['mcs'] == 6 and r['side'] == -1]
                    checks = [r for r in rows if r.get('crc24b_mask') == 3 and r['mcs'] == 6 and r['side'] == -1]
                    if result.returncode or len(packets) != 1 or len(checks) != 1:
                        raise RuntimeError(f'incomplete segmented transport in {name}')
                    payload = bytes.fromhex(packets[0]['payload_hex'])
                    if len(payload) != 791 or hashlib.sha256(payload).hexdigest() != expected:
                        raise RuntimeError(f'G3 exact-window payload mismatch: {name}')
                    print(json.dumps({'device': 'e3t_zv902', 'capture': name, 'samples': 30720,
                                      'start': start, 'mcs': 6, 'bytes': 791, 'sha256': expected}))
        if args.mac:
            directory = work / 'g3-vista-live12-accepted-20261211T000157Z'
            for name, expected in (
                ('ant2.iq', 'c07be26356c1ef17582aa91773b16627edfe81b659751e909ec38ad4c5f41389'),
                ('pair05.iq', '563666edfa582afbacd6d51aee5859ca82bb23167bc8f53be3af0784295fc945'),
            ):
                path = directory / name
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    raise ValueError(f'capture hash mismatch: {path}')
                result = run(path, slot_pilots=True, mac=True)
                records = [json.loads(s) for s in result.stdout.splitlines() if s.startswith('{')]
                if result.returncode != 1 or any('payload_hex' in r for r in records):
                    raise RuntimeError('unexpected complete transport or replay failure')
                if name == 'ant2.iq':
                    frames = [r for r in records if r.get('kind') == 'duml']
                    hashes = [hashlib.sha256(bytes.fromhex(r['frame_hex'])).hexdigest() for r in frames]
                    if hashes != ['18f23a0ff477c707ca23e7ff6f8efabc80a66f61df82af856e65445c72dc8692',
                                  '6f7ccd1d9e28e2d299310f529385400debf593411bbc2f643f59fa270f62d6a5']:
                        raise RuntimeError('G3 application packet mismatch')
                    print(json.dumps({'device': 'e3t_zv902', 'capture': name, 'duml_sha256': hashes}))
                else:
                    headers = [r for r in records if r.get('kind') == 'media_header']
                    if [(r['sequence'], r['tag'], r['counter24']) for r in headers] != [(20329, 'G', 17173)]:
                        raise RuntimeError('G3 video header mismatch')
                    print(json.dumps({'device': 'e3t_zv902', 'capture': name, 'media_headers': headers}))


if __name__ == '__main__':
    main()
