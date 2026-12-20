#!/usr/bin/env python3
"""Verify the static AP-to-CP SDR-debug trace without executing firmware.

This verifier reads two files, checks their hashes, and validates fixed control-
flow and data-layout evidence. It does not contact a device or construct an
operational write request.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

AP_SHA256 = "fc1d833ba6c8e8935b3f5778085b43a0889dc0bcacabadb431e200967480ceb0"
CP_SHA256 = "500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97"
DEFAULT_AP = Path("work/vista-live/system/bin/dji_hdvt_uav")
DEFAULT_CP = Path("work/fw/cp_RTOS.bin")
CP_BASE = 0x10020000


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class Elf32Image:
    """Minimal little-endian ELF32 PT_LOAD reader."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        require(self.data[:4] == b"\x7fELF", f"{path}: not ELF")
        require(self.data[4:6] == b"\x01\x01", f"{path}: not little-endian ELF32")
        phoff = struct.unpack_from("<I", self.data, 0x1C)[0]
        phentsize = struct.unpack_from("<H", self.data, 0x2A)[0]
        phnum = struct.unpack_from("<H", self.data, 0x2C)[0]
        self.loads: list[tuple[int, int, int]] = []
        for index in range(phnum):
            offset = phoff + index * phentsize
            fields = struct.unpack_from("<IIIIIIII", self.data, offset)
            p_type, p_offset, p_vaddr, _p_paddr, p_filesz = fields[:5]
            if p_type == 1:
                self.loads.append((p_vaddr, p_vaddr + p_filesz, p_offset))

    def read(self, va: int, size: int) -> bytes:
        for start, end, file_offset in self.loads:
            if start <= va and va + size <= end:
                offset = file_offset + va - start
                return self.data[offset : offset + size]
        raise AssertionError(f"{self.path}: VA 0x{va:x} size {size} is not file-backed")

    def u32(self, va: int) -> int:
        return struct.unpack("<I", self.read(va, 4))[0]


class RawArmImage:
    def __init__(self, path: Path, base: int) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.base = base

    def read(self, va: int, size: int) -> bytes:
        offset = va - self.base
        require(offset >= 0 and offset + size <= len(self.data), f"CP VA out of range: 0x{va:x}")
        return self.data[offset : offset + size]

    def u32(self, va: int) -> int:
        return struct.unpack("<I", self.read(va, 4))[0]

    def branch_target(self, va: int) -> int:
        word = self.u32(va)
        require(((word >> 25) & 0x7) == 0x5, f"0x{va:x} is not an A32 immediate branch")
        require((word >> 28) != 0xF, f"0x{va:x} uses an unsupported unconditional encoding")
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


def expect_bytes(image: Elf32Image | RawArmImage, va: int, expected_hex: str, label: str) -> None:
    expected = bytes.fromhex(expected_hex)
    actual = image.read(va, len(expected))
    require(actual == expected, f"{label} changed at 0x{va:x}: {actual.hex()} != {expected.hex()}")


def verify_ap(ap: Elf32Image) -> dict[str, Any]:
    require(sha256(ap.data) == AP_SHA256, f"unexpected AP SHA-256: {sha256(ap.data)}")

    # DUSS group 9 has 12-byte records. Commands 0x26 and 0x27 point to
    # context-binding wrappers for the named read/write implementations.
    read_record = struct.unpack("<III", ap.read(0x2BBA0, 12))
    write_record = struct.unpack("<III", ap.read(0x2BBAC, 12))
    require(read_record == (0xA3F5, 0, 0), f"unexpected read record: {read_record!r}")
    require(write_record == (0xA3E9, 0, 0), f"unexpected write record: {write_record!r}")
    expect_bytes(ap, 0xA40A, "0af097fb", "read wrapper call")
    expect_bytes(ap, 0xA3F0, "0af04ebc", "write wrapper tail branch")

    # Read input is processor:u8, type:u8, address:u32. The handler rewrites it
    # to address:u32, processor:u8, type:u8 and sends class 3, command 6.
    expect_bytes(ap, 0x14B46, "91f810a0", "read processor_source load")
    expect_bytes(ap, 0x14B52, "91f81190", "read data_type load")
    expect_bytes(ap, 0x14B56, "d1f812b0", "read address load")
    expect_bytes(ap, 0x14BA0, "a3890321c4f810b0062284f814a084f81590", "read reorder and tuple")

    # Write input adds value:u32 and is rewritten to
    # address:u32, value:u32, processor:u8, type:u8 for class 3, command 7.
    expect_bytes(ap, 0x14C9A, "91f81090", "write processor_source load")
    expect_bytes(ap, 0x14CAE, "91f81180d1f812b0", "write type/address loads")
    expect_bytes(ap, 0x14CFA, "04990722baf80c30caf8141003218de82800caf810b00af110038af818908af81980", "write reorder and tuple")

    # CP frame byte 5 receives class << 6; byte 6 receives the command.
    expect_bytes(ap, 0x12AC6, "571cc7f3012040ea811127716171", "CP frame class encoding")

    # Incoming CP command 6: copy exactly four bytes from payload offset +1,
    # then signal event bit 1. There is no CP status byte in this AP case.
    expect_bytes(ap, 0xF2C0, "b8f1060f7ad0", "CP response command-6 compare")
    expect_bytes(ap, 0xF3BC, "dff8a82704f5175ad9f80130b958daf814000b6001210be0", "CP response value copy")
    expect_bytes(ap, 0x14BF0, "032105980122", "read wait for event bit 1")
    expect_bytes(ap, 0x14C2E, "174a404621460423", "four-byte DUSS success response")
    expect_bytes(ap, 0x14C40, "0023404600932146e722", "DUSS e7 error response")

    # Write success is acknowledged immediately after the AP write succeeds.
    expect_bytes(ap, 0x14D62, "38465146", "write immediate DUSS OK arguments")

    return {
        "sha256": AP_SHA256,
        "duss_group": 0x09,
        "duss_read_command": 0x26,
        "duss_write_command": 0x27,
        "cp_class": 3,
        "cp_read_command": 6,
        "cp_write_command": 7,
        "read_response_bytes": 4,
        "read_error": 0xE7,
    }


def verify_cp(cp: RawArmImage) -> dict[str, Any]:
    require(sha256(cp.data) == CP_SHA256, f"unexpected CP SHA-256: {sha256(cp.data)}")

    # Frame parser: magic, 10-bit size, command+payload copy, and class bits.
    expect_bytes(cp, 0x1002AA0C, "0c608de2000096e5cc129fe5010050e1", "CP magic check")
    expect_bytes(cp, 0x1002AA44, "0450d6e50500d6e5030000e2005485e1", "CP 10-bit size decode")
    expect_bytes(cp, 0x1002AAE4, "050002e3000084e5100084e5", "CP internal type 0x2005")
    expect_bytes(cp, 0x1002AAF8, "0130a0e30520a0e1401084e21a00a0e33d2c02eb", "CP command/payload copy")
    expect_bytes(cp, 0x1002AB30, "0500d6e52003a0e12300c4e5", "CP class extraction")

    # Outer local-command dispatch reads message+0x10. Its arithmetic selects
    # outer message ID 0x1ae9 + 0x1103 = 0x2bec, then reaches 0x10051ddc.
    expect_bytes(cp, 0x10055CD0, "f8009de51e2500e3101090e5020041e0020051e19f0b000a", "outer message-ID load")
    expect_bytes(cp, 0x10055E04, "e92a01e3021040e0020050e1e900000a100000cae42900e3021040e0020050e16606000a050000ca100050e32e0f000ae31900e3010050e0460f001ab80500ea010051e32d0f000a030101e3000051e0400f001ad20000ea", "outer message-ID 0x2bec selection")
    require(cp.branch_target(0x10055E58) == 0x100561A8, "outer dispatch target changed")
    require(cp.branch_target(0x100561B4) == 0x10051DDC, "local command call changed")

    # Command switch subtracts 6. Entry 0 (command 6) is a no-op and exits;
    # entry 1 (command 7) reaches the DATA_WRITE_REQ implementation.
    expect_bytes(cp, 0x10051E6C, "6c009de50000d0e5060040e23d0050e300f18f30", "command 6..0x43 switch")
    require(cp.branch_target(0x10051E84) == 0x10051FBC, "command 6 target changed")
    require(cp.branch_target(0x10051E88) == 0x10051FC4, "command 7 target changed")
    expect_bytes(cp, 0x10051FBC, "00f020e3d60c00ea", "command 6 no-op")
    require(cp.branch_target(0x10051FC0) == 0x10055320, "command 6 exit changed")
    expect_bytes(cp, 0x10051FC4, "00f020e36c009de5", "command 7 entry")

    # Class bits saved from message+0x23 become stack+0x68. Class 3 does not
    # take the generic class-1 status response path.
    expect_bytes(cp, 0x10051E60, "74009de52300d0e568008de5", "saved CP class")
    expect_bytes(cp, 0x10055324, "68009de5010050e30400001a", "generic response class check")

    # Command 7 splits processor_source==0 (local CP ARM) from every nonzero
    # value (forwarded core selector), with no enum/range validation here.
    expect_bytes(cp, 0x10052074, "6c009de50900d0e5000050e32502001a", "processor_source split")
    require(cp.branch_target(0x10052080) == 0x1005291C, "nonlocal forwarding target changed")
    require(cp.branch_target(0x10052924) == 0x1004210C, "write forwarding call changed")

    # Local fallback calls the raw width helper. The helper implements
    # type 0=u32, 1=u16, 2=u8 and otherwise performs no write. It contains no
    # software range or alignment comparison before STR/STRH/STRB.
    require(cp.branch_target(0x10052914) == 0x10039278, "raw write helper call changed")
    expect_bytes(cp, 0x10039278, "000051e30100001a002080e5060000ea010051e30100001ab020c0e1020000ea020051e30000001a0020c0e51eff2fe1", "raw width write helper")
    expect_bytes(cp, 0x1003923C, "0020a0e1000051e30100001a000092e51eff2fe1010051e30100001ab000d2e1faffffea020051e30100001a0000d2e5f6ffffea0000a0e3f4ffffea", "raw width read helper")

    # A retained read-forwarding helper packages address/core/type as message
    # 25, but this exact image has no direct branch or pointer reference to it.
    expect_bytes(cp, 0x10042048, "f8402de90070a0e10160a0e10040a0e30050a0e31920a0e32010a0e30100a0e3", "retained read forwarding helper")
    require(cp.direct_branch_refs(0x10042048) == [], "read forwarding helper gained a direct branch caller")
    require(cp.pointer_refs(0x10042048) == [], "read forwarding helper gained a pointer reference")
    require(cp.direct_branch_refs(0x1003923C) == [], "raw read helper gained a direct branch caller")
    require(cp.pointer_refs(0x1003923C) == [], "raw read helper gained a pointer reference")

    # Correction: 0x10024d50 is inline diagnostic text in another dispatcher
    # case. That case later calls 0x100421b4, not the SDR-debug command-6 case.
    text = cp.read(0x10024D50, 32).split(b"\0", 1)[0]
    require(text == b"DIAG recv DUMP_MEM_REQ %x, %d", f"unexpected 0x10024d50 text: {text!r}")
    require(cp.branch_target(0x10024D8C) == 0x100421B4, "distinct DUMP_MEM call changed")

    return {
        "sha256": CP_SHA256,
        "load_base": CP_BASE,
        "parser": 0x1002A98C,
        "local_command_handler": 0x10051DDC,
        "command_6_target": 0x10051FBC,
        "command_6_behavior": "no-op; no class-3 response",
        "command_7_target": 0x10051FC4,
        "processor_source_0": "local CP ARM",
        "processor_source_nonzero": "forwarded unchecked core selector",
        "data_types": {"0": "u32", "1": "u16", "2": "u8", "other": "unsupported"},
        "software_range_check": False,
        "software_alignment_check": False,
        "va_0x10024d50": text.decode("ascii"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ap", type=Path, default=DEFAULT_AP)
    parser.add_argument("--cp", type=Path, default=DEFAULT_CP)
    parser.add_argument("--json", action="store_true", help="emit machine-readable results")
    args = parser.parse_args()

    ap = Elf32Image(args.ap)
    cp = RawArmImage(args.cp, CP_BASE)
    result = {"ap": verify_ap(ap), "cp": verify_cp(cp)}

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"verified AP {args.ap} ({AP_SHA256})")
        print(f"verified CP {args.cp} ({CP_SHA256})")
        print("route: DUSS 09:26/27 -> CP class 3 command 6/7")
        print("CP command 6: no-op, no response; AP timeout maps to DUSS e7")
        print("processor_source: 0=local CP ARM; nonzero=unchecked forwarded core selector")
        print("data_type: 0=u32, 1=u16, 2=u8; other=unsupported")
        print("raw helpers: no software address-range or alignment checks")
        print("0x10024d50: inline text for a distinct DUMP_MEM request")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
