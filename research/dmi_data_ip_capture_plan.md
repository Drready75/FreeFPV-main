# Passive Pigeon IP-interface capture plan

## Status

**Prepared offline only.** No command in this document has been run on a
Vista, Goggles V1, or Goggles 3. The plan intentionally excludes pairing,
modem-reset, radio-tuning, firmware, NVRAM, and persistent radio changes.

The first capture is designed to answer a narrow question: does the Pigeon
AP↔CP IP bridge carry ordinary IP traffic during a normal Vista-to-Goggles-V1
link-up, and if so, what are its header-level protocols, endpoints, rates, and
directions? It is **not** a session-key extraction procedure and cannot prove
that the bridge carries video.

## Ground truth from the archived V1 dump

`dumps/goggles_v1-20261209-185450/files/system/bin/modem_info.sh` establishes
that the Pigeon AP exposes an interface named `dmi_data_ip`:

- GND/GLASS local address: `192.168.41.2`; remote address: `192.168.41.1`.
- UAV local address: `192.168.41.1`; remote address: `192.168.41.2`.
- The script reads the driver's bridge state from
  `/sys/devices/platform/pigeon-modem/net/dmi_data_ip/bridge_net_info`.

The archived V1 `net.txt` records `dmi_data_ip` as `POINTOPOINT`, `NOARP`,
`UP`, and `LOWER_UP`, with MTU 1500. It had sent one 48-byte packet at the
moment of that snapshot. That confirms a live network interface, but does not
identify its payload or establish sustained traffic.

The archived Goggles 3 network inventory contains only `lo` and `rndis0`.
Therefore the passive capture target is a linked **Vista or Goggles V1**, not
the Goggles 3.

Static strings in the V1 `dji_hdvt_gnd` binary show that it configures
`dmi_data_ip`, assigns `.2` or `.3`, and installs a default route on the
interface. The same binary contains the diagnostic string `Invalid command,
session key is not handled by AP`. This makes cleartext session material on the
AP-facing IP interface less likely, not impossible. The capture plan therefore
avoids raw-payload collection by default.

## Do not use `sdrs_log_cmd hdvt` for logging

The command name is misleading. The stock script and the binary's usage string
show:

```text
sdrs_log_cmd {log, hdvt, modem} cmd_id [cmdid_2]
```

The only stock `hdvt` call sites in `modem_info.sh` are state-changing:

| Command | Stock call-site role | Capture-plan decision |
|---|---|---|
| `hdvt 18`, `18 0`, `18 1`, `18 2` | automatic pairing / master / slave / sub-role selection | Do not call |
| `hdvt 19` | modem reverse-mode reset | Do not call |
| `hdvt 22` | normal-mode modem reboot | Do not call |

Do not run `modem_info.sh auto`, `pair`, `reverse`, or `reboot` as part of this
experiment. A capture must observe the normal physical power-on/link-up flow,
not induce it through an undocumented control command.

## Phase A: header-only observation

Run this only when the user has both owned Pigeon devices connected and has
explicitly approved a live capture. Start it on the **Goggles V1** while the
Vista is powered off or before its normal link-up sequence. The user then
powers the Vista and lets the stock link establish normally.

Read-only preflight on the V1:

```sh
/system/bin/modem_info.sh cps
/system/bin/modem_info.sh dmi_data_ip
ip -s link show dev dmi_data_ip
```

The capture below writes only tcpdump's ordinary one-line packet summaries, not
raw packet bytes. `-q`, `-n`, and the absence of `-A`, `-X`, or `-w` are
intentional. The snap length is bounded and the packet count makes the run
self-terminating.

```sh
mkdir -p /data/local/tmp/pigeon-ip
/system/bin/tcpdump -i dmi_data_ip -n -q -tttt -s 64 -c 1500 'ip or ip6' \
  > /data/local/tmp/pigeon-ip/link-up-headers.txt 2>&1
```

During the capture, perform only normal physical actions:

1. Power on the Vista or let the already-powered Vista complete its normal
   stock reconnect.
2. Wait through `sync 1` and at least 30 seconds of stable video.
3. Allow tcpdump to reach its packet limit or stop it with an interactive
   interrupt.

Pull the header transcript into the ignored `dumps/` tree for local review.
Never add it to Git, a public issue, or a chat message. The transcript may show
addresses, ports, packet sizes, and timing. It must not be expanded into a
payload dump.

## What Phase A can establish

| Observation | Supported conclusion | Unsupported conclusion |
|---|---|---|
| No packets during a linked session | This AP-visible IP bridge may be idle or irrelevant to the link under that condition. | Video never uses IP anywhere in Pigeon. |
| Small TCP/UDP flows during link-up | There is an AP-visible control/data flow worth classifying by header and timing. | The flow contains pairing credentials, plaintext video, or RF symbols. |
| Sustained high packet rate during video | The bridge has a traffic class correlated with the active link. | That traffic is the RF video payload. |
| Packets around link-up only | The interface may participate in control-plane setup. | A particular session-key message is visible or plaintext. |

## Raw PCAP is deliberately deferred

A `tcpdump -w` file can retain application bytes, including material that must
not be copied, logged, committed, or displayed. It is not part of Phase A.

If header-only evidence establishes a narrow reason to inspect a particular
flow, obtain separate explicit approval before any raw capture. Define a
minimal BPF filter, record limit, local storage location, retention decision,
and review procedure first. Do not use a raw capture to search for session
keys.

`.gitignore` now ignores `*.pcap` and `*.pcapng` in addition to the existing
ignored `dumps/` and `secrets/` trees.

## Offline metadata tool

`tools/pcap_flow_summary.py` is a local, standard-library-only parser for a
classic PCAP that has already been approved for review. It parses only link,
IPv4/IPv6, and TCP/UDP headers. It seeks over all remaining bytes in each
packet record and never renders packet payloads.

Example after an explicitly approved capture:

```sh
python3 tools/pcap_flow_summary.py dumps/pcap/approved-link.pcap
```

It supports Ethernet, raw-IP, Linux cooked v1/v2, and loopback classic-PCAP
link layers. It rejects PCAPNG rather than guessing at its block structure.

## Public-source assessment

The newly downloaded public repositories have limited but useful roles:

- `external/dji-firmware-tools` documents IM*H parsing and contains a
  Wireshark DUML dissector for already-captured traffic. It becomes relevant
  only if Phase A shows a likely DUML-carrying flow and a later raw capture is
  explicitly approved. Do **not** use its active serial/USB command tools.
- `external/dji_rev` supplies older IM*H container notes. It does not document
  Pigeon PHY, `dmi_data_ip`, or the Vista/Goggles protocol.
- `external/dji_droneid` is useful as a generic example of OFDM timing and
  phase-error treatment at 30.72 MSPS. Its DroneID frame structure, ZC roots,
  coding, and RF protocol are not transferable to the sustained Pigeon downlink.

The NIST certificate describes a DJI core cryptographic engine on a different
platform and does not expose the Pigeon link protocol or any session-material
format. The DroneID papers and presentations are likewise not evidence for the
Vista receiver PHY.

## Next decision point

Once Phase A is complete, classify the header transcript before changing the
research direction. It may provide a cheap control-plane oracle. It does not
replace the CEVA/PHY work or make direct Vista-to-Goggles-3 video operational.
