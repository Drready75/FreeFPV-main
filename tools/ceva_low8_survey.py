#!/usr/bin/env python3
"""Which low-byte bits actually vary inside proved XC4500 instruction spans.

Families are the first halfword with the VLIW bit (bit 14) cleared.  The low
byte is the low 8 bits of the second halfword.  cp_X450 is the training image.
dsp_X450 and, when present, an older unpacked cp_X450 are held out: a bit that
is always zero in training must stay zero there, or the "unused bit" claim is
rejected.

This does not assign meanings to those bits.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from tools.ceva_record_container import logical_segments, parse_records
from tools.ceva_x_disasm import proved_length_offsets

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "work/fw"
HELD_OUT = (
    ROOT
    / "work/goggles2-pigeon-za530-reference/unpacked/cp_X450.bin"
)


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def type1(path: Path) -> list[bytes]:
    blob = path.read_bytes()
    return [
        segment.data
        for segment in logical_segments(blob, parse_records(blob))
        if segment.record_type == 1
    ]


def proved_words(segments: list[bytes]) -> dict[int, list[int]]:
    """Map a VLIW-cleared first halfword to the low bytes seen at proved boundaries."""
    found: dict[int, list[int]] = defaultdict(list)
    for data in segments:
        proved = proved_length_offsets(data)
        for offset in sorted(proved):
            if offset + 4 > len(data):
                continue
            word0 = _u16(data, offset)
            if (word0 & 0x8000) == 0:
                continue
            if offset not in proved:
                continue
            # The walker consumed 4 bytes only when bit 15 is set.  proved_length_offsets
            # records the start, so this start is a 32-bit instruction.
            word1 = _u16(data, offset + 2)
            family = word0 & ~0x4000
            found[family].append(word1 & 0xFF)
    return found


def bit_mask(values: list[int]) -> int:
    used = 0
    for value in values:
        used |= value
    return used


def main() -> None:
    train = proved_words(type1(FW / "cp_X450.bin"))
    checks = {
        "dsp_X450": proved_words(type1(FW / "dsp_X450.bin")),
        "cp_X451": proved_words(type1(FW / "cp_X451.bin")),
    }
    if HELD_OUT.exists():
        try:
            checks["older_cp_X450"] = proved_words(type1(HELD_OUT))
        except ValueError as exc:
            print(f"older image skipped: {exc}")

    families = sorted(train, key=lambda item: len(train[item]), reverse=True)
    print(f"cp_X450 proved 32-bit families {len(families)}")
    rejected = 0
    shown = 0
    for family in families:
        values = train[family]
        if len(values) < 30:
            break
        used = bit_mask(values)
        varying = []
        for bit in range(8):
            column = {(value >> bit) & 1 for value in values}
            if len(column) > 1:
                varying.append(bit)
        held = []
        for name, other in checks.items():
            samples = other.get(family, [])
            if len(samples) < 10:
                continue
            extra = bit_mask(samples) & ~used
            if extra:
                rejected += 1
                held.append(f"{name}:new_bits={extra:08b} n={len(samples)}")
        if shown < 12 or held:
            bits = ",".join(str(bit) for bit in varying) or "-"
            flag = " REJECT" if held else ""
            print(
                f"  {family:04X} n={len(values):5} vary[{bits}] "
                f"used={used:08b}{flag} {' '.join(held)}"
            )
            shown += 1
    print(f"families whose always-zero bits failed a held-out image: {rejected}")


if __name__ == "__main__":
    main()
