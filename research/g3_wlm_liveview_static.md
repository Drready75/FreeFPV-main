# G3 WLM liveview packet and relay trace

## Scope

Offline static analysis of two binaries copied from the owned G3 dump:

```text
dumps/g3-20261209-181836/files/system/bin/dji_wlm
dumps/g3-20261209-181836/files/system/bin/dji_sdrs_agent
```

No device or network access was used. The findings describe the G3 AP-side WLM
liveview ABI after the radio/MAC path. They do not prove that the same bytes are
transmitted unchanged over RF.

Evidence hashes:

```text
dji_wlm        e5dd053bbf5fb33f3ded9801cf1aa038f6b67a437e098eb7458107cb7c59c877
dji_sdrs_agent aceefd783c2cc22ce033637747e01fb3158d8c0093c32add6f1ce3ef9718e115
```

## Recovered 16-byte liveview header

The `dji_wlm` multi-liveview test parses the buffer returned by
`libwlm_channel_recv` at image-relative `0x000c833c..0x000c8404`. Its format
string is at `0x0014a5e9`. The exact little-endian layout is:

| Offset | Bits | Field |
|---:|---:|---|
| `+0x00` | 8 | `magic` |
| `+0x01` | 0 | `is_i` |
| `+0x01` | 1..2 | `video_chan` |
| `+0x01` | 3..4 | `video_fmt` |
| `+0x01` | 5 | `clear_cache` |
| `+0x01` | 6 | `bool_use_sdr` |
| `+0x01` | 7 | `bool_use_lte` |
| `+0x02` | 32 | `frm_idx` (unaligned little-endian word) |
| `+0x06` | 0..19 | `pkt_len` |
| `+0x06` | 20..31 | `ssfn` |
| `+0x0a` | 8 | `video_fps` |
| `+0x0b` | 0 | `frm_end` |
| `+0x0b` | 1..5 | `slice_idx` |
| `+0x0b` | 6 | `pkt_enable` |
| `+0x0b` | 7 | `slice_end` |
| `+0x0b` | 8 | `is_last` |
| `+0x0b` | 9..15 | `pkt_idx` |
| `+0x0b` | 16..25 | `frm_len_KB` |
| `+0x0b` | 26..31 | reserved |
| `+0x0f` | 8 | `hdr_crc` |

The extractor uses unaligned 32-bit loads at `+0x02`, `+0x06`, and `+0x0b`,
then `AND`, `UBFX`, and `LSR` operations matching the table. The newly collected
`libwlm_liveview.so` closes the remaining header fields:

- `magic` is fixed `0x6d`;
- header type 2 is 16 bytes (`8, 8, 16` for types 0, 1, 2);
- `hdr_crc` is CRC-8/MAXIM-DOW over bytes `0..14` with reflected polynomial
  `0x8c`, init/xorout 0;
- `pkt_len` includes the 16-byte header and is accepted only in `17..0x80000`.

The remaining boundary question is whether this AP-side WLM header is present
unchanged over RF or constructed after CP/MAC deframing.

`lab/v1lab/wlm_liveview.py` now parses, validates, and round-trips the complete
header contract. `tools/wlm_liveview_header.py` prints one header as JSON for
future decoded captures.

## Stock WLM-to-USB relay

`dji_sdrs_agent` contains a compiled relay path with source-file strings:

```text
hardware/dji/service/sdrs_agent/./sa_relay/src/sa_relay.c
hardware/dji/service/sdrs_agent/./sa_relay/src/sa_relay_core.c
hardware/dji/service/sdrs_agent/./sa_relay/src/sa_relay_bulk.c
```

The liveview loop at `0x00019318..0x00019478`:

1. supplies an `0x80000`-byte receive capacity;
2. calls `libwlm_channel_recv` with data type 0 and a 1,000 ms timeout;
3. passes the same returned buffer pointer and length to the selected channel
   writer without media parsing or repacketization.

The bulk writer at `0x00019da0..0x00019f18` passes the original pointer and
length to `usbpri2_send`, uses a 5,000 ms timeout, and requires the sent length
to match. A parallel download loop uses WLM data type 5.

This is a useful future post-MAC oracle: if enabled in a controlled session, it
can export complete WLM liveview packets rather than raw IQ. It is not currently
active in the archived configuration. The relay constructor expects a top-level
`relay` object, while the copied `dji.json` has no such object; its `relay`
strings are unrelated fan-state fields.

## Data-type-0 receive backend

The newly collected `wlm_cfg.json` maps media-server `data0` to header type
`6D`, fusion version `v2`, controlled receive mode, and `link_sdr.input = 0`.
Channel 0 is USBV2 host transport on Sparrow2 `2ca3:1020`, interface 3,
endpoints `0x84/0x03`.

`libwlm_channel_recv` (`libwlm.so` VA `0x00b3b4`) enters the receive core at
`0x011544`. In `SDR_ONLY` mode it selects `recv_direct`; hybrid LTE/SDR uses a
v2 fusion worker. The physical SDR path is:

```text
data0 -> controlled SDR_ONLY -> link_sdr.input 0
      -> USBV2 channel 0 -> usbpri2_recv
```

The receive descriptor has a caller-owned destination pointer at `+0x00`,
capacity at `+0x10`, actual length at `+0x14`, and timeout milliseconds at
`+0x18`. The hybrid worker uses a fixed `0x80000` staging buffer but returns a
complete packet to the caller without stripping the 16-byte 6D header.

The profile does not select `/dev/dmi_data_video`. That name belongs to a separate MA-channel backend. The **secondary** H.265 pipeline uses interface 0 and endpoints `0x81/0x01`. The [primary WLVDEC graph](g3_wlvdec_input_contract.md#4-who-fills-the-compressed-slot) uses interface 3 and bulk IN `0x84`.

In direct SDR mode, the USBv2 reader calls `usbpri2_recv` at `libwlm.so:0x220cc`. On success it stores the returned count at descriptor `+0x14`. In hybrid mode, the SDR worker reads into private storage at `0x372a4`. It inserts a segment in list 0, copies the bytes, and marks the node ready at `0x37518`. The LTE worker uses list 1, but the supplied `liveview1` profile has no `link_lte.input`.

At `0x36b00–0x36b24`, the receiver removes the header only if `from_usb_multi` is false and the header-removal flag is true. The profile leaves the second flag at its default, false. The supplied profile does not establish a conversion from `6D` to Annex-B. The shared mode selects the receive branch at runtime. These static checks do not identify the mode of a particular session.

## Which video formats can the SDR service report?

The [stock profile](../work/g3-wlm-readonly-20261210T233238Z/wlm_cfg.json#L55-L82) selects host `0x0e00` for the SDR service. At `dji_wlm:0xe587c–0xe58a4`, WLM selects that host, service type 6 (`service_common`), and operation 2 (`query`). `0xdf878` separates the reported values from their mask. `0xdfdbc–0xdfe44` identifies bits for dual video, `4D`, `5D`, `6D`, `6D` with SSFN, and `video_whole_frame`.

At `0xeda60–0xeda88` the daemon checks the host ID before it stores the SDR capabilities. The diagnostic at `0xe6888–0xe68fc` distinguishes bit 3 (`video_6d_slice_hdr`) from bit 5 (`video_whole_frame`). It reports the mask separately. The stock share-info utility reports a different feature, `ssfn_6d`. The static analysis gives no session value for the SDR capability bits.

The capability name does not give a byte count or guarantee one access unit per USB transfer. No verified call connects bit 5 to a writer for interface 3 or to CP queue 4 or 5. `service_common` type 6 and completed SDU class 6 are separate identifiers.

## Shared-memory boundary

The dump lists a 1,024-byte `/dev/wlm_shm_*` object and a
`/dev/wlm_shm_sync` Unix socket. `dji_wlm` strings associate this interface with
I-frame requests, fusion state, stream bandwidth, service mode, and connection
state. It is control/status storage, not a media ring.

The AP/MCU ICC regions logged in `dmesg.txt` are separate SoC communication
areas and are not evidence for a Sparrow2 decoded-video buffer.

## Collected artifacts

A bounded read-only session collected the formerly missing files under ignored
local storage:

```text
work/g3-wlm-readonly-20261210T233238Z/
```

The directory includes `libwlm.so`, `libwlm_liveview.so`, `wlm_cfg.json`, the
three liveview pipeline configurations, two WLM state-dump utilities, and the
test scripts. Device and host SHA-256 values matched for every file. Raw
artifacts remain ignored and must not be published.

## Pigeon comparison

A signature scan of `work/fw/cp_RTOS.bin` found no A32 parser combining the
same unaligned `+2`, `+6`, and `+0xb` loads with the recovered bit widths. This
negative does not prove the RF header differs: the CP may use another layout,
construct descriptors rather than parse them, or leave this AP header to
`libwlm.so`.

The older Pigeon `SIMMAC` `P/G/O/I` test parser remains synthetic test framing
and must not be promoted to the over-air format.
