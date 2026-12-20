#!/usr/bin/env python3
"""Parse and reassemble DJI CEVA record-container images.

Each record has an eight-word little-endian header followed immediately by its
payload.  Record type is part of the logical address-space identity: type-1
and type-2 ranges can overlap numerically.  This module maps bytes and does not
infer instruction boundaries, runtime virtual addresses, or code references.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterable

RECORD_HEADER_SIZE = 0x20
_HEADER = struct.Struct("<8I")


class ContainerError(ValueError):
    """Raised when an image is not a complete CEVA record container."""


@dataclass(frozen=True)
class Record:
    """One physical record and its typed logical payload range."""

    header_offset: int
    record_type: int
    size: int
    address: int

    @property
    def payload_offset(self) -> int:
        return self.header_offset + RECORD_HEADER_SIZE

    @property
    def payload_end(self) -> int:
        return self.payload_offset + self.size

    @property
    def address_end(self) -> int:
        return self.address + self.size

    def contains_payload_offset(self, offset: int) -> bool:
        return self.payload_offset <= offset < self.payload_end

    def contains_header_offset(self, offset: int) -> bool:
        return self.header_offset <= offset < self.payload_offset

    def contains_logical_address(self, address: int) -> bool:
        return self.address <= address < self.address_end

    def logical_address(self, file_offset: int) -> int:
        if not self.contains_payload_offset(file_offset):
            raise ContainerError(
                f"file offset {file_offset:#x} is not in this record payload"
            )
        return self.address + file_offset - self.payload_offset

    def file_offset(self, logical_address: int) -> int:
        if not self.contains_logical_address(logical_address):
            raise ContainerError(
                f"logical address {logical_address:#x} is not in this record payload"
            )
        return self.payload_offset + logical_address - self.address


@dataclass(frozen=True)
class LogicalSegment:
    """Records reassembled across headers into one typed contiguous range."""

    record_type: int
    address: int
    data: bytes
    records: tuple[Record, ...]

    @property
    def address_end(self) -> int:
        return self.address + len(self.data)

    def contains(self, address: int, size: int = 1) -> bool:
        return size >= 0 and self.address <= address and address + size <= self.address_end


def parse_records(image: bytes) -> tuple[Record, ...]:
    """Parse a complete container, including its final all-zero header."""
    if not image:
        raise ContainerError("image is empty")

    records: list[Record] = []
    offset = 0
    while offset < len(image):
        if offset + RECORD_HEADER_SIZE > len(image):
            raise ContainerError(f"truncated record header at file offset {offset:#x}")

        record_type, size, address, *reserved = _HEADER.unpack_from(image, offset)
        if any(reserved):
            raise ContainerError(f"nonzero reserved record-header word at {offset:#x}")

        record = Record(offset, record_type, size, address)
        records.append(record)

        if record_type == 0:
            if size != 0 or address != 0:
                raise ContainerError(f"malformed type-0 terminator at {offset:#x}")
            if offset + RECORD_HEADER_SIZE != len(image):
                raise ContainerError(f"type-0 terminator at {offset:#x} is not the final record")
            return tuple(records)

        if size == 0:
            raise ContainerError(f"zero-length nonterminal record at {offset:#x}")
        if record.payload_end > len(image):
            raise ContainerError(
                f"record at {offset:#x} declares {size:#x} payload bytes beyond the image"
            )
        offset = record.payload_end

    raise ContainerError("record container has no type-0 zero-length terminator")


def record_at_file_offset(
    records: tuple[Record, ...], offset: int
) -> tuple[Record, str]:
    """Return the record containing a physical offset and its header/payload part."""
    for record in records:
        if record.contains_payload_offset(offset):
            return record, "payload"
        if record.contains_header_offset(offset):
            return record, "header"
    raise ContainerError(f"file offset {offset:#x} is outside all records")


def record_at_logical_address(
    records: tuple[Record, ...], record_type: int, address: int
) -> Record:
    """Return the unique record containing a typed logical address."""
    matches = [
        record
        for record in records
        if record.record_type == record_type
        and record.contains_logical_address(address)
    ]
    if len(matches) != 1:
        reason = "not mapped" if not matches else "mapped by overlapping records"
        raise ContainerError(
            f"type-{record_type} logical address {address:#x} is {reason}"
        )
    return matches[0]


def _validate_nonoverlap(records: Iterable[Record]) -> None:
    previous_by_type: dict[int, Record] = {}
    for record in sorted(
        (record for record in records if record.size),
        key=lambda item: (item.record_type, item.address, item.address_end),
    ):
        previous = previous_by_type.get(record.record_type)
        if previous is not None and record.address < previous.address_end:
            raise ContainerError(
                f"overlapping type-{record.record_type} logical records at "
                f"{previous.address:#x}:{previous.address_end:#x} and "
                f"{record.address:#x}:{record.address_end:#x}"
            )
        previous_by_type[record.record_type] = record


def logical_segments(
    image: bytes,
    records: tuple[Record, ...] | None = None,
    *,
    record_types: set[int] | None = None,
) -> tuple[LogicalSegment, ...]:
    """Remove headers and coalesce adjacent records in the same typed space."""
    parsed = parse_records(image) if records is None else records
    _validate_nonoverlap(parsed)

    segments: list[LogicalSegment] = []
    for record in parsed:
        if not record.size or (
            record_types is not None and record.record_type not in record_types
        ):
            continue
        payload = image[record.payload_offset : record.payload_end]
        if len(payload) != record.size:
            raise ContainerError(f"truncated payload for record at {record.header_offset:#x}")

        if (
            segments
            and segments[-1].record_type == record.record_type
            and segments[-1].address_end == record.address
        ):
            previous = segments[-1]
            segments[-1] = LogicalSegment(
                previous.record_type,
                previous.address,
                previous.data + payload,
                previous.records + (record,),
            )
        else:
            segments.append(
                LogicalSegment(record.record_type, record.address, payload, (record,))
            )
    return tuple(segments)


def read_logical_payload(
    image: bytes,
    records: tuple[Record, ...],
    record_type: int,
    start: int,
    size: int,
) -> bytes:
    """Read an exact typed logical range, transparently skipping record headers."""
    if size < 0:
        raise ContainerError("logical read size must not be negative")
    if size == 0:
        return b""

    result = bytearray()
    address = start
    while len(result) < size:
        record = record_at_logical_address(records, record_type, address)
        take = min(size - len(result), record.address_end - address)
        file_offset = record.file_offset(address)
        result.extend(image[file_offset : file_offset + take])
        address += take
    return bytes(result)


def find_logical(
    segments: Iterable[LogicalSegment], needle: bytes
) -> tuple[tuple[int, int], ...]:
    """Find bytes in reassembled segments as ``(record_type, address)`` pairs."""
    if not needle:
        raise ContainerError("logical search needle is empty")
    matches: list[tuple[int, int]] = []
    for segment in segments:
        start = 0
        while (offset := segment.data.find(needle, start)) >= 0:
            matches.append((segment.record_type, segment.address + offset))
            start = offset + 1
    return tuple(matches)
