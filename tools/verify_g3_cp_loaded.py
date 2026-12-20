#!/usr/bin/env python3
"""Verify deterministic G3 CP/CP2 loaded-image receive-path anchors.

The two images were dumped twice with byte-identical hashes after stock LK
staging. Their combined additive checksum does not match the signed CP header,
so this verifier deliberately calls them deterministic *loaded images*, not
checksum-verified plaintext. It emits only structural metadata and addresses.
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

from tools.imah_metadata_inventory import plaintext_checksum  # noqa: E402

DEFAULT_DIR = ROOT / "work/g3-sparrow2-cp-plaintext-20261210T233249Z"
EXPECTED_HASHES = {
    "cp_BLLK.bin": "9ce64693bebd63d59e0294cb87279cbe533d6702c543c78302559974f3fd2e9e",
    "cp_CP2.bin": "e764140c6c0c40a01c7dbbffc7798c22d4b488ecf34d90e037fbc7c5307c8b8c",
}
SIGNED_PLAINTEXT_CHECKSUM = 0xFEC70F3C
LOADED_IMAGE_CHECKSUM = 0x4238A39E
CP2_BASE = 0x733CA000

TASK_RECORDS = {
    0x6DB38: ("hlc", 0xFFC, 0x00003B59, 0x00180004, 11),
    0x6DB70: ("l1c2cp", 0x400, 0x0000411D, 0x00120004, 10),
    0x6DBC4: ("mac_rx", 0x800, 0x0000435D, 0x00150004, 6),
    0x6DBE0: ("hmac", 0x600, 0x00004091, 0x00140004, 12),
}


class VerifyError(ValueError):
    pass


@dataclass(frozen=True)
class TaskDescriptor:
    name: str
    stack_size: int
    entry: int
    config: int
    arg0: int
    arg1: int
    task_id: int


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def c_string(data: bytes, offset: int, limit: int = 80) -> str:
    if not 0 <= offset < len(data):
        raise VerifyError(f"string pointer outside CP image: {offset:#x}")
    end = data.find(b"\0", offset, min(len(data), offset + limit))
    if end < 0:
        raise VerifyError(f"unterminated CP string at {offset:#x}")
    try:
        return data[offset:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise VerifyError(f"non-ASCII CP string at {offset:#x}") from exc


def parse_task(data: bytes, offset: int) -> TaskDescriptor:
    task_id, name_pointer, stack_size, entry, config, arg0, arg1 = struct.unpack_from(
        "<H2x6I", data, offset
    )
    return TaskDescriptor(
        c_string(data, name_pointer), stack_size, entry, config, arg0, arg1, task_id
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


def crc_table(width: int, reflected_polynomial: int) -> bytes:
    if width not in (8, 16):
        raise ValueError("supported CRC table widths are 8 and 16")
    mask = (1 << width) - 1
    values = []
    for byte in range(256):
        value = byte
        for _ in range(8):
            value = ((value >> 1) ^ reflected_polynomial) if value & 1 else value >> 1
        values.append(value & mask)
    fmt = "<256B" if width == 8 else "<256H"
    return struct.pack(fmt, *values)


def bit_reverse_table() -> bytes:
    return bytes(int(f"{value:08b}"[::-1], 2) for value in range(256))


def verify_ipc_directions(path: Path) -> None:
    """Check internal queue directions and media descriptor sizes in the fw1600 profile."""
    data = path.read_bytes()
    if sha256(data) != '48062f16d7ca416c9c3b3364d9da5955ee8f2d73bf8b133e7de474281f4b57e5':
        raise VerifyError('unexpected fw1600 IPC profile')
    header = 0x50
    if struct.unpack_from('<IBB', data, header) != (0xDEADBEEF, 1, 25):
        raise VerifyError('IPC queue table header changed')
    # 19/20 are reciprocal CP/L1C queues, 21/22 are L1C/DSP. The fourth
    # processor in the profile is the Sparrow2 AP. This is internal IPC.
    for queue, source, dest in ((0, 0, 32), (1, 32, 0), (19, 32, 64), (20, 64, 32), (21, 64, 96),
                                (22, 96, 64), (10, 32, 0), (4, 32, 0), (5, 32, 0)):
        if struct.unpack_from('<3B', data, header + 8 + queue * 20) != (source, dest, queue):
            raise VerifyError(f'IPC direction or ID changed for queue {queue}')
    for queue in (0, 1, 4, 5):
        if struct.unpack_from('<BII', data, header + 11 + queue * 20) != (1, 128, 32):
            raise VerifyError(f'IPC descriptor dimensions changed for queue {queue}')
    for queue in (4, 5):
        if struct.unpack_from('<4B', data, header + 8 + queue * 20 + 12) != (6, 0, 2, 1):
            raise VerifyError(f'IPC notification configuration changed for queue {queue}')


def verify(directory: Path) -> dict[str, object]:
    images: dict[str, bytes] = {}
    for name, expected in EXPECTED_HASHES.items():
        data = (directory / name).read_bytes()
        actual = sha256(data)
        if actual != expected:
            raise VerifyError(f"hash mismatch for {name}: {actual}")
        images[name] = data

    cp = images["cp_BLLK.bin"]
    cp2 = images["cp_CP2.bin"]
    if len(cp) != 451728 or len(cp2) != 56900:
        raise VerifyError("unexpected CP loaded-image sizes")
    loaded_checksum = plaintext_checksum((cp, cp2))
    if loaded_checksum != LOADED_IMAGE_CHECKSUM:
        raise VerifyError(f"loaded-image checksum changed: {loaded_checksum:#x}")
    if loaded_checksum == SIGNED_PLAINTEXT_CHECKSUM:
        raise VerifyError("loaded image unexpectedly matches signed plaintext checksum")

    if struct.unpack_from("<II", cp, 0) != (0x2006DE50, 0x00000545):
        raise VerifyError("unexpected CP vector table")
    # The registration loop advances by 7 words and passes the first halfword
    # as the task ID. The name pointer is the second word, not the record base.
    require_instruction(cp, 0x0f98, 'rsb', 'r1, r5, r5, lsl #3')
    require_instruction(cp, 0x0f9c, 'add.w', 'r6, r0, r1, lsl #2')
    require_instruction(cp, 0x0fac, 'ldrh', 'r0, [r6]')
    require_instruction(cp, 0x0fb0, 'bl', '#0x2528')
    tasks = {offset: parse_task(cp, offset) for offset in TASK_RECORDS}
    for offset, (name, stack, entry, config, task_id) in TASK_RECORDS.items():
        task = tasks[offset]
        if (task.name, task.stack_size, task.entry, task.config, task.task_id) != (
            name,
            stack,
            entry,
            config,
            task_id,
        ):
            raise VerifyError(f"task descriptor mismatch at {offset:#x}: {task}")

    # L1C->CP queue 20 and CP->L1C queue 19 setup and length-prefixed bridge.
    if struct.unpack_from("<I", cp, 0x4264)[0] != 0x20000D2C:
        raise VerifyError("CP queue object base changed")
    require_instruction(cp, 0x4132, "movs", "#0x14")
    require_instruction(cp, 0x413C, "movs", "#0x13")
    require_instruction(cp, 0x4174, "bl", "#0x2cd30")
    require_instruction(cp, 0x418A, "ldrh", "[r0]")
    require_instruction(cp, 0x418E, "add.w", "#8")
    require_instruction(cp, 0x41B4, "bl", "#0x2b1e")

    # mac_rx dispatch reaches ID 0x0905 by 0x532 + 0x300 + 0xd3.
    require_instruction(cp, 0x4372, "ldr", "[r0]")
    require_instruction(cp, 0x4376, "subw", "#0x532")
    require_instruction(cp, 0x438A, "sub.w", "#0x300")
    require_instruction(cp, 0x438E, "subs", "#0xd3")
    require_instruction(cp, 0x43B8, "bl", "#0x21d7c")

    # 0x0905 contains 16-byte records at +0x30. Parser selection table includes
    # 0x22519, and the selected parser consumes record +0 pointer and +4 length.
    if struct.unpack_from("<3I", cp, 0x21288) != (0x22461, 0x22519, 0x223C5):
        raise VerifyError("0905 parser dispatch table changed")
    require_instruction(cp, 0x21210, "add.w", "lsl #4")
    require_instruction(cp, 0x21216, "add.w", "#0x30")
    require_instruction(cp, 0x21252, "blx", "r7")
    require_instruction(cp, 0x2252C, "ldr.w", "[sl]")
    require_instruction(cp, 0x22546, "ldrh.w", "[sl, #4]")
    require_instruction(cp, 0x2253E, "ldrb", "[r3, r2]")
    require_instruction(cp, 0x22602, "lsls", "#4")
    require_instruction(cp, 0x2260C, "str.w", "[sb, #0x1c]")
    require_instruction(cp, 0x2275A, "ldrd", "[sp, #8]")
    require_instruction(cp, 0x22764, "cmp", "r1, r0")
    require_instruction(cp, 0x2276E, "movs", "#0xe")
    require_instruction(cp, 0x22778, "strb", "[r0, #0xc]")
    require_instruction(cp, 0x2277C, "strh", "[r0, #8]")
    require_instruction(cp, 0x2277E, "strd", "[r0]")

    # The RLC completion path uses a linked fragment chain. A complete node
    # owns its first fragment at +4 and accumulates the fragment +4 lengths in
    # its total-length word at +0x10. Fragments carry data at +0x0c and next at
    # +0x10. These offsets intentionally differ from the A32 Pigeon reference.
    require_instruction(cp, 0x1DBA4, "ldr", "[r5, #4]")
    require_instruction(cp, 0x1DBB6, "ldr", "[r2, #0x10]")
    require_instruction(cp, 0x1DBD8, "ldr", "[r5, #0x10]")
    require_instruction(cp, 0x1DBDA, "ldr", "[r4, #4]")
    require_instruction(cp, 0x1DBDE, "str", "[r5, #0x10]")
    require_instruction(cp, 0x21118, "ldrb", "[r5, #1]")
    require_instruction(cp, 0x2111A, "strb", "[r4, #0xd]")
    require_instruction(cp, 0x21120, "strb.w", "[r4, #0xe]")
    require_instruction(cp, 0x21124, "ldrb", "[r5, #2]")
    require_instruction(cp, 0x21126, "strb", "[r4, #0xf]")

    # Complete-SDU dispatch on a class below 15. Classes 0 and 14 share a
    # handler; 9 through 12 instead feed fragments to a ring writer.
    require_instruction(cp, 0x24230, "cmp.w", "r8, #0xf")
    require_instruction(cp, 0x24238, "bhs", "#0x242be")
    require_instruction(cp, 0x2423A, "tbb", "[pc, r8]")
    table = 0x2423E
    dispatch = tuple(table + 2 * delta for delta in cp[table : table + 15])
    expected_groups = {
        0x2424E: (0, 14),
        0x2425A: (9, 10, 11, 12),
        0x2429A: (1, 3, 5, 6, 7, 8, 13),
        0x242BE: (2, 4),
    }
    for target, classes in expected_groups.items():
        if tuple(i for i, entry in enumerate(dispatch) if entry == target) != classes:
            raise VerifyError(f"complete-SDU dispatch classes changed for {target:#x}")
    require_instruction(cp, 0x24254, "bl", "#0x233d0")
    require_instruction(cp, 0x2425A, "ldr", "[r5, #4]")
    require_instruction(cp, 0x2425C, "ldr", "[r0, #0xc]")
    require_instruction(cp, 0x2425E, "ldrb", "[r0]")
    require_instruction(cp, 0x24260, "cmp", "#0x55")
    require_instruction(cp, 0x24262, "beq", "#0x2428c")
    require_instruction(cp, 0x2427A, "bl", "#0x23500")
    require_instruction(cp, 0x24292, "bl", "#0x23500")
    require_instruction(cp, 0x242B0, "bl", "#0x23204")

    # This is a separate completed-SDU path from the 236-byte class-14 handler.
    # In this branch, only services 0 and 1 call the WLM header inspector.
    for cls, service in ((1, 0), (6, 1)):
        target = 0x21778 + 2 * cp[0x21778 + cls]
        require_instruction(cp, target, 'movs', f'r0, #{service}')
        require_instruction(cp, target + 2, 'bx', 'lr')
    for address, op, operands in (
        (0x2321e, 'bl', '#0x2176c'), (0x23224, 'bl', '#0xd3cc'),
        (0x232e4, 'bl', '#0x22798'), (0x227bc, 'ldr', '[r4, #0x10]'),
        (0x227be, 'str', '[r6, #0xc]'), (0x227f6, 'cmp.w', '#0x4000'),
        (0x2280e, 'bl', '#0x1ed9c'), (0x232ea, 'cbz', '#0x232f6'),
        (0x232ec, 'cmp', 'r5, #1'), (0x232ee, 'beq', '#0x23300'),
        (0x2330e, 'bl', '#0x7db0'), (0x23318, 'bl', '#0xb874'),
        (0x7dc8, 'bl', '#0x7b12'), (0x7dd6, 'adds', 'r4, #8'),
        (0x7de2, 'cmp', 'r0, #0x6d'), (0x7e18, 'ldr.w', '[r4, #5]'),
        (0x7e22, 'ubfx', 'r7, r0, #8, #0x14'), (0x7e26, 'ldrh', '[r4, #2]'),
        (0x7e28, 'lsrs', 'r2, r1, #1'), (0x7e30, 'ubfx', 'r1, ip, #1, #5'),
        (0x7744, 'bl', '#0x6f88'), (0x774c, 'cmp', 'r4, #0x16'),
    ):
        require_instruction(cp, address, op, operands)
    service_table = struct.unpack_from('<I', cp, 0x7754)[0] + 10
    service_queues = dict(struct.iter_unpack('<BB', cp[service_table:service_table+44]))
    if (service_queues.get(0), service_queues.get(1)) != (4, 5):
        raise VerifyError('WLM-associated service-to-queue pairs changed')
    # The outgoing service borrows a separate descriptor before the job. The
    # caller does not branch on the result of the header inspector at 0x2330e.
    for address, op, operands in (
        (0x775c, 'mov', 'r1, r2'), (0x7760, 'bl', '#0x2cdb4'),
        (0x6fba, 'ldr', 'r2, [r1]'), (0x6fbc, 'strd', 'r2, r0, [r4, #4]'),
        (0x2324c, 'bl', '#0xb83c'), (0xb852, 'ldr', 'r0, [r1, #4]'), (0xb856, 'bl', '#0xd3a0'),
        (0x23312, 'movs', 'r2, #0'), (0x23314, 'mov', 'r1, r6'), (0x23316, 'add', 'r0, sp, #0x14'),
        (0xb886, 'ldr', 'r0, [r1, #8]'), (0xb88a, 'bl', '#0x2cbd8'),
        (0x2cbfe, 'bl', '#0x2cb54'), (0x2cb9c, 'bl', '#0x2b1e'),
    ):
        require_instruction(cp, address, op, operands)
    if cp[0x7774:0x7778] != cp[0x6fe0:0x6fe4]:
        raise VerifyError('loan queue open and service registration use different handle slots')

    # Publication and notification are distinct. The second notification word
    # is the ring ID. The local receive callback is a reference for the ABI,
    # not proof that the AP runs that callback or a particular USB service.
    for address, op, operands in (
        (0x2cba6, 'str', 'r1, [r0, #0x20]'), (0x2cbac, 'bl', '#0x1bf64'),
        (0x2cbb0, 'cbz', '#0x2cbba'), (0x2cbb4, 'ldrb', 'r0, [r0, #4]'),
        (0x2cbb6, 'bl', '#0x1bacc'), (0x1bace, 'mov', 'r1, r0'),
        (0x1bad6, 'ldr', 'r0, [r4, #4]'), (0x1bad8, 'ldrb', 'r2, [r0, #2]'),
        (0x1bada, 'strd', 'r2, r1, [sp]'), (0x1bae0, 'mov', 'r1, sp'),
        (0x1bae2, 'bl', '#0x1ba1c'), (0x1ba88, 'ldr.w', 'r2, [r5, r0, lsl #2]'),
        (0x1ba94, 'str', 'r2, [r3, r1]'), (0x1ba98, 'cmp', 'r0, #4'),
        (0x1b9f2, 'ldr', 'r2, [sp]'), (0x1b9f4, 'cmp', 'r0, r2'),
        (0x1b9fc, 'blx', 'r2'), (0x1b8a2, 'ldr', 'r1, [r1, #4]'),
        (0x1b8a8, 'add.w', 'r4, r0, r1, lsl #5'), (0x1b8b0, 'bl', '#0x1a34'),
    ):
        require_instruction(cp, address, op, operands)
    if struct.unpack_from('<I', cp, 0x1b87c)[0] != 0x1b8a1:
        raise VerifyError('unexpected CP mailbox callback')

    # This path consumes length/data from an RLC fragment. A 19-byte prefix
    # is examined separately; it is not the size of the ring write.
    require_instruction(cp, 0x23566, "ldrb", "[r7]")
    require_instruction(cp, 0x2356C, "cmp", "#0x13")
    require_instruction(cp, 0x23594, "ldr", "[r4, #0x10]")
    require_instruction(cp, 0x235C2, "ldr", "r2, [r4, #4]")
    require_instruction(cp, 0x235C6, "ldr", "r1, [r4, #0xc]")
    require_instruction(cp, 0x235CC, "bl", "#0x7f04")
    require_instruction(cp, 0x7F3A, "bl", "#0x2ce40")
    require_instruction(cp, 0x7F4C, "adr", "#0x1c")
    if c_string(cp, 0x7F6C) != "diag.c":
        raise VerifyError("fragment writer assertion source changed")
    require_instruction(cp, 0x2CE6A, "udiv", "r3, r2, r1")
    require_instruction(cp, 0x2CE6E, "mls", "r7, r1, r3, r2")
    require_instruction(cp, 0x2CE92, "bl", "#0x2b1e")
    require_instruction(cp, 0x2CE98, "bhs", "#0x2cea6")
    require_instruction(cp, 0x2CEA2, "bl", "#0x2b1e")
    require_instruction(cp, 0x2CEAC, "str", "r1, [r0, #0x20]")

    # Resolve the ring handle passed to the writer, not just its library family.
    require_instruction(cp, 0x2352E, 'mov', 'r0, r5')
    require_instruction(cp, 0x23530, 'bl', '#0x2176c')
    require_instruction(cp, 0x21774, 'tbb', '[pc, r1]')
    for dispatch_class in range(9, 13):
        target = 0x21778 + 2 * cp[0x21778 + dispatch_class]
        require_instruction(cp, target, 'movs', 'r0, #0xb')
        require_instruction(cp, target + 2, 'bx', 'lr')
    require_instruction(cp, 0x23534, 'bl', '#0xd3cc')
    require_instruction(cp, 0x23538, 'movs.w', 'r8, r0')
    require_instruction(cp, 0x235C8, 'ldr.w', 'r0, [r8, #4]')
    require_instruction(cp, 0xD3D0, 'ldr', 'r1, [pc, #0x14]')
    require_instruction(cp, 0xD3D2, 'add.w', 'r0, r0, r0, lsl #1')
    require_instruction(cp, 0xD3E2, 'add.w', 'r0, r1, r0, lsl #2')
    require_instruction(cp, 0x6FE6, 'ldr', 'r5, [pc, #0x24]')
    if cp[0xD3E8:0xD3EC] != cp[0x700C:0x7010]:
        raise VerifyError('RLC lookup and queue initialization use different registries')
    require_instruction(cp, 0x771C, 'ldr', 'r5, [pc, #0x34]')
    require_instruction(cp, 0x7722, 'ldrb.w', 'r0, [r5, r4, lsl #1]')
    require_instruction(cp, 0x7726, 'ldrb', 'r1, [r1, #1]')
    require_instruction(cp, 0x7728, 'bl', '#0x6fe4')
    require_instruction(cp, 0x7730, 'cmp', 'r4, #5')
    table_start, = struct.unpack_from('<I', cp, 0x7754)
    if list(struct.iter_unpack('<BB', cp[table_start:table_start + 10])).count((11, 10)) != 1:
        raise VerifyError('service 11 to IPC queue 10 mapping changed')
    require_instruction(cp, 0x6FF6, 'adds', 'r0, #4')
    require_instruction(cp, 0x6FFC, 'bl', '#0x2cdb4')
    require_instruction(cp, 0x2CD52, 'ldr', 'r1, [r0, #0x24]')
    require_instruction(cp, 0x2CDAC, 'ldr', 'r1, [r0, #0x20]')
    require_instruction(cp, 0x2CDB0, 'subs', 'r0, r1, r0')
    require_instruction(cp, 0x2CE20, 'str', 'r1, [r0, #0x24]')

    # Function 0x233d0 is the first closed complete-SDU handoff. It bounds the
    # total length, allocates a contiguous payload at object +0x18, copies each
    # fragment, and routes payload types 0x11/0x12 to producers 0x28da8/0x28d80.
    require_instruction(cp, 0x233E2, "ldr", "[r2, #0x10]")
    require_instruction(cp, 0x233E4, "cmp", "#0xec")
    require_instruction(cp, 0x233FA, "ldr", "[r5, #4]")
    require_instruction(cp, 0x23430, "add.w", "#0x18")
    require_instruction(cp, 0x2343A, "ldr", "[r4, #4]")
    require_instruction(cp, 0x2343E, "ldr", "[r4, #0xc]")
    require_instruction(cp, 0x23440, "bl", "#0x2b1e")
    require_instruction(cp, 0x2344E, "ldr", "[r4, #0x10]")
    require_instruction(cp, 0x2345E, "ldrb", "[r5, #0xe]")
    require_instruction(cp, 0x23460, "ldr", "[r5, #0x10]")
    require_instruction(cp, 0x23486, "ldrb", "[r4]")
    require_instruction(cp, 0x23488, "cmp", "#0x11")
    require_instruction(cp, 0x2348C, "cmp", "#0x12")
    require_instruction(cp, 0x234A2, "bl", "#0x28da8")
    require_instruction(cp, 0x234AE, "bl", "#0x28d80")
    require_instruction(cp, 0x28D88, "movw", "#0x206")
    require_instruction(cp, 0x28D9A, "bl", "#0x2b1e")
    require_instruction(cp, 0x28DA4, "b.w", "#0x6231e")
    require_instruction(cp, 0x28DB0, "movw", "#0x205")
    require_instruction(cp, 0x28DC2, "bl", "#0x2b1e")
    require_instruction(cp, 0x28DCC, "b.w", "#0x6231e")

    # Ordinary control records go to HLC, which dispatches on the first copied
    # byte. The two special producers instead send to local task 12 (hmac).
    for address, op, operands in (
        (0x23412, 'movw', 'r1, #0x201'), (0x23416, 'bl', '#0x8260'), (0x2341a, 'str', 'r0, [sp, #0x14]'),
        (0x23490, 'movs', 'r1, #0xb'), (0x23492, 'add', 'r0, sp, #0x14'), (0x23494, 'bl', '#0x16d8'),
        (0x3b88, 'bl', '#0x12b8'), (0x3be6, 'sub.w', 'r5, r5, #0x200'), (0x3bea, 'subs', 'r5, #1'),
        (0x3bec, 'beq', '#0x3cd2'), (0x3cd4, 'bl', '#0x2f004'), (0x2f00e, 'ldrb', 'r0, [r0, #0x18]'),
        (0x2f018, 'sub.w', 'r0, r0, #4'), (0x2f020, 'tbb', '[pc, r0]'), (0x2f1ba, 'bl', '#0x3125c'),
    ):
        require_instruction(cp, address, op, operands)
    if 0x2f024 + 2 * cp[0x2f024 + 0x1a - 4] != 0x2f1b8:
        raise VerifyError('HLC control operation 0x1a dispatch changed')
    require_instruction(cp, 0x62320, "movs", "#0xc")
    require_instruction(cp, 0x62324, "bl", "#0x16d8")
    require_instruction(cp, 0x40c0, 'sub.w', 'r1, r1, #0x200')
    require_instruction(cp, 0x40c4, 'subs', 'r1, #0x1a')
    require_instruction(cp, 0x40c8, 'cmp', 'r1, #0x67')
    require_instruction(cp, 0x40ca, 'bne', '#0x4104')
    require_instruction(cp, 0x410c, 'bl', '#0xd54')

    # CP2 supplies exact CRC and bit-order tables used by base CP.
    crc8_off = 0x733D6CC8 - CP2_BASE
    crc16_off = 0x733D6DC8 - CP2_BASE
    bitrev_off = 0x733D73C8 - CP2_BASE
    if cp2[crc8_off : crc8_off + 256] != crc_table(8, 0x8C):
        raise VerifyError("CP2 CRC-8/MAXIM table changed")
    if cp2[crc16_off : crc16_off + 512] != crc_table(16, 0x8408):
        raise VerifyError("CP2 CRC-16/X25 table changed")
    if cp2[bitrev_off : bitrev_off + 256] != bit_reverse_table():
        raise VerifyError("CP2 bit-reversal table changed")

    return {
        "loaded_image_hashes": EXPECTED_HASHES,
        "loaded_checksum": loaded_checksum,
        "signed_plaintext_checksum": SIGNED_PLAINTEXT_CHECKSUM,
        "signed_checksum_matches": False,
        "tasks": tasks,
        "queue_20_object_slot": 0x20000D2C,
        "queue_19_object_slot": 0x20000D28,
        "message_id": 0x0905,
        "record_offset": 0x30,
        "record_stride": 0x10,
        "source_pointer_offset": 0,
        "source_length_offset": 4,
        "parser": 0x22518,
        "descriptor_stride": 0x10,
        "descriptor_pointer_offset": 0,
        "descriptor_cursor_offset": 4,
        "descriptor_length_offset": 8,
        "descriptor_type_offset": 0x0C,
        "descriptor_type_value": 14,
        "complete_sdu_first_fragment_offset": 0x04,
        "complete_sdu_dispatch_class_offset": 0x0D,
        "complete_sdu_channel_selector_offset": 0x0E,
        "complete_sdu_secondary_selector_offset": 0x0F,
        "complete_sdu_total_length_offset": 0x10,
        "complete_sdu_dispatch_targets": dispatch,
        "wlm_header_inspection": {'classes': [1, 6], 'services': [0, 1], 'configured_queues': [4, 5],
                                  'loan_queue': 0, 'header_result_gates_ipc_submit': False,
                                  'header_forms': ['4d', '5d', '6d'], 'sdu_length_assert_below': 16384,
                                  'pigeon_media_transform_identified': False},
        "fragment_length_offset": 0x04,
        "fragment_data_pointer_offset": 0x0C,
        "fragment_next_offset": 0x10,
        "fragment_index_offset": 0x34,
        "contiguous_sdu_handoff": 0x233D0,
        "contiguous_payload_offset": 0x18,
        "contiguous_sdu_limit": 0xEC,
        "sdu_type_11_producer": 0x28DA8,
        "sdu_type_12_producer": 0x28D80,
        "producer_sink": 0x6231E,
        "producer_destination_task_id": 12,
        "producer_destination_task": "hmac",
        "producer_dispatch_status": "default-release",
        "control_sdu_route": {"classes": [0, 14], "source_task": "mac_rx", "destination_task": "hlc",
                              "message_type": 0x0201, "operation_1a_handler": 0x3125c},
        "crc8_table": 0x733D6CC8,
        "crc16_table": 0x733D6DC8,
        "bit_reverse_table": 0x733D73C8,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--directory", type=Path, default=DEFAULT_DIR)
    parser.add_argument('--ipc', type=Path, help='also verify endpoint direction against the matching archived ipc.bin')
    args = parser.parse_args(argv)
    try:
        result = verify(args.directory)
        if args.ipc is not None:
            verify_ipc_directions(args.ipc)
    except (OSError, VerifyError, ValueError) as exc:
        parser.error(str(exc))
    print("verified deterministic G3 CP/CP2 loaded-image receive path")
    print('Complete SDU classes 1/6: services 0/1, configured queues 4/5, 4D/5D/6D header inspection')
    print(
        f"loaded checksum=0x{result['loaded_checksum']:08x}; "
        f"signed header=0x{result['signed_plaintext_checksum']:08x}; match=no"
    )
    for offset in sorted(result["tasks"]):
        task = result["tasks"][offset]
        print(
            f"task {task.name:7s} id={task.task_id:2d} entry=0x{task.entry:08x} "
            f"descriptor=0x{offset:05x}"
        )
    print(
        "queue-20 ID 0x0905: 16-byte records at +0x30 carry source "
        "pointer +0 and u16 length +4"
    )
    print(
        "parser 0x22518: optional bit reversal, bounded source walk, "
        "16-byte output descriptors"
    )
    print(
        "complete SDU: node +4 fragment chain, +0x0e channel selector, "
        "+0x10 total length; fragment +4 length, +0x0c data, +0x10 next"
    )
    print(
        "handoff 0x233d0: bounded contiguous copy to +0x18; payload types "
        "0x11/0x12 reach producers 0x28da8/0x28d80"
    )
    print(
        "producer sink 0x6231e: destination 12/hmac; 0x0205/0x0206 take "
        "the static default-release path, not AP/WLM"
    )
    print('Control SDU: mac_rx task 6 posts 0x0201 to hlc task 11; operation 0x1a reaches 0x3125c')
    print("complete-SDU classes 9..12: service 11 selects IPC queue 10; TB CRC and host export unresolved")
    if args.ipc is not None:
        print('Queues 4/5: after descriptor publication the conditional mailbox notice carries the queue ID in word 1')
        print('IPC profile: ring 10 points from Sparrow2 CP to Sparrow2 AP; no host USB endpoint identified')
    print("CP2 tables: CRC-8/MAXIM, CRC-16/X25, byte bit reversal verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
