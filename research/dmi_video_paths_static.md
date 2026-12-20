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

A marker present at cold boot is the earliest stock AP trigger available in the
local artifacts, but static ordering does **not** establish that it arms before
the encoder's first SPS. The CP image has a startup path that creates and
starts task 203, then queues its initial `0x5180` signal. Linux `dji_shuttle`
independently finishes its own initialization, notices the marker, creates the
AP dump objects, and sends command 104. There is no AP/CP barrier tying that
command to the encoder's first NAL. Cold-boot arming is therefore a useful,
stronger experiment than the archived late attach, not a guaranteed cure for
the zero-byte result.

## Confidence summary

| Finding | Confidence | Basis |
|---|---|---|
| Commands 104/105 are implemented in this LT150 CP image | **High** | Exact `mdia` parser, command tree, direct calls, and UAV source path |
| 104/105 mean start/stop of the UAV wireless-storage side branch | **High** | `p1_app_uav_wl_storage.c`, signals `0x518c`/`0x518d`, matching create/start and stop/destroy paths in all three compiled UAV variants |
| CP DMI channel 43 is the producer behind `/dev/dmi_liveview_store` | **High** | `p1_srv_lv_strmOut` channel-43 allocation/copy/send path and the matching AP consumer/packet schema |
| The branch consumes encoded UAV H.264 NALs and waits for an SPS before publishing | **High** | Annex-B and NAL-type-7 checks, initial service state, type-1 transition, and AP stream-start parser |
| `/data/start_lv_dump` is a level-triggered, persistent arm marker | **High** | `dji_shuttle` main-loop `access(2)` test, start/stop branches, one-second normal-loop sleep, and absence of marker deletion in this path |
| Output uses the CPARM decimal index and `fopen(..., "wb")` | **High** | Config read/`strtol`, exact format string, and file-open mode; the directory is not scanned for a free suffix |
| A boot-present marker arms before the first SPS | **Low / not established** | It is the earliest stock AP trigger, but CP task/graph initialization and AP startup are asynchronous and no cross-core ordering barrier exists |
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

### Provenance of CP component labels and constants

The CP labels in this report are not strings recovered from `dji_shuttle`.
The AP executable contains neither `p1_app_uav_wl_storage.c` nor
`p1_srv_lv_strmOut.c`. Both exact source paths occur in `cp_RTOS.bin`.
The associated numbers are reconstructed from CP instructions:

- task 203 is the `mov r0, #0xcb` task lookup in the command wrappers;
- signal `0x518c` is the `movw r2, #0x518c` at `0x1012e4d4`; and
- channel 43 is `mov r8, #0x2b` at `0x1014ccbc`, followed by channel-43 packet
  allocation at `0x1014cccc` and submission at `0x1014cd18`.

`tools/verify_dji_shuttle_rndis.py` checks both positive CP provenance and the
absence of those source-path labels from the AP executable. The related
command-106 RNDIS analysis is in
`research/dji_shuttle_rndis_liveview_static.md`.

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
   - writes command 105 at `0xaf2e`–`0xaf32` and does not inspect the helper's
     return value;
   - joins the RX and writer tasks;
   - destroys the mutex, closes the data fd, flushes/closes the output file,
     and frees the dump object.

### Marker polling, output naming, and lifecycle

The daemon-mode main loop implements a level-triggered switch, not a one-shot
boot option:

- `0x3aa0`–`0x3aa8` calls `access("/data/start_lv_dump", F_OK)`;
- if the marker exists and no dump object is active, `0x3ab0`–`0x3ae0` calls
  the startup routine and records a non-null return as active;
- if the marker is absent and a dump object is active, `0x3b0a`–`0x3b56`
  calls the shutdown routine and clears the active handle; and
- the normal daemon path sleeps one second at `0x3e98`–`0x3e9e` before
  repeating. A separate preceding status path can sleep two seconds and skip
  the rest of that iteration, so one second is not a hard worst-case reaction
  time under abnormal startup/status conditions.

A failed start returns null, leaves the marker present, and is retried on a
later eligible loop. Depending on the failure point, those retries can reopen
and truncate the same output path.

The start routine chooses its output path as follows:

1. It opens `/blackbox/liveview_dump`; if `opendir(3)` fails, it runs the fixed
   command `mkdir -p /blackbox/liveview_dump`.
2. It reads up to 32 bytes from
   `/blackbox/system/cp/sdrsdump/dji_CPARM0.cfg` and applies base-10
   `strtol(3)`. A missing, unreadable, empty, nonnumeric, or negative value
   resolves to index 0.
3. It formats
   `/blackbox/liveview_dump/uav_liveview_dump_%d.h264` with that index.
4. It opens the result with mode `"wb"` before creating the writer and RX
   tasks.

It does **not** enumerate existing dump names or reserve the next unused
suffix. An existing same-index file is truncated. A fail-closed experiment
must therefore require no pre-existing `uav_liveview_dump_*.h264` before it
creates the marker.

`dji_shuttle` never removes `/data/start_lv_dump` in this control path. Removing
the marker while the dump object is active is the stock stop request: on the
next eligible poll, the shutdown routine attempts command 105 first and then
joins/flushes/closes the AP tasks and file. Because the command helper result is
ignored and the protocol has no CP acknowledgment, AP cleanup does not prove
that CP handled `0x518d`.

A complete power cycle discards the AP process object and CP in-memory media
graph whether or not command 105 ran. It does not remove the `/data` marker or
the `/blackbox` output. Consequently, a marker left behind re-arms the next
boot, while a hard power loss can also lose userspace-buffered payload that a
marker-removal stop would have flushed.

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

The [offline gate check](../work/pigeon-liveview-metadata-zkvkz953/startup-control.json) started the shared packetizer in its SPS-wait state. It supplied four complete synthetic inputs: IDR, PPS, SPS, and the same IDR again. The first two inputs produced no packet. The SPS produced a type-1 start packet. After the stock worker processed that packet, the repeated IDR produced a type-0 frame packet.

The test used NAL-shaped bytes to exercise the predicate. It did not run an encoder or simulate a radio link.

The [December 11 boot receipt](../dumps/vista-lv-boot/vista-lv-boot-20261211T055911Z/run.txt#L9-L11) records an open, empty output file at 49 seconds of uptime. It marks stable stock video as `unobserved`. In a [separate cold start with V1 off](pilot_transport_result.md#december-11-encoder-observations-link-loss-reconnection-and-cold-start), 55 sampled encoder updates contained 123,556 bytes. V1 power-on therefore cannot serve as an encoder-start timestamp. Neither archive identifies a fresh SPS at the tee after the receiver joins.

### Cold-boot ordering assessment

One CP startup path at `0x1012e058` creates task 203 with a selected UAV entry
point, starts it at `0x1012e0bc`, and immediately queues initial signal `0x5180`
at `0x1012e0c4`–`0x1012e118`. The selected task waits for and serially handles
its signals. Command 104 uses that same queue later for `0x518c`.

On AP0, even a marker that exists before process launch is not acted on at
`exec` entry. `dji_shuttle` performs its main initialization, enters the daemon
loop, opens the data node and output file, creates the writer and RX tasks, and
only then does the RX task send command 104. The local LT150 AP artifacts do
not include the launch script or a boot log that orders `dji_shuttle` against
the CP encoder's first output NAL.

The static judgment is therefore:

- a boot-present marker is the earliest known stock way to request this branch
  and removes the known late-attach condition from the archived run;
- task 203 is likely to exist by then because its CP startup path is built into
  the registered app initialization, but that is not an AP-visible
  acknowledgment;
- nothing proves that `0x518c` is processed before the main graph emits its
  first SPS; and
- the experiment can still succeed if the encoder starts after branch creation
  or emits another qualifying SPS during the bounded window.

It is **plausible but not statically established** that cold-boot arming beats
the first SPS. A zero-byte cold-boot result cannot by itself distinguish a
missed SPS from the other silent stages below.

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
or SPS rejection. The same AP-side zero/silent result can arise at several
proven gates:

- the marker poll was delayed, or AP startup repeatedly failed before a dump
  object became active;
- `/dev/dmi_liveview_store`, the output directory/file, the mutex, or either AP
  task could not be created;
- command 104's 16-byte AP write failed, in which case the RX thread exits
  before its `begins to run` diagnostic;
- task 203 did not exist when `0x518c` was sent; command 104 has no reply;
- the selected UAV main graph had not exposed the required output, a duplicate
  global service object blocked construction, or the branch was already marked
  active;
- VFSB or `p1_srv_lv_strmOut` creation/start failed and rolled the branch back;
- no post-arm four-byte-Annex-B SPS reached the callback, or NAL assembly hit
  its `0x100000`-byte bound;
- channel-43 packet allocation/submission failed;
- AP packet claim, `mmap`, packet validation, userspace allocation/queueing, or
  `fwrite` failed; or
- power was removed before the writer's periodic or shutdown flush.

Some AP failures have local diagnostics, but none provides a semantic CP
acknowledgment. A zero-byte file proves that the output `fopen("wb")` succeeded;
it does not identify which later gate failed.

## Fail-closed boot-armed experiment

### Status and evidence boundary

**Prepared offline; not executed.** This is one experiment on the user's owned,
already-bound Vista and Goggles V1. It uses only the stock marker and stock
`dji_shuttle` behavior. It does not run `test_pigeon_lv_ctrl`, scan DUSS or
ioctl numbers, restart a service, change encoder/radio properties, read keys,
or use a Goggles 3.

The only target writes approved by this procedure are:

1. the empty `/data/start_lv_dump` marker;
2. creation of `/blackbox/liveview_dump` if absent, followed by the stock-created
   `uav_liveview_dump_<index>.h264` output;
3. the volatile, previously validated fpv.wtf WebUSB/ADB enable action after
   boot if the native ADB transport reverted; and
4. exact deletion of the marker and run-created remote output after verified
   pull.

The bridge action is allowed only to restore the same root ADB transport used
for preflight after the timed capture; it must use an already available local
or cached page and no network. It may temporarily change the USB composition
and session ADB/SELinux state. It occurs after the first-SPS observation window
and is not evidence about boot ordering.

Creating the marker on a running Vista can be observed by the current
`dji_shuttle` within an eligible poll. That race cannot be removed without an
unapproved service stop or an offline `/data` mount. The preflight therefore
requires the dump namespace to be empty. Any pre-power-off file and any
cold-boot file are then owned by this run. The success path additionally
requires exactly one resulting file; multiple files make the timing result
ambiguous, but they remain safe to pull and remove by exact recorded path.

### Physical and transport prerequisites

- Use the owned Vista and its already-bound Goggles V1 on a bench. Remove
  propellers/moving machinery and attach the Vista antenna or a suitable dummy
  load.
- Keep Goggles V1 powered and ready for its normal stock link, but disconnect
  it and every other DJI product from host USB. Only the Vista may be visible
  to the host during this run.
- Start with the Vista powered, stable, and already available through the
  previously validated root ADB route. Do not enable a new transport or change
  a USB driver for this experiment.
- Use one fresh host terminal. Do not run any command below until the preceding
  checks succeed. Do not improvise around a failure.

### Read-only preflight

Run from the repository root. Substitute the Vista's current numeric ADB
`transport_id`; do not select it by the shared placeholder serial.

```sh
cd /Users/sehrawe/Downloads/vista-g3 || exit 1
REPO_ROOT=$PWD
for c in adb awk chmod date df find grep mkdir mv python3 sed shasum sleep stat tail tr wc; do
  command -v "$c" >/dev/null 2>&1 || { echo "missing host command: $c" >&2; exit 1; }
done
adb devices -l || exit 1
VISTA_T='<numeric-vista-transport-id>'
case "$VISTA_T" in ''|*[!0-9]*) echo 'invalid VISTA_T' >&2; exit 1;; esac
adb -t "$VISTA_T" get-state || exit 1

vista_shell() {
  VISTA_RESULT=$(adb -t "$VISTA_T" shell "(
$1
)
VISTA_RC=\$?
printf '\n__VISTA_LV_RC__=%s\n' \"\$VISTA_RC\"
") || return 125
  VISTA_RESULT=$(printf '%s' "$VISTA_RESULT" | tr -d '\r')
  VISTA_STATUS=$(printf '%s\n' "$VISTA_RESULT" | tail -n 1)
  case "$VISTA_STATUS" in
    __VISTA_LV_RC__=*) VISTA_RC=${VISTA_STATUS#*=} ;;
    *) echo 'missing Vista status marker' >&2; return 125 ;;
  esac
  VISTA_BODY=$(printf '%s\n' "$VISTA_RESULT" | sed '$d')
  test -z "$VISTA_BODY" || printf '%s\n' "$VISTA_BODY"
  case "$VISTA_RC" in ''|*[!0-9]*) return 125;; esac
  test "$VISTA_RC" -le 255 || return 125
  return "$VISTA_RC"
}

PREFLIGHT=$(vista_shell '
  test "$(getprop ro.product.device)" = pigeon_wm150_tiny || exit 10
  test "$(id -u)" = 0 || exit 11
  for c in awk cat date df getprop id ls mkdir pidof readlink rm rmdir sha256sum sleep stat sync; do
    command -v "$c" >/dev/null 2>&1 || { echo "missing target command: $c" >&2; exit 12; }
  done
  test -c /dev/dmi_media_control || exit 13
  test -c /dev/dmi_liveview_store || exit 14
  test ! -e /data/start_lv_dump || { echo marker-already-exists >&2; exit 15; }
  set -- $(pidof dji_shuttle); test "$#" = 1 || { echo bad-dji_shuttle-count >&2; exit 16; }
  set -- $(pidof dji_hdvt_uav); test "$#" = 1 || { echo bad-dji_hdvt_uav-count >&2; exit 17; }
  if test -e /blackbox/liveview_dump; then
    test -d /blackbox/liveview_dump && test ! -L /blackbox/liveview_dump || exit 18
    for f in /blackbox/liveview_dump/uav_liveview_dump_*.h264; do
      test ! -e "$f" || { echo "existing-dump=$f" >&2; exit 19; }
    done
    echo dump_dir_preexisted=1
  else
    echo dump_dir_preexisted=0
  fi
  BB_FREE=$(df -k /blackbox | awk "END {print \$4}")
  case "$BB_FREE" in ""|*[!0-9]*) exit 20;; esac
  test "$BB_FREE" -ge 524288 || { echo "blackbox-free-kib=$BB_FREE" >&2; exit 21; }
  printf "device="; getprop ro.product.device
  printf "shuttle_pid="; pidof dji_shuttle
  printf "hdvt_pid="; pidof dji_hdvt_uav
  printf "blackbox_free_kib=%s\n" "$BB_FREE"
  ls -ld /data /blackbox /dev/dmi_media_control /dev/dmi_liveview_store
') || { echo 'read-only preflight failed' >&2; exit 1; }
printf '%s\n' "$PREFLIGHT"
case "$PREFLIGHT" in *dump_dir_preexisted=1*) DUMP_DIR_PREEXISTED=1;;
  *dump_dir_preexisted=0*) DUMP_DIR_PREEXISTED=0;;
  *) echo 'missing dump-directory state' >&2; exit 1;; esac
```

The preflight must report `pigeon_wm150_tiny`, one process of each named type,
no marker, no matching output, both character devices, and at least 512 MiB
free on `/blackbox`. It performs no target or host artifact write.

### Exact approval gate

Before the next command, obtain this approval verbatim or an unambiguous
confirmation of every clause:

> Approve one cold-boot stock Vista liveview-dump attempt on my owned,
> already-bound Vista: create `/blackbox/liveview_dump` only if absent, create
> empty `/data/start_lv_dump`, and allow stock `dji_shuttle` to create H.264
> output in that directory during
> the current-boot marker race and one normal power cycle; wait no more than
> 45 seconds before beginning post-boot recovery; if root ADB reverted, use
> the previously validated fpv.wtf WebUSB/ADB bridge's single fixed **Enable
> ADB** action once, with no command scan; remove only
> `/data/start_lv_dump` to request stock command 105; pull and checksum every
> exact `uav_liveview_dump_*.h264` created from the
> empty preflight namespace into
> `/Users/sehrawe/Downloads/vista-g3/dumps/vista-lv-boot/<run-id>/`; then
> delete only those verified remote files and remove the dump directory only
> if this run created it and it is empty. No service restart, pairing, radio
> or encoder change, unknown DUSS/ioctl, test binary, key access, or repeat
> run is approved.

If approval is absent or narrower, stop after preflight.

### Create the arm marker and perform the one power cycle

```sh
umask 077
RUN_ID="vista-lv-boot-$(date -u +%Y%m%dT%H%M%SZ)"
case "$RUN_ID" in
  vista-lv-boot-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
  *) echo 'unsafe run id' >&2; exit 1;;
esac
HOST_BASE="$REPO_ROOT/dumps/vista-lv-boot"
HOST_RUN="$HOST_BASE/$RUN_ID"
if test -e "$HOST_BASE"; then
  test -d "$HOST_BASE" && test ! -L "$HOST_BASE" || {
    echo 'unsafe host base' >&2; exit 1;
  }
else
  mkdir -p "$HOST_BASE" || exit 1
fi
test ! -e "$HOST_RUN" || { echo 'host run path exists' >&2; exit 1; }
mkdir "$HOST_RUN" || exit 1
chmod 700 "$HOST_RUN" || exit 1
printf '%s\n' "$PREFLIGHT" > "$HOST_RUN/preflight.txt"
printf 'run_id=%s\ndump_dir_preexisted=%s\n' "$RUN_ID" "$DUMP_DIR_PREEXISTED" \
  > "$HOST_RUN/run.txt"

if test "$DUMP_DIR_PREEXISTED" = 0; then
  vista_shell '
    umask 077
    test ! -e /blackbox/liveview_dump || exit 29
    mkdir /blackbox/liveview_dump || exit 30
    test -d /blackbox/liveview_dump && test ! -L /blackbox/liveview_dump || exit 31
  ' || { echo 'exact dump-directory creation failed' >&2; exit 1; }
fi

vista_shell '
  set -C || exit 32
  umask 077
  : > /data/start_lv_dump || exit 33
  test -f /data/start_lv_dump && test ! -L /data/start_lv_dump || exit 34
  test "$(stat -c %s /data/start_lv_dump)" = 0 || exit 35
  sync
' || {
  echo 'marker creation failed; attempting only exact approved cleanup' >&2
  vista_shell '
    if test -f /data/start_lv_dump && test ! -L /data/start_lv_dump &&
       test "$(stat -c %s /data/start_lv_dump)" = 0; then
      rm /data/start_lv_dump
    fi
  ' >/dev/null 2>&1 || true
  if test "$DUMP_DIR_PREEXISTED" = 0; then
    vista_shell 'rmdir /blackbox/liveview_dump' >/dev/null 2>&1 || true
  fi
  exit 1
}

echo 'POWER OFF VISTA NORMALLY NOW; leave Goggles V1 on. Press Return only when Vista is fully off.'
IFS= read -r _
VISTA_T=''
printf 'vista_power_off_confirmed_host_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  >> "$HOST_RUN/run.txt"
echo 'POWER ON VISTA NOW'
printf 'vista_power_on_cue_host_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  >> "$HOST_RUN/run.txt"
sleep 45
printf '%s' 'Did Goggles V1 show normal stable stock video by 30 seconds? [yes/no] '
IFS= read -r VIDEO_STABLE
case "$VIDEO_STABLE" in yes|YES|y|Y) VIDEO_STABLE=1;; *) VIDEO_STABLE=0;; esac
printf 'stable_stock_video=%s\n' "$VIDEO_STABLE" >> "$HOST_RUN/run.txt"
```

During the 45 seconds, make no setting change. Observe only whether Goggles V1
gets normal, stable stock video. Do not pair or troubleshoot. If video is not
stable by 30 seconds, the attempt is already a failed-link result, but continue
to the marker-removal cleanup at 45 seconds.

### Reacquire, stop, and bound the output

First run `adb devices -l`. If exactly one ADB device is already present, map
its new numeric transport and verify `pigeon_wm150_tiny`; do not run an ADB
enable. If ADB reverted, release the native ADB server, use the same previously
validated fpv.wtf WebUSB/ADB bridge's fixed **Enable ADB** action once, release
the browser's USB connection, and restart the native ADB server. Do not use a
scan, alternate command ID, or unvalidated bridge. This manual action must
finish by the 90-second physical guard.

```sh
adb devices -l || exit 1
ADB_COUNT=$(adb devices | awk 'NR > 1 && $2 == "device" {n++} END {print n + 0}')
case "$ADB_COUNT" in
  0)
    adb kill-server || exit 1
    printf '%s\n' 'USE THE VALIDATED FPV.WTF ENABLE-ADB ACTION ONCE; NO SCAN'
    printf '%s' 'After success, close/release WebUSB, then press Return: '
    IFS= read -r _
    adb start-server || exit 1
    ;;
  1) ;;
  *) echo "expected at most one ADB device, found $ADB_COUNT" >&2; exit 1;;
esac
adb devices -l || exit 1
ADB_COUNT=$(adb devices | awk 'NR > 1 && $2 == "device" {n++} END {print n + 0}')
test "$ADB_COUNT" = 1 || { echo 'Vista ADB did not return uniquely' >&2; exit 1; }
VISTA_T=$(adb devices -l | awk '
  $2 == "device" { for (i=1; i<=NF; i++) if ($i ~ /^transport_id:/) {
    sub(/^transport_id:/, "", $i); print $i
  }}')
case "$VISTA_T" in ''|*[!0-9]*) echo 'invalid post-boot VISTA_T' >&2; exit 1;; esac
test "$(adb -t "$VISTA_T" shell getprop ro.product.device | tr -d '\r')" = pigeon_wm150_tiny || {
  echo 'post-boot identity mismatch' >&2; exit 1;
}
```

The existing `vista_shell` function uses the new `VISTA_T`. Remove only the
marker. This is the event that makes the stock loop attempt command 105.

```sh
vista_shell '
  test "$(getprop ro.product.device)" = pigeon_wm150_tiny || exit 40
  test -f /data/start_lv_dump && test ! -L /data/start_lv_dump || exit 41
  test "$(stat -c %s /data/start_lv_dump)" = 0 || exit 42
  rm /data/start_lv_dump || exit 43
  sync
  test ! -e /data/start_lv_dump || exit 44
' || { echo 'exact marker cleanup failed; do not reboot or repeat' >&2; exit 1; }

STOPPED=0
n=0
while test "$n" -lt 10; do
  if vista_shell '
    set -- $(pidof dji_shuttle); test "$#" = 1 || exit 45
    for fd in /proc/$1/fd/*; do
      P=$(readlink "$fd" 2>/dev/null) || continue
      case "$P" in /blackbox/liveview_dump/uav_liveview_dump_*.h264) exit 46;; esac
    done
  ' >/dev/null
  then STOPPED=1; break
  fi
  sleep 1
  n=$((n + 1))
done
test "$STOPPED" = 1 || {
  echo 'dump fd did not close within 10 seconds; marker is gone, stop live work' >&2
  exit 1
}
```

This proves AP file closure, not CP receipt of command 105. Enumerate files only
after closure. The preflight namespace was empty, so each match is run-created.
Record exact paths; never use a wildcard in `rm`.

```sh
REMOTE_LIST=$(vista_shell '
  N=0
  for f in /blackbox/liveview_dump/uav_liveview_dump_*.h264; do
    test -f "$f" && test ! -L "$f" || continue
    printf "%s\n" "$f"
    N=$((N + 1))
  done
  test "$N" -ge 1 || exit 47
  test "$N" -le 8 || exit 48
') || { echo 'unexpected output namespace' >&2; exit 1; }
printf '%s\n' "$REMOTE_LIST" > "$HOST_RUN/remote-files.txt"
FILE_COUNT=$(printf '%s\n' "$REMOTE_LIST" | wc -l | tr -d ' ')
while IFS= read -r REMOTE_FILE; do
  case "$REMOTE_FILE" in /blackbox/liveview_dump/uav_liveview_dump_*.h264) ;;
    *) echo "unsafe remote path: $REMOTE_FILE" >&2; exit 1;; esac
  BASE_NAME=${REMOTE_FILE##*/}
  FILE_INDEX=${BASE_NAME#uav_liveview_dump_}; FILE_INDEX=${FILE_INDEX%.h264}
  case "$FILE_INDEX" in ''|*[!0-9]*) echo "unsafe dump index: $FILE_INDEX" >&2; exit 1;; esac
done <<EOF
$REMOTE_LIST
EOF
SIZE_SNAPSHOT_1=$(vista_shell "while IFS= read -r f; do stat -c '%n %s' \"\$f\"; done <<'EOF'
$REMOTE_LIST
EOF") || exit 1
sleep 3
SIZE_SNAPSHOT_2=$(vista_shell "while IFS= read -r f; do stat -c '%n %s' \"\$f\"; done <<'EOF'
$REMOTE_LIST
EOF") || exit 1
printf '%s\n' "$SIZE_SNAPSHOT_1" > "$HOST_RUN/sizes-after-stop-1.txt"
printf '%s\n' "$SIZE_SNAPSHOT_2" > "$HOST_RUN/sizes-after-stop-2.txt"
test "$SIZE_SNAPSHOT_1" = "$SIZE_SNAPSHOT_2" || {
  echo 'output size changed after stop' >&2; exit 1;
}
```

Exactly one file is required for an unambiguous boot attempt. More than one is
a timing failure caused by the current-boot marker race or an unexpected index
change. Pull and clean every recorded file, but do not call that result a
successful boot-order test. For each file, require size at most 1 GiB; a zero
size is a valid negative artifact. The pull phase also compares each file's
`mtime` with `date +%s - /proc/uptime`; the sole positive candidate must have
been opened or written during the current boot. This rejects a valid-looking
file produced only by the pre-power-off marker race.

### Pull, checksum, inspect offline, and clean exactly

```sh
: > "$HOST_RUN/SHA256SUMS.remote"
: > "$HOST_RUN/remote-metadata.txt"
BOOT_TOUCHED_COUNT=0
while IFS= read -r REMOTE_FILE; do
  case "$REMOTE_FILE" in
    /blackbox/liveview_dump/uav_liveview_dump_*.h264) ;;
    *) echo "unsafe remote path: $REMOTE_FILE" >&2; exit 1;;
  esac
  BASE_NAME=${REMOTE_FILE##*/}
  FILE_INDEX=${BASE_NAME#uav_liveview_dump_}
  FILE_INDEX=${FILE_INDEX%.h264}
  case "$FILE_INDEX" in ''|*[!0-9]*) echo "unsafe dump index: $FILE_INDEX" >&2; exit 1;; esac
  LOCAL_PART="$HOST_RUN/$BASE_NAME.part"
  LOCAL_FILE="$HOST_RUN/$BASE_NAME"
  test ! -e "$LOCAL_PART" && test ! -e "$LOCAL_FILE" || exit 1
  REMOTE_META=$(vista_shell "
    test -f '$REMOTE_FILE' && test ! -L '$REMOTE_FILE' || exit 50
    S=\$(stat -c %s '$REMOTE_FILE') || exit 51
    test \"\$S\" -le 1073741824 || exit 52
    M=\$(stat -c %Y '$REMOTE_FILE') || exit 53
    NOW=\$(date +%s) || exit 54
    UP=\$(awk '{print int(\$1)}' /proc/uptime) || exit 55
    BOOT=\$((NOW - UP))
    printf 'size=%s\\nmtime=%s\\nnow=%s\\nboot_epoch=%s\\n' \"\$S\" \"\$M\" \"\$NOW\" \"\$BOOT\"
    sha256sum '$REMOTE_FILE' || exit 56
  ") || exit 1
  REMOTE_SIZE=$(printf '%s\n' "$REMOTE_META" | awk -F= '/^size=/{print $2}')
  REMOTE_MTIME=$(printf '%s\n' "$REMOTE_META" | awk -F= '/^mtime=/{print $2}')
  REMOTE_NOW=$(printf '%s\n' "$REMOTE_META" | awk -F= '/^now=/{print $2}')
  BOOT_EPOCH=$(printf '%s\n' "$REMOTE_META" | awk -F= '/^boot_epoch=/{print $2}')
  REMOTE_SHA=$(printf '%s\n' "$REMOTE_META" | awk 'NR==5 {print tolower($1)}')
  for N in "$REMOTE_SIZE" "$REMOTE_MTIME" "$REMOTE_NOW" "$BOOT_EPOCH"; do
    case "$N" in ''|*[!0-9]*) exit 1;; esac
  done
  case "$REMOTE_SHA" in ''|*[!0-9a-f]*) exit 1;; esac
  test ${#REMOTE_SHA} -eq 64 || exit 1
  if test "$REMOTE_MTIME" -ge "$BOOT_EPOCH" && test "$REMOTE_MTIME" -le "$REMOTE_NOW"; then
    BOOT_TOUCHED=1
    BOOT_TOUCHED_COUNT=$((BOOT_TOUCHED_COUNT + 1))
  else
    BOOT_TOUCHED=0
  fi
  printf '%s size=%s mtime=%s boot_epoch=%s boot_touched=%s\n' \
    "$REMOTE_FILE" "$REMOTE_SIZE" "$REMOTE_MTIME" "$BOOT_EPOCH" "$BOOT_TOUCHED" \
    >> "$HOST_RUN/remote-metadata.txt"
  adb -t "$VISTA_T" pull "$REMOTE_FILE" "$LOCAL_PART" || exit 1
  test "$(stat -f %z "$LOCAL_PART")" = "$REMOTE_SIZE" || exit 1
  LOCAL_SHA=$(shasum -a 256 "$LOCAL_PART" | awk '{print $1}') || exit 1
  test "$LOCAL_SHA" = "$REMOTE_SHA" || exit 1
  mv "$LOCAL_PART" "$LOCAL_FILE" || exit 1
  printf '%s  %s\n' "$LOCAL_SHA" "$BASE_NAME" >> "$HOST_RUN/SHA256SUMS.remote"
done <<EOF
$REMOTE_LIST
EOF

python3 - "$HOST_RUN" > "$HOST_RUN/h264-check.txt" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
files = sorted(root.glob('uav_liveview_dump_*.h264'))
if not files:
    raise SystemExit('no pulled H.264 file')
for path in files:
    size = path.stat().st_size
    data = path.open('rb').read(min(size, 4 * 1024 * 1024))
    types = []
    i = 0
    while True:
        j = data.find(b'\x00\x00\x00\x01', i)
        if j < 0 or j + 4 >= len(data):
            break
        types.append(data[j + 4] & 0x1f)
        i = j + 4
    verdict = 'empty-negative' if size == 0 else (
        'annex-b-sps-present' if 7 in types else 'nonempty-no-sps-in-first-4MiB')
    print(f'{path.name} size={size} nal_types={sorted(set(types))} verdict={verdict}')
PY
if test "$FILE_COUNT" = 1 && test "$BOOT_TOUCHED_COUNT" = 1 &&
   test "$VIDEO_STABLE" = 1 &&
   grep -q 'verdict=annex-b-sps-present' "$HOST_RUN/h264-check.txt"; then
  RUN_RESULT='candidate-positive'
else
  RUN_RESULT='negative-or-inconclusive'
fi
printf 'result=%s\n' "$RUN_RESULT" >> "$HOST_RUN/run.txt"
```

A positive result requires one current-boot-touched file, nonzero size, a
four-byte Annex-B SPS (type 7) in the first 4 MiB, stable stock video, and clean
AP stop. Preserve the host artifact for either positive or negative results.
The parser is only a structural check; it does not claim full decode
correctness.

Delete each remote file only after its size and SHA-256 matched the local pull:

```sh
while IFS= read -r REMOTE_FILE; do
  BASE_NAME=${REMOTE_FILE##*/}
  EXPECTED_SHA=$(awk -v n="$BASE_NAME" '$2==n {print $1}' "$HOST_RUN/SHA256SUMS.remote")
  test ${#EXPECTED_SHA} -eq 64 || exit 1
  CURRENT_SHA=$(vista_shell "sha256sum '$REMOTE_FILE'" | awk '{print tolower($1)}') || exit 1
  test "$CURRENT_SHA" = "$EXPECTED_SHA" || exit 1
  vista_shell "rm '$REMOTE_FILE' && test ! -e '$REMOTE_FILE'" || exit 1
done <<EOF
$REMOTE_LIST
EOF

if test "$DUMP_DIR_PREEXISTED" = 0; then
  vista_shell '
    test -d /blackbox/liveview_dump && test ! -L /blackbox/liveview_dump || exit 60
    rmdir /blackbox/liveview_dump || exit 61
  ' || { echo 'run-created dump directory is not empty; leave it and stop' >&2; exit 1; }
fi
vista_shell '
  test ! -e /data/start_lv_dump || exit 62
  for f in /blackbox/liveview_dump/uav_liveview_dump_*.h264; do
    test ! -e "$f" || exit 63
  done
' || exit 1
(cd "$HOST_RUN" && shasum -a 256 uav_liveview_dump_*.h264 > SHA256SUMS.host) || exit 1
printf 'cleanup_verified_host_utc=%s\nfile_count=%s\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$FILE_COUNT" >> "$HOST_RUN/run.txt"
```

Do not power-cycle again as cleanup. Leave the stock services and RF settings
as observed.

### Stop conditions

Stop without a workaround on any identity/process/node mismatch, existing
marker or matching dump, less than 512 MiB free, path collision, symlink,
missing command, marker-creation error, unexpected reboot/USB target, or any
need for a service/radio/encoder change. During the live window, stop the
interpretation on unstable/no stock video, but still perform marker removal and
exact cleanup.

If post-boot ADB cannot be restored, use 90 seconds from the power-on cue as the
hard physical guard: power the Vista off normally to bound further output. The
marker then remains persistent. Do **not** power it on for normal use or repeat
the experiment; a separately approved cleanup session must identify the Vista,
remove exactly `/data/start_lv_dump`, wait for AP file closure if possible,
pull any run-created files, and verify cleanup first.

If marker removal fails, the dump fd does not close in ten seconds, output
continues growing, a file exceeds 1 GiB, checksum/size differs, or an unexpected
file appears, preserve the host evidence already obtained and stop. Do not use
a signal, service restart, test binary, unknown command, or a second power
cycle as recovery.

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
| What is the stock boot-arm? | A level-triggered `/data/start_lv_dump` marker polled by `dji_shuttle`; it remains until an operator removes it. |
| Does a boot-present marker prove command 104 precedes the first SPS? | **No.** It is the earliest known stock AP trigger, but CP task/graph startup and the encoder are not synchronized to the AP marker check. |
| How is the output named? | The decimal value read from `dji_CPARM0.cfg`, or 0 on missing/invalid/negative input, formatted as `uav_liveview_dump_%d.h264` and opened with `"wb"`. |
| What stops it? | Marker removal makes the AP attempt command 105, join/flush/close its tasks and file, then clear its active handle. Command 105 still has no CP acknowledgment. |
| What does a power cycle do? | It clears volatile AP/CP branch state but preserves the `/data` marker and `/blackbox` file, so an uncleared marker re-arms. |
| Is `/dev/dmi_liveview_store` passive? | **No.** It is command-created and stream-start-gated. |
| Is `/dev/dmi_data_video` a passive Vista TX mirror? | **Not established.** |

## Remaining unknowns

- Which of the three compiled UAV pipeline variants was active in the archived
  Vista run.
- Whether task 203 received `0x518c`, and whether branch construction succeeded.
- Whether any SPS occurred after command 104 in that run.
- Whether production encoder configuration repeats SPS/PPS at every IDR or only
  at selected stream starts.
- The LT150 Linux launch-script/boot-log ordering between `dji_shuttle` and the
  first CP encoder NAL; those artifacts are not present in the local AP subset.
- Whether the current-boot marker-creation race produces a file before the
  physical power-off in a future cold-boot run.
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
  --start-address=0x3a80 --stop-address=0x3eb0 \
  work/vista-live/system/bin/dji_shuttle

arm-none-eabi-objdump -d \
  --start-address=0xa280 --stop-address=0xb160 \
  work/vista-live/system/bin/dji_shuttle

arm-none-eabi-objdump -D -b binary -m arm \
  --adjust-vma=0x10020000 \
  --start-address=0x1012e058 --stop-address=0x1012e12c \
  work/fw/cp_RTOS.bin

strings -a -t x work/fw/cp_RTOS.bin \
  | grep -E 'ThreadDmi15MediaStore|p1_app_uav_wl_storage|p1_srv_lv_strmOut'
```

No helper was added because the host ELF/DWARF tools reproduce every material
finding directly.
