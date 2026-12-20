"""Check synthetic IQ -> LTE transport -> H.264 against an independent turbofec encoder.

Optional host-only experiment. Requires ffmpeg with libx264 and a locally built
libturbofec (forward encoder and rate matcher). Neither is a receiver dependency.
"""
import argparse
import ctypes as ct
from pathlib import Path
import subprocess

import numpy as np

from v1lab import lte
from v1lab.lte_transport import decode_transport, qam_llrs
from v1lab.pilot_transport import BINS, COMB, DATA_SYMBOLS, recover_slots
from v1lab.probe import notch_dc
from v1lab.timing_validation import balanced_origin
from v1lab.vista_rx import qam_symbol


class Code(ct.Structure):
    _fields_ = [('n', ct.c_int), ('k', ct.c_int), ('len', ct.c_int), ('rgen', ct.c_uint), ('gen', ct.c_uint)]


BytePtr = ct.POINTER(ct.c_int8)


class RateMatchIO(ct.Structure):
    _fields_ = [('D', ct.c_int), ('E', ct.c_int), ('d', BytePtr * 3), ('e', BytePtr)]


def attach(data: bytes, polynomial: int) -> bytes:
    """Reference-side polynomial long division, independent of the receiver CRC."""
    remainder = int.from_bytes(data, 'big') << 24
    while remainder.bit_length() >= 25:
        remainder ^= polynomial << (remainder.bit_length() - 25)
    return data + remainder.to_bytes(3, 'big')


def encode(lib, payload: bytes, k: int, count: int, rv: int, *, coded_symbols: int = 14400,
           qm: int = 6) -> np.ndarray:
    tb = attach(payload, 0x1864CFB)
    block_bytes = k // 8 - (3 if count > 1 else 0)
    if len(tb) != block_bytes * count:
        raise ValueError('this fixture requires the no-filler audited block sizes')
    lib.lte_turbo_encode.argtypes = [ct.POINTER(Code), BytePtr, BytePtr, BytePtr, BytePtr]
    lib.lte_rate_matcher_alloc.restype = ct.c_void_p
    lib.lte_rate_match_fw.argtypes = [ct.c_void_p, ct.POINTER(RateMatchIO), ct.c_int]
    lib.lte_rate_matcher_free.argtypes = [ct.c_void_p]
    low, extra = divmod(coded_symbols, count)
    outputs = []
    for i in range(count):
        segment = tb[i * block_bytes:(i + 1) * block_bytes]
        if count > 1:
            segment = attach(segment, 0x1800063)
        bits = np.unpackbits(np.frombuffer(segment, dtype='u1'))
        streams = np.zeros((3, k + 4), dtype=np.int8)
        ptrs = (BytePtr * 3)(*[s.ctypes.data_as(BytePtr) for s in streams])
        code = Code(2, 4, k, 0o13, 0o15)
        length = lib.lte_turbo_encode(ct.byref(code), bits.ctypes.data_as(BytePtr), *ptrs)
        if length != streams.size:
            raise RuntimeError(f'turbofec encoder returned {length}')
        coded = np.zeros(qm * (low + int(i >= count - extra)), dtype=np.int8)
        io = RateMatchIO(k + 4, coded.size, ptrs, coded.ctypes.data_as(BytePtr))
        obj = lib.lte_rate_matcher_alloc()
        if not obj:
            raise MemoryError('turbofec rate matcher allocation failed')
        try:
            if lib.lte_rate_match_fw(obj, ct.byref(io), rv) != 0:
                raise RuntimeError('turbofec rate matching failed')
        finally:
            lib.lte_rate_matcher_free(obj)
        outputs.append(coded)
    return np.concatenate(outputs)


def make_waveform(coded: np.ndarray) -> np.ndarray:
    data = qam_symbol(coded, 6).reshape(2, 6, 1200)
    n = np.arange(600) + 0.5
    pilot = np.exp(-1j * np.pi * 128 * n * (n + 1) / 601)
    parts = []
    for slot in range(2):
        for index, cp in enumerate(lte.CP):
            spectrum = np.zeros(lte.N, dtype=complex)
            if index == 3:
                spectrum[1024 + COMB] = pilot
            else:
                spectrum[1024 + BINS] = data[slot, DATA_SYMBOLS.index(index)]
            waveform = np.fft.ifft(np.fft.ifftshift(spectrum))
            parts.extend((waveform[-cp:], waveform))
    return np.concatenate(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', required=True, type=Path)
    args = parser.parse_args()
    lib = ct.CDLL(str(args.libturbofec.resolve(strict=True)))
    video = subprocess.check_output(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=4',
                                     '-frames:v', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset',
                                     'ultrafast', '-f', 'h264', 'pipe:1'])
    # The length prefix is a test convention. It is not a Vista media header.
    rng = np.random.default_rng(447)
    for tbs, k, count, rv in ((34776, 5824, 6, 0), (39232, 5632, 7, 2)):
        if len(video) + 2 > tbs // 8:
            raise ValueError('synthetic clip does not fit in test block')
        payload = len(video).to_bytes(2, 'little') + video + rng.bytes(tbs // 8 - 2 - len(video))
        waveform = make_waveform(encode(lib, payload, k, count, rv))
        x = np.tile(waveform, 3)
        x *= np.exp(2j * np.pi * 500 * np.arange(x.size) / lte.FS)
        origin = balanced_origin(notch_dc(x[:waveform.size], lte.FS))
        _, slots = recover_slots(notch_dc(x[waveform.size:], lte.FS), origin, fit_gain=True)
        groups = (slots.get(0, []), slots.get(lte.SLOT, []))
        soft = np.zeros((2, 6, 7200))
        observed = 0
        for slot, rows in enumerate(groups):
            for symbol in rows:
                if symbol.order == 64:
                    soft[slot, DATA_SYMBOLS.index(symbol.index)] = qam_llrs(
                        symbol.points, 6, max(symbol.heldout_evm2, .0001)).clip(-32, 32)
                    observed += 1
        result = decode_transport(soft.ravel(), tbs, 6, rv, n_ir=None, iterations=2)
        if result.payload != payload:
            raise AssertionError('synthetic radio transport did not recover exact payload')
        size = int.from_bytes(result.payload[:2], 'little')
        output = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'h264', '-i', 'pipe:0', '-f', 'framemd5', 'pipe:1'],
                                input=result.payload[2:2+size], capture_output=True, check=True)
        hashes = [s.rsplit(',', 1)[-1].strip() for s in output.stdout.decode().splitlines() if s and not s.startswith('#')]
        if len(hashes) != 2 or hashes[0] == hashes[1]:
            raise AssertionError('expected two different decoded frames')
        print(f'Synthetic: {observed}/12 data rows, {tbs} information bits, {count} CB CRCs and TB CRC passed, two frames: {hashes}')


if __name__ == '__main__':
    main()
