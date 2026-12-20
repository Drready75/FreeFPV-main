# G3 unclipped IQ gain-ladder runbook

## Purpose

Produce the first unclipped Vista center captures across all four G3 receive
chains and one selected simultaneous pair for direct-RF waveform, constellation,
and LLR work. This is a receive-only, volatile G3 experiment. It does not alter
the Vista, pairing, transmitter power, firmware partitions, or persistent G3
radio configuration.

Do not run this while the V1 link is in the last observed degraded
`2653/Bw4` state.

## Preconditions

- Vista and V1 are normally linked with antennas attached.
- Fresh V1 telemetry remains:
  - `sync 1`
  - `DlFreq 2584`
  - `DlBw 5`
  - stable MCS and throughput
  - stable low `dschErr`
- G3 identity is `e3t_zv902`, firmware `01.00.1600`.
- The reviewed fail-closed hook is loaded only in volatile Sparrow2 RAM and
  responds to `ping`.
- The original on-device hook file has already been restored and hash-checked.
- G3 hook status is `ANALOG_HOOKED` before captures.
- Create a new local ignored run directory. Never reuse an old capture path.

Pinned local patched-hook artifact:

```text
ref/AnalG3N/sdr/s2_ap_hook_g3.bin
size:   16,188 bytes
sha256: 6b160b65e8a97f409cec738ceabd83c734ccea0a8816049c00751182f9d6f64d
```

## Why gain must change

The previous center/pair files have 24--41 exact rail components per FFT and
85x--104x endpoint pile-ups. A constellation rerun at the same receive level is
not useful.

The current reviewed hook and host tool expose receive-only
`CMD_SET_RX_GAIN`. The hook changes volatile RFIC state and L1C's volatile gain
refresh tables. `gain restore` restores the saved stock table, and
`RESTORE_DIGITAL` also calls gain restore.

Source comments disagree about which numeric index should be described as
“stock.” Do not rely on that comment. Use explicit `gain restore` as stock and
validate the returned register values.

Current source table around stock:

| Operation/index | Expected RFIC `r25` |
|---|---:|
| `gain restore` | `0x16` |
| `gain 11` | `0x14` |
| `gain 10` | `0x13` |
| `gain 9` | `0x12` |
| `gain 8` | `0x11` |

Do not use raw-register gain mode.

## Fixed RF parameters

```text
center NF:       0x0a18
bandwidth:       5 / 30.72 MSPS
capture config:  0x00103100
capture length:  0x140000 bytes
single masks:    0x01, 0x02, 0x04, 0x08
allowed pairs:   0x03, 0x05, 0x09, 0x06, 0x0a, 0x0c
```

The public G3 route table identifies the singles as RX0, RX1, ANT2, and ANT3.
The six pair masks cover every two-chain combination. Use only four single
captures plus one selected pair at the accepted gain; do not enumerate other
masks or invoke software COMBINE/DIV modes. Validate actual lane packing from
the bytes because arbitrary-mask packing has not been established in this
project.

No other NF, bandwidth, config, mask, direct register command, or transmit path
belongs in this run.

## Bounded ladder

Use transport IDs verified immediately before the run. In the examples below,
replace `G3` and `V1`; do not select by the shared placeholder ADB serial.

1. Verify identity, hook status, ping, and fresh V1 telemetry.
2. Issue explicit stock gain restore and require:

   ```text
   SET_RX_GAIN status=0x00000000
   r21=0x0000007c
   r25=0x00000016
   ```

   The current host output calls the packed dual-RFIC `r25` readback `rb21`;
   that label is stale. Both readback bytes must equal the requested `r25`.
3. Tune only `0x0a18`, set bandwidth 5, and capture the four single masks
   `0x01`, `0x02`, `0x04`, and `0x08` once at restored gain. Bracket every
   attempt with fresh V1 telemetry.
4. Pull, hash, and delete only each exact remote temporary file. Audit both
   stored lanes because single-mask packing must be measured rather than
   assumed:

   ```sh
   PYTHONPATH=.:lab .venv/bin/python -m v1lab.capture_quality FILE.iq --lanes 0,1
   ```

5. Identify the strongest single chain from signal power/reference coherence,
   not raw RMS alone. If that chain reports `CLIPPED`, set gain index 11,
   verify `r25=0x14` and both RFIC readbacks, then repeat that one chain.
   Continue through indices 10, 9, and 8 only as needed.
6. Stop descending at the first gain where:
   - no endpoint pile-up is detected;
   - preferably no exact ±2047 codes occur;
   - the signal still has clear CP timing and broad occupied-band contrast;
   - V1 telemetry stayed clean before and after the capture.
7. At the accepted gain, recapture all four singles exactly once so the final
   comparison uses one gain. Reject any chain that clips or lacks the repeated
   reference family.
8. Select one pair from the six allowlisted masks using the two strongest clean
   single chains. Capture it once and audit both lanes. If either lane clips,
   descend one additional reviewed gain index and repeat all four singles plus
   the selected pair; do not mix gains in the final analysis set.
9. Capture one off-signal noise control only if it uses an already reviewed
   receive-only tune and the exact same gain/BW/config. Return immediately to
   center afterward.
10. Restore gain, restore digital scanning, remove exact remote temporary
    files, and verify G3 `STOCK_DIGITAL` before ending the session.

## Mandatory stop conditions

Stop and restore immediately if:

- either product identity or transport changes;
- the V1 link is not `2584/Bw5/sync1`;
- `dschErr` rises during a bracket;
- gain status/readback differs from the expected value;
- a capture returns zero status, a short length, or a duplicate hash;
- lane packing is inconsistent with the requested one- or two-bit mask;
- any mask outside the four singles and six pair allowlist appears necessary;
- an unlisted command or gain index appears necessary;
- exact remote cleanup or either restore operation fails.

## Required final artifacts

Keep locally under ignored `captures/` or `work/` only:

- append-only manifest with gain index and RFIC readback;
- pre/post V1 telemetry for every attempt;
- G3 tune/capture status;
- SHA-256 and byte length;
- raw quality report for each lane;
- accepted center, pair, and optional noise files;
- final gain-restore and `STOCK_DIGITAL` evidence.

Do not commit IQ, device logs containing identifiers, or generated binary
artifacts. Commit only source, tests, aggregate measurements, and conclusions.
