"""Independent forward-code check on withheld RF tones and a noise-free aperture control."""
import argparse
import ctypes as ct
import hashlib
import json
from pathlib import Path

import numpy as np

from lab.scripts.verify_transport_video import encode
from v1lab.codeword_map import LATE, read_windows, resource_slots
from v1lab.grant_transport import erasure_fragments, grant, side_observations
from v1lab.lte_transport import decode_transport
from v1lab.vista_gold import gold_bits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', required=True, type=Path)
    args = parser.parse_args()
    lib = ct.CDLL(str(args.libturbofec.resolve(strict=True)))
    paths = [Path('work/g3-vista-live16-accepted-20261211T000132Z/rx1.iq'),
             Path('work/g3-vista-final01-accepted-20261211T000249Z/rx0.iq')]
    seed = 0x30000A18
    masks = np.array(gold_bits(seed, 3840), dtype=np.uint8).reshape(2, 1920)
    withheld = np.zeros((4, 1200, 2), dtype=bool)
    withheld[:, np.random.default_rng(111).choice(700, 100, replace=False)] = True
    for path in paths:
        found = 0
        for half, signal, phase in read_windows(path, 'ci16'):
            for slot, rows in resource_slots(signal, phase):
                info = grant(rows, masks)
                if info is None or info[5:10].any():
                    continue
                llrs, _ = side_observations([rows[i] for i in LATE], 1, 2, seed)
                train = llrs.copy()
                train[withheld.ravel()] = 0
                result = decode_transport(train, 728, 2, 0, n_ir=None, iterations=8)
                if result.payload is None or not any(result.payload):
                    raise AssertionError('the withheld-tone RF decode failed')
                coded = encode(lib, result.payload, 752, 1, 0, qm=2, coded_symbols=4800)
                wrong = ((llrs < 0) != coded).reshape(4, 1200, 2) & withheld
                print(json.dumps(dict(path=str(path), half=half, slot=slot,
                                      sha256=hashlib.sha256(result.payload).hexdigest(),
                                      withheld_bits_per_row=200, withheld_errors=wrong.sum((1, 2)).tolist())))
                if wrong[:2].any():
                    raise AssertionError('first two data rows did not predict the withheld bits')
                found += 1
        if found != 1:
            raise AssertionError('expected one verified MCS-0 grant in each reference file')

    payload = np.random.default_rng(111).bytes(34776 // 8)
    coded = encode(lib, payload, 5824, 6, 0, coded_symbols=12000)
    for side in (-1, 1):
        metrics = (7.0 * (1 - 2 * coded)).reshape(10, 1200, 6)
        missing = slice(700, None) if side == 1 else slice(0, 500)
        metrics[:, missing] = 0
        iterative = decode_transport(metrics.ravel(), 34776, 6, 0, n_ir=None, iterations=8)
        fragments, decoded = erasure_fragments(metrics.ravel(), 34776, 6)
        print(json.dumps(dict(synthetic=True, side=side, iterative_block_crcs=iterative.block_crc,
                              algebraic_block_crcs=len(fragments), exact=decoded == payload)))
        if decoded != payload:
            raise AssertionError('could not recover the independent erasure fixture')


if __name__ == '__main__':
    main()
