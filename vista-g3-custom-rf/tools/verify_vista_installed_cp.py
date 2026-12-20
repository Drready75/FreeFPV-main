#!/usr/bin/env python3
"""Verify exact installed Vista CP RTOS transmit-path anchors offline."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs

BASE = 0x10020000
EXPECTED_SIZE = 1_815_448
EXPECTED_SHA256 = "a72090b106b95912f2c63cbda27efe31abf4a8685a17d9da94041a13cad5453b"
MAC_MEDIA_TX_DESCRIPTOR = 0x1635F0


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
    if not 0 <= offset <= len(data) - 4:
        raise VerifyError(f"instruction outside image: {runtime_address:#x}")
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
    if len(data) != EXPECTED_SIZE:
        raise VerifyError(f"unexpected Vista CP RTOS size: {len(data)}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != EXPECTED_SHA256:
        raise VerifyError(f"unexpected Vista CP RTOS hash: {digest}")

    task = parse_task(data, MAC_MEDIA_TX_DESCRIPTOR)
    expected_task = TaskDescriptor("MAC_MEDIA_TX", 0x800, 0x1002D170, 0x00190004, 0x50)
    if task != expected_task:
        raise VerifyError(f"MAC_MEDIA_TX descriptor changed: {task}")

    # Visible type-0x2004 message and media-node/fragment contract.
    require_instruction(data, 0x1002D1E4, "movw", "#0x2004")
    require_instruction(data, 0x1002D1F4, "ldr", "[r0, #0x18]")
    require_instruction(data, 0x1002D278, "ldr", "[r4, #0xc]")
    if struct.unpack_from("<I", data, 0xD700)[0] != 0x000FFFE0:
        raise VerifyError("MAC media length limit changed")
    require_instruction(data, 0x1002D3E4, "ldr", "[r4, #4]")
    require_instruction(data, 0x1002D3F4, "ldr", "[r5, #0x10]")
    require_instruction(data, 0x1002D414, "ldr", "[r5, #0x18]")
    require_instruction(data, 0x1002D480, "ldr", "[r5, #0x28]")
    require_instruction(data, 0x1002D430, "bl", "#0x100a9398")
    require_instruction(data, 0x1002D454, "bl", "#0x100a956c")
    require_instruction(data, 0x1002D46C, "bl", "#0x100a96d4")
    require_instruction(data, 0x1002D574, "sub", "r6, #8")
    require_instruction(data, 0x1002D57C, "bl", "#0x1008b4bc")
    require_instruction(data, 0x1002D688, "bl", "#0x1017aa44")

    # Generic ownership-transferring send and topology-aware stock router.
    require_instruction(data, 0x1017AFD4, "ldr", "[sb]")
    require_instruction(data, 0x1017AFDC, "str", "[sb]")
    require_instruction(data, 0x1017B064, "strh", "[r6, #0xe]")
    require_instruction(data, 0x1017B0BC, "str", "[r0]")
    require_instruction(data, 0x1005CB8C, "cmp", "#0")
    require_instruction(data, 0x1005CB9C, "bl", "#0x1017afb4")

    # Stock media-object builder and logical route destination.
    require_instruction(data, 0x10172200, "mov", "#0x24")
    require_instruction(data, 0x10172208, "bl", "#0x1017a2e0")
    require_instruction(data, 0x10172244, "mov", "#0x2c")
    require_instruction(data, 0x1017224C, "bl", "#0x1017a2e0")
    require_instruction(data, 0x10172298, "str", "[r0, #0x10]")
    require_instruction(data, 0x101722A4, "str", "[r0, #0x18]")
    require_instruction(data, 0x101722A8, "movw", "#0x2004")
    require_instruction(data, 0x101722B4, "bl", "#0x1017aa44")
    require_instruction(data, 0x101722F8, "str", "[r7, #0x18]")
    require_instruction(data, 0x101722FC, "mov", "#0x93")
    require_instruction(data, 0x10172304, "bl", "#0x1005cb70")

    # Node cleanup walks and frees fragment headers, then frees the node itself.
    # It does not free the source pointer stored at fragment +0x10.
    require_instruction(data, 0x1007A0B4, "ldr", "[r4, #0x28]")
    require_instruction(data, 0x1007A0BC, "bl", "#0x1017a368")
    require_instruction(data, 0x1007A0E0, "bl", "#0x1017a368")

    # TX-power delta path. Units and conducted power remain deliberately unknown.
    require_instruction(data, 0x1005FBB4, "bl", "#0x10041b4c")
    require_instruction(data, 0x10041BC0, "mov", "#0xb")
    require_instruction(data, 0x10041BC4, "str", "[r5, #0x10]")
    require_instruction(data, 0x10041BD0, "sub", "r7, sb")
    require_instruction(data, 0x10041BD8, "strh", "[r5, #0x18]")
    require_instruction(data, 0x10041BDC, "strh", "[r5, #0x1a]")

    # Factory forced-TX selector exists; this does not establish safe start/stop semantics.
    require_instruction(data, 0x100352B0, "ldrh", "[r4, #0x26]")
    require_instruction(data, 0x100352B4, "cmp", "#1")
    require_instruction(data, 0x100352C0, "bl", "#0x10042994")
    require_instruction(data, 0x100352CC, "bl", "#0x1004251c")
    require_instruction(data, 0x100429F0, "mov", "#0x2b")
    require_instruction(data, 0x10042A04, "strh", "[r6, #0x18]")

    return {
        "image_sha256": digest,
        "image_size": len(data),
        "mac_media_tx": task,
        "message_type": 0x2004,
        "mac_task_id": 0x50,
        "stock_router_destination": 0x93,
        "max_total_length": 0xFFFE0,
        "node_first_fragment_offset": 0x04,
        "node_total_length_offset": 0x0C,
        "node_stream_class_offset": 0x10,
        "fragment_source_offset": 0x10,
        "fragment_length_offset": 0x18,
        "fragment_next_offset": 0x28,
        "fragment_stage": 0x100A9398,
        "fragment_commit": (0x100A956C, 0x100A96D4),
        "pool_object_allocator": 0x1017A2E0,
        "pool_object_release": 0x1017A368,
        "media_node_release": 0x1007A098,
        "message_allocator": 0x1017AA44,
        "message_send": 0x1017AFB4,
        "stock_message_router": 0x1005CB70,
        "media_ring_submit": 0x1008B4BC,
        "power_delta_builder": 0x10041B4C,
        "raw_waveform_ready": False,
        "power_calibrated": False,
        "factory_stop_contract_proven": False,
        "modified_image_authenticated": False,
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
        f"verified exact installed RTOS sha256={result['image_sha256']} "
        f"size={result['image_size']}"
    )
    print(
        f"{task.name} entry={task.entry:#x} id={task.task_id:#x}; "
        f"type={result['message_type']:#x} max={result['max_total_length']:#x}"
    )
    print(
        "stock media path and object lifetime remapped; modified IMaH "
        "authentication, exact leading media bytes, source-buffer lifetime, "
        "and power calibration remain unresolved"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
