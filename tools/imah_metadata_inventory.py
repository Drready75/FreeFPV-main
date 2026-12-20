#!/usr/bin/env python3
"""Inventory IM*H headers without reading or exposing encrypted key material.

The parser deliberately skips the 16-byte encrypted scramble-key field and all
payload bytes. It reports only structural metadata needed to plan a bounded
on-die plaintext RAM dump: module identity, checksums, and chunk destinations.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import struct
from typing import Iterable

PACKAGE_HEADER_SIZE = 192
CHUNK_HEADER_SIZE = 32
MAGIC = b"IM*H"


class MetadataError(ValueError):
    pass


@dataclass(frozen=True)
class ChunkMetadata:
    chunk_id: str
    offset: int
    size: int
    attributes: int
    address: int

    @property
    def end_address(self) -> int:
        return self.address + self.size


@dataclass(frozen=True)
class ImageMetadata:
    path: str
    file_size: int
    header_version: int
    declared_size: int
    header_size: int
    signature_size: int
    payload_size: int
    target_size: int
    name: str
    image_type: str
    version: int
    date: int
    encrypted_checksum: int
    plaintext_checksum: int
    chunks: tuple[ChunkMetadata, ...]

    def as_dict(self) -> dict[str, object]:
        result = asdict(self)
        result["chunks"] = [
            {**asdict(chunk), "end_address": chunk.end_address}
            for chunk in self.chunks
        ]
        return result


def _text(value: bytes, label: str) -> str:
    raw = value.split(b"\0", 1)[0]
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise MetadataError(f"{label} is not ASCII") from exc


def parse_metadata(path: str | Path) -> ImageMetadata:
    """Parse only fixed header and chunk records from one IM*H image."""
    image_path = Path(path)
    data = image_path.read_bytes()
    if len(data) < PACKAGE_HEADER_SIZE:
        raise MetadataError(f"{image_path}: shorter than the 192-byte package header")
    if data[:4] != MAGIC:
        raise MetadataError(f"{image_path}: missing IM*H magic")

    header_version, declared_size = struct.unpack_from("<II", data, 4)
    header_size, signature_size, payload_size, target_size = struct.unpack_from(
        "<IIII", data, 16
    )
    name = _text(data[64:96], "module name")
    image_type = _text(data[96:100], "image type")
    version, date, encrypted_checksum = struct.unpack_from("<III", data, 100)
    plaintext_checksum, chunk_count = struct.unpack_from("<II", data, 152)

    expected_header = PACKAGE_HEADER_SIZE + CHUNK_HEADER_SIZE * chunk_count
    if chunk_count > 1024:
        raise MetadataError(f"{image_path}: unreasonable chunk count {chunk_count}")
    if header_size != expected_header:
        raise MetadataError(
            f"{image_path}: header size {header_size} != {expected_header} for "
            f"{chunk_count} chunks"
        )
    if header_size + signature_size + payload_size > len(data):
        raise MetadataError(f"{image_path}: declared package exceeds file length")
    if declared_size != target_size:
        raise MetadataError(f"{image_path}: declared size and target size differ")
    if target_size != len(data):
        raise MetadataError(
            f"{image_path}: target size {target_size} != file size {len(data)}"
        )

    chunks: list[ChunkMetadata] = []
    for index in range(chunk_count):
        start = PACKAGE_HEADER_SIZE + index * CHUNK_HEADER_SIZE
        chunk_id_raw, offset, size, attributes, address = struct.unpack_from(
            "<4sIIIQ", data, start
        )
        chunk_id = _text(chunk_id_raw, f"chunk {index} id")
        if not chunk_id:
            raise MetadataError(f"{image_path}: chunk {index} has an empty id")
        # IM*H v2 payload chunks are padded to 32-byte boundaries. The declared
        # unpadded bytes must still begin and end inside the payload area.
        if offset > payload_size or size > payload_size - offset:
            raise MetadataError(
                f"{image_path}: chunk {chunk_id} exceeds the declared payload"
            )
        if address + size > 1 << 64:
            raise MetadataError(f"{image_path}: chunk {chunk_id} address wraps")
        chunks.append(ChunkMetadata(chunk_id, offset, size, attributes, address))

    return ImageMetadata(
        str(image_path),
        len(data),
        header_version,
        declared_size,
        header_size,
        signature_size,
        payload_size,
        target_size,
        name,
        image_type,
        version,
        date,
        encrypted_checksum,
        plaintext_checksum,
        tuple(chunks),
    )


def plaintext_checksum(buffers: Iterable[bytes]) -> int:
    """Compute the IM*H additive plaintext checksum over ordered chunks."""
    checksum = 0
    for buffer in buffers:
        data = bytes(buffer)
        for offset in range(0, len(data), 4):
            word = data[offset : offset + 4]
            checksum = (checksum + int.from_bytes(word.ljust(4, b"\0"), "little")) & 0xFFFFFFFF
    return checksum


def inventory(paths: Iterable[Path]) -> list[ImageMetadata]:
    return [parse_metadata(path) for path in paths]


def _fmt(metadata: ImageMetadata) -> str:
    lines = [
        f"{metadata.path}: name={metadata.name} type={metadata.image_type} "
        f"header_v={metadata.header_version} file={metadata.file_size} "
        f"plain_cksum=0x{metadata.plaintext_checksum:08x}"
    ]
    for chunk in metadata.chunks:
        lines.append(
            f"  {chunk.chunk_id:<4s} payload_off=0x{chunk.offset:08x} "
            f"size={chunk.size} attrib=0x{chunk.attributes:08x} "
            f"ram=0x{chunk.address:08x}..0x{chunk.end_address:08x}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("images", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = inventory(args.images)
    except (OSError, MetadataError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps([item.as_dict() for item in result], indent=2))
    else:
        for item in result:
            print(_fmt(item))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
