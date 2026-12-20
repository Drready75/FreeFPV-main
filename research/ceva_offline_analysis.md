# Offline CEVA analysis: corrected record containers and packet evidence

## Scope

This pass used only local files:

- `work/fw/cp_X164.bin`
- `work/fw/cp_X450.bin`
- `work/fw/cp_X451.bin`
- the corresponding local `dsp_X164/X450/X451.bin` release siblings
- `external/seewa-eks/info/t32_insn_bruteforce/*`
- `external/seewa-eks/info/insn_decoding/*`
- `tools/ceva_record_container.py`
- `tools/x164_packet_explorer.py`
- `tools/ceva_diff_map.py`
- the existing research notes

No device, network, internal service, secret, or downloaded tool was used. The
analyzed cp images and SHA-256 hashes are:

```text
cp_X164.bin  0x0af1a0  183a1e0df22d05f0f6f76edcb8e0b7a40f74d09cb4413ff2bd37dde95eb58b73
cp_X450.bin  0x085760  a8a0749c82ecd981a3a527e0c18bf9cd88988d21ac8e69a2cf8902ba9264c62f
cp_X451.bin  0x0774a0  b02b18a9be2865cc47e1533fab5cecafdbadadf8d3a4d503d6b6c25393acf958
```

## Corrected result

All three `cp_X164.bin`, `cp_X450.bin`, and `cp_X451.bin` files are **not
flat instruction images**. They use the same deterministic record container.
Every nonterminal record has a 32-byte header followed by its payload. The
first three little-endian words are:

```text
record type, payload byte count, logical/destination address
```

The remaining five header words are zero in every record. A final type-0,
zero-length record terminates the image.

This changes the useful static route in two ways:

1. record headers must be removed before comparing or decoding logical memory;
2. the header address, not `signer_base + raw_file_offset`, identifies a
   payload byte's logical address.

The public seewa-eks data also does not justify the old packet walker. Its
lookup text is TRACE32 output with all memory after the selected first
halfword left zero. It is a **zero-tail exemplar**, not a decode of the real
second halfword in this firmware.

The strongest BRP result remains diagnostic data, not an executable xref. Once
record headers are removed, the shared X164/X451 BRP block is larger and has
stable logical addresses:

```text
X164  0x1164c894:0x1164ca7e
X451  0x11fb3694:0x11fb387e
length 0x1ea (490) bytes, byte-identical
```

It establishes a shared BRP API vocabulary and error ordering. It does not
identify callers, instruction operands, a scrambler seed, or `c_init`.

## X164 record layout and code/data boundary

The parser in `tools/x164_packet_explorer.py` consumes the whole file exactly:

| Record class | Count | Raw file range | Payload bytes | Evidence-based interpretation |
|---|---:|---:|---:|---|
| type 1 | 87 | `0x0:0x55fe0` | `0x55500` | code-like/program payload |
| type 2 | 90 | `0x55fe0:0xaf180` | `0x58660` | initialized data, tables, strings |
| type 0 | 1 | `0xaf180:0xaf1a0` | `0` | terminator |

The type-1 payload reassembles into three contiguous logical ranges:

```text
0x00000000:0x0002f560
0x11400000:0x11425ce0
0x12800000:0x128002c0
```

The type-2 payload reassembles into five ranges:

```text
0x00001a00:0x0000e3c0
0x11604e40:0x11649b80
0x1164b900:0x11650800
0x118ff000:0x118ff0a0
0xfac62000:0xfac63fc0
```

Calling record type 1 “code-like” and type 2 “data” is an inference, but a
strong one:

- all dense CEVA-looking words, nop padding, return-family words, and
  branch/call-family candidates are in type 1;
- the QPP/K tables and diagnostic strings are in type 2;
- the transition is an explicit record-type change at raw file `0x55fe0`, not
  an entropy estimate near `0x58000`.

The signer `.ini` value `0x12804000` is package metadata, but it cannot be
blindly added to raw offsets. Some record addresses are low PMEM-style values
and others are already SoC-looking addresses such as `0x1164c900` and
`0x12800000`. Their exact runtime address-space semantics still need format or
loader documentation. The record address is nevertheless the strongest local
address for static searches.

## X450 and X451 record layout and exact typed ranges

The same parser consumes both XC4500 files completely. Record type must remain
part of an address: low type-1 and type-2 ranges overlap numerically, so an
untyped address such as `0x12000` is ambiguous.

| Image/class | Count | Raw container range | Payload bytes |
|---|---:|---:|---:|
| X450 type 1 | 46 | `0x0:0x2c300` | `0x2bd40` |
| X450 type 2 | 92 | `0x2c300:0x85740` | `0x588c0` |
| X450 type 0 | 1 | `0x85740:0x85760` | `0` |
| X451 type 1 | 29 | `0x0:0x1bd80` | `0x1b9e0` |
| X451 type 2 | 94 | `0x1bd80:0x77480` | `0x5ab40` |
| X451 type 0 | 1 | `0x77480:0x774a0` | `0` |

X450 type-1, code-like logical ranges:

```text
0x00000000:0x000231c0
0x11900000:0x119087e0
0x12a00000:0x12a003a0
```

X450 type-2, data logical ranges:

```text
0x00000000:0x000006e0
0x00012000:0x0002bf40
0x0007f000:0x0007f020
0x11a84e40:0x11ab3960
0x11ab4940:0x11ac4000
0x11dff000:0x11dff0a0
```

X451 type-1, code-like logical ranges:

```text
0x00000000:0x00016d80
0x11e00000:0x11e048c0
0x12c00000:0x12c003a0
```

X451 type-2, data logical ranges:

```text
0x00000000:0x00000780
0x0000a000:0x00026000
0x0007f000:0x0007f020
0x11f84e40:0x11fb3e00
0x11fb5000:0x11fc4340
0x12200000:0x122000a0
```

The old entropy cuts (`X450 ~0x2c000`, `X451 ~0x1c000`) were only rough raw
container observations. The explicit transitions are raw `0x2c300` and
`0x1bd80`; analysis must then remove every header and use the typed logical
ranges above.

The `.ini` values `0x12a04000` and `0x12c04000` are package metadata, not a
flat mapping rule. In particular:

```text
0x12a04000 + 0x75858 != 0x11ab33f8
0x12c04000 + 0x677bc != 0x11fb373c
```

The headers themselves contain multiple low and high destination spaces,
including type-1 ranges at `0x12a00000` and `0x12c00000`. No single
`ini_base + raw_offset` expression maps either image. Calling the `.ini`
values authoritative flat payload load bases, or choosing between a mapped
header/base and a stripped header/base, was therefore wrong. Their broader
loader semantics remain unproven.

### Corrected X450 RxChEst string addresses

| String | Raw locator | Typed logical address |
|---|---:|---:|
| `Not Support DL 5M Sync!` | `0x7574c` | type 2 `0x11ab32ec` |
| `invalid rs type` | `0x75858` | type 2 `0x11ab33f8` |
| `DL RxChEst runs longer than 1.2ms` | `0x75998` | type 2 `0x11ab3538` |

These are data strings. Their presence supports the existing semantic labels,
but it does not establish a code location, caller, instruction operand, or
xref.

### Corrected QPP/BRP-support table addresses

Record-aware reads remove the apparent 16-u16 “foreign blobs” in the prior
raw table copies. Those blobs were 32-byte record headers. The following
188-u16 K/f1/f2 triples are each byte-identical and logically contiguous:

```text
X164 type 2: K 0x00002864, f1 0x000029dc, f2 0x00002b54
X451 type 2: K 0x0000ac84, f1 0x0000adfc, f2 0x0000af74
X451 type 2: K 0x0000c190, f1 0x0000c308, f2 0x0000c480
```

The confirmed 32-u16 LTE sub-block column permutation is X451 type 2
`0x0000c150:0x0000c190`. The CRC16-CCITT u32 table starts at X451 type 2
`0x0002188c` (first nonzero `0x1021` at `0x00021890`). These identities do
not prove a code xref or assign a particular hardware consumer.

The X450 1024-complex-int16 twiddle table previously located at raw
`0x44d20` is type 2 `0x0002a000:0x0002b000`. It remains a confirmed data
table, not an instruction-stream anchor.

### The former `0xa9140` “anomaly”

Raw file `0xa9140` is an ordinary type-2 record header:

```text
type=2, size=0x1000, address=0x1164c900, five zero words
```

It is not a 24-byte binary record embedded in diagnostic text, a BRP
descriptor, or a scrambler clue. The logical string
`DdTxBrpCalcPara: tx brp cfg pointer is Empty` crosses this record boundary:
its bytes before the header end at raw `0xa913f`, and its remaining `ara...`
bytes resume at payload offset `0xa9160`. Reassembly makes the string
contiguous at logical address `0x1164c8f4`.

## What the public X1622 tables establish

The local seewa-eks revision is
`6c4a945db3b9360e7325c291bf3e0d9f543154c1`. Its generation script writes a
single big-endian 16-bit value at TRACE32 address zero and disassembles there.
The README and table support these limited statements:

- CEVA-X1622 uses 16- and 32-bit encodings.
- For ordinary X1622 instruction candidates, bit 15 of the first halfword is
  an empirical 32-bit-width indicator.
- For ordinary 32-bit candidates, the README's `DC80 0000 3CA0` example shows
  bit 14 combining the following instruction into the same VLIW packet.
- `0x3ca0` is the X1622 `SQ.nop` encoding.
- The table's displayed operands for a 32-bit row come from an all-zero second
  halfword. A real firmware second halfword must remain raw until its operand
  fields are independently known.

These statements do **not** produce a complete X1643 packet grammar.

### Packet-control cases missed by the old walker

Two table regions visibly do not behave as ordinary instructions:

- `0x3d00..0x3dff`: TRACE32 displays between 1 and 12 parallel zero-word
  operations depending on the control value. The first halfword does not
  expose an instruction family of its own.
- `0xf400..0xfbff`: all 2,048 first-halfword values display the following
  zero-filled `SC.cmps{eq} r0,#0x0,prs0`; the selected first word again does
  not expose its own family.

The X164 type-1 payload contains 423 aligned `0x3dxx` words and 7,173 aligned
words in `0xf400..0xfbff`, including 3,008 occurrences of `0xf800`. Some
aligned hits can be operand words because instruction boundaries remain
unknown, but the frequency makes these cases impossible to ignore.

The old explorer made three false assertions:

1. it treated bit 14 as VLIW continuation even when bit 15 was clear, so
   ordinary 16-bit values such as `0x4000` were wrongly chained;
2. it treated every bit-15 value, including `0xf400..0xfbff` controls, as an
   ordinary 32-bit instruction;
3. it printed zero-tail table operands and synthetic `|| SC.cmps...` text
   beside real firmware words, making the combination look decoded.

The revised explorer reports aligned candidates, raw second halfwords, and
zero-tail family hints. It explicitly leaves both packet-control ranges
unresolved and never reports an operand or branch target.

### X1643 compatibility evidence and limit

Aligned type-1 halfword counts provide useful family evidence, although they
are not decoded-instruction counts:

| X1622 table hint | Halfword | Aligned type-1 count |
|---|---:|---:|
| `SQ.nop` | `0x3ca0` | 10,429 |
| `SQ.ret` | `0x3c1f` | 735 |
| `LS0.push{dw} retreg` | `0x5b00` | 768 |
| `LS0.pop{dw} retreg` | `0x5880` | 769 |
| `SQ.brr{nt}` zero-tail family | `0x9a80` | 1,755 |
| `SQ.brr{t}` zero-tail family | `0x9aa0` | 548 |
| `SQ.call{t}` zero-tail family | `0xdb7c` | 547 |
| `SQ.call{t}` zero-tail family | `0xdb7d` | 356 |

The balanced push/pop/return counts and nop padding are strong evidence that
X1622 control-flow and frame-management families are relevant to X1643. They
provide useful seeds for a future function graph once operands are known.

The same payload contains common words that the X1622 table marks undefined:
`0x3bfe` (1,348), `0x3bff` (1,093), `0x3801` (869), `0x3802` (918), and
`0x3805` (1,024). This is direct evidence that the X1622 table is incomplete
for this X1643 firmware. It must remain a family-hint source, not a decoder.

## BRP data addresses and corrected xref result

After record reassembly, the first BRP messages are:

| Message family | Raw file offset | Logical type-2 address |
|---|---:|---:|
| `DdTxBrpOneTbComputeCbInfo` | `0xa90d8` | `0x1164c898` |
| `DdTxBrpCalcPara` | `0xa9104` | `0x1164c8c4` |
| `DdTxBrpDescCfg` | `0xa919c` | `0x1164c93c` |
| `DdTxBrpCfg` | `0xa920c` | `0x1164c9ac` |
| `DdTxBrpRegCfg` | `0xa9234` | `0x1164c9d4` |

The corresponding first X451 occurrences are all type-2 data addresses:

| Message family | Raw locator | Typed logical address |
|---|---:|---:|
| `DdTxBrpOneTbComputeCbInfo` | `0x67718` | `0x11fb3698` |
| `DdTxBrpCalcPara` | `0x67744` | `0x11fb36c4` |
| `DdTxBrpDescCfg` | `0x677bc` | `0x11fb373c` |
| `DdTxBrpCfg` | `0x6782c` | `0x11fb37ac` |
| `DdTxBrpRegCfg` | `0x67854` | `0x11fb37d4` |

X450 contains neither this BRP message block nor these BRP label strings.

The byte-identical X164/X451 block contains, in order:

```text
DdTxBrpOneTbComputeCbInfo
DdTxBrpCalcPara
DdTxBrpDescCfg
DdTxBrpCfg
DdTxBrpRegCfg
DdTxBrp
```

with checks for empty pointers, zero/oversized TB counts, reset timeout,
one-TB-complete timeout, and descriptor configuration error. This supports a
semantic sequence such as parameter calculation, descriptor/configuration,
register programming, and completion/reset handling. It does not establish a
specific C call graph.

The prior raw-xref method searched raw file offsets and
`0x12804000 + raw_file_offset`. Those values are not the record logical
addresses, so that method was invalid. A corrected search of all type-1
payloads found:

- no exact 32-bit little- or big-endian occurrence of the first CalcPara,
  DescCfg, or RegCfg logical address;
- no adjacent occurrence within 16 bytes of the high and low 16-bit halves of
  those three addresses.

This corrected negative result is narrower than the previous claim. It rules
out only direct raw constants and adjacent raw halves for these anchors. CEVA
immediate fields, PC-relative construction, split construction over a larger
range, and indirect logging remain open. No string xref or operand decode is
claimed.

## Cross-release and cross-core maps after reassembly

`tools/ceva_diff_map.py` now defaults to typed logical segments. Its unique
32-byte anchors and 64-byte minimum produce these reproducible, nonexclusive
exact-match totals:

| Map | Exact blocks | Exact bytes | Type-1 bytes | Type-2 bytes |
|---|---:|---:|---:|---:|
| cp X164 -> dsp X164 | 278 | `0x6906c` | `0x120a3` | `0x56fc9` |
| cp X450 -> dsp X450 | 184 | `0x61818` | `0x0a877` | `0x56fa1` |
| cp X451 -> dsp X451 | 118 | `0x5f174` | `0x06f27` | `0x5824d` |
| cp X164 -> cp X451 | 9 | `0x0284c` | `0` | `0x0284c` |
| dsp X164 -> dsp X451 | 13 | `0x00c4b` | `0` | `0x00c4b` |
| cp X450 -> cp X451 | 25 | `0x40765` | `0x0194a` | `0x3ee1b` |

The release maps survive and become cleaner because exact runs can continue
across removed headers. They are piecewise maps, not one global offset. For
example, X450 `invalid rs type` stays at type 2 `0x11ab33f8` across releases,
while the DL RxChEst timeout moves from cp `0x11ab3538` to dsp `0x11ab3428`.
The X451 BRP block remains at type 2 `0x11fb3694:0x11fb387e` across both
releases. X164's corresponding BRP block moves from cp
`0x1164c894:0x1164ca7e` to dsp `0x1164c7a8:0x1164c992`.

Cross-core maps also survive, but mostly as data. At this threshold X164->X451
has no type-1 exact block; its important match is the 490-byte type-2 BRP
bridge. X450->X451 has only `0x194a` type-1 bytes versus `0x3ee1b` type-2
bytes. These results do not support a blanket cross-core code-address delta or
shared-function claim.

Legacy raw-container mode remains available as `--raw-container`. Its offsets
are physical locators only. Raw runs can include headers, stop at equivalent
payload split points, or report deltas caused by different record counts.
They must not be presented as code/data ranges or logical-address maps.

## Strongest reliable route for the BRP path

1. Reassemble records and analyze only type-1 payloads. Never decode the
   32-byte headers or type-2 BRP strings as instructions.
2. Use the logical type-2 addresses above as xref targets. Do not use raw file
   offsets or add the signer base to them.
3. Seed control-flow recognition with the strongly represented X1622 family
   hints: `SQ.ret`, retreg push/pop, `SQ.brr`, and `SQ.call`.
4. Treat `0x3dxx` and `0xf400..0xfbff` as unresolved packet-control candidates.
   A real packet parser must determine their grammar before claiming packet
   boundaries.
5. Leave all second halfwords raw until a legal independent encoding source or
   oracle proves the operand fields. In particular, do not infer BRP string
   xrefs, branch targets, descriptor fields, or `c_init` from zero-tail text.
6. Use the 490-byte logical X164/X451 BRP block only as a semantic label bridge.
   It is data, not shared executable code.

The best current output for the scrambler investigation is therefore a clean
code/data separation, corrected target addresses, and defensible
instruction-family seeds. The local material still does not reveal the BRP
callers, descriptor contract, seed fields, or scrambler formula.

## Tool and deterministic checks

Examples:

```sh
# Code-like record payloads only (default)
python3 tools/x164_packet_explorer.py work/fw/cp_X164.bin \
  --find '^SQ[.]ret$' --limit 8

# Inspect an aligned code candidate by raw file offset
python3 tools/x164_packet_explorer.py work/fw/cp_X164.bin \
  --offset 0x24 --length 0x40

# Explicitly inspect data; output remains candidate text, not disassembly
python3 tools/x164_packet_explorer.py work/fw/cp_X164.bin \
  --record-type 2 --offset 0xa919c --length 0x20
# Show every reassembled typed range and logical exact-match map
python3 tools/ceva_diff_map.py --show-ranges
```

`lab/tests/test_x164_packet_explorer.py` checks the conservative X1622-family
explorer behavior and existing X164 anchors.
`lab/tests/test_ceva_record_container.py` checks strict terminators, typed
address identity, cross-header reads, logical matching across different
physical record splits, the exact X450/X451 ranges, corrected RxChEst
addresses, clean QPP table copies, and the BRP cross-core/release bridge. Both
use only Python's standard library and local fixtures:

```sh
python3 -m unittest -v \
  lab.tests.test_ceva_record_container \
  lab.tests.test_x164_packet_explorer
```

## Status of earlier claims

Corrected or withdrawn:

- **False:** any of `cp_X164/X450/X451.bin` is a flat image with a one-time
  header.
- **False:** virtual/logical address equals `.ini address + raw_file_offset`.
- **False:** the `.ini` address is an authoritative flat payload load base;
  it is package metadata whose wider loader semantics remain unproven.
- **False:** the X164/X451 QPP copies contain foreign 16-u16 table blobs; those
  bytes were record headers in raw reads.
- **False:** raw `0xa9140` is an unexplained embedded binary record.
- **False:** bit 14 chains every 16- or 32-bit candidate.
- **False:** every bit-15 word can be treated as an ordinary instruction with
  a decoded operand halfword.
- **Too broad:** the earlier no-string-xref conclusion. Only the corrected,
  limited negative search above is established.
- **Too broad:** code region `0x0:0x58000`. The explicit type-1 record group is
  raw `0x0:0x55fe0`, with headers removed and three logical ranges.

Still supported:

- the BRP messages are data literals, not function addresses;
- X164 and X451 share a byte-identical BRP diagnostic vocabulary;
- no local full CEVA-X1643 operand decoder exists;
- the public X1622 material is useful for family hints and regression tests,
  but insufficient for operand decoding or trustworthy packet recovery;
- no `c_init` or DMRS generator was recovered in this offline pass.

`tools/ceva_diff_map.py` now produces typed, record-reassembled logical maps
by default. `--raw-container` retains the old physical-byte diagnostic mode;
its offsets can locate file bytes but are not logical code/data spans or
addresses.
