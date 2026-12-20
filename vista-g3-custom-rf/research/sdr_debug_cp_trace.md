# SDR-debug AP-to-CP trace: class 3 commands 6 and 7

## Scope and method

This note records offline static analysis of exactly these targets:

- `work/vista-live/system/bin/dji_hdvt_uav`
  - SHA-256 `fc1d833ba6c8e8935b3f5778085b43a0889dc0bcacabadb431e200967480ceb0`
  - stripped ARMv7 ELF, predominantly Thumb-2
- `work/fw/cp_RTOS.bin`
  - SHA-256 `500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97`
  - raw A32 image loaded at `0x10020000`; `VA = file offset + 0x10020000`

Neither target was executed. No device or network access occurred, and no secret files, sensitive memory contents, or key-related code were analyzed. The write path below is documented only. `tools/verify_sdr_debug_cp.py` reproduces the hashes, fixed bytes, dispatch targets, field-width helpers, dead read-helper references, and the `0x10024d50` correction.

## Result

`hdvt_sdr_debug_read` is not a working CP memory-read oracle in this firmware pair. The AP emits CP class `3`, command `6`, then waits for an event. The actual CP command table sends command `6` to a no-op and emits no class-3 response. A successfully submitted AP request therefore expires and returns DUSS error `0xe7`.

Command `7` reaches a real `DATA_WRITE_REQ` handler. Its local fallback can perform width-selected raw writes without a software address-range or alignment check. That finding does not make command `6` functional, and it is not a reason to exercise the write path.

## Correction: `0x10024d50` is data, not this handler

CP VA `0x10024d50` (file offset `0x4d50`) contains the inline ASCII string:

```text
DIAG recv DUMP_MEM_REQ %x, %d
```

The surrounding case begins at `0x10024d1c`; after the string literal, its code resumes at `0x10024d74` and calls `0x100421b4` at `0x10024d8c`. This is a different internal `DUMP_MEM` request path. It is not the class-3 command-6 handler, and code cannot start at `0x10024d50` because those bytes are text.

The `P_DIAG_HLC_ACCESS_MEMORY_REQ` and `RRC_ACCESS_MEMORY_REQ` strings near `0x101b1290` and `0x101b136c` likewise belong to other internal message paths. They do not establish a control-flow edge from `hdvt_sdr_debug_read`.

## AP DUSS dispatch and payload conversion

The DUSS group-9 table starts at AP VA `0x2b9d8` with 12-byte records:

| DUSS command | Record | Wrapper | Named implementation |
|---:|---:|---:|---:|
| `0x26` | `0x2bba0` | `0xa3f4` | `hdvt_sdr_debug_read` at `0x14b3c` |
| `0x27` | `0x2bbac` | `0xa3e8` | `hdvt_sdr_debug_write` at `0x14c90` |

The DUSS IDs `0x26/0x27` are distinct from the CP-frame command IDs `6/7`.

### Read request

The DUSS read payload is six bytes:

```c
struct duss_sdr_debug_read {
    uint8_t processor_source; // +0
    uint8_t data_type;        // +1
    uint32_t address_le;      // +2, unaligned load
} __attribute__((packed));
```

At AP `0x14b46`, `0x14b52`, and `0x14b56`, the handler loads those fields. At `0x14ba4` through `0x14bae`, it rewrites the payload in place to the CP order:

```c
struct cp_data_read_request {
    uint32_t address_le;      // +0
    uint8_t processor_source; // +4
    uint8_t data_type;        // +5
} __attribute__((packed));
```

It calls the common sender at `0x14bbc` with class `3`, command `6`, and the caller-declared payload length.

### Write request, documentation only

The DUSS write payload is ten bytes: `processor_source:u8`, `data_type:u8`, `address_le:u32`, and `value_le:u32`. AP `0x14d02` through `0x14d18` changes it to `address_le:u32`, `value_le:u32`, `processor_source:u8`, `data_type:u8`, then sends class `3`, command `7` at `0x14d1e`.

The AP handlers do not enforce minimum or exact payload lengths. The shared sender only rejects a total CP frame larger than 1024 bytes.

## CP wire parser

The common AP sender at `0x12a58` constructs:

```text
byte 0..3  magic 0xfeedface, little-endian (`ce fa ed fe`)
byte 4     low 8 bits of data_size
byte 5     data_size[9:8] in bits 1:0; class in bits 7:6
byte 6     command
byte 7..   request data
```

`data_size` includes the command byte. AP `0x12ac8` through `0x12ad2` places the sender's class argument in byte-5 bits 7:6 and the size high bits in bits 1:0.

The CP parser starts at `0x1002a98c`:

- `0x1002aa0c` through `0x1002aa20` verify `0xfeedface`.
- `0x1002aa44` through `0x1002aa54` recover the 10-bit `data_size`.
- `0x1002aae4` stores internal type `0x2005`.
- `0x1002aaf8` through `0x1002ab18` copy the command byte and request data to internal message `+0x40`.
- `0x1002ab30` through `0x1002ab38` copy byte-5 bits 7:6 to internal message `+0x23`.

The downstream local-command dispatcher reads its outer message ID at `message + 0x10`. Its `0x2bec` case branches at `0x10055e58` to `0x100561a8`, which calls the command processor at `0x10051ddc` from `0x100561b4`.

## Actual command dispatch

At `0x10051e6c`, the processor loads the command byte from internal request `+0x40`, subtracts `6`, and indexes a table covering `6` through `0x43`.

| CP command | Table entry | Target | Behavior |
|---:|---:|---:|---|
| `6` | `0x10051e84` | `0x10051fbc` | `nop`, then branch to common exit `0x10055320` |
| `7` | `0x10051e88` | `0x10051fc4` | enter `DATA_WRITE_REQ` body at `0x10051fc8` |

The command-6 path does not read the address, `processor_source`, or `data_type`. It does not call the retained raw read helper at `0x1003923c` or the retained read-forwarding helper at `0x10042048`. Complete scans find no direct A32 branch or embedded function-pointer reference to either helper in this exact image.

The common exit at `0x10055324` emits its generic response only when the saved class field equals `1`. The AP request uses class `3`, so command `6` exits silently.

## `processor_source` meaning

The field is logged as `core` by the command-7 diagnostic at `0x10052174`:

```text
[0x%x] DATA_WRITE_REQ, addr=0x%x, core=%d, type=%d, value=%d
```

Its behavior is:

| Value | Proven behavior |
|---:|---|
| `0` | Local CP ARM path. Command 7 applies special control-ID cases, then uses the raw width helper as its fallback. |
| nonzero | Forwarding path. `0x10052924` calls `0x1004210c`, which packages address, value, core, and type into internal message type `26`. |

This layer does not validate a numeric enum range: all values `1..255` take the same forwarding branch and the original value is copied into the internal `core` field. The two target binaries do not provide reliable names for individual nonzero values, so assigning labels such as “L1C” or “DSP” to specific numbers would be speculation.

A retained read-forwarding helper at `0x10042048` would package address, core, and type into internal message type `25`, but command `6` does not call it.

## `data_type` meaning

The width helpers at CP `0x1003923c` (read) and `0x10039278` (write) establish the enum:

| `data_type` | Read instruction | Write instruction | Width |
|---:|---|---|---:|
| `0` | `ldr` | `str` | 32 bits |
| `1` | `ldrh` | `strh` | 16 bits |
| `2` | `ldrb` | `strb` | 8 bits |
| other | return `0` | perform no store | unsupported |

Command `6` never reaches the read helper in this image, so even a valid width does not produce a result.

## Address policy and alignment

There is no software address-range allowlist or alignment comparison in either raw width helper. The helpers use the supplied address directly. Command `7` first recognizes several synthetic control IDs in the `0xffff00xx` range; an unmatched local address falls through at `0x100528e8` and calls the raw write helper at `0x10052914`.

No explicit software check enforces 4-byte alignment for type `0` or 2-byte alignment for type `1`. Hardware behavior for an unaligned ARM access is outside what these binaries prove.

For command `6`, the stronger fact is that no address operation occurs at all: the no-op dispatch bypasses both the retained read helper and the retained forwarding helper.

## Response and status formats

### Intended read response

The AP CP-receive switch recognizes command byte `0x06` at `0xf2c0` through `0xf2c6`. Its case at `0xf3bc`:

1. loads a little-endian 32-bit value from CP payload offset `+1`;
2. stores that value in the AP result object;
3. signals event bit `1`.

Thus the AP expects:

```text
byte 0     CP command 0x06
byte 1..4  value_le:u32
```

The handler does not parse a CP status byte. On event success, AP `0x14c2e` through `0x14c3a` returns exactly the four value bytes as the DUSS response data.

On CP-send failure or event-wait failure, AP `0x14c40` through `0x14c4a` calls `duss_event_resp_err(..., 0xe7, 0)`. Therefore `0xe7` is an AP-generated DUSS error for this path, not a status returned by the CP parser or memory helper. The DUSS code alone cannot distinguish an AP send failure from a response timeout.

### Write response, documentation only

The AP command-7 handler does not wait for CP acknowledgment. If its write to the CP channel succeeds, it immediately calls `duss_event_resp_ok` at `0x14d62`. That DUSS success means only that the AP submitted the frame. It does not report CP-side field validation or the result of a write.

## Why the prior requests returned `e7`

The attempted DUSS payloads were:

```text
00 {00,01,02,03} 00 00 02 10
```

Under the AP read layout they decode as:

- `processor_source = 0`;
- `data_type = 0`, `1`, `2`, or `3`;
- little-endian address `0x10020000`.

The AP rewrote each request to CP order and attempted to send class `3`, command `6`. CP dispatch does not inspect any of these fields. A successfully submitted frame takes the command-6 no-op, and class `3` suppresses the generic class-1 response, so the AP's event-bit-1 wait expires and it generates DUSS error `0xe7` for every width value. The same DUSS code also covers AP send failure, so `e7` by itself does not distinguish the two; the CP no-op explains why no response can arrive after a successful send. `data_type=3` is unsupported by the retained helper, but that detail did not cause these four observed errors because the helper was never reached.

## Reproduction

From the repository root:

```sh
python3 tools/verify_sdr_debug_cp.py
python3 tools/verify_sdr_debug_cp.py --json
```

The verifier uses only the Python standard library. It reads and hashes the two files, verifies the AP records and field conversion, decodes fixed A32 branch targets, checks the command-6 no-op and command-7 helper calls, proves that the retained read helpers have no direct branch or pointer references, and verifies that `0x10024d50` is inline text for the separate `DUMP_MEM` case.

## Limits

- Function names come from nearby diagnostics and behavior because the targets are stripped/raw.
- The exact source-level name for CP class `3` is absent.
- Individual names for nonzero `processor_source` values are not recoverable from these two targets without speculation.
- Absence of direct branch and pointer references proves that the retained read helpers are not linked through either conventional mechanism in this image. The decisive evidence remains the actual command-6 table entry, which is a no-op.
