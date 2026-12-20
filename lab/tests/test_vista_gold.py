"""Firmware-byte and algorithm checks for the Vista ARM Gold generator."""

from pathlib import Path

from lab.v1lab.vista_gold import gold_bits, hop_schedule, lte_gold_bits

ROOT = Path(__file__).resolve().parents[2]
RTOS = ROOT / "work/fw/cp_RTOS.bin"
VA_BASE = 0x10020000


def _word(data: bytes, va: int) -> int:
    offset = va - VA_BASE
    return int.from_bytes(data[offset : offset + 4], "little")


def test_firmware_sites_are_the_documented_instructions():
    data = RTOS.read_bytes()
    # push {r4,r5,r6,r7,lr}; x1 state = 1; warmup compare against 1600; sole bl.
    assert _word(data, 0x100382B4) == 0xE92D40F0
    assert _word(data, 0x100382C4) == 0xE3A01001
    assert _word(data, 0x10038310) == 0xE3520D19
    assert _word(data, 0x10038414) == 0xE3A02028
    assert _word(data, 0x10038418) == 0xE5940070
    word = _word(data, 0x10038420)
    imm = word & 0xFFFFFF
    if imm & 0x800000:
        imm -= 0x1000000
    assert (0x10038420 + 8) + (imm << 2) == 0x100382B4


def test_generator_matches_independent_lte_recurrence():
    for seed in (0, 1, 0x30000a18, 0x12345678):
        assert gold_bits(seed, 128) == lte_gold_bits(seed, 128)
    firmware = gold_bits(0x12345678, 16)
    assert firmware == [1, 1, 0, 1, 0, 0, 1, 0, 1, 1, 1, 0, 0, 0, 0, 1]


def test_seed_is_copied_into_l1_messages_not_a_symbol_buffer():
    data = RTOS.read_bytes()
    # opcode 0x1d, then the context seed stored at message body + 3.
    assert _word(data, 0x1003A1F8) == 0xE3A0001D
    assert _word(data, 0x1003A1FC) == 0xE5C60000
    assert _word(data, 0x1003A234) == 0xE5970070
    assert _word(data, 0x1003A238) == 0xE5860003
    # opcode 0x9d, seed word at body + 2.
    assert _word(data, 0x10049B38) == 0xE3A0009D
    assert _word(data, 0x10049B44) == 0xE5876002


def test_tb_record_stores_mcs_and_size_but_not_a_seed():
    data = RTOS.read_bytes()
    # MCS at +0x12, modulation class at +0x10, then TBS bits, bytes, bytes.
    assert _word(data, 0x1006A8AC) == 0xE1C451B2
    assert _word(data, 0x1006A8B8) == 0xE1C401B0
    assert _word(data, 0x1006A8F8) == 0xE5840000
    assert _word(data, 0x1006A900) == 0xE5840008
    assert _word(data, 0x1006A914) == 0xE5840004
    # Following message is type 7, length 0x30, and stores a pointer, not a seed.
    assert _word(data, 0x1007B1A8) == 0xE3A02007
    assert _word(data, 0x1007B1AC) == 0xE3A01030
    assert _word(data, 0x1007B260) == 0xE585002C


def test_hop_schedule_replaces_bits_with_the_selected_pair():
    frequencies, bandwidths = hop_schedule(0x55, 1010, 3, 1067, 3)
    bits = gold_bits(0x55, 40)
    assert len(frequencies) == len(bandwidths) == 40
    for bit, freq, bw in zip(bits, frequencies, bandwidths):
        if bit == 0:
            assert (freq, bw) == (1010, 3)
        else:
            assert (freq, bw) == (1067, 3)
