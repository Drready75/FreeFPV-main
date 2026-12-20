# Live session 2026-12-10: V1 IP observation and partial G3 IQ matrix

## Scope

This session used the user's owned, already-bound Vista, Goggles V1, and
Goggles 3. Every state-changing step had explicit approval. No pairing,
transmitter configuration, key access, DUSS debug command, persistent firmware
write, or transmit command was used.

## V1 `dmi_data_ip` result

Run:

```text
dumps/reconnect/reconnect-20261210T163827Z/
```

The Vista started normally and reached stable stock video:

```text
sync 1
DlMCS 22
DlFreq 2584
DlBw 5
DlTpt approximately 38 Mb/s
```

The bounded 120-second `dmi_data_ip` summary captured one packet with zero
kernel drops. It was an IPv6 router solicitation from the goggles' link-local
address to `ff02::2`. No `.1 <-> .2` application flow, sustained bulk flow,
DUML-over-IP evidence, or video candidate appeared. The remote artifacts were
pulled, SHA-256 verified, and removed exactly. No PCAP was created.

Conclusion: under this normal reconnect, the AP-visible IP bridge was idle
apart from local IPv6 network maintenance while the independent Pigeon media
path carried stable video.

## G3 setup and safety state

Temporary G3 root ADB was enabled with the approved Tinkerglass DUML command.
The device matched `e3t_zv902`, firmware `01.00.1600`, build
`10.00.67.17`, and the known `za530_pro` modem image hashes.

The approved on-device `s2_rf_switch.sh setup` passed every guard and loaded the
existing receive-only hook into volatile Sparrow2 RAM. It reported:

```text
ANALOG_HOOKED
PONG
```

The approved IQ run invoked `s2_usb3_ctl restore` after each stop. Both restore
records say:

```text
RESTORE_DIGITAL status=0x00000000 scan_bw=0x00040a00
```

The hook remains in volatile RAM and responds to ping; the stock digital scan
slots are restored. A G3 power cycle would remove the hook, but no power cycle
was part of this run.

## Partial IQ matrix

Run:

```text
captures/g3-iq-20261210T164912Z/
```

Five fresh snapshots were accepted before the required stop:

| Seq | Role | NF | Mask | Result |
|---:|---|---:|---:|---|
| 1 | pre lower control | `0x0a04` | `0x04` | accepted |
| 2 | pre upper control | `0x0a2c` | `0x04` | accepted |
| 3 | pre off-signal | `0x0a35` | `0x04` | stale attempt then accepted recovery |
| 4 | center | `0x0a18` | `0x04` | accepted |
| 5 | simultaneous ANT2/ANT3 center | `0x0a18` | `0x0c` | accepted |

Sequence 6, lower view `0x0a14`, returned `IQ_CAPTURE st=0` and the exact
SHA-256 of sequence 5. The first host runner incorrectly included the retained
mask-`0x0c` second lane as an independent failure. After correcting that host
classification, the one approved away/back stale recovery still returned
`st=0` and the same payload. The run then stopped as required. No further tune
or capture was attempted. The remote run directory is absent.

The partial run is intentionally invalid against the complete 38-snapshot
validator. Accepted and rejected payloads remain separated and the manifest
preserves all attempts.

## Offline signal result from accepted center captures

The two center lane-0 captures independently recover the same 20 MHz working
numerology and the same reference class:

```text
single center: phase 0, timing offset 4018, fractional CFO 5918.5 Hz,
               u=9 v=1 q=351 conjugate, compactness 0.2371
paired center: phase 0, timing offset 3950, fractional CFO 5807.9 Hz,
               u=9 v=1 q=351 conjugate, compactness 0.2355
paired lane 1: phase 0, timing offset 3949, fractional CFO 5955.1 Hz,
               u=9 v=1 q=351 conjugate, compactness 0.2082
```

For `M=1092`, the direct/conjugate labels are equivalent descriptions of the
same generated family. This is a correlation basis, not proof of transmitted
standard Zadoff-Chu.

Training on the existing `rosetta1` captures and freezing its selected
frequency-domain hypothesis gave:

```text
training selection: M=1092, offset=+12, u=20 v=1 direct
new held-out median: 0.2346
new held-out per-capture: 0.2339, 0.2353
held-out null p95: 0.1004
empirical p: 0.0078
independent new-data refit: M=1068, offset=0, u=9 v=1 conjugate,
                            median 0.2367
```

This strengthens the repeatable reference-family result while again showing
that exact allocation width and offset are unstable. The supported conclusion
remains a broad region around 1068--1092 subcarriers, not one frozen width.

The simultaneous lanes had nearly identical timing offsets and CFO estimates,
but their raw time-domain absolute correlation was only 0.463 after one complex
scalar, consistent with distinct antenna channels rather than duplicated data.
No antenna combining is attempted yet.

## Current device state

At the final verification:

- V1: normal state, `sync 1`, MCS 22, frequency 2584, bandwidth 5, stable video.
- G3: `ANALOG_HOOKED`, responsive; digital scan slots restored.
- Remote IQ run directory: absent.
- No more live commands are authorized by the completed IQ run.

## Next work

1. Diagnose the tune/capture stale-state transition offline before proposing a
   new capture scope. Do not repeat the failed recovery under the completed
   approval.
2. Use the five accepted snapshots as an independent held-out set and retain
   controls separately.
3. Consider the separately scoped boot-armed Vista command-104 H.264 experiment
   only after its startup ordering and cleanup procedure are finalized.
4. A single statically identified, read-only V1 top-info selector read could
   distinguish the 39,232-bit and 34,776-bit TBS maps, but it requires separate
   approval and is not performed here.
