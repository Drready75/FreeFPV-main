"""Check X451 modulation tables against the offline square-QAM mapper."""
from pathlib import Path

import numpy as np

from lab.v1lab.vista_rx import qam_symbol
from tools.ceva_record_container import parse_records, read_logical_payload


def verify(path: Path, axis64: int, split16: int) -> None:
    blob = path.read_bytes()
    records = parse_records(blob)
    indices = np.arange(16)[:, None]
    bits = (indices >> np.arange(4)) & 1
    qam16 = qam_symbol(bits, 4)
    # The full 16-point table stores the real plane, then the imaginary plane.
    split = np.rint(4096 * np.r_[qam16.real, qam16.imag]).astype('<i2')
    # The 64-QAM table stores one Cartesian axis twice. Its three address
    # bits correspond to alternating bits in the six-bit mapper candidate.
    bits = np.zeros((16, 6), dtype=np.uint8)
    bits[:, ::2] = (indices >> np.arange(3)) & 1
    axis = np.rint(4096 * qam_symbol(bits, 6).real).astype('<i2')
    for address, table in ((split16, split), (axis64, axis)):
        if read_logical_payload(blob, records, 2, address, table.nbytes) != table.tobytes():
            raise ValueError(f'{path}: table mismatch at type-2 logical address {address:#x}')


if __name__ == '__main__':
    fw = Path(__file__).resolve().parents[1] / 'work/fw'
    for name, axis, split in [('cp_X451.bin', 0x254D4, 0x2551C), ('dsp_X451.bin', 0x254D4, 0x25494)]:
        verify(fw / name, axis, split)
        print(f'{name}: matched all 16 complex labels at {split:#x} and the repeated 64-QAM axis at {axis:#x}')
    print('Static table identity only. The on-air bit order, phase, and table consumer are unresolved.')
