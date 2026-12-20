from __future__ import annotations

import struct
import unittest
from pathlib import Path

from tools import ceva_diff_map
from tools import ceva_record_container as container


ROOT = Path(__file__).resolve().parents[2]
FW = ROOT / "work/fw"


def make_record(record_type: int, address: int, payload: bytes) -> bytes:
    return struct.pack(
        "<8I", record_type, len(payload), address, 0, 0, 0, 0, 0
    ) + payload


def make_image(*records: tuple[int, int, bytes]) -> bytes:
    return b"".join(make_record(*record) for record in records) + make_record(0, 0, b"")


class CevaRecordContainerTests(unittest.TestCase):
    def test_reassembly_skips_headers_and_keeps_type_in_address_identity(self) -> None:
        image = make_image(
            (1, 0x1000, b"AB"),
            (1, 0x1002, b"CD"),
            (2, 0x1000, b"xy"),
        )
        records = container.parse_records(image)
        segments = container.logical_segments(image, records)

        self.assertEqual(
            [(segment.record_type, segment.address, segment.data) for segment in segments],
            [(1, 0x1000, b"ABCD"), (2, 0x1000, b"xy")],
        )
        self.assertEqual(
            container.read_logical_payload(image, records, 1, 0x1001, 3), b"BCD"
        )
        self.assertEqual(
            container.find_logical(segments, b"BCD"), ((1, 0x1001),)
        )

    def test_parser_rejects_nonfinal_or_nonzero_terminator(self) -> None:
        with self.assertRaisesRegex(container.ContainerError, "not the final"):
            container.parse_records(make_record(0, 0, b"") + b"extra")
        malformed = struct.pack("<8I", 0, 0, 1, 0, 0, 0, 0, 0)
        with self.assertRaisesRegex(container.ContainerError, "malformed"):
            container.parse_records(malformed)

    def test_logical_match_crosses_different_physical_record_boundaries(self) -> None:
        payload = bytes(range(80))
        left_image = make_image((1, 0x1000, payload[:40]), (1, 0x1028, payload[40:]))
        right_image = make_image((1, 0x2000, payload[:30]), (1, 0x201E, payload[30:]))
        left = container.logical_segments(left_image)
        right = container.logical_segments(right_image)

        matches = ceva_diff_map.exact_logical_matches(
            left, right, anchor_bytes=8, min_bytes=64, alignment=2
        )

        self.assertIn(
            ceva_diff_map.LogicalMatch(1, 0x1000, 0x1050, 1, 0x2000, 0x2050),
            matches,
        )

    def test_cp_x450_exact_typed_ranges_and_target_addresses(self) -> None:
        image = (FW / "cp_X450.bin").read_bytes()
        records = container.parse_records(image)
        segments = container.logical_segments(image, records)

        self.assertEqual(len(image), 0x85760)
        self.assertEqual(len(records), 139)
        self.assertEqual(records[0], container.Record(0, 1, 0x1000, 0))
        self.assertEqual(records[46], container.Record(0x2C300, 2, 0x6E0, 0))
        self.assertEqual(records[-1], container.Record(0x85740, 0, 0, 0))
        self.assertEqual(
            [(item.record_type, item.address, item.address_end) for item in segments],
            [
                (1, 0x00000000, 0x000231C0),
                (1, 0x11900000, 0x119087E0),
                (1, 0x12A00000, 0x12A003A0),
                (2, 0x00000000, 0x000006E0),
                (2, 0x00012000, 0x0002BF40),
                (2, 0x0007F000, 0x0007F020),
                (2, 0x11A84E40, 0x11AB3960),
                (2, 0x11AB4940, 0x11AC4000),
                (2, 0x11DFF000, 0x11DFF0A0),
            ],
        )
        self.assertEqual(
            container.find_logical(segments, b"invalid rs type"),
            ((2, 0x11AB33F8),),
        )
        self.assertEqual(
            container.find_logical(segments, b"DL RxChEst runs longer than 1.2ms"),
            ((2, 0x11AB3538),),
        )

    def test_cp_x451_exact_typed_ranges(self) -> None:
        image = (FW / "cp_X451.bin").read_bytes()
        records = container.parse_records(image)
        segments = container.logical_segments(image, records)

        self.assertEqual(len(image), 0x774A0)
        self.assertEqual(len(records), 124)
        self.assertEqual(records[29], container.Record(0x1BD80, 2, 0x780, 0))
        self.assertEqual(records[-1], container.Record(0x77480, 0, 0, 0))
        self.assertEqual(
            [(item.record_type, item.address, item.address_end) for item in segments],
            [
                (1, 0x00000000, 0x00016D80),
                (1, 0x11E00000, 0x11E048C0),
                (1, 0x12C00000, 0x12C003A0),
                (2, 0x00000000, 0x00000780),
                (2, 0x0000A000, 0x00026000),
                (2, 0x0007F000, 0x0007F020),
                (2, 0x11F84E40, 0x11FB3E00),
                (2, 0x11FB5000, 0x11FC4340),
                (2, 0x12200000, 0x122000A0),
            ],
        )

    def test_qpp_tables_are_clean_and_stable_after_reassembly(self) -> None:
        x164 = (FW / "cp_X164.bin").read_bytes()
        x451 = (FW / "cp_X451.bin").read_bytes()
        x164_records = container.parse_records(x164)
        x451_records = container.parse_records(x451)

        clean = container.read_logical_payload(x451, x451_records, 2, 0xC190, 0x468)
        k_table, f1_table, f2_table = (
            clean[index * 0x178 : (index + 1) * 0x178] for index in range(3)
        )

        self.assertEqual(
            container.read_logical_payload(x164, x164_records, 2, 0x2864, 0x468),
            clean,
        )
        self.assertEqual(
            container.read_logical_payload(x451, x451_records, 2, 0xAC84, 0x468),
            clean,
        )
        self.assertNotEqual(x164[0x56FDC : 0x56FDC + 0x178], f1_table)
        self.assertEqual(len(k_table), 188 * 2)
        self.assertEqual(len(f1_table), 188 * 2)
        self.assertEqual(len(f2_table), 188 * 2)

    def test_brp_bridge_uses_logical_addresses_and_survives_release_mapping(self) -> None:
        x164 = (FW / "cp_X164.bin").read_bytes()
        x451 = (FW / "cp_X451.bin").read_bytes()
        old_x451 = (FW / "dsp_X451.bin").read_bytes()
        x164_records = container.parse_records(x164)
        x451_records = container.parse_records(x451)
        old_x451_records = container.parse_records(old_x451)

        x164_block = container.read_logical_payload(
            x164, x164_records, 2, 0x1164C894, 0x1EA
        )
        x451_block = container.read_logical_payload(
            x451, x451_records, 2, 0x11FB3694, 0x1EA
        )
        old_x451_block = container.read_logical_payload(
            old_x451, old_x451_records, 2, 0x11FB3694, 0x1EA
        )

        self.assertEqual(x164_block, x451_block)
        self.assertEqual(x451_block, old_x451_block)
        self.assertIn(b"DdTxBrpDescCfg", x451_block)
        self.assertNotEqual(0x12C04000 + 0x677BC, 0x11FB373C)


if __name__ == "__main__":
    unittest.main()
