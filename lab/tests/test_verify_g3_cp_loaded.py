"""Synthetic tests for deterministic G3 CP verifier helpers."""
from __future__ import annotations

import struct

import pytest

from tools import verify_g3_cp_loaded as verifier


def test_cp_task_descriptor_parser_resolves_name_and_fields():
    data = bytearray(256)
    data[128:136] = b"mac_rx\0"
    # Put another task ID immediately after this record, as in the stock table.
    struct.pack_into("<8I", data, 32, 6, 128, 0x800, 0x435D, 0x150004, 0, 0, 12)
    assert verifier.parse_task(bytes(data), 32) == verifier.TaskDescriptor(
        "mac_rx", 0x800, 0x435D, 0x150004, 0, 0, 6
    )


def test_cp_task_parser_rejects_invalid_name_pointer():
    data = bytearray(64)
    struct.pack_into("<7I", data, 0, 6, 128, 0, 0, 0, 0, 0)
    with pytest.raises(verifier.VerifyError, match="outside"):
        verifier.parse_task(bytes(data), 0)


def test_crc8_maxim_table_known_prefix():
    table = verifier.crc_table(8, 0x8C)
    assert len(table) == 256
    assert table[:8].hex() == "005ebce2613fdd83"


def test_crc16_x25_table_known_prefix():
    values = struct.unpack("<256H", verifier.crc_table(16, 0x8408))
    assert values[:8] == (0x0000, 0x1189, 0x2312, 0x329B, 0x4624, 0x57AD, 0x6536, 0x74BF)


def test_bit_reverse_table_is_an_involution():
    table = verifier.bit_reverse_table()
    assert table[0x01] == 0x80
    assert table[0x96] == 0x69
    assert all(table[table[value]] == value for value in range(256))


def test_crc_table_rejects_unknown_width():
    with pytest.raises(ValueError, match="8 and 16"):
        verifier.crc_table(24, 0x864CFB)
