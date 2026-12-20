"""ARM Gold generator and hopping schedule recovered from cp_RTOS.

The instruction sequence at virtual address ``0x100382b4`` is the only copy of
this LFSR pair in ``cp_RTOS.bin``. It uses the 31-bit generator and register
initialization of 3GPP TS 36.211 section 7.2 with ``Nc = 1600``:

* x1, initialized to 1, uses taps 0 and 3;
* x2, initialized from the 31-bit seed, uses taps 0, 1, 2 and 3.

Its only caller, ``0x10038408``, requests 40 bits and replaces each bit with
one of two frequency/bandwidth pairs.  Nothing in this module claims those
bits scramble a payload.
"""

from __future__ import annotations

NC = 1600
HOP_COUNT = 40
MASK31 = 0x7FFFFFFF


def _step_two_tap(state: int) -> int:
    """Taps at bits 0 and 3.  The new bit is inserted at bit 30."""
    feedback = (state ^ (state >> 3)) & 1
    return ((feedback << 30) | (state >> 1)) & MASK31


def _step_four_tap(state: int) -> int:
    """Taps at bits 0, 1, 2 and 3.  The new bit is inserted at bit 30."""
    feedback = (state ^ (state >> 1) ^ (state >> 2) ^ (state >> 3)) & 1
    return ((feedback << 30) | (state >> 1)) & MASK31


def gold_bits(seed: int, count: int) -> list[int]:
    """Return ``count`` output bits, each exactly the u16 stored by the firmware.

    The firmware counter starts at 31 and stops at 1600, so it discards 1569
    generated bits.  The next generated bit is sequence index 1600 when the
    initial 31 register bits are indices 0..30.
    """
    if count < 0:
        raise ValueError("count must be non-negative")
    four = seed & MASK31
    two = 1
    for _ in range(NC - 31):
        four = _step_four_tap(four)
        two = _step_two_tap(two)
    out: list[int] = []
    for _ in range(count):
        four = _step_four_tap(four)
        two = _step_two_tap(two)
        out.append(((two >> 30) ^ (four >> 30)) & 1)
    return out


def lte_gold_bits(c_init: int, count: int) -> list[int]:
    """Independent chip-index implementation of 3GPP TS 36.211 section 7.2."""
    if count < 0:
        raise ValueError('count must be non-negative')
    x1 = [0] * (count + NC + 31)
    x2 = [0] * (count + NC + 31)
    x1[0] = 1
    seed = c_init & MASK31
    for index in range(31):
        x2[index] = (seed >> index) & 1
    for index in range(count + NC):
        x1[index + 31] = (x1[index + 3] ^ x1[index]) & 1
        x2[index + 31] = (x2[index + 3] ^ x2[index + 2] ^ x2[index + 1] ^ x2[index]) & 1
    return [(x1[index + NC] ^ x2[index + NC]) & 1 for index in range(count)]


def hop_schedule(
    seed: int,
    freq_if_zero: int,
    bw_if_zero: int,
    freq_if_one: int,
    bw_if_one: int,
) -> tuple[list[int], list[int]]:
    """Reproduce ``0x10038408``: 40 gold bits select one of two constant pairs.

    A zero bit selects ``(freq_if_zero, bw_if_zero)``, stored by the firmware
    at context ``+0x9c`` and ``+0xa0``.  A one bit selects the other pair.
    The returned lists are what remain at context ``+0xa8`` (u16 frequencies)
    and ``+0x148`` (u8 bandwidth codes) after the gold buffer is overwritten.
    """
    frequencies: list[int] = []
    bandwidths: list[int] = []
    for bit in gold_bits(seed, HOP_COUNT):
        if bit == 0:
            frequencies.append(freq_if_zero & 0xFFFF)
            bandwidths.append(bw_if_zero & 0xFF)
        else:
            frequencies.append(freq_if_one & 0xFFFF)
            bandwidths.append(bw_if_one & 0xFF)
    return frequencies, bandwidths
