from pathlib import Path

import numpy as np
import pytest

from v1lab.data_plane import (
    DataPlaneHeader,
    ProductKind,
    RecordFlags,
    ReplayChunk,
    S2ReplaySource,
    S2SelectedBinExporter,
    V1Numerology,
)


def test_budget_matches_measured_numerology_arithmetic():
    n = V1Numerology()
    assert n.physical_s2_raw_bytes_per_second() == 245_760_000
    assert n.compact_raw_bytes_per_second(antennas=1) == 122_880_000
    assert n.selected_bin_bytes_per_second(1092, 4) == 61_152_000
    assert n.selected_bin_bytes_per_second(1092, 2, data_only=True) == 26_208_000
    assert n.selected_bin_bytes_per_second(1092, 2, reference_only=True) == 4_368_000
    assert n.llr_bytes_per_second(1092, modulation_bits=6, bits_per_llr=2) == 19_656_000
    assert n.max_selected_bins(20_000_000, bytes_per_complex=4) == 357
    assert n.max_selected_bins(20_000_000, bytes_per_complex=2) == 714


@pytest.mark.parametrize(
    ("selector", "tbs_bits", "tbs_bytes", "one_tb_rate", "two_tb_rate"),
    (
        (1, 39_232, 4_904, 4_904_000, 9_808_000),
        (2, 34_776, 4_347, 4_347_000, 8_694_000),
    ),
)
def test_tbs_budget_preserves_both_unresolved_selector_candidates(
    selector, tbs_bits, tbs_bytes, one_tb_rate, two_tb_rate
):
    # DlBw=5 selects row 2 and initialized profile 0 maps DlMCS 22 to
    # column 20. The selector parameter is retained because runtime selection
    # remains unknown; neither candidate is a default.
    assert selector in (1, 2)
    assert tbs_bits // 8 == tbs_bytes
    n = V1Numerology()
    assert n.transport_block_bytes_per_second(tbs_bits) == one_tb_rate
    assert (
        n.transport_block_bytes_per_second(tbs_bits, blocks_per_subframe=2)
        == two_tb_rate
    )


def test_header_round_trip_is_replay_only():
    header = DataPlaneHeader(
        kind=ProductKind.FFT_BINS_CI16,
        flags=RecordFlags.REPLAY | RecordFlags.DISCONTINUITY,
        payload_bytes=64,
        sequence=3,
        sample_index=15_360,
        sample_rate_hz=30_720_000,
        unit_count=16,
        stream_id=2,
    )
    assert DataPlaneHeader.unpack(header.pack()) == header

    unsupported = bytearray(header.pack())
    unsupported[4] = 2
    with pytest.raises(ValueError, match="unsupported"):
        DataPlaneHeader.unpack(bytes(unsupported))

    unknown_flags = DataPlaneHeader(
        kind=ProductKind.FFT_BINS_CI16,
        flags=RecordFlags.REPLAY | RecordFlags(1 << 15),
        payload_bytes=0,
        sequence=0,
        sample_index=0,
        sample_rate_hz=30_720_000,
        unit_count=0,
    )
    with pytest.raises(ValueError, match="unknown record flags"):
        unknown_flags.pack()

    live = DataPlaneHeader(
        kind=ProductKind.TRANSPORT_BLOCK,
        flags=RecordFlags(0),
        payload_bytes=1,
        sequence=0,
        sample_index=0,
        sample_rate_hz=30_720_000,
        unit_count=1,
    )
    with pytest.raises(ValueError, match="REPLAY"):
        live.pack()


def test_replay_source_chunks_s2_frames_with_timeline(tmp_path: Path):
    capture = tmp_path / "capture.iq"
    capture.write_bytes(bytes(range(40)))  # five 8-byte Sparrow2 frames

    source = S2ReplaySource(capture)
    chunks = list(source.chunks(frames_per_chunk=2))

    assert source.frame_count == 5
    assert [chunk.header.sequence for chunk in chunks] == [0, 1, 2]
    assert [chunk.header.sample_index for chunk in chunks] == [0, 2, 4]
    assert [chunk.header.unit_count for chunk in chunks] == [2, 2, 1]
    assert [chunk.header.payload_bytes for chunk in chunks] == [16, 16, 8]
    assert all(chunk.header.flags & RecordFlags.REPLAY for chunk in chunks)
    for chunk in chunks:
        chunk.validate()
        assert DataPlaneHeader.unpack(chunk.header.pack()) == chunk.header

    corrupted = ReplayChunk(header=chunks[0].header, payload=b"\xff" + chunks[0].payload[1:])
    with pytest.raises(ValueError, match="CRC mismatch"):
        corrupted.validate()


def test_replay_source_rejects_nonlocal_and_malformed_inputs(tmp_path: Path):
    with pytest.raises(ValueError, match="local replay"):
        S2ReplaySource("tcp://127.0.0.1/capture.iq")

    wrong_extension = tmp_path / "capture.bin"
    wrong_extension.write_bytes(b"\0" * 8)
    with pytest.raises(ValueError, match=r"\.iq"):
        S2ReplaySource(wrong_extension)

    malformed = tmp_path / "capture.iq"
    malformed.write_bytes(b"\0" * 7)
    with pytest.raises(ValueError, match="divisible by 8"):
        S2ReplaySource(malformed)


def _normal_cp_symbol_frames(cp_length: int) -> np.ndarray:
    """Build one exact, integer-valued two-lane normal-CP symbol."""
    n = np.arange(2048)
    lane0_i = 8192 + 4096 * np.where(n % 2 == 0, 1, -1)
    lane0_q = np.full(2048, -4096)
    lane1_i = np.full(2048, -8192)
    lane1_q = np.full(2048, 4096)
    useful = np.column_stack((lane0_i, lane0_q, lane1_i, lane1_q)).astype("<i2")
    return np.concatenate((useful[-cp_length:], useful))


def test_selected_bin_exporter_uses_explicit_shifted_bins_and_either_lane(tmp_path: Path):
    capture = tmp_path / "synthetic.iq"
    prefix = np.zeros((17, 4), dtype="<i2")
    np.concatenate((prefix, _normal_cp_symbol_frames(160))).tofile(capture)
    source = S2ReplaySource(capture)

    lane0 = list(
        S2SelectedBinExporter(
            source,
            bins=[0, 1024],
            lane=0,
            quantization="ci16",
            slot_start_sample=17,
        ).records()
    )
    assert len(lane0) == 1
    record = lane0[0]
    assert record.header.kind == ProductKind.FFT_BINS_CI16
    assert record.header.sequence == 0
    assert record.header.sample_index == 17
    assert record.header.stream_id == 0
    assert record.header.unit_count == 2
    # The payload retains caller order: shifted Nyquist bin, then shifted DC.
    assert np.frombuffer(record.payload, dtype="<i2").tolist() == [4096, 0, 8192, -4096]
    record.validate()

    lane1 = list(
        S2SelectedBinExporter(
            source,
            bins=[1024],
            lane=1,
            quantization="ci8",
            slot_start_sample=17,
        ).records()
    )
    assert len(lane1) == 1
    assert lane1[0].header.kind == ProductKind.FFT_BINS_CI8
    assert lane1[0].header.stream_id == 1
    assert np.frombuffer(lane1[0].payload, dtype="i1").tolist() == [-32, 16]
    lane1[0].validate()


def test_selected_bin_exporter_marks_a_started_incomplete_symbol(tmp_path: Path):
    capture = tmp_path / "truncated-symbol.iq"
    first = _normal_cp_symbol_frames(160)
    second = _normal_cp_symbol_frames(144)
    trailing_partial_cp = second[:100]
    np.concatenate((first, second, trailing_partial_cp)).tofile(capture)

    records = list(
        S2SelectedBinExporter(
            S2ReplaySource(capture), bins=[1024], lane=0, quantization="ci16"
        ).records()
    )

    assert [record.header.sequence for record in records] == [0, 1, 2]
    assert [record.header.sample_index for record in records] == [0, 2208, 4400]
    assert not records[0].header.flags & RecordFlags.DISCONTINUITY
    assert not records[1].header.flags & RecordFlags.DISCONTINUITY
    incomplete = records[2]
    assert incomplete.header.flags & RecordFlags.REPLAY
    assert incomplete.header.flags & RecordFlags.CRC_VALID
    assert incomplete.header.flags & RecordFlags.DISCONTINUITY
    assert incomplete.header.unit_count == 0
    assert incomplete.header.payload_bytes == 0
    assert incomplete.header.payload_crc32 == 0
    incomplete.validate()


def test_selected_bin_exporter_rejects_invalid_configuration(tmp_path: Path):
    capture = tmp_path / "synthetic.iq"
    _normal_cp_symbol_frames(160).tofile(capture)
    source = S2ReplaySource(capture)

    for bins in ([], [-1], [2048], [1, 1], [1.5], [True], None, 1):
        with pytest.raises(ValueError, match="bin"):
            S2SelectedBinExporter(source, bins=bins, lane=0, quantization="ci16")
    for lane in (-1, 2, "0", True):
        with pytest.raises(ValueError, match="lane"):
            S2SelectedBinExporter(source, bins=[0], lane=lane, quantization="ci16")
    for quantization in ("cf32", "CI16", "", None):
        with pytest.raises(ValueError, match="quantization"):
            S2SelectedBinExporter(source, bins=[0], lane=0, quantization=quantization)
    with pytest.raises(ValueError, match="non-negative integer"):
        S2SelectedBinExporter(
            source, bins=[0], lane=0, quantization="ci16", slot_start_sample=-1
        )
    with pytest.raises(ValueError, match="beyond"):
        S2SelectedBinExporter(
            source,
            bins=[0],
            lane=0,
            quantization="ci16",
            slot_start_sample=source.frame_count + 1,
        )
    with pytest.raises(ValueError, match="S2ReplaySource"):
        S2SelectedBinExporter(
            capture, bins=[0], lane=0, quantization="ci16"  # type: ignore[arg-type]
        )


def test_selected_bin_record_rejects_unit_count_mismatch(tmp_path: Path):
    capture = tmp_path / "synthetic.iq"
    _normal_cp_symbol_frames(160).tofile(capture)
    record = next(
        S2SelectedBinExporter(
            S2ReplaySource(capture), bins=[1024], lane=0, quantization="ci16"
        ).records()
    )
    bad_header = DataPlaneHeader(
        kind=record.header.kind,
        flags=record.header.flags,
        payload_bytes=record.header.payload_bytes,
        sequence=record.header.sequence,
        sample_index=record.header.sample_index,
        sample_rate_hz=record.header.sample_rate_hz,
        unit_count=2,
        stream_id=record.header.stream_id,
        payload_crc32=record.header.payload_crc32,
    )
    with pytest.raises(ValueError, match="unit count"):
        ReplayChunk(header=bad_header, payload=record.payload).validate()
