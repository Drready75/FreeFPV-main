#!/usr/bin/env python3
"""Build an offline one-shot map of candidate Vista type-0x2004 producers."""
from __future__ import annotations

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
TOOL = Path("/Users/sehrawe/Downloads/vista-g3/ref/dji-firmware-tools/dji_imah_fwsig.py")
PYTHON = Path("/Users/sehrawe/Downloads/vista-g3/.venv/bin/python")
BASE = 0x10020000
RTOS_SHA256 = "a72090b106b95912f2c63cbda27efe31abf4a8685a17d9da94041a13cad5453b"
PARTITION_SIZE = 50_331_648
CAVE = 0x101969DC
CAVE_SIZE = 0x400
TRIGGER = 0xFFFC1200
TRIGGER_VALUE = 0xA5

# All sites begin with the same A32 instruction: movw r2, #0x2004.
# The probe preserves r3/r12, restores that instruction, and branches back.
SITES = (
    (0x100822B0, 0x21),
    (0x10082AD8, 0x22),
    (0x1009A9A8, 0x23),
    (0x101722A8, 0x24),
)
ORIGINAL = bytes.fromhex("042002e3")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def branch(source: int, destination: int) -> bytes:
    delta = destination - (source + 8)
    if delta % 4 or not -(1 << 23) <= delta // 4 < (1 << 23):
        raise ValueError("invalid A32 branch")
    return struct.pack("<I", 0xEA000000 | ((delta >> 2) & 0xFFFFFF))


def call(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def asm() -> str:
    lines = [".syntax unified", ".arm", ".text", ".global _start", f".equ TRIGGER, {TRIGGER:#x}", "_start:"]
    for index, (site, ack) in enumerate(SITES):
        lines.extend([
            f"stub_{index}:",
            "    push    {r3, r12}",
            "    ldr     r3, =TRIGGER",
            "    ldrb    r12, [r3]",
            f"    cmp     r12, #{TRIGGER_VALUE:#x}",
            f"    bne     restore_{index}",
            "    mov     r12, #0",
            "    strb    r12, [r3]",
            f"    mov     r12, #{ack:#x}",
            "    strb    r12, [r3, #1]",
            f"restore_{index}:",
            "    pop     {r3, r12}",
            "    movw    r2, #0x2004",
            f"    b       {site + 4:#x}",
        ])
    lines.append("    .ltorg")
    return "\n".join(lines) + "\n"


def main() -> int:
    output = ROOT / "work" / "vista-media-producer-probe-20261211T002200Z"
    if output.exists():
        raise SystemExit(f"output already exists: {output}")
    source = (CHUNKS_DIR / "cp_RTOS.bin").read_bytes()
    if hashlib.sha256(source).hexdigest() != RTOS_SHA256:
        raise SystemExit("unexpected source RTOS")
    output.mkdir(parents=True)
    for p in CHUNKS_DIR.glob("cp_*"):
        if p.suffix in {".bin", ".ini"} or p.name == "cp_head.ini":
            shutil.copy2(p, output / p.name)
    (output / "producer_probe.S").write_text(asm())
    obj, elf, raw = output / "probe.o", output / "probe.elf", output / "probe.bin"
    steps = [
        ["arm-none-eabi-as", "-march=armv7-a", "-o", str(obj), "producer_probe.S"],
        ["arm-none-eabi-ld", "-Ttext", hex(CAVE), "-e", "_start", "-o", str(elf), str(obj)],
        ["arm-none-eabi-objcopy", "-O", "binary", str(elf), str(raw)],
        ["arm-none-eabi-objdump", "-D", str(elf)],
    ]
    logs=[]
    for n,step in enumerate(steps):
        result=call(step,output)
        logs.append("$ "+" ".join(step)+"\n"+result.stdout)
        if result.returncode:
            (output/"build.log").write_text("\n\n".join(logs)); raise SystemExit("assembler/linker failed")
        if n==3: (output/"disassembly.txt").write_text(result.stdout)
    (output/"build.log").write_text("\n\n".join(logs))
    stub=raw.read_bytes()
    if not stub or len(stub)>CAVE_SIZE: raise SystemExit("invalid cave size")
    patched=bytearray(source)
    for index,(site,_ack) in enumerate(SITES):
        off=site-BASE
        if patched[off:off+4]!=ORIGINAL: raise SystemExit(f"unexpected instruction at {site:#x}")
        # Each stub is assembled consecutively. Find its symbol from objdump.
    # Fixed 48-byte stubs before a three-word literal pool.
    for index,(site,_ack) in enumerate(SITES):
        stub_addr=CAVE+index*48
        patched[site-BASE:site-BASE+4]=branch(site,stub_addr)
    cave_off=CAVE-BASE
    patched[cave_off:cave_off+len(stub)]=stub
    rtos=output/"cp_RTOS.bin"; rtos.write_bytes(patched)
    changed=[i for i,(a,b) in enumerate(zip(source,patched)) if a!=b]
    allowed=set(range(cave_off,cave_off+len(stub)))
    for site,_ in SITES: allowed.update(range(site-BASE,site-BASE+4))
    if any(i not in allowed for i in changed): raise SystemExit("unexpected RTOS delta")

    image=output/"cp.producer-probe.imah"
    result=call([str(PYTHON),str(TOOL),"-k","PRAK-2017-08","-k","TBIE-2018-07","-s","-m","cp","-i",str(image)],output)
    (output/"repack.log").write_text(result.stdout)
    if result.returncode==0 or "has no private part" not in result.stdout: raise SystemExit("unexpected signing result")
    stock=ORIGINAL_IMAH.read_bytes(); rebuilt=bytearray(image.read_bytes())
    h,s=struct.unpack_from("<II",stock,16)
    if (h,s)!=(512,256) or len(stock)!=len(rebuilt): raise SystemExit("unexpected imah layout")
    rebuilt[h:h+s]=stock[h:h+s]; image.write_bytes(rebuilt)
    partition=output/"cp.producer-probe.partition.bin"; partition.write_bytes(rebuilt+bytes(PARTITION_SIZE-len(rebuilt)))
    with tempfile.TemporaryDirectory(prefix="producer-verify-") as tmp:
        sig=Path(tmp)/"cp.sig";sig.write_bytes(rebuilt)
        verify=call([str(PYTHON),str(TOOL),"-vv","-f","-k","PRAK-2017-08","-k","TBIE-2018-07","-u","-i",str(sig)],Path(tmp))
        (output/"offline-verify.log").write_text(verify.stdout)
        if verify.returncode or "Encrypted data checksum" not in verify.stdout or "Decrypted chunks checksum" not in verify.stdout or "Un-signed 10 chunks" not in verify.stdout: raise SystemExit("checksum verification failed")
        if (Path(tmp)/"cp_RTOS.bin").read_bytes()!=patched: raise SystemExit("unpack mismatch")
    manifest={"trigger":hex(TRIGGER),"value":hex(TRIGGER_VALUE),"sites": [{"address":hex(site),"ack":hex(ack)} for site,ack in SITES],"stub_bytes":len(stub),"patched_partition_sha256":digest(partition),"patched_rtos_sha256":digest(rtos),"stock_partition_sha256":digest(ORIGINAL_PARTITION)}
    (output/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(output);print(json.dumps(manifest,indent=2));return 0
if __name__=="__main__": raise SystemExit(main())
