#!/usr/bin/env python3
"""Structural proof that XC4500 uses the CEVA-X length rule.

A return is "clean" when the previous halfword has bit 15 clear, so it cannot
be the low half of a 32-bit instruction.  Those sites are real instruction
starts.  On X1643 the next halfword is SQ.nop.  On both XC4500 cores it is
the 16-bit instruction 0x5C10 (oracle name ``LS0.modr (r1)+#0x0``).  Walking
bit 15 as "32-bit, otherwise 16-bit" from each clean return hits every later
clean return, across both cp and dsp images.

That is endpoint closure under this length rule.  It does not exclude a
compensating pair of wrong widths that still lands on the next return.  The
span count and length make that unlikely, and it is not a proof.  Coverage is
the bytes between the first and last clean return, about 98% of type-1.  The
remaining bytes are outside the validated region.

The proof does not recover 32-bit operands that live in bits 7:0.  The public
oracle never varies those bits.  Branches with that byte clear do land on
proved boundaries; a nonzero low byte still has no proved displacement
correction.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from tools.ceva_record_container import logical_segments, parse_records
from tools.ceva_x_disasm import DEFAULT_16, load_16

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "work/fw"
RET = 0x3C1F
NOP = 0x3CA0
DELAY_XC = 0x5C10
IDIOM = (RET, DELAY_XC, 0xE01E, 0x8737)


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def type1(name: str) -> list[bytes]:
    blob = (FW / name).read_bytes()
    segments = logical_segments(blob, parse_records(blob))
    return [segment.data for segment in segments if segment.record_type == 1]


def follower_counts(segments: list[bytes], first: int) -> Counter[int]:
    counts: Counter[int] = Counter()
    for data in segments:
        for offset in range(0, len(data) - 3, 2):
            if _u16(data, offset) == first:
                counts[_u16(data, offset + 2)] += 1
    return counts


def count_idiom(segments: list[bytes]) -> tuple[int, int]:
    """Return (occurrences, distinct 4-byte sequences immediately after)."""
    pattern = b"".join(word.to_bytes(2, "little") for word in IDIOM)
    total = 0
    nxt: set[bytes] = set()
    odd = 0
    for data in segments:
        start = 0
        while True:
            found = data.find(pattern, start)
            if found < 0:
                break
            if found & 1:
                odd += 1
            total += 1
            after = found + len(pattern)
            if after + 4 <= len(data):
                nxt.add(data[after : after + 4])
            start = found + 2
    if odd:
        raise AssertionError(f"idiom found at {odd} odd offsets")
    return total, len(nxt)


def clean_returns(data: bytes) -> list[int]:
    """Offsets of 0x3C1F that a preceding 32-bit instruction cannot consume."""
    found = []
    for offset in range(2, len(data) - 1, 2):
        if _u16(data, offset) == RET and (_u16(data, offset - 2) & 0x8000) == 0:
            found.append(offset)
    return found


def _at_least(part: int, whole: int, numerator: int, denominator: int) -> bool:
    return part * denominator >= whole * numerator


def delay_counts(segments: list[bytes]) -> Counter[int]:
    counts: Counter[int] = Counter()
    for data in segments:
        for offset in clean_returns(data):
            if offset + 2 < len(data):
                counts[_u16(data, offset + 2)] += 1
    return counts


def length_closure(segments: list[bytes]) -> tuple[int, int, int]:
    """Return (closed spans, misses, covered bytes between first and last ret)."""
    closed = misses = covered = 0
    for data in segments:
        anchors = clean_returns(data)
        if len(anchors) >= 2:
            covered += anchors[-1] - anchors[0]
        for start, end in zip(anchors, anchors[1:]):
            cursor = start
            ok = False
            while cursor + 2 <= len(data) and cursor <= end:
                if cursor == end:
                    ok = True
                    break
                word = _u16(data, cursor)
                step = 4 if (word & 0x8000) and cursor + 4 <= len(data) else 2
                if cursor < end < cursor + step:
                    break
                cursor += step
            closed += ok
            misses += not ok
    return closed, misses, covered


def prove() -> dict[str, object]:
    table = load_16(DEFAULT_16)
    if not table[RET].startswith("SQ.ret"):
        raise AssertionError(table[RET])
    if table[NOP] != "SQ.nop":
        raise AssertionError(table[NOP])
    if not table[DELAY_XC].startswith("LS0.modr"):
        raise AssertionError(table[DELAY_XC])

    images = {
        "cp_X164": type1("cp_X164.bin"),
        "cp_X450": type1("cp_X450.bin"),
        "cp_X451": type1("cp_X451.bin"),
        "dsp_X164": type1("dsp_X164.bin"),
        "dsp_X450": type1("dsp_X450.bin"),
        "dsp_X451": type1("dsp_X451.bin"),
    }
    report: dict[str, object] = {}
    for name, segments in images.items():
        counts = delay_counts(segments)
        total = sum(counts.values())
        report[f"{name}_clean_ret"] = total
        report[f"{name}_delay_nop"] = counts[NOP]
        report[f"{name}_delay_5c10"] = counts[DELAY_XC]
        if total < 50:
            raise AssertionError(f"{name} clean returns {total}")
        closed, misses, covered = length_closure(segments)
        size = sum(len(segment) for segment in segments)
        report[f"{name}_spans"] = closed
        report[f"{name}_span_misses"] = misses
        report[f"{name}_coverage"] = round(covered / size, 4) if size else 0
        if misses != 0:
            raise AssertionError(f"{name} bit15 walk missed {misses} clean returns")
        if name != "cp_X164" and covered * 100 < size * 97 and name.startswith("cp_X4"):
            raise AssertionError(f"{name} coverage {covered}/{size}")

    if not _at_least(report["cp_X164_delay_nop"], report["cp_X164_clean_ret"], 7, 10):
        raise AssertionError("X164 clean ret is not followed by nop")
    if report["cp_X164_delay_5c10"] != 0 or report["dsp_X164_delay_5c10"] != 0:
        raise AssertionError("X164 uses the XC4500 delay slot")
    for name in ("cp_X450", "cp_X451", "dsp_X450", "dsp_X451"):
        if not _at_least(report[f"{name}_delay_5c10"], report[f"{name}_clean_ret"], 65, 100):
            raise AssertionError(f"{name} delay slot {report[f'{name}_delay_5c10']}/{report[f'{name}_clean_ret']}")
        other = report[f"{name}_clean_ret"] - report[f"{name}_delay_5c10"]
        if other < 10:
            raise AssertionError(f"{name} delay slot looks fused into ret")
    for name in ("cp_X450", "cp_X451", "dsp_X450", "dsp_X451", "cp_X164", "dsp_X164"):
        if report[f"{name}_coverage"] < 0.97:
            raise AssertionError(f"{name} coverage {report[f'{name}_coverage']}")
    return report


def main() -> None:
    report = prove()
    print("XC4500 structural proof passed")
    print("endpoint closure only; a compensating pair of wrong widths is not excluded")
    print("coverage is between the first and last clean return, not the remaining bytes")
    for key in sorted(report):
        print(f"  {key}: {report[key]}")


if __name__ == "__main__":
    main()
