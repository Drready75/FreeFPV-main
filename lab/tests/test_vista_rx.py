"""Synthetic checks for the Vista receiver primitives.  No air CRC is claimed."""

from __future__ import annotations

import numpy as np

from lab.v1lab.vista_rx import (
    CRC24A_POLY,
    annexb_starts,
    crc24,
    crc24_bits,
    crc24_ok,
    decision_directed,
    descramble,
    pack_bits,
    qam_demap,
    qam_symbol,
)


def test_crc24a_residue_cancels_when_appended():
    message = np.array([1, 0, 1, 1, 0, 0, 1, 0, 1], dtype=np.uint8)
    residue = crc24(message, CRC24A_POLY)
    whole = np.concatenate((message, crc24_bits(residue)))
    assert crc24_ok(whole, CRC24A_POLY)
    assert crc24(whole, CRC24A_POLY) == 0


def test_square_qam_demap_inverts_every_symbol():
    for bits_per_symbol in (2, 4, 6):
        count = 1 << bits_per_symbol
        bits = np.empty(count * bits_per_symbol, dtype=np.uint8)
        for index in range(count):
            for bit in range(bits_per_symbol):
                bits[index * bits_per_symbol + bit] = (index >> (bits_per_symbol - 1 - bit)) & 1
        symbols = qam_symbol(bits, bits_per_symbol)
        assert symbols.shape == (count,)
        np.testing.assert_array_equal(qam_demap(symbols, bits_per_symbol), bits)


def test_decision_directed_removes_a_per_bin_phase():
    rng = np.random.default_rng(0)
    bits = rng.integers(0, 2, size=6 * 32, dtype=np.uint8)
    clean = qam_symbol(bits, 6).reshape(32, 1)
    repeated = np.repeat(clean, 8, axis=1)
    phase = np.exp(1j * np.linspace(0, 2, 8))
    observed = repeated * phase
    evm, _equalized = decision_directed(observed, 6)
    assert evm < 1e-6


def test_descramble_is_its_own_inverse_and_annexb_is_counted():
    bits = np.array([1, 0, 1, 1, 0, 0, 0, 1] * 4, dtype=np.uint8)
    scrambled = descramble(bits, 0x11, "lte")
    assert not np.array_equal(scrambled, bits)
    np.testing.assert_array_equal(descramble(scrambled, 0x11, "lte"), bits)
    assert annexb_starts(b"xx\x00\x00\x00\x01yy\x00\x00\x00\x01") == 2
    assert pack_bits(np.zeros(16, dtype=np.uint8)) == b"\x00\x00"
