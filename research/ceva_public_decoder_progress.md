# Public CEVA decoder progress

## Scope

This is an offline attempt to replace the unavailable proprietary CEVA-X
operand decoder with the public `seewa-eks` TRACE32 brute-force corpus. It uses
only local public tables and the corrected record-reassembled firmware. It does
not execute firmware or claim XC4500 decode.

## Public corpus

The local revision provides:

```text
insn_16.txt:              65,536 first-halfword rows
insn_32_0x100.txt.xz:  4,194,304 32-bit rows
```

The 32-bit corpus enumerates bits 31:8 and fixes bits 7:0 to zero. It therefore
supports family and partial-operand inference, not an exact decode of an
arbitrary firmware word.

For firmware halfwords `hw0`, `hw1`, the public convention is:

```text
encoded = (hw0 << 16) | hw1
```

X1622 bit 14 of `hw0` is the VLIW “combine with next” bit. The corpus scans the
non-combined form, so `tools/ceva_public_lookup.py` clears only that dispatch
bit for lookup and records `vliw_next` separately.

Two control ranges are never promoted to ordinary instructions:

```text
0x3d00..0x3dff
0xf400..0xfbff
```

## Validated direct-branch fact

The public memory-server example gives a full-width control:

```text
0x9abff81f  SQ.brr{t} -0x20
source address 0x200a0 -> candidate-relative address 0x20080
```

The masked corpus row `0x9abff800` reports the same `-0x20` displacement. This
proves, for that direct-relative-branch family, that the omitted low byte does
not contribute to the **displacement**. The helper reports that complete
operand and a candidate-relative address for orientation. It never reports a
recovered target or call-graph edge because the candidate might not be an
X1643 instruction boundary. `callr`, `br`, and `call` remain masked family
hints only.

## Packet-control observations

The public rows are generated with zero-filled following memory. They expose
an empirical TRACE32 result, not a packet grammar or width rule:

- All `0x3d00..0x3dff` rows render repeated zero-context `SC.cmps` slots. The
  observed count is
  `min(12, 1 + (word & 0x07) + ((word >> 3) & 0x07))`; bits 7:6 do not change
  it. The count ranges from 1 to 12.
- All `0xf400..0xfbff` rows render exactly one zero-context `SC.cmps` slot.

`tools/ceva_public_lookup.py` preserves either word as a raw control candidate
and resumes at the next aligned word solely to maintain scan coverage. That is
not an assertion about the control word's width, the following packet, or the
next candidate's boundary.

## X164 result

Record-reassembled X164 type-1 bytes:

```text
349,440 bytes
```

A control-aware provisional walk produces:

```text
117,547 candidates
53,786 exact public 16-bit labels
57,173 masked 32-bit family hints
6,359 unresolved f4xx-fbxx controls
229 unresolved 3dxx controls
9,810 public `undef` labels
3,958 `SQ.brr` candidates with a complete masked displacement
```

The scan resumes one aligned halfword after a control solely for coverage, so
these are candidate counts, not an instruction count. In particular, the
`brr` result does not establish a branch site or a destination. This remains
useful family evidence, but not a trusted call graph. The first high-fanout
candidate-relative-address experiment exposed the key limitation: several
apparent call targets did not land on convincing function prologues under the
same stream walk. X1643-only words, unresolved packet controls, or a wrong
boundary after a control can desynchronize the X1622 width model.

No code reference to the corrected X164 data anchors is established:

```text
0x1164bfe0  SYNC_PROC_DL
0x1164f0e8  P_HLC_L1C_CELL_SEARCH_REQ error
0x1164c894:0x1164ca7e  BRP diagnostics
```

No descriptor field, `c_init`, cell/link identifier, or generator algorithm is
claimed.

## XC4500 compatibility experiment

The same family lookup can count labels on X450/X451, but it is **not** a
disassembler for those cores. Aligned/sequential family distributions show
shared CEVA-X vocabulary and many public `undef` words. This supports looking
for an XC superset relation, not transferring operands or branch semantics.

```text
X450 type-1 bytes: 179,520
X451 type-1 bytes: 113,120
```

The decisive receive anchors remain type-2 data without code xrefs:

```text
X450 0x11ab32ec  Not Support DL 5M Sync!
X450 0x11ab33f8  invalid rs type
X450 0x11ab3538  DL RxChEst timeout
```

## Next decoder steps

1. Obtain independently legal, nonzero-tail X1622 control examples before
   attempting a `0x3dxx` or `0xf4xx..0xfbxx` width/slot rule. The current
   zero-tail rows cannot establish either one.
2. Validate function boundaries only when push/pop/return patterns and
   cross-release candidate-relative addresses agree.
3. Use the 2019/2020 X164 release pair to reject candidate-relative addresses
   that do not translate with the surrounding exact code island.
4. Recover immediate/register fields one instruction family at a time from the
   4.2-million-row corpus; do not infer low-byte effects without a full-width
   public example.
5. Search for X164 BRP/sync data references only after the containing function
   and address-construction family are independently validated.
6. Treat X450/X451 only as compatibility/differential targets until an XC4500
   packet rule is recovered.

## Reproduction

```sh
PYTHONPATH=.:lab .venv/bin/python -m pytest -q \
  lab/tests/test_ceva_public_lookup.py

python3 tools/ceva_public_lookup.py work/fw/cp_X164.bin \
  --compatibility-only --json
```

The generated summaries under `work/` are ignored. The public table check and
synthetic full-branch example are covered by deterministic tests.
