"""Synthetic checks for the plaintext receive-PHY verifier helpers."""
from __future__ import annotations

import struct

import pytest

from tools import verify_g3_plaintext_phy as verifier


def test_task_descriptor_parser_resolves_name_and_fields():
    data = bytearray(256)
    data[128:137] = b"rxdfe_int\0"
    struct.pack_into(
        "<7I", data, 32, 0x33, 128, 0, 0x36B89, 0x400001, 0xC5, 0
    )
    task = verifier.parse_task(bytes(data), 32)
    assert task == verifier.TaskDescriptor(
        0x33, "rxdfe_int", 0, 0x36B89, 0x400001, 0xC5, 0
    )


def test_u32_table_requires_whole_words():
    assert verifier.u32_values(struct.pack("<3I", 1, 2, 3)) == (1, 2, 3)
    with pytest.raises(verifier.VerifyError, match="aligned"):
        verifier.u32_values(b"abc")


def test_c_string_rejects_out_of_range_pointer():
    with pytest.raises(verifier.VerifyError, match="outside"):
        verifier.c_string(b"abc\0", 8)


def test_tbb_dispatch_uses_table_start_as_thumb_pc_base():
    data = b"\x00" * 8 + bytes((1, 4, 7))
    assert verifier.decode_tbb_dispatch(data, 8, 0xC002, 3) == {
        0xC002: 10,
        0xC003: 16,
        0xC004: 22,
    }
    with pytest.raises(verifier.VerifyError, match="truncated"):
        verifier.decode_tbb_dispatch(data, 10, 0xC002, 2)


def test_c009_fixed_record_geometry_fills_allocation_exactly():
    assert verifier.C009_RECORD_OFFSET == 0x13
    assert verifier.C009_RECORD_BYTES == 0x29
    assert verifier.C009_MAX_RECORDS == 4
    assert (
        verifier.C009_RECORD_OFFSET
        + verifier.C009_MAX_RECORDS * verifier.C009_RECORD_BYTES
        == verifier.C009_ALLOCATED_BYTES
    )
    assert verifier.C009_CONSUMED_OFFSET == 8
    assert verifier.C009_CONSUMED_BYTES == 14
