#!/usr/bin/env python3
"""Verify static Vista/Pigeon transmit-path anchors without device access."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs

BASE = 0x10020000
EXPECTED_SHA256 = "500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97"
MAC_MEDIA_TX_DESCRIPTOR = 0x161F38


class VerifyError(ValueError):
    pass


@dataclass(frozen=True)
class TaskDescriptor:
    name: str
    stack_size: int
    entry: int
    config: int
    task_id: int


def _cstring(data: bytes, runtime_pointer: int) -> str:
    offset = runtime_pointer - BASE
    if not 0 <= offset < len(data):
        raise VerifyError(f"string pointer outside image: {runtime_pointer:#x}")
    end = data.find(b"\0", offset, min(len(data), offset + 80))
    if end < 0:
        raise VerifyError(f"unterminated string at {runtime_pointer:#x}")
    return data[offset:end].decode("ascii")


def parse_task(data: bytes, offset: int) -> TaskDescriptor:
    name, stack, entry, config, _arg0, _arg1, task_id = struct.unpack_from(
        "<7I", data, offset
    )
    return TaskDescriptor(_cstring(data, name), stack, entry, config, task_id)


def _instruction(data: bytes, runtime_address: int) -> tuple[str, str]:
    offset = runtime_address - BASE
    md = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
    item = next(md.disasm(data[offset : offset + 4], runtime_address, count=1), None)
    if item is None:
        raise VerifyError(f"cannot decode A32 instruction at {runtime_address:#x}")
    return item.mnemonic, item.op_str


def require_instruction(
    data: bytes, runtime_address: int, mnemonic: str, operand_fragment: str
) -> None:
    got_mnemonic, got_operands = _instruction(data, runtime_address)
    if got_mnemonic != mnemonic or operand_fragment not in got_operands:
        raise VerifyError(
            f"instruction mismatch at {runtime_address:#x}: "
            f"{got_mnemonic} {got_operands}"
        )


def verify(image: Path) -> dict[str, object]:
    data = image.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != EXPECTED_SHA256:
        raise VerifyError(f"unexpected Vista CP image hash: {digest}")

    task = parse_task(data, MAC_MEDIA_TX_DESCRIPTOR)
    expected_task = TaskDescriptor("MAC_MEDIA_TX", 0x800, 0x1002D0EC, 0x00190004, 0x50)
    if task != expected_task:
        raise VerifyError(f"MAC_MEDIA_TX descriptor changed: {task}")

    # Visible type-0x2004 message and media-node contract.
    require_instruction(data, 0x1002D160, "movw", "#0x2004")
    require_instruction(data, 0x1002D170, "ldr", "[r0, #0x18]")
    require_instruction(data, 0x1002D1F4, "ldr", "[r4, #0xc]")
    if struct.unpack_from("<I", data, 0xD67C)[0] != 0x000FFFE0:
        raise VerifyError("MAC media length limit changed")
    require_instruction(data, 0x1002D360, "ldr", "[r4, #4]")
    require_instruction(data, 0x1002D370, "ldr", "[r5, #0x10]")
    require_instruction(data, 0x1002D390, "ldr", "[r5, #0x18]")
    require_instruction(data, 0x1002D3FC, "ldr", "[r5, #0x28]")
    require_instruction(data, 0x1002D4F0, "sub", "r6, #8")
    require_instruction(data, 0x1002D4F8, "bl", "#0x1008b384")

    # Generic ownership-transferring send and task destination.
    require_instruction(data, 0x101798E4, "ldr", "[sb]")
    require_instruction(data, 0x101798EC, "str", "[sb]")
    require_instruction(data, 0x10179974, "strh", "[r6, #0xe]")
    require_instruction(data, 0x101799CC, "str", "[r0]")
    require_instruction(data, 0x1005CA50, "cmp", "#0")
    require_instruction(data, 0x1005CA60, "bl", "#0x101798c4")

    # TX-power delta message; units remain deliberately unknown.
    require_instruction(data, 0x1005FA78, "bl", "#0x10041a70")
    require_instruction(data, 0x10041AE4, "mov", "#0xb")
    require_instruction(data, 0x10041AE8, "str", "[r5, #0x10]")
    require_instruction(data, 0x10041AF4, "sub", "r7, sb")
    require_instruction(data, 0x10041AFC, "strh", "[r5, #0x18]")
    require_instruction(data, 0x10041B00, "strh", "[r5, #0x1a]")

    # Factory forced-TX selector exists, but start/stop semantics are unresolved.
    require_instruction(data, 0x1003522C, "ldrh", "[r4, #0x26]")
    require_instruction(data, 0x10035230, "cmp", "#1")
    require_instruction(data, 0x1003523C, "bl", "#0x100428b8")
    require_instruction(data, 0x10035248, "bl", "#0x10042440")
    require_instruction(data, 0x10042914, "mov", "#0x2b")
    require_instruction(data, 0x10042928, "strh", "[r6, #0x18]")

    return {
        "image_sha256": digest,
        "mac_media_tx": task,
        "message_type": 0x2004,
        "destination_task_id": 0x50,
        "max_total_length": 0xFFFE0,
        "node_first_fragment_offset": 0x04,
        "node_total_length_offset": 0x0C,
        "node_stream_class_offset": 0x10,
        "fragment_source_offset": 0x10,
        "fragment_length_offset": 0x18,
        "fragment_next_offset": 0x28,
        "message_allocator": 0x10179354,
        "message_send": 0x101798C4,
        "stock_message_router": 0x1005CA34,
        "media_ring_submit": 0x1008B384,
        "power_delta_builder": 0x10041A70,
        "raw_waveform_ready": False,
        "power_calibrated": False,
        "factory_stop_contract_proven": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image", type=Path)
    args = parser.parse_args(argv)
    try:
        result = verify(args.image)
    except (OSError, UnicodeError, VerifyError, ValueError) as exc:
        parser.error(str(exc))
    task = result["mac_media_tx"]
    print(
        f"verified {task.name} entry={task.entry:#x} id={task.task_id:#x}; "
        f"type={result['message_type']:#x} max={result['max_total_length']:#x}"
    )
    print(
        "stock media injection contract is partially mapped; raw waveform, "
        "25 mW calibration, and factory stop remain unproven"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
