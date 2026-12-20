"""Capture finite single-antenna snapshots on an already tuned G3, bracketed by V1 telemetry."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import uuid

import numpy as np

from lab.scripts.check_mcs22_snapshot import check
from tools.run_g3_iq_matrix import CTL, IQ_RE, adb, require_identity, telemetry, utc_now


def live_mcs22(values):
    return ((values['sync'], values['DlFreq'], values['DlBw'], values['DlMCS']) == (1, 2584, 5, 22)
            and values['DlTpt'] > 0)


def capture(g3, v1, directory, index, seen, previous_ssfn, antenna, subframes, *, receiver_nf=2584):
    if receiver_nf not in (2584, 2592):
        raise ValueError('unsupported G3 receiver frequency')
    mask = {'rx0': 1, 'rx1': 2, 'ant2': 4}[antenna]
    remote = f'/data/local/tmp/vista-{antenna}-{uuid.uuid4().hex}.iq'
    local = directory / f'{index:02d}.part'
    receipt = directory / f'{index:02d}.json'
    record = dict(antenna=antenna.upper(), mask=mask, sf_count=subframes, format='s2', retuned=False,
                  receiver_nf=receiver_nf, expected_center_mhz=receiver_nf + 3186.5,
                  producer_timestamps_available=False)
    try:
        pre, pre_line = telemetry(v1, after_ssfn=previous_ssfn)
        record.update(pre=pre, pre_line=pre_line)
        if not live_mcs22(pre):
            raise RuntimeError(f'no live MCS-22 downlink before capture: {pre_line}')
        adb(g3, f'test ! -e {remote}')
        record['start_utc'] = utc_now()
        status = adb(g3, f'{CTL} iq {remote} 0x140000 0x00103100 0x{mask:02x} 0x{subframes:04x}', timeout=15)
        record.update(iq_status=status, end_utc=utc_now())
        post, post_line = telemetry(v1, after_ssfn=pre['ssfn'])
        record.update(post=post, post_line=post_line)
        device_bytes = int(adb(g3, f'wc -c < {remote}'))
        device_hash = adb(g3, f'sha256sum {remote}').split()[0]
        subprocess.run(['adb', '-t', str(g3), 'pull', remote, str(local)],
                       capture_output=True, check=True, timeout=25)
        raw = local.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        record.update(device_bytes=device_bytes, device_sha256=device_hash,
                      host_bytes=len(raw), host_sha256=digest)
        if (len(raw), digest) != (device_bytes, device_hash):
            raise RuntimeError('copy mismatch; original device file retained')
        match = IQ_RE.search(status.splitlines()[0]) if status else None
        reasons = []
        if not match or int(match[1], 16) == 0 or int(match[2], 16) != 0x00103100:
            reasons.append('missing capture progress or incorrect configuration')
        if not match or int(match[3]) != len(raw) or len(raw) != subframes*30720*8:
            reasons.append('length does not match requested whole paired-word subframes')
        if digest in seen:
            reasons.append('duplicate snapshot')
        if not live_mcs22(post) or post['dschErr'] > pre['dschErr']:
            reasons.append('unhealthy V1 capture bracket')
        if raw and len(raw) % 8 == 0:
            lanes = np.frombuffer(raw, '<i2').reshape(-1, 2, 2)
            record['rail_components'] = np.isin(lanes[:, 0], [-2047, 2047]).sum().item()
            if np.any(lanes[:, 1]) or np.all(lanes[:, 0] == lanes[0, 0]):
                reasons.append('unexpected or constant single RX lane')
        path = directory / (f'{index:02d}-rejected.iq' if reasons else f'{index:02d}.iq')
        local.rename(path)
        record.update(path=str(path), rejection_reasons=reasons)
        adb(g3, f'rm -f {remote}')
        record['temporary_file_removed'] = True
        seen.add(digest)
        if not reasons:
            record['check'] = check(path, Path('work/native-vista/vista_iq_replay_host'), 's2', upper8=receiver_nf == 2592)
        return record
    except Exception as error:
        record.update(error=str(error), attempted_remote=remote)
        raise
    finally:
        with receipt.open('x') as out:
            json.dump(record, out, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--g3', type=int, required=True)
    parser.add_argument('--v1', type=int, required=True)
    parser.add_argument('--count', type=int, choices=range(1, 9), default=1)
    parser.add_argument('--antenna', choices=('rx0', 'rx1', 'ant2'), default='rx0')
    parser.add_argument('--subframes', type=int, choices=range(2, 6), default=2)
    args = parser.parse_args()
    require_identity(args.g3, args.v1)
    subprocess.run(['make', '-C', 'lab/native', 'host'], check=True)
    seen = {hashlib.sha256(p.read_bytes()).hexdigest() for root in ('captures', 'work')
            for p in Path(root).rglob('*.iq') if p.is_file() and p.stat().st_size == args.subframes*30720*8}
    directory = Path(tempfile.mkdtemp(prefix=f'g3-live-{args.antenna}-', dir='work'))
    print(directory, flush=True)
    previous, _ = telemetry(args.v1)
    for index in range(1, args.count+1):
        r = capture(args.g3, args.v1, directory, index, seen, previous['ssfn'], args.antenna, args.subframes)
        grants = r.get('check', {}).get('grants', [])
        print(index, 'bytes', r['host_bytes'], 'dschErr', r['pre']['dschErr'], r['post']['dschErr'],
              'rejected', r['rejection_reasons'], 'MCS22 block masks', [g['crc24b_mask'] for g in grants], flush=True)
        if r['rejection_reasons'] or any(g['accepted'] for g in grants):
            break
        previous = r['post']


if __name__ == '__main__':
    main()
