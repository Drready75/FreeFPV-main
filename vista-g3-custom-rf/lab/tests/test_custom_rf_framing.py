from dataclasses import replace

import pytest

import v1lab.custom_rf.framing as framing
from v1lab.custom_rf.framing import (
    MAX_CRF1_AU_BYTES,
    MAX_CRF1_BUFFERED_OBJECTS,
    MAX_CRF1_DATA_SHARDS,
    MAX_CRF1_RAW_PACKET_BYTES,
    MAX_CRF1_SHARD_BYTES,
    AccessUnitReassembler,
    Crf1Packet,
    fragment_access_unit,
)


def _packets(access_unit: bytes, *, au_id: int = 7) -> list[bytes]:
    return fragment_access_unit(
        access_unit,
        stream_id=3,
        au_id=au_id,
        shard_bytes=11,
        parity_group_size=3,
    )


def test_crf1_packet_round_trip_and_packet_crc_rejection():
    encoded = _packets(bytes(range(50)))
    packet = Crf1Packet.unpack(encoded[0])
    assert packet.stream_id == 3
    assert packet.au_id == 7
    assert packet.shard_index == 0
    assert packet.payload == bytes(range(11))
    assert packet.pack() == encoded[0]

    corrupt = bytearray(encoded[0])
    corrupt[-1] ^= 0x80
    with pytest.raises(ValueError, match="packet CRC mismatch"):
        Crf1Packet.unpack(bytes(corrupt))

    trailing = encoded[0] + b"unexpected"
    with pytest.raises(ValueError, match="length does not exactly match"):
        Crf1Packet.unpack(trailing)

    truncated = encoded[0][:-1]
    with pytest.raises(ValueError, match="length does not exactly match"):
        Crf1Packet.unpack(truncated)


def test_reassembly_recovers_exactly_one_missing_data_shard_per_group():
    access_unit = bytes((index * 19 + 5) % 256 for index in range(83))
    encoded = _packets(access_unit)
    parsed = [Crf1Packet.unpack(raw) for raw in encoded]
    missing_indices = {1, 4, 7}
    delivered = [
        raw
        for raw, packet in zip(encoded, parsed, strict=True)
        if packet.is_parity or packet.shard_index not in missing_indices
    ]
    reassembler = AccessUnitReassembler(max_buffered_bytes=4096)
    completed = None
    for raw in delivered:
        result = reassembler.push(raw)
        if result is not None:
            completed = result
    assert completed == access_unit
    assert reassembler.inflight_count == 0
    assert reassembler.buffered_bytes == 0


def test_reassembly_does_not_recover_two_missing_shards_in_one_group():
    access_unit = bytes(range(70))
    encoded = _packets(access_unit)
    parsed = [Crf1Packet.unpack(raw) for raw in encoded]
    delivered = [
        raw
        for raw, packet in zip(encoded, parsed, strict=True)
        if packet.is_parity or packet.shard_index not in {0, 1}
    ]
    reassembler = AccessUnitReassembler()
    assert all(reassembler.push(raw) is None for raw in delivered)
    assert reassembler.inflight_count == 1


def test_late_redundant_parity_does_not_reopen_completed_access_unit():
    access_unit = bytes(range(40))
    reassembler = AccessUnitReassembler(max_completed_aus=2)
    results = [reassembler.push(raw) for raw in _packets(access_unit)]
    assert [result for result in results if result is not None] == [access_unit]
    assert reassembler.inflight_count == 0
    assert reassembler.buffered_bytes == 0


def test_access_unit_crc_rejects_valid_packets_with_corrupted_au_content():
    access_unit = bytes(range(45))
    data_packets = [
        Crf1Packet.unpack(raw)
        for raw in _packets(access_unit)
        if not Crf1Packet.unpack(raw).is_parity
    ]
    damaged = replace(
        data_packets[1],
        payload=bytes([data_packets[1].payload[0] ^ 1]) + data_packets[1].payload[1:],
    )
    data_packets[1] = damaged
    reassembler = AccessUnitReassembler()
    for packet in data_packets[:-1]:
        assert reassembler.push(packet.pack()) is None
    with pytest.raises(ValueError, match="access-unit CRC mismatch"):
        reassembler.push(data_packets[-1].pack())
    assert reassembler.inflight_count == 0


def test_reassembly_is_bounded_and_rejects_conflicting_metadata():
    first_au = _packets(bytes(range(50)), au_id=1)
    second_au = _packets(bytes(range(60)), au_id=2)
    limited = AccessUnitReassembler(max_inflight_aus=1, max_buffered_bytes=1024)
    assert limited.push(first_au[0]) is None
    with pytest.raises(ValueError, match="in-flight"):
        limited.push(second_au[0])

    tiny = AccessUnitReassembler(max_buffered_bytes=5)
    with pytest.raises(ValueError, match="byte limit"):
        tiny.push(first_au[0])

    packet = Crf1Packet.unpack(first_au[1])
    conflicting = replace(packet, au_bytes=packet.au_bytes + packet.shard_bytes)
    with pytest.raises(ValueError, match="data shard count"):
        conflicting.pack()


def test_fragmenter_rejects_invalid_and_oversized_contract_values():
    with pytest.raises(ValueError, match="nonempty bytes"):
        fragment_access_unit(b"", stream_id=0, au_id=0, shard_bytes=10, parity_group_size=2)
    with pytest.raises(ValueError, match="at least 2"):
        fragment_access_unit(b"x", stream_id=0, au_id=0, shard_bytes=10, parity_group_size=1)
    with pytest.raises(ValueError, match="positive"):
        fragment_access_unit(b"x", stream_id=0, au_id=0, shard_bytes=0, parity_group_size=2)


def test_hard_protocol_limits_reject_huge_shards_before_crc_or_parity_allocation(monkeypatch):
    assert MAX_CRF1_RAW_PACKET_BYTES == framing._HEADER.size + MAX_CRF1_SHARD_BYTES
    assert MAX_CRF1_AU_BYTES > MAX_CRF1_SHARD_BYTES

    packet = _packets(b"payload")[0]
    fields = list(framing._HEADER.unpack(packet[: framing._HEADER.size]))
    fields[6] = MAX_CRF1_AU_BYTES + 1
    malformed_au = framing._HEADER.pack(*fields) + packet[framing._HEADER.size :]
    with pytest.raises(ValueError, match="access unit exceeds the protocol"):
        Crf1Packet.unpack(malformed_au)

    fields = list(framing._HEADER.unpack(packet[: framing._HEADER.size]))
    fields[7] = MAX_CRF1_SHARD_BYTES + 1
    malformed = framing._HEADER.pack(*fields) + packet[framing._HEADER.size :]
    with pytest.raises(ValueError, match="shard exceeds the protocol"):
        Crf1Packet.unpack(malformed)

    with pytest.raises(ValueError, match="raw-packet limit"):
        Crf1Packet.unpack(b"\0" * (MAX_CRF1_RAW_PACKET_BYTES + 1))

    def unexpected_parity_allocation(*_args):
        raise AssertionError("parity allocation ran before shard validation")

    monkeypatch.setattr(framing, "_xor_padded", unexpected_parity_allocation)
    with pytest.raises(ValueError, match="shard_bytes"):
        fragment_access_unit(
            b"x",
            stream_id=0,
            au_id=0,
            shard_bytes=MAX_CRF1_SHARD_BYTES + 1,
            parity_group_size=2,
        )


def test_fragment_and_reassembly_reject_object_count_amplification():
    with pytest.raises(ValueError, match="too many CRF1 data shards"):
        fragment_access_unit(
            b"x" * (MAX_CRF1_DATA_SHARDS + 1),
            stream_id=0,
            au_id=0,
            shard_bytes=1,
            parity_group_size=2,
        )

    encoded = fragment_access_unit(
        b"abcdef",
        stream_id=5,
        au_id=9,
        shard_bytes=1,
        parity_group_size=6,
    )
    data_packets = [raw for raw in encoded if not Crf1Packet.unpack(raw).is_parity]
    reassembler = AccessUnitReassembler(
        max_buffered_bytes=1024,
        max_buffered_objects=2,
    )
    assert reassembler.push(data_packets[0]) is None
    assert reassembler.push(data_packets[1]) is None
    with pytest.raises(ValueError, match="object limit"):
        reassembler.push(data_packets[2])
    assert reassembler.buffered_object_count == 2
    with pytest.raises(ValueError, match=str(MAX_CRF1_BUFFERED_OBJECTS)):
        AccessUnitReassembler(max_buffered_objects=MAX_CRF1_BUFFERED_OBJECTS + 1)


def test_stale_incomplete_assembly_can_be_cancelled_or_reset_explicitly():
    first = _packets(bytes(range(30)), au_id=101)
    second = _packets(bytes(range(30)), au_id=102)
    reassembler = AccessUnitReassembler(max_inflight_aus=1)
    assert reassembler.push(first[0]) is None
    with pytest.raises(ValueError, match="in-flight"):
        reassembler.push(second[0])

    assert reassembler.cancel(3, 101) is True
    assert reassembler.cancel(3, 101) is False
    assert reassembler.inflight_count == 0
    assert reassembler.buffered_bytes == 0
    assert reassembler.buffered_object_count == 0
    assert reassembler.push(second[0]) is None

    reassembler.reset()
    assert reassembler.inflight_count == 0
    assert reassembler.buffered_bytes == 0
    assert reassembler.buffered_object_count == 0
