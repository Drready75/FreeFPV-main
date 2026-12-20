"""FFT-size and cyclic-prefix table stored after the DSP quarter-sine.

The table is data, read from the record container.  It does not identify the
occupied subcarriers or the reference-sequence root.  Session material is not
an input.
"""

from __future__ import annotations

import struct
from pathlib import Path

from tools.ceva_record_container import parse_records

QUARTER_SINE_LEN = 256
Q15_MAX = 32767


def quarter_sine_and_following(image: bytes, sine_logical: int, count: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Return the 256-point Q15 quarter sine and the ``count`` halfwords after it."""
    if count < 0:
        raise ValueError("count must be non-negative")
    for record in parse_records(image):
        if record.record_type != 2 or not record.contains_logical_address(sine_logical):
            continue
        start = record.file_offset(sine_logical)
        sine = struct.unpack_from(f"<{QUARTER_SINE_LEN}H", image, start)
        tail = struct.unpack_from(f"<{count}H", image, start + QUARTER_SINE_LEN * 2)
        return sine, tail
    raise ValueError(f"type-2 address {sine_logical:#x} is not in this image")


def column(tail: tuple[int, ...], width: int, index: int, row: int) -> int:
    """One entry of a row-major table that begins at ``tail``."""
    if width <= 0 or not 0 <= index < width or row < 0:
        raise ValueError("column is outside the row")
    position = row * width + index
    if position >= len(tail):
        raise ValueError("row extends past the supplied tail")
    return tail[position]
