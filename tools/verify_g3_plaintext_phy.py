#!/usr/bin/env python3
"""Verify static receive-PHY anchors in extracted G3 L1C/DSP plaintext.

This verifier reads ignored local plaintext but emits only structural metadata,
addresses, message IDs, and selector tables. It never publishes firmware bytes.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct
import sys

from capstone import CS_ARCH_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.ceva_record_container import (  # noqa: E402
    logical_segments,
    parse_records,
    read_logical_payload,
)

DEFAULT_DIR = ROOT / "work/g3-sparrow2-plaintext-20261210T200248Z"
EXPECTED_HASHES = {
    "l1c_BLLK.bin": "2d3026e0a155d77c2f21f885cb73b010c5bd620f3280d38bcae26a58d9d2edc7",
    "l1c_L1C2.bin": "d2430b1f330adc756efaad908660cfe3eda8893c98df3698fa37a5425a82d33e",
    "dsp_BLLK.bin": "7d2e69901d2ea85a7e6bfcfff617315cd75fb29d950b46d2159a30ed77adef61",
}
TASK_RECORDS = {
    0x47C5C: (0x25, "cch0_int", 0x00006E31),
    0x47C78: (0x26, "cch1_int", 0x00006E69),
    0x47C94: (0x28, "sch0_int", 0x00016CF1),
    0x47CB0: (0x33, "rxdfe_int", 0x00036B89),
    0x47DC8: (0x09, "l1c_urgent", 0x00043DD9),
    0x47DE4: (0x0A, "l1c_period", 0x00043A35),
    0x47E00: (0x0B, "l1c_para_calc", 0x000439E5),
    0x47E1C: (0x0C, "l1c_measure", 0x0004382D),
    0x47E38: (0x0D, "l1c_background", 0x7304311B),
    0x47E54: (0x22, "cp_2_l1c", 0x00043605),
    0x47E70: (0x23, "dsp_2_l1c", 0x00043719),
}
URGENT_DISPATCH = {
    0xC002: 0x43E1C,
    0xC003: 0x43E32,
    0xC004: 0x43EF4,
    0xC005: 0x43EF4,
    0xC006: 0x43EF4,
    0xC007: 0x43E4C,
    0xC008: 0x43E4C,
    0xC009: 0x43EF4,
    0xC00A: 0x44000,
    0xC00B: 0x43EF4,
    0xC00C: 0x43EF4,
    0xC00D: 0x43EF4,
    0xC00E: 0x43FFE,
    0xC00F: 0x43FFC,
    0xC010: 0x43EF4,
    0xC011: 0x43E4C,
    0xC012: 0x43FFA,
    0xC013: 0x43FF8,
    0xC014: 0x43FF6,
    0xC015: 0x43FF4,
    0xC016: 0x43FF2,
    0xC017: 0x43FF0,
}
C009_ALLOCATED_BYTES = 0xB7
C009_RECORD_OFFSET = 0x13
C009_RECORD_BYTES = 0x29
C009_MAX_RECORDS = (C009_ALLOCATED_BYTES - C009_RECORD_OFFSET) // C009_RECORD_BYTES
C009_CONSUMED_OFFSET = 0x08
C009_CONSUMED_BYTES = 0x0E
L1C_TO_CP_CALL_SITES = (
    0x1D36A, 0x1E796, 0x204E2, 0x2099A, 0x288E6, 0x2C734,
    0x2C79C, 0x2FBB8, 0x2FF82, 0x307BA, 0x3107A, 0x32ECE,
    0x33780, 0x33800, 0x357FE, 0x373AE, 0x37458, 0x379EA,
    0x37C26, 0x37D46, 0x3A834, 0x3DBC2, 0x40C3E,
)
QUEUE_POINTERS = {
    0x43710: 0x2000505C,  # CP -> L1C
    0x44530: 0x20005060,  # L1C -> CP
    0x43828: 0x20005064,  # DSP -> L1C
    0x44550: 0x20005068,  # L1C -> DSP
}
DSP_ANCHORS = {
    0x405C: b"wrong ifft size",
    0x425C: b"pdsch sync type error",
    0x49C8: b"u16_index4pi IN RS_Gen ERROR!!!",
    0x49E8: b"ERROR u8_bandwidth in AlgoPuxchRsCheck",
    0x4A10: b"ERROR u8_bw_ind in AlgoSyncRsCheck",
    0x4A34: b"ERROR u8_bandwidth in AlgoSrsRsCheck",
    0x4B6C: b"Receive MSG_L1_DSP_WIFI_DATA_CALC_REQ:",
}
RS_TARGETS = (
    0x280FE, 0x2806E, 0x280F2, 0x280E6, 0x280DA, 0x280CE, 0x280C2,
    0x280B6, 0x280AA, 0x2809E, 0x28092, 0x28086, 0x2807A, 0x281FE,
    0x2813E, 0x281F2, 0x281E6, 0x281DA, 0x281CE, 0x281C2, 0x281B6,
    0x281AA, 0x2819E, 0x28192, 0x28186, 0x2817A, 0x2816E, 0x28162,
    0x28156, 0x2814A,
)
DSP_REGION_DESCRIPTORS = (
    (0x00003C80, 0x10, 0x7FFF0010, 0, 0x0002C400, 0x0003EC00),
    (0x00004A00, 0x10, 0x7FFF0010, 0, 0x00040000, 0x00060000),
    (0x00008000, 0x10, 0x7FFF0010, 0, 0x00060000, 0x00076000),
    (0x00005800, 0x10, 0x7FFF0010, 0, 0x733F4700, 0x733F4780),
    (0x00000020, 0x10, 0x7FFF0010, 1, 0x733F4780, 0x733F4800),
    (0x00000020, 0x10, 0x7FFF0010, 1, 0x00001000, 0x00002400),
    (0x00000500, 0x2C, 0x7FFF0010, 1, 0x00000000, 0x00001F4C),
)


class VerifyError(ValueError):
    pass


@dataclass(frozen=True)
class TaskDescriptor:
    task_id: int
    name: str
    stack_size: int
    entry: int
    config: int
    priority: int
    trailing: int


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def c_string(data: bytes, offset: int, limit: int = 96) -> str:
    if not 0 <= offset < len(data):
        raise VerifyError(f"string pointer outside L1C: {offset:#x}")
    end = data.find(b"\0", offset, min(len(data), offset + limit))
    if end < 0:
        raise VerifyError(f"unterminated string at {offset:#x}")
    try:
        return data[offset:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise VerifyError(f"non-ASCII string at {offset:#x}") from exc


def parse_task(data: bytes, offset: int) -> TaskDescriptor:
    task_id, name_pointer, stack_size, entry, config, priority, trailing = struct.unpack_from(
        "<7I", data, offset
    )
    return TaskDescriptor(
        task_id,
        c_string(data, name_pointer),
        stack_size,
        entry,
        config,
        priority,
        trailing,
    )


def instruction(data: bytes, address: int) -> tuple[str, str]:
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
    item = next(md.disasm(data[address : address + 4], address, count=1), None)
    if item is None:
        raise VerifyError(f"cannot decode Thumb instruction at {address:#x}")
    return item.mnemonic, item.op_str


def require_instruction(data: bytes, address: int, mnemonic: str, operand: str) -> None:
    got_mnemonic, got_operands = instruction(data, address)
    if got_mnemonic != mnemonic or operand not in got_operands:
        raise VerifyError(
            f"instruction mismatch at {address:#x}: {got_mnemonic} {got_operands}"
        )


def decode_tbb_dispatch(
    data: bytes, table_address: int, first_id: int, count: int
) -> dict[int, int]:
    """Decode byte offsets for a Thumb TBB whose PC base is the table start."""
    table = data[table_address : table_address + count]
    if len(table) != count:
        raise VerifyError(f"truncated TBB table at {table_address:#x}")
    return {
        first_id + index: table_address + 2 * entry
        for index, entry in enumerate(table)
    }


def thumb_call_sites(data: bytes, target: int) -> tuple[int, ...]:
    """Find direct Thumb BL calls, including code separated by literal pools."""
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
    sites = []
    for address in range(0, len(data) - 3, 2):
        item = next(md.disasm(data[address : address + 4], address, count=1), None)
        if item is not None and item.mnemonic == "bl" and item.op_str == f"#{target:#x}":
            sites.append(address)
    return tuple(sites)


def u32_values(data: bytes) -> tuple[int, ...]:
    if len(data) % 4:
        raise VerifyError("u32 table is not aligned in size")
    return struct.unpack(f"<{len(data) // 4}I", data)


def verify(directory: Path) -> dict[str, object]:
    images = {}
    for name, expected in EXPECTED_HASHES.items():
        path = directory / name
        data = path.read_bytes()
        actual = sha256(data)
        if actual != expected:
            raise VerifyError(f"hash mismatch for {path}: {actual}")
        images[name] = data

    l1c = images["l1c_BLLK.bin"]
    if struct.unpack_from("<II", l1c, 0) != (0x2008FA48, 0x00000689):
        raise VerifyError("unexpected L1C vector table")
    tasks = {offset: parse_task(l1c, offset) for offset in TASK_RECORDS}
    for offset, (task_id, name, entry) in TASK_RECORDS.items():
        task = tasks[offset]
        if (task.task_id, task.name, task.entry) != (task_id, name, entry):
            raise VerifyError(f"task descriptor mismatch at {offset:#x}: {task}")
    for offset, pointer in QUEUE_POINTERS.items():
        if struct.unpack_from("<I", l1c, offset)[0] != pointer:
            raise VerifyError(f"queue pointer mismatch at {offset:#x}")

    urgent_dispatch = decode_tbb_dispatch(l1c, 0x43E06, 0xC002, 22)
    if urgent_dispatch != URGENT_DISPATCH:
        raise VerifyError("l1c_urgent C002..C017 dispatch table changed")

    # SCH C00E reaches 0x35924, which emits a fixed-size C009 to task 10.
    require_instruction(l1c, 0x4405A, "ldrb", "[r0, #8]")
    require_instruction(l1c, 0x4407A, "bl", "#0x35924")
    require_instruction(l1c, 0x35A32, "movs", "#0xb7")
    require_instruction(l1c, 0x35A34, "movw", "#0xc009")
    require_instruction(l1c, 0x35A9C, "movs", "#0xa")
    require_instruction(l1c, 0x35AA0, "bl", "#0x190c")
    require_instruction(l1c, 0x35DF8, "movs", "#0xb7")
    require_instruction(l1c, 0x35DFA, "movw", "#0xc009")
    require_instruction(l1c, 0x35E3A, "movs", "#0x29")
    require_instruction(l1c, 0x35E3C, "adds", "#0x13")
    require_instruction(l1c, 0x35E70, "movs", "#0xa")
    require_instruction(l1c, 0x35E74, "bl", "#0x190c")
    if C009_MAX_RECORDS != 4:
        raise VerifyError("C009 allocation no longer fits four fixed records")

    # l1c_period preserves only message +8..+21 before releasing C009.
    for address, offset in (
        (0x43A74, "[r0, #8]"),
        (0x43A7A, "[r6, #0xa]"),
        (0x43A80, "[r6, #0xc]"),
        (0x43A86, "[r6, #0xe]"),
        (0x43A8C, "[r6, #0x14]"),
    ):
        require_instruction(l1c, address, "ldrh", offset)
    require_instruction(l1c, 0x43AA8, "bl", "#0x37864")
    require_instruction(l1c, 0x37874, "movs", "#0xe")
    require_instruction(l1c, 0x3789A, "movs", "#0xe")
    require_instruction(l1c, 0x43AB2, "bl", "#0xe8c")

    # Queue 20 has 23 direct senders. SCH-side 0x905 uses fixed 16-byte
    # records whose word 0 addresses the raw RX ring in explicit 8-byte units.
    l1c_to_cp_call_sites = thumb_call_sites(l1c, 0x44514)
    if l1c_to_cp_call_sites != L1C_TO_CP_CALL_SITES:
        raise VerifyError("L1C-to-CP queue-20 sender set changed")
    if struct.unpack_from("<I", l1c, 0x35D48)[0] != 0x2007E320:
        raise VerifyError("SCH descriptor scratch base changed")
    if struct.unpack_from("<I", l1c, 0x35D50)[0] != 0x73100000:
        raise VerifyError("SCH RX-ring base changed")
    require_instruction(l1c, 0x35B10, "add.w", "lsl #3")
    require_instruction(l1c, 0x35C1C, "add.w", "lsl #3")
    require_instruction(l1c, 0x35C22, "str", "[r0]")
    require_instruction(l1c, 0x372FA, "movw", "#0x905")
    require_instruction(l1c, 0x37382, "movs", "#0x10")
    require_instruction(l1c, 0x373AE, "bl", "#0x44514")
    require_instruction(l1c, 0x373D0, "movw", "#0x905")
    require_instruction(l1c, 0x37432, "movs", "#0x10")
    require_instruction(l1c, 0x37458, "bl", "#0x44514")

    # Interrupt-to-internal-message notifications.
    require_instruction(l1c, 0x6E4A, "movw", "#0xc007")
    require_instruction(l1c, 0x6E82, "movw", "#0xc008")
    require_instruction(l1c, 0x36F7A, "movw", "#0xc012")
    require_instruction(l1c, 0x2EFA2, "movw", "#0xc493")
    require_instruction(l1c, 0x2EEE8, "mov.w", "#0x448")
    require_instruction(l1c, 0x448DA, "movw", "#0xc453")
    require_instruction(l1c, 0x251E4, "movw", "#0x7861")
    require_instruction(l1c, 0x3C9F4, "cmp.w", "#0x1e000")
    require_instruction(l1c, 0x3CA08, "cmp.w", "#0x400")
    require_instruction(l1c, 0x4487E, "movw", "#0xd007")
    if struct.unpack_from("<I", l1c, 0x2520C)[0] != 0x73100000:
        raise VerifyError("C453 shared-buffer base changed")
    c453_template_lengths = tuple(l1c[0x4866B : 0x4866F])
    if c453_template_lengths != (0, 47, 0, 57):
        raise VerifyError("C453 static template lengths changed")
    if struct.unpack_from("<I", l1c, 0x2EF5C)[0] != 0x731BDBF8:
        raise VerifyError("C493 vector buffer base changed")
    if struct.unpack_from("<I", l1c, 0x20704)[0] != 0x20076DD4:
        raise VerifyError("C493 per-link state base changed")

    dsp = images["dsp_BLLK.bin"]
    records = parse_records(dsp)
    segments = logical_segments(dsp, records)
    type1_bytes = sum(len(segment.data) for segment in segments if segment.record_type == 1)
    type2_bytes = sum(len(segment.data) for segment in segments if segment.record_type == 2)
    if len(records) != 66 or type1_bytes != 179872 or type2_bytes != 73056:
        raise VerifyError("unexpected DSP record-container layout")
    for address, expected in DSP_ANCHORS.items():
        got = read_logical_payload(dsp, records, 2, address, len(expected))
        if got != expected:
            raise VerifyError(f"DSP anchor mismatch at type-2 {address:#x}")
    rs_targets = u32_values(read_logical_payload(dsp, records, 2, 0x4A8C, 30 * 4))
    if rs_targets != RS_TARGETS:
        raise VerifyError("30-entry RS candidate target table changed")
    code_segments = [segment for segment in segments if segment.record_type == 1]
    if any(not any(segment.contains(target) for segment in code_segments) for target in rs_targets):
        raise VerifyError("RS candidate target lies outside type-1 space")
    region_words = u32_values(
        read_logical_payload(dsp, records, 2, 0x733F3038, 7 * 6 * 4)
    )
    region_descriptors = tuple(
        tuple(region_words[index : index + 6])
        for index in range(0, len(region_words), 6)
    )
    if region_descriptors != DSP_REGION_DESCRIPTORS:
        raise VerifyError("DSP memory-region descriptor table changed")

    return {
        "tasks": tasks,
        "urgent_dispatch": urgent_dispatch,
        "queue_pointers": QUEUE_POINTERS,
        "c009_allocated_bytes": C009_ALLOCATED_BYTES,
        "c009_record_offset": C009_RECORD_OFFSET,
        "c009_record_bytes": C009_RECORD_BYTES,
        "c009_max_records": C009_MAX_RECORDS,
        "c009_consumed_offset": C009_CONSUMED_OFFSET,
        "c009_consumed_bytes": C009_CONSUMED_BYTES,
        "l1c_to_cp_call_sites": l1c_to_cp_call_sites,
        "sch_descriptor_scratch_base": 0x2007E320,
        "sch_descriptor_scratch_stride": 280,
        "sch_rx_ring_base": 0x73100000,
        "sch_rx_index_unit": 8,
        "sch_cp_record_bytes": 16,
        "dsp_records": len(records),
        "dsp_type1_bytes": type1_bytes,
        "dsp_type2_bytes": type2_bytes,
        "rs_target_count": len(rs_targets),
        "rs_target_min": min(rs_targets),
        "rs_target_max": max(rs_targets),
        "c493_vector_length": 1096,
        "c493_vector_lanes": 4,
        "c493_vector_base": 0x731BDBF8,
        "c493_link_stride": 4 * 1096,
        "c453_buffer_base": 0x73100000,
        "c453_buffer_stride": 0x7861 * 4,
        "one_slot_two_lane_bytes": 0x1E000,
        "c453_counter_modulus": 0x400,
        "c453_template_lengths": c453_template_lengths,
        "dsp_region_descriptors": len(region_descriptors),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--directory", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args(argv)
    try:
        result = verify(args.directory)
    except (OSError, VerifyError) as exc:
        parser.error(str(exc))
    print("verified G3 fw1600 plaintext receive-PHY anchors")
    for offset in sorted(result["tasks"]):
        task = result["tasks"][offset]
        print(
            f"task {task.name:14s} id=0x{task.task_id:02x} "
            f"entry=0x{task.entry:08x} descriptor=0x{offset:05x}"
        )
    print(
        f"DSP records={result['dsp_records']} type1={result['dsp_type1_bytes']} "
        f"type2={result['dsp_type2_bytes']} RS-targets={result['rs_target_count']} "
        f"range=0x{result['rs_target_min']:05x}..0x{result['rs_target_max']:05x}"
    )
    print(
        f"urgent dispatch={len(result['urgent_dispatch'])} IDs; "
        f"C009 allocation={result['c009_allocated_bytes']} "
        f"record-offset={result['c009_record_offset']} "
        f"record-bytes={result['c009_record_bytes']} "
        f"max-records={result['c009_max_records']} "
        f"consumer-range=+{result['c009_consumed_offset']}.."
        f"+{result['c009_consumed_offset'] + result['c009_consumed_bytes'] - 1}"
    )
    print(
        f"queue-20 senders={len(result['l1c_to_cp_call_sites'])}; "
        f"SCH 0x905 records={result['sch_cp_record_bytes']} bytes, "
        f"RX-pointer=0x{result['sch_rx_ring_base']:08x}+index*"
        f"{result['sch_rx_index_unit']}"
    )
    print("L1C messages: c007 c008 c009 c00e c012 c493 c453 d007; queue bridges pinned")
    print(
        f"C493 byte grid: base=0x{result['c493_vector_base']:08x} "
        f"lanes={result['c493_vector_lanes']} length={result['c493_vector_length']} "
        f"per-link-stride={result['c493_link_stride']}"
    )
    print(
        f"C453 RX slot candidate: base=0x{result['c453_buffer_base']:08x} "
        f"stride=0x{result['c453_buffer_stride']:x} "
        f"(0.5ms two-slot-frame=0x{result['one_slot_two_lane_bytes']:x}, "
        f"overhead=0x{result['c453_buffer_stride'] - result['one_slot_two_lane_bytes']:x}) "
        f"templates={result['c453_template_lengths']} "
        f"counter-modulus={result['c453_counter_modulus']}"
    )
    print(f"DSP memory-region descriptors={result['dsp_region_descriptors']} (roles unproven)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
