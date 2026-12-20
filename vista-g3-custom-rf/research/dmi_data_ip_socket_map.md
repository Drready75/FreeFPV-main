# `dmi_data_ip` socket map and header-only classifier

## Scope and evidence rules

This report is offline static analysis of the archived artifacts below. No target
binary was executed, no device or network was accessed, no active probe was
added, and no secret file was read.

| Artifact | SHA-256 | Role |
|---|---|---|
| `dumps/goggles_v1-20261209-185450/files/system/bin/dji_hdvt_gnd` | `0f70818cfffd9d6b72cc7eeae034219abc8552216ed267fdb802c08701db739b` | Goggles V1/GND HDVT service |
| `work/vista-live/system/bin/dji_hdvt_uav` | `fc1d833ba6c8e8935b3f5778085b43a0889dc0bcacabadb431e200967480ceb0` | Vista/UAV HDVT service |
| `dumps/goggles_v1-20261209-185450/files/system/bin/modem_info.sh` | not required for binary identity | Role-to-address script |
| `dumps/goggles_v1-20261209-185450/{net,dmesg,init_rc,ps}.txt` | archived observations | Interface, launch, and process evidence |

Addresses below are ELF virtual addresses before PIE load bias. Both ELFs are
stripped ARMv7 32-bit PIEs, predominantly Thumb-2. Function names are tied to
embedded `__func__`, task-name, source-path, and diagnostic strings where
available. A name marked **inferred** is descriptive rather than an embedded
symbol.

Evidence labels used in this report:

- **Static proof:** a value or call is present in an archived binary or script,
  with its control-flow or data reference recovered.
- **Archived runtime proof:** a collected text artifact records the state at the
  time it was taken.
- **Inference:** the evidence is consistent with a role but does not establish
  it. Inference is never promoted to protocol identification.

## Result

The two archived `dji_hdvt_*` binaries do **not** create an IP socket whose
local or remote address is in `192.168.41.0/24`. Their directly visible sockets
are:

1. Unix datagram control sockets under `/sdr` or `/hdvt`;
2. three Goggles-side TCP log clients to `127.0.0.1:8897` through
   `127.0.0.1:8899`;
3. a Goggles-side kernel uevent socket opened through Android's
   `uevent_open_socket` helper.

The binaries configure `dmi_data_ip` and install it as a default route, but no
direct `bind`, `connect`, or `sendto` call in either ELF names the
`192.168.41.x` peer. DUML/DUSS command traffic handled by these services enters
through `/dev/dmi_msg_local_cmd` and `/dev/dmi_msg_amt_cmd`, separate Pigeon
character devices. Neither target binary references `/dev/dmi_data_video` or
`/dev/dmi_liveview_store`.

Therefore the collected set does not statically identify an owning process,
thread, transport port, or application protocol for a future
`dmi_data_ip` IP flow. Such a flow may belong to an uncollected process or to
one of the linked but uncollected `libduml_*` libraries. Header-only output can
classify its shape, direction, and strength as a control/telemetry or bulk/video
*candidate*, but cannot prove DUML or video.

## Interface and endpoint map

### Static proof

Both binaries run ordinary `ip` commands rather than opening the network
interface directly:

| Role/binary | Owning function | Relevant calls | Configured address and route |
|---|---|---|---|
| UAV, `dji_hdvt_uav` | `hu_hdvt_task_start` `[0x10964, 0x10c8c)` | `system` at `0x1097e`, `0x109f8`, `0x10a72`, and `0x10aea` | bring up and flush `dmi_data_ip`; add `192.168.41.1/24`; add default route on `dmi_data_ip` |
| GND/GLASS, `dji_hdvt_gnd` | `hg_hdvt_task` `[0x0e330, 0x10760)` | `system` at `0x0eb8a`, `0x0ec04`, `0x0ec88`, and `0x0ecfc` | bring up and flush `dmi_data_ip`; add `.2/24` or `.3/24` by role; add default route on `dmi_data_ip` |

`modem_info.sh` independently defines:

| Script role | Local address | Remote address |
|---|---:|---:|
| UAV | `192.168.41.1` | `192.168.41.2` |
| GND | `192.168.41.2` | `192.168.41.1` |
| GLASS | `192.168.41.2` | `192.168.41.1` |

The `.3` branch exists in `dji_hdvt_gnd`; the collected script does not assign
`.3` to a named role. Treat `.3` as a statically supported alternate ground
address, not as the normal V1 address.

### Archived runtime proof

`net.txt` records the V1 interface as:

```text
dmi_data_ip: POINTOPOINT,MULTICAST,NOARP,UP,LOWER_UP; MTU 1500
inet 192.168.41.2/24
RX 0 packets / 0 bytes; TX 1 packet / 48 bytes
```

`dmesg.txt` records the Pigeon driver registering the type-1 IP bridge and the
`ip` helper opening it. The snapshot proves that the interface was live at
`.2`; it does not reveal an IP protocol, port, socket owner, or payload type.
One 48-byte transmitted packet is insufficient to distinguish keepalive,
control, TCP, UDP, or another IP protocol.

No archived `/proc/net/{tcp,udp,...}`, `ss`, `netstat`, socket-to-PID listing, or
packet capture was found. `ps.txt` contains only its header, so it contributes
no ownership evidence.

## Complete direct socket census

### `dji_hdvt_gnd`

| Protocol and endpoint | Setup/call sites | Owner | Receive/send path | Classification |
|---|---|---|---|---|
| Unix `AF_UNIX/SOCK_DGRAM`, local bind `/sdr/sdrs_hdvt_socket` | `socket` `0x03d70`; `bind` `0x03de4` in `main` `[0x0377c, 0x04604)` | created by `main`; consumed by `hg_hdvt_task` `[0x0e330, 0x10760)` | `read` `0x100e8`, up to 1024 bytes; no `recvfrom` import | Local SDR/HDVT control. Not IP, not `dmi_data_ip`, not video. The binary logs `sdrs hdvt socket recv msg id` after this read. |
| IPv4 `AF_INET/SOCK_STREAM`, unbound local endpoint, remote `127.0.0.1:8897+index`, `index=0..2` | `socket` `0x10aa4`; `connect` `0x10af6` in helper `[0x10a58, 0x10b9c)` (**inferred** `sdrlog_create_client`) | called by `hg_sdrlog_task` `[0x10b9c, 0x10d54)` and `hg_sdrlog_usbsock_init` `[0x10ebc, 0x10f74)` | `read` `0x10c62`; local source address/port selected by the loopback stack | SDR logging. Loopback only, so it cannot appear on `dmi_data_ip`. Ports are statically `8897`, `8898`, and `8899`; there is no bind. |
| Unix `AF_UNIX/SOCK_DGRAM`, unnamed local endpoint, remote `/sdr/sdrs_log_socket` | `socket` `0x10d82`; `sendto` `0x10e08` in `hg_sdrlog_cmd` `[0x10d54, 0x10ebc)` | synchronous helper called from the HDVT control path | sends a four-byte command; no receive path in the helper | Local logging control. Not IP or video. |
| Kernel uevent socket, address family hidden inside the imported Android helper | `uevent_open_socket` `0x1cf72` in `uevent_init` `[0x1cf58, 0x1d108)` | local hotplug/uevent subsystem | `uevent_kernel_multicast_recv` helper; no IP address or port | Kernel event monitoring. Not IPv4/IPv6 and not `dmi_data_ip` application traffic. |

The only imported `connect` belongs to the loopback logger. The ELF imports no
`recvfrom`, `listen`, or `accept`. Its only imported `sendto` is the Unix
logging command above.

### `dji_hdvt_uav`

| Protocol and endpoint | Setup/call sites | Owner | Receive/send path | Classification |
|---|---|---|---|---|
| Unix `AF_UNIX/SOCK_DGRAM`, unnamed local endpoint, remote `/hdvt/hdvt_wifi_socket` | `socket` `0x0eda2`; `sendto` `0x0ee46` in `hu_hdvt_send_msg_to_wifi` `[0x0ed5c, 0x0eee0)` | synchronous helper used for Wi-Fi/SDR state notifications | sends four or five bytes; no receive path in the helper | Local Wi-Fi/SDR control or heartbeat. Not IP, not `dmi_data_ip`, not video. |
| Unix `AF_UNIX/SOCK_DGRAM`, local bind `/sdr/sdrs_hdvt_socket` | `socket` `0x10ddc`; `bind` `0x10e4e` in `hu_hdvt_init` `[0x10c8c, 0x110a8)` | created by `hu_hdvt_init`; consumed by `hu_hdvt_task` `[0x0eee0, 0x108f8)` through `hu_hdvt_task_entry` `[0x108f8, 0x10964)` | `read` `0x10270`, up to 1024 bytes; no `recvfrom` import | Local SDR/HDVT control. Not IP or video. The binary logs `sdrs hdvt recv msg id` after this read. |

The UAV ELF imports no `connect`, `recvfrom`, `listen`, or `accept`. Its only
imported `sendto` is the Unix Wi-Fi notification helper.

### Negative result and its boundary

The direct call census covers every libc `socket`, `bind`, `connect`, and
`sendto` PLT call in both target ELFs. The separate GND
`uevent_open_socket` helper is also listed above. This proves that the target
executables themselves have no direct `192.168.41.x` socket setup. It does
**not** prove that the whole firmware has none:

- `libduml_util.so`, `libduml_frwk.so`, `libduml_hal.so`, and
  `libduml_osal.so` are linked but not present in the collected file set.
- The binaries contain logic referring to a separate `dji_net`/`dji_network`
  process, but its V1/Vista binary and socket table were not collected.
- Installing a default route allows sockets created by any process or linked
  library to use `dmi_data_ip` without naming the interface.

## UDP firewall evidence

Both target ELFs contain the same role-switch behavior in
`hdvt_amt_reverse_cp`:

| Binary/function | Add-drop calls | Clear call |
|---|---|---|
| GND `[0x29a60, 0x29b5c)` | `system` `0x29afc`: drop outbound UDP to `192.168.41.2`; `system` `0x29b22`: then drop outbound UDP to `192.168.41.3` | alternate branch at `0x29b22`: `iptables -F OUTPUT` |
| UAV `[0x183a4, 0x184a0)` | `system` `0x18440`: drop outbound UDP to `192.168.41.2`; `system` `0x18466`: then drop outbound UDP to `192.168.41.3` | alternate branch at `0x18466`: `iptables -F OUTPUT` |

**Static proof:** the reverse-CP path can suppress all outbound UDP to `.2` and
`.3`; the rules do not restrict a port.

**Inference only:** the rule is consistent with designers expecting UDP traffic
to those addresses that must be quiesced during a role reversal. It does not
prove that UDP was active, identify its process or ports, or classify its
contents as DUML, telemetry, or video.

## Application-protocol assessment

### DUML/DUSS

**Static proof:** both services open `/dev/dmi_msg_local_cmd`; their AMT path
also references `/dev/dmi_msg_amt_cmd`. Their dispatch, response, and forwarding
code calls `duss_event_*` around those character-device paths. The Pigeon driver
registers `dmi_msg_local_cmd` separately from the type-1 `dmi_data_ip` network
interface.

**Verdict:** DUML/DUSS is proven in the HDVT services, but its proven transport
here is a DMI message character device, not an IP socket. A future IP flow must
not be labeled DUML from addresses, ports, packet length, or timing alone.
Header-only evidence can support only `control/telemetry candidate`.

### Control and telemetry

The binaries contain extensive command, status, OSD, GPS, link-state,
heartbeat, and SDR-control handlers. Their direct transports are DMI message
nodes and local Unix sockets. Control/telemetry is therefore a plausible role
for low-rate `dmi_data_ip` traffic, but the collected set provides no IP tuple
that maps such traffic to a handler.

### Video

Neither `dji_hdvt_gnd` nor `dji_hdvt_uav` references
`/dev/dmi_data_video` or `/dev/dmi_liveview_store`. The GND binary's
`/dev/dmi_video_playback` and `/dev/dmi_media_control` paths are character-device
media paths, not IP sockets. Separate static work in
`research/dmi_video_paths_static.md` shows that the collected Pigeon video-store
paths are character-device/ioctl/mmap paths.

**Verdict:** no static evidence maps video into `dmi_data_ip`. Sustained,
large, one-way IP traffic can be labeled a `bulk/video candidate`, never
`video`, without independent timing or producer evidence.

## Header-only classifier for the next summary

The classifier below uses only link/IP/transport headers and aggregate timing.
It does not require application bytes, TCP payload, a DUML sync byte, codec NAL
markers, or decryption.

### Inputs

`tools/pcap_flow_summary.py --json` already exposes the required metadata for a
classic PCAP while seeking over application data:

- `network`, `transport`, `source`, and `destination`;
- directed packet count and captured/wire byte count;
- first and last timestamp.

For each directed flow, derive:

```text
duration  = last_timestamp - first_timestamp
pps       = packets / duration             (if duration > 0)
wire_Bps  = wire_bytes / duration           (if duration > 0)
avg_wire  = wire_bytes / packets
direction_ratio = larger_direction_wire_bytes / max(1, reverse_direction_wire_bytes)
```

Pair reverse directions by protocol and the same two endpoint/port pairs. Do
not inspect payload to do this.

### Step 1: endpoint and direction sanity

On a normal V1-side capture:

- `192.168.41.1 -> 192.168.41.2` is UAV/Vista to GND/Goggles;
- `192.168.41.2 -> 192.168.41.1` is GND/Goggles to UAV/Vista;
- `.3` is an alternate ground address supported by `dji_hdvt_gnd`, but not the
  normal address in the archived V1 snapshot;
- `127.0.0.1:8897-8899` is the proven SDR logging path and cannot legitimately
  traverse `dmi_data_ip`.

Label packets outside the observed `.1 <-> .2` pair `endpoint-anomaly` unless
the capture host was intentionally using `.3`. Do not reinterpret an anomaly
as a protocol clue.

### Step 2: deterministic header classes

| Header observation | Header-only label | What it establishes | What it does not establish |
|---|---|---|---|
| ICMP/ICMPv6 | `network-maintenance` | Network-layer control or error traffic | DUML, telemetry, or video |
| TCP or UDP, tuple not listed above | `unknown-ip-flow` | A transport flow exists | Owner or application protocol |
| UDP to `.2` or `.3` | `udp-role-switch-relevant` plus a shape label below | It matches the destination class covered by the static firewall rules | That the reverse-CP handler created or owns it |
| Any loopback address on this interface | `endpoint-anomaly` | Capture/routing metadata needs review | A valid Pigeon peer flow |
| No packets while linked | `interface-idle-under-test-condition` | The AP-visible bridge was idle in that interval | That Pigeon never uses IP or that video was absent elsewhere |

There is no `known-HDVT-IP-port` class because the static analysis found no
peer port.

### Step 3: shape labels, explicitly heuristic

Apply one of these after the deterministic class. Thresholds are triage aids,
not protocol signatures.

| Shape | Suggested header-only test | Label | Interpretation limit |
|---|---|---|---|
| Isolated small exchange | a few packets, low total bytes, short burst or sparse periodic recurrence | `setup-or-keepalive-candidate` | Could also be an error, retry, or acknowledgment |
| Small recurring flow | mostly small packets (starting guide: `avg_wire <= 256` bytes), low/moderate pps, often bidirectional | `control-telemetry-candidate` | Does not prove DUML or a specific message family |
| Sustained bulk flow | persists through the stable-link interval, large packets (starting guide: `avg_wire >= 800` bytes), high byte rate | `bulk-data-candidate` | Could be file/log/data transfer rather than video |
| Sustained directional bulk | bulk shape plus direction ratio at least about `10:1` | `bulk-video-candidate` | Correlation with active video strengthens the inference but still does not identify a codec or source |
| TCP with only a brief exchange | short-lived, low byte count in both directions | `session-control-candidate` | The current summary does not expose flags, so do not claim SYN/FIN behavior from it |

If packet sizes or rates fall between the starting guides, use `unknown-ip-flow`
rather than forcing a class.

### Step 4: protocol verdict rules

Use these exact verdict rules in the next notes:

- **DUML:** `not established by headers`. No port in this report is a DUML
  signature, and the proven HDVT DUSS path is `/dev/dmi_msg_*`.
- **Control/telemetry:** `candidate` when the flow is small/periodic or
  bidirectional. State the observed tuple, average size, pps, and direction.
- **Video:** `candidate` only for sustained directional bulk correlated with a
  stable-video interval. State that no static `dmi_data_ip` video producer was
  found.
- **Unknown:** preferred when the flow is short, sparse, or lacks a reverse
  direction. Unknown is a result, not a failure.

### Worked header-only examples

| Summary observation | Correct conclusion |
|---|---|
| One 48-byte `.2 -> .1` packet | `setup-or-keepalive-candidate`; too little evidence for DUML, telemetry, or video |
| Periodic 80-byte UDP packets in both directions on one tuple | `udp-role-switch-relevant; control-telemetry-candidate`; owner and payload unknown |
| Long `.1 -> .2` UDP flow, average 1,200 bytes, reverse traffic under one tenth of forward bytes, present during stable video | `bulk-video-candidate`; video remains inference because no static IP producer is mapped |
| Short TCP exchange on an unrecognized port | `unknown-ip-flow; session-control-candidate`; do not map the port to HDVT |
| No flow at all | `interface-idle-under-test-condition` |

## Static reproduction

These commands inspect files only; they do not execute either target:

```sh
shasum -a 256 \
  dumps/goggles_v1-20261209-185450/files/system/bin/dji_hdvt_gnd \
  work/vista-live/system/bin/dji_hdvt_uav

arm-none-eabi-objdump -T TARGET | \
  grep -E '\\b(socket|bind|connect|sendto|recvfrom|listen|accept)\\b'

arm-none-eabi-objdump -d -M force-thumb TARGET | \
  grep -B8 -A12 -E '<(socket|bind|connect|sendto)@plt>'

strings -a -t x TARGET | \
  grep -E 'dmi_data_ip|192\\.168\\.41|127\\.0\\.0\\.1|sdrs_hdvt_socket|hdvt_wifi_socket|sdrs_log_socket'
```

The archived ELFs have `.gnu_debuglink` records whose CRCs do not match an
available separate debug file. The call sites and initialized strings above do
not depend on that debug file.
