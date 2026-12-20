# CEVA DSP reverse-engineering handoff — DJI "P1" (Pigeon) coprocessor

Target: locate, in the P1 DSP binaries, (a) the downlink reference-sequence (DMRS / Zadoff-Chu /
pilot) generator and (b) the data-scrambler `c_init`, to build a demodulator for the
customized-LTE SC-FDMA downlink.

Scope of THIS document: static analysis + a prioritized plan for someone with the CEVA toolchain
(CEVA ToolBox / Lauterbach TRACE32), which is NOT on this machine. Offline only; no device was
touched. Confidence tags: **[CONFIRMED]** = verified against the firmware bytes or a known
standard in this pass; **[LIKELY]** = strong inference; **[GUESS]** = speculation.

Files analyzed (all under `/Users/sehrawe/Downloads/vista-g3/work/fw/`):
`cp_X450.bin`, `cp_X451.bin`, `cp_X164.bin`, `cp_RTOS.bin`, plus the per-chunk `.ini` headers and
the older 2019 `dsp_X164/X450/X451.bin` sibling set.

Companion notes (prior passes, consistent with this one):
`research/ceva_tooling_notes.md` (toolchain + ISA), `research/dmrs_cellid_notes.md` (DMRS/cell-ID/
scrambler — all firmware searches negative), `research/fec_deframe_notes.md` (turbo/TBS/CRC/AES).

---

## 1. Core / ISA per blob, endianness, word size

Identification comes from (a) the DJI firmware-signer module names in `cp_head.ini`
(`modules=RTOS M0IM X164 X450 X451 SHRI BIN1 BIN2 BIN3 BIN4`), (b) the per-chunk `.ini` ids, and
(c) byte-level structure. Prior web research (findings.md: fpv-wtf/wtfos hardware wiki) states the
P1/Pigeon SoC = ARM + CEVA XC4500 / X1643 DSPs; the module naming follows that.

| Blob | Core / ISA | Toolchain | Endian | Word / inst | Confidence |
|---|---|---|---|---|---|
| `cp_X164.bin` | **CEVA-X1643** (CEVA-X "1640" line) | CEVA ToolBox X1643; T32 `SYStem.CPU CEVA-X1622` as oracle | little-endian 16-bit halfwords | 16/32-bit variable VLIW packets | [LIKELY core / CONFIRMED endian] |
| `cp_X450.bin` | **CEVA-XC4500**, core 0 | CEVA ToolBox XC4500 | little-endian 16-bit halfwords | 16/32-bit variable VLIW; XC superset | [LIKELY core / CONFIRMED endian] |
| `cp_X451.bin` | **CEVA-XC4500**, core 1 | CEVA ToolBox XC4500 | little-endian 16-bit halfwords | 16/32-bit variable VLIW; XC superset | [LIKELY core / CONFIRMED endian] |
| `cp_RTOS.bin` | **ARM A32 (ARMv7-A)** RTOS | any ARM disassembler | little-endian | 32-bit ARM (A32, not Thumb) | [CONFIRMED] |

Evidence:
- **Endianness [CONFIRMED]:** the CEVA nop halfword `0x3CA0` (SQ.nop, from seewa-eks X1622 brute
  force) appears as bytes `a0 3c` throughout all three CEVA blobs → little-endian 16-bit stream.
  `0x3CA0` occurs 9878 / 7530 / 2986 times in X164 / X450 / X451 and clusters as nop padding.
- **CEVA-X vs XC split [LIKELY]:** X164/X450/X451 share their top halfword frequencies (common ISA
  lineage), but the X1622 packet rule "bit15 of first halfword ⇒ 32-bit" holds ~83% on X164 and
  fails on X450/X451 (64–67%, at baseline) → X164 is the plain CEVA-X; XC4500 is a superset/variant.
  The `.ini` ids (`X164`, `X450`, `X451`) and module list make the core assignment; "X164"=X1643,
  "X450"/"X451"=the two XC4500 cores. Treat exact XC4500 instruction encoding as **unknown** until
  T32/ToolBox decodes it.
- **RTOS = ARM A32 [CONFIRMED]:** `cp_RTOS.bin` offset 0 = `1c 02 9f e5 77 17 07 e3 00 10 80 e5 …`
  = ARM `ldr r0,[pc,#0x21c]`, `movt`-style `e3` data-processing, `03 f0 2f e1` (`msr`) — a classic
  ARM32 little-endian reset/init sequence. Not Thumb. Cross-reference core only (per task).

**CEVA blob container [CONFIRMED]:** every X164/X450/X451 cp and dsp image is a sequence of
32-byte headers plus payloads. Each header is eight little-endian u32 words:
`record_type, payload_size, logical_address, 0, 0, 0, 0, 0`. A zeroed type-0 header terminates
the file. Type 1 is code-like and type 2 holds initialized data/tables/strings. Low type-1 and
type-2 ranges overlap, so record type is part of the logical address identity. The old “single
0x1000-byte header” interpretation decoded the first type-1 record header and its payload as one
flat image. `cp_head.ini scramble_key` is unrelated package metadata; these extracted modules are
plaintext.

---

## 2. Corrected CEVA logical-address model

The signer `.ini` values remain package metadata:

| id | `.ini` address | File size | Core |
|---|---:|---:|---|
| RTOS | `0x10020000` | 1,809,668 | ARM A32 |
| M0IM | `0x0fffc000` | 7,708 | Cortex-M0 image |
| X164 | `0x12804000` | 717,216 | CEVA-X1643 |
| X450 | `0x12a04000` | 546,656 | CEVA-XC4500 #0 |
| X451 | `0x12c04000` | 488,608 | CEVA-XC4500 #1 |

For RTOS, the flat rule remains independently supported. It does **not** carry over to the CEVA
containers. CEVA payload addresses come from each record header, and one file has multiple typed
logical ranges. No `ini_address + raw_file_offset` rule exists. The prior claim that the `.ini`
value was an authoritative flat CEVA load base, plus the mapped-vs-stripped one-header caveat, is
withdrawn. Exact runtime address-space semantics still require loader documentation, but the typed
record address is the strongest local static address.

The cp XC4500 ranges needed for this handoff are:

```text
X450 type 1: 0x00000000:0x000231c0, 0x11900000:0x119087e0,
             0x12a00000:0x12a003a0
X450 type 2: 0x00000000:0x000006e0, 0x00012000:0x0002bf40,
             0x0007f000:0x0007f020, 0x11a84e40:0x11ab3960,
             0x11ab4940:0x11ac4000, 0x11dff000:0x11dff0a0
X451 type 1: 0x00000000:0x00016d80, 0x11e00000:0x11e048c0,
             0x12c00000:0x12c003a0
X451 type 2: 0x00000000:0x00000780, 0x0000a000:0x00026000,
             0x0007f000:0x0007f020, 0x11f84e40:0x11fb3e00,
             0x11fb5000:0x11fc4340, 0x12200000:0x122000a0
```

Use `tools/ceva_record_container.py` to reassemble payloads and
`tools/ceva_diff_map.py --show-ranges` to reproduce all cp/dsp ranges. Never feed record headers or
type-2 strings to a disassembler.

---

## 3. Data-table signature findings

Method validated by positive controls: the same byte-pattern search that finds the calibration
tables below at their exact known offsets returns **empty** for the ZC/prime/Gold signatures — so
those negatives are meaningful, not a broken search.

### 3.1 Positive controls (calibration — the search works) [CONFIRMED]

- **LTE turbo QPP interleaver, typed logical data addresses:**
  - X451 type 2 `0x0000c150` — 32×u16 sub-block interleaver column permutation
    `{0,16,8,24,4,20,12,28,2,18,…,31}` (36.212 Table 5.1.4-1).
  - X451 type 2 `0x0000c190 / 0x0000c308 / 0x0000c480` — 188×u16 K/f1/f2 tables.
    K is the byte-exact LTE 36.212 list and every triple yields a valid QPP permutation.
  - Exact reassembled copies: X451 type 2 `0x0000ac84 / 0x0000adfc / 0x0000af74` and X164
    type 2 `0x00002864 / 0x000029dc / 0x00002b54`. The former “spliced 16-entry blobs” were
    32-byte record headers accidentally read as table data.
- **LTE TBS table, `cp_RTOS.bin`:** 3 bandwidth rows × 29×u32 LE at raw `0x166710 / 0x166784 /
  0x1667f8`; rows end `18336 / 36696 / 75376` (75376 = LTE max TBS).
- **CRC16-CCITT (0x1021) 256-entry table:** X451 type 2 `0x0002188c`, first nonzero at
  `0x00021890`.
- **FFT twiddle / CORDIC table, X450:** type 2 `0x0002a000:0x0002b000` is 1024 complex int16,
  constant modulus 32767 with linear phase, decisively not Zadoff-Chu.

### 3.2 Target signatures — reference-sequence & scrambler (ALL NEGATIVE in data) [CONFIRMED absence]

Searched all four images, u8/u16/u32, LE and BE, with sign/offset variants:

- **Zadoff-Chu root tables / prime-length constants:** the LTE short-sequence prime list
  `{31,47,59,71,89,107,113,139,…}` (used for `N_zc`) — first-6 u16 pattern **not present** in any
  blob. `N_zc=839` and `139` appear only as incidental scattered u16 values (e.g. 839 → 0/9/1
  times in X164/X450/X451; 139 → 25/22/19 times), never as a table or paired with neighbors. No
  quadratic-phase (ZC) complex table anywhere (see twiddle result above).
- **LTE 36.211 DMRS short base-sequence table** (Table 5.5.1.2-1, u=0 row
  `-1 1 3 -3 3 3 1 1 3 1 -3 3`, u=1 row): searched int8/16/32 LE/BE, ±offset — **not present**.
- **The 30 group φ() definitions (u=0..29):** not present as a table.
- **Gold/PN scrambler `c_init`:** the length-31 Gold x1 sequence (bit-packed, all 8 shifts, plain/
  inverted, from n=0 and n=1600), the post-Nc=1600 register state (`0x5e485840` / `0x010d093d`),
  and `Nc=1600` immediates (`#0x640`) near shift-by-13/14 — **none found**. `0x640` as u32 LE
  occurs 0 times in RTOS.

**Interpretation [LIMITED]:** the searched DMRS/ZC/Gold signatures were not found as stored
data. That negative result leaves CEVA-code construction, different data representations, and
hardware generation open. It does not locate a generator, identify an instruction immediate, or
establish a BRP xref. The confirmed K/QPP/TBS/CRC16/twiddle tables remain positive controls for
the search method.

### 3.3 Corrected string-data anchors

These are type-2 data addresses, not code locations or established xrefs:

- X450: `Not Support DL 5M Sync!` `0x11ab32ec`; `invalid rs type` `0x11ab33f8`;
  `DL RxChEst runs longer than 1.2ms` `0x11ab3538`.
- X164: `SYNC_PROC_DL` `0x1164bfe0`; `P_HLC_L1C_CELL_SEARCH_REQ error` `0x1164f0e8`;
  first `DdTxBrpDescCfg` `0x1164c93c`; first `DdTxBrpRegCfg` `0x1164c9d4`.
- X451: first `DdTxBrpDescCfg` `0x11fb373c`; first `DdTxBrpRegCfg` `0x11fb37d4`.

The X164/X451 BRP diagnostic block is byte-identical for 490 bytes at type 2
`0x1164c894:0x1164ca7e` and `0x11fb3694:0x11fb387e`. This supplies semantic vocabulary only.
No local evidence identifies an instruction that references any string, a BRP descriptor field,
or a `c_init` write.

---

## 4. Prioritized future disassembly searches

A future CEVA decoder must load only reassembled type-1 ranges. The addresses below are typed
logical **data targets** for a reference search; they are not decoded code addresses. No caller or
xref is currently established.

**P1 — X450 references to RxChEst/reference-signal strings.** [highest payoff]
Search X450 type-1 ranges for independently decoded references to type-2 `0x11ab33f8`
(`invalid rs type`), `0x11ab3538` (DL RxChEst timeout), and `0x11ab32ec` (DL 5M sync). If a valid
xref is found, its containing decoded routine may identify the RS selector or DMRS consumer. The
strings alone do not prove that relationship.

**P2 — X164/X451 references to the BRP diagnostic block.**
Search X164 type-1 ranges for references to type-2 `0x1164c894:0x1164ca7e` and X451 type-1
ranges for references to `0x11fb3694:0x11fb387e`. The current direct-constant search is negative
and no descriptor field, scrambler formula, caller, or instruction operand has been recovered.

**P3 — X164 references to sync/cell-search labels.**
Search X164 type-1 ranges for independently decoded references to type-2 `0x1164bfe0`
(`SYNC_PROC_DL`) and `0x1164f0e8` (cell-search error). Any per-link ID interpretation remains a
hypothesis until a valid xref and surrounding operands are decoded.

**P4 — X450 consumers of the twiddle table.** [supporting]
The confirmed table is type 2 `0x0002a000:0x0002b000`. Locate a consumer only through valid
XC4500 operand decoding; proximity and exact byte matches do not establish a consumer.

**P5 — cross-reference only, `cp_RTOS.bin` (ARM A32).**
The ARM flat-image findings are separate from this CEVA correction. Keep their existing ARM
addresses, but do not transfer the CEVA container assumptions to RTOS.

### Quick-reference target table

| Pri | Blob | Typed logical data target | Hook | Current evidence |
|---|---|---|---|---|
| P1 | X450 | type 2 `0x11ab33f8 / 0x11ab3538 / 0x11ab32ec` | RS/RxChEst/sync strings | strings only; no xref |
| P2 | X164 / X451 | type 2 `0x1164c894:0x1164ca7e / 0x11fb3694:0x11fb387e` | BRP block | exact data bridge; no xref |
| P3 | X164 | type 2 `0x1164bfe0 / 0x1164f0e8` | sync/cell-search strings | strings only; no xref |
| P4 | X450 | type 2 `0x0002a000:0x0002b000` | FFT twiddle table | confirmed table; consumer unknown |
| P5 | RTOS | raw/ARM targets unchanged | TBS/AES/tee_hdr | separate ARM analysis |

---

## 5. Honest status

- **What is not recovered:** no CEVA instruction/operand decode, string xref, BRP descriptor
  field, scrambler formula, or DMRS generator. Negative data-signature searches do not prove where
  those mechanisms execute.
- **What is established:** typed code/data ranges, corrected logical data addresses, clean QPP
  table copies, the 490-byte BRP data bridge, and exact byte maps after record reassembly.
- **Blocker:** a validated CEVA decoder is still required for any code-level claim. Load only
  type-1 logical ranges and validate operands before naming callers or references.
- **Address caveat:** `.ini` addresses are package metadata, not flat CEVA payload bases. Use the
  record type plus record logical address for static work; runtime semantics remain open.
