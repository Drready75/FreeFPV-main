# G3 deterministic CP/CP2 loaded-image receive trace

## Evidence boundary

Two bounded stock-LK runs produced byte-identical CP images:

```text
cp_BLLK.bin  451728 bytes  SHA-256 9ce64693bebd63d59e0294cb87279cbe533d6702c543c78302559974f3fd2e9e
cp_CP2.bin    56900 bytes  SHA-256 e764140c6c0c40a01c7dbbffc7798c22d4b488ecf34d90e037fbc7c5307c8b8c
```

Their additive loaded-image checksum is `0x4238a39e`, while the signed CP header
declares `0xfec70f3c`. Both runs reproduced the mismatch exactly. The bytes are
valid executable/data images with the expected vectors, tasks, strings, CP2
imports, and generated tables, but they are described here as **deterministic
loaded images**, not checksum-verified plaintext. The most likely explanation
is a load-time transformation or patch unique to CP; that is not yet proven.

The wrapper failed closed, restored `dji.sdrs_agent_service=1`, verified internal
Sparrow2 `2ca3:1020` at 5000 Mbps, and removed its exact helper path after each
run.

Reproduce static anchors with:

```sh
PYTHONPATH=.:lab .venv/bin/python tools/verify_g3_cp_loaded.py
```

## Task and queue boundary

CP BLLK is Thumb code with:

```text
initial SP  0x2006de50
reset       0x00000545
```

Task records include:

| Task | ID | Entry | Stack |
|---|---:|---:|---:|
| `l1c2cp` | 10 | `0x0000411d` | `0x400` |
| `mac_rx` | 6 | `0x0000435d` | `0x800` |
| `hlc` | 11 | `0x00003b59` | `0xffc` |
| `hmac` | 12 | `0x00004091` | `0x600` |

The registration loop at `0x0f94–0x0fb0` uses a 28-byte record and reads the ID from the first halfword. The earlier table started at the name pointer, four bytes too late. It assigned the ID of the next task to each entry. This correction also changes the recipient of messages `0x0205` and `0x0206` below.

`l1c2cp` initializes queue 20 at object slot `0x20000d2c` and queue 19 at
`0x20000d28`. It reads queue-20 wire length as `u16`, allocates `length+8`, and
copies the wire bytes to internal message `+8`, matching the L1C-side bridge.

`mac_rx` dispatches ID `0x0905` through arithmetic at `0x4376..0x4390` and calls
`0x21d7c` at `0x43b8`.

## ID `0x0905` closes the L1C-to-CP product contract

The L1C producer builds `0x0905` with 16-byte records starting at internal
message `+0x30`. CP function `0x211d0` walks those records and selects one of
three parser functions through:

```text
0x21288: 0x00022461
0x2128c: 0x00022519
0x21290: 0x000223c5
```

The selected `0x22518` parser consumes each record as:

```text
record +0x00  u32 source pointer
record +0x04  u16 source length
```

This is the same record that L1C constructs from:

```text
pointer = 0x73100000 + sch_index*8
length  = extracted 15-bit scheduling field
```

Therefore queue-20 ID `0x0905` is not merely scheduling telemetry. It carries an
exact pointer/length pair into the `0x73100000` RX slot region, and CP parses the
pointed bytes after the DSP/SCH path completes. This is the first static
L1C-to-CP bulk-product contract.

The parser optionally bit-reverses every source byte for modes 1 and 2 using
CP2 table `0x733d73c8`. It validates its source walk against the original `u16`
length, allocates `record_count*16` bytes, and emits 16-byte descriptors:

| Offset | Field established by code |
|---:|---|
| `+0x00` | pointer into the source buffer |
| `+0x04` | accumulated source cursor |
| `+0x08` | `u16` source-record length/value |
| `+0x0c` | constant type `14` |

The allocated descriptor-array pointer is stored at output structure `+0x1c`.
This proves a bounded post-DSP MAC parser handoff, but does not yet identify the
pointed bytes as a CRC-passed TB, complete MAC PDU, RLC segment, or media data.

## Complete RLC SDU and media producer

The Goggles 2 Pigeon image supplied the semantic pattern needed to recognize the
same ownership transfer in the G3 Thumb CP image. G3 offsets differ, but the
structure is now closed statically.

A completed G3 SDU node contains:

```text
node +0x00  next completed node
node +0x04  first fragment
node +0x08  u16 sequence
node +0x0d  dispatch class
node +0x0e  media/channel selector
node +0x0f  secondary selector
node +0x10  total SDU length
```

Each fragment contains:

```text
fragment +0x04  fragment length
fragment +0x0c  fragment data pointer
fragment +0x10  next fragment
fragment +0x34  fragment ordering index
```

Function `0x1db9c` inserts a fragment by its `+0x34` index and adds the fragment
`+0x04` length to node `+0x10`. Function `0x21080` creates the 48-byte SDU node,
stores dispatch class at `+0x0d`, its caller-supplied channel selector at
`+0x0e`, and a secondary selector at `+0x0f`.

For dispatch class 14, `0x2421c` loads node `+0x0e` and calls `0x233d0`. The
handoff has the exact contract:

```text
r0  CP/radio instance
r1  channel selector
r2  completed SDU node
```

`0x233d0` rejects total lengths greater than 236 bytes, sums the fragment
lengths, allocates an object with 24 bytes of metadata, and copies every
`{fragment +0x0c, fragment +0x04}` range into one contiguous payload at object
`+0x18`. It advances through fragment `+0x10` and does not consult bytes outside
the proven chain.

The first contiguous payload byte selects the producer:

```text
payload[0] == 0x11  -> 0x28da8, object type 0x0205
payload[0] == 0x12  -> 0x28d80, object type 0x0206
```

Both producers copy 28 bytes into object `+0x10` and tail-call `0x6231e`.
The destination is `hmac`, RTOS task 12. Neither message selects a handler in its dispatch at `0x40b0–0x40e0`. Both reach the release at `0x410c`.

For control operation `0x1a`, the same completed-SDU function takes a different branch. It creates envelope `0x0201` and posts it to `hlc`, task 11. The [HLC handler](goggles2_pigeon_za530_reference.md#g3-the-hlc-task-controls-the-pre-rlc-transport-reader) receives the completed radio control record. The limit of 236 bytes applies to this input. It cannot carry the 2,530-byte camera record 44774 as one SDU.

This is the first closed G3 `RLC complete SDU -> contiguous payload -> local CP
producer` path, but it is **not** the AP/WLM media route in this deterministic
loaded image. The channel selector passed into `0x28da8`/`0x28d80` is overwritten
before allocation and does not survive into the 44-byte producer object. A
runtime patch could theoretically alter this behavior, but no static evidence
currently supports one. The native media search must continue through another
dispatch class/consumer rather than promoting this class-14 branch.

The receive block still contains `mac_rx.c`, `EMmac_rlc.c`, RLC sequence
diagnostics, and HARQ overlap tracking. Function `0x21bec` manages a node with:

```text
node +0x1c  address/value word
node +0x24  local count byte
node +0x26  overlap/error flag
sentinel    0xaabbccdd
```

After parsing, `0x22378` routes the result into either `0x21e70` or `0x22108`.
Those paths allocate/append fragments through `0x21080` and `0x20f76`, promote
completed nodes through the ordered-list helpers, and eventually reach the
class-14 contiguous handoff above.

## Other complete-SDU dispatch classes

The Thumb table at `0x2423e` has 15 one-byte entries. The dispatcher checks that the class is below 15 before it reads the table.

| Classes | Behavior in the loaded G3 CP |
|---|---|
| 0, 14 | Share the contiguous-copy handler described above. |
| 9–12 | Check the first byte of the first fragment for `0x55`. A match takes the original node to `0x23500`. The other path calls `0x20d98` first and reaches the same consumer if it gets a node. |
| 1, 3, 5–8, 13 | Take the branch with the `0x23204` consumer and a retry limit of two. Class 3 has an additional selector check. |
| 2, 4 | Jump directly to the common status path. |

For classes 9–12, `0x23500` collects up to 19 bytes of prefix information across fragments. Separately, it passes a fragment's data and length to `0x7f04`. That helper names `diag.c` on its assertion path. Its callee `0x2ce40` computes the write position modulo ring capacity, splits the copy at wrap, and advances the write count. The 19-byte limit applies to the prefix, not to the fragment copy.

The four classes select the same service, 11. The initialization table maps that service to **internal IPC queue 10**. The consumer gets the ring handle from that service record. Its read-side library uses a separate count from the producer. The archived fw1600 `za530_pro/ipc.bin` gives queue 10 the direction `0x20 → 0x00`: Sparrow2 CP to Sparrow2 AP. The reciprocal CP/L1C and L1C/DSP entries identify the other processor IDs.

This resolves the destination processor. It does not identify the AP task that consumes these fragments, a host USB interface, WLM, or a Vista transport-block CRC. Internal IPC queue 10 is not evidence for USB interface 10. The `0x55` check alone does not identify a Pigeon media envelope.

Run `tools/verify_g3_cp_loaded.py` with `--ipc` and the matching archived `ipc.bin` to verify both sides of the table comparison.

## CP2 support tables

CP2 supplies exact generated tables used by base CP:

| Address | Identity |
|---:|---|
| `0x733d6cc8` | CRC-8/MAXIM, reflected polynomial `0x8c` |
| `0x733d6dc8` | CRC-16/X25, reflected polynomial `0x8408` |
| `0x733d73c8` | byte bit-reversal table |

The CRC routines are statically present, but no proven call connects either
CRC table to acceptance of the `0x0905` product. They must not be promoted to
TB CRC24 or WLM header CRC without a consumer trace.

## Who supplies the buffer for queues 4 and 5?

The CP borrows the destination buffer from the AP through **queue 0**. Each of the three queues has 128 entries of 32 bytes in `ipc.bin`. Queue 0 goes from AP to CP. Queues 4 and 5 go from CP to AP.

| CP code | Buffer lifetime |
|---|---|
| `0x7758`, `0x6f88` | Initialization opens queues 0 and 1. For outgoing services 0 and 1, the service record pairs queue 0 with queue 4 or 5. |
| `0x2323e`, `0x2324c` | Check for space on the outgoing queue. Read a descriptor from queue 0. `0xd310` copies the entry and advances its read count. `0xd3a0` translates its base address for the CP. |
| `0x22798`, `0x1ed9c` | Set descriptor `+0x0c` to the completed node length. The job builder sets a fragment-chain pointer, a destination of `base + offset`, and a 14-bit length. |
| `0x2330e–0x23318` | Inspect the header. The caller discards the return value and submits the same descriptor. An unknown header does not prevent submission here. |
| `0xb874`, `0x2cbd8`, `0x2cb54` | Translate the base back to the peer view. Copy one descriptor into the outgoing ring and increment its write count. Restore the local base after the copy. |

The [queue replay](../lab/scripts/verify_g3_media_queues.py) executed these instructions in Unicorn. It used private queue storage and distinct CP and AP addresses. It supplied the post-job bytes at the completion wait. It did not simulate the hardware operation. The source node and its class were test inputs.

| Input at the completion wait | Class 1 | Class 6 |
|---|---|---|
| Actual Vista record 44774 | Queue 4, 2,530 valid bytes | Queue 5, 2,530 valid bytes |
| Synthetic `6D` control of the same length | Queue 4, 2,530 valid bytes | Queue 5, 2,530 valid bytes |

Both headers took their expected branches. All four runs produced the same 64-byte job descriptor with these fixture addresses. No payload byte changed after the completion wait in these cases. With queue 0 empty or queue 4 full, class 1 consumed zero loan entries and published zero entries. See the [six case results](../work/g3-stock-media-elf-zcmywomx/cp-media-queue-replay.json).

This establishes the buffer exchange, not the physical job output or a Vista session. The AP code that supplies queue 0, reads queues 4 and 5, and writes USB remains unidentified. The CP code does not tell when the AP makes a used buffer available again.

There is a software reference for the job. One branch at `0x1937a–0x19392` copies each fragment to the next position in a contiguous buffer. Its peer at `0x19408` calls the same helper as the queue 4/5 path. Both give a descriptor with the total length to `0xbaec`. With discontiguous inputs of 3 and 16 bytes, the [CPU control](../work/g3-stock-media-elf-zcmywomx/cp-media-queue-fragment-control.json) produced exactly 19 bytes in list order. The hardware builder requested 19 bytes at offset 32 and marked the last link. The test stopped before submission. This supports a gather-copy interpretation. The physical hardware output remains unknown.

```sh
# Optional: Unicorn 2.1.4
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_g3_media_queues
```

## Can the stock packet readers route the actual Vista fragments to queues 4 and 5?

**No tested reader identified a Vista channel-1 fragment in five distinct verified transports.** The [packet comparison](../lab/scripts/verify_g3_mac_input.py) starts at the two stock CP packet wrappers. It runs before the hardware operation and before RLC reassembly. The [first pass](../work/g3-stock-media-elf-zcmywomx/mac-input-comparison.json) covered four distinct payloads. The [second-pilot pass](../work/g3-stock-media-elf-zcmywomx/mac-input-second-pilot.json) added the MCS-17 payload from `02.iq`. Both reports preserve the MCS-20 retransmission as a separate event.

The test recovered each packet from its original IQ file. All segmented packets passed all block CRCs and their transport CRC. The payload hashes and order match the physical G3 replay. Each wrapper received the unchanged packet at offset zero, first in Vista MAC byte order and separately in PHY output byte order. Radio mode and status were test inputs. No code submitted a job to hardware or supplied a decrypted packet.

| Stock packet wrapper and reader | Result |
|---|---|
| `0x223c4 → 0x219ae → 0x23938` | The reader expects a six-byte prefix and a table of six-byte headers before the payloads. Byte 1 must equal `6 + 6 × count`, with count greater than zero. All five Vista payloads failed this check in both byte orders. Vista puts its first length at offset 1 and interleaves headers with payloads. |
| `0x22460 → 0x23aa8` | The reader uses a count from the header copy. It returned error 8 for all five payloads in both byte orders. |
| `0x22460 → 0x23f74` | The reader rejected all five in Vista MAC byte order. In PHY output byte order, it accepted the MCS-20 packet and its repeat. All five descriptors had type 10. The field decoder assigns class 12 to this type, regardless of the payload. |

In the MCS-17 transport, the channel-1 fragment starts at byte 7 and spans 3,085 bytes. It is fragment 1 of sequence 44775, with the final flag set. None of the three readers emitted a range or reached the hardware job for this input in either byte order.

The MCS-20 result shows why a parser success code is insufficient. The five proposed byte ranges start at offsets 18, 147, 331, 493, and 588. Their lengths were 129, 184, 162, 95, and 223. The verified Vista record 44774 starts at **111** and has **2,530 bytes**.

On this input the wrapper reached `0x1eb44` with the **whole 3,622-byte transport** as both source and destination. It read two flags from a test object associated with the radio instance. Only `(1, 1)` changed the second boundary field from 0 to 588. The descriptor types, five ranges, and full transport length stayed the same. The test stopped before the job ran. These flags influence a pre-RLC job, but no result identifies this object as a bound Vista media session.

The radio control code owns that object. At `0x66c8e`, setup selects a fixed slot with a stride of 276 bytes per radio index. `0x17b74` attaches the pointer to the radio context. The reader at `0x14538` follows that attachment. The cleanup branches at `0x66c1e` and `0x66c44` unregister the parent context. Neither branch frees the slot or establishes that all its flags reset.

Three inert G3-native controls each returned the exact 32-byte payload extent, sequence 37, and the intended class (1 or 6). The other two readers in this dispatch, `0x22518` and `0x23c40`, emit types 14 or 15. The type-14 table and type-15 branch at `0x214c0` cannot select class 1 or 6. Other firmware, a different input envelope, or a change to the bytes before this stage can give different results.

```sh
make -C lab/native host
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_g3_mac_input
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_g3_mac_input --second-slot-pilot
```

## Next static work

1. Keep the class-14 `0x0201` HLC control route and the `0x0205`/`0x0206` HMAC release separate from the queue-4/5 media candidates.
2. Identify the AP publisher of queue 0 and the readers of queues 4 and 5 in a matching AP listing. Follow the returned base, offset, and length to the USB interface-3 writer. Queue 10 belongs to a separate branch.
3. Locate the actual G3 WLM `0x6d` constructor or the IPC object consumed before
   `libwlm_channel_recv`, then map its pointer/length fields back toward RLC.
4. Do not perform runtime observation yet. The now-proven class-14 tuple would
   observe a local object that is immediately released and would not advance the
   native Vista-to-G3 media path.
