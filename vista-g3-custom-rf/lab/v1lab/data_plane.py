"""Replay-only G3 receiver data-plane contracts and budget arithmetic.

This module intentionally has no USB, device, network, radio-control, or transmit
backend.  It only reads regular local ``.iq`` files and emits records marked as
replay data.  A live backend must not be added behind this interface without a
separate review and a different capability boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag
import operator
import os
from pathlib import Path
import stat
from struct import Struct
from typing import Iterable, Iterator
import zlib

import numpy as np


S2_FRAME_BYTES = 8
FFT_SIZE = 2048
NORMAL_CP_LENGTHS = (160, 144, 144, 144, 144, 144, 144)
NORMAL_CP_SLOT_SAMPLES = sum(NORMAL_CP_LENGTHS) + len(NORMAL_CP_LENGTHS) * FFT_SIZE
MAGIC = b"G3RX"
VERSION = 1


class ProductKind(IntEnum):
    """Payload products; no value represents control or transmit operations."""

    RAW_S2_REPLAY = 0
    FFT_BINS_CI16 = 1
    FFT_BINS_CI8 = 2
    LLR_PACKED = 3
    TRANSPORT_BLOCK = 4


class RecordFlags(IntFlag):
    REPLAY = 1 << 0
    DISCONTINUITY = 1 << 1
    CRC_VALID = 1 << 2


_KNOWN_FLAGS = RecordFlags.REPLAY | RecordFlags.DISCONTINUITY | RecordFlags.CRC_VALID
# magic, version, kind, flags, header bytes, payload bytes, sequence,
# source sample index, sample rate, unit count, stream id, payload CRC32
_HEADER = Struct("<4sBBHIIQQIIII")


@dataclass(frozen=True)
class DataPlaneHeader:
    """Versioned replay record header.

    ``sample_index`` is always on the original 30.72 MSPS source timeline.
    ``unit_count`` is the count of S2 frames, FFT bins, packed LLRs, or transport
    blocks described by the payload kind.  Consumers must reject sequence gaps
    unless ``DISCONTINUITY`` is set.
    """

    kind: ProductKind
    flags: RecordFlags
    payload_bytes: int
    sequence: int
    sample_index: int
    sample_rate_hz: int
    unit_count: int
    stream_id: int = 0
    payload_crc32: int = 0

    @staticmethod
    def size() -> int:
        return _HEADER.size

    def _validate(self) -> None:
        if not self.flags & RecordFlags.REPLAY:
            raise ValueError("replay-only header requires the REPLAY flag")
        if int(self.flags) & ~int(_KNOWN_FLAGS):
            raise ValueError("unknown record flags")
        for name in ("payload_bytes", "sample_rate_hz", "unit_count", "stream_id", "payload_crc32"):
            value = getattr(self, name)
            if not 0 <= value <= 0xFFFF_FFFF:
                raise ValueError(f"{name} is outside uint32")
        for name in ("sequence", "sample_index"):
            value = getattr(self, name)
            if not 0 <= value <= 0xFFFF_FFFF_FFFF_FFFF:
                raise ValueError(f"{name} is outside uint64")
        if self.sample_rate_hz == 0:
            raise ValueError("sample_rate_hz must be positive")

    def pack(self) -> bytes:
        self._validate()
        return _HEADER.pack(
            MAGIC,
            VERSION,
            int(self.kind),
            int(self.flags),
            _HEADER.size,
            self.payload_bytes,
            self.sequence,
            self.sample_index,
            self.sample_rate_hz,
            self.unit_count,
            self.stream_id,
            self.payload_crc32,
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "DataPlaneHeader":
        if len(raw) != _HEADER.size:
            raise ValueError(f"header must be exactly {_HEADER.size} bytes")
        (
            magic,
            version,
            kind,
            flags,
            header_bytes,
            payload_bytes,
            sequence,
            sample_index,
            sample_rate_hz,
            unit_count,
            stream_id,
            payload_crc32,
        ) = _HEADER.unpack(raw)
        if magic != MAGIC or version != VERSION or header_bytes != _HEADER.size:
            raise ValueError("unsupported data-plane header")
        header = cls(
            kind=ProductKind(kind),
            flags=RecordFlags(flags),
            payload_bytes=payload_bytes,
            sequence=sequence,
            sample_index=sample_index,
            sample_rate_hz=sample_rate_hz,
            unit_count=unit_count,
            stream_id=stream_id,
            payload_crc32=payload_crc32,
        )
        header._validate()
        return header


@dataclass(frozen=True)
class ReplayChunk:
    header: DataPlaneHeader
    payload: bytes

    def validate(self) -> None:
        self.header._validate()
        if len(self.payload) != self.header.payload_bytes:
            raise ValueError("payload length does not match header")
        bytes_per_unit = {
            ProductKind.RAW_S2_REPLAY: S2_FRAME_BYTES,
            ProductKind.FFT_BINS_CI16: 4,
            ProductKind.FFT_BINS_CI8: 2,
        }.get(self.header.kind)
        if bytes_per_unit is not None and self.header.payload_bytes != self.header.unit_count * bytes_per_unit:
            raise ValueError("payload length does not match unit count")
        if self.header.flags & RecordFlags.CRC_VALID:
            actual = zlib.crc32(self.payload) & 0xFFFF_FFFF
            if actual != self.header.payload_crc32:
                raise ValueError("payload CRC mismatch")


class S2ReplaySource:
    """Bounded reader for captured Sparrow2 8-byte sample frames."""

    def __init__(self, path: str | os.PathLike[str], sample_rate_hz: int = 30_720_000):
        raw_path = os.fspath(path)
        if "://" in raw_path or raw_path.startswith(("usb:", "tcp:", "udp:")):
            raise ValueError("only a local replay path is accepted")
        self.path = Path(raw_path)
        if self.path.suffix.lower() != ".iq":
            raise ValueError("replay source must be a .iq capture")
        try:
            info = self.path.stat()
        except OSError as exc:
            raise ValueError(f"cannot stat replay source: {exc}") from exc
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("replay source must be a regular file")
        if info.st_size % S2_FRAME_BYTES:
            raise ValueError("S2 capture size must be divisible by 8 bytes")
        if not 0 < sample_rate_hz <= 0xFFFF_FFFF:
            raise ValueError("sample_rate_hz is outside uint32")
        self.sample_rate_hz = sample_rate_hz
        self.frame_count = info.st_size // S2_FRAME_BYTES

    def chunks(self, frames_per_chunk: int) -> Iterator[ReplayChunk]:
        if frames_per_chunk <= 0:
            raise ValueError("frames_per_chunk must be positive")
        chunk_bytes = frames_per_chunk * S2_FRAME_BYTES
        if chunk_bytes > 0xFFFF_FFFF:
            raise ValueError("chunk is too large for the data-plane header")

        sequence = 0
        sample_index = 0
        with self.path.open("rb") as source:
            while payload := source.read(chunk_bytes):
                unit_count = len(payload) // S2_FRAME_BYTES
                header = DataPlaneHeader(
                    kind=ProductKind.RAW_S2_REPLAY,
                    flags=RecordFlags.REPLAY | RecordFlags.CRC_VALID,
                    payload_bytes=len(payload),
                    sequence=sequence,
                    sample_index=sample_index,
                    sample_rate_hz=self.sample_rate_hz,
                    unit_count=unit_count,
                    payload_crc32=zlib.crc32(payload) & 0xFFFF_FFFF,
                )
                chunk = ReplayChunk(header=header, payload=payload)
                chunk.validate()
                yield chunk
                sequence += 1
                sample_index += unit_count


@dataclass(frozen=True)
class SelectedBinConfig:
    """Validated parameters for one replay-only selected-bin stream.

    Bin indices address an FFT-shifted 2048-bin vector, where DC is bin 1024.
    The caller's bin order is retained in every payload; the configuration is
    therefore part of the stream contract.
    """

    bins: tuple[int, ...]
    lane: int
    quantization: str
    slot_start_sample: int = 0

    def __post_init__(self) -> None:
        try:
            bins = tuple(self.bins)
        except TypeError as exc:
            raise ValueError("bins must be a non-empty iterable of integer indices") from exc
        if not bins:
            raise ValueError("bins must not be empty")

        normalized_bins: list[int] = []
        for value in bins:
            if isinstance(value, bool):
                raise ValueError("bin indices must be integers")
            try:
                index = operator.index(value)
            except TypeError as exc:
                raise ValueError("bin indices must be integers") from exc
            if not 0 <= index < FFT_SIZE:
                raise ValueError(f"bin index {index} is outside the FFT-shifted range 0..{FFT_SIZE - 1}")
            normalized_bins.append(index)
        if len(set(normalized_bins)) != len(normalized_bins):
            raise ValueError("bin indices must be unique")

        if isinstance(self.lane, bool):
            raise ValueError("lane must be 0 or 1")
        try:
            lane = operator.index(self.lane)
        except TypeError as exc:
            raise ValueError("lane must be 0 or 1") from exc
        if lane not in (0, 1):
            raise ValueError("lane must be 0 or 1")
        if self.quantization not in ("ci16", "ci8"):
            raise ValueError("quantization must be 'ci16' or 'ci8'")

        if isinstance(self.slot_start_sample, bool):
            raise ValueError("slot_start_sample must be a non-negative integer")
        try:
            slot_start_sample = operator.index(self.slot_start_sample)
        except TypeError as exc:
            raise ValueError("slot_start_sample must be a non-negative integer") from exc
        if slot_start_sample < 0:
            raise ValueError("slot_start_sample must be a non-negative integer")
        if slot_start_sample > 0xFFFF_FFFF_FFFF_FFFF:
            raise ValueError("slot_start_sample is outside uint64")

        object.__setattr__(self, "bins", tuple(normalized_bins))
        object.__setattr__(self, "lane", lane)
        object.__setattr__(self, "slot_start_sample", slot_start_sample)


class S2SelectedBinExporter:
    """Export normal-CP 2048-FFT bins from a local Sparrow2 replay source.

    This class has no timing acquisition or live-source fallback. The caller
    supplies the sample index of a normal-CP slot boundary. One record is
    emitted per complete symbol. If EOF cuts a symbol after its CP has started,
    a final empty record marks that symbol with ``DISCONTINUITY``.
    """

    def __init__(
        self,
        source: S2ReplaySource,
        *,
        bins: Iterable[int],
        lane: int,
        quantization: str,
        slot_start_sample: int = 0,
    ):
        if not isinstance(source, S2ReplaySource):
            raise ValueError("selected-bin export requires an S2ReplaySource")
        self.source = source
        try:
            configured_bins = tuple(bins)
        except TypeError as exc:
            raise ValueError("bins must be a non-empty iterable of integer indices") from exc
        self.config = SelectedBinConfig(configured_bins, lane, quantization, slot_start_sample)
        if self.config.slot_start_sample > source.frame_count:
            raise ValueError("slot_start_sample is beyond the replay capture")

    @property
    def product_kind(self) -> ProductKind:
        return ProductKind.FFT_BINS_CI16 if self.config.quantization == "ci16" else ProductKind.FFT_BINS_CI8

    @property
    def bytes_per_complex(self) -> int:
        return 4 if self.config.quantization == "ci16" else 2

    def _chunk(
        self,
        *,
        payload: bytes,
        sequence: int,
        sample_index: int,
        unit_count: int,
        discontinuity: bool = False,
    ) -> ReplayChunk:
        flags = RecordFlags.REPLAY | RecordFlags.CRC_VALID
        if discontinuity:
            flags |= RecordFlags.DISCONTINUITY
        header = DataPlaneHeader(
            kind=self.product_kind,
            flags=flags,
            payload_bytes=len(payload),
            sequence=sequence,
            sample_index=sample_index,
            sample_rate_hz=self.source.sample_rate_hz,
            unit_count=unit_count,
            stream_id=self.config.lane,
            payload_crc32=zlib.crc32(payload) & 0xFFFF_FFFF,
        )
        chunk = ReplayChunk(header=header, payload=payload)
        chunk.validate()
        return chunk

    def _quantize(self, values: np.ndarray) -> bytes:
        dtype, scale = (
            (np.dtype("<i2"), 32768.0)
            if self.config.quantization == "ci16"
            else (np.dtype("i1"), 128.0)
        )
        components = np.empty(values.size * 2, dtype=np.float64)
        components[0::2] = values.real
        components[1::2] = values.imag
        limits = np.iinfo(dtype)
        return np.clip(np.rint(components * scale), limits.min, limits.max).astype(dtype).tobytes()

    def records(self) -> Iterator[ReplayChunk]:
        """Yield selected-bin records in source order.

        ``sample_index`` is the CP start of the represented symbol. Sequence
        zero is the first symbol of the configured slot, so the 160, then six
        144-sample CP schedule repeats every seven records. FFT output is
        divided by 2048 before signed Q1.15/Q1.7 quantization.
        """
        cp_start = self.config.slot_start_sample
        symbol_in_slot = 0
        sequence = 0
        bins = np.asarray(self.config.bins, dtype=np.intp)
        symbol_bytes = FFT_SIZE * S2_FRAME_BYTES

        with self.source.path.open("rb") as capture:
            while cp_start < self.source.frame_count:
                cp_length = NORMAL_CP_LENGTHS[symbol_in_slot]
                fft_start = cp_start + cp_length
                fft_end = fft_start + FFT_SIZE
                if fft_end > self.source.frame_count:
                    yield self._chunk(
                        payload=b"",
                        sequence=sequence,
                        sample_index=cp_start,
                        unit_count=0,
                        discontinuity=True,
                    )
                    return

                capture.seek(fft_start * S2_FRAME_BYTES)
                raw = capture.read(symbol_bytes)
                if len(raw) != symbol_bytes:
                    yield self._chunk(
                        payload=b"",
                        sequence=sequence,
                        sample_index=cp_start,
                        unit_count=0,
                        discontinuity=True,
                    )
                    return

                frames = np.frombuffer(raw, dtype="<i2").reshape(FFT_SIZE, 4)
                lane_offset = self.config.lane * 2
                samples = (
                    frames[:, lane_offset].astype(np.float64)
                    + 1j * frames[:, lane_offset + 1].astype(np.float64)
                ) / 32768.0
                shifted = np.fft.fftshift(np.fft.fft(samples)) / FFT_SIZE
                payload = self._quantize(shifted[bins])
                yield self._chunk(
                    payload=payload,
                    sequence=sequence,
                    sample_index=cp_start,
                    unit_count=len(self.config.bins),
                )

                sequence += 1
                cp_start = fft_end
                symbol_in_slot = (symbol_in_slot + 1) % len(NORMAL_CP_LENGTHS)


@dataclass(frozen=True)
class V1Numerology:
    sample_rate_hz: int = 30_720_000
    fft_size: int = 2048
    symbols_per_subframe: int = 14
    reference_symbols_per_subframe: int = 2
    subframes_per_second: int = 1000

    @property
    def data_symbols_per_subframe(self) -> int:
        return self.symbols_per_subframe - self.reference_symbols_per_subframe

    @property
    def symbols_per_second(self) -> int:
        return self.symbols_per_subframe * self.subframes_per_second

    @property
    def data_symbols_per_second(self) -> int:
        return self.data_symbols_per_subframe * self.subframes_per_second

    @property
    def reference_symbols_per_second(self) -> int:
        return self.reference_symbols_per_subframe * self.subframes_per_second

    def physical_s2_raw_bytes_per_second(self) -> int:
        """Current DMA packing: two complex int16 slots per sample tick."""
        return self.sample_rate_hz * S2_FRAME_BYTES

    def compact_raw_bytes_per_second(self, antennas: int = 1, bytes_per_component: int = 2) -> int:
        if antennas <= 0 or bytes_per_component <= 0:
            raise ValueError("antennas and bytes_per_component must be positive")
        return self.sample_rate_hz * antennas * 2 * bytes_per_component

    def selected_bin_bytes_per_second(
        self, bins: int, bytes_per_complex: int, *, data_only: bool = False, reference_only: bool = False
    ) -> int:
        if bins <= 0 or bytes_per_complex <= 0:
            raise ValueError("bins and bytes_per_complex must be positive")
        if data_only and reference_only:
            raise ValueError("data_only and reference_only are mutually exclusive")
        symbols = (
            self.data_symbols_per_second
            if data_only
            else self.reference_symbols_per_second
            if reference_only
            else self.symbols_per_second
        )
        return bins * symbols * bytes_per_complex

    def llr_bytes_per_second(self, bins: int, modulation_bits: int, bits_per_llr: int) -> int:
        if bins <= 0 or modulation_bits <= 0 or bits_per_llr <= 0:
            raise ValueError("LLR dimensions must be positive")
        bits_per_second = bins * self.data_symbols_per_second * modulation_bits * bits_per_llr
        if bits_per_second % 8:
            raise ValueError("packed LLR rate is not byte aligned per second")
        return bits_per_second // 8

    def max_selected_bins(self, byte_budget_per_second: int, bytes_per_complex: int) -> int:
        if byte_budget_per_second <= 0 or bytes_per_complex <= 0:
            raise ValueError("budget and bytes_per_complex must be positive")
        return byte_budget_per_second // (self.symbols_per_second * bytes_per_complex)

    def transport_block_bytes_per_second(self, tbs_bits: int, blocks_per_subframe: int = 1) -> int:
        if tbs_bits <= 0 or tbs_bits % 8 or blocks_per_subframe <= 0:
            raise ValueError("transport block size must be positive and byte aligned")
        return (tbs_bits // 8) * blocks_per_subframe * self.subframes_per_second
