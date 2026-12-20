"""Tests for the key-omitting IM*H metadata inventory."""
from __future__ import annotations

import struct

import pytest

from tools import imah_metadata_inventory as inventory


def make_image(*, chunk_size: int = 60, address: int = 0x71000000) -> bytes:
    header_size = inventory.PACKAGE_HEADER_SIZE + inventory.CHUNK_HEADER_SIZE
    signature_size = 384
    payload_size = 64
    total = header_size + signature_size + payload_size
    data = bytearray(total)
    data[:4] = inventory.MAGIC
    struct.pack_into("<II", data, 4, 2, total)
    struct.pack_into(
        "<IIII", data, 16, header_size, signature_size, payload_size, total
    )
    data[40:44] = b"PRAK"
    data[44:48] = b"TBIE"
    data[48:64] = b"\xa5" * 16  # encrypted key field: parser must not expose it
    data[64:96] = b"l1c\0" + b"\0" * 28
    data[96:100] = b"TBLD"
    struct.pack_into("<III", data, 100, 0x01020304, 0x20230328, 0x11223344)
    struct.pack_into("<II", data, 152, 0x55667788, 1)
    data[160:192] = b"\xb6" * 32  # payload digest: also intentionally omitted
    struct.pack_into(
        "<4sIIIQ8s",
        data,
        inventory.PACKAGE_HEADER_SIZE,
        b"BLLK",
        0,
        chunk_size,
        0,
        address,
        b"\0" * 8,
    )
    return bytes(data)


def test_parser_reports_chunk_destination_without_key_material(tmp_path):
    path = tmp_path / "l1c.img"
    path.write_bytes(make_image())
    result = inventory.parse_metadata(path)
    assert result.name == "l1c"
    assert result.image_type == "TBLD"
    assert result.plaintext_checksum == 0x55667788
    assert result.chunks[0] == inventory.ChunkMetadata(
        "BLLK", 0, 60, 0, 0x71000000
    )
    exported = result.as_dict()
    text = repr(exported)
    assert "scram" not in text.lower()
    assert "payload_digest" not in text
    assert "a5a5" not in text.lower()
    assert "b6b6" not in text.lower()


def test_plaintext_checksum_preserves_chunk_order_and_partial_word():
    first = bytes.fromhex("01000000 02000000")
    second = bytes.fromhex("030000")
    assert inventory.plaintext_checksum((first, second)) == 6


def test_bad_header_size_is_rejected(tmp_path):
    data = bytearray(make_image())
    struct.pack_into("<I", data, 16, inventory.PACKAGE_HEADER_SIZE)
    path = tmp_path / "bad.img"
    path.write_bytes(data)
    with pytest.raises(inventory.MetadataError, match="header size"):
        inventory.parse_metadata(path)


def test_chunk_outside_payload_is_rejected(tmp_path):
    path = tmp_path / "bad-chunk.img"
    path.write_bytes(make_image(chunk_size=65))
    with pytest.raises(inventory.MetadataError, match="exceeds"):
        inventory.parse_metadata(path)


def test_non_imah_file_is_rejected(tmp_path):
    path = tmp_path / "raw.bin"
    path.write_bytes(b"not an image")
    with pytest.raises(inventory.MetadataError, match="shorter"):
        inventory.parse_metadata(path)
