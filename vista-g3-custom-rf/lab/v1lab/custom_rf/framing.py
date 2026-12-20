"""Strict, bounded CRF1 access-unit framing for host-only simulations."""
from __future__ import annotations

from dataclasses import dataclass, field
from struct import Struct
import zlib

MAGIC = b"CRF1"
VERSION = 1
FLAG_PARITY = 1 << 0
PARITY_SHARD_INDEX = 0xFFFF

# These protocol-wide caps apply even when a caller requests larger reassembly
# limits. They keep metadata-controlled work and retained objects bounded.
MAX_CRF1_SHARD_BYTES = 64 * 1024
MAX_CRF1_DATA_SHARDS = 4096
MAX_CRF1_AU_BYTES = 8 * 1024 * 1024
MAX_CRF1_BUFFERED_OBJECTS = 8192

# magic, version, flags, header bytes, stream id, access-unit id,
# access-unit bytes, shard bytes, data shard count, shard index,
# parity group size/start/count, reserved, AU CRC32, packet CRC32
_HEADER = Struct("<4sBBHIQIIHHHHHHII")
_PACKET_CRC_OFFSET = _HEADER.size - 4
MAX_CRF1_RAW_PACKET_BYTES = _HEADER.size + MAX_CRF1_SHARD_BYTES


def _crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFF_FFFF


def _packet_crc32(raw: bytes) -> int:
    """Calculate packet CRC without copying the complete payload."""
    checksum = zlib.crc32(raw[:_PACKET_CRC_OFFSET])
    checksum = zlib.crc32(b"\0\0\0\0", checksum)
    checksum = zlib.crc32(raw[_HEADER.size :], checksum)
    return checksum & 0xFFFF_FFFF


def _require_uint(name: str, value: int, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer from 0 through {maximum}")


@dataclass(frozen=True)
class Crf1Packet:
    """One validated CRF1 data or XOR-parity packet."""

    stream_id: int
    au_id: int
    au_bytes: int
    shard_bytes: int
    data_shard_count: int
    shard_index: int
    parity_group_size: int
    group_start: int
    group_count: int
    au_crc32: int
    payload: bytes
    is_parity: bool = False

    @property
    def packet_bytes(self) -> int:
        return _HEADER.size + len(self.payload)

    def _expected_payload_bytes(self) -> int:
        _require_uint("stream_id", self.stream_id, 0xFFFF_FFFF)
        _require_uint("au_id", self.au_id, 0xFFFF_FFFF_FFFF_FFFF)
        _require_uint("au_bytes", self.au_bytes, 0xFFFF_FFFF)
        _require_uint("shard_bytes", self.shard_bytes, 0xFFFF_FFFF)
        _require_uint("data_shard_count", self.data_shard_count, PARITY_SHARD_INDEX)
        _require_uint("parity_group_size", self.parity_group_size, 0xFFFF)
        _require_uint("group_start", self.group_start, 0xFFFF)
        _require_uint("group_count", self.group_count, 0xFFFF)
        _require_uint("au_crc32", self.au_crc32, 0xFFFF_FFFF)
        if self.au_bytes == 0 or self.shard_bytes == 0:
            raise ValueError("CRF1 does not encode empty access units or zero-sized shards")
        if self.au_bytes > MAX_CRF1_AU_BYTES:
            raise ValueError("CRF1 access unit exceeds the protocol size limit")
        if self.shard_bytes > MAX_CRF1_SHARD_BYTES:
            raise ValueError("CRF1 shard exceeds the protocol size limit")
        if self.data_shard_count > MAX_CRF1_DATA_SHARDS:
            raise ValueError("CRF1 data shard count exceeds the protocol limit")
        expected_count = (self.au_bytes + self.shard_bytes - 1) // self.shard_bytes
        if (
            self.data_shard_count != expected_count
            or not 1 <= expected_count <= MAX_CRF1_DATA_SHARDS
        ):
            raise ValueError("data shard count does not match access-unit size")
        if not 2 <= self.parity_group_size <= MAX_CRF1_DATA_SHARDS:
            raise ValueError(
                f"parity group size must be from 2 through {MAX_CRF1_DATA_SHARDS}"
            )
        if self.group_start % self.parity_group_size:
            raise ValueError("parity group start is not aligned")
        expected_group_count = min(
            self.parity_group_size, self.data_shard_count - self.group_start
        )
        if expected_group_count <= 0 or self.group_count != expected_group_count:
            raise ValueError("invalid parity group range")

        if self.is_parity:
            if self.shard_index != PARITY_SHARD_INDEX:
                raise ValueError("parity packet must use the parity shard index")
            return self.shard_bytes
        if not 0 <= self.shard_index < self.data_shard_count:
            raise ValueError("data shard index is out of range")
        expected_start = (self.shard_index // self.parity_group_size) * self.parity_group_size
        if self.group_start != expected_start:
            raise ValueError("data shard is assigned to the wrong parity group")
        return min(
            self.shard_bytes, self.au_bytes - self.shard_index * self.shard_bytes
        )

    def _validate(self) -> None:
        if not isinstance(self.payload, bytes):
            raise ValueError("packet payload must be bytes")
        if len(self.payload) != self._expected_payload_bytes():
            raise ValueError("packet payload length does not match CRF1 metadata")

    def pack(self) -> bytes:
        """Serialize with a packet CRC over the header and payload."""
        self._validate()
        flags = FLAG_PARITY if self.is_parity else 0
        header_without_crc = _HEADER.pack(
            MAGIC,
            VERSION,
            flags,
            _HEADER.size,
            self.stream_id,
            self.au_id,
            self.au_bytes,
            self.shard_bytes,
            self.data_shard_count,
            self.shard_index,
            self.parity_group_size,
            self.group_start,
            self.group_count,
            0,
            self.au_crc32,
            0,
        )
        packet_crc = _crc32(header_without_crc + self.payload)
        return (
            header_without_crc[:_PACKET_CRC_OFFSET]
            + packet_crc.to_bytes(4, "little")
            + self.payload
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "Crf1Packet":
        """Parse one exact packet and reject size metadata before payload CRC."""
        if not isinstance(raw, bytes) or len(raw) < _HEADER.size:
            raise ValueError("CRF1 packet is shorter than its fixed header")
        if len(raw) > MAX_CRF1_RAW_PACKET_BYTES:
            raise ValueError("CRF1 packet exceeds the protocol raw-packet limit")
        (
            magic,
            version,
            flags,
            header_bytes,
            stream_id,
            au_id,
            au_bytes,
            shard_bytes,
            data_shard_count,
            shard_index,
            parity_group_size,
            group_start,
            group_count,
            reserved,
            au_crc32,
            packet_crc32,
        ) = _HEADER.unpack(raw[: _HEADER.size])
        if magic != MAGIC or version != VERSION or header_bytes != _HEADER.size:
            raise ValueError("unsupported CRF1 header")
        if flags & ~FLAG_PARITY or reserved != 0:
            raise ValueError("CRF1 packet has unknown flags or nonzero reserved fields")

        metadata = cls(
            stream_id=stream_id,
            au_id=au_id,
            au_bytes=au_bytes,
            shard_bytes=shard_bytes,
            data_shard_count=data_shard_count,
            shard_index=shard_index,
            parity_group_size=parity_group_size,
            group_start=group_start,
            group_count=group_count,
            au_crc32=au_crc32,
            payload=b"",
            is_parity=bool(flags & FLAG_PARITY),
        )
        expected_packet_bytes = _HEADER.size + metadata._expected_payload_bytes()
        if len(raw) != expected_packet_bytes:
            raise ValueError("CRF1 packet length does not exactly match its header")
        if _packet_crc32(raw) != packet_crc32:
            raise ValueError("CRF1 packet CRC mismatch")
        packet = cls(
            stream_id=stream_id,
            au_id=au_id,
            au_bytes=au_bytes,
            shard_bytes=shard_bytes,
            data_shard_count=data_shard_count,
            shard_index=shard_index,
            parity_group_size=parity_group_size,
            group_start=group_start,
            group_count=group_count,
            au_crc32=au_crc32,
            payload=raw[_HEADER.size :],
            is_parity=bool(flags & FLAG_PARITY),
        )
        packet._validate()
        return packet


def _xor_padded(shards: list[bytes], shard_bytes: int) -> bytes:
    parity = bytearray(shard_bytes)
    for shard in shards:
        for index, value in enumerate(shard):
            parity[index] ^= value
    return bytes(parity)


def fragment_access_unit(
    access_unit: bytes,
    *,
    stream_id: int,
    au_id: int,
    shard_bytes: int,
    parity_group_size: int,
) -> list[bytes]:
    """Fragment one nonempty AU and append one XOR parity packet per group."""
    if not isinstance(access_unit, bytes) or not access_unit:
        raise ValueError("access_unit must be nonempty bytes")
    if len(access_unit) > MAX_CRF1_AU_BYTES:
        raise ValueError("access_unit exceeds the CRF1 protocol size limit")
    _require_uint("stream_id", stream_id, 0xFFFF_FFFF)
    _require_uint("au_id", au_id, 0xFFFF_FFFF_FFFF_FFFF)
    _require_uint("shard_bytes", shard_bytes, MAX_CRF1_SHARD_BYTES)
    _require_uint("parity_group_size", parity_group_size, MAX_CRF1_DATA_SHARDS)
    if shard_bytes == 0:
        raise ValueError("shard_bytes must be positive")
    if parity_group_size < 2:
        raise ValueError("parity_group_size must be at least 2")
    data_shard_count = (len(access_unit) + shard_bytes - 1) // shard_bytes
    if data_shard_count > MAX_CRF1_DATA_SHARDS:
        raise ValueError("access unit requires too many CRF1 data shards")

    # Construct shard and parity buffers only after every allocation-driving
    # value has passed its hard protocol limit.
    data_shards = [
        access_unit[offset : offset + shard_bytes]
        for offset in range(0, len(access_unit), shard_bytes)
    ]
    au_crc = _crc32(access_unit)
    encoded: list[bytes] = []
    for group_start in range(0, len(data_shards), parity_group_size):
        group = data_shards[group_start : group_start + parity_group_size]
        common = dict(
            stream_id=stream_id,
            au_id=au_id,
            au_bytes=len(access_unit),
            shard_bytes=shard_bytes,
            data_shard_count=len(data_shards),
            parity_group_size=parity_group_size,
            group_start=group_start,
            group_count=len(group),
            au_crc32=au_crc,
        )
        for offset, payload in enumerate(group):
            encoded.append(
                Crf1Packet(
                    **common,
                    shard_index=group_start + offset,
                    payload=payload,
                ).pack()
            )
        encoded.append(
            Crf1Packet(
                **common,
                shard_index=PARITY_SHARD_INDEX,
                payload=_xor_padded(group, shard_bytes),
                is_parity=True,
            ).pack()
        )
    return encoded


@dataclass
class _Assembly:
    metadata: tuple[int, int, int, int, int]
    data: dict[int, bytes] = field(default_factory=dict)
    parity: dict[int, bytes] = field(default_factory=dict)
    stored_bytes: int = 0
    stored_objects: int = 0


class AccessUnitReassembler:
    """Bounded CRF1 reassembly with single-erasure XOR recovery per group."""

    def __init__(
        self,
        *,
        max_inflight_aus: int = 8,
        max_au_bytes: int = MAX_CRF1_AU_BYTES,
        max_buffered_bytes: int = 16 * 1024 * 1024,
        max_buffered_objects: int = MAX_CRF1_BUFFERED_OBJECTS,
        max_completed_aus: int = 64,
    ) -> None:
        limits = (
            ("max_inflight_aus", max_inflight_aus, MAX_CRF1_BUFFERED_OBJECTS),
            ("max_au_bytes", max_au_bytes, MAX_CRF1_AU_BYTES),
            ("max_buffered_bytes", max_buffered_bytes, 0x7FFF_FFFF),
            (
                "max_buffered_objects",
                max_buffered_objects,
                MAX_CRF1_BUFFERED_OBJECTS,
            ),
            ("max_completed_aus", max_completed_aus, MAX_CRF1_BUFFERED_OBJECTS),
        )
        for name, value, hard_maximum in limits:
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 < value <= hard_maximum
            ):
                raise ValueError(
                    f"{name} must be a positive integer no greater than {hard_maximum}"
                )
        self.max_inflight_aus = max_inflight_aus
        self.max_au_bytes = max_au_bytes
        self.max_buffered_bytes = max_buffered_bytes
        self.max_buffered_objects = max_buffered_objects
        self.max_completed_aus = max_completed_aus
        self._assemblies: dict[tuple[int, int], _Assembly] = {}
        self._completed: dict[tuple[int, int], tuple[int, int, int, int, int]] = {}
        self._buffered_bytes = 0
        self._buffered_objects = 0

    @property
    def inflight_count(self) -> int:
        return len(self._assemblies)

    @property
    def buffered_bytes(self) -> int:
        return self._buffered_bytes

    @property
    def buffered_object_count(self) -> int:
        return self._buffered_objects

    @staticmethod
    def _metadata(packet: Crf1Packet) -> tuple[int, int, int, int, int]:
        return (
            packet.au_bytes,
            packet.shard_bytes,
            packet.data_shard_count,
            packet.parity_group_size,
            packet.au_crc32,
        )

    def _reserve(self, byte_count: int, object_count: int = 1) -> None:
        if self._buffered_bytes + byte_count > self.max_buffered_bytes:
            raise ValueError("CRF1 reassembly byte limit exceeded")
        if self._buffered_objects + object_count > self.max_buffered_objects:
            raise ValueError("CRF1 reassembly object limit exceeded")

    def _drop(self, key: tuple[int, int]) -> None:
        assembly = self._assemblies.pop(key)
        self._buffered_bytes -= assembly.stored_bytes
        self._buffered_objects -= assembly.stored_objects

    def cancel(self, stream_id: int, au_id: int) -> bool:
        """Discard one incomplete AU; return whether an assembly was removed."""
        _require_uint("stream_id", stream_id, 0xFFFF_FFFF)
        _require_uint("au_id", au_id, 0xFFFF_FFFF_FFFF_FFFF)
        key = (stream_id, au_id)
        if key not in self._assemblies:
            return False
        self._drop(key)
        return True

    def reset(self) -> None:
        """Discard all bounded incomplete and completed reassembly state."""
        self._assemblies.clear()
        self._completed.clear()
        self._buffered_bytes = 0
        self._buffered_objects = 0

    def _recover_group(self, packet: Crf1Packet, assembly: _Assembly) -> None:
        parity = assembly.parity.get(packet.group_start)
        if parity is None:
            return
        group_indices = range(packet.group_start, packet.group_start + packet.group_count)
        missing = [index for index in group_indices if index not in assembly.data]
        if len(missing) != 1:
            return
        self._reserve(
            min(
                packet.shard_bytes,
                packet.au_bytes - missing[0] * packet.shard_bytes,
            )
        )
        recovered = bytearray(parity)
        for index in group_indices:
            shard = assembly.data.get(index)
            if shard is not None:
                for offset, value in enumerate(shard):
                    recovered[offset] ^= value
        missing_index = missing[0]
        expected_length = min(
            packet.shard_bytes, packet.au_bytes - missing_index * packet.shard_bytes
        )
        payload = bytes(recovered[:expected_length])
        assembly.data[missing_index] = payload
        assembly.stored_bytes += len(payload)
        assembly.stored_objects += 1
        self._buffered_bytes += len(payload)
        self._buffered_objects += 1

    def push(self, raw_packet: bytes) -> bytes | None:
        """Accept one packet and return a complete AU, or ``None`` if incomplete."""
        packet = Crf1Packet.unpack(raw_packet)
        if packet.au_bytes > self.max_au_bytes:
            raise ValueError("CRF1 access unit exceeds the configured size limit")
        key = (packet.stream_id, packet.au_id)
        metadata = self._metadata(packet)
        completed_metadata = self._completed.get(key)
        if completed_metadata is not None:
            if completed_metadata != metadata:
                raise ValueError("conflicting CRF1 metadata for a completed access unit")
            return None
        assembly = self._assemblies.get(key)
        is_new = assembly is None
        if is_new:
            if len(self._assemblies) >= self.max_inflight_aus:
                raise ValueError("CRF1 in-flight access-unit limit exceeded")
            assembly = _Assembly(metadata=metadata)
        elif assembly.metadata != metadata:
            raise ValueError("conflicting CRF1 metadata for one access unit")
        assert assembly is not None

        target = assembly.parity if packet.is_parity else assembly.data
        target_key = packet.group_start if packet.is_parity else packet.shard_index
        previous = target.get(target_key)
        if previous is not None:
            if previous != packet.payload:
                raise ValueError("conflicting duplicate CRF1 shard")
        else:
            self._reserve(len(packet.payload))
            if is_new:
                self._assemblies[key] = assembly
            target[target_key] = packet.payload
            assembly.stored_bytes += len(packet.payload)
            assembly.stored_objects += 1
            self._buffered_bytes += len(packet.payload)
            self._buffered_objects += 1

        self._recover_group(packet, assembly)
        if len(assembly.data) != packet.data_shard_count:
            return None
        access_unit = b"".join(assembly.data[index] for index in range(packet.data_shard_count))
        if len(access_unit) != packet.au_bytes or _crc32(access_unit) != packet.au_crc32:
            self._drop(key)
            raise ValueError("CRF1 access-unit CRC mismatch")
        self._drop(key)
        self._completed[key] = metadata
        if len(self._completed) > self.max_completed_aus:
            del self._completed[next(iter(self._completed))]
        return access_unit
