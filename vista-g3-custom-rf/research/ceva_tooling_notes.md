# CEVA-X1643 / CEVA-XC4500 disassembly: tooling, encoding, and file analysis

Scope: cp_X164.bin (CEVA-X1643), cp_X450.bin and cp_X451.bin (CEVA-XC4500), in
/Users/sehrawe/Downloads/vista-g3/work/fw/. Read-only analysis. Web search engines
(Google, DDG) were bot-blocked, so sources are GitHub (gh search / API), the CEVA site and a
mirrored CEVA datasheet. Anything not directly verified is marked UNVERIFIED.

## 1. Tool options

Status key: CONFIRMED = a source shows it decodes this ISA family. NO = searched and nothing found.
UNVERIFIED = might work, not demonstrated.

| Tool | X1643 (CEVA-X) | XC4500 | Notes / how to get it |
|---|---|---|---|
| Lauterbach TRACE32 (t32mceva) | CONFIRMED for CEVA-X1622 (same family), run in demo mode | UNVERIFIED (see below) | Only practical decoder found. Details below. |
| CEVA ToolBox (vendor toolchain: LLVM C compiler, assembler, linker, simulator, `cevaxasmsrv`/`xNNNNdb` disassembler libs) | Yes (vendor tool) | Yes (vendor tool) | Licensed from CEVA only; not publicly downloadable. Newer T32 releases need its disassembler libs. |
| Ghidra | NO | NO | No CEVA-X/XC SLEIGH module found. Only TeakLite-SLEIGH exists (https://github.com/SachinVin/TeakLite-SLEIGH, 3DS DSP). TeakLite is a different, older ISA; do not use. |
| IDA Pro | NO | NO | No CEVA processor module or decompiler known. UNVERIFIED that none exists privately. |
| radare2 / rizin | NO | NO | No CEVA arch. |
| Binary Ninja | NO | NO | No public CEVA architecture plugin found. |
| GNU objdump / LLVM objdump | NO | NO | CEVA's compiler is an LLVM fork (FreeRTOS lists CEVA-XC4500 and CEVA-X1 as "LLVM" targets), but the fork is not public. |
| capstone (in .venv) | NO | NO | Confirmed no CEVA arch. |
| plutooo/cevamoo | NO | NO | TeakLite emulator prototype, https://github.com/plutooo/cevamoo. Wrong ISA. |

### TRACE32 details
- CEVA-X (X1622) disassembly works in the free Lauterbach demo. Evidence: fxsheep/seewa-eks
  uses `SYStem.CPU CEVA-X1622` and says "you don't need a license to run this script, just
  download the update package from their website and run it in demo mode, it will work as long
  as you do not touch its debugging/emulation features".
  https://github.com/fxsheep/seewa-eks/tree/main/info/t32_insn_bruteforce
  (scripts: asm_bruteforce_16.cmm, asm_bruteforce_32.cmm in that directory.)
- XC4500 is known to T32. A Qualcomm-style project script has CPUFAMILY "CEVA-X" tools named
  "CEVA-XC4500" (https://github.com/qishuaiwang/trace32-resource, file
  T32_scripts/CHIP_script/sys_debug/common/T32_project/Orca/Orca.cmm). That shows debug
  support. It does not show that the offline disassembler for XC4500 is built in.
- Key limitation from the TRACE32 manual (via https://github.com/createdbymax/x100vi, docs/trace32-package-inventory.md,
  quoting debugger_cevax.pdf p.11): starting with CEVA-ToolBox18, external CEVA disassembler
  libraries are normally required (cevaxasmsrv.dll + <cpu>db.dll on Windows,
  libcevaxasmsrv.so + lib<cpu>db.so on Linux, loaded via `APU.LOAD`). Only NeuPro/XM6
  keeps a built-in decoder. External libs are documented for Windows/Linux only, not macOS.
  Consequence: an older T32 build (pre-ToolBox18) likely has built-in CEVA-X1622 decoding
  (matches seewa-eks, which dates from ~2022 and used built-in). XC4500 offline decoding
  probably needs the external CEVA libs. UNVERIFIED.
- Offline T32 workflow (from x100vi/docs/trace32-offline-workflow.md, written for XM6 but generic):
  `SYStem.CPU <cpu>`, `SYStem.Mode NoDebug`, `Data.LOAD.Binary file VM:0x0`, then
  `PRinTer.EXPORT.ASCIIE out.txt` + `WinPrint.List.Asm VM:0x0--0xff`. `PBI=SIM` in config.

## 2. Encoding facts (public)

Sources: CEVA-X1620/1622 product note, https://roverbooksteel.narod.ru/tech/ceva/ceva-x1622_datasheet.pdf
(mirror; original ceva-dsp.com link on web.archive.org); seewa-eks insn_decoding README
https://github.com/fxsheep/seewa-eks/tree/main/info/insn_decoding.

- CEVA-X family = X1620/1622, 1640/1643, 1680 (single cluster, 2/4/8 MAC) and X3220..3280 (multi-cluster).
  X1643 belongs to the "1640" line, same ISA framework as the X1622 that T32 knows.
- Datasheet: "Variable instruction width (16 or 32-bit) and variable length of instruction packets";
  "Concurrent execution of up to 8 instructions in parallel"; all instructions predicable;
  byte-addressable data space; up to 4 GB address space; 9-stage pipeline.
- seewa-eks (empirical, from T32 brute force of X1622), halfword written MSB-first as in T32:
  - Instruction is 16 or 32 bits. Leftmost bit (bit 15 of first halfword) = 1 means 32-bit.
  - Second bit (bit 14) = 1 means "combine with next instruction in same cycle" (VLIW packet).
    Example: `DC80 0000 3CA0` = `SQ.dint || SQ.nop`.
  - Top 4 bits ~ execution-unit class: 0000 SC, 0001 A.S, 0010 A.L, 0011 SQ, 010x LS0,
    011x M0, 1000/1001 LS0, 101x LS1, 1100 LS0||SC, 1101 LS0+SC, 111x LS1||SC.
  - 0x3CA0 = `SQ.nop` (16-bit). 0x97B8 = `SC.in{b} @0x0,r0` (needs a 2nd halfword for operand).
  - The 16-bit and 32-bit operand fields are not documented; a 160 MB brute-force lookup
    table (insn_32_0x100.txt.xz) is the only reference. Author calls the encoding "a mess".
- Endianness: in our images, 0x3CA0 appears as bytes `a0 3c`, so the stream is little-endian
  16-bit halfwords. Note the 0x3Dxx class (SQ "VLIW slot combine") in the notes.
- XC4500: public CEVA page only says "nine-issue VLIW" for the newer XC21 and "up to 8-issue"-class
  marketing for XC; no public word-size/encoding spec. Our data shows XC4500 images share the
  same most-common halfword 0x3CA0 (7530 in X450, 2986 in X451), so the encoding is at least
  nop-compatible with CEVA-X. The simple X1622 packet rule (bit15 => 32-bit) does NOT hold up on X450
  (see 3 below), so XC4500 is a superset/variant. Treat XC4500 encoding as unknown.
- Unreliable: https://github.com/lovelytingy/Nokia-2660-RE docs/dsp-modem-subsystem.md names
  "CEVA-X1643" for a Unisoc modem, but it appears to be LLM-written; no decoder info. Ignore.

## 3. Analysis of our files

Container correction: every cp/dsp X164/X450/X451 image is a sequence of
32-byte records, not a flat memory image. Header words are
`type, payload_size, logical_address, 0, 0, 0, 0, 0`; a zeroed type-0 record
terminates the file. Type 1 is code-like and type 2 is data-like. Record type
is part of the address identity because low type-1 and type-2 ranges overlap.
Use `tools/ceva_record_container.py` and never add the `.ini` address to a raw
file offset. The `.ini` values are package metadata; their runtime loader
semantics remain open.

dsp_X164/X450/X451.bin (older 2019 package) use the same format and are useful
for typed, record-reassembled diffing.

Record boundaries supersede the old entropy cuts:
- X164 type 1 occupies raw container `0x0:0x55fe0` and reassembles into
  `0x0:0x2f560`, `0x11400000:0x11425ce0`, `0x12800000:0x128002c0`.
- X450 type 1 occupies raw container `0x0:0x2c300` and reassembles into
  `0x0:0x231c0`, `0x11900000:0x119087e0`, `0x12a00000:0x12a003a0`.
- X451 type 1 occupies raw container `0x0:0x1bd80` and reassembles into
  `0x0:0x16d80`, `0x11e00000:0x11e048c0`, `0x12c00000:0x12c003a0`.
- Type-2 records hold the former “tail islands,” strings, and confirmed tables.
  Raw entropy regions cannot be used as logical addresses or instruction ranges.
- NOT compressed or encrypted: zlib ratio 0.37 / 0.28 / 0.24 for the whole files; 0x3CA0 appears
  9878 / 7530 / 2986 times and clusters in the code regions (e.g. runs of 3CA0 3CA0 = nop padding);
  the high entropy of the X164 code (7.1) is normal for dense VLIW opcodes. Data islands are not
  smooth int16 (X450/X451 tails: mean |diff| > mean |x|), unresolved whether tables, compressed
  or scrambled. (cp_head.ini scramble_key is a firmware-container key, already stripped for these
  extracted modules since code is plaintext-looking.)
- Recognizable patterns, all three files: halfwords 0x3CA0 (SQ.nop), 0xF800, 0x9AA0, 0x3BFE/0x3BFF,
  0x3801-0x3805, 0x2280 before 0xF800 (865 times in X164). X164 and X450/451 share most
  top-12 halfwords, supporting a common ISA lineage.
- Useful anchors for later disassembly: X164 strings include DJI function/assert names
  ("DjiFrameTimerCreate", "DjiTimerAdj", "DjiRxDfeCfgIsr NULL PTR", "u8p_fft_int_bitmask_table",
  "(l1c.c)", "\pdschpayload.bin", "vector_in_case", "para_case"), i.e. leftover test-bench strings
  and symbol names. X450/X451 also contain strings and tables.
- Packet-parse test: parsing sequentially with seewa's rule (bit15 => 32-bit) from nop-run anchors,
  3CA0 lands on a parse boundary 83% of the time in X164 (baseline for boundaries ~65%): modest
  enrichment, consistent with the rule being roughly right for X1643. On X450 it lands on a
  boundary only 64% (baseline 82%) and X451 67% (68%): no enrichment, so the rule fails for XC4500
  or the sequential parse desyncs. This test is weak evidence, not proof.
- Alignment: 3CA0 occurs equally at 4-byte-aligned and 2 mod 4 offsets, so code is 2-byte aligned.
- capstone has no CEVA support (confirmed from its architecture list: no CEVA/TeakLite).

## 4. Ranked offline recommendation

1. Reassemble each image with `tools/ceva_record_container.py`. Load each type-1 logical segment
   at its header address as a separate range. Do not load the raw container or type-2 strings as
   instructions.
2. Treat the local X1622 zero-tail table only as a family-hint source for X164. It does not decode
   real second halfwords, XC4500 operands, packet boundaries, branch targets, or xrefs.
3. If an already-authorized local CEVA decoder becomes available, validate it on known nop/family
   candidates before using it. Any string/table reference must come from decoded operand evidence.
4. Use `tools/ceva_diff_map.py` for exact typed logical comparisons. The maps are piecewise and
   data-dominated across cores; do not infer one global delta or shared function from them.
5. Continue table analysis directly on type-2 logical segments. QPP, CRC16, and twiddle identities
   are data findings and do not identify their consumers.

Open items: runtime semantics of each typed logical space, complete X1643/XC4500 packet grammar,
and independently validated operand/xref decoding.
