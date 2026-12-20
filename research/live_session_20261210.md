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

## Follow-up: patched-hook isolation and firmware pull

The original G3 IQ hook returned the requested capture length even when its DMA
engine never started. That exposed the previous contents of its fixed shared-RAM
buffer as a full fresh capture. A minimal local AnalG3N source patch changes the
no-start return length to zero and limits partial output to whole 8-byte S2
frames. The original hook file was backed up, the patched hook was loaded into
volatile Sparrow2 RAM, then the original on-device file was restored before any
capture. The patched hook is preserved only as a local ignored build artifact
and reviewable source patch.

The approved four-step isolation matrix then completed without a stale result:

| Step | NF | Mask | Result |
|---|---:|---:|---|
| center single | `0x0a18` | `0x04` | fresh, 1,310,720 B |
| center pair | `0x0a18` | `0x0c` | fresh, 1,310,720 B |
| center single after pair | `0x0a18` | `0x04` | fresh, 1,310,720 B |
| lower single | `0x0a14` | `0x04` | fresh, 1,310,720 B |

All four payload hashes differ. The prior status-zero event is therefore not
reproduced by the pair-to-single antenna transition or `0x0a14` itself. It was
a transient dump-start failure. The patched hook makes a recurrence fail closed
rather than returning stale data.

The isolation captures are useful for engine reliability, but their V1 brackets
had higher and changing `dschErr` values. The paired capture did not reproduce
the prior strong reference class, so it is not promoted to PHY evidence.

A later raw-code audit also found that the earlier clean-link center and pair
captures used by the MRC screen were hard-clipped at the Sparrow2 ±2047 sample
rails. Center ANT2 averaged 28.62 rail-valued components per 2048-sample FFT;
the pair averaged 41.24 on ANT2 and 24.06 on ANT3. The endpoint counts are
85x--104x the neighboring-code average, which proves clipping rather than a
natural maximum. The negative constellation result is therefore capture-limited
and does not exclude the tested OFDM/DFT-spread or QAM families. A future RF
session must use a restored clean link and a temporary receive-gain ladder to
produce an unclipped pair before repeating QAM/LLR work. See
`research/rf_capture_quality.md`.

A clipping-matched follow-up still found real data-symbol phase structure. Five
predeclared centered inverse-DFT widths were scored on `rosetta1`; `M=1440` had
the largest training effect and was frozen. On twelve separate `vista_mcs22`
held-out captures, inverse-DFT envelope kurtosis was `1.671337` versus a
random-phase, re-clipped null p05 of `1.904006` (`p=0.003891`, 256 trials).
This is consistent with a wider DFT-spread data region around 1356--1440, but
it does not prove stock SC-FDMA, an exact width, QAM, or LLRs. See
`research/waveform_phase_structure.md`.

A read-only pull archived the active G3 `za530_pro` Sparrow2 profile. The
AP/CP/DSP/L1C executable images are IM*H v2 TBIE containers. Every public TBIE
variant in the local public tool failed decrypted-chunk checksum validation, so
this session did not obtain plaintext executable contents. A later public-source
review identified a stock-LK on-die verifier/decryptor plus UART RAM-dump path
that does not expose hardware keys. A later bounded run extracted checksum-valid
L1C/L1C2/DSP plaintext and restored stock Sparrow2; see
`research/g3_sparrow2_plaintext_result.md`. `ipc.bin` and `pwr.bin` remain
plaintext profile descriptors but do not identify a post-FFT/LLR export.

After the matrix, G3 was fully reverted to `STOCK_DIGITAL`. The V1 link remained
synchronized but later moved to `DlFreq 2653`, `DlBw 4`, with elevated errors.
No more RF captures were taken.

## Current device state

At the final verification:

- V1: normal state and `sync 1`, but not in the prior clean 2584/20 MHz mode.
- G3: `STOCK_DIGITAL`; no research hook is loaded in Sparrow2 RAM.
- The original on-device G3 hook file is restored and hash-verified.
- Remote isolation and firmware-pull temporary paths are absent or ignored under
  local `work/`.

## Next work

1. Continue offline public X164 decoder work while treating XC4500 as unresolved.
2. Collect an unclipped, gain-controlled dual-antenna dataset only after the
   V1 link returns to clean 2584/Bw5/low-error operation; rerun model/QAM work
   only after the raw rail-pileup gate passes.
3. Consider the separately scoped boot-armed Vista command-104 H.264 experiment
   only after its startup ordering and cleanup procedure are finalized.
4. Before another G3 RF session, restore the Vista/V1 link to its intended
   2584/20 MHz condition and require stable low-error telemetry.
