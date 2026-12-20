# PropView / Eyepiece assessment for native Vista RF on Goggles 3

## Scope

Public repositories inspected locally:

```text
PropView
https://github.com/jbridges1308/PropView
commit 522c2c5bd5c94d0557c9eef10176caadc80d086f
license AGPL-3.0-or-later

Eyepiece receiver source (natartos PR #5)
https://github.com/grom-labs/natartos
commit f51ba1de3c288e4bd931928750f281b464577c9e
license AGPL-3.0
```

These sources are useful only for the post-RF video stage. They do not implement
Vista/Pigeon RF reception, LLR generation, FEC, RLC recovery, or Vista session
processing.

## What is already solved

The Eyepiece receiver proves a working Goggles 3 path:

```text
Annex-B H.264 or HEVC access unit
-> VC8000D hardware decoder through /dev/vdec0
-> ION-backed NV12 frame
-> /dev/dji_display VIDEO0 plane
-> Goggles 3 panels
```

The hardware path dynamically loads DJI's existing `libduml_hal.so` and
`libduml_vcodec.so` interfaces. `hwdec_submit()` copies one access unit into an
ION stream buffer, writes its byte length and timestamp, and submits it through
`duss_hal_vdec_decstrm`. Decoder callbacks transfer completed NV12 frame
objects directly to the display plane; the display callback returns ownership
to the decoder.

This means the project no longer needs to reverse-engineer the stock WLM-to-
display route merely to show an already recovered H.264 stream.

## Exact Eyepiece input contract

One `EP_STREAM` message precedes video:

```text
8-byte little-endian header: 'E', 'P', type=0x04, flags, u32 payload_length
payload: u16 width, u16 height, u8 codec, u8 fps, u16 reserved
codec 0 = H.264
codec 1 = HEVC
```

Each access unit uses `EP_VIDEO`:

```text
8-byte header: 'E', 'P', type=0x01, flags, u32 payload_length
12-byte metadata: u64 pts_us, u8 codec, three reserved bytes
remaining payload: one Annex-B access unit
flags bit 0: keyframe/IDR
```

The receiver has a 16-access-unit queue, drops late work, and waits for a
keyframe after overflow or decoder errors. The hardware stream buffer limits
one access unit to 1 MiB.

For an internal on-goggles producer, TCP and ADB forwarding are optional
wrappers. A Vista receiver running on the G3 AP could either connect to the
loopback socket or call the same queue/decoder boundary directly.

## What it changes

Before this source, the expected final chain was:

```text
RLC SDU -> stock CP/AP WLM producer -> stock WLM consumer -> unknown renderer
```

The shorter candidate is now:

```text
Vista RF -> G3 L1C/CP or AP receiver -> complete Vista H.264 access unit
-> minimal internal IPC/loopback -> Eyepiece hardware decode/display boundary
```

The stock WLM packet constructor and data-type-0 route become optional. A safe
CP-to-AP export is still required if Pigeon decoding completes in CP. If the
receiver completes on the AP, it can feed Eyepiece directly.

## What it does not change

The critical native-RF blockers remain:

- exact Pigeon reference/resource mapping,
- held-out channel NRMSE still about 0.71,
- no constellation separation from paired matched nulls,
- no coding-ready labelled-bit LLRs,
- payload scrambling/rate matching/HARQ/CRC unknowns,
- no CRC-valid transport block,
- no RF-derived complete H.264 access unit.

PropView therefore shortens the final display stage but does not shorten the
current PHY/FEC critical path.

## Integration constraints

- The public code is AGPL. Keep it as an external reference until the project
  chooses whether to use, modify, or reimplement the boundary under compatible
  terms.
- The published launcher uses temporary root, SELinux changes, `/vendor`
  staging, `LD_PRELOAD`, and a `dji_glasses` restart. Do not deploy that full
  launcher as part of RF investigation.
- A minimal eventual integration should isolate only the tested decoder and
  display calls needed for one owned-device session and restore stock state.
- Eyepiece expects declared dimensions before the first frame. The actual Vista
  SPS/resolution/profile must be measured from RF-derived access units rather
  than assumed to be 1920x1080 at 100 fps.
- The display has no general plane scaler in this implementation. A lower
  resolution can be shown 1:1 and centered, but full-panel scaling may need a
  separate proven path.

## Revised priority

1. Continue G3-native PHY/channel/FEC work until a CRC-valid Pigeon block exists.
2. Recover one complete RF-derived Annex-B access unit and parse its SPS/PPS.
3. Find the smallest safe CP-to-AP export only if decode completes in CP.
4. Validate the recovered access unit against the Eyepiece decoder contract
   offline first.
5. Perform a bounded on-device display proof only after a real RF-derived access
   unit exists. Do not use USB video as evidence of native RF reception.
