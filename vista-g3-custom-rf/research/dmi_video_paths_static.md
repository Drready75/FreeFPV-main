# Pigeon `dmi_data_video` and `dmi_liveview_store` static analysis

## Scope and result

This is offline static analysis only. No target binary was executed, no device or
network was used, and no ioctl or command was issued.

**Result:** LT150 firmware implements media-control commands 104 and 105. They
are not unsupported or no-op command IDs. Command 104 arms a stock UAV
wireless-storage side branch in the Pigeon AP1/CP media graph; command 105 tears
that branch down. The producer consumes the existing UAV encoded stream,
packages it through `p1_srv_lv_strmOut`, and submits it on CP DMI channel 43,
which is the CP side of the AP0 `/dev/dmi_liveview_store` receive path.

The gate has two distinct stages:

1. command 104 must reach the CP command receiver and be delivered as internal
   signal `0x518c` to UAV media task 203; and
2. the newly armed `p1_srv_lv_strmOut` starts in a wait-for-stream-start state.
   It emits no DMI packet until it sees an Annex-B SPS NAL (`00 00 00 01`, NAL
   type 7). The first accepted SPS creates a type-1 stream-start packet and
   advances the service to ordinary frame output.

A normal RF link satisfies neither condition by itself. In the archived run,
the link was already active when stock `dji_shuttle` started the dump path. The
AP command write succeeded, but the output file remained exactly zero bytes.
The strongest static explanation is that the side branch attached to an
already-running stream and never observed a post-arm SPS/stream-start
transition. The same AP symptom would also result if task 203 was unavailable
when the one-shot command arrived or if side-branch construction failed; this
protocol has no CP acknowledgment, and no correlated CP log was archived.
Accordingly, the exact runtime failure stage remains unproved.

This finding narrows the earlier conclusion. `/dev/dmi_liveview_store` is not an
always-on passive mirror, but it is a real LT150 UAV encoder side path with a
stock command and a stock internal state transition. The local artifacts do not
identify a separate external stock action that guarantees a fresh SPS after a
late attach.

The media-control command 104 is separate from the HDVT liveview/VT-quality
setting. Changing that quality byte does not issue command 104, create this
side branch, or satisfy its SPS gate.

## Confidence summary

| Finding | Confidence | Basis |
|---|---|---|
| Commands 104/105 are implemented in this LT150 CP image | **High** | Exact `mdia` parser, command tree, direct calls, and UAV source path |
| 104/105 mean start/stop of the UAV wireless-storage side branch | **High** | `p1_app_uav_wl_storage.c`, signals `0x518c`/`0x518d`, matching create/start and stop/destroy paths in all three compiled UAV variants |
| CP DMI channel 43 is the producer behind `/dev/dmi_liveview_store` | **High** | `p1_srv_lv_strmOut` channel-43 allocation/copy/send path and the matching AP consumer/packet schema |
| The branch consumes encoded UAV H.264 NALs and waits for an SPS before publishing | **High** | Annex-B and NAL-type-7 checks, initial service state, type-1 transition, and AP stream-start parser |
| The archived zero-byte run was specifically caused by no post-arm SPS | **Medium** | Exact code behavior and the documented late-attach ordering fit the observation, but no CP trace proves which silent gate failed at runtime |
| `/dev/dmi_data_video` is a passive mirror of Vista TX video | **Low / not established** | Driver receive capability exists, but no collected Vista producer or userspace consumer uses it |

## Reproducible artifacts

| Artifact | SHA-256 | Role |
|---|---|---|
| `work/fw/cp_RTOS.bin` | `500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97` | Raw little-endian ARM A32 Vista Pigeon CP image; load base `0x10020000` |
| `work/fw/cp_RTOS.ini` | local metadata | RTOS load address `0x10020000` |
| `work/fw/cp_head.ini` | local metadata | CP package date `2020-06-23` |
| `work/vista-live/system/bin/dji_shuttle` | `d0a59315540d922bb7921a4f49abd1269fe0ef1f7fc38c4c53389f9dc501021d` | Stripped ARMv7/Thumb-2 AP consumer and command sender |
| `dumps/goggles_v1-20261209-185450/files/system/lib/modules/pigeon_modem.ko` | `3a7ff4610a6cce09af9bff1186a4206e47bf49a850aa10cd9591d14360fd4091` | Unstripped ARMv7 AP bridge driver with DWARF |
| `dumps/goggles_v1-20261209-185450/dmesg.txt` | `a820505cc47e733425b784e469a02c358fb8db876c7dc585628b05bd83b62b43` | Driver registration/open log |
| `dumps/goggles_v1-20261209-185450/devnodes.txt` | `c6fc65c84cee2942788096bb66aa9f53f2ed310eae82012ce71de2f3770db8ab` | Device type and minor numbers |
| `captures/vistatx/liveview_dump/uav_liveview_dump_0.h264` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | Archived zero-byte result |

CP addresses below are load VAs. Their file offset is `VA - 0x10020000`.
The AP ELF addresses are pre-load-bias virtual addresses.

The recovered AP driver and its registration log are from Goggles V1; no Vista
`pigeon_modem.ko` or Vista boot-time DMI registration log is archived here.
Applying its file-operation details to Vista is supported by identical node
names, the Vista `dji_shuttle` ioctl values, and the matching observed fd
behavior. Goggles physical addresses must not be treated as Vista addresses.

## AP0 driver and device type

The archived Goggles V1 instance registers both nodes as root-only misc
character devices (major 10):

| Node | Minor | Driver type | Direction and shared window on Goggles V1 |
|---|---:|---:|---|
| `/dev/dmi_data_video` | 41 | 2, “high speed raw” | AP1→AP0 RX `ap1-ap0-6.0`, physical `0x0dbda000`, length `0x02000000` |
| `/dev/dmi_liveview_store` | 38 | 2, “high speed raw” | AP1→AP0 RX `ap1-ap0-10.0`, physical `0x3c000000`, length `0x00600000` |

For both, boot logs explicitly say `no icc-tx channel`. The generic file
operations table still contains `write`, but these instances have no AP0→AP1
transport behind it.

The driver registers `open`, `release`, `poll`, `read`, `write`,
`unlocked_ioctl`, and `mmap`:

- `read` dispatches to `recv_raw`. For type 2 it waits for the RX ICC channel and
  asks `icc_chnl_receive` to copy up to the caller's count. Type 3 rejects this
  direct-read API.
- `write` dispatches to the generic `xmit` operation. These two nodes have no TX
  channel, so their `O_RDWR` open mode is not evidence of data-node writes.
- `mmap` calls `remap_pfn_range` with the caller's page offset. It does not pick
  a stream buffer by itself. Stock code first obtains a physical address and
  size from an ioctl, page-aligns them, and maps that span.
- The zero-copy bridge ownership record is 12 bytes: `u32 paddr`, `u32 size`,
  `u8 notify`, plus padding.

The stock receive-loop ioctls are:

| Request | Value | Meaning |
|---|---:|---|
| `GET_BRIDGE_RX_PKT` | `0x800c4207` | Return one `bridge_io_pkt` owned by the caller |
| `RLS_BRIDGE_RX_PKT` | `0x400c4208` | Release that packet after unmap/copy |

The module DWARF names its source files as
`hardware/dji/common/driver/modem/{pigeon-modem.c,pigeon-bridge.c,bridge.c}`.

## AP0 command sender and consumer: `dji_shuttle`

### Command packet

The command helper `[0x057f0, 0x05946)` writes this exact 16-byte,
little-endian packet to the already-open `/dev/dmi_media_control` fd:

```c
struct media_cmd {
    char     magic[4]; // "mdia"
    uint32_t command;
    uint32_t param1;
    uint32_t param2;
};
```

The liveview dump task sends `{ "mdia", 104, 0, 0 }`; shutdown sends
`{ "mdia", 105, 0, 0 }`. The command channel is separate from the
`/dev/dmi_liveview_store` data channel.

### Consumer flow

The relevant stripped-binary functions are:

1. Startup routine `[0x0aa78, 0x0af08)`:
   - requires an already-open command fd;
   - opens `/dev/dmi_liveview_store` at `0xab34` with flags `0x80002`
     (`O_RDWR | O_CLOEXEC`);
   - creates `/blackbox/liveview_dump/uav_liveview_dump_%d.h264`;
   - starts the file-writer and receive tasks.
2. RX task `[0x0a280, 0x0a8d0)`:
   - writes command 104 at `0xa2e6`–`0xa2e8`;
   - logs `liveview rx thread begins to run` only after the write helper reports
     success;
   - claims a bridge packet with ioctl `0x800c4207` at `0xa3c4`;
   - maps its page-aligned `paddr`/`size` at `0xa40a`;
   - parses the CP packet and copies its H.264 payload to a userspace queue;
   - unmaps at `0xa82a` and releases with ioctl `0x400c4208` at `0xa834`.
3. File-writer task `[0x0a8f0, 0x0aa52)`:
   - dequeues copied payloads;
   - writes them with `fwrite` at `0xa9a0`/`0xa9f6`;
   - flushes periodically and on exit.
4. Shutdown routine `[0x0af14, 0x0b100)`:
   - writes command 105 at `0xaf2e`–`0xaf32`;
   - joins tasks and closes the data fd and output file.

A successful 16-byte `write(2)` proves that AP0 accepted the command into the
AP0→AP1 control bridge. It does not prove that the CP command thread read it,
that media task 203 accepted signal `0x518c`, or that a stream-start packet was
produced. There is no command-104 acknowledgment in this protocol.

## AP1/CP command handler

### Receiver and dispatch

`ThreadDmi15MediaStoreCmdRx` is `[0x1002bdd4, 0x1002c9c0)` in
`work/fw/cp_RTOS.bin`, identified by diagnostics and the source path
`../PigeonPs/custom/dmi/src/dji_dmi.c`.

It:

1. waits on CP DMI endpoint 36;
2. reads exactly 16 bytes (`0x1002be38`–`0x1002be48`);
3. checks `m`, `d`, `i`, `a` byte by byte at `0x1002be98`–`0x1002bec4`;
4. reads `command` from packet `+4` and parameters from `+8`/`+12`; and
5. dispatches the command through the comparison tree beginning at
   `0x1002bed8`.

The compact range dispatch at `0x1002c014`–`0x1002c038` subtracts 102 from the
command. The architectural ARM `pc` value at the computed branch is
`0x1002c024`, so the exact entries are:

| Command | Branch entry | Handler call |
|---:|---:|---:|
| 102 | `0x1002c024` | GND storage start path at `0x1011eed4` or `0x101232e4` |
| 103 | `0x1002c028` | GND storage stop path at `0x1011ef60` or `0x101233b0` |
| **104** | **`0x1002c02c` → `0x1002c2d4`** | **`0x1012e4a0`** |
| **105** | **`0x1002c030` → `0x1002c2e0`** | **`0x1012e530`** |
| 106 | `0x1002c034` | `0x101231c4` |
| 107 | `0x1002c038` | `0x10123254` |

This PC correction matters: reading the branch words as a zero-based table
without ARM's `pc + 8` rule incorrectly assigns commands 102/103 to 104/105.

### Command 104/105 wrappers

The called functions are in
`../PigeonPs/duml/app/p1_app_uav_wl_storage.c`:

- `0x1012e4a0` checks whether task 203 exists, allocates an eight-byte signal
  object, sets signal `0x518c`, and queues it to task 203.
- `0x1012e530` performs the same sequence with signal `0x518d`.
- If task 203 does not exist, each function records an internal diagnostic and
  returns. Nothing is sent back to AP0.

The registered UAV app selector is `0x1012e6c8` (pointer at `0x10021ef8`). It
chooses among three compiled UAV pipeline variants. All three implement
`0x518c` as storage-side-branch start and `0x518d` as stop:

| UAV task variant | Start case | Stop case |
|---|---:|---:|
| `0x1012d61c` | `0x1012dd00` | `0x1012de80` |
| `0x1012eb84` | `0x1012fb20` | `0x1012fcc0` |
| `0x10130688` | `0x10131000` | `0x10131190` |

This rules out a product-variant command stub in the recovered LT150 image.
The DMI command receiver itself has no explicit UAV-role test. The role
prerequisite is structural: task 203 must be the selected UAV media app with an
initialized UAV stream graph. A GND app cannot supply the source expected by
these cases.

## AP1 producer and state prerequisites

### Start/stop state transition

Although stack offsets differ, all three start cases implement the same graph
transition:

1. Ignore a repeated start when the local storage-active flag is already set.
2. Refuse to build a duplicate branch when both global liveview service objects
   at `0x102a4904` and `0x102a4908` are already non-null.
3. Mark the storage branch active.
4. Obtain or reuse the existing UAV stream output.
5. Create a VFSB self-buffer (`0x101546e8`).
6. Create `p1_srv_lv_strmOut` (`0x1014cb18`).
7. Start that service (`0x1014d094`).
8. On any create/start failure, destroy partial objects and clear the active
   flag.

Signal `0x518d` calls `0x1014d11c` to stop, `0x1014d204` to destroy, destroys
the VFSB object, and clears the active flag.

The first UAV variant explicitly copies the currently configured outputs from
its existing stream-out object through `0x1014f14c` before constructing the
side branch. The other variants use their corresponding already-selected
output handle. Thus a radio link and a running encoder are necessary context,
but they do not themselves arm this side branch.

### Producer source and DMI submission

The producer is the CP media graph, not the Linux node and not the AP driver:

```text
UAV encoded H.264 NAL output
    -> existing UAV stream output / VFSB source
    -> command-104-created VFSB side branch
    -> p1_srv_lv_strmOut
    -> CP DMI channel 43
    -> AP1-to-AP0 bridge queue
    -> /dev/dmi_liveview_store
```

`p1_srv_lv_strmOut` is identified by
`../PigeonPs/duml/service/strmOut/p1_srv_lv_strmOut.c`.
Its DMI writer `[0x1014ccb0, 0x1014cd38)`:

- requests a channel-43 TX packet at `0x1014cccc`;
- copies the complete packet into that buffer at `0x1014cd08`;
- submits it on channel 43 at `0x1014cd18`; and
- reports success only when the DMI submit returns 1.

The service worker `[0x1014cdb8, 0x1014d094)` obtains completed VFSB packets,
passes them to that writer, and releases them. Channel pressure or DMI submit
failure can therefore suppress publication after graph creation, although no
such failure is proven for the archived run.

### SPS stream-start gate

The service initializes its packet state to 1 at `0x1014cc50`–`0x1014cc5c`.
Its encoded-stream callback at `0x1014d420` performs the decisive gate:

- it assembles complete NAL data, bounded to `0x100000` bytes;
- while state is 1, `0x1014d704`–`0x1014d740` requires bytes
  `00 00 00 01` followed by `(nal_header & 0x1f) == 7`;
- any other NAL returns without creating an output packet;
- an accepted SPS creates a type-1 stream-start packet containing stream
  metadata and SPS/PPS payload; and
- when the worker sees packet type 1 at `0x1014cefc`–`0x1014cf10`, it changes
  the service state to 0, after which ordinary frame packets can flow.

This is the missing stock state transition. Command 104 creates the branch; a
subsequent encoder stream start, represented by an SPS, makes that branch
productive. The image proves the internal transition but not which external
stock event or timing guarantees a new SPS on an already-running production
Vista stream.

## CP-to-AP packet format

The CP service can reserve a 128-byte prefix and packetize an encoded payload.
The AP parser defines the stable fields that matter to `dji_shuttle`:

```c
struct liveview_packet {
    uint8_t  private_prefix[8]; // not interpreted by dji_shuttle
    uint32_t type;              // +0x08: 1=start, 2=EOS, other=frame
    uint32_t payload_offset;    // +0x0c: accepted values 0 or 0x80
    uint32_t payload_length;    // +0x10

    // Valid for type == 1:
    uint32_t width;             // +0x14
    uint32_t height;            // +0x18
    uint32_t fps_num;           // +0x1c
    uint32_t fps_den;           // +0x20
    uint32_t bits_per_second;   // +0x24

    // payload starts at packet + payload_offset
};
```

Evidence in `dji_shuttle`:

- `0xa464`–`0xa4b0` rejects an offset with any bit other than `0x80` set;
- `0xa4b2` tests `type == 1`;
- `0xa4e6`–`0xa50c` reads the five stream fields at `+0x14` through `+0x24`;
- `0xa554`–`0xa5f0` copies `payload_length` bytes from
  `packet + payload_offset` for the stream-start SPS/PPS;
- `0xa61e` onward handles ordinary frame packets through the same offset/length
  pair; and
- `0xa7e4` tests `type == 2` for encoder EOS.

The CP code also maintains frame sequence/flag metadata in its private header
and can prepend a 128-byte tee header (`0x1014d274`), but `dji_shuttle` does not
need those private fields to write the H.264 payload. This media packet sits
inside the separate 12-byte driver ownership record returned by
`GET_BRIDGE_RX_PKT`; the two structures must not be conflated.

## Why the archived linked run produced zero packets

The archived facts are:

- the Vista/V1 RF link was active throughout;
- `dji_shuttle` started with `/data/start_lv_dump` present;
- fd 17 was `/dev/dmi_liveview_store` (`O_RDWR`);
- fd 18 was the output H.264 file (`O_WRONLY`);
- `liveview rx thread begins to run` was logged;
- `captures/vistatx/liveview_dump/uav_liveview_dump_0.h264` is empty; and
- its SHA-256 is the empty-file digest.

These facts establish only an AP waiting consumer and a successful AP command
write. Static CP analysis adds the missing mechanism:

1. command 104 is a one-shot, unacknowledged request to task 203;
2. it creates a late side branch rather than reading an existing passive queue;
3. that branch starts in SPS-wait state; and
4. it publishes nothing until a post-arm SPS changes the service to normal
   frame state.

Therefore “normally linked” is not the required state. The primary RF stream
may continue normally while the dump branch remains empty. The run's ordering,
with a live stream already in progress when the dump consumer was started, is
consistent with the branch missing the encoder's initial SPS and waiting
forever for another one.

That causal attribution remains **medium confidence**, not proof, because the
archive lacks CP diagnostics showing task-203 receipt, side-branch creation,
or SPS rejection. The other silent alternatives are:

- task 203 did not exist when `0x518c` was sent;
- the selected UAV main graph had not yet exposed the required output;
- VFSB or `p1_srv_lv_strmOut` creation/start failed; or
- channel-43 packet allocation/submission failed.

All produce the same AP-side zero-packet observation because command 104 has no
semantic acknowledgment.

## `dmi_data_video`: no confirmed producer or user

`dmi_data_video` has the same receive-capable type-2 driver ABI, but a
binary-inclusive search found the name only in the driver logs, device list,
and prior notes. It is absent from collected `dji_shuttle`, `dji_hdvt_uav`,
`dji_hdvt_gnd`, and test binaries. No path in the recovered CP 104/105 producer
uses it; that producer explicitly sends through channel 43 to the liveview
store path.

The node's presence therefore proves only a receive-capable bridge endpoint.
It does not establish a passive mirror of Vista's encoded TX stream.

## Verdict

| Question | Static answer |
|---|---|
| Is command 104 unsupported in LT150 CP firmware? | **No.** It is implemented and dispatches to UAV storage signal `0x518c`. |
| Is command 105 implemented? | **Yes.** It dispatches stop signal `0x518d` and tears down the branch. |
| What is the producer? | The existing UAV encoded H.264 NAL stream, tee'd through a command-created VFSB and `p1_srv_lv_strmOut`. |
| What role/state is required? | UAV media task 203, initialized UAV stream graph, inactive storage branch, successful side-branch construction, and a post-arm SPS stream-start transition. |
| Why can a normal linked Vista still yield zero packets? | Link state does not arm the branch or satisfy its SPS gate. A late attach can wait without ever publishing. Silent task/setup/DMI failure remains an alternate explanation. |
| Is the stock transition known? | **Internally, yes:** command 104 → signal `0x518c` → side branch active → SPS/type-1 packet → normal frame state. The external stock event that guarantees a fresh SPS after late attach is not identified locally. |
| Is `/dev/dmi_liveview_store` passive? | **No.** It is command-created and stream-start-gated. |
| Is `/dev/dmi_data_video` a passive Vista TX mirror? | **Not established.** |

## Remaining unknowns

- Which of the three compiled UAV pipeline variants was active in the archived
  Vista run.
- Whether task 203 received `0x518c`, and whether branch construction succeeded.
- Whether any SPS occurred after command 104 in that run.
- Whether production encoder configuration repeats SPS/PPS at every IDR or only
  at selected stream starts.
- The source-level enum names for DMI endpoints 36 and 43 and several private
  packet-header fields.
- Vista-specific bridge physical addresses and channel registration details,
  because the archived unstripped driver/log are from Goggles V1.
- The external stock lifecycle event or ordering that reliably produces a new
  SPS after this side branch is armed.

None of these unknowns changes the high-confidence firmware-support finding.

## Local public-source check

The following local source snapshots contain no reference to either node or to
`GET_BRIDGE_RX_PKT`/`RLS_BRIDGE_RX_PKT`:

- `external/dji_rev` `64d3551e3087`
- `external/dji-firmware-tools` `962a13c13c20`
- `ref/wtfos` `f25c7502aeff`
- `ref/OpenDJI` `61f3eccaaaef`
- `ref/OpenG3` `d2660cdddc95`
- `tinkerglass` `c34912d383b7`

They provide no alternate consumer or passive Vista route.

## Static reproduction

Run from `/Users/sehrawe/Downloads/vista-g3`. These commands inspect files
only:

```sh
shasum -a 256 \
  work/fw/cp_RTOS.bin \
  work/vista-live/system/bin/dji_shuttle \
  dumps/goggles_v1-20261209-185450/files/system/lib/modules/pigeon_modem.ko \
  captures/vistatx/liveview_dump/uav_liveview_dump_0.h264

arm-none-eabi-objdump -D -b binary -m arm \
  --adjust-vma=0x10020000 \
  --start-address=0x1002bdd4 --stop-address=0x1002ca80 \
  work/fw/cp_RTOS.bin

arm-none-eabi-objdump -D -b binary -m arm \
  --adjust-vma=0x10020000 \
  --start-address=0x1012d61c --stop-address=0x1012e5c0 \
  work/fw/cp_RTOS.bin

arm-none-eabi-objdump -D -b binary -m arm \
  --adjust-vma=0x10020000 \
  --start-address=0x1014cb18 --stop-address=0x1014dd50 \
  work/fw/cp_RTOS.bin

arm-none-eabi-objdump -d \
  --start-address=0xa280 --stop-address=0xa8d0 \
  work/vista-live/system/bin/dji_shuttle

strings -a -t x work/fw/cp_RTOS.bin \
  | grep -E 'ThreadDmi15MediaStore|p1_app_uav_wl_storage|p1_srv_lv_strmOut'
```

No helper was added because the host ELF/DWARF tools reproduce every material
finding directly.
