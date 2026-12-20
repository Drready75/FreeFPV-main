"""Loading and saving raw IQ captures.

Formats: cf32 (complex64), ci16 (interleaved int16 I,Q), ci8 (interleaved int8), npy.
The capture format of the goggles is not fixed yet; add it here once known.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

FORMATS = ("cf32", "ci16", "ci8", "npy", "s2", "s2b")


def load(path: str | Path, fmt: str | None = None, count: int = -1, offset: int = 0) -> np.ndarray:
    """Read `count` complex samples (all if -1) starting at sample `offset`; returns complex64."""
    path = Path(path)
    fmt = fmt or _guess(path)
    if fmt.startswith("s2"):
        # Sparrow2 RXDFE dump (AnalG3N CMD_IQ_CAPTURE): 8-byte frames of two int16 I/Q pairs,
        # slot 0 = ANT2, slot 1 = ANT3 (zero when not in the antenna mask). Verified on our G3:
        # ant=0x04 at bw=5 gives slot 0 live, slot 1 zero, 30.72 MSPS. "s2" = slot 0, "s2b" = slot 1.
        slot = 1 if fmt == "s2b" else 0
        raw = np.fromfile(path, dtype=np.int16, count=-1 if count < 0 else count * 4, offset=offset * 8)
        raw = raw[: raw.size // 4 * 4].reshape(-1, 4).astype(np.float32) / 32768.0
        return (raw[:, 2 * slot] + 1j * raw[:, 2 * slot + 1]).astype(np.complex64)
    if fmt == "npy":
        x = np.load(path, mmap_mode="r")
        end = None if count < 0 else offset + count
        return np.asarray(x[offset:end], dtype=np.complex64)
    dtype, scale = {"cf32": (np.complex64, None), "ci16": (np.int16, 32768.0), "ci8": (np.int8, 128.0)}[fmt]
    if fmt == "cf32":
        return np.fromfile(path, dtype=np.complex64, count=count, offset=offset * 8)
    width = np.dtype(dtype).itemsize * 2
    raw = np.fromfile(path, dtype=dtype, count=-1 if count < 0 else count * 2, offset=offset * width)
    raw = raw[: raw.size // 2 * 2].astype(np.float32) / scale
    return (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)


def save(path: str | Path, x: np.ndarray, fmt: str | None = None) -> None:
    path = Path(path)
    fmt = fmt or _guess(path)
    x = np.asarray(x, dtype=np.complex64)
    if fmt == "npy":
        np.save(path, x)
    elif fmt == "cf32":
        x.tofile(path)
    else:
        dtype, scale = {"ci16": (np.int16, 32767.0), "ci8": (np.int8, 127.0)}[fmt]
        inter = np.empty(x.size * 2, dtype=np.float32)
        inter[0::2], inter[1::2] = x.real, x.imag
        np.clip(np.round(inter * scale), np.iinfo(dtype).min, np.iinfo(dtype).max).astype(dtype).tofile(path)


def _guess(path: Path) -> str:
    ext = path.suffix.lstrip(".").lower()
    if ext in FORMATS:
        return ext
    if ext in ("fc32", "cfile", "raw"):
        return "cf32"
    if ext in ("sc16", "cs16"):
        return "ci16"
    if ext in ("sc8", "cs8", "cu8"):
        return "ci8"
    raise ValueError(f"can't tell the IQ format of {path.name}; pass fmt= one of {FORMATS}")
