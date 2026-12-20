#!/usr/bin/env python3
"""Lock the named G3 receive-side stages to firmware bytes.

This checks strings and the pointer tables stored next to them.  It does not
decide that a pointer is an instruction entry: that requires the frozen
length grid, which is reported separately and is not asserted here.
"""

from __future__ import annotations

import struct
from pathlib import Path

from tools.ceva_record_container import logical_segments, parse_records

ROOT = Path(__file__).resolve().parents[1]
DSP = ROOT / "work/g3-sparrow2-plaintext-20261210T200248Z/dsp_BLLK.bin"
CP = ROOT / "work/g3-sparrow2-cp-plaintext-20261210T233406Z/cp_BLLK.bin"


def _type2():
    image = DSP.read_bytes()
    segments = logical_segments(image, parse_records(image))
    data = next(segment for segment in segments if segment.record_type == 2 and segment.address == 0x2400)
    code = next(segment for segment in segments if segment.record_type == 1 and segment.address == 0)
    return data, code


def _ptrs(data: bytes, logical: int, base: int, count: int) -> list[int]:
    offset = logical - base
    return [struct.unpack_from("<I", data, offset + 4 * index)[0] for index in range(count)]


def main() -> None:
    data, code = _type2()
    required = {
        b"pdsch sync type error": 0x425C,
        b"sync: eror pdsch sync type": 0x4308,
        b"Not Support DL 5M Sync!": 0x4324,
        b"slot_peak_pos error!": 0x433C,
        b"ALGO_ICS_FOE": 0x42FA,
        b"ICS_COARSE_TIMING": 0x4387,
        b"SYNC TYPE ERR!": 0x43DC,
        b"Rach sync type error": 0x453C,
        b"AlgoSyncBinComp": 0x4574,
        b"AlgoSrsRsCheck": 0x4A4A,
        b"err rs type": 0x4A80,
        b"RTK BEACON SYNC STATUS ERR!": 0x439C,
    }
    for text, logical in required.items():
        found = data.data.find(text)
        if data.address + found != logical:
            raise SystemExit(f"{text!r} at {data.address + found:#x}, expected {logical:#x}")

    sync = _ptrs(data.data, 0x4224, data.address, 14)
    if sync != [
        0x1A908, 0x1AB8E, 0x1ABB8, 0x1AB5E, 0x1AB2E, 0x1AAB2, 0x1AA7C,
        0x1AA48, 0x1AA16, 0x1A9E6, 0x1A9B6, 0x1A986, 0x1A970, 0x1A940,
    ]:
        raise SystemExit(f"sync table changed: {sync}")
    rs = _ptrs(data.data, 0x4A8C, data.address, 30)
    if len(set(rs)) != 30:
        raise SystemExit("RS table is not 30 unique values")
    for value in sync + rs:
        if value % 2 or not (0 <= value < len(code.data)):
            raise SystemExit(f"pointer {value:#x} is outside type-1 or odd")

    cp = CP.read_bytes()
    for text in (b"time_sync.c", b"mac_rx.c", b"[MAC_RX_ERR]"):
        if text not in cp:
            raise SystemExit(f"CP image missing {text!r}")
    folded = cp.lower()
    if b"descram" in folded or b"scrambler" in folded:
        raise SystemExit("unexpected descrambler string in CP image")
    print("g3 receive-stage anchors ok")


if __name__ == "__main__":
    main()
