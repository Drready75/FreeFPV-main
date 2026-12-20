# G3 fw1600 Sparrow2 plaintext L1C/DSP extraction result

## Result

The bounded stock-LK extraction completed successfully on the owned G3
`e3t_zv902`, fw1600 build `10.00.67.17`.

The public stock bootloader:

1. entered BootROM and LK through the pinned public `die_probe` flow;
2. verified and staged only stock `modem-pub_key`, L1C, and DSP images;
3. reported secure-image verification success for L1C and DSP;
4. exposed the declared plaintext RAM regions through its UART console.

No AP image, AP no-jump patch, CP, SCP, calibration, NVRAM, arbitrary region,
TX path, persistent partition, or key material was accessed.

Local ignored run:

```text
work/g3-sparrow2-plaintext-20261210T200248Z/
```

## Verified plaintext artifacts

| Image/chunk | RAM address | Bytes | SHA-256 |
|---|---:|---:|---|
| L1C `BLLK` | `0x71000000` | 313,984 | `2d3026e0a155d77c2f21f885cb73b010c5bd620f3280d38bcae26a58d9d2edc7` |
| L1C `L1C2` | `0x73018000` | 330,104 | `d2430b1f330adc756efaad908660cfe3eda8893c98df3698fa37a5425a82d33e` |
| DSP `BLLK` | `0x73200000` | 255,040 | `7d2e69901d2ea85a7e6bfcfff617315cd75fb29d950b46d2159a30ed77adef61` |

The ordered plaintext chunks match the signed image headers:

```text
L1C additive plaintext checksum: 0x4e891ef0
DSP additive plaintext checksum: 0x5d266451
```

These checks verify the complete unpadded plaintext chunk bytes. Raw firmware
remains ignored and must not be committed or redistributed.

## Restoration

After extraction:

```text
dji.sdrs_agent_service=1
internal Sparrow2 USB=2ca3:1020
USB speed=5000
remote extraction helper path=absent
```

The wrapper and public dumper both requested stock restoration. No research
hook remains loaded from this operation.

## L1C architecture and task map

L1C BLLK is ARM Thumb/M-profile. Its vector table starts with:

```text
initial SP: 0x2008fa48
reset:      0x00000689
```

The current task descriptor table yields these direct-RF anchors:

| Task/interrupt | ID | Entry |
|---|---:|---:|
| `cch0_int` | `0x25` | `0x00006e31` |
| `cch1_int` | `0x26` | `0x00006e69` |
| `sch0_int` | `0x28` | `0x00016cf1` |
| `rxdfe_int` | `0x33` | `0x00036b89` |
| `l1c_urgent` | `0x09` | `0x00043dd9` |
| `l1c_period` | `0x0a` | `0x00043a35` |
| `l1c_para_calc` | `0x0b` | `0x000439e5` |
| `l1c_measure` | `0x0c` | `0x0004382d` |
| `l1c_background` | `0x0d` | `0x7304311b` in L1C2 |
| `cp_2_l1c` | `0x22` | `0x00043605` |
| `dsp_2_l1c` | `0x23` | `0x00043719` |

The `dsp_2_l1c` entry initializes two queues and loops over length-prefixed
records from the DSP. The adjacent `l1c_measure` path gathers fields from
per-link structures and emits trace event `0x103a`; it is telemetry, not an IPC
routing ID or data-plane record. See `research/g3_plaintext_phy_trace.md` for
the recovered queue ABI and message contracts.

Other L1C plaintext anchors include:

```text
Error: unknown modulation type in CalModuBits
Error: unknown bw type in CalFftSize
error CCH CRC type!
Error: Need config mcs table for current frame structure
[DUMP] ... rx mode ... rx err status
[DumpCfg] ...
rxdfe_int
dsp_2_l1c
```

## DSP container and PHY anchors

DSP BLLK begins with a DJI CEVA-style record header rather than a flat opaque
image. `tools/ceva_record_container.py` parses 66 records including the final
terminator. Reassembled record-type 1 contains 179,872 code-like bytes.

The public X1622 table remains only a compatibility aid, but its family census
is now applicable to the actual running G3 DSP container:

```text
provisional candidates:       62,646
exact 16-bit labels:          28,235
masked 32-bit family hints:   27,290
unresolved f4xx-fbxx controls: 6,263
unresolved 3dxx controls:        858
public undef labels:           9,295
```

Critical DSP diagnostics map to record-type 2 logical data addresses:

| Diagnostic | Type-2 logical address |
|---|---:|
| `wrong ifft size` | `0x405c` |
| `pdsch sync type error` | `0x425c` |
| `u16_index4pi IN RS_Gen ERROR` | `0x49c8` |
| `ERROR u8_bandwidth in AlgoPuxchRsCheck` | `0x49e8` |
| `ERROR u8_bw_ind in AlgoSyncRsCheck` | `0x4a10` |
| `ERROR u8_bandwidth in AlgoSrsRsCheck` | `0x4a34` |
| `MSG_L1_DSP_WIFI_DATA_CALC_REQ` diagnostic | `0x4b6c` |

Additional plaintext strings cover PDSCH/RACH/beacon synchronization, FFT/IFFT,
BCH/RS detection, bandwidth checks, and reference generation. These establish
that the extracted DSP is the relevant receive-PHY implementation.

A raw preview at file offsets inside the string/data region produces meaningless
instruction labels. All future DSP analysis must use typed logical record
segments and must not decode type-2 strings as code.

## Direct-RF impact

The G3 executable-content blocker is removed. The remaining problem is no
longer “obtain the firmware”; it is recovering the exact protocol and buffer
contracts from L1C ARM code plus the still-partial CEVA decoder.

This materially improves the path to Vista video, but no payload bit, valid CRC,
transport block, or video NAL has been decoded from RF yet.

## Next offline steps

1. Reconstruct the L1C task descriptor and message-registration tables in a
   deterministic verifier.
2. Trace `dsp_2_l1c`, `l1c_measure`, CCH/SCH, and RXDFE handlers to recover
   message IDs, field offsets, buffer pointers, bandwidth, reference type, FFT
   size, allocation width, and MCS/TBS selectors.
3. Map L1C calls that submit work to DSP and identify the request corresponding
   to `AlgoPuxchRsCheck`/`AlgoSyncRsCheck` and `RS_Gen`.
4. Restrict CEVA analysis to reassembled type-1 logical segments; use type-2
   anchors only after an operand/address-construction rule is validated.
5. Search for bounded post-FFT, channel-estimate, demapper, LLR, decoded-TB, or
   CRC-result products that can be exported receive-only below 25.5 MB/s.
6. Use recovered fields to constrain the unclipped four-chain RF capture and
   wider DFT-spread/QAM tests.
