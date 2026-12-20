"""Synthetic tests for the recovered Pigeon Gold generator."""
from __future__ import annotations

import pytest

from tools.verify_pigeon_phy_control import gold_sequence


def reference_gold(c_init: int, count: int, nc: int = 1600) -> tuple[int, ...]:
    size = nc + count + 31
    x1 = [0] * size
    x2 = [0] * size
    x1[0] = 1
    for index in range(31):
        x2[index] = (c_init >> index) & 1
    for index in range(size - 31):
        x1[index + 31] = x1[index + 3] ^ x1[index]
        x2[index + 31] = (
            x2[index + 3] ^ x2[index + 2] ^ x2[index + 1] ^ x2[index]
        )
    return tuple(x1[index + nc] ^ x2[index + nc] for index in range(count))


@pytest.mark.parametrize("seed", [0, 1, 0x1234567, 0x7FFFFFFF])
def test_gold_sequence_matches_forward_recurrence(seed: int):
    assert gold_sequence(seed, 80) == reference_gold(seed, 80)


def test_gold_sequence_pins_known_firmware_orientation():
    assert "".join(map(str, gold_sequence(0x1234567, 40))) == (
        "0000011001010011100001101001010001011010"
    )


@pytest.mark.parametrize(
    ("seed", "count", "nc", "message"),
    [
        (-1, 1, 1600, "31 bits"),
        (1 << 31, 1, 1600, "31 bits"),
        (0, -1, 1600, "non-negative"),
        (0, 1, 30, "at least 31"),
    ],
)
def test_gold_sequence_rejects_invalid_inputs(seed: int, count: int, nc: int, message: str):
    with pytest.raises(ValueError, match=message):
        gold_sequence(seed, count, nc)
