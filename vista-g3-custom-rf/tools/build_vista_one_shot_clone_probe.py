#!/usr/bin/env python3
"""Build an offline, one-shot Vista stock-media clone probe.

The probe is deliberately bounded:
- one AP-written shared-memory trigger value (0xA5)
- trigger cleared before any allocation or routing
- at most one cloned media node and at most 32 cloned fragment headers
- cloned source pointers reference the current, already-valid stock media object
- the stock topology-aware router receives the stock logical destination (0x93)
- no raw-RF, factory-TX, or power-control code is called

This program only writes a local CP image. Deployment is intentionally separate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STOCK_DIR = ROOT / "work" / "vista-stock-cp-20261211T041542Z"
CHUNKS_DIR = STOCK_DIR / "key-check" / "TBIE-2018-07"
ORIGINAL_IMAH = STOCK_DIR / "cp.installed.imah"
ORIGINAL_PARTITION = STOCK_DIR / "cp.partition.bin"
FIRMWARE_TOOL = Path("/Users/sehrawe/Downloads/vista-g3/ref/dji-firmware-tools/dji_imah_fwsig.py")
PYTHON = Path("/Users/sehrawe/Downloads/vista-g3/.venv/bin/python")

BASE = 0x10020000
EXPECTED_RTOS_SHA256 = "a72090b106b95912f2c63cbda27efe31abf4a8685a17d9da94041a13cad5453b"
EXPECTED_PARTITION_SHA256 = "8d07e63c1be3c237e99753d7f22507dfd3f8edc0038a02b72eed014c50d286a4"

# The hook runs after MAC_MEDIA_TX has accepted a type-0x2004 message and loaded
# r4 with its non-null media node. It must reproduce the overwritten CMP before
# resuming at TASK_RESUME.
HOOK_ADDR = 0x1002D1F8
TASK_RESUME = 0x1002D1FC
HOOK_ORIGINAL = bytes.fromhex("000054e3")  # cmp r4, #0 in little-endian A32

# This lies in a H.264 decoder test-command string block, not executable code.
# The probe occupies at most 0x400 bytes, preserving all later RTOS contents.
CAVE_ADDR = 0x101969DC
CAVE_SIZE = 0x400

# AP and CP both see this shared RAM. 0x1200..0x120f were sampled twice while
# linked and were all zero. Trigger 0xA5 is consumed once and immediately reset.
TRIGGER_ADDR = 0xFFFC1200
ACK_ADDR = TRIGGER_ADDR + 1
TRIGGER_VALUE = 0xA5

OBJ_ALLOC = 0x1017A2E0
NODE_RELEASE = 0x1007A098
MESSAGE_ALLOC = 0x1017AA44
STOCK_ROUTER = 0x1005CB70
ROUTER_DESTINATION = 0x93


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def a32_branch(source: int, destination: int) -> bytes:
    """Return a little-endian unconditional A32 B instruction."""
    displacement = destination - (source + 8)
    if displacement % 4:
        raise ValueError("unaligned A32 branch destination")
    immediate = displacement >> 2
    if not -(1 << 23) <= immediate < (1 << 23):
        raise ValueError("A32 branch target outside ±32 MiB")
    instruction = 0xEA000000 | (immediate & 0x00FFFFFF)
    return struct.pack("<I", instruction)


def run(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )


def assembly() -> str:
    return f""".syntax unified
.arm
.text
.global _start

.equ TRIGGER_ADDR, {TRIGGER_ADDR:#x}
.equ ACK_ADDR, {ACK_ADDR:#x}
.equ OBJ_ALLOC, {OBJ_ALLOC:#x}
.equ NODE_RELEASE, {NODE_RELEASE:#x}
.equ MESSAGE_ALLOC, {MESSAGE_ALLOC:#x}
.equ STOCK_ROUTER, {STOCK_ROUTER:#x}
.equ TASK_RESUME, {TASK_RESUME:#x}

_start:
    /* Preserve every caller-visible register. The overwritten CMP is restored
       at resume so the original BEQ retains its stock condition. */
    push    {{r0-r12, lr}}
    ldr     r0, =TRIGGER_ADDR
    ldrb    r1, [r0]
    cmp     r1, #{TRIGGER_VALUE:#x}
    bne     hook_resume
    mov     r1, #0
    strb    r1, [r0]           /* consume trigger before side effects */
    mov     r1, #0x10
    strb    r1, [r0, #1]       /* acknowledged: cloning started */
    bl      clone_current_media
    ldr     r1, =ACK_ADDR
    strb    r0, [r1]           /* terminal result, one byte */

hook_resume:
    pop     {{r0-r12, lr}}
    cmp     r4, #0              /* original instruction at {HOOK_ADDR:#x} */
    b       TASK_RESUME

/*
 * Clone the currently accepted stock node and its fragment headers. Source
 * pointers are intentionally not copied: the cloned headers refer to the same
 * current stock source buffers. MAC_MEDIA_TX releases only cloned headers and
 * the cloned node, not source buffers. This routine bounds the chain at 32.
 *
 * Result in r0:
 *   0x11 queued through stock router
 *   0xe1 invalid source node
 *   0xe2 node allocation failed
 *   0xe3 fragment allocation failed or count bound reached
 *   0xe4 message allocation failed
 */
clone_current_media:
    push    {{r4-r11, r12, lr}}
    mov     r6, r4
    ldr     r0, [r6, #0x0c]
    cmp     r0, #8
    blo     clone_invalid
    ldr     r1, =0x000fffe0
    cmp     r0, r1
    bhi     clone_invalid
    ldr     r8, [r6, #4]
    cmp     r8, #0
    beq     clone_invalid

    mov     r0, #1
    mov     r1, #0x24
    bl      OBJ_ALLOC
    cmp     r0, #0
    beq     clone_node_alloc_failed
    mov     r7, r0
    mov     r0, #0
    str     r0, [r7]           /* no inherited node linkage */
    str     r0, [r7, #4]       /* safe cleanup before first clone */

    /* Copy node fields +0x08..+0x20, retaining the live stream class, total
       length, sequence and stock media metadata. +0x04 is replaced below. */
    mov     r1, #8
node_copy_loop:
    ldr     r2, [r6, r1]
    str     r2, [r7, r1]
    add     r1, r1, #4
    cmp     r1, #0x24
    blo     node_copy_loop

    mov     r9, #0             /* cloned first fragment */
    mov     r10, #0            /* cloned previous fragment */
    mov     r11, #0            /* cloned fragment count */

fragment_loop:
    cmp     r8, #0
    beq     fragments_done
    cmp     r11, #32
    bhs     clone_fragment_failed
    mov     r0, #1
    mov     r1, #0x2c
    bl      OBJ_ALLOC
    cmp     r0, #0
    beq     clone_fragment_failed
    mov     r5, r0

    /* Clone the complete 0x2c-byte stock fragment header. Its source pointer,
       length and stock metadata stay exact; only next linkage is reconstructed. */
    mov     r1, #0
fragment_copy_loop:
    ldr     r2, [r8, r1]
    str     r2, [r5, r1]
    add     r1, r1, #4
    cmp     r1, #0x2c
    blo     fragment_copy_loop
    mov     r0, #0
    str     r0, [r5, #0x28]
    cmp     r10, #0
    strne   r5, [r10, #0x28]
    moveq   r9, r5
    mov     r10, r5
    str     r9, [r7, #4]       /* keeps failure cleanup safe */
    ldr     r8, [r8, #0x28]
    add     r11, r11, #1
    b       fragment_loop

fragments_done:
    cmp     r9, #0
    beq     clone_fragment_failed

    mov     r0, #1
    mov     r1, #0x1c
    movw    r2, #0x2004
    bl      MESSAGE_ALLOC
    cmp     r0, #0
    beq     clone_message_alloc_failed
    mov     r5, r0

    /* At this point: task SP + 0x30 is the original visible message. The outer
       hook pushed 0x38 bytes and this function pushed 0x28 bytes: +0x90. */
    ldr     r6, [sp, #0x90]
    mov     r1, #0
message_copy_loop:
    ldr     r2, [r6, r1]
    str     r2, [r5, r1]
    add     r1, r1, #4
    cmp     r1, #0x1c
    blo     message_copy_loop
    str     r7, [r5, #0x18]

    /* Route exactly as stock type-0x2004 producers do. The router owns or
       releases the message on every route outcome. */
    sub     sp, sp, #8
    str     r5, [sp]
    mov     r1, #{ROUTER_DESTINATION:#x}
    mov     r0, sp
    bl      STOCK_ROUTER
    add     sp, sp, #8
    mov     r0, #0x11
    b       clone_exit

clone_message_alloc_failed:
    mov     r0, r7
    bl      NODE_RELEASE
    mov     r0, #0xe4
    b       clone_exit

clone_fragment_failed:
    mov     r0, r7
    bl      NODE_RELEASE
    mov     r0, #0xe3
    b       clone_exit

clone_node_alloc_failed:
    mov     r0, #0xe2
    b       clone_exit

clone_invalid:
    mov     r0, #0xe1

clone_exit:
    pop     {{r4-r11, r12, pc}}
    .ltorg
"""


def copy_chunk_set(output: Path) -> None:
    for path in CHUNKS_DIR.glob("cp_*"):
        if path.suffix in {".bin", ".ini"} or path.name == "cp_head.ini":
            shutil.copy2(path, output / path.name)


def build(output: Path) -> dict[str, object]:
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"output exists: {output}")
    if sha256(ORIGINAL_PARTITION) != EXPECTED_PARTITION_SHA256:
        raise ValueError("stock partition hash changed")
    source_rtos = CHUNKS_DIR / "cp_RTOS.bin"
    if sha256(source_rtos) != EXPECTED_RTOS_SHA256:
        raise ValueError("stock RTOS hash changed")

    source = source_rtos.read_bytes()
    hook_offset = HOOK_ADDR - BASE
    cave_offset = CAVE_ADDR - BASE
    if source[hook_offset : hook_offset + 4] != HOOK_ORIGINAL:
        raise ValueError("unexpected hook instruction")
    if cave_offset < 0 or cave_offset + CAVE_SIZE > len(source):
        raise ValueError("code cave outside RTOS")

    output.mkdir(parents=True)
    copy_chunk_set(output)
    (output / "one_shot_clone_probe.S").write_text(assembly())
    asm_object = output / "one_shot_clone_probe.o"
    elf = output / "one_shot_clone_probe.elf"
    binary = output / "one_shot_clone_probe.bin"
    commands = [
        ["arm-none-eabi-as", "-march=armv7-a", "-o", str(asm_object), "one_shot_clone_probe.S"],
        ["arm-none-eabi-ld", "-Ttext", hex(CAVE_ADDR), "-e", "_start", "-o", str(elf), str(asm_object)],
        ["arm-none-eabi-objcopy", "-O", "binary", str(elf), str(binary)],
        ["arm-none-eabi-objdump", "-D", str(elf)],
    ]
    logs: list[str] = []
    for index, command in enumerate(commands):
        result = run(command, cwd=output)
        logs.append("$ " + " ".join(command) + "\n" + result.stdout)
        if result.returncode:
            (output / "build.log").write_text("\n\n".join(logs))
            raise RuntimeError(f"command failed: {' '.join(command)}")
        if index == 3:
            (output / "disassembly.txt").write_text(result.stdout)
    (output / "build.log").write_text("\n\n".join(logs))

    stub = binary.read_bytes()
    if not stub or len(stub) > CAVE_SIZE:
        raise ValueError(f"stub size {len(stub)} exceeds cave {CAVE_SIZE}")
    patched = bytearray(source)
    patched[hook_offset : hook_offset + 4] = a32_branch(HOOK_ADDR, CAVE_ADDR)
    patched[cave_offset : cave_offset + len(stub)] = stub
    patched_rtos = output / "cp_RTOS.bin"
    patched_rtos.write_bytes(patched)

    # Ensure only the intended hook and cave bytes differ from stock RTOS.
    outside = [
        offset
        for offset, (before, after) in enumerate(zip(source, patched))
        if before != after
        and not (hook_offset <= offset < hook_offset + 4)
        and not (cave_offset <= offset < cave_offset + len(stub))
    ]
    if outside:
        raise ValueError(f"unexpected RTOS changes outside hook/cave: {outside[:8]}")

    rebuilt = output / "cp.one-shot-clone.imah"
    sign = run(
        [
            str(PYTHON), str(FIRMWARE_TOOL), "-k", "PRAK-2017-08", "-k", "TBIE-2018-07",
            "-s", "-m", "cp", "-i", str(rebuilt),
        ],
        cwd=output,
    )
    (output / "repack.log").write_text(sign.stdout)
    if sign.returncode == 0 or "has no private part" not in sign.stdout:
        raise RuntimeError("expected public-key-only signer result was not observed")

    stock_imah = ORIGINAL_IMAH.read_bytes()
    candidate = bytearray(rebuilt.read_bytes())
    header_size, signature_size = struct.unpack_from("<II", stock_imah, 16)
    if (header_size, signature_size) != (512, 256) or len(candidate) != len(stock_imah):
        raise ValueError("unexpected IM*H layout")
    candidate[header_size : header_size + signature_size] = stock_imah[
        header_size : header_size + signature_size
    ]
    rebuilt.write_bytes(candidate)

    partition_size = ORIGINAL_PARTITION.stat().st_size
    partition = output / "cp.one-shot-clone.partition.bin"
    partition.write_bytes(candidate + bytes(partition_size - len(candidate)))

    with tempfile.TemporaryDirectory(prefix="vista-one-shot-verify-") as temp:
        temp_path = Path(temp)
        sig = temp_path / "cp.sig"
        sig.write_bytes(candidate)
        verify = run(
            [
                str(PYTHON), str(FIRMWARE_TOOL), "-vv", "-f", "-k", "PRAK-2017-08",
                "-k", "TBIE-2018-07", "-u", "-i", str(sig),
            ],
            cwd=temp_path,
        )
        (output / "offline-verify.log").write_text(verify.stdout)
        required = (
            "Image file head signature verification failed",
            "Encrypted data checksum",
            "matches.",
            "Decrypted chunks checksum",
            "Un-signed 10 chunks",
        )
        if verify.returncode != 0 or not all(token in verify.stdout for token in required):
            raise RuntimeError("offline checksum verification did not pass as expected")
        recovered = temp_path / "cp_RTOS.bin"
        if recovered.read_bytes() != patched:
            raise ValueError("recovered RTOS differs from patched RTOS")

    manifest: dict[str, object] = {
        "purpose": "one-shot clone of one currently-valid stock Vista media object",
        "rf_behavior_changed": "only one duplicated stock media object after explicit trigger",
        "power_setting_changed": False,
        "factory_tx_used": False,
        "raw_waveform_used": False,
        "trigger": {
            "address": hex(TRIGGER_ADDR),
            "value": hex(TRIGGER_VALUE),
            "clear_before_allocation": True,
            "ack_address": hex(ACK_ADDR),
            "ack_success": hex(0x11),
            "ack_failures": {"invalid": hex(0xE1), "node_alloc": hex(0xE2), "fragment": hex(0xE3), "message_alloc": hex(0xE4)},
        },
        "hook": {"address": hex(HOOK_ADDR), "resume": hex(TASK_RESUME), "original": HOOK_ORIGINAL.hex(), "replacement": patched[hook_offset:hook_offset + 4].hex()},
        "cave": {"address": hex(CAVE_ADDR), "reserved_bytes": CAVE_SIZE, "stub_bytes": len(stub), "original_sha256": hashlib.sha256(source[cave_offset:cave_offset+CAVE_SIZE]).hexdigest()},
        "object_contract": {"node_size": 0x24, "fragment_size": 0x2C, "message_size": 0x1C, "message_type": hex(0x2004), "router_destination": hex(ROUTER_DESTINATION), "fragment_cap": 32},
        "stock_partition_sha256": sha256(ORIGINAL_PARTITION),
        "patched_rtos_sha256": sha256(patched_rtos),
        "patched_imah_sha256": sha256(rebuilt),
        "patched_partition_sha256": sha256(partition),
        "imah_size": len(candidate),
        "partition_size": partition_size,
        "signature_status": "stock signature intentionally retained; checksum-valid but mismatched for modified signed header",
        "deployment_rule": "write active cp only, modem reboot only, observe once, then restore exact stock cp before a device power cycle",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, help="new local output directory")
    args = parser.parse_args()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.output or ROOT / "work" / f"vista-one-shot-clone-{stamp}"
    try:
        manifest = build(output)
    except (OSError, RuntimeError, ValueError, FileExistsError) as exc:
        parser.error(str(exc))
    print(output)
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
