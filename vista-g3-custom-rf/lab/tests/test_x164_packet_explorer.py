from __future__ import annotations

import re
import struct
import unittest
from pathlib import Path

from tools import x164_packet_explorer as explorer


ROOT = Path(__file__).resolve().parents[2]
TABLE_PATH = ROOT / "external/seewa-eks/info/t32_insn_bruteforce/insn_16.txt"
FIRMWARE_PATH = ROOT / "work/fw/cp_X164.bin"
X451_FIRMWARE_PATH = ROOT / "work/fw/cp_X451.bin"


def make_record(record_type: int, address: int, payload: bytes) -> bytes:
    return struct.pack(
        "<8I", record_type, len(payload), address, 0, 0, 0, 0, 0
    ) + payload


def read_logical_payload(
    image: bytes, records: tuple[explorer.Record, ...], record_type: int, start: int, size: int
) -> bytes:
    result = bytearray()
    address = start
    while len(result) < size:
        record = next(
            record
            for record in records
            if record.record_type == record_type
            and record.address <= address < record.address + record.size
        )
        offset = address - record.address
        take = min(size - len(result), record.size - offset)
        file_offset = record.payload_offset + offset
        result.extend(image[file_offset : file_offset + take])
        address += take
    return bytes(result)


class X164PacketExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.table = explorer.load_table(TABLE_PATH)

    def test_public_table_is_complete_and_preserves_known_zero_tail_rows(self) -> None:
        self.assertEqual(len(self.table), 0x10000)
        self.assertEqual(self.table[0x3CA0], "SQ.nop")
        self.assertEqual(self.table[0x3D01].count(" || ") + 1, 2)
        self.assertTrue(self.table[0xC000].startswith("LS0.ld{b,u}"))
        self.assertTrue(self.table[0xC000].endswith("SC.cmps{eq} r0,#0x0,prs0"))

    def test_bit_14_is_not_applied_to_a_16_bit_candidate(self) -> None:
        candidate = explorer.inspect_candidate(
            struct.pack("<H", 0x4000), 0, self.table
        )

        self.assertEqual(candidate.possible_width, 2)
        self.assertFalse(candidate.possible_vliw_next)
        self.assertIsNone(candidate.raw_second_halfword)

    def test_ordinary_32_bit_candidate_keeps_second_halfword_raw(self) -> None:
        image = struct.pack("<HH", 0xC000, 0x1234)
        candidate = explorer.inspect_candidate(image, 0, self.table)

        self.assertEqual(candidate.possible_width, 4)
        self.assertEqual(candidate.raw_second_halfword, 0x1234)
        self.assertTrue(candidate.second_halfword_available)
        self.assertTrue(candidate.possible_vliw_next)
        self.assertEqual(candidate.family_hint, self.table[0xC000].split(" || ", 1)[0])
        self.assertNotIn("1234", candidate.family_hint)

    def test_packet_control_ranges_are_not_forced_into_instruction_widths(self) -> None:
        short_control = explorer.inspect_candidate(
            struct.pack("<H", 0x3D01), 0, self.table
        )
        wide_control = explorer.inspect_candidate(
            struct.pack("<H", 0xF800), 0, self.table
        )

        self.assertEqual(
            short_control.packet_control_kind,
            "x1622-3dxx-packet-control-candidate",
        )
        self.assertIsNone(short_control.possible_width)
        self.assertEqual(short_control.zero_tail_operations, 2)
        self.assertEqual(
            wide_control.packet_control_kind,
            "x1622-f4xx-fbxx-packet-control-candidate",
        )
        self.assertIsNone(wide_control.possible_width)
        self.assertIsNone(wide_control.family_hint)

    def test_truncated_possible_32_bit_candidate_stays_inside_payload(self) -> None:
        candidate = explorer.inspect_candidate(
            struct.pack("<H", 0x8000), 0, self.table, payload_end=2
        )

        self.assertEqual(candidate.possible_width, 4)
        self.assertIsNone(candidate.raw_second_halfword)
        self.assertFalse(candidate.second_halfword_available)
        self.assertIn(
            "raw-second-halfword-unavailable", explorer.format_candidate(candidate)
        )

    def test_record_parser_maps_payload_and_rejects_header_as_payload(self) -> None:
        image = (
            make_record(1, 0x1000, b"\xa0\x3c")
            + make_record(2, 0x2000, b"ABCD")
            + make_record(0, 0, b"")
        )
        records = explorer.parse_records(image)

        self.assertEqual(
            [(record.record_type, record.size, record.address) for record in records],
            [(1, 2, 0x1000), (2, 4, 0x2000), (0, 0, 0)],
        )
        first = records[0]
        self.assertEqual(first.logical_address(first.payload_offset), 0x1000)
        self.assertEqual(explorer.record_at_file_offset(records, 0)[1], "header")
        self.assertEqual(
            explorer.record_at_file_offset(records, first.payload_offset)[1], "payload"
        )

    def test_record_parser_rejects_missing_terminator(self) -> None:
        with self.assertRaisesRegex(explorer.ExplorerError, "terminator"):
            explorer.parse_records(make_record(1, 0, b"\x00\x00"))

    def test_cp_x164_record_boundary_and_brp_logical_address_are_stable(self) -> None:
        image = FIRMWARE_PATH.read_bytes()
        records = explorer.parse_records(image)

        self.assertEqual(len(image), 0xAF1A0)
        self.assertEqual(len(records), 178)
        self.assertEqual(records[0], explorer.Record(0, 1, 0x1000, 0))
        self.assertEqual(records[87], explorer.Record(0x55FE0, 2, 0x1000, 0x1A00))
        self.assertEqual(records[-1], explorer.Record(0xAF180, 0, 0, 0))

        brp_record, location = explorer.record_at_file_offset(records, 0xA919C)
        self.assertEqual(location, "payload")
        self.assertEqual(brp_record.header_offset, 0xA9140)
        self.assertEqual(brp_record.logical_address(0xA919C), 0x1164C93C)
        self.assertEqual(
            image[0xA919C : 0xA919C + len(b"DdTxBrpDescCfg")],
            b"DdTxBrpDescCfg",
        )

    def test_reassembled_x164_x451_brp_bridge_is_exactly_490_bytes(self) -> None:
        x164 = FIRMWARE_PATH.read_bytes()
        x451 = X451_FIRMWARE_PATH.read_bytes()
        x164_records = explorer.parse_records(x164)
        x451_records = explorer.parse_records(x451)

        x164_block = read_logical_payload(
            x164, x164_records, 2, 0x1164C894, 0x1EA
        )
        x451_block = read_logical_payload(
            x451, x451_records, 2, 0x11FB3694, 0x1EA
        )

        self.assertEqual(x164_block, x451_block)
        self.assertIn(b"DdTxBrpCalcPara", x164_block)
        self.assertIn(b"DdTxBrpDescCfg", x164_block)
        self.assertIn(b"DdTxBrpRegCfg", x164_block)

    def test_brp_logical_addresses_are_not_raw_constants_in_type1_payloads(self) -> None:
        image = FIRMWARE_PATH.read_bytes()
        records = explorer.parse_records(image)
        code = b"".join(
            image[record.payload_offset : record.payload_end]
            for record in records
            if record.record_type == 1
        )

        for address in (0x1164C8C4, 0x1164C93C, 0x1164C9D4):
            self.assertNotIn(address.to_bytes(4, "little"), code)
            self.assertNotIn(address.to_bytes(4, "big"), code)

    def test_find_words_scans_only_explicit_ranges(self) -> None:
        image = struct.pack("<HHH", 0x3CA0, 0x0000, 0x3CA0)
        matches = explorer.find_words(
            image, self.table, re.compile(r"SQ[.]nop"), ((0, 2),)
        )

        self.assertEqual(matches, [0])


if __name__ == "__main__":
    unittest.main()
