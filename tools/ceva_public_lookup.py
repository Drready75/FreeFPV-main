#!/usr/bin/env python3
"""Mine public X1622 TRACE32 tables for conservative X164 word hints.

This is not a CEVA-X1643 or XC4500 disassembler.  It maps every aligned
firmware halfword candidate to either an exact public 16-bit X1622 label or a
32-bit *zero-low-byte* lookup hint.  The public compressed corpus enumerates
bits 31:8 and fixes bits 7:0 to zero; operands affected by those missing bits
remain unknown and no instruction boundary, packet, branch target, or xref is
claimed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import lzma
from pathlib import Path
import re
from typing import Iterable

try:
    from .ceva_record_container import LogicalSegment, logical_segments, parse_records
except ImportError:  # direct script execution
    from ceva_record_container import LogicalSegment, logical_segments, parse_records

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_16 = ROOT / "external/seewa-eks/info/t32_insn_bruteforce/insn_16.txt"
DEFAULT_32 = ROOT / "external/seewa-eks/info/t32_insn_bruteforce/insn_32_0x100.txt.xz"
LINE_RE = re.compile(r"^0x([0-9A-Fa-f]+)\s+(.*)$")
DIRECT_BRANCH_RE = re.compile(
    r"^(SQ[.](?:brr|callr|br|call)(?:\{[^}]+\})?)\s+(0x[0-9A-Fa-f]+)"
)
VERIFIED_RELATIVE_BRANCH_PREFIXES = ("SQ.brr",)


class LookupError(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    record_type: int
    address: int
    word0: int
    word1: int | None
    text: str
    kind: str
    low8: int | None = None
    vliw_next: bool = False

    @property
    def family(self) -> str:
        return self.text.split(None, 1)[0] if self.text else "unknown"

    @property
    def raw_hex(self) -> str:
        if self.word1 is None:
            return f"{self.word0:04x}"
        return f"{self.word0:04x} {self.word1:04x}"

    def as_dict(self) -> dict[str, object]:
        branch = partial_direct_branch(self)
        control_slots = public_zero_tail_operations(self.word0)
        return {
            "record_type": self.record_type,
            "address": self.address,
            "raw": self.raw_hex,
            "kind": self.kind,
            "family": self.family,
            "zero_low8_text": self.text,
            "actual_low8": self.low8,
            "vliw_next": self.vliw_next,
            "public_zero_tail_operations": control_slots,
            "partial_direct_branch": branch,
            "warning": (
                "X1622 family hint only; bits7:0, X1643 compatibility, boundary, "
                "packet shape, operands and xrefs are unproven"
            ),
        }


def packet_control_kind(word: int) -> str | None:
    if 0x3D00 <= word <= 0x3DFF:
        return "x1622-3dxx-packet-control"
    if 0xF400 <= word <= 0xFBFF:
        return "x1622-f4xx-fbxx-packet-control"
    return None


def public_zero_tail_operations(word: int) -> int | None:
    """Return only the observed operation count from the public zero-tail row.

    This is not a packet length or an instruction width.  In the X1622 table,
    every 0x3dxx row disassembles zero-filled following memory as repeated
    ``SC.cmps`` slots.  The count repeats over bits 7:6 and is described by
    the formula below.  Every 0xf400..0xfbff row has one such slot.
    """
    kind = packet_control_kind(word)
    if kind == "x1622-3dxx-packet-control":
        low_six = word & 0x3F
        return min(12, 1 + (low_six & 0x07) + ((low_six >> 3) & 0x07))
    if kind == "x1622-f4xx-fbxx-packet-control":
        return 1
    return None


def load_16_table(path: Path) -> dict[int, str]:
    table: dict[int, str] = {}
    for line in path.read_text(errors="replace").splitlines():
        match = LINE_RE.match(line.strip())
        if match:
            table[int(match.group(1), 16)] = match.group(2)
    if len(table) != 0x10000:
        raise LookupError(f"expected 65536 16-bit entries, found {len(table)}")
    return table


def selected_32_hints(path: Path, keys: set[int]) -> dict[int, str]:
    """Stream the 4.2M-row corpus and retain only requested bits31:8 keys."""
    if any(key & 0xFF for key in keys):
        raise LookupError("32-bit lookup keys must have bits7:0 cleared")
    found: dict[int, str] = {}
    opener = lzma.open if path.suffix == ".xz" else open
    with opener(path, "rt", errors="replace") as stream:
        for line in stream:
            match = LINE_RE.match(line.strip())
            if not match:
                continue
            encoded = int(match.group(1), 16)
            if encoded in keys:
                found[encoded] = match.group(2)
                if len(found) == len(keys):
                    break
    missing = keys - found.keys()
    if missing:
        sample = ", ".join(f"{value:#010x}" for value in sorted(missing)[:8])
        raise LookupError(f"32-bit corpus lacks {len(missing)} requested keys: {sample}")
    return found


def candidate_keys(segments: Iterable[LogicalSegment]) -> set[int]:
    """Collect masked 32-bit keys by provisional X1622 stream width."""
    keys: set[int] = set()
    for segment in segments:
        data = segment.data
        offset = 0
        while offset + 2 <= len(data):
            word0 = int.from_bytes(data[offset : offset + 2], "little")
            control = packet_control_kind(word0)
            if control is not None:
                # A control word has no established X1622 width.  Advance one
                # aligned word only to keep scanning candidates; this is not a
                # recovered packet boundary.
                offset += 2
                continue
            if word0 & 0x8000:
                if offset + 4 > len(data):
                    break
                word1 = int.from_bytes(data[offset + 2 : offset + 4], "little")
                encoded = (word0 << 16) | word1
                # X1622 bit 14 of the first halfword is the VLIW "combine
                # with next" dispatch bit.  The public 0x100 corpus scans
                # non-combined instructions, so remove only this bit for
                # the family lookup.
                family_key = encoded & ~0x40000000
                keys.add(family_key & 0xFFFFFF00)
                offset += 4
            else:
                offset += 2
    return keys


def classify_candidates(
    segments: Iterable[LogicalSegment],
    table16: dict[int, str],
    table32: dict[int, str],
) -> Iterable[Candidate]:
    """Yield a provisional X1622-width walk with explicit control gaps.

    Ordinary words follow the X1622 bit-15 width hypothesis.  A 0x3dxx or
    0xf4xx..0xfbxx control is emitted as one raw halfword, then the scan
    resumes at the next aligned word only to preserve coverage.  Neither side
    of such a control is an inferred X1643 instruction or packet boundary.
    """
    for segment in segments:
        data = segment.data
        offset = 0
        while offset + 2 <= len(data):
            address = segment.address + offset
            word0 = int.from_bytes(data[offset : offset + 2], "little")
            control = packet_control_kind(word0)
            if control is not None:
                # Preserve the raw control halfword without inventing a second
                # halfword or width.  Resume at the next aligned word only so
                # later candidates remain visible, not as a packet claim.
                yield Candidate(
                    segment.record_type,
                    address,
                    word0,
                    None,
                    control,
                    control,
                    None,
                    False,
                )
                offset += 2
                continue
            if word0 & 0x8000:
                if offset + 4 > len(data):
                    break
                word1 = int.from_bytes(data[offset + 2 : offset + 4], "little")
                encoded = (word0 << 16) | word1
                family_key = encoded & ~0x40000000
                key = family_key & 0xFFFFFF00
                yield Candidate(
                    segment.record_type,
                    address,
                    word0,
                    word1,
                    table32[key],
                    "x1622-32-zero-low8-hint",
                    encoded & 0xFF,
                    bool(word0 & 0x4000),
                )
                offset += 4
                continue
            yield Candidate(
                segment.record_type,
                address,
                word0,
                None,
                table16[word0],
                "x1622-16-exact-label",
            )
            offset += 2


def partial_direct_branch(candidate: Candidate) -> dict[str, object] | None:
    """Return a complete displacement only for the validated brr family.

    The public seewa-eks memory-server example validates that full encoding
    0x9abff81f and masked corpus row 0x9abff800 both have displacement -0x20.
    That proves bits7:0 do not contribute to `SQ.brr` displacement. It is not
    evidence that `callr`, `br`, or `call` encode their operands the same way.
    A candidate-relative address is shown for orientation only: the candidate
    may not be an X1643 instruction boundary, so it is not a call-graph edge.
    """
    if candidate.kind != "x1622-32-zero-low8-hint":
        return None
    match = DIRECT_BRANCH_RE.match(candidate.text)
    if not match:
        return None
    family = match.group(1)
    raw = int(match.group(2), 16)
    if family.startswith(VERIFIED_RELATIVE_BRANCH_PREFIXES):
        signed = raw - (1 << 32) if raw & 0x80000000 else raw
        return {
            "family": family,
            "displacement": signed,
            "candidate_relative_target": (candidate.address + signed) & 0xFFFFFFFF,
            "relative": True,
            "actual_encoding_low8": candidate.low8,
            "complete_displacement_known": True,
            "candidate_boundary_unproven": True,
            "predicate_complete": False,
        }
    return {
        "family": family,
        "zero_low8_operand": raw,
        "actual_encoding_low8": candidate.low8,
        "complete_displacement_known": False,
        "candidate_boundary_unproven": True,
        "predicate_complete": False,
    }


def load_code_segments(firmware: Path) -> tuple[LogicalSegment, ...]:
    image = firmware.read_bytes()
    return logical_segments(image, parse_records(image), record_types={1})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("firmware", type=Path)
    parser.add_argument("--table16", type=Path, default=DEFAULT_16)
    parser.add_argument("--table32", type=Path, default=DEFAULT_32)
    parser.add_argument("--find", help="regex over public zero-tail labels")
    parser.add_argument("--start-address", type=lambda value: int(value, 0))
    parser.add_argument("--end-address", type=lambda value: int(value, 0))
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--compatibility-only",
        action="store_true",
        help="report family distribution only; required for XC4500 experiments",
    )
    args = parser.parse_args(argv)
    if args.limit <= 0:
        parser.error("--limit must be positive")

    segments = load_code_segments(args.firmware)
    table16 = load_16_table(args.table16)
    keys = candidate_keys(segments)
    table32 = selected_32_hints(args.table32, keys)
    candidates = list(classify_candidates(segments, table16, table32))
    families = Counter(item.family for item in candidates)
    kinds = Counter(item.kind for item in candidates)
    partial_brr_displacements = sum(
        1
        for item in candidates
        if (branch := partial_direct_branch(item)) is not None
        and bool(branch["complete_displacement_known"])
    )
    summary = {
        "firmware": str(args.firmware),
        "logical_type1_bytes": sum(len(segment.data) for segment in segments),
        "provisional_candidates": len(candidates),
        "unique_32bit_masked_keys": len(keys),
        "kinds": dict(kinds),
        "top_families": families.most_common(40),
        "validated_brr_displacement_candidates": partial_brr_displacements,
        "compatibility_warning": (
            "The public corpus is X1622. X1643 labels are hypotheses; XC4500 "
            "results are compatibility statistics only. A brr candidate-relative "
            "address is not a recovered control-flow edge."
        ),
    }
    if args.compatibility_only:
        print(json.dumps(summary, indent=2) if args.json else summary)
        return 0

    pattern = re.compile(args.find) if args.find else None
    selected = [
        item
        for item in candidates
        if (pattern is None or pattern.search(item.text))
        and (args.start_address is None or item.address >= args.start_address)
        and (args.end_address is None or item.address < args.end_address)
    ]
    selected = selected[: args.limit]
    if args.json:
        print(json.dumps({"summary": summary, "candidates": [item.as_dict() for item in selected]}, indent=2))
    else:
        print(json.dumps(summary, indent=2))
        for item in selected:
            low = "" if item.low8 is None else f" low8=0x{item.low8:02x} UNKNOWN"
            combine = " vliw_next=1" if item.vliw_next else ""
            print(
                f"type{item.record_type}@{item.address:#010x} {item.raw_hex:<10} "
                f"{item.kind}: {item.text}{low}{combine}"
            )
            branch = partial_direct_branch(item)
            if branch:
                print(f"  partial-branch={branch}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
