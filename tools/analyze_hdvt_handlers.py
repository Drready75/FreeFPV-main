#!/usr/bin/env python3
"""Reproduce focused static evidence from dji_hdvt_uav without executing it."""

from __future__ import annotations

import argparse
import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs
from capstone.arm import ARM_OP_IMM
from elftools.elf.elffile import ELFFile

EXPECTED_SHA256 = "fc1d833ba6c8e8935b3f5778085b43a0889dc0bcacabadb431e200967480ceb0"
DEFAULT_BINARY = Path("work/vista-live/system/bin/dji_hdvt_uav")
GROUP_ID = 0x09
GROUP_TABLE_VA = 0x2B9D8
GROUP_COUNT = 0xF2


@dataclass(frozen=True)
class Function:
    name: str
    start: int
    end: int


FUNCTIONS = (
    Function("hu_hdvt_liveview_mode_set", 0x079C0, 0x07AEC),
    Function("hu_hdvt_liveview_mode_get", 0x081AC, 0x08334),
    Function("hdvt_sdr_debug_read", 0x14B3C, 0x14C60),
    Function("hdvt_sdr_debug_write", 0x14C90, 0x14D7C),
)

# The debug DUSS records point to small context-binding wrappers rather than
# directly to the named implementations.
RECORDS = (
    ("hdvt_sdr_debug_read", 0x26, 0x2BBA0, 0x0A3F5, 0x14B3C),
    ("hdvt_sdr_debug_write", 0x27, 0x2BBAC, 0x0A3E9, 0x14C90),
    ("hu_hdvt_liveview_mode_set", 0x34, 0x2BC48, 0x079C1, 0x079C0),
    ("hu_hdvt_liveview_mode_get", 0x35, 0x2BC54, 0x081AD, 0x081AC),
)

# PIC literals in the DUSS client initializer at 0xe220..0xe2b6.
GROUP_TABLE_LITERAL_VA = 0x0E548
GROUP_TABLE_ADD_VA = 0x0E240


class Image:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.file = path.open("rb")
        self.elf = ELFFile(self.file)
        text = self.elf.get_section_by_name(".text")
        if text is None:
            raise ValueError("ELF has no .text section")
        self.text_start = int(text["sh_addr"])
        self.text_end = self.text_start + int(text["sh_size"])

    def close(self) -> None:
        self.file.close()

    def va_to_offset(self, va: int, size: int = 1) -> int:
        for segment in self.elf.iter_segments():
            if segment["p_type"] != "PT_LOAD":
                continue
            start = int(segment["p_vaddr"])
            file_size = int(segment["p_filesz"])
            if start <= va and va + size <= start + file_size:
                return int(segment["p_offset"]) + va - start
        raise ValueError(f"VA 0x{va:x} (size {size}) is not file-backed")

    def read(self, va: int, size: int) -> bytes:
        offset = self.va_to_offset(va, size)
        return self.data[offset : offset + size]

    def u32(self, va: int) -> int:
        return struct.unpack("<I", self.read(va, 4))[0]


def disassemble(image: Image, function: Function):
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
    md.detail = True
    code = image.read(function.start, function.end - function.start)
    instructions = list(md.disasm(code, function.start))
    if not instructions or instructions[0].address != function.start:
        raise AssertionError(f"failed to decode {function.name} at 0x{function.start:x}")
    decoded_end = instructions[-1].address + instructions[-1].size
    if decoded_end != function.end:
        raise AssertionError(
            f"{function.name} decode ended at 0x{decoded_end:x}, expected 0x{function.end:x}"
        )
    return instructions


def direct_target(instruction) -> int | None:
    if not instruction.operands:
        return None
    operand = instruction.operands[-1]
    return int(operand.imm) if operand.type == ARM_OP_IMM else None


def print_control_flow(image: Image, function: Function) -> None:
    instructions = disassemble(image, function)
    print(f"\n{function.name}: [0x{function.start:05x}, 0x{function.end:05x})")
    for insn in instructions:
        mnemonic = insn.mnemonic
        is_branch = mnemonic == "b" or mnemonic.startswith("b.") or (
            mnemonic.startswith("b") and mnemonic not in {"bic", "bfi", "bfc"}
        ) or mnemonic in {"cbz", "cbnz"}
        is_call = mnemonic in {"bl", "blx"}
        is_return = mnemonic.startswith("pop") and "pc" in insn.op_str
        is_return |= mnemonic.startswith("ldmia") and "pc" in insn.op_str
        if is_branch or is_call or is_return:
            target = direct_target(insn)
            target_text = f" -> 0x{target:05x}" if target is not None else ""
            kind = "call" if is_call else "return" if is_return else "branch"
            print(f"  0x{insn.address:05x}: {kind:6s} {mnemonic:7s} {insn.op_str}{target_text}")


def resolve_pic_literal(image: Image, literal_va: int, add_va: int) -> int:
    """Resolve the binary's `ldr reg, literal; add reg, pc` PIC pattern."""
    return (image.u32(literal_va) + add_va + 4) & 0xFFFFFFFF


def verify(image: Image) -> None:
    digest = hashlib.sha256(image.data).hexdigest()
    if digest != EXPECTED_SHA256:
        raise AssertionError(f"unexpected SHA-256 {digest}; expected {EXPECTED_SHA256}")

    table = resolve_pic_literal(image, GROUP_TABLE_LITERAL_VA, GROUP_TABLE_ADD_VA)
    if table != GROUP_TABLE_VA:
        raise AssertionError(f"group-9 table resolved to 0x{table:x}, expected 0x{GROUP_TABLE_VA:x}")

    # At 0xe23c..0xe244, the initializer stores this resolved table at
    # r7 + 0x24 (9 * sizeof(void *)). At 0xe266..0xe270 it stores 0xf2 at
    # r6 + 0x24. The parallel arrays are passed to duss_event_create_client.
    expected_instruction_bytes = {
        0x0E23C: bytes.fromhex("c24a"),       # ldr r2, [pc, ...]
        0x0E240: bytes.fromhex("7a44"),       # add r2, pc
        0x0E244: bytes.fromhex("7a62"),       # str r2, [r7, #0x24]
        0x0E266: bytes.fromhex("f223"),       # movs r3, #0xf2
        0x0E270: bytes.fromhex("7362"),       # str r3, [r6, #0x24]
        0x0E2A6: bytes.fromhex("3a46"),       # mov r2, r7
        0x0E2B0: bytes.fromhex("3346"),       # mov r3, r6
    }
    for va, expected in expected_instruction_bytes.items():
        actual = image.read(va, len(expected))
        if actual != expected:
            raise AssertionError(
                f"instruction evidence changed at 0x{va:x}: {actual.hex()} != {expected.hex()}"
            )

    for name, command, record_va, pointer, implementation in RECORDS:
        expected_record = GROUP_TABLE_VA + command * 12
        if record_va != expected_record:
            raise AssertionError(
                f"{name}: record formula gives 0x{expected_record:x}, listed 0x{record_va:x}"
            )
        words = struct.unpack("<III", image.read(record_va, 12))
        if words != (pointer, 0, 0):
            raise AssertionError(f"{name}: unexpected record words {words!r}")
        if name.startswith("hu_") and (pointer & ~1) != implementation:
            raise AssertionError(f"{name}: record does not point to implementation")

    # Debug wrapper transfer instructions: read uses BL, write uses a tail B.W.
    wrapper_checks = {
        0x0A3F4: bytes.fromhex("13b5"),
        0x0A40A: bytes.fromhex("0af097fb"),
        0x0A3E8: bytes.fromhex("42f27c13"),
        0x0A3F0: bytes.fromhex("0af04ebc"),
    }
    for va, expected in wrapper_checks.items():
        actual = image.read(va, len(expected))
        if actual != expected:
            raise AssertionError(f"wrapper evidence changed at 0x{va:x}")

    for function in FUNCTIONS:
        disassemble(image, function)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=DEFAULT_BINARY)
    parser.add_argument(
        "--control-flow",
        action="store_true",
        help="print direct branch/call evidence inside each bounded function",
    )
    args = parser.parse_args()

    image = Image(args.binary)
    try:
        verify(image)
        digest = hashlib.sha256(image.data).hexdigest()
        print(f"verified {args.binary}")
        print(f"sha256={digest}")
        print(
            f"group=0x{GROUP_ID:02x} table=0x{GROUP_TABLE_VA:05x} "
            f"record_size=12 count=0x{GROUP_COUNT:02x}"
        )
        for name, command, record_va, pointer, implementation in RECORDS:
            route = f"0x{pointer:05x} -> 0x{implementation:05x}" if (pointer & ~1) != implementation else f"0x{pointer:05x}"
            print(
                f"  cmd=0x{command:02x} record=0x{record_va:05x} "
                f"handler={route} {name}"
            )
        if args.control_flow:
            for function in FUNCTIONS:
                print_control_flow(image, function)
    finally:
        image.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
