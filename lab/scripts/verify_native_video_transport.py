"""Replay an independent MCS-22 H.264 transport fixture through the native IQ input.

The synthetic grant and data occupy the same 700/1200-tone aperture as the
archive. No slot offset, per-row amplitude, or modulation hint goes to the
receiver. A negative control splices one independently valid CB into a TB.
"""
import argparse
from contextlib import nullcontext
import ctypes as ct
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from lab.scripts.verify_g3_iq_replay import g3_replay
from lab.scripts.verify_transport_video import encode
from v1lab import iq, lte
from v1lab.codeword_map import WIDE_BINS
from v1lab.control_allocation import PRIMARY, convolutional_matrices, polynomial_remainder
from v1lab.vista_gold import lte_gold_bits
from v1lab.vista_rx import qam_symbol


def frame_hashes(video):
    output = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'h264', '-i', 'pipe:0', '-f', 'framemd5', 'pipe:1'],
                            input=video, capture_output=True, check=True).stdout
    return [line.rsplit(',', 1)[-1].strip() for line in output.decode().splitlines() if line.startswith('0,')]


def waveform(coded, side):
    rng = np.random.default_rng(428)
    mask = np.array(lte_gold_bits(0x30000a18, 72000), dtype=np.uint8)
    mapped = qam_symbol(coded ^ mask, 6).reshape(10, 1200)
    message = np.zeros(29, dtype=np.uint8)
    for offset, field in ((0, 22 if side == -1 else 31), (5, 22 if side == 1 else 31)):
        message[offset:offset+5] = (field >> np.arange(5)) & 1
    crc8 = polynomial_remainder(np.r_[message, np.zeros(8, dtype=np.uint8)], 0x19b)
    info = np.r_[message, (crc8 >> np.arange(7, -1, -1)) & 1]
    control = (info @ convolutional_matrices()[0]) & 1
    bins = np.r_[np.arange(1, 601), np.arange(-600, 0)]
    primary = bins[np.isin(np.arange(1200)%10, PRIMARY)]
    data_bins = WIDE_BINS[(WIDE_BINS*side > 0) & (WIDE_BINS*side <= 700)]
    logical = data_bins-1 if side == 1 else 1200+data_bins
    chunks = []
    row = 0
    for slot in range(6):
        for index, cp in enumerate(lte.CP):
            grid = np.zeros(lte.N, dtype=complex)
            grid[WIDE_BINS % lte.N] = qam_symbol(rng.integers(0, 2, len(WIDE_BINS)*4, dtype='u1'), 4)
            if index == 3:
                n = np.arange(-80, 680)%600 + .5
                grid[WIDE_BINS[::2] % lte.N] = np.exp(-1j*np.pi*128*n*(n+1)/601)
            elif slot == 1 and index < 2:
                chips = np.arange(1920) + 1920*index
                grid[primary % lte.N] = qam_symbol(control[chips%111] ^ mask[chips], 2)
            elif slot in (1, 2):
                grid[data_bins % lte.N] = mapped[row, logical]
                row += 1
            sym = np.fft.ifft(grid)
            chunks.extend((sym[-cp:], sym))
    assert row == 10
    y = np.r_[np.zeros(379), np.concatenate(chunks)]
    return y * np.exp(2j*np.pi*500*np.arange(len(y))/lte.FS) * (.8/np.max(abs(y)))


def save_fixture(path, samples, fmt):
    iq.save(path, samples, 'ci16')
    if fmt == 'ci16':
        return
    # Preserve each selected IQ word exactly. The independent other lane is
    # not a second observation of the transmitted fixture.
    words = np.fromfile(path, dtype='<i2').reshape(-1, 2)
    paired = np.random.default_rng(245760).integers(-12000, 12001, (len(words), 2, 2), dtype=np.int16)
    paired[:, int(fmt == 's2b')] = words
    paired.astype('<i2', copy=False).tofile(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', type=Path, required=True)
    parser.add_argument('--g3-transport', type=int)
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b'), default='ci16')
    parser.add_argument('--grant-window', action='store_true',
                        help='supply exactly one grant window, excluding the surrounding fixture and timing data')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    binary = root / 'work/native-vista/vista_iq_replay_host'
    lib = ct.CDLL(str(args.libturbofec.resolve(strict=True)))
    video = subprocess.check_output(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=4',
                                     '-frames:v', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset',
                                     'ultrafast', '-f', 'h264', 'pipe:1'])
    expected_frames = frame_hashes(video)
    if len(set(expected_frames)) != 2 or len(expected_frames) != 2 or len(video)+2 > 4347:
        raise ValueError('fixture needs two distinct frames that fit in one transport payload')
    rng = np.random.default_rng(822)
    payload = len(video).to_bytes(2, 'little') + video + rng.bytes(4347-len(video)-2)
    coded = encode(lib, payload, 5824, 6, 0, coded_symbols=12000)
    other = encode(lib, rng.bytes(4347), 5824, 6, 0, coded_symbols=12000)
    mixed = coded.copy().reshape(6, -1)
    mixed[1] = other.reshape(6, -1)[1]

    if args.g3_transport is None:
        subprocess.run(['make', '-C', root/'lab/native', 'host'], check=True)
        def host_run(path, *, block_status, grant_window, fmt):
            flags = ['--grant-window'] if grant_window else []
            return subprocess.run([binary, '--block-status', '--fmt', fmt, *flags, path], capture_output=True, text=True, timeout=60)
        session = nullcontext(host_run)
    else:
        session = g3_replay(args.g3_transport)
    with tempfile.TemporaryDirectory(prefix='vista-mcs22-', dir=root/'work') as tmp, session as run:
        path = Path(tmp) / 'test-pattern.ci16'
        for side, valid in ((1, True), (-1, True), (1, False)):
            samples = waveform(coded if valid else mixed.ravel(), side)
            if args.grant_window:
                samples = samples[379+lte.SLOT:379+3*lte.SLOT]
            save_fixture(path, samples, args.fmt)
            result = run(path, block_status=True, grant_window=args.grant_window, fmt=args.fmt)
            rows = [json.loads(s) for s in (result.stdout+'\n'+result.stderr).splitlines() if s.startswith('{')]
            packets = [r for r in rows if 'payload_hex' in r]
            masks = [r['crc24b_mask'] for r in rows if r.get('mcs') == 22 and r.get('side') == side
                     and 'crc24b_mask' in r]
            if masks != [63] or len(packets) != int(valid) or result.returncode != int(not valid):
                raise AssertionError(f'side={side} expected complete={valid}: masks={masks}, '
                                     f'packets={len(packets)}, status={result.returncode}: {result.stderr[:300]}')
            report = dict(source='synthetic', decoder='G3' if args.g3_transport else 'host', side=side,
                          input_samples=len(samples), file_bytes=path.stat().st_size, fmt=args.fmt,
                          mixed_blocks=not valid, block_crcs=6, complete=bool(packets))
            if valid:
                data = bytes.fromhex(packets[0]['payload_hex'])
                end = 2 + int.from_bytes(data[:2], 'little')
                frames = frame_hashes(data[2:end])
                if data != payload or frames != expected_frames:
                    raise AssertionError('recovered payload or decoded pictures differ')
                report.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), host_framemd5=frames)
            print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
