#!/usr/bin/env python3
"""Disassemble DJI CEVA-X1643 images from the public X1622 TRACE32 oracle.

The 16-bit oracle is complete.  The 32-bit oracle enumerates bits 31:8 with
bits 7:0 fixed at zero and bit 30 (the VLIW "combine with next" flag) clear.
Operand fields proved to live entirely in bits 31:8 are filled in for the real
low byte.  Bits 7:0 are not in the oracle; a nonzero low byte is printed and
is not guessed, except the two full-width encodings TRACE32 has published.

This is an X1622/X1643 decoder.  On XC4500 the same bit-15 length rule is
proved between clean returns (see ``tools/ceva_xc4500_proof.py``): about 98%
of type-1 bytes, zero misses.  16-bit mnemonics at those boundaries are the
oracle text.  32-bit bits 7:0 are still not recovered.
"""

from __future__ import annotations

import argparse
import json
import lzma
import random
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

try:
    from tools.ceva_record_container import logical_segments, parse_records
except ModuleNotFoundError:
    from ceva_record_container import logical_segments, parse_records

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_16 = ROOT / "external/seewa-eks/info/t32_insn_bruteforce/insn_16.txt"
DEFAULT_32 = ROOT / "external/seewa-eks/info/t32_insn_bruteforce/insn_32_0x100.txt.xz"
LINE_RE = re.compile(r"^0x([0-9A-Fa-f]+)\s+(.*)$")
TOKEN_RE = re.compile(
    r"-?0x[0-9A-Fa-f]+|(?<![A-Za-z])(prs|prg|pra|mod|pr|r|s|a|b|c|d|g|v)(\d+)([hl]?)"
)
BRANCH_RE = re.compile(r"^SQ\.(?:brr|br|callr|call|brar|callar)\b")


@dataclass(frozen=True)
class Field:
    """``value = sign_extend(enc[enc_lsb+width-1:enc_lsb]) << shift``."""

    enc_lsb: int
    shift: int
    width: int
    signed: bool

    @property
    def touches_low_byte(self) -> bool:
        return self.enc_lsb < 8

    def extract(self, enc: int) -> int:
        raw = (enc >> self.enc_lsb) & ((1 << self.width) - 1)
        if self.signed and self.width and raw & (1 << (self.width - 1)):
            raw -= 1 << self.width
        return raw << self.shift


@dataclass
class Insn:
    address: int
    raw: bytes
    text: str
    kind: str
    bundles_next: bool = False
    target: int | None = None
    labels: tuple[str, ...] = ()


# Confidence labels.  XC_LENGTH_PROVED means the instruction lies in a span
# whose bit-15 walk hits the next clean return.  That is endpoint closure, not
# a proof that no compensating pair of wrong widths exists.  Bytes outside
# those spans are XC_BOUNDARY_UNKNOWN, including the roughly 2% of type-1
# that is not between the first and last clean return.
LABEL_LENGTH = "XC_LENGTH_PROVED"
LABEL_ORACLE16 = "X1622_ORACLE_DECODE"
LABEL_BRR = "XC_BRR_LOW8_ZERO"
LABEL_LOW8 = "XC_LOW8_UNKNOWN"
LABEL_BOUNDARY = "XC_BOUNDARY_UNKNOWN"
_RET_WORD = 0x3C1F


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def clean_return_offsets(data: bytes) -> list[int]:
    """0x3C1F sites a preceding 32-bit instruction cannot consume."""
    found: list[int] = []
    for offset in range(2, len(data) - 1, 2):
        if _u16(data, offset) == _RET_WORD and (_u16(data, offset - 2) & 0x8000) == 0:
            found.append(offset)
    return found


def proved_length_offsets(data: bytes) -> set[int]:
    """Instruction starts inside bit-15-closed clean-return spans, plus the landing return."""
    proved: set[int] = set()
    anchors = clean_return_offsets(data)
    for start, end in zip(anchors, anchors[1:]):
        cursor = start
        starts: list[int] = []
        ok = False
        while cursor + 2 <= len(data) and cursor <= end:
            if cursor == end:
                ok = True
                break
            starts.append(cursor)
            word = _u16(data, cursor)
            step = 4 if (word & 0x8000) and cursor + 4 <= len(data) else 2
            if cursor < end < cursor + step:
                break
            cursor += step
        if ok:
            proved.update(starts)
            proved.add(end)
    return proved


def label_insns(data: bytes, base: int, insns: list[Insn]) -> None:
    proved = proved_length_offsets(data)
    for insn in insns:
        offset = insn.address - base
        if offset not in proved:
            insn.labels = (LABEL_BOUNDARY,)
            continue
        labels = [LABEL_LENGTH]
        if insn.kind == "x1622-16":
            labels.append(LABEL_ORACLE16)
        elif insn.kind == "x1622-32" and len(insn.raw) >= 4:
            low8 = insn.raw[2]
            family = insn.text.split(None, 1)[0] if insn.text else ""
            if family.startswith("SQ.brr") and low8 == 0 and "low8=" not in insn.text:
                labels.append(LABEL_BRR)
            elif low8 != 0:
                labels.append(LABEL_LOW8)
        insn.labels = tuple(labels)


def load_16(path: Path) -> dict[int, str]:
    table: dict[int, str] = {}
    for line in path.read_text(errors="replace").splitlines():
        match = LINE_RE.match(line.strip())
        if match:
            table[int(match.group(1), 16)] = match.group(2)
    if len(table) != 0x10000:
        raise RuntimeError(f"16-bit oracle has {len(table)} rows, expected 65536")
    return table


def tokenize(text: str) -> tuple[str, tuple[int, ...], tuple[str, ...]]:
    """Split oracle text into a template plus immediate (`i`) and register (`r`) slots."""
    slots: list[int] = []
    kinds: list[str] = []

    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("0x") or token.startswith("-0x"):
            slots.append(int(token, 16))
            kinds.append("i")
            return "⟦I⟧"
        slots.append(int(match.group(2)))
        kinds.append("r")
        return f"{match.group(1)}⟦R⟧{match.group(3)}"

    return TOKEN_RE.sub(repl, text), tuple(slots), tuple(kinds)


def _values_match(extracted: int, sample: int) -> bool:
    if extracted == sample:
        return True
    return extracted < 0 and (extracted & 0xFFFFFFFF) == (sample & 0xFFFFFFFF)


def solve_slot(pairs: list[tuple[int, int]]) -> Field | None:
    """Recover one linear field from oracle rows.  None if it is not linear."""
    if len(pairs) < 2:
        return None
    varying: list[int] = []
    for bit in range(32):
        first = (pairs[0][1] >> bit) & 1
        if any(((value >> bit) & 1) != first for _, value in pairs):
            varying.append(bit)
    if not varying:
        return None
    shift = varying[0]
    if any(bit < shift for bit in varying):
        return None
    options: dict[int, list[int]] = {}
    for bit in varying:
        found: list[int] = []
        for enc_bit in range(32):
            enc_first = (pairs[0][0] >> enc_bit) & 1
            if all(((enc >> enc_bit) & 1) == enc_first for enc, _ in pairs):
                continue
            if all(((value >> bit) & 1) == ((enc >> enc_bit) & 1) for enc, value in pairs):
                found.append(enc_bit)
        if not found:
            return None
        options[bit] = found

    best: Field | None = None
    for enc_lsb in options[shift]:
        width = 1
        while shift + width in options and (enc_lsb + width) in options[shift + width]:
            width += 1
        for signed in (False, True):
            field = Field(enc_lsb, shift, width, signed)
            if all(_values_match(field.extract(enc), value) for enc, value in pairs):
                # Prefer the signed form when the oracle prints a sign-extended word.
                if best is None or (signed and any(value > 0x7FFFFFFF for _, value in pairs)):
                    best = field
                if best is not None and not signed and best.signed and not any(
                    value > 0x7FFFFFFF for _, value in pairs
                ):
                    best = field
    return best


def format_immediate(value: int) -> str:
    if value < 0:
        return f"-0x{-value:X}"
    return f"0x{value:X}"


def render(
    template: str,
    values: list[int],
    kinds: tuple[str, ...],
    marks: tuple[str, ...] = (),
) -> str:
    slot = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal slot
        kind = kinds[slot]
        value = values[slot]
        mark = marks[slot] if slot < len(marks) else ""
        slot += 1
        body = str(value) if kind == "r" else format_immediate(value)
        return body + mark

    rendered = re.sub(r"⟦[IR]⟧", repl, template)
    if slot != len(values):
        raise RuntimeError(f"template slot mismatch in {template!r}")
    return rendered


def _displacement(text: str) -> int | None:
    if not BRANCH_RE.match(text):
        return None
    match = re.search(r"(-?)0x([0-9A-Fa-f]+)", text)
    if not match:
        return None
    value = int(match.group(2), 16)
    if match.group(1):
        return -value
    if value & 0x80000000:
        value -= 0x100000000
    return value


def packet_prefix(word: int) -> str | None:
    """0x3Dxx is the X1622 zero-tail packet prefix, not the cmps bundle it prints."""
    if 0x3D00 <= word <= 0x3DFF:
        slots = min(12, 1 + (word & 0x07) + ((word >> 3) & 0x07))
        return f"SQ.prefix slots={slots}"
    return None


def masked_key(enc: int) -> int:
    return enc & ~0xFF & ~0x40000000


def lookup_32(path: Path, keys: set[int]) -> dict[int, str]:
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
    return found


def learn_fields(
    path: Path, templates: set[str], *, sample_size: int = 256
) -> tuple[dict[str, list[Field | None]], dict[str, tuple[bool, ...]]]:
    """Sample the 32-bit oracle and solve fields for templates this image uses."""
    buckets: dict[str, list[tuple[int, tuple[int, ...]]]] = {key: [] for key in templates}
    seen = {key: 0 for key in templates}
    rng = random.Random(0)
    opener = lzma.open if path.suffix == ".xz" else open
    with opener(path, "rt", errors="replace") as stream:
        for line_number, line in enumerate(stream, start=1):
            match = LINE_RE.match(line.strip())
            if not match:
                continue
            text = match.group(2)
            if text.startswith("undef"):
                continue
            template, slots, _kinds = tokenize(text)
            bucket = buckets.get(template)
            if bucket is None:
                continue
            encoded = int(match.group(1), 16)
            seen[template] += 1
            item = (encoded, slots)
            if len(bucket) < sample_size:
                bucket.append(item)
            else:
                pick = rng.randrange(seen[template])
                if pick < sample_size:
                    bucket[pick] = item
            if line_number % 1000000 == 0:
                print(f"  field scan {line_number}", flush=True)
    solved: dict[str, list[Field | None]] = {}
    invariant: dict[str, tuple[bool, ...]] = {}
    for template, samples in buckets.items():
        if len(samples) < 2:
            continue
        width = len(samples[0][1])
        usable = [item for item in samples if len(item[1]) == width]
        solved[template] = [
            solve_slot([(enc, slots[index]) for enc, slots in usable])
            for index in range(width)
        ]
        invariant[template] = tuple(
            len({slots[index] for _, slots in usable}) == 1 for index in range(width)
        )
    return solved, invariant


def decode_segment(
    data: bytes,
    base: int,
    table16: dict[int, str],
    table32: dict[int, str],
    fields: dict[str, list[Field | None]],
    invariant: dict[str, tuple[bool, ...]],
) -> list[Insn]:
    insns: list[Insn] = []
    offset = 0
    while offset + 2 <= len(data):
        address = base + offset
        word0 = int.from_bytes(data[offset : offset + 2], "little")
        prefix = packet_prefix(word0)
        if prefix is not None:
            insns.append(Insn(address, data[offset : offset + 2], prefix, "prefix"))
            offset += 2
            continue
        if word0 & 0x8000:
            if offset + 4 > len(data):
                insns.append(
                    Insn(address, data[offset:], f".hword 0x{word0:04x}", "truncated")
                )
                break
            word1 = int.from_bytes(data[offset + 2 : offset + 4], "little")
            encoded = (word0 << 16) | word1
            bundles = bool(encoded & 0x40000000)
            key = masked_key(encoded)
            text = table32.get(key)
            kind = "x1622-32"
            if text is None:
                text = f"undef 0x{encoded:08x}"
                kind = "missing-32"
            elif not text.startswith("undef"):
                template, corpus_slots, kinds = tokenize(text)
                solved = fields.get(template)
                fixed = invariant.get(template)
                if solved is not None and len(solved) == len(corpus_slots):
                    values: list[int] = []
                    marks: list[str] = []
                    replaced = False
                    for index, field in enumerate(solved):
                        if field is not None and not field.touches_low_byte:
                            values.append(field.extract(encoded & ~0x40000000))
                            marks.append("")
                            replaced = True
                        else:
                            values.append(corpus_slots[index])
                            uncertain = bool(
                                (encoded & 0xFF)
                                and fixed
                                and fixed[index]
                                and field is None
                            )
                            marks.append("?" if uncertain else "")
                            replaced = replaced or uncertain
                    if replaced:
                        text = render(template, values, kinds, tuple(marks))
            low8 = encoded & 0xFF
            if low8 and kind == "x1622-32":
                text = f"{text}    ; low8=0x{low8:02x}"
            if bundles and kind == "x1622-32":
                text = f"{text} ||"
            target = None
            disp = _displacement(text)
            if disp is not None and "low8=" not in text.split(";")[0]:
                # Displacement fields solved above bit 7 stay valid with a low byte.
                target = (address + disp) & 0xFFFFFFFF
            insns.append(
                Insn(address, data[offset : offset + 4], text, kind, bundles, target)
            )
            offset += 4
            continue
        text = table16.get(word0, f"undef 0x{word0:04x}")
        kind = "undef-16" if text.startswith("undef") else "x1622-16"
        target = None
        disp = _displacement(text)
        if disp is not None and kind == "x1622-16":
            target = (address + disp) & 0xFFFFFFFF
        insns.append(Insn(address, data[offset : offset + 2], text, kind, False, target))
        offset += 2
    return insns


def collect_keys(data: bytes) -> set[int]:
    keys: set[int] = set()
    offset = 0
    while offset + 2 <= len(data):
        word0 = int.from_bytes(data[offset : offset + 2], "little")
        if packet_prefix(word0) is not None or not (word0 & 0x8000):
            offset += 2
            continue
        if offset + 4 > len(data):
            break
        word1 = int.from_bytes(data[offset + 2 : offset + 4], "little")
        keys.add(masked_key((word0 << 16) | word1))
        offset += 4
    return keys


def type1_segments(image: bytes):
    records = parse_records(image)
    return [segment for segment in logical_segments(image, records) if segment.record_type == 1]


def format_insn(insn: Insn) -> str:
    raw = " ".join(f"{byte:02x}" for byte in insn.raw)
    target = f"  -> 0x{insn.target:08x}" if insn.target is not None else ""
    labels = f"  [{','.join(insn.labels)}]" if insn.labels else ""
    return f"{insn.address:08x}: {raw:<12} {insn.text}{target}{labels}"


def summarize(insns: list[Insn], nop_hits: tuple[int, int]) -> dict[str, object]:
    kinds = Counter(insn.kind for insn in insns)
    low8 = sum(1 for insn in insns if "low8=" in insn.text)
    landed, total = nop_hits
    return {
        "instructions": len(insns),
        "kinds": dict(kinds),
        "low8_annotated": low8,
        "branch_targets": sum(1 for insn in insns if insn.target is not None),
        "nop_on_walker_boundary": landed,
        "nop_halfwords": total,
        "nop_boundary_ratio": (landed / total) if total else None,
        "labels": dict(Counter(label for insn in insns for label in insn.labels)),
    }


def nop_sync(data: bytes, base: int, insns: list[Insn]) -> tuple[int, int]:
    boundaries = {insn.address for insn in insns}
    total = landed = 0
    for offset in range(0, len(data) - 1, 2):
        if int.from_bytes(data[offset : offset + 2], "little") == 0x3CA0:
            total += 1
            if base + offset in boundaries:
                landed += 1
    return landed, total


def decode_image(
    image_path: Path,
    table16: dict[int, str],
    table32: dict[int, str],
    fields: dict[str, list[Field | None]],
    invariant: dict[str, tuple[bool, ...]],
) -> tuple[list[tuple[int, list[Insn]]], dict[str, object]]:
    image = image_path.read_bytes()
    segments = type1_segments(image)
    decoded: list[tuple[int, list[Insn]]] = []
    all_insns: list[Insn] = []
    nop_landed = nop_total = 0
    for segment in segments:
        insns = decode_segment(
            segment.data, segment.address, table16, table32, fields, invariant
        )
        label_insns(segment.data, segment.address, insns)
        decoded.append((segment.address, insns))
        all_insns.extend(insns)
        landed, total = nop_sync(segment.data, segment.address, insns)
        nop_landed += landed
        nop_total += total
    return decoded, summarize(all_insns, (nop_landed, nop_total))


def write_listing(path: Path, image_name: str, decoded, stats: dict[str, object]) -> None:
    lines = [
        f"; {image_name} type-1 listing from the public CEVA-X1622 oracle",
        "; 16-bit rows are exact X1622 text.  On XC4500, bit 15 is the proved",
        "; length bit between clean returns (ceva_xc4500_proof.py).  That is",
        "; endpoint closure for ~98% of type-1, not a proof of the other ~2%",
        "; and not a proof against a compensating pair of wrong widths.",
        "; Labels: XC_LENGTH_PROVED, X1622_ORACLE_DECODE, XC_BRR_LOW8_ZERO,",
        "; XC_LOW8_UNKNOWN, XC_BOUNDARY_UNKNOWN.",
        "; 32-bit fields are exact only when they live in bits 31:8.",
        "; A '?' slot did not vary in the oracle, so a nonzero low8 may own it.",
        "; '->' is pc+displacement.",
        "; SQ.prefix is the 0x3Dxx packet marker; its slot count is the zero-tail",
        "; TRACE32 width, not a proved packet length.",
        f"; stats {json.dumps(stats, sort_keys=True)}",
        "",
    ]
    for address, insns in decoded:
        lines.append(f"; segment 0x{address:08x}")
        for insn in insns:
            lines.append(format_insn(insn))
        lines.append("")
    path.write_text("\n".join(lines) + "\n")


def build_16bit_fields(table16: dict[int, str]) -> dict[str, object]:
    groups: dict[str, list[tuple[int, tuple[int, ...]]]] = {}
    for word, text in table16.items():
        if word & 0x8000 or text.startswith("undef"):
            continue
        template, slots, _kinds = tokenize(text)
        groups.setdefault(template, []).append((word, slots))
    recovered: dict[str, object] = {}
    for template, samples in groups.items():
        if len(samples) < 4 or not samples[0][1]:
            continue
        fields = []
        ok = False
        for index in range(len(samples[0][1])):
            field = solve_slot([(word, slots[index]) for word, slots in samples])
            if field is None:
                fields.append(None)
            else:
                ok = True
                fields.append(
                    {
                        "enc_lsb": field.enc_lsb,
                        "shift": field.shift,
                        "width": field.width,
                        "signed": field.signed,
                    }
                )
        if ok:
            recovered[template] = {"samples": len(samples), "fields": fields}
    return recovered


def self_check() -> None:
    """Oracle facts that do not need the 32-bit corpus."""
    # 16-bit brr: displacement bit 1 lives at halfword bit 3, bit 0 is not stored.
    pairs = []
    for bit in range(6):
        word = 0x3000 | (1 << (3 + bit))
        pairs.append((word, 1 << (bit + 1)))
    pairs.append((0x3000, 0))
    field = solve_slot(pairs)
    if field != Field(3, 1, 6, False):
        raise RuntimeError(f"16-bit brr field recovered as {field}")
    # Published 32-bit branch: bits 20:8, signed, aligned by 4.  Low byte unused.
    brr = []
    for step in range(16):
        enc = 0x9AA00000 | (step << 8)
        brr.append((enc, step << 2))
    enc = 0x9ABFF800
    raw = (enc >> 8) & 0x1FFF
    if raw & 0x1000:
        raw -= 0x2000
    brr.append((enc, raw << 2))
    field = solve_slot(brr)
    if field is None or field.extract(0x9ABFF81F & ~0xFF) != -0x20:
        raise RuntimeError(f"32-bit brr field recovered as {field}")
    template, slots, kinds = tokenize("LS0.ld{b,u} (r0)+#-0x4,c6l,?prs2")
    if template != "LS0.ld{b,u} (r⟦R⟧)+#⟦I⟧,c⟦R⟧l,?prs⟦R⟧":
        raise RuntimeError(template)
    if slots != (0, -4, 6, 2):
        raise RuntimeError(slots)
    if render(template, list(slots), kinds) != "LS0.ld{b,u} (r0)+#-0x4,c6l,?prs2":
        raise RuntimeError(render(template, list(slots), kinds))
    template, slots, kinds = tokenize("SQ.brr{ds1} 0x4,?prs3")
    if "ds⟦" in template or slots != (4, 3):
        raise RuntimeError((template, slots))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="*", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "work/ceva-listings")
    parser.add_argument("--table16", type=Path, default=DEFAULT_16)
    parser.add_argument("--table32", type=Path, default=DEFAULT_32)
    args = parser.parse_args()
    self_check()
    images = args.images or [
        ROOT / "work/fw/cp_X164.bin",
        ROOT / "work/fw/cp_X450.bin",
        ROOT / "work/fw/cp_X451.bin",
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    print("loading 16-bit oracle")
    table16 = load_16(args.table16)
    field_path = args.out / "x1622_16bit_fields.json"
    if not field_path.exists():
        print("recovering 16-bit fields")
        recovered = build_16bit_fields(table16)
        field_path.write_text(json.dumps(recovered, indent=2, sort_keys=True) + "\n")
        print(f"  {len(recovered)} templates -> {field_path}")
    loaded = [(image, image.read_bytes()) for image in images]
    keys: set[int] = set()
    for image, blob in loaded:
        segments = type1_segments(blob)
        image_keys: set[int] = set()
        for segment in segments:
            image_keys |= collect_keys(segment.data)
        print(f"{image.name}: {len(segments)} type-1 segments, {len(image_keys)} 32-bit keys")
        keys |= image_keys
    print(f"looking up {len(keys)} shared 32-bit keys")
    table32 = lookup_32(args.table32, keys)
    templates = {
        tokenize(text)[0]
        for text in table32.values()
        if not text.startswith("undef")
    }
    print(f"solving {len(templates)} templates")
    fields, invariant = learn_fields(args.table32, templates)
    proved = sum(
        1
        for solved in fields.values()
        for field in solved
        if field is not None and not field.touches_low_byte
    )
    print(f"proved high-bit fields: {proved}")
    summaries = {}
    for image, _blob in loaded:
        decoded, stats = decode_image(image, table16, table32, fields, invariant)
        stats["proved_high_bit_fields"] = proved
        stats["templates"] = len(templates)
        listing = args.out / f"{image.stem}.lst"
        write_listing(listing, image.name, decoded, stats)
        summaries[image.name] = stats
        print(f"wrote {listing}")
        print(json.dumps(stats, sort_keys=True))
    (args.out / "summary.json").write_text(json.dumps(summaries, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
