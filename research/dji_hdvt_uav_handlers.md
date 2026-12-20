# `dji_hdvt_uav` liveview and SDR-debug handlers

## Scope and method

This is offline static analysis of:

- AP path: `work/vista-live/system/bin/dji_hdvt_uav`
- AP SHA-256: `fc1d833ba6c8e8935b3f5778085b43a0889dc0bcacabadb431e200967480ceb0`
- AP format: stripped ARMv7 32-bit little-endian PIE, predominantly Thumb-2
- CP path: `work/fw/cp_RTOS.bin`
- CP SHA-256: `500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97`
- CP format/base: raw little-endian ARM A32 loaded at `0x10020000`; CP VA = file offset + `0x10020000`

Neither target was executed. AP evidence came from ELF metadata, relocations, Thumb-2 disassembly, position-independent string references, and initialized dispatch data. CP evidence came from A32 disassembly, literal references, message/jump-table reconstruction, and complete direct-reference scans of the recovered state byte. `tools/analyze_hdvt_handlers.py` reproduces the AP hash, bounds, group-table derivation, dispatch records, wrapper transfers, and direct control-flow edges.

**Current verdict:** CP class-3 command `6` dispatches to a no-op and is not a read oracle.
The liveview/VT-quality control selects between two existing radio/video-transport strategies; it
does not start an encoder or open an AP-visible H.264 route. The AP handler descriptions below show
what was requested and awaited, not proof that the CP implements the requested read.

AP addresses below are ELF virtual addresses before runtime load bias. CP addresses are load VAs and include the corresponding file offset where useful. Half-open function bounds exclude adjacent literal pools.

## Function bounds

| Inferred name | Bounds | Boundary evidence |
|---|---:|---|
| `hu_hdvt_liveview_mode_set` | `[0x079c0, 0x07aec)` | Prologue at `0x79c0`; final `pop.w {...,pc}` at `0x7ae8`; literal pool begins at `0x7aec`. PIC references at `0x79d6/0x79e4`, `0x7a4a/0x7a54`, and `0x7a96/0x7aa0` resolve to the `hu_hdvt_liveview_mode_set` `__func__` string at `0x26898`. |
| `hu_hdvt_liveview_mode_get` | `[0x081ac, 0x08334)` | Prologue at `0x81ac`; final `pop.w {...,pc}` at `0x832e`, followed by alignment at `0x8332`; literal pool begins at `0x8334`. PIC references resolve to `hu_hdvt_liveview_mode_get` at `0x264d0`. |
| `hdvt_sdr_debug_read` | `[0x14b3c, 0x14c60)` | Prologue at `0x14b3c`; final `pop.w {...,pc}` at `0x14c5c`; literal pool begins at `0x14c60`. Its log reference resolves to `hdvt_sdr_debug_read: processor_source ...` at `0x23a3c`. |
| `hdvt_sdr_debug_write` | `[0x14c90, 0x14d7c)` | Prologue at `0x14c90`; final `pop.w {...,pc}` at `0x14d78`; literal pool begins at `0x14d7c`. Its log reference resolves to `hdvt_sdr_debug_write: processor_source ...` at `0x23ae8`. |

The `.ARM.exidx` entries corroborate the surrounding code regions but are not sufficient alone for all four starts because the linker merged unwind-compatible adjacent functions. Prologues, epilogues, literal-pool boundaries, string references, and dispatch/call references establish the tighter bounds above.

## DUSS dispatch records

### How group and command IDs are proven

The DUSS client initializer at `0xdff8` constructs parallel group arrays and passes them to `duss_event_create_client` at `0xe2b6`:

- `0xe23c`: load the PIC delta at `0xe548`.
- `0xe240`: add PC, resolving the table address to `0x2b9d8`.
- `0xe244`: store that table pointer at `r7 + 0x24`. Because `0x24 / 4 = 9`, this is group index `0x09`.
- `0xe266`: load `0xf2`.
- `0xe270`: store `0xf2` at `r6 + 0x24`, giving group 9 a span of 242 command records.
- `0xe2a6` and `0xe2b0`: move the pointer and span arrays into arguments 2 and 3 of `duss_event_create_client`.

Each command record is 12 bytes. The next group's table begins exactly at `0x2b9d8 + 0xf2 * 12 = 0x2c530`, independently confirming the record count and stride. Therefore `command_id = (record_va - 0x2b9d8) / 12` is statically fixed, not inferred from naming.

| Handler | DUSS group | DUSS cmd | Record VA | Three record words | Destination |
|---|---:|---:|---:|---|---|
| `hdvt_sdr_debug_read` | `0x09` | `0x26` | `0x2bba0` | `0000a3f5 00000000 00000000` | Thumb wrapper `0xa3f4`, then `bl 0x14b3c` at `0xa40a` |
| `hdvt_sdr_debug_write` | `0x09` | `0x27` | `0x2bbac` | `0000a3e9 00000000 00000000` | Thumb wrapper `0xa3e8`, then tail `b.w 0x14c90` at `0xa3f0` |
| `hu_hdvt_liveview_mode_set` | `0x09` | `0x34` | `0x2bc48` | `000079c1 00000000 00000000` | Thumb entry `0x79c0` |
| `hu_hdvt_liveview_mode_get` | `0x09` | `0x35` | `0x2bc54` | `000081ad 00000000 00000000` | Thumb entry `0x81ac` |

The low bit in each initialized function pointer selects Thumb state. The debug wrappers bind fields from the process context before transferring control to the named implementations; the records do not point directly to `0x14b3c` and `0x14c90`.

## Common DUSS message layout used by these handlers

The handlers consistently treat the incoming DUSS object as:

```text
message + 0x0c: uint16_le payload_len
message + 0x10: uint8_t payload[payload_len]
```

The named handlers perform no minimum-length check before reading their required fields. The common CP sender at `[0x12a58, 0x12c58)` does enforce only a maximum: at `0x12a72`–`0x12a82`, it rejects `payload_len + 7 > 1024`, so the largest forwarded payload is 1017 bytes. That check occurs after the handlers have already read and sometimes rewritten fixed payload fields.

The following CP-send tuples use the exact register values at each `bl 0x12a58`. The semantic name of argument 1 is not present, so it is labeled `class` rather than guessed:

```text
hdvt_send_cmd_to_cp(cp_fd, class, command, payload, payload_len, log_tag)
```

The common sender builds a seven-byte frame, copies the payload, and calls imported `write()`. It does not open a DMI device.

## `hu_hdvt_liveview_mode_set`

### Request and CP forwarding

The intended DUSS payload is one byte:

```c
struct liveview_mode_set_request {
    uint8_t mode; // payload + 0; read at message + 0x10
};
```

Evidence:

- `0x7a0c`: reads `message[0x10]` for the `recv liveview mode set cmd %d` log.
- `0x7a26`: reads the DUSS payload length from `message + 0x0c`.
- `0x7a34`–`0x7a3e`: sends `(class=1, command=0x21, payload=message+0x10, payload_len=message.payload_len, log_tag=0x56)`.
- The failure string resolves to `SDR_AP_CMD_SDR_VT_QUALITY_SET_REQ`; the success string says `set liveview mode to cp success`.

The whole declared payload is forwarded, not a forced one-byte payload.

### Control flow and response

1. `0x7a1a`–`0x7a24`: require a non-null CP state/handle at `context + 0x32d4`. If absent, branch to `0x7ad6` and return `-1001` without calling a DUSS response helper.
2. `0x7a3e`: send CP command `0x21`.
3. Nonzero send result follows `0x7a44`–`0x7a8a`, logs failure, and calls `duss_event_resp_err(event, message, 0xe6, 0)`.
4. Zero send result follows `0x7a90`–`0x7ad0`, logs success, and calls `duss_event_resp_ok(event, message)`.
5. There is no CP acknowledgment wait in this handler. “Success” means the common sender accepted/wrote the frame, not that a CP-side mode transition was semantically accepted.

### Validation

There is no handler-level check for:

- `payload_len >= 1` or `payload_len == 1`;
- an allowed `mode` set or numeric range;
- extra payload bytes.

Only the common 1017-byte maximum and the CP-handle/send-result checks apply in this binary.

## `hu_hdvt_liveview_mode_get`

### Request, CP response, and DUSS response

The DUSS request payload is unused. At `0x8224`–`0x822a`, the handler sends `(class=1, command=0x20, payload=NULL, payload_len=0, log_tag=0x56)`. Its diagnostic names this `VT_QUALITY_GET_REQ`.

Before sending, it writes sentinel `0xff` to `context + 0x32b2`. On a received CP response, the CP dispatcher case at `0xfd4c`–`0xfda8`:

- copies one response byte to `context + 0x32b2` at `0xfd6a`;
- signals event bit `0x80` through `duss_osal_event_set` at `0xfda8`/`0xf3ec`.

Control flow:

1. `0x8202`–`0x820a`: require `context + 0x32d4`; if absent, return `-1001` at `0x831c` without an explicit DUSS response.
2. `0x822a`: send CP command `0x20`. A nonzero result goes to the common DUSS error path.
3. `0x8268`–`0x8278`: call `duss_osal_event_wait(event, 3, 0x80, 0x30d40)`. The raw timeout argument is 200000; its time unit is external to this binary.
4. A wait failure, or a value still equal to sentinel `0xff`, calls `duss_event_resp_err(event, message, 0xe6, 0)` at `0x830c`–`0x8316`.
5. Otherwise `0x82c8` stores the returned byte locally and `0x82fc`–`0x8306` calls `duss_event_resp_data(event, message, &mode, 1)`.

There is no request-length check and no range/enum validation on the returned mode byte.

## CP trace for class `1`, commands `0x20`/`0x21`

### Wire parser and command dispatch

The AP sender's `class=1` is encoded in the top two bits of wire byte 5, and command `0x20` or `0x21` is wire byte 6. The CP parser at `0x1002a98c` (file `0x0a98c`) reconstructs the same layout:

- `0x1002aa0c`–`0x1002aa20`: reads and verifies magic `0xfeedface`.
- `0x1002aa44`–`0x1002aa54`: recovers the 10-bit data size from wire bytes 4–5.
- `0x1002aae4`: creates internal message type `0x2005`.
- `0x1002aaf8`–`0x1002ab18`: copies the command byte followed by any request data to internal message offset `+0x40`.
- `0x1002ab1c`–`0x1002ab38`: records the other header fields, including `class` at internal message offset `+0x23`.

The processor at `0x10051ddc` (file `0x31ddc`) reads the command from message `+0x40`. Its branch table covers commands `0x06` through `0x43`:

| CP tuple | Jump-table entry | Target |
|---|---:|---:|
| class `1`, command `0x20` (`VT_QUALITY_GET`) | `0x10051eec` (file `0x31eec`) | `0x10053f8c` (file `0x33f8c`) |
| class `1`, command `0x21` (`VT_QUALITY_SET`) | `0x10051ef0` (file `0x31ef0`) | `0x10053c64` (file `0x33c64`) |

The parser retains the class field in the internal message, while this processor selects the two handlers by command byte. The listed trace is the class-1 path emitted by `dji_hdvt_uav`.

### State, default, and GET response

The persistent-for-this-boot state byte is `0x10c6e39e`, offset `+6` in the global object based at `0x10c6e398`.

- `0x100393ec` (file `0x193ec`) initializes it to **`1`**. The initialization sequence calls this global initializer at `0x1005a598`, then builds the downstream strategy records at `0x1005a5a0`.
- GET reads the byte at `0x10053f90`–`0x10053f94` and, on the UAV role (`context[1] == 0` at `0x10053fb0`–`0x10053fbc`), calls the response builder at `0x1004ac50`.
- The response builder writes response command `0x97` at `0x1004acd4`–`0x1004acd8` and the raw state byte immediately after it at `0x1004acdc`–`0x1004ace4`. The AP receive case then returns exactly that one state byte to the DUSS caller, as described above.

No NVRAM/file write is reachable from either handler. Reinitialization restores `1`; SET is a runtime setting. The boot default therefore selects the nonzero strategy: record `+0x00` is `1000` or `500`, `+0x6a` is `20`, and `+0x69` is `1` as detailed below.

### Accepted SET values and validation behavior

For the expected one-byte request, the command is at internal message `+0x40` and the value is at `+0x41`. SET does the following on the UAV role:

1. `0x10053c68`–`0x10053c84` reads and logs the value.
2. `0x10053c88`–`0x10053c94` requires `context[1] == 0`; a non-UAV role skips the update.
3. `0x10053c98`–`0x10053ca4` stores the **raw byte** at `0x10c6e39e`.
4. `0x10053ca8`–`0x10053cb4` tests only whether the byte equals zero.

There is no range, enum, or exact-length check. Consequently, the CP consumes all byte values `0x00`–`0xff` without rejection, but implements only two behavioral classes. One AP-side sentinel collision affects readback:

| Raw byte | CP state and strategy | DUSS GET result |
|---:|---|---|
| `0x00` | stored as `0x00`; zero strategy | returns `0x00` |
| `0x01`–`0xfe` | exact byte stored; nonzero strategy | returns the exact byte |
| `0xff` | stored as `0xff`; nonzero strategy | CP echoes `0xff`, but AP `0x827e`–`0x8284` mistakes it for the pre-request sentinel and returns error `0xe6` |

Thus all 256 bytes are consumed by SET, but only `0x00`–`0xfe` are successfully observable through this AP GET handler. This is consumption, not acknowledged semantic acceptance. The AP SET handler returns success after writing the CP frame and does not wait for a CP acknowledgment. Both AP and CP also read the first value byte without enforcing the intended exact one-byte payload; extra bytes are ignored by this handler, while a missing byte is not safely rejected.

### Downstream effect: MAC/video-transport strategy records

SET rewrites four records, indexed `0..3`, at:

```text
context + 0x2f8cc8 + index * 0x300
```

The updates are immediate and match the initialization logic at `0x1006926c`–`0x100693f4` (file `0x4926c`–`0x493f4`):

| Record field | `0x00` strategy | Any nonzero strategy | Evidence |
|---:|---:|---:|---|
| `+0x00` (`u16`) | `900`, or `400` when secondary global `0x1020089d == 1` | `1000`, or `500` when that global equals 1 | SET `0x10053cc4`–`0x10053d1c`, `0x10053e48`–`0x10053ea0`; init `0x1006927c`–`0x100692c4`, `0x1006933c`–`0x10069384` |
| `+0x6a` (`u16`) | `40` | `20` | SET `0x10053d20`–`0x10053d40`, `0x10053ea4`–`0x10053ec4` |
| `+0x28` (`u32`) | `250000` | `250000` | literal at `0x10053e38`; stores at `0x10053d44`–`0x10053d64` and `0x10053ec8`–`0x10053ee8` |
| `+0x0a` (`u16`) | reset to `0` | reset to `0` | `0x10053d68`–`0x10053dc0`, `0x10053eec`–`0x10053f44` |
| `+0x69` (`u8`) | `0` | `1` | `0x10053dc4`–`0x10053de4`, `0x10053f48`–`0x10053f68` |

Initialization also sets record `+0x2c` to `50000000` at `0x10069300`–`0x10069318` / `0x100693c0`–`0x100693d8`; SET leaves that field unchanged.

The record family belongs to the radio-link scheduling/quality path, not the encoder configuration path:

- `0x10037d08` reads strategy flag `+0x69` while recalculating all four records on link-state changes. It selects metric helper `0x10068fb4` for zero and `0x1006b674` for nonzero. In this build those helpers both return `0` for inputs `1..4` and `0xff` otherwise, so this selector alone has no differing result for those normal inputs.
- `0x1005aeec`–`0x1005af30` consumes `+0x6a` as a bound for the adjacent `+0x6c` runtime value.
- The same context is initialized by `0x10069000`, adjacent to frequency/bandwidth tracking diagnostics at `0x10068f50` and MAC/HLC transport logic. The four-record stride and callers on frequency/bandwidth state changes are consistent with per-priority transport policy.

The exact engineering names and units of record fields `+0x00`, `+0x28`, and `+0x6a` are not present, so they are intentionally not labeled as bitrate, latency, or packet-count values. The proven effect is selection between two radio/video-transport quality strategies.

### Encoder and AP-visible video verdict

No accepted byte creates an AP-visible transmitter H.264 path or routes data to `/dev/dmi_data_video` or `/dev/dmi_liveview_store`:

1. A complete direct-reference scan of state object `0x10c6e398` finds the quality byte `+6` only at initialization (`0x100393ec`), GET response construction (`0x1004ace0`), SET (`0x10053ca4`), strategy initialization (`0x10069270`), and the corresponding GET read (`0x10053f94`). No VENC, H.264, ISP, DMI media, or liveview function reads it.
2. SET calls only the diagnostic helper at `0x100227a8`; all functional effects are stores into the four transport records. It does not call the CP VENC/codec, DMI media-store, liveview, or video-output code.
3. GET returns over the AP/CP command-message path. In the AP ELF, this service references `/dev/dmi_msg_local_cmd` and `/dev/dmi_msg_amt_cmd`; it contains no `/dev/dmi_data_video` or `/dev/dmi_liveview_store` path.
4. The CP image contains separate media/liveview code and `ThreadDmi15MediaStoreCmdRx` diagnostics, but neither quality handler has a control-flow or state-reference edge to it.

The setting can change scheduling/quality behavior for an already active over-air VT stream and could therefore alter delivery quality, loss behavior, or responsiveness. It does not start an encoder, expose the transmitter's encoded bytes to Linux, create a DMI node, or redirect the stream into either AP-visible video device.

## `hdvt_sdr_debug_read`

### DUSS request layout

The handler reads this packed, little-endian layout without checking its minimum six-byte length:

```c
struct sdr_debug_read_request {
    uint8_t  processor_source; // payload + 0
    uint8_t  data_type;        // payload + 1
    uint32_t address;          // payload + 2, unaligned little-endian load
} __attribute__((packed));
```

At `0x14b46`–`0x14b56`, it reads those fields. At `0x14ba4`–`0x14bae`, it rewrites the same DUSS payload buffer into the CP order:

```c
struct cp_sdr_debug_read_request {
    uint32_t address;          // payload + 0
    uint8_t  processor_source; // payload + 4
    uint8_t  data_type;        // payload + 5
} __attribute__((packed));
```

It then calls the common sender at `0x14bbc` with `(class=3, command=6, payload=message+0x10, payload_len=message.payload_len, log_tag=0x56)`. The outgoing length is the caller-declared DUSS length rather than a hard-coded six.

### CP response and control flow

1. A nonzero send result follows `0x14bc2`–`0x14bec` to the DUSS error path.
2. A zero send result calls `duss_osal_event_wait(event, 3, 1, 0x30d40)` at `0x14bee`–`0x14bf8`.
3. The CP receive case at `0xf3bc`–`0xf3d2` copies a little-endian 32-bit value from CP payload offset `+1` into the result object reached through GOT slot `0x29dd0` (runtime object VA `0x2fdb4` in this image), then signals event bit 1.
4. On send or wait failure, `0x14c40`–`0x14c4a` calls `duss_event_resp_err(event, message, 0xe7, 0)`.
5. On event success, `0x14c2e`–`0x14c3a` calls `duss_event_resp_data(event, message, result_object, 4)`.

The named handler has no explicit response-size/status/sentinel check after the event fires.

### Validation

There is no handler-level validation of:

- minimum or exact request length;
- `processor_source` or `data_type` enum values;
- address range, alignment, or an allowlist.

The only visible bounds check is the common CP sender's maximum payload length. Any CP-side validation is outside this ELF.

## `hdvt_sdr_debug_write`

### DUSS request layout

The handler reads this packed, little-endian layout without checking its minimum ten-byte length:

```c
struct sdr_debug_write_request {
    uint8_t  processor_source; // payload + 0
    uint8_t  data_type;        // payload + 1
    uint32_t address;          // payload + 2
    uint32_t value;            // payload + 6
} __attribute__((packed));
```

At `0x14c9a`–`0x14cb2`, it reads the fields. At `0x14d02`–`0x14d18`, it rewrites the buffer into CP order:

```c
struct cp_sdr_debug_write_request {
    uint32_t address;          // payload + 0
    uint32_t value;            // payload + 4
    uint8_t  processor_source; // payload + 8
    uint8_t  data_type;        // payload + 9
} __attribute__((packed));
```

At `0x14d1e`, it sends `(class=3, command=7, payload=message+0x10, payload_len=message.payload_len, log_tag=0x56)`.

### Control flow, response, and validation

- Nonzero send result follows `0x14d24`–`0x14d5c`, logs failure, and calls `duss_event_resp_err(event, message, 0xe6, 0)`.
- Zero send result calls `duss_event_resp_ok(event, message)` at `0x14d62`–`0x14d66`.
- There is no CP acknowledgment wait.
- There is no minimum/exact-length, enum, address-range/alignment, value, or allowlist check in the handler. Only the common CP sender's maximum payload length applies.

## DMI/liveview boundary

The recovered CP implementation closes the earlier AP-only uncertainty. These commands alter the existing radio transport strategy; they do not bypass a missing video device or instantiate a new media route. This applies to the absent `/dev/dmi_media_store` discussed elsewhere and to the present `/dev/dmi_data_video` and `/dev/dmi_liveview_store` nodes. The separate `ONDEMANDI_LIVEVIEW` encoder setting in `ref/OpenG3/desktop/openg3-core/src/capture.rs` belongs to a share-encoder configuration path and has no state or control-flow mapping to CP quality byte `0x10c6e39e`.

## Uncertainty and limits

- The AP ELF is stripped and its `.gnu_debuglink` CRC does not match an available separate debug file. Names are tied to diagnostic and `__func__` strings, not a symbol table.
- DUSS group `0x09` and command IDs `0x26`, `0x27`, `0x34`, and `0x35` are statically proven by the client initializer and table arithmetic. Semantic enum names for group 9 are not present and are not guessed here.
- CP command `0x20`/`0x21`, the raw-byte state, both strategy branches, and the record writes are statically recovered. The source-level names and units of several record fields are absent, so only their values and observed consumers are claimed.
- The AP sender's second argument is encoded as the CP frame's two-bit class field. Its higher-level enum name is absent.
- The timeout argument is exactly `0x30d40` (200000), but its unit comes from the external OSAL library.
- Handler-level validation is absent as described. Generic DUSS framing checks may occur in imported libraries before AP dispatch; they do not add CP value-range validation after this handler receives the frame.
- CP-side SDR-debug behavior is resolved in `research/sdr_debug_cp_trace.md`: class-3 command `6` is a no-op in this image, while command `7` reaches the documented write handler. The focused verifier is `tools/verify_sdr_debug_cp.py`.
