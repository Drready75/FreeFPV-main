# `dji_shuttle` RNDIS liveview path: offline static analysis

## Scope and evidence boundary

The original static trace used local files, pyelftools, and Capstone. The [metadata control](#does-the-output-identify-an-original-radio-record) also executed selected instructions on synthetic clear input in Unicorn. No device, live video, or session material was needed.

Artifacts:

| Artifact | SHA-256 | Role |
|---|---|---|
| `work/vista-live/system/bin/dji_shuttle` | `d0a59315540d922bb7921a4f49abd1269fe0ef1f7fc38c4c53389f9dc501021d` | Stripped ARMv7 AP executable |
| `work/fw/cp_RTOS.bin` | `500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97` | Raw little-endian A32 CP image, load base `0x10020000` |

Addresses for `dji_shuttle` are ELF VAs before PIE load bias. CP addresses are
load VAs; subtract `0x10020000` for file offsets.

Evidence is labeled as follows:

- **Disassembly:** recovered instructions, call targets, constants, and control
  flow. This establishes behavior.
- **String:** an embedded diagnostic, source path, function name, node, or IP.
  A string alone does not establish reachability or semantics.
- **Inference:** the smallest conclusion consistent with the recovered graph.

## Result

The `rm_liveview_usb_gadget_vt.c` path is a UDP sender, not a TCP server or
client:

```text
CP role-specific encoded stream side branch
  -> p1_srv_lv_strmOut
  -> CP DMI channel 43
  -> /dev/dmi_liveview_store
  -> bridge packet claim + mmap
  -> rm_liveview_source consumer callback
  -> UDP sendto(192.168.42.105:8080)
```

`dji_shuttle` calls `socket(AF_INET, SOCK_DGRAM, 0)`. It never calls `bind` or
`connect` in this path. Every transmitted packet uses `sendto`; Linux therefore
chooses the local RNDIS address and ephemeral source port. The fixed destination
is `192.168.42.105:8080`.

The UDP payload is the source packet's complete `payload_vaddr`/`payload_size`.
The AP callback adds no framing, length word, sequence word, or fragmentation
header. The source payload already has an eight-byte prefix before the Annex-B
NAL: the callback checks `payload_vaddr + 8` for `00 00 00 01 67`, but passes
`payload_vaddr` itself to `sendto`. A receiver must therefore not treat the UDP
payload as a bare Annex-B NAL without accounting for that existing prefix.

Command 106's two compiled GND start cases create a VFSB and `p1_srv_lv_strmOut`, then attach to an existing encoded-stream output. Neither start case creates an encoder. This identifies a forwarding branch in the CP image. It does not establish which exporter the retail V1 USB liveview uses or exclude an encoder elsewhere upstream.

## Recovered AP functions

`.ARM.exidx` entries and bounded Thumb decoding recover these functions:

| Function | Range | Material behavior |
|---|---:|---|
| USB consumer prepare | `[0x10114, 0x10188)` | Sets `lv_igr_cnt = 100` |
| `rm_usb_gadget_check_connection` | `[0x10188, 0x10310)` | Reads Android USB state and tests `CONFIGURED` |
| `rm_usb_gadget_detect_host` | `[0x10310, 0x103c4)` | In this build, writes `pigeon_host = 1` for valid pointers |
| USB host-detect task | `[0x103c4, 0x10760)` | Polls USB state, attaches/detaches the consumer |
| Annex-B SPS predicate | `[0x10760, 0x10794)` | Tests exactly `00 00 00 01 67` |
| USB consume callback | `[0x10794, 0x10acc)` | Applies the local start window and calls `sendto` |
| `rm_usb_gadget_vt_init` | `[0x10acc, 0x10d2c)` | Builds consumer object, opens UDP socket, starts detect task |

The embedded `__func__` and source strings corroborate the names. The bounds and
behavior above come from decoded instructions, not those strings.

## Socket and destination

**Disassembly:**

- `0x10bae`–`0x10bc2` sets `r0 = 2`, `r1 = 2`, `r2 = 0` and calls
  `socket@plt`: `AF_INET`, `SOCK_DGRAM`, protocol 0.
- `0x1095e`–`0x10968` calls `inet_aton` on `192.168.42.105`.
- `0x10972` loads `0x901f` into the `sin_port` field. In little-endian memory
  this is network-order `1f 90`, decimal port 8080.
- `0x1096c`–`0x10984` passes a 16-byte `sockaddr_in` to `sendto` with flags 0.
- The path has no `bind` or `connect` call.

**Strings:** `192.168.42.105` and the diagnostic `transfer liveview with rndis`
confirm the intended interface, but the instructions establish the tuple and
transport.

## Source packet/ring and local consumer commands

`rm_liveview_source.c` opens `/dev/dmi_liveview_store` with
`O_RDWR | O_CLOEXEC`. Its packet path is the same bridge ABI used by the file
dump path:

1. ioctl `0x800c4207` claims a 12-byte bridge ownership record.
2. The code page-aligns its physical address and size and maps it read-only.
3. It accepts only payload offsets whose bits outside `0x80` are zero, i.e. 0
   or `0x80`.
4. The userspace packet passed to a consumer contains mapped base/map length,
   CP packet address, payload pointer, payload length, and the ownership record.
5. After the callback, it unmaps and uses ioctl `0x400c4208` to release the
   packet.

The local liveview-source queue uses an eight-byte command:

```c
struct consumer_command {
    uint32_t id;       // 0 attach, 1 detach
    void    *consumer;
};
```

The RNDIS consumer has priority 1, name `usb_vt_csm`, a prepare callback, and a
consume callback. Attach switches the source's active consumer and creates its
data task. Detach stops that task and removes this exact consumer.

The data task initializes a 16-byte `mdia` command and sends command **106**
when it starts. Switching away from the active consumer sends command **107**.
These are not command 104/105.

## Startup and connection gates

The main initialization path logs and tests `b_robomaster`. When it is nonzero,
it initializes the media-command channel and liveview source, calls
`rm_usb_gadget_vt_init`, and then starts the liveview-source control task.
`rm_usb_gadget_vt_init` immediately opens the UDP socket and creates
`usb_detect_task`; it does not wait for a radio link.

The runtime USB predicate is:

1. open `/sys/class/android_usb/android0/state`;
2. read up to 16 bytes;
3. compare the first ten bytes with `CONFIGURED`; and
4. on a new configured transition, call `rm_usb_gadget_detect_host`.

In this compiled AP image, `rm_usb_gadget_detect_host` performs pointer checks
and then writes `1` to its output. There is no runtime UAV/GND query in that AP
function and no check of an RNDIS interface address, carrier, route, V1 peer, or
RF-link state. The `rndis not openned` diagnostic corresponds to a negative UDP
socket fd, not an RNDIS carrier test.

Consequently, the AP socket, consumer attach, and command 106 can run without a
V1 link. Static analysis does not guarantee that encoded packets will then
exist. Live UAV imagery requires an upstream encoded source; the CP image also
contains a `startup.h264` string, but no recovered reference proves that this
specific command-106 branch publishes it while unlinked.

## SPS behavior

There are two separate SPS mechanisms.

### CP publication gate

Both command-104 and command-106 branches create `p1_srv_lv_strmOut`. That
service starts in state 1 and does not publish on DMI channel 43 until its
encoded callback sees a four-byte Annex-B SPS. This is the strict producer gate
documented in `research/dmi_video_paths_static.md`.

### AP RNDIS resynchronization window

The USB consumer prepare callback sets `lv_igr_cnt` to 100. The consume callback
then:

- drops the first 50 source packets unconditionally;
- for the next 50, drops packets until one has `00 00 00 01 67` at payload
  offset `+8`;
- if it finds that SPS, sets the counter to zero and sends that same packet; and
- if it finds no SPS, the counter still reaches zero and later packets are sent.

The AP logic is therefore a bounded SPS-alignment attempt, not an indefinite SPS
gate. The upstream CP service remains the strict gate.

## Command 104/105 reconciliation and role gate

The CP media-command receiver distinguishes two role-specific pairs:

| AP commands | CP source path | Signals to task 203 | Compiled handlers |
|---|---|---|---|
| 104 / 105 | `p1_app_uav_wl_storage.c` | `0x518c` / `0x518d` | Three UAV variants |
| 106 / 107 | `p1_app_gnd_wl_storage_demo.c` | `0x518e` / `0x518f` | Two GND variants |

The wrappers at `0x101231c4` and `0x10123254` look up task ID `0xcb` (203),
allocate a signal, and queue `0x518e` or `0x518f`. The command-104 wrappers at
`0x1012e4a0` and `0x1012e530` do the same with `0x518c` and `0x518d`.

Command 106's GND start cases at `0x10125b9c` and `0x10127b88` both call:

- VFSB create `0x101546e8`;
- `p1_srv_lv_strmOut` create `0x1014cb18`; and
- service start `0x1014d094`.

Thus RNDIS is structurally the GND-role version of the liveview-store side
branch. The AP code does not enforce that role; the CP task implementation does.
On a UAV-selected task, command 106 can be delivered but there is no recovered
UAV handler for `0x518e/0x518f`. Command 104 is the corresponding UAV path and
feeds the file-dump consumer rather than this USB consumer's start/stop pair.

## Encoded-stream provenance

The static result is **existing encoded H.264, no local re-encode in the RNDIS
branch**:

- Both GND command-106 start cases tee an existing output through VFSB.
- Both create the same `p1_srv_lv_strmOut` packetizer used by command 104.
- The start cases contain no encoder creation call.
- The service callback recognizes Annex-B H.264 NALs and waits for an SPS.
- The AP forwards the CP-provided payload without calling FFmpeg or an encoder.

The normal ground codec has a conditional edge to this CP service. The AP code in this trace comes from **Vista**, not an identified V1 goggles exporter. There is no observed retail V1 UDP datagram in this test.

## Does the output identify an original radio record?

**On the tested branch, different record numbers and different input boundaries can produce identical output bytes.** The [offline control](../lab/scripts/verify_pigeon_liveview_metadata.py) exercises three operations on the pinned images:

1. The MAC prefix writer puts `ff` and the low byte of the completed node sequence into a local eight-byte prefix. It does not copy the high byte there.
2. The ground release helper passes the clear slot to `p1_srv_lv_strmOut` at `0x10139ba4`. Its pointer skips the local prefix. The separate eight-byte frame tag at the start of the first input remains. The fixture supplies the completed clear slot between these two operations. It does not simulate a codec transform.
3. The packetizer combines its inputs until the terminal marker. The Vista AP code selects the payload from the resulting bridge packet. The control stops before `sendto` and compares the selected bytes.

The [eight cases](../work/pigeon-liveview-metadata-zkvkz953/receipt.json) used three inert Annex-B-shaped units, one frame tag, and a length/sum trailer. The CP service was past startup, with its 128-byte bridge descriptor enabled and its optional second wrapper disabled. The test supplied private buffer space and inert lock and publication services. The stock instructions copied and aggregated the data.

A separate [stream-start control](../work/pigeon-liveview-metadata-zkvkz953/startup-control.json) exercised the shared SPS gate before the ordinary-frame state. It did not test which events cause a physical encoder to supply an SPS.

| Change to the fixture | Observation |
|---|---|
| Change the MAC sequence from `0x51a6` to `0x51a7`. | The local prefix changes from `ff a6` to `ff a7`. The entire 176-byte bridge packet and the 48 selected bytes stay identical. |
| Change the MAC sequence from `0x51a6` to `0x52a6`. | The local prefix and both outputs stay identical. |
| Supply the 48 bytes as `48`, `18+30`, `28+20`, or `18+10+20`. | All four cases produce one identical bridge packet. The sender selects exactly the original 48 bytes in each case. The callback boundaries do not survive. |
| Change the service's local sequence from 7 to 8. | The bridge descriptor changes. The selected payload does not change. |
| Change the inner frame tag's 24-bit value from `0x1234` to `0x1235`. | The selected payload changes. This field survives the tested path, independently of the synthetic MAC sequence. |

This counterexample establishes ambiguity even if the output contains the complete clear frame without any change to its bytes. A frame tag identifies a different layer from a MAC record. Without an independent association, the output alone cannot tell which input grouping was used. The test does not rule out additional side information or other firmware paths.

### Which USB path did the retail V1 use?

The [V1 init snapshot](../dumps/goggles_v1-20261209-185450/init_rc.txt#L26-L33) configures RNDIS and FunctionFS bulk as separate functions. It also declares a [separate bulk service](../dumps/goggles_v1-20261209-185450/init_rc.txt#L382). That shows configuration, not which process supplied video. The V1 AP inventory contains no `dji_shuttle` binary to match the one in this trace.

The public [V1/V2 DigiView client](https://github.com/fpvout/DigiView-Android/blob/42ae75d2eab0fffe85d7016a8f79091f2ebcde36/app/src/main/java/com/fpvout/digiview/UsbMaskConnection.java#L25-L33) uses USB bulk. Its [H.264 extractor](https://github.com/fpvout/DigiView-Android/blob/42ae75d2eab0fffe85d7016a8f79091f2ebcde36/app/src/main/java/com/fpvout/digiview/H264Extractor.java#L77-L99) passes byte ranges to the decoder and advances a local timestamp. It does not identify radio records. This does not prove that every byte on that USB stream lacks metadata. No build-matched writer or ordinary V1 USB capture in this archive establishes the missing association.

## CP provenance of task/channel labels

The labels in `research/dmi_video_paths_static.md` do not come from AP strings:

- `dji_shuttle` contains neither `p1_app_uav_wl_storage.c` nor
  `p1_srv_lv_strmOut.c`.
- `cp_RTOS.bin` contains both exact source paths.
- Task **203** is reconstructed from CP instructions loading `0xcb` before the
  task lookup/queue sequence in both command wrapper families.
- Signal **`0x518c`** is a CP `movw` at `0x1012e4d4`.
- Channel **43** is a CP `mov r8, #0x2b` at `0x1014ccbc`; that register is
  passed to packet allocation at `0x1014cccc` and submission at `0x1014cd18`.

Therefore `task 203`, `0x518c`, and `channel 43` are reconstructed CP
disassembly facts. The associated component names are CP source-path strings.
They are not AP strings and should not be presented as if `dji_shuttle` named
them.

## Reproduction

```sh
cd /Users/sehrawe/Downloads/vista-g3
.venv/bin/python tools/verify_dji_shuttle_rndis.py --json
# Optional execution control: Unicorn 2.1.4, Capstone, and pyelftools
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_pigeon_liveview_metadata
.venv/bin/python -m pytest -q lab/tests/test_verify_dji_shuttle_rndis.py
```

The verifier checks hashes, mixed ARM/Thumb instruction evidence, unwind bounds,
endpoint constants, ring ioctls, command IDs, role-specific CP signals, source
paths, and channel 43. It reads artifacts only.
