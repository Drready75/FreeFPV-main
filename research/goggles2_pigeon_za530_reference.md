# Goggles 2 `pigeon_za530` firmware reference

## Artifact boundary

The supplied archive was inventoried locally without using a network service:

```text
archive  /Users/sehrawe/Downloads/pigeon_za530.7z
size     6,319,186 bytes
SHA-256  9cd5ecae8a002cebe79c34937285c2682d9016767bb47cb54972b373aff1c8be
```

Archive members:

```text
pigeon_za530/cp.img                  6,318,304 bytes
pigeon_za530/rta7_nvram_r2.bin           2,096 bytes
```

Only `cp.img` was extracted. The NVRAM member was deliberately excluded because it is unnecessary for code analysis and may contain device-specific data.

```text
cp.img SHA-256  df46a2703984951eee8164d92fe20a1931fdcbaf44f54c820531820207949bf5
```

The image is an IM*H v2 `cp`/`TKRN` container with eight segments. The known public key identifier `TBIE-2020-02` produced coherent A32/DSP images without a decrypted-checksum failure. Header signature authenticity was not verified because no matching authentication key was supplied.

| Segment | Load address | Size | SHA-256 |
|---|---:|---:|---|
| RTOS | `0x10020000` | 3,819,124 | `e877b1e355f69cdfb781718fa606b8e537bcf661e742bbcbf147e2e75e2afb2a` |
| M0IM | `0x0fffc000` | 6,112 | `fae19f3ccedec42abec16c1e070851d5b68c2c62eddf95659993fed4c06d929b` |
| X164 | `0x12804000` | 1,007,584 | `508553d3b1798a1c24ec4a778a251ca9fa3695da7f974d8a475bf0e2f57c2a3c` |
| X450 | `0x12a04000` | 928,704 | `e849e7bd5e4371bd561d1a3861eb4c47ec5ea2edaed74c2994bb226284ea3261` |
| X451 | `0x12c04000` | 482,272 | `2161242fa9b36f8b8282b5505dc9dd6623e169268b88f9939ece05c0fb41` |
| SHRI | `0xfffc2000` | 56 | `abfe06630d8b61835cffc1653eb051f11b21cbd0e4b010a284a914f822716abc` |
| PHYS | `0x0bbd6000` | 8,192 | `3f918e2c7deb57d628e5536c5ada0d37b7c19e86b7e8f1414b5602b34f0923c1` |
| RFNV | `0x0bb66000` | 65,536 | `bc75b12498a3c85f57eba9c1bd7d676a151055411d94659ae87abf559c6d2b14` |

Raw extracted files remain under ignored `work/goggles2-pigeon-za530-reference/`.

## Why this image is valuable

The RTOS includes the receive-side Pigeon stack and a ground/display media stack in one A32 image. Strong anchors include:

```text
../../../../protocol/P1/src/dji_am.c
../../../../protocol/P1/src/dji_mac.c
../../../../protocol/P1/src/media_mac_if.c
proc_ap_cp_set_v1_route_strategy:from %d to %d
[mac_2_media] ... pkt_len ... total_len ...
MAC_MEDIA_RX
MAC_MEDIA_TX
duss_srv_videoIn_rbuff_sema_start
duss_srv_videoIn_rbuff_sema_end
```

The image shares large exact blocks with `cp_RTOSc.bin` and `cp_RTOSd.bin`, but adds later ground/display code. It is therefore a stronger semantic reference than source-path strings alone.

## V1 route-strategy control

The route-strategy command handler starts at file offset `0x1d1ccc`, runtime address `0x101f1ccc`. It reads command bytes at input offsets `+1..+4`. Command class `2`, length byte `1`, updates one byte at:

```text
global structure  0x110ca970
route field        0x110ca9b8  (structure +0x48)
```

The closest supplied cross-version image, `cp_RTOSc.bin`, has the equivalent handler at file offset `0x1c2cf4`, runtime `0x101e2cf4`, and route field `0x1104dedc`.

This is a policy selector, not a PHY compatibility switch. Several MAC receive paths consume it.

## First complete RLC/MAC SDU contract

A receive-list consumer at file offset `0x1b0c78`, runtime `0x101d0c78`, loads a completed node and calls the route predicate at `0x1022bbe8`. The predicate receives:

```text
r0  route/media class supplied by the caller
r1  completed node +0x22 byte
r2  completed node +0x23 byte
r3  V1 route-strategy byte
```

For route/media classes `0..2`, node `+0x23 == 1`, and route strategy `0`, it returns true. Route strategy `1` rejects that branch. Other classes have additional mode gates.

On acceptance it calls `0x1022bd90`. That function establishes the first complete SDU ownership contract:

```text
completed node +0x04  first fragment
completed node +0x10  total SDU length
completed node +0x14  media/channel selector byte

fragment +0x14        data pointer
fragment +0x1c        fragment length
fragment +0x34        next fragment
```

`0x1022bd90` allocates exactly `completed node +0x10` bytes, walks every fragment, copies each `fragment +0x1c` byte range from `fragment +0x14`, and advances by the copied length. It then calls `0x1022a284` with:

```text
r0        1
r1        completed node +0x14 selector
r2        total SDU length
r3        contiguous SDU pointer
stack[0]  1
```

The contiguous temporary is freed after the call. The caller then removes and frees the original completed node.

The closest `cp_RTOSc.bin` equivalents are:

```text
receive consumer       0x101c3fec
route predicate        0x10218f08
contiguous handoff      0x10219064
node selector bytes     +0x1e and +0x1f
```

The field shift between versions is now explicit and prevents blindly applying one build's structure offsets to another.

## CP media encapsulation

For the accepted call above, `0x1022a284` constructs a `0x55`-prefixed frame around the complete SDU:

```text
outer header size       11 bytes before the media subheader
media subheader         selector byte, then u16 SDU length
payload                 complete contiguous SDU
reserved/check bytes    2 bytes after the payload
allocated size          SDU length + 16
```

The route-1 path adds `9` to the selector before storing it. The function computes header and trailing checks, puts the frame in an RTOS message object of type `0x3202`, and enqueues it through `0x10196b04` with queue/channel `15`.

This proves the complete SDU-to-CP-IPC producer boundary. The `0x55` frame is an internal envelope; it is not the WLM `0x6d` packet header.

## WLM packet evidence in the same receive stack

The ground/display side contains a dedicated Pigeon MAC-to-media validator at file offset `0x636fc`, runtime `0x100836fc`. It:

1. copies exactly 16 bytes from the candidate packet,
2. calls the header recognizer at `0x1007c1b8`, which requires magic `0x6d`,
3. extracts a 20-bit packet-length field from the copied header, and
4. requires that field to equal the completed node's total length at `node +0x10`.

Its error path is anchored by:

```text
[mac_2_media] ERROR2 pkt_len %d total_len %d is not right
```

A neighboring path at `0x10083780` handles older `0x4d`/`0x5d` media headers. The higher parser at `0x10083d48` selects between that legacy path and the `0x6d` path.

This independently confirms that stock Pigeon ground firmware recognizes the same 16-byte, `0x6d`-magic WLM packet family already recovered from Goggles 3 `libwlm.so`. A direct static call chain from queue 15's consumer to `0x100836fc` still needs closure, so the current evidence does not yet prove that every accepted SDU is itself a WLM packet.

## Named transport and media tasks

The firmware task table gives exact task entries:

| Task | Entry |
|---|---:|
| `DMI_15_RX` | `0x1007df48` |
| `DMI_15_TX` | `0x10082148` |
| `MAC_MEDIA_RX` | `0x10084500` |
| `MAC_MEDIA_TX` | `0x100847d0` |

`DMI_15_TX` receives internal messages and writes them through DMI port `0x25`. `DMI_15_RX` reads the reciprocal port, checks the four-byte transport marker `mdia`, and dispatches its command field. `MAC_MEDIA_RX` receives type `0x3509` media objects and routes them through the ground media path. These names turn the previously anonymous transport loops into stable cross-version anchors.

The route handoff's destination `15` is a kernel queue ID, not the number in a
DMI task name. The task descriptors identify `DMI_15_RX`, `DMI_15_TX`,
`MAC_MEDIA_TX`, and `MAC_MEDIA_RX` with IDs `0x97`, `0xe9`, `0xa2`, and `0x50`
respectively. Therefore the previously suspected direct
`destination 15 -> DMI_15_TX -> DMI_15_RX -> MAC_MEDIA_RX -> WLM` route is
contradicted by the queue IDs and message types. The unresolved task is to
identify destination 15's actual consumer and determine whether it converts
message type `0x3202` into the `0x2004` object consumed by `MAC_MEDIA_TX`.

### From `MAC_MEDIA_TX` to the codec ring

The `0x2004` branch at `0x10084868–0x1008488c` takes the completed node from message `+0x18`. Selector 1 selects ring 0. `MAC_MEDIA_TX` reserves a slot at `0x10084ad0` and submits the fragments at successive offsets in its buffer. At `0x10085058` it calls `0x1023e184` to publish the length, advance the write index, and signal the reader.

The 12-byte slot contains a pointer, a length, and a flag. The reader at `0x1023e248` leaves the read index in place. Helper `0x100bf500` gives the pointer and length to the codec. Release at `0x100bf75c → 0x1023e368` frees the buffer, clears the entry, and advances the read index.

The codec has a conditional call from `0x100b7cbc` to `0x100b1cec`. The traced stock configuration refresh clears its enable flag. The ring trace does not establish execution of that transform on Goggles 2. The [V1 comparison](g3_wlvdec_input_contract.md#cross-generation-check-and-remaining-edge) identifies the enabled branch on V1. Neither image establishes a G3 session or the owner of queue 15.

### HLC session configuration on V1 and Goggles 2

**The `HLC` task (ID `0x6f`) handles a session indication in both builds.** Its receive loop dispatches RTOS message type `0x3001`. Within that message, operation `0x1a` can reach the media configuration setter.

| Build | HLC task entry | Dispatch of `0x3001` | Operation `0x1a` | Setter |
|---|---|---|---|---|
| V1 | `0x10055a5c` | `0x1005fde4` | Case block `0x10063d20` | `0x100356b0` |
| Goggles 2 | `0x1019ecf8` | `0x101bd730` | Handler `0x101b7b94`, diagnostic `recv_session_key_ind` | `0x1023a300` |

V1 passes its task argument and the received message separately. Goggles 2 uses a selector in the message to choose one of two contexts. Each getter returns a fixed reference. V1 also has a `UAV_SESSION_KEY_IND` case in message type `0x2005`, operation `0x22`. A separate Goggles 2 handler at `0x10229f84` references `pt_session_key_update` and can call the same setter.

Each build also has a path that sets up the HLC context before it registers the HLC task:

- **V1:** The initializer in `dji_hlc.c` (`0x10059dd8`) calls `0x1009e0cc`, which can call the setter.
- **Goggles 2:** The initializer in `dji_hlc_p1.c` (`0x101e9bb0`) calls `0x10114f70`. Its conditional path through `0x10114d78` and `0x1011499c` reaches the setter.

These calls establish session configuration at HLC setup and on control updates. The trace identifies neither the original context allocator nor a session-open or teardown event. It does not establish that a live media start causes the indication or that the codec processes a record at that time.

**Who sends the HLC message?** In both reference builds, the receive-side producer of `0x3001` is the `MAC` task, ID `0x9f`. It assembles a completed control record. The receive-side MAC preserves the operation in that record. It does not create operation `0x1a` at the queue post.

| Build | Local receive path |
|---|---|
| V1 | MAC calls the record handler at `0x1008a140`. It allocates a `0x3001` envelope and posts it at `0x10082170`. The post helper reads the destination from the HLC context. The [pinned startup image](fec_offline_audit.md#L118-L123) supplies task ID `0x6f`. The HLC initializer writes that ID at `0x10059eb0`. The MAC initializer retains a reference to the same context at `0x10079710`. |
| Goggles 2 | MAC input `0x070b` reaches the completed-record handler through `0x1020e6ec → 0x1006b528`. The selector-5 branch builds `0x3001` and checks the assembled length at `0x1006b1fc`. It posts the same object to literal task ID `0x6f` at `0x1006b238–0x1006b240`. On acceptance, the queue clears the sender's pointer. |

The transmit path has a different local envelope. Operation `0x19` can cause HLC to construct operation `0x1a` and send it as `0x2002`. The trace does not pair a particular transmission with a reception. It identifies the normal control-message producer, but supplies no live Vista session on G3.

**Reset and release:** V1 HLC passes its retained task argument to a reset helper at `0x100568fc`. The helper calls the setter at `0x1004cd18`. Both builds also dispatch message `0x3004`, operation 0, to a handler with the diagnostic “reset hlc to idle.” Both return to the same HLC receive loop. Neither idle handler directly calls the media setter. None of the 12 direct V1 setter callers or 11 direct Goggles 2 setter callers establishes release of a per-link media context. Its lifetime across loss of the radio link remains unknown.

To reproduce the checks on the two pinned images, run:

```sh
python3 -m tools.verify_pigeon_phy_control --cp work/fw/cp_RTOS.bin \
  --goggles2-cp work/goggles2-pigeon-za530-reference/key-check/TBIE-2020-02/cp_RTOS.bin
```

#### G3: the HLC task controls the pre-RLC transport reader

The [deterministic G3 CP/CP2 images](g3_cp_loaded_trace.md#evidence-boundary) contain neither Pigeon ASCII label: `recv_session_key_ind` or `UAV_SESSION_KEY_IND`. The CP task `hlc` (ID `0x0b`, entry `0x3b58`) takes its default branch for `0x3001`. It dispatches type `0x0201` to `0x2f004`.

**G3 also has a radio control producer.** Task `mac_rx` (`0x06`) gives a completed class-0 or class-14 radio SDU to `0x233d0`. For operation `0x1a`, the helper creates envelope `0x0201` at `0x23416` and posts that object to `hlc` at `0x23494`. HLC receives it at `0x3b88`. Its operation dispatch calls `0x3125c` at `0x2f1ba`. The [RTOS registration loop](g3_cp_loaded_trace.md#task-and-queue-boundary) confirms `hlc` as the destination. ID `0x05` in the earlier trace belongs to `platform`.

| G3 HLC input | Verified branch and effect |
|---|---|
| `0x0518` | `0x1d53c → 0x6206c` gets the attached radio context through `0x14532`. It sets the first flag and clears the second. |
| `0x0201`, operation `0x1a` | Handler `0x3125c` uses the radio accessor and emits diagnostic `0x21e7`. Both Pigeon indication handlers emit that diagnostic. This supports a related control handler. The G3 event name remains unknown. |
| `0x0201`, operation `0x19` or `0x66` | Handlers `0x3140c` and `0x312e4` get the same context. Each can set the second flag through `0x61d48 → 0x62064` or clear it through `0x61caa → 0x62064`. The set path references `hlc_lrrc.c`. |

The reader at `0x24180` gets the context through `0x14532`. Its next call, to `0x100d4`, checks the two flags that these HLC branches write. This establishes a normal radio-control lifecycle. The [verified reader boundary](g3_cp_loaded_trace.md#can-the-stock-packet-readers-route-the-actual-vista-fragments-to-queues-4-and-5) is the **whole transport before RLC reassembly**. No traced edge connects this policy change to a legacy media service that consumes a reassembled Vista record, or to live video startup.

## Next use

1. Map queue/channel 15's consumer and close the `0x55` internal envelope to the `0x6d` MAC-to-media validator.
2. Use the proven Pigeon node semantics, not raw offsets, to identify the equivalent complete-SDU object in the G3 Thumb CP route.
3. Match G3's downstream send call against this contract: fragment chain, total length, selector, contiguous copy, then IPC.
4. Compare Pigeon X164/X450/X451 receive tables with the earlier Vista images using typed logical ranges.
5. Keep NVRAM, RFNV contents, credentials, and device-specific values outside reports and commits.
