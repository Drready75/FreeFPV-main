#!/usr/bin/env python3
"""Inspect CEVA-X164 word candidates without claiming packet or operand decode.

The public ``external/seewa-eks`` table is a CEVA-X1622 table produced by
writing one halfword into otherwise zero-filled memory and asking TRACE32 to
disassemble at that address.  Its text is therefore a zero-tail exemplar, not
a decode of the following halfword in this firmware.

DJI's X164 binary is also a record container, not a flat instruction image.
By default this tool scans only type-1 (code-like) record payloads, excludes
32-byte record headers, and displays each record's logical address.  The
X1622 width/family labels remain hypotheses for X1643.  No operand, branch
target, string cross-reference, or complete VLIW packet is inferred.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    from tools.ceva_record_container import (
        RECORD_HEADER_SIZE,
        ContainerError,
        Record,
        parse_records,
        record_at_file_offset,
    )
except ModuleNotFoundError:  # Direct execution from the tools directory.
    from ceva_record_container import (  # type: ignore[no-redef]
        RECORD_HEADER_SIZE,
        ContainerError,
        Record,
        parse_records,
        record_at_file_offset,
    )

DEFAULT_TABLE = (
    Path(__file__).resolve().parents[1]
    / "external/seewa-eks/info/t32_insn_bruteforce/insn_16.txt"
)

# Preserve the explorer's public error name for existing callers.
ExplorerError = ContainerError


@dataclass(frozen=True)
class Candidate:
    """One aligned word candidate under the public X1622 hypotheses."""

    offset: int
    word: int
    zero_tail_text: str
    family_hint: str | None
    possible_width: int | None
    raw_second_halfword: int | None
    second_halfword_available: bool | None
    possible_vliw_next: bool | None
    packet_control_kind: str | None
    zero_tail_operations: int

    @property
    def search_text(self) -> str:
        if self.family_hint is not None:
            return self.family_hint
        if self.packet_control_kind is not None:
            return f"{self.packet_control_kind} {self.zero_tail_text}"
        return self.zero_tail_text


# These ranges do not expose an instruction family of their own in the public
# zero-tail table.  0x3dxx controls how many zero instructions TRACE32 shows;
# every 0xf400..0xfbff entry instead shows the following zero word as SC.cmps.
# Treating either range as an ordinary 16/32-bit instruction fabricates packet
# boundaries, so the packet shape is intentionally left unresolved.
def packet_control_kind(word: int) -> str | None:
    if word & 0xFF00 == 0x3D00:
        return "x1622-3dxx-packet-control-candidate"
    if 0xF400 <= word <= 0xFBFF:
        return "x1622-f4xx-fbxx-packet-control-candidate"
    return None


def parse_number(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an integer: {value}") from exc


def load_table(path: Path) -> dict[int, str]:
    """Load the complete public word-to-zero-tail-text lookup table."""
    table: dict[int, str] = {}
    for line_number, raw_line in enumerate(
        path.read_text(errors="replace").splitlines(), start=1
    ):
        match = re.match(r"^0x([0-9A-Fa-f]+)\s+(.*)$", raw_line.strip())
        if match is None:
            continue
        word = int(match.group(1), 16)
        if not 0 <= word <= 0xFFFF:
            raise ExplorerError(f"word outside 16-bit range at {path}:{line_number}")
        if word in table:
            raise ExplorerError(f"duplicate word {word:#06x} at {path}:{line_number}")
        table[word] = match.group(2)
    if set(table) != set(range(0x10000)):
        raise ExplorerError(f"expected every 16-bit word exactly once in {path}")
    return table


def _word_at(image: bytes, offset: int, *, end: int | None = None) -> int:
    limit = len(image) if end is None else min(end, len(image))
    if offset < 0 or offset + 2 > limit:
        raise ExplorerError(f"16-bit word at {offset:#x} is outside the selected payload")
    return int.from_bytes(image[offset : offset + 2], "little")


def inspect_candidate(
    image: bytes,
    offset: int,
    table: dict[int, str],
    *,
    payload_end: int | None = None,
) -> Candidate:
    """Classify one aligned word without asserting an instruction boundary."""
    if offset & 1:
        raise ExplorerError(f"candidate offset must be 2-byte aligned: {offset:#x}")
    word = _word_at(image, offset, end=payload_end)
    text = table[word]
    control_kind = packet_control_kind(word)

    if control_kind is not None:
        return Candidate(
            offset=offset,
            word=word,
            zero_tail_text=text,
            family_hint=None,
            possible_width=None,
            raw_second_halfword=None,
            second_halfword_available=None,
            possible_vliw_next=None,
            packet_control_kind=control_kind,
            zero_tail_operations=text.count(" || ") + 1,
        )

    possible_width = 4 if word & 0x8000 else 2
    raw_second = None
    second_available = possible_width == 2
    if possible_width == 4:
        limit = len(image) if payload_end is None else min(payload_end, len(image))
        second_available = offset + 4 <= limit
        if second_available:
            raw_second = _word_at(image, offset + 2, end=payload_end)

    # For an ordinary 0xc000..0xffff candidate, text after the first || is
    # TRACE32's decode of zero-filled following memory, not this firmware.
    family_hint = text.split(" || ", 1)[0]
    return Candidate(
        offset=offset,
        word=word,
        zero_tail_text=text,
        family_hint=family_hint,
        possible_width=possible_width,
        raw_second_halfword=raw_second,
        second_halfword_available=second_available,
        possible_vliw_next=bool(word & 0x4000) if possible_width == 4 else False,
        packet_control_kind=None,
        zero_tail_operations=text.count(" || ") + 1,
    )


def format_candidate(
    candidate: Candidate,
    *,
    record: Record | None = None,
    raw_base: int | None = None,
) -> str:
    """Format a candidate while preserving every uncertainty."""
    location = f"file={candidate.offset:#08x}"
    if record is not None:
        location += (
            f" logical={record.logical_address(candidate.offset):#010x}"
            f" type={record.record_type}"
        )
    elif raw_base is not None:
        location += f" display={raw_base + candidate.offset:#010x}"

    raw = f"{candidate.word:04x}"
    details: list[str] = []
    if candidate.packet_control_kind is not None:
        family = candidate.packet_control_kind
        details.extend(
            [
                "packet-shape-unresolved",
                f"zero-tail-operations={candidate.zero_tail_operations}",
                f"zero-tail-text={candidate.zero_tail_text!r}",
            ]
        )
    else:
        family = candidate.family_hint or "unknown"
        details.append(f"x1622-possible-{candidate.possible_width * 8}-bit")
        if candidate.raw_second_halfword is not None:
            raw += f" {candidate.raw_second_halfword:04x}"
            details.append(f"raw-second-halfword=0x{candidate.raw_second_halfword:04x}")
        elif candidate.possible_width == 4 and not candidate.second_halfword_available:
            details.append("raw-second-halfword-unavailable")
        if candidate.possible_vliw_next:
            details.append("x1622-possible-vliw-next")
        details.append("zero-tail-family-hint")
    return f"candidate {location}  {raw:<10}  {family}  [{', '.join(details)}]"


def selected_records(
    records: tuple[Record, ...], record_type: str
) -> tuple[Record, ...]:
    if record_type == "all":
        return tuple(record for record in records if record.size)
    wanted = int(record_type)
    return tuple(record for record in records if record.record_type == wanted and record.size)


def find_words(
    image: bytes,
    table: dict[int, str],
    pattern: re.Pattern[str],
    ranges: tuple[tuple[int, int], ...],
) -> list[int]:
    """Find aligned candidates in explicit payload ranges."""
    matches: list[int] = []
    for start, end in ranges:
        aligned_start = start + (start & 1)
        for offset in range(aligned_start, end - 1, 2):
            candidate = inspect_candidate(image, offset, table, payload_end=end)
            if pattern.search(candidate.search_text):
                matches.append(offset)
    return matches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("firmware", type=Path, help="offline X164 image to inspect")
    parser.add_argument("--table", type=Path, default=DEFAULT_TABLE, help="X1622 lookup table")
    parser.add_argument("--offset", type=parse_number, help="file offset of an aligned candidate")
    parser.add_argument("--length", type=parse_number, default=0x80, help="bytes to preview")
    parser.add_argument("--find", help="regex over conservative family/control text")
    parser.add_argument("--limit", type=int, default=32, help="maximum --find candidates to show")
    parser.add_argument(
        "--record-type",
        choices=("1", "2", "all"),
        default="1",
        help="container record type to inspect (default: 1/code-like)",
    )
    parser.add_argument("--raw", action="store_true", help="treat firmware as a flat raw blob")
    parser.add_argument(
        "--base",
        type=parse_number,
        help="display-only base for --raw; never used for record-container addresses",
    )
    args = parser.parse_args(argv)

    if args.offset is None and args.find is None:
        parser.error("provide --offset for a preview or --find for a word-level scan")
    if args.length <= 0:
        parser.error("--length must be positive")
    if args.limit <= 0:
        parser.error("--limit must be positive")
    if args.base is not None and not args.raw:
        parser.error("--base is valid only with --raw")

    try:
        image = args.firmware.read_bytes()
        table = load_table(args.table)
        records: tuple[Record, ...] | None = None
        ranges: tuple[tuple[int, int], ...]
        scan_records: tuple[Record, ...] = ()
        if args.raw:
            ranges = ((0, len(image)),)
        else:
            records = parse_records(image)
            scan_records = selected_records(records, args.record_type)
            ranges = tuple((record.payload_offset, record.payload_end) for record in scan_records)

        if args.find is not None:
            pattern = re.compile(args.find)
            matches = find_words(image, table, pattern, ranges)
            scope = "raw blob" if args.raw else f"record type {args.record_type} payloads"
            print(
                f"aligned word candidates for /{pattern.pattern}/ in {scope}: {len(matches)} "
                f"(showing at most {args.limit}; instruction boundaries are unproven)"
            )
            for offset in matches[: args.limit]:
                record = None
                end = len(image)
                if records is not None:
                    record, location = record_at_file_offset(records, offset)
                    if location != "payload":
                        raise ExplorerError(f"internal scan selected record header at {offset:#x}")
                    end = record.payload_end
                candidate = inspect_candidate(image, offset, table, payload_end=end)
                print(format_candidate(candidate, record=record, raw_base=args.base))

        if args.offset is not None:
            if args.offset < 0 or args.offset >= len(image):
                raise ExplorerError(f"offset {args.offset:#x} is outside {args.firmware}")
            offset = args.offset - (args.offset & 1)
            record = None
            end = min(len(image), offset + args.length)
            if records is not None:
                record, location = record_at_file_offset(records, offset)
                if location == "header":
                    raise ExplorerError(
                        f"offset {offset:#x} is in the 32-byte header of record "
                        f"type {record.record_type} at {record.header_offset:#x}"
                    )
                if args.record_type != "all" and record.record_type != int(args.record_type):
                    raise ExplorerError(
                        f"offset {offset:#x} is in record type {record.record_type}; "
                        f"select --record-type {record.record_type} or all explicitly"
                    )
                end = min(end, record.payload_end)
            print(
                f"aligned candidate preview {args.firmware.name}: {offset:#x}:{end:#x}; "
                "X1622 labels are hypotheses, not X1643 packet decode"
            )
            while offset + 2 <= end:
                candidate = inspect_candidate(image, offset, table, payload_end=end)
                print(format_candidate(candidate, record=record, raw_base=args.base))
                offset += 2
    except (OSError, ExplorerError, ValueError, re.error) as exc:
        print(f"x164_packet_explorer: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
