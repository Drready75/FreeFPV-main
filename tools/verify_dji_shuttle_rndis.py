#!/usr/bin/env python3
"""Verify dji_shuttle's offline RNDIS liveview path without executing firmware."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs
from capstone.arm import ARM_OP_IMM
from elftools.elf.elffile import ELFFile

AP_SHA256 = "d0a59315540d922bb7921a4f49abd1269fe0ef1f7fc38c4c53389f9dc501021d"
CP_SHA256 = "500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97"
DEFAULT_AP = Path("work/vista-live/system/bin/dji_shuttle")
DEFAULT_CP = Path("work/fw/cp_RTOS.bin")
CP_BASE = 0x10020000

USB_FUNCTIONS = {
    "consumer_prepare": (0x10114, 0x10188),
    "check_connection": (0x10188, 0x10310),
    "detect_host": (0x10310, 0x103C4),
    "host_detect_task": (0x103C4, 0x10760),
    "annex_b_sps_predicate": (0x10760, 0x10794),
    "consume_packet": (0x10794, 0x10ACC),
    "vt_init": (0x10ACC, 0x10D2C),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ElfImage:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.handle = path.open("rb")
        self.elf = ELFFile(self.handle)

    def close(self) -> None:
        self.handle.close()

    def read(self, va: int, size: int) -> bytes:
        for segment in self.elf.iter_segments():
            if segment["p_type"] != "PT_LOAD":
                continue
            start = int(segment["p_vaddr"])
            end = start + int(segment["p_filesz"])
            if start <= va and va + size <= end:
                offset = int(segment["p_offset"]) + va - start
                return self.data[offset : offset + size]
        raise AssertionError(f"{self.path}: VA 0x{va:x} is not file-backed")

    def unwind_starts(self) -> list[int]:
        section = self.elf.get_section_by_name(".ARM.exidx")
        require(section is not None, "missing .ARM.exidx")
        starts: list[int] = []
        for offset in range(0, int(section["sh_size"]), 8):
            place = int(section["sh_addr"]) + offset
            word = struct.unpack("<I", self.read(place, 4))[0]
            delta = word & 0x7FFFFFFF
            if delta & 0x40000000:
                delta -= 0x80000000
            starts.append((place + delta) & 0xFFFFFFFF)
        return sorted(set(starts))


class RawImage:
    def __init__(self, path: Path, base: int) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.base = base

    def read(self, va: int, size: int) -> bytes:
        offset = va - self.base
        require(0 <= offset <= len(self.data) - size, f"CP VA out of range: 0x{va:x}")
        return self.data[offset : offset + size]


def expect(image: ElfImage | RawImage, va: int, expected_hex: str, label: str) -> None:
    expected = bytes.fromhex(expected_hex)
    actual = image.read(va, len(expected))
    require(actual == expected, f"{label} changed at 0x{va:x}: {actual.hex()} != {expected.hex()}")


def direct_calls(image: ElfImage | RawImage, start: int, end: int, mode: int) -> list[tuple[int, int]]:
    md = Cs(CS_ARCH_ARM, mode | CS_MODE_LITTLE_ENDIAN)
    md.detail = True
    calls: list[tuple[int, int]] = []
    for instruction in md.disasm(image.read(start, end - start), start):
        if instruction.mnemonic not in {"bl", "blx"} or not instruction.operands:
            continue
        operand = instruction.operands[-1]
        if operand.type == ARM_OP_IMM:
            calls.append((instruction.address, int(operand.imm)))
    return calls


def verify_ap(ap: ElfImage) -> dict[str, Any]:
    require(sha256(ap.data) == AP_SHA256, f"unexpected AP SHA-256: {sha256(ap.data)}")
    starts = ap.unwind_starts()
    for name, (start, end) in USB_FUNCTIONS.items():
        require(start in starts and end in starts, f"{name}: unwind bounds changed")

    required_strings = (
        b"hardware/dji/service/shuttle/rm_liveview_usb_gadget_vt.c",
        b"/sys/class/android_usb/android0/state",
        b"CONFIGURED",
        b"192.168.42.105",
        b"/dev/dmi_liveview_store",
        b"usb_vt: transfer liveview with rndis, payload_size %d, send_len %d",
        b"%s() line %d: Have option: b_robomaster = %d",
    )
    for value in required_strings:
        require(value in ap.data, f"missing AP string {value!r}")

    # Main gates this subsystem on b_robomaster, then initializes it directly.
    expect(ap, 0x3398, "002e00f0dc80", "b_robomaster branch")
    expect(ap, 0x34BC, "0df5b16051462a460df002fb", "unconditional vt_init call in enabled branch")

    # check_connection opens the Android USB state file and compares ten bytes
    # against CONFIGURED. detect_host writes true when both pointers are valid.
    expect(ap, 0x1018E, "514c00215148", "USB state open setup")
    expect(ap, 0x1023C, "2d4928460a227944f2f7bceb", "CONFIGURED strncmp")
    expect(ap, 0x1038E, "01200870", "compiled pigeon_host true")

    # Consumer preparation resets lv_igr_cnt to 100. The predicate is exact
    # four-byte Annex-B plus H.264 NAL header 0x67 (SPS).
    expect(ap, 0x1015E, "6421c1620020", "ignore/SPS window reset")
    expect(ap, 0x10760, "037873b9427882b9837863b9c17801290bd1", "Annex-B SPS prefix predicate")
    expect(ap, 0x10772, "90f804c0acf16702534243eb0200", "SPS byte 0x67 predicate")

    # socket(AF_INET=2, SOCK_DGRAM=2, protocol=0).
    expect(ap, 0x10BAE, "0220e162014622623246267363612776e461a662f1f710ef", "UDP socket arguments and call")
    require((0x10BC2, 0x29E4) in direct_calls(ap, 0x10ACC, 0x10D2C, CS_MODE_THUMB), "socket call changed")

    # sockaddr_in: AF_INET, htons(8080)==0x901f in the register value, and
    # inet_aton("192.168.42.105"). sendto receives fd, payload pointer at +0xc,
    # payload length at +0x10, flags 0, sockaddr, and length 16.
    expect(ap, 0x1095E, "514806a9adf814907844f2f730e8", "destination address construction")
    expect(ap, 0x10972, "49f21f0c", "destination port 8080")
    expect(ap, 0x1096C, "8de80005306849f21f0ce96800232a694ff0c208adf816c0f2f728e8", "sendto framing and call")
    require((0x10984, 0x29D8) in direct_calls(ap, 0x10794, 0x10ACC, CS_MODE_THUMB), "sendto call changed")

    # Source: bridge packet claim, mmap, payload offset/length extraction, and
    # release. Consumer attach/detach are local queue IDs 0/1. The source data
    # task sends CP commands 106/107, distinct from dump commands 104/105.
    require(struct.unpack("<I", ap.read(0x4DF4, 4))[0] == 0x800C4207, "claim ioctl changed")
    require(struct.unpack("<I", ap.read(0x4DFC, 4))[0] == 0x400C4208, "release ioctl changed")
    expect(ap, 0x4D52, "c7f80890c446c7f800b07e60d9f80c40bce803004c44fc60", "mapped packet payload extraction")
    expect(ap, 0x54D6, "802305905120", "attach message ID 0")
    expect(ap, 0x55A4, "2793802305905120", "detach message ID 1")
    expect(ap, 0x5044, "a8686a230c93414619f064fd", "source start command 106")
    expect(ap, 0x4420, "1af096faa8686b23069341461af074fb", "source stop command 107")

    # No CP provenance labels are present in the AP executable.
    for value in (b"p1_app_uav_wl_storage.c", b"p1_srv_lv_strmOut.c"):
        require(value not in ap.data, f"CP-only source path leaked into AP evidence: {value!r}")

    return {
        "sha256": AP_SHA256,
        "functions": {name: [start, end] for name, (start, end) in USB_FUNCTIONS.items()},
        "socket": {"family": "AF_INET", "type": "SOCK_DGRAM", "protocol": 0},
        "destination": {"ip": "192.168.42.105", "port": 8080},
        "source_device": "/dev/dmi_liveview_store",
        "source_commands": {"start": 106, "stop": 107},
        "local_consumer_messages": {"attach": 0, "detach": 1},
        "startup_gate": "b_robomaster and USB state CONFIGURED",
        "send_framing": "one UDP datagram per source payload; no AP-added framing",
    }


def verify_cp(cp: RawImage) -> dict[str, Any]:
    require(sha256(cp.data) == CP_SHA256, f"unexpected CP SHA-256: {sha256(cp.data)}")
    uav_path = b"../PigeonPs/duml/app/p1_app_uav_wl_storage.c"
    gnd_path = b"../PigeonPs/duml/app/p1_app_gnd_wl_storage_demo.c"
    stream_path = b"../PigeonPs/duml/service/strmOut/p1_srv_lv_strmOut.c"
    for value in (uav_path, gnd_path, stream_path):
        require(value in cp.data, f"missing CP source path {value!r}")

    # Command wrappers: task ID 203 (0xcb), then role-specific signals.
    expect(cp, 0x101231C8, "0000a0e304008de5cb00a0e3", "command 106 task lookup")
    expect(cp, 0x101231F8, "8e2105e3", "command 106 signal 0x518e")
    expect(cp, 0x10123288, "8f2105e3", "command 107 signal 0x518f")
    expect(cp, 0x1012E4AC, "cb00a0e3", "command 104 task 203 lookup")
    expect(cp, 0x1012E4D4, "8c2105e3", "command 104 signal 0x518c")
    expect(cp, 0x1012E564, "8d2105e3", "command 105 signal 0x518d")

    # Both GND command-106 variants create the same VFSB + lv_strmOut service
    # used by the UAV command-104 branch. No encoder creation call appears in
    # either start block.
    calls_gnd_a = direct_calls(cp, 0x10125B9C, 0x10125D14, CS_MODE_ARM)
    calls_gnd_b = direct_calls(cp, 0x10127B88, 0x10127D28, CS_MODE_ARM)
    for calls in (calls_gnd_a, calls_gnd_b):
        targets = {target for _, target in calls}
        require(0x101546E8 in targets, "GND start lost VFSB creation")
        require(0x1014CB18 in targets, "GND start lost p1_srv_lv_strmOut creation")
        require(0x1014D094 in targets, "GND start lost p1_srv_lv_strmOut start")

    # p1_srv_lv_strmOut allocates and submits DMI channel 43 (0x2b).
    expect(cp, 0x1014CCBC, "2b80a0e3", "channel 43 constant")
    expect(cp, 0x1014CCC4, "0610a0e10800a0e116a2fdeb", "channel 43 packet allocation")
    expect(cp, 0x1014CD0C, "0620a0e10510a0e10800a0e161a2fdeb", "channel 43 submit")

    return {
        "sha256": CP_SHA256,
        "load_base": CP_BASE,
        "task": 203,
        "uav_dump_commands": {"start": 104, "stop": 105, "signals": [0x518C, 0x518D]},
        "gnd_rndis_source_commands": {"start": 106, "stop": 107, "signals": [0x518E, 0x518F]},
        "dmi_channel": 43,
        "codec_path": "existing encoded stream -> VFSB -> p1_srv_lv_strmOut (no encoder creation in start branch)",
        "source_paths": [gnd_path.decode(), uav_path.decode(), stream_path.decode()],
    }


def verify(ap_path: Path, cp_path: Path) -> dict[str, Any]:
    ap = ElfImage(ap_path)
    try:
        return {"ap": verify_ap(ap), "cp": verify_cp(RawImage(cp_path, CP_BASE))}
    finally:
        ap.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ap", type=Path, default=DEFAULT_AP)
    parser.add_argument("--cp", type=Path, default=DEFAULT_CP)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = verify(args.ap, args.cp)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"verified AP {args.ap} sha256={result['ap']['sha256']}")
        print(f"verified CP {args.cp} sha256={result['cp']['sha256']}")
        print("UDP 192.168.42.105:8080; commands 106/107; CP task 203; DMI channel 43")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
