"""Tests for the recovered G3 libwlm liveview header."""
from __future__ import annotations

from dataclasses import replace

import pytest

from v1lab.wlm_liveview import HEADER_BYTES, MAGIC_6D, WlmLiveviewHeader, crc8_maxim


def sample_header() -> WlmLiveviewHeader:
    header = WlmLiveviewHeader(
        magic=MAGIC_6D,
        is_i=1,
        video_chan=2,
        video_fmt=1,
        clear_cache=1,
        bool_use_sdr=1,
        bool_use_lte=0,
        frm_idx=0x12345678,
        pkt_len=0x54321,
        ssfn=0xABC,
        video_fps=60,
        frm_end=1,
        slice_idx=17,
        pkt_enable=1,
        slice_end=0,
        is_last=1,
        pkt_idx=91,
        frm_len_kb=777,
        reserved=0,
        hdr_crc=0,
    )
    return replace(header, hdr_crc=crc8_maxim(header.to_bytes()[:15]))


def test_header_round_trip_and_unaligned_fields():
    header = sample_header()
    raw = header.to_bytes()
    assert len(raw) == HEADER_BYTES
    assert raw[2:6] == bytes.fromhex("78563412")
    assert WlmLiveviewHeader.from_bytes(raw) == header


def test_parser_ignores_following_payload_bytes():
    header = sample_header()
    assert WlmLiveviewHeader.from_bytes(header.to_bytes() + b"payload") == header


def test_short_header_is_rejected():
    with pytest.raises(ValueError, match="needs 16 bytes"):
        WlmLiveviewHeader.from_bytes(b"\0" * 15)


def test_field_width_is_checked_before_encoding():
    with pytest.raises(ValueError, match="pkt_len"):
        replace(sample_header(), pkt_len=1 << 20).to_bytes()
    with pytest.raises(ValueError, match="slice_idx"):
        replace(sample_header(), slice_idx=32).to_bytes()


def test_plausibility_checks_recovered_magic_length_and_crc():
    header = sample_header()
    assert header.header_crc_valid()
    assert header.payload_length() == header.pkt_len - HEADER_BYTES
    assert header.plausibility_errors() == ()

    broken = replace(header, magic=0, pkt_len=HEADER_BYTES, reserved=1, hdr_crc=0)
    assert broken.plausibility_errors() == (
        "magic is not 0x6d",
        "pkt_len is shorter than header plus payload",
        "reserved bits are nonzero",
        "header CRC-8/MAXIM is invalid",
    )


def test_crc8_maxim_known_check_value():
    assert crc8_maxim(b"123456789") == 0xA1
