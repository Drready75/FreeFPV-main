#!/usr/bin/env python3
"""Build offline exact-match maps for DJI CEVA record containers.

The default map removes 32-byte record headers, keeps record type as part of
the address-space identity, and reports typed logical addresses.  Exact byte
matches do not imply instruction boundaries, decoded references, or runtime
virtual addresses.

Usage:
    python3 tools/ceva_diff_map.py
    python3 tools/ceva_diff_map.py --show-ranges --min-bytes 128
    python3 tools/ceva_diff_map.py --raw-container  # legacy physical offsets
"""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

try:
    from tools.ceva_record_container import (
        LogicalSegment,
        find_logical,
        logical_segments,
        parse_records,
    )
except ModuleNotFoundError:  # Direct execution from the tools directory.
    from ceva_record_container import (  # type: ignore[no-redef]
        LogicalSegment,
        find_logical,
        logical_segments,
        parse_records,
    )

CORES = ("X164", "X450", "X451")
TARGETS = (
    b"DdTxBrpCalcPara",
    b"DdTxBrpDescCfg",
    b"DdTxBrpRegCfg",
    b"SYNC_PROC_DL",
    b"P_HLC_L1C_CELL_SEARCH_REQ error",
    b"invalid rs type",
    b"DL RxChEst runs longer than 1.2ms",
    b"Not Support DL 5M Sync!",
)


@dataclass(frozen=True)
class Match:
    """An exact physical byte range in left and its range in right."""

    left_start: int
    left_end: int
    delta: int  # right offset = left offset + delta

    @property
    def right_start(self) -> int:
        return self.left_start + self.delta

    @property
    def right_end(self) -> int:
        return self.left_end + self.delta

    @property
    def length(self) -> int:
        return self.left_end - self.left_start


@dataclass(frozen=True)
class LogicalMatch:
    """An exact match between two typed, header-free logical ranges."""

    left_type: int
    left_start: int
    left_end: int
    right_type: int
    right_start: int
    right_end: int

    @property
    def length(self) -> int:
        return self.left_end - self.left_start

    @property
    def delta(self) -> int:
        return self.right_start - self.left_start


def all_offsets(image: bytes, needle: bytes) -> list[int]:
    offsets: list[int] = []
    start = 0
    while (offset := image.find(needle, start)) >= 0:
        offsets.append(offset)
        start = offset + 1
    return offsets


def exact_matches(
    left: bytes,
    right: bytes,
    *,
    anchor_bytes: int = 32,
    min_bytes: int = 64,
    alignment: int = 2,
) -> list[Match]:
    """Return maximal physical spans seeded by unique aligned anchors.

    This legacy primitive is retained for ``--raw-container`` and tests.
    Header-free analysis should use :func:`exact_logical_matches`.
    """
    if anchor_bytes < alignment or min_bytes < anchor_bytes:
        raise ValueError("anchor_bytes and min_bytes are inconsistent")

    right_index: dict[bytes, list[int]] = defaultdict(list)
    for offset in range(0, len(right) - anchor_bytes + 1, alignment):
        right_index[right[offset : offset + anchor_bytes]].append(offset)
    unique_right = {
        anchor: offsets[0]
        for anchor, offsets in right_index.items()
        if len(offsets) == 1
    }

    hits_by_delta: dict[int, list[int]] = defaultdict(list)
    for offset in range(0, len(left) - anchor_bytes + 1, alignment):
        right_offset = unique_right.get(left[offset : offset + anchor_bytes])
        if right_offset is not None:
            hits_by_delta[right_offset - offset].append(offset)

    seeds: list[Match] = []
    for delta, offsets in hits_by_delta.items():
        offsets.sort()
        run_start = run_end = offsets[0]
        for offset in offsets[1:]:
            if offset == run_end + alignment:
                run_end = offset
                continue
            if run_end - run_start + anchor_bytes >= min_bytes:
                seeds.append(Match(run_start, run_end + anchor_bytes, delta))
            run_start = run_end = offset
        if run_end - run_start + anchor_bytes >= min_bytes:
            seeds.append(Match(run_start, run_end + anchor_bytes, delta))

    extended: set[Match] = set()
    for match in seeds:
        left_start = match.left_start
        left_end = match.left_end
        right_start = match.right_start
        while (
            left_start > 0
            and right_start > 0
            and left[left_start - 1] == right[right_start - 1]
        ):
            left_start -= 1
            right_start -= 1
        while (
            left_end < len(left)
            and left_end + match.delta < len(right)
            and left[left_end] == right[left_end + match.delta]
        ):
            left_end += 1
        extended.add(Match(left_start, left_end, match.delta))

    result: list[Match] = []
    for match in sorted(extended, key=lambda item: item.length, reverse=True):
        if any(
            existing.delta == match.delta
            and existing.left_start <= match.left_start
            and existing.left_end >= match.left_end
            for existing in result
        ):
            continue
        result.append(match)
    return sorted(result, key=lambda item: item.left_start)


def _aligned_offsets(segment: LogicalSegment, anchor_bytes: int, alignment: int):
    first = (-segment.address) % alignment
    return range(first, len(segment.data) - anchor_bytes + 1, alignment)


def exact_logical_matches(
    left: tuple[LogicalSegment, ...],
    right: tuple[LogicalSegment, ...],
    *,
    anchor_bytes: int = 32,
    min_bytes: int = 64,
    alignment: int = 2,
) -> list[LogicalMatch]:
    """Return maximal exact spans in typed, reassembled logical segments.

    Anchors must occur once across all right-side logical segments.  This
    excludes repeated zero, nop, and duplicate-table anchors.  Reported spans
    never cross a logical gap or a record-type boundary, but they can cross
    physical record headers that reassembly removed.
    """
    if anchor_bytes < alignment or min_bytes < anchor_bytes:
        raise ValueError("anchor_bytes and min_bytes are inconsistent")

    right_index: dict[bytes, list[tuple[int, int]]] = defaultdict(list)
    for segment_index, segment in enumerate(right):
        for offset in _aligned_offsets(segment, anchor_bytes, alignment):
            right_index[segment.data[offset : offset + anchor_bytes]].append(
                (segment_index, offset)
            )
    unique_right = {
        anchor: locations[0]
        for anchor, locations in right_index.items()
        if len(locations) == 1
    }

    # key = left segment, right segment, right-relative minus left-relative
    hits: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for left_index, left_segment in enumerate(left):
        for left_offset in _aligned_offsets(left_segment, anchor_bytes, alignment):
            location = unique_right.get(
                left_segment.data[left_offset : left_offset + anchor_bytes]
            )
            if location is None:
                continue
            right_index_value, right_offset = location
            hits[(left_index, right_index_value, right_offset - left_offset)].append(
                left_offset
            )

    seeds: list[tuple[int, int, int, int, int]] = []
    for (left_index, right_index_value, relative_delta), offsets in hits.items():
        offsets.sort()
        run_start = run_end = offsets[0]
        for offset in offsets[1:]:
            if offset == run_end + alignment:
                run_end = offset
                continue
            if run_end - run_start + anchor_bytes >= min_bytes:
                seeds.append(
                    (
                        left_index,
                        right_index_value,
                        run_start,
                        run_end + anchor_bytes,
                        relative_delta,
                    )
                )
            run_start = run_end = offset
        if run_end - run_start + anchor_bytes >= min_bytes:
            seeds.append(
                (
                    left_index,
                    right_index_value,
                    run_start,
                    run_end + anchor_bytes,
                    relative_delta,
                )
            )

    extended: set[LogicalMatch] = set()
    for left_index, right_index_value, start, end, relative_delta in seeds:
        left_segment = left[left_index]
        right_segment = right[right_index_value]
        right_start = start + relative_delta
        while (
            start > 0
            and right_start > 0
            and left_segment.data[start - 1] == right_segment.data[right_start - 1]
        ):
            start -= 1
            right_start -= 1
        while (
            end < len(left_segment.data)
            and end + relative_delta < len(right_segment.data)
            and left_segment.data[end] == right_segment.data[end + relative_delta]
        ):
            end += 1

        left_start_address = left_segment.address + start
        right_start_address = right_segment.address + right_start
        extended.add(
            LogicalMatch(
                left_segment.record_type,
                left_start_address,
                left_segment.address + end,
                right_segment.record_type,
                right_start_address,
                right_start_address + end - start,
            )
        )

    result: list[LogicalMatch] = []
    for match in sorted(extended, key=lambda item: item.length, reverse=True):
        if any(
            existing.left_type == match.left_type
            and existing.right_type == match.right_type
            and existing.delta == match.delta
            and existing.left_start <= match.left_start
            and existing.left_end >= match.left_end
            for existing in result
        ):
            continue
        result.append(match)
    return sorted(result, key=lambda item: (item.left_type, item.left_start))


def print_image_summary(label: str, image: bytes, record_count: int) -> None:
    digest = hashlib.sha256(image).hexdigest()[:16]
    print(
        f"{label:<12} {len(image):>9,} bytes  records={record_count:<3} "
        f"sha256={digest}"
    )


def print_ranges(label: str, segments: tuple[LogicalSegment, ...]) -> None:
    print(f"  {label} typed logical ranges:")
    for segment in segments:
        print(
            f"    type {segment.record_type}: "
            f"{segment.address:#010x}:{segment.address_end:#010x} "
            f"({len(segment.data):#x} bytes, {len(segment.records)} records)"
        )


def print_raw_target_offsets(
    left_label: str, left: bytes, right_label: str, right: bytes
) -> None:
    rows: list[tuple[str, str, str]] = []
    for target in TARGETS:
        left_offsets = all_offsets(left, target)
        right_offsets = all_offsets(right, target)
        if left_offsets or right_offsets:
            rows.append(
                (
                    target.decode("ascii", "replace"),
                    ", ".join(f"{offset:#x}" for offset in left_offsets) or "-",
                    ", ".join(f"{offset:#x}" for offset in right_offsets) or "-",
                )
            )
    if not rows:
        return
    print(f"  target-string physical offsets ({left_label} -> {right_label}):")
    for name, left_offsets, right_offsets in rows:
        print(f"    {name:<37} {left_offsets:<28} -> {right_offsets}")


def _format_logical_locations(locations: tuple[tuple[int, int], ...]) -> str:
    return ", ".join(f"type{record_type}@{address:#x}" for record_type, address in locations) or "-"


def print_logical_target_addresses(
    left_label: str,
    left: tuple[LogicalSegment, ...],
    right_label: str,
    right: tuple[LogicalSegment, ...],
) -> None:
    rows: list[tuple[str, str, str]] = []
    for target in TARGETS:
        left_locations = find_logical(left, target)
        right_locations = find_logical(right, target)
        if left_locations or right_locations:
            rows.append(
                (
                    target.decode("ascii", "replace"),
                    _format_logical_locations(left_locations),
                    _format_logical_locations(right_locations),
                )
            )
    if not rows:
        return
    print(f"  target-string logical addresses ({left_label} -> {right_label}):")
    for name, left_locations, right_locations in rows:
        print(f"    {name:<37} {left_locations:<38} -> {right_locations}")


def print_raw_match_summary(label: str, matches: list[Match]) -> None:
    coverage = sum(match.length for match in matches)
    print(f"  {label}: {len(matches)} exact blocks; nonexclusive bytes={coverage:#x}")
    for match in sorted(matches, key=lambda item: item.length, reverse=True)[:12]:
        print(
            "    "
            f"{match.left_start:#08x}-{match.left_end:#08x} "
            f"({match.length:6d} B) -> "
            f"{match.right_start:#08x}-{match.right_end:#08x} "
            f"delta {match.delta:+#x}"
        )


def print_logical_match_summary(label: str, matches: list[LogicalMatch]) -> None:
    coverage = sum(match.length for match in matches)
    print(f"  {label}: {len(matches)} exact blocks; nonexclusive bytes={coverage:#x}")
    classes: dict[tuple[int, int], list[int]] = defaultdict(list)
    for match in matches:
        classes[(match.left_type, match.right_type)].append(match.length)
    if classes:
        class_text = ", ".join(
            f"type{left_type}->type{right_type}: {len(lengths)} blocks/{sum(lengths):#x} bytes"
            for (left_type, right_type), lengths in sorted(classes.items())
        )
        print(f"    by typed space: {class_text}")
    for match in sorted(matches, key=lambda item: item.length, reverse=True)[:12]:
        print(
            "    "
            f"type{match.left_type}@{match.left_start:#010x}:{match.left_end:#010x} "
            f"({match.length:6d} B) -> "
            f"type{match.right_type}@{match.right_start:#010x}:{match.right_end:#010x} "
            f"delta {match.delta:+#x}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware-dir", type=Path, default=Path("work/fw"))
    parser.add_argument("--min-bytes", type=int, default=64)
    parser.add_argument("--anchor-bytes", type=int, default=32)
    parser.add_argument(
        "--raw-container",
        action="store_true",
        help="compare physical container bytes, including headers (legacy diagnostic mode)",
    )
    parser.add_argument(
        "--show-ranges",
        action="store_true",
        help="print every typed, reassembled logical range",
    )
    args = parser.parse_args()

    firmware_dir: Path = args.firmware_dir
    images: dict[str, bytes] = {}
    records = {}
    segments: dict[str, tuple[LogicalSegment, ...]] = {}
    for release in ("cp", "dsp"):
        for core in CORES:
            name = f"{release}_{core}"
            path = firmware_dir / f"{name}.bin"
            if not path.is_file():
                parser.error(f"missing firmware image: {path}")
            image = path.read_bytes()
            parsed = parse_records(image)
            images[name] = image
            records[name] = parsed
            segments[name] = logical_segments(image, parsed)

    print("== Firmware images ==")
    for name in sorted(images):
        print_image_summary(name, images[name], len(records[name]))
        if args.show_ranges:
            print_ranges(name, segments[name])

    mode = "physical-container" if args.raw_container else "record-reassembled logical"
    print(f"\n== 2020 cp -> 2019 dsp pairs ({mode}) ==")
    for core in CORES:
        left_name = f"cp_{core}"
        right_name = f"dsp_{core}"
        print(f"\n{left_name} -> {right_name}")
        if args.raw_container:
            matches = exact_matches(
                images[left_name],
                images[right_name],
                anchor_bytes=args.anchor_bytes,
                min_bytes=args.min_bytes,
            )
            print_raw_match_summary("release map", matches)
            print_raw_target_offsets(
                left_name, images[left_name], right_name, images[right_name]
            )
        else:
            logical_matches = exact_logical_matches(
                segments[left_name],
                segments[right_name],
                anchor_bytes=args.anchor_bytes,
                min_bytes=args.min_bytes,
            )
            print_logical_match_summary("release map", logical_matches)
            print_logical_target_addresses(
                left_name, segments[left_name], right_name, segments[right_name]
            )

    print(f"\n== Same-release cross-core checks ({mode}) ==")
    for left_name, right_name in (
        ("cp_X164", "cp_X451"),
        ("dsp_X164", "dsp_X451"),
        ("cp_X450", "cp_X451"),
    ):
        print(f"\n{left_name} -> {right_name}")
        if args.raw_container:
            matches = exact_matches(
                images[left_name],
                images[right_name],
                anchor_bytes=args.anchor_bytes,
                min_bytes=args.min_bytes,
            )
            print_raw_match_summary("cross-core map", matches)
        else:
            logical_matches = exact_logical_matches(
                segments[left_name],
                segments[right_name],
                anchor_bytes=args.anchor_bytes,
                min_bytes=args.min_bytes,
            )
            print_logical_match_summary("cross-core map", logical_matches)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
