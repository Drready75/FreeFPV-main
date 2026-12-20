# G3 plaintext L1C/DSP receive-PHY trace

## Scope

Offline static analysis of the checksum-verified fw1600 plaintext extracted in
`research/g3_sparrow2_plaintext_result.md`. No device access, firmware execution,
or persistent artifact is involved.

Reproduction starts with:

```sh
PYTHONPATH=.:lab .venv/bin/python tools/verify_g3_plaintext_phy.py
```

## L1C internal message ABI

L1C function `0x15f0` allocates an internal message and returns a pointer to its
message region. Function `0x190c` submits a message to a destination task.

The focused receive interrupts emit:

| Producer | Internal ID | Allocated bytes | Destination | Meaning established so far |
|---|---:|---:|---:|---|
| `cch0_int` `0x6e31` | `0xc007` | 8 | 9 | CCH0 notification |
| `cch1_int` `0x6e69` | `0xc008` | 8 | 9 | CCH1 notification |
| `sch0_int` `0x16cf1` | `0xc00e` | 12 | 9 | SCH notification plus one counter word |
| `rxdfe_int` `0x36b89` | `0xc012` | 61 | 9 | RXDFE scheduling/status metadata |

The CCH messages contain no symbol payload. SCH tracks records and scheduling
bitmaps. None is an FFT, LLR, or decoded transport block.

### RXDFE `0xc012`

The RXDFE handler processes up to four hardware paths and copies 28 bytes into
message offset `+0x21`. Source descriptors are selected from:

```text
0x20016180 + path*0x4d0 + selector*0x38
```

Fields include path-enable bits, mapped output IDs, status, sequence/flags, and
small descriptor bitfields. The message is compact control metadata, not IQ or
post-FFT data.

## SCH `0xc00e` → periodic-task `0xc009`

The `l1c_urgent` task at `0x43dd8` dispatches IDs `0xc002..0xc017`
through a 22-byte TBB. The exact entries are:

```text
c002→43e1c  c003→43e32
c004/c005/c006→43ef4
c007/c008→43e4c
c009→43ef4
c00a→44000
c00b/c00c/c00d→43ef4
c00e→43ffe→4405a
c00f→43ffc→44082
c010→43ef4
c011→43e4c
c012→43ffa→440a2
c013→43ff8→440b8
c014→43ff6→440be
c015→43ff4→440c4
c016→43ff2→440cc
c017→43ff0→4409c
```

The `0xc00e` handler masks its index to five bits, selects a 32-byte SCH
record at `0x20023d80 + index*32`, maps record byte 0 to a 48-byte state
record through `0x355f0`, then calls `0x35924`. The state mapper is exact:

```text
0x2007e710 + (id & 0x1f)*48
```

Function `0x35924` emits `0xc009` to destination task 10 (`l1c_period`). It
has a short direct branch and an aggregate branch, but both use the same fixed
allocation:

```text
allocated bytes:  0xb7 = 183
common prefix:    +0x00..+0x07
C009 header:      +0x08..+0x12 = 11 bytes
record array:     +0x13
record size:      0x29 = 41 bytes
record capacity:  4
identity:         0x13 + 4*0x29 = 0xb7
```

The aggregate branch sets the record count at `+0x08`, writes scalar status,
mode, and timing fields through `+0x12`, and copies each 41-byte scheduling
record inline. The direct branch sets count 1 and fills the same first-record
positions sparsely. There is no variable payload length or trailing blob.
Some record words remain semantically unnamed, but the producer treats them as
inline values or indices, not as a pointer/length pair.

The destination-10 lifetime closes the question. `l1c_period` reads halfwords
at `+0x08`, `+0x0a`, `+0x0c`, `+0x0e`, and `+0x14`. Helper `0x37864` copies
exactly 14 bytes from message `+0x08..+0x15` into a rotating history. The task
then releases the message at `0x43ab2`. No instruction reads `+0x16` or any
later byte before release. Consequently task 10 preserves only the 11-byte
C009 header plus the first three bytes of record 0; the remaining 162 allocated
bytes are not a bulk-output handoff to this consumer.

This makes `0xc009` an SCH scheduling/completion envelope, not a decoded
transport block, LLR array, CRC result, or media payload. It supplies no static
pointer/length contract for runtime observation. The decoded bulk product must
be fixed/in-place, remain DSP-local, or follow a different L1C→CP path.

## CP/DSP queue bridges

Pinned queue pointer slots:

| Direction | Queue ID | Pointer slot |
|---|---:|---:|
| CP → L1C | 19 | `0x2000505c` |
| L1C → CP | 20 | `0x20005060` |
| DSP → L1C | 22 | `0x20005064` |
| L1C → DSP | 21 | `0x20005068` |

`cp_2_l1c` (`0x43605`) and `dsp_2_l1c` (`0x43719`) consume length-prefixed
wire records. The observed wire prefix is:

```text
+0x00  u16 wire length
+0x02  two metadata bytes
+0x04  u32 routing/message ID
+0x08  message-specific body
```

The bridge copies the complete record into an internal message, preserves wire
`+0x04` as its routing ID, and submits it to destination task 10. The `u16`
length allows large records in principle.

Both bridges submit their reconstructed internal message to destination task 10.
The same `l1c_period` consumer described above preserves only message
`+0x08..+0x15` before release. For a bridged wire record this is the 8-byte
wire prefix plus the first six body bytes. It does not dereference a bulk
pointer or retain a variable-length product. Queue 22 is therefore a precise
DSP-completion and correlation boundary, but any corresponding bulk result is
fixed, in-place, retained in DSP memory, or delivered through another path.

### L1C → CP queue-20 producer inventory

All 23 direct calls to queue-20 sender `0x44514` are now enumerated. They use
19 unique IDs:

```text
0507 0508 0517 0533 0542 0547 0549 054c 054f
0704 070d 0744 0745 0748 0752 0754 0758 0759 0905
```

Most are fixed compact stack records. The largest explicit fixed wire length is
`0xd4` for ID `0x070d`; its producer fills a bounded status/bitmap body inline.
The only variable SCH-side envelope in this set is `0x0905`. It allocates:

```text
allocation:   0x30 + N*0x10
wire length:  0x28 + N*0x10
records:      N inline records at internal-message +0x30
record size:  0x10
```

A singleton path uses allocation `0x40` and wire length `0x38`, which is the
same geometry for `N=1`. The record source is the SCH scheduling descriptor
array assembled inside `0x35924`; this is not a copy from the `0xc009` message.
The scratch descriptors occupy one of two 280-byte states rooted at
`0x2007e320`. For each active record, word 0 is built exactly as:

```text
0x73100000 + sch_record_word_at_0x08*8
```

This is the same RX-slot base and 8-byte address unit established for the
`0xc453` DSP path. The remaining 12 bytes include an extracted 15-bit field plus
mode, link, and scheduling flags.

The deterministic CP loaded image resolves the ambiguity. `mac_rx` dispatches
ID `0x0905` to `0x21d7c`; parser `0x22518` then consumes each 16-byte record as
an exact source contract:

```text
record +0x00  u32 source pointer
record +0x04  u16 source length
```

For modes 1 and 2 it bit-reverses the declared source bytes, bounds every walk
against the `u16` length, and emits 16-byte descriptors pointing into that
source. The `0x73100000` region therefore carries a post-DSP MAC parser product,
possibly through an in-place or multiplexed slot region. Calling it only raw
RX input was too strong and is corrected here.

Queue-20 still carries no large inline TB, but `0x0905` now provides the first
proven L1C→CP bulk pointer/length handoff. Its exact level remains unresolved:
DSP block output, MAC PDU, RLC fragment, and CRC status are not yet
distinguished. See `research/g3_cp_loaded_trace.md`.

## Concrete L1C → DSP jobs

### ID `0xc493`

Builder `0x2ef60`, submitted at `0x2f086`:

```text
wire length: 27 bytes, rounded to 28
ID:          0xc493
buffer:      unaligned u32 at wire +0x09
u16 fields:  +0x0d, +0x0f, +0x11
```

The pointer comes from `state+4`, where per-link state is rooted at:

```text
0x20076dd4 + index*24
```

The builder accepts only high shared-memory ranges:

```text
0x73000000 <= pointer < 0x73080000
0x73100000 <= pointer < 0x73400000
```

This is the strongest bounded shared-buffer DSP-job candidate. Static code has
not established whether the pointed data is FFT input/output, QAM symbols,
reference data, LLRs, or another work product.

The producer immediately upstream exposes a stronger structural fact. It
quantizes a computed signed value to int8 `[-127,127]` and writes:

```text
base + link_index*(4*1096) + element_index*4 + lane_index
base = 0x731bdbf8
```

The element counter wraps modulo 1096. Each link therefore owns a
`4 × 1096 = 4384` byte grid. The four lanes and 1096-element length are exact
code constants, and 1096 sits just above the independently observed
1068--1092 reference-fit region. This is important allocation evidence, but it
is not yet proof that all 1096 entries are occupied subcarriers. The producer
performs averaging, offset correction, and int8 clipping, so the grid is more
likely a bounded DSP calculation input or channel/power feature than raw QAM or
LLRs. DSP type-2 diagnostics immediately before
`MSG_L1_DSP_WIFI_DATA_CALC_REQ` are `block#0 overflow` through `block#3
overflow`, matching the producer's four lanes. This creates a strong semantic
association between `0xc493` and the WIFI data-calculation request, although the
numeric dispatch encoding is not yet decoded. It further downgrades this grid
as a payload/LLR interception candidate.

A frozen `M=1096,+12` phase-structure test survives held out (`p=0.003891`),
but standard root-family compactness at this width is only about `0.125`. The
older `M=1092,+12` frequency-domain candidate reaches about `0.209` on the same
held-out set. The exact four-element difference is therefore notable: one
working hypothesis is a 1096-element calculation grid containing a 1092-element
RS/resource region plus four special entries. This is not proven; it does warn
against using 1096 directly as the Zadoff-Chu/reference length.

### ID `0xc453`

Builder `0x448b0`, called at `0x251f8`, submitted at `0x4495e`:

```text
wire length:   280 bytes
ID:            0xc453
buffer pointer: wire +0x10
u16 length:     wire +0x14
body:           wire +0x18
```

The pointer has the same high-memory range checks. The caller constructs it as:

```text
0x73100000 + slot_index*(0x7861*4)
             = base + slot_index*0x1e184
```

At 30.72 MSPS, a 0.5 ms slot has 15,360 sample ticks. Sparrow2's observed
capture frame is 8 bytes per tick for two complex-int16 antenna slots, so one
complete slot is `15,360 × 8 = 0x1e000` bytes. The stride exceeds that by
`0x184` bytes.

Two other L1C sites strengthen the representation: one computes current
addresses as `0x73100000 + hardware_offset*8`; another converts the absolute
slot pointer to `(pointer - 0x73100000) >> 3` and writes the 8-byte-unit index
into RX configuration fields. Function `0x3c9a4` explicitly wraps its byte
offset at `0x1e000` and a companion record counter at `0x400`, proving the
sample-ring unit size independently of the `0x1e184` slot stride.

The geometry strongly identifies `0xc453` as a framed RXDFE slot-input contract
rather than a post-FEC output: `0x1e000` is either 15,360 two-slot 8-byte ticks
(0.5 ms) or 30,720 one-lane complex-int16 samples (1 ms), and the explicit
8-byte index conversion favors the former. The remaining `0x184` bytes are
consistent with per-slot descriptor overhead, but that split remains inferred.

The body selector is implemented in L1C2 `0x73025a0e`. It accepts selector
values 1--4 but returns nonzero templates only for selectors 2 and 4:

```text
selector 2: template 0x000486f9, 47 bytes
selector 4: template 0x000487f9, 57 bytes
```

The selected template is copied inline at wire `+0x18`; it contains compact
static configuration values and no absolute high-SRAM output pointer. Selector
2/4 may represent two active bandwidth or frame modes, but that mapping is not
yet proven. The corresponding DSP product must therefore be fixed/implicit,
in-place, or communicated separately from this inline template.

### ID `0xd007`

Builder `0x44878`, submitted at `0x448a0`:

```text
wire length: 16
ID:          0xd007
constant:    0x6100071b at +0x08
pointer:     caller-supplied at +0x0c
```

## Correction: trace event `0x103a`

The earlier extraction report called `0x103a` a message opcode. Disassembly of
`l1c_measure` shows that `0x103a` is passed to trace function `0x5cc8` with a
large argument set. It is a telemetry format/event ID, not an IPC routing ID or
a 36-byte data-plane message.

This removes `0x103a` as a candidate payload export.

## DSP typed-space findings

The DSP remains a typed CEVA record container. Type-1 and type-2 numeric
addresses overlap and must never be mixed.

### RS selector cluster

After the three RS-check diagnostics, type-2 `0x4a5c:0x4a80` contains nine
code-like addresses targeting type-1 `0x27f52:0x27f94`.

Immediately after `err rs type`, type-2 `0x4a8c:0x4b04` contains exactly 30
unique type-1 targets. They form two fixed-stride groups:

```text
13 targets: 0x2806e..0x280fe, stride 0x0c
17 targets: 0x2813e..0x281fe, stride 0x0c
```

This is strong evidence for an RS-related 30-way dispatch table because of its
adjacency and compact target islands. It is not yet proof that indices are LTE
sequence groups `u=0..29`, roots, or any particular enum. The target islands
contain unresolved `0xf800` packet controls, so instruction and packet
boundaries remain unsafe.

### Synchronization selector clusters

A 14-entry table at type-2 `0x4224:0x425c` targets type-1
`0x1a908:0x1abb8` immediately before `pdsch sync type error`.

A second 14-entry table at `0x4294:0x42cc` follows the unsupported-bandwidth
sync diagnostic and targets several type-1 clusters. One fallback target
`0x1cdea` repeats five times.

These are defensible sync selector tables, not decoded condition-to-target
mappings.

### WIFI data-calculation request

The type-2 diagnostic at `0x4b6c` names:

```text
MSG_L1_DSP_WIFI_DATA_CALC_REQ
u8  beacon_type
u32 uav_phy_id
u32 timestamp
u16 payload_len_byte
```

The named fields total 11 packed bytes, but padding, offsets, message ID, data
pointer, and whether payload bytes follow inline remain unresolved.

### DSP memory-region table

Type-2 `0x733f3038` contains seven six-word records sharing the marker
`0x7fff0010`. The same seven-record shape and marker occur in the older X450
and X451 images, but the surrounding ranges change by core/release. This makes
the block a generated runtime/linker memory-region map, not an algorithm-
specific output table.

The G3 records include low DSP-local ranges plus the two 128-byte high ranges
at `0x733f4700:0x733f4800`. Those ranges may hold runtime work state, but no
validated consumer connects them to RS, FFT, demapper, WIFI, or LLR processing.
The record fields beyond the common marker/type and range endpoints remain
unresolved; no byte/count relation is claimed.

## Current best interception candidates

1. **Queue-20 ID `0x0905`.** CP `mac_rx` consumes each record as a source
   pointer at `+0` and `u16` length at `+4`, then parses and bounds the pointed
   bytes. This is now the strongest exact post-DSP handoff.
2. **DSP→L1C queue 22.** It remains the completion/correlation boundary for a
   submitted slot, while `0x0905` carries the corresponding CP-facing data
   contract.
3. **`0xc453` slot pointer and in-place/multiplexed output.** Its framed RXDFE
   slot base overlaps the region later referenced by `0x0905`, making an
   in-place or shared slot-product layout plausible but not yet proven.
4. **CP RLC route.** The bounded descriptor array from `0x22518` feeds receive
   state and HARQ/RLC code; tracing it to a complete SDU is the shortest path to
   WLM/media framing.
5. **`0xc493` feature request.** It pins a 4×1096 WIFI calculation grid and is
   useful for resource mapping rather than payload extraction.

`0xc009` remains excluded: task 10 releases it after preserving only
`+0x08..+0x15`. ID `0x0905` is no longer excluded; CP establishes its
pointer/length semantics directly.

These are static contracts, not permission to scan memory. Any future runtime
observation must target one exact recovered field and remain receive-only.

## Next work

1. Trace both post-parser routes from CP `0x22378` through RLC reassembly and
   recover the first complete SDU pointer/length contract.
2. Determine whether CP's optional byte reversal occurs before or after DSP
   CRC/FEC acceptance, and map the source-record length at descriptor `+8`.
3. Connect one CP route to WLM data type 0 or identify the AP IPC message that
   adds the 16-byte `0x6d` WLM header.
4. Resolve how `0xc453` input and `0x0905` output share the `0x73100000` slot
   region, including ownership and completion ordering.
5. Recover one complete CEVA address/immediate family before promoting any
   string/table xref or decoding the 30-way RS templates.
6. Repeat the unclipped four-chain capture with the Vista actively transmitting;
   the current connected-session captures are unclipped but contain no detected
   Vista phase structure.
