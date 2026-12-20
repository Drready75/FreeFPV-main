# G3 IQ snapshot research runbook

**Status:** draft for explicit approval. **Do not execute from this document without a new approval for the exact run below.**

## Purpose and limits

Collect bounded, receive-only Sparrow2 IQ snapshots on the owned Goggles 3 while the Vista remains normally linked to the already-paired Goggles V1. The run is designed to improve estimates of:

- occupied allocation width and offset;
- normal-CP phase, fractional CFO, and short-window SRO;
- repeated reference classes;
- simultaneous ANT2/ANT3 consistency.

This is a snapshot experiment, not a continuous recording. Each accepted file is 1,310,720 bytes, 163,840 time samples, and about 5.333 ms at 30.72 MS/s. Never concatenate snapshots or imply continuity across them. The run may tighten SRO bounds, but short snapshots cannot replace the previously requested contiguous 100 ms recording.

This run does **not** deploy or update anything, change the Vista or V1 transmitter, pair a device, access keys, transmit from G3, use `bw=3`, issue `w32` or another direct runtime L1C access, change gain, or claim a decoder. If the volatile Sparrow2 hook and capture tool are not already present and responding, stop.

## Evidence lock

Use only this parameter set:

| Item | Allowed value | Local basis |
|---|---|---|
| G3 | `e3t_zv902`, firmware `01.00.1600`, build `38460` | `research/findings.md`; actual local unit history |
| Sparrow2 operations | `ping`, `bw`, `tune`, `iq`, `restore` only | `ref/AnalG3N/sdr/s2_usb3_ctl.c` |
| Bandwidth | `bw=5`, 20 MHz, 30.72 MS/s | actual `captures/vista_mcs22/` and `captures/rosetta1/` metadata |
| Capture config | `cfg=0x00103100`, post-filter baseband | AnalG3N/OpenDJI RXDFE documentation and actual fw1600 capture script |
| Length | `0x140000` bytes requested and exactly 1,310,720 bytes accepted | `tools/capture.sh`; 22 actual fw1600 files |
| Primary antenna | `0x04` (ANT2) | actual fw1600 history; all 22 files have live lane 0 and zero lane 1 |
| Paired antennas | `0x0c` (ANT2+ANT3) | statically accepted and live hardware-proven on G3 in AnalG3N/OpenDJI; not present in the local fw1600 history, so it must be named in the approval |
| Link center | `nf=0x0a18`, 5770.5 MHz | V1 `DlFreq=2584`; both actual labeled sets |
| Restore | `s2_usb3_ctl restore` | documented `CMD_RESTORE_DIGITAL`; restores stock G3 scan slots |

The 22 existing `vista_mcs22` and `rosetta1` snapshots all have distinct SHA-256 hashes. Exact duplicate IQ hashes are therefore a stale-buffer failure, not expected repetition.

The frequency relation used by the proven local script is `MHz = nf + 3186.5`. Every planned tune remains inside stock Band 4:

| Role | `nf` | Center | Count | Mask |
|---|---:|---:|---:|---:|
| Lower adjacent control | `0x0a04` | 5750.5 MHz | 2, bracketing run | `0x04` |
| Lower offset view | `0x0a14` | 5766.5 MHz | 8 | `0x04` |
| Vista center, history bridge | `0x0a18` | 5770.5 MHz | 8 | `0x04` |
| Vista center, simultaneous pair | `0x0a18` | 5770.5 MHz | 8 | `0x0c` |
| Upper offset view | `0x0a1c` | 5774.5 MHz | 8 | `0x04` |
| Upper adjacent control | `0x0a2c` | 5790.5 MHz | 2, bracketing run | `0x04` |
| Off-signal/noise-floor control | `0x0a35` | 5799.5 MHz | 2, bracketing run | `0x04` |

The `0x0a35` capture is an off-signal control, not a transmitter-off noise measurement. A true same-tune noise capture would require changing the Vista state and is outside scope.

## Explicit approval checkpoint

Record approval for exactly this statement before any live command:

> I approve one receive-only, 38-snapshot G3 IQ run on my owned Goggles 3 while my Vista remains normally linked to my already-paired Goggles V1. I approve only `ping`, `bw 5`, the listed in-band `tune` values, `iq` with length `0x140000`, config `0x00103100`, masks `0x04` and `0x0c`, and `restore`. I approve narrow read-only V1 `DUSS57` telemetry before and after every attempt, temporary IQ files under `/data/local/tmp`, pulling them to a fresh local run directory, SHA-256 validation, and deletion of only those exact temporary files after verified pull. I do not approve deployment, pairing, transmitter changes, keys, TX, `bw=3`, direct runtime L1C access, gain changes, or any unlisted command.

Approval must explicitly include mask `0x0c`. Approval for an earlier capture or another runbook does not count.

A full volatile-hook removal with `s2_rf_switch.sh revert` resets Sparrow2 and is **not** part of the approval above. Obtain separate approval if full stock rollback is wanted after the scan-slot restore.

## Preconditions

1. Keep the Vista and V1 in their normal existing link. Do not change channel, power, pairing, encoder, or payload. Record the displayed channel/power, separation, orientation, and antenna placement as observations only.
2. Require normal V1 video and fresh telemetry with `sync 1`, `DlFreq 2584`, and `DlBw 5`. MCS may vary; record it. Require `dschErr` not to rise during the bracket.
3. Identify USB endpoints by current transport, not the shared placeholder serial. Require V1 identity `pigeon_wm150_gls` and G3 identity `zv902`/`e3t_zv902`, firmware `01.00.1600`, build `38460`.
4. Require the existing on-device status command to report `ANALOG_HOOKED` and the existing capture tool's `ping` to succeed. If not, stop. Do not run setup, bring-up, install, copy, or service commands.
5. Create a fresh host directory `captures/g3-iq-<UTC>/`. Never reuse or merge a run directory. Use a fresh remote filename for every attempt and refuse to overwrite an existing path.
6. Set `bw 5` once. Require `status=0`. Do not issue any other bandwidth value.

## Narrow V1 telemetry bracket

Before **and** after every IQ attempt, save:

- host UTC timestamp;
- the last narrow `DUSS57` lines selected with the already-proven read-only form:

```sh
logcat -d -v time -s DUSS57:I '*:S' |
  grep -E 'DlFreq|DlBw|DlMCS|DlTpt|dschNum|dschErr|sync|ssfn' |
  tail -n 20
```

Do not clear logcat. After the IQ attempt, poll this same narrow read until `ssfn` or a link counter advances relative to the pre-snapshot record, with a two-second deadline. The host UTC values bracket the IQ attempt; device wall-clock time is supporting metadata only.

Accept the bracket only when both sides show the expected link and the post record is fresh. If telemetry is absent, malformed, unchanged after two seconds, loses `sync 1`, changes `DlFreq`/`DlBw`, or shows increasing `dschErr`, reject the attempt and stop the run. Do not change the transmitter to recover.

## Exact capture primitive

For each matrix entry, use only these Sparrow2 command forms through the already-installed tool:

```text
s2_usb3_ctl tune <listed-nf>
s2_usb3_ctl iq <fresh-remote-file> 0x140000 0x00103100 <0x04-or-0x0c>
```

When tuning, require `status=0` and `cur_nf` equal to the requested value. Preserve the complete tune and IQ output in the snapshot status artifact. Allow at least the proven 0.5-second settle interval before capture.

An IQ attempt is accepted only if all checks pass:

1. The first status line contains `IQ_CAPTURE st=0x...` with a nonzero value.
2. Reported and pulled lengths are exactly 1,310,720 bytes.
3. The host SHA-256 differs from every earlier accepted or rejected IQ payload in this run.
4. Mask `0x04`: lane 0 is nonconstant and lane 1 is all zero, matching the actual fw1600 history.
5. Mask `0x0c`: both documented lanes are nonconstant. Keep both lanes from the same file together.
6. The V1 telemetry bracket passes.

Pull to `<name>.iq.part`, validate, then atomically rename an accepted file to `<name>.iq`. Delete only the exact remote temporary file after the pull and hash succeed. Move rejected local payloads under the run's `rejected/` directory and retain their status, telemetry, size, and hash records; never mix them with accepted data.

### Stale-buffer recovery

`st=0`, a zero/short payload, or an exact duplicate SHA-256 means stale capture. Perform at most one recovery attempt:

1. Preserve the failed attempt's status and hash.
2. Tune four NF codes higher, wait 0.5 seconds, tune back to the listed target, and wait 0.5 seconds. This is the recovery already used by `tools/capture.sh`.
3. Start a new V1 pre/post telemetry bracket and use a new remote filename.

If the replacement is also stale, short, duplicated, or has a bad telemetry bracket, stop the entire run. Do not loop, reset, change bandwidth, or try another mask.

## Capture order

Controls bracket receiver drift and environmental changes. Capture in this order:

1. Pre-controls: `0x0a04/0x04`, `0x0a2c/0x04`, `0x0a35/0x04`.
2. Eight rounds at the Vista allocation:
   - center `0x0a18/0x04`;
   - center `0x0a18/0x0c` without an intervening retune;
   - lower view `0x0a14/0x04` then upper view `0x0a1c/0x04` on odd rounds;
   - upper then lower on even rounds.
3. Post-controls in reverse order: `0x0a35/0x04`, `0x0a2c/0x04`, `0x0a04/0x04`.
4. If and only if this run successfully issued `bw` or `tune`, run `s2_usb3_ctl restore` after completion or an early capture failure, provided the tool still responds on the same verified G3 transport.

This yields 38 accepted snapshots. Rejected/retried attempts do not count toward the matrix and remain visible in the manifest.

## Artifact names and metadata

Use names that are self-describing and sortable:

```text
<seq>_<phase>_r<round>_nf<hex>_bw5_cfg00103100_ant<04|0c>_len140000.iq
```

Examples:

```text
004_center_r01_nfa18_bw5_cfg00103100_ant04_len140000.iq
005_pair_r01_nfa18_bw5_cfg00103100_ant0c_len140000.iq
006_lower_r01_nfa14_bw5_cfg00103100_ant04_len140000.iq
```

For every attempt, store matching `.status.txt`, `.v1-pre.txt`, and `.v1-post.txt` files plus one append-only `manifest.jsonl` record containing:

- run ID, sequence, attempt, round, role, accepted/rejected, and rejection reason;
- host UTC pre, IQ start/end, and post times;
- G3 and V1 identities and observed software versions;
- `nf`, derived center MHz, `bw=5`, sample rate 30.72 MS/s, `cfg`, mask, requested/reported/pulled lengths, and `continuous=false`;
- complete tune/IQ status, SHA-256, and file size;
- parsed pre/post `sync`, `DlFreq`, `DlBw`, `DlMCS`, `DlTpt`, `dschNum`, `dschErr`, `ssfn`, RSSI/RSRP/noise fields when present;
- physical setup observations and any visible video/link anomaly;
- mask `0x0c` lane mapping and a shared `simultaneous_pair_id` for its two lanes.

Also store `run.md` with the exact approval text, operator, host UTC range, local reference commit IDs, and deviations. No artifact may contain a key, credential, unrestricted log dump, or transmitter payload.

## Rollback and verification

The approved scan-slot rollback is:

```text
s2_usb3_ctl restore
```

Require `RESTORE_DIGITAL status=0x00000000` and the documented G3 stock scan readback `scan_bw=0x00040a00`. Then verify the capture tool still responds and record the existing hook status. This command restores stock scan slots; it does not remove the volatile hook.

If `restore` fails or the tool disappears, stop. Do not issue direct register writes, restart a service, redeploy, or improvise recovery. Leave the G3 untouched and obtain separate approval for the documented full volatile revert or a normal power cycle.

## Stop conditions

Stop immediately if:

- exact approval is absent or does not include mask `0x0c` and temporary-file cleanup;
- the hook/tool is absent, another process owns its USB interface, or setup/deployment would be needed;
- either device identity differs, or USB transport mapping becomes ambiguous;
- normal Vista/V1 video or fresh `sync 1`, `DlFreq 2584`, `DlBw 5` telemetry is lost;
- `dschErr` rises, telemetry fails freshness, or the operator observes link/video instability;
- `bw`, `tune`, `iq`, pull, size, hash, lane, or restore validation fails;
- one stale recovery fails;
- any unlisted command, mask, length, config, tune, gain, direct memory/register access, TX path, pairing action, transmitter change, key access, or `bw=3` appears necessary;
- the G3 disconnects, resets, becomes unusually hot, or shows unexpected UI/radio behavior.

## Offline analysis gate

Analyze accepted snapshots independently and keep controls blinded until the primary estimates are frozen.

1. Use the three receive centers (`0x0a14`, `0x0a18`, `0x0a1c`) to separate transmitter allocation edges from the G3 passband and estimate allocation width/offset on held-out rounds.
2. Resolve the seven normal-CP phases jointly with fractional CFO. Report the 15 kHz CFO ambiguity and per-snapshot confidence. Estimate only short-window SRO from timing/phase drift; do not bridge snapshot gaps.
3. Cluster reference rows after common phase and timing-slope removal. Report within/between-class coherence and class recurrence by V1 `ssfn` bracket; do not force one fixed or one-per-slot sequence model.
4. Compare simultaneous `0x0c` lanes for power, delay, CFO, and phase-slope consistency. Use the interleaved `0x04` captures to detect mode-dependent packing or gain changes. Do not combine antennas until lane consistency is established.
5. Use adjacent/off-signal controls to identify receiver DC, passband edges, and environmental interferers. Do not subtract a control as if it were a transmitter-off noise realization.

The output is a synchronization, allocation, reference-class, and antenna-consistency report. It is not a PHY decoder and does not establish payload recovery.
