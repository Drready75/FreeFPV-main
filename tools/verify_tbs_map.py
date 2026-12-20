#!/usr/bin/env python3
"""Verify the cp_RTOS TBS selector, bandwidth row, and MCS translation.

This standard-library-only verifier reads the local cp_RTOS image. It neither
contacts a device or network nor reads key material.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

CP_BASE = 0x10020000
CP_SHA256 = "500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97"
DEFAULT_CP = Path("work/fw/cp_RTOS.bin")

SELECTOR_FUNCTION = 0x1006E764
ACTIVE_TBS_MAP = 0x10DB4BCC
TBS_SOURCES = {
    1: (0x10186710, (25, 50, 100), "6ec9f3336ed716c4549b939e633d670da7c50c14955ebbde6b1a65919253bb7b"),
    2: (0x1018686C, (25, 45, 90), "afe74a835e653304e1a08d40dbe92172a1a5a46ddf5bff1817cf35841159456f"),
}

SCATTER_SOURCE = 0x101B5878
SCATTER_DESTINATION = 0x10200000
SCATTER_SIZE = 0xA9944
SCATTER_DECOMPRESSOR = 0x1002028C
SCATTER_STREAM_END = 0x101D9CEC
RAM_SHA256 = "58c7e92348908d2b810cb5b6046aec19b2da6478b5e854d8018f4dd6a7c9fdb5"

MCS_PROFILE_INDEX = 0x1020089E
MCS_RECORDS = 0x10203294
MCS_RECORD_COUNT = 31
MCS_RECORD_SIZE = 3
MCS_PROFILE_COUNT = 2
MCS_RECORDS_SHA256 = "eeec96f27031f9304bfaab016c1fce13d09575fa947b86b29fc07eefa4baddb6"
MCS_MODULATION_FUNCTION = 0x1006E900
MCS_MODULATION_CALLERS = (
    0x1006A8B4,
    0x1006AB14,
    0x1006B028,
    0x1007B158,
    0x1007B9C4,
)
MCS_MODULATION_FUNCTION_SHA256 = "eed0079ddf881fbff26a4f12e4da32d892ab3ac55b6578153afef65fe2d13bc1"

# Every exact-address literal reference to MCS_PROFILE_INDEX in this image is
# loaded and followed by LDRH r0, [r0]. This does not rule out arbitrary memory
# writes, but it finds no normal direct writer in the static image.
MCS_PROFILE_LITERAL_POOLS = (
    0x1003421C,
    0x100366EC,
    0x10041204,
    0x1005A764,
    0x1006EB24,
    0x1007AF38,
    0x101748D0,
)
MCS_PROFILE_LOADS = (
    0x10034060,
    0x10034088,
    0x100362B0,
    0x10041144,
    0x10041374,
    0x1005A208,
    0x1006E860,
    0x1006E8B4,
    0x1006E90C,
    0x1007AC2C,
    0x10174804,
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class RawArmImage:
    def __init__(self, path: Path, base: int = CP_BASE) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.base = base

    def offset(self, va: int, size: int = 1) -> int:
        offset = va - self.base
        require(offset >= 0 and offset + size <= len(self.data), f"VA 0x{va:x} size {size} is not file-backed")
        return offset

    def read(self, va: int, size: int) -> bytes:
        offset = self.offset(va, size)
        return self.data[offset : offset + size]

    def u32(self, va: int) -> int:
        return struct.unpack("<I", self.read(va, 4))[0]

    def words(self, va: int, count: int) -> tuple[int, ...]:
        return struct.unpack("<" + "I" * count, self.read(va, count * 4))

    def branch_target(self, va: int) -> int:
        word = self.u32(va)
        require(((word >> 25) & 0x7) == 0x5, f"0x{va:x} is not an A32 immediate branch")
        require((word >> 28) != 0xF, f"0x{va:x} uses an unsupported branch encoding")
        immediate = word & 0xFFFFFF
        if immediate & 0x800000:
            immediate -= 1 << 24
        return (va + 8 + (immediate << 2)) & 0xFFFFFFFF

    def direct_branch_refs(self, target: int) -> list[int]:
        refs: list[int] = []
        for offset in range(0, len(self.data) - 3, 4):
            word = struct.unpack_from("<I", self.data, offset)[0]
            if ((word >> 25) & 0x7) != 0x5 or (word >> 28) == 0xF:
                continue
            immediate = word & 0xFFFFFF
            if immediate & 0x800000:
                immediate -= 1 << 24
            va = self.base + offset
            if ((va + 8 + (immediate << 2)) & 0xFFFFFFFF) == target:
                refs.append(va)
        return refs

    def pointer_refs(self, target: int) -> list[int]:
        needle = struct.pack("<I", target)
        refs: list[int] = []
        start = 0
        while True:
            offset = self.data.find(needle, start)
            if offset < 0:
                return refs
            refs.append(self.base + offset)
            start = offset + 1

    def literal_load_refs(self, literal_va: int) -> list[int]:
        refs: list[int] = []
        for offset in range(0, len(self.data) - 3, 4):
            word = struct.unpack_from("<I", self.data, offset)[0]
            # A32 LDR (immediate), P=1, W=0, L=1, Rn=pc.
            if ((word >> 26) & 0x3) != 0x1 or ((word >> 25) & 1) != 0:
                continue
            if ((word >> 24) & 1) != 1 or ((word >> 21) & 1) != 0 or ((word >> 20) & 1) != 1:
                continue
            if ((word >> 16) & 0xF) != 0xF:
                continue
            va = self.base + offset
            immediate = word & 0xFFF
            address = va + 8 + (immediate if ((word >> 23) & 1) else -immediate)
            if address == literal_va:
                refs.append(va)
        return refs


def expect_words(image: RawArmImage, va: int, expected: tuple[int, ...], label: str) -> None:
    actual = image.words(va, len(expected))
    require(actual == expected, f"{label} changed at 0x{va:x}: {actual!r} != {expected!r}")


def decompress_scatter(image: RawArmImage) -> bytes:
    """Reimplement the byte-oriented routine at 0x1002028c."""
    descriptor = image.words(0x101B56D8, 4)
    expected = (SCATTER_SOURCE, SCATTER_DESTINATION, SCATTER_SIZE, SCATTER_DECOMPRESSOR)
    require(descriptor == expected, f"scatter descriptor changed: {descriptor!r}")
    require(
        sha256(image.read(SCATTER_DECOMPRESSOR, 0x78))
        == "172e5d285a8fa70fd28ccd4e7f9642f90102b780158627a300a12cee23f2092a",
        "scatter decompressor bytes changed",
    )

    source = image.offset(SCATTER_SOURCE)
    stream_end = image.offset(SCATTER_STREAM_END)
    output = bytearray()
    control = image.data[source]
    source += 1

    while len(output) < SCATTER_SIZE:
        literal_code = control & 0x03
        if literal_code == 0:
            literal_code = image.data[source]
            source += 1
        match_code = control >> 4
        if match_code == 0:
            match_code = image.data[source]
            source += 1

        literal_length = literal_code - 1
        require(literal_length >= 0, "invalid negative scatter literal length")
        require(source + literal_length <= stream_end, "scatter literal exceeds stream")
        output.extend(image.data[source : source + literal_length])
        source += literal_length

        if match_code:
            low_distance = image.data[source]
            source += 1
            high_code = control & 0x0C
            if high_code == 0x0C:
                high_code = image.data[source]
                source += 1
                distance = low_distance + (high_code << 8)
            else:
                distance = low_distance + (high_code << 6)
            require(0 < distance <= len(output), f"invalid scatter back-reference distance {distance}")
            for _ in range(match_code + 2):
                output.append(output[-distance])

        require(len(output) <= SCATTER_SIZE, "scatter output exceeds declared size")
        if len(output) < SCATTER_SIZE:
            require(source < stream_end, "scatter stream ended early")
            control = image.data[source]
            source += 1

    require(image.data[source:stream_end] == b"\0\0\0", "unexpected scatter stream trailer")
    result = bytes(output)
    require(sha256(result) == RAM_SHA256, f"decompressed RAM hash changed: {sha256(result)}")
    return result


def ram_read(ram: bytes, va: int, size: int) -> bytes:
    offset = va - SCATTER_DESTINATION
    require(offset >= 0 and offset + size <= len(ram), f"RAM VA 0x{va:x} size {size} is out of range")
    return ram[offset : offset + size]


def verify_selector(image: RawArmImage) -> dict[str, Any]:
    require(
        sha256(image.read(SELECTOR_FUNCTION, 0xF0))
        == "8b161374c6c2856783161b7d1ea8fae1f91576aa7d29b080bad2d3c4558bf695",
        "TBS selector function changed",
    )
    require(image.words(0x1006EABC, 3) == (0x10186710, ACTIVE_TBS_MAP, 0x1018686C), "selector literal pool changed")
    require(image.direct_branch_refs(SELECTOR_FUNCTION) == [0x10035E18, 0x10059F84], "selector callers changed")
    require(image.direct_branch_refs(0x10035E04) == [0x10034134, 0x1003642C], "explicit-selector wrapper callers changed")

    # First direct caller forwards its r1 argument through r6. The second reads
    # the low byte of MMIO word 0xfffc1064.
    expect_words(image, 0x10035E04, (0xE92D41F0, 0xE1A05000, 0xE1A06001, 0xE1A07002, 0xE1A00006), "explicit selector wrapper")
    require(image.branch_target(0x10035E18) == SELECTOR_FUNCTION, "first selector call target changed")
    expect_words(image, 0x10059F78, (0xE59F1204, 0xE5911064, 0xE20100FF), "MMIO selector load")
    require(image.u32(0x1005A184) == 0xFFFC1000, "MMIO selector base changed")
    require(image.branch_target(0x10059F84) == SELECTOR_FUNCTION, "second selector call target changed")

    # The copier accepts only 1 and 2; other values enter the assertion path.
    expect_words(image, 0x1006E768, (0xE1A06000, 0xE3560001), "selector-1 comparison")
    expect_words(image, 0x1006E7C8, (0xE3560002, 0x1A000014), "selector-2 comparison")

    maps: dict[str, Any] = {}
    for selector, (source, prbs, expected_hash) in TBS_SOURCES.items():
        raw = image.read(source, 3 * 29 * 4)
        require(sha256(raw) == expected_hash, f"selector {selector} source map changed")
        rows = [list(struct.unpack_from("<29I", raw, row * 29 * 4)) for row in range(3)]
        maps[str(selector)] = {"source": source, "prbs": list(prbs), "rows": rows}
    return {
        "function": SELECTOR_FUNCTION,
        "callers": [0x10035E18, 0x10059F84],
        "accepted_values": [1, 2],
        "runtime_source": "low byte of MMIO 0xfffc1064; some initialization paths force value 1",
        "active_value_statically_known": False,
        "ram_destination": ACTIVE_TBS_MAP,
        "maps": maps,
    }


def verify_bandwidth_row(image: RawArmImage) -> dict[str, Any]:
    # 0x10036140 maps the internal enum to the externally reported code.
    expect_words(image, 0x10036144, (0xE3510001, 0x1A000001, 0xE3A00005), "bandwidth enum 1")
    expect_words(image, 0x10036154, (0xE3510002, 0x1A000001, 0xE3A00004), "bandwidth enum 2")
    expect_words(image, 0x10036164, (0xE3510003, 0x1A000001, 0xE3A00003), "bandwidth enum 3")
    expect_words(image, 0x10036174, (0xE3510004, 0x1A000001, 0xE3A00002), "bandwidth enum 4")
    code_by_enum = {1: 5, 2: 4, 3: 3, 4: 2}

    # 0x1003776c writes the row to record+0x14. Values 1/2 share row 2.
    expect_words(image, 0x10037778, (0xE3530001, 0x1A000002, 0xE3A00002, 0xE1C201B4), "row for enum 1")
    expect_words(image, 0x1003778C, (0xE3530002, 0x1A000002, 0xE3A00002, 0xE1C201B4), "row for enum 2")
    expect_words(image, 0x100377A0, (0xE3530003, 0x1A000002, 0xE3A00001, 0xE1C201B4), "row for enum 3")
    expect_words(image, 0x100377B4, (0xE3530004, 0x1A000001, 0xE3A00000, 0xE1C201B4), "row for enum 4")
    row_by_enum = {1: 2, 2: 2, 3: 1, 4: 0}

    observed_code = 5
    matching_enums = [enum for enum, code in code_by_enum.items() if code == observed_code]
    require(matching_enums == [1], "DlBw=5 no longer uniquely maps to internal enum 1")
    observed_row = row_by_enum[matching_enums[0]]
    require(observed_row == 2, "DlBw=5 row changed")

    # A representative TBS call loads record+0x14 as r0 immediately before the
    # lookup, while r1 receives the MCS value.
    expect_words(image, 0x1006A8EC, (0xE20510FF, 0xE5D40014), "lookup MCS and row arguments")
    require(image.branch_target(0x1006A8F4) == 0x1006E854, "TBS lookup call changed")
    return {
        "reported_code_by_internal_enum": {str(k): v for k, v in code_by_enum.items()},
        "row_by_internal_enum": {str(k): v for k, v in row_by_enum.items()},
        "observed_dl_bw": observed_code,
        "observed_internal_enum": matching_enums[0],
        "observed_row": observed_row,
    }


def verify_mcs_translation(image: RawArmImage, ram: bytes) -> dict[str, Any]:
    # 0x1006e854 computes profile*93 + mcs*3 and loads byte +2 as the TBS column.
    require(
        sha256(image.read(0x1006E854, 0x48))
        == "6caf696d65e4b193852255286bc6f132312f20ff44c55a65132bdec31f358193",
        "TBS lookup function changed",
    )
    expect_words(image, 0x1006E878, (0xE0814081, 0xE0800004, 0xE5D03002), "MCS record byte +2 lookup")
    require(image.words(0x1006EB24, 2) == (MCS_PROFILE_INDEX, MCS_RECORDS), "MCS lookup literals changed")

    records_size = MCS_PROFILE_COUNT * MCS_RECORD_COUNT * MCS_RECORD_SIZE
    records_raw = ram_read(ram, MCS_RECORDS, records_size)
    require(sha256(records_raw) == MCS_RECORDS_SHA256, "MCS records changed")
    profiles: list[list[tuple[int, int, int]]] = []
    expected_modulation_classes = (
        [0] * 12 + [1] * 7 + [2] * 12,
        [0] * 12 + [1] * 19,
    )
    for profile in range(MCS_PROFILE_COUNT):
        base = profile * MCS_RECORD_COUNT * MCS_RECORD_SIZE
        records = [tuple(records_raw[base + i * 3 : base + i * 3 + 3]) for i in range(MCS_RECORD_COUNT)]
        expected_first_bytes = list(range(MCS_RECORD_COUNT)) if profile == 0 else [min(i, 24) for i in range(MCS_RECORD_COUNT)]
        require([record[0] for record in records] == expected_first_bytes, f"profile {profile} first bytes changed")
        require(
            [record[1] for record in records] == expected_modulation_classes[profile],
            f"profile {profile} modulation classes changed",
        )
        profiles.append(records)

    require(
        sha256(image.read(MCS_MODULATION_FUNCTION, 0x3C)) == MCS_MODULATION_FUNCTION_SHA256,
        "MCS modulation-class accessor changed",
    )
    expect_words(
        image,
        0x1006E914,
        (0xE0600280, 0xE0800080, 0xE59F2204, 0xE0800002, 0xE0812081, 0xE0800002, 0xE5D00001),
        "MCS modulation-class byte +1 lookup",
    )
    require(
        image.direct_branch_refs(MCS_MODULATION_FUNCTION) == list(MCS_MODULATION_CALLERS),
        "MCS modulation-class callers changed",
    )

    profile_index = struct.unpack("<H", ram_read(ram, MCS_PROFILE_INDEX, 2))[0]
    require(profile_index == 0, f"initialized MCS profile changed: {profile_index}")
    require(profiles[0][22] == (22, 2, 20), f"profile-0 MCS-22 record changed: {profiles[0][22]!r}")
    require(profiles[1][22] == (22, 1, 21), f"profile-1 MCS-22 record changed: {profiles[1][22]!r}")

    require(image.pointer_refs(MCS_PROFILE_INDEX) == list(MCS_PROFILE_LITERAL_POOLS), "MCS profile literal references changed")
    loads: list[int] = []
    for pool in MCS_PROFILE_LITERAL_POOLS:
        loads.extend(image.literal_load_refs(pool))
    require(sorted(loads) == list(MCS_PROFILE_LOADS), "MCS profile load sites changed")
    for load in MCS_PROFILE_LOADS:
        require(image.u32(load + 4) == 0xE1D000B0, f"MCS profile access at 0x{load:x} is no longer a direct LDRH read")

    # The field labeled DlMcs is a raw halfword. One producer copies message
    # offset +0x20 into its storage; the formatter reads and then clears it.
    require(image.u32(0x100472D4) == 0x100466C8, "DlMcs label pointer changed")
    require(image.read(0x100466C8, 6) == b"DlMcs\0", "DlMcs label changed")
    require(image.u32(0x100472D8) == 0x00303F92, "DlMcs storage pointer changed")
    expect_words(image, 0x1004F620, (0xE1D402B0, 0xE59F11C4, 0xE18100B5), "DlMcs producer copy")
    expect_words(image, 0x10046EDC, (0xE59F03F4, 0xE19000B5), "DlMcs formatter read")
    expect_words(image, 0x10046EF4, (0xE3A00000, 0xE59F13D8, 0xE18100B5), "DlMcs formatter clear")

    return {
        "profile_index_va": MCS_PROFILE_INDEX,
        "initialized_profile": profile_index,
        "direct_profile_writers_found": False,
        "records_va": MCS_RECORDS,
        "record_format": ["mcs_or_clamped_index", "modulation_class", "tbs_column"],
        "modulation_class_accessor": MCS_MODULATION_FUNCTION,
        "modulation_class_callers": list(MCS_MODULATION_CALLERS),
        "modulation_class_runs": {
            "profile_0": {"0": [0, 11], "1": [12, 18], "2": [19, 30]},
            "profile_1": {"0": [0, 11], "1": [12, 30]},
        },
        "modulation_class_interpretation": (
            "three ordered classes strongly indicate modulation order; "
            "0/1/2 -> QPSK/16-QAM/64-QAM remains a high-confidence hypothesis"
        ),
        "mcs_22_records": {
            "profile_0": list(profiles[0][22]),
            "profile_1": list(profiles[1][22]),
        },
        "observed_profile_0_modulation_class": profiles[0][22][1],
        "observed_profile_0_column": profiles[0][22][2],
        "telemetry_is_direct_table_column": False,
    }


def verify(cp_path: Path) -> dict[str, Any]:
    image = RawArmImage(cp_path)
    require(sha256(image.data) == CP_SHA256, f"unexpected cp_RTOS SHA-256: {sha256(image.data)}")
    selector = verify_selector(image)
    bandwidth = verify_bandwidth_row(image)
    ram = decompress_scatter(image)
    mcs = verify_mcs_translation(image, ram)

    row = bandwidth["observed_row"]
    column = mcs["observed_profile_0_column"]
    candidates: dict[str, Any] = {}
    for selector_value in (1, 2):
        map_info = selector["maps"][str(selector_value)]
        bits = map_info["rows"][row][column]
        candidates[str(selector_value)] = {
            "prbs": map_info["prbs"][row],
            "bits": bits,
            "bytes": bits // 8,
        }

    return {
        "cp_sha256": CP_SHA256,
        "selector": selector,
        "bandwidth": bandwidth,
        "mcs": mcs,
        "observed": {
            "dl_bw": 5,
            "dl_mcs": 22,
            "modulation_class": mcs["observed_profile_0_modulation_class"],
            "row": row,
            "column": column,
            "candidates_by_unresolved_selector": candidates,
            "single_tbs_statically_determined": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cp", type=Path, default=DEFAULT_CP, help="path to cp_RTOS.bin")
    parser.add_argument("--json", action="store_true", help="emit complete machine-readable evidence")
    args = parser.parse_args()

    result = verify(args.cp)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        observed = result["observed"]
        candidates = observed["candidates_by_unresolved_selector"]
        print(f"verified {args.cp} ({CP_SHA256})")
        print("TBS map callers: 0x10035e18 and 0x10059f84")
        print("selector: low byte of 0xfffc1064; accepted values 1/2; active value unresolved offline")
        print("DlBw 5 -> internal enum 1 -> TBS row 2")
        print("initialized MCS profile 0: MCS 22 record (22, 2, 20) -> modulation class 2, TBS column 20")
        print("modulation classes 0/1/2 strongly indicate QPSK/16-QAM/64-QAM; exact mapping remains unproven")
        print("DlMcs telemetry is a raw halfword, not a direct 29-column index")
        print(
            "selector 1: row 2 / N_PRB 100 / column 20 -> "
            f"{candidates['1']['bits']} bits ({candidates['1']['bytes']} bytes)"
        )
        print(
            "selector 2: row 2 / N_PRB 90 / column 20 -> "
            f"{candidates['2']['bits']} bits ({candidates['2']['bytes']} bytes)"
        )
        print("result: no single TBS until selector 0xfffc1064 is established")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
