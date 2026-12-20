# Direct Vista receiver: offline transport and bench status

**Update:** The [frozen control and transport experiment](vista_control_transport_result.md) recovers CRC-verified packets from G3 RF captures. No camera frame passed validation. The table and trials below describe the earlier pilot-only screen, before the receiver could read a grant.

| Milestone | Evidence now | Peripherals for the next decisive test |
|---|---|---|
| 1. Recover one scheduled codeword | Pilot-derived phase and soft decisions on real data. The position and order of the transmitted bits remain open. | None for further archive analysis. A V1 reference and a continuous RF record can identify which bursts belong to the active link. |
| 2. Verify one RF transport block | Both proposed sizes pass synthetic turbo and CRC tests. The archive trials produced no valid transport block. | None for a new hypothesis with independent evidence for its parameters. |
| 3. Determine if Vista needs V1 | All documented positive captures had an active Vista–V1 link. | Yes: Vista and V1 for the link-maintenance comparison. Use G3 or an independent recorder to observe RF. |
| 4. Recover one video frame | A synthetic RF fixture recovers the exact H.264 bytes and two different pictures. No RF-derived Vista picture exists. | None once a complete Vista media payload exists. A reference scene helps establish provenance. |
| 5. Identify the native data path | G3 RLC classes 9–12 select service 11 and internal IPC queue 10, from Sparrow2 CP to Sparrow2 AP. | None for static analysis. A live G3 run must establish the actual product and host delivery. |
| 6. Display direct live video | Receiver and codec tests run on the host. Native throughput, decoder integration and display remain untested. | Yes: Vista and G3. V1 can maintain the reference link for the first demonstration. |
| 7. Demonstrate standalone operation | No run meets this criterion. | Yes: Vista and G3 alone, from cold power, with no relay. |

## Pilot and constellation

The earlier receiver fit a separate phase offset and slope to each data symbol. On gain-16 `rx0`, the difference between twice the data slope and the original comb slope was about `0.1065` turns. This agrees with `64/601`. A half-step change in the pilot index predicts that slope and a constant phase term. The candidate is:

```text
n = 0..599
P[n] = exp(-jπ × 128 × (n+0.5) × (n+1.5) / 601)
```

The new receiver uses cyclic prefixes for carrier offset. It selects one of three integer-bin offsets on pilot tones. It checks the choice on two disjoint groups of other pilot tones. It estimates the channel from the pilot and applies it to each data row. Only amplitude and order can depend on calibration data tones. The test fits no data phase.

Both halves of the 23 accepted snapshots gave 1,380 tested 1,200-tone data rows. Slot origin always came from the opposite half. The fixed RMS test accepted **391** rows in 22 files: 67 QPSK, 142 16-QAM and 182 64-QAM. Of the 391, 225 came from files below the hard-clip threshold.

Random phases passed on zero rows. A phase permutation passed on 72: 70 QPSK and two 16-QAM. It passed on zero 64-QAM rows. The permutation can preserve points when the original phases already occupy a small discrete set. The geometry result does not establish a bit error rate, a quadrant, or video provenance.

On the last halves, roots 127 and 129 gave no validated pilot slots. Root 128 with a quarter-step index gave 115 candidate pilot slots but no accepted data rows. These are controls for the particular receiver. The test does not identify an XC4500 generator routine.

## Real transport trials

The tests use one spatial layer, low-to-high frequency order, chronological data symbols, and all four common quadrant choices. They test all four LTE redundancy versions. They assume a full rate-match buffer and an identity PHY descrambler. No test uses a link key. Windows never cross files, half boundaries, or a missing required pilot.

In the baseline, each slot has six candidate data symbols. Failed 64-QAM positions contribute zero LLRs. The receiver requires at least as many observed coded bits as information bits plus the transport CRC. That count is necessary for this screen but cannot identify a schedule. Trials overlap and are not independent probabilities.

| Hypothesis | Trials | Code-block CRC checks | Zero residues | Verified transport blocks |
|---|---:|---:|---:|---:|
| 1,200 data tones, either firmware block size, one or two slots, two iterations | 528 | 3,280 | 13 | 0 |
| 1,080 data tones, 34,776-bit block, same slot choices, two iterations | 160 | 960 | 11 | 0 |
| Exclude symbol zero of the first slot as control, both allocation models, four iterations | 608 | 3,744 | 95 | 0 |
| Gain fit, require every candidate data row, both allocation and control layouts, six iterations | 208 | 1,264 | 17 | 0 |

All 136 zero residues above came from all-zero decoded code blocks. None supplied a nonzero validated code block. An isolated zero residue cannot establish a Vista packet. These tests did not recover a block under the stated conditions. The actual schedule, resource order, PHY scrambler, and HARQ behavior remain unknown.

An optional gain fit corrects the RMS assumption for nonuniform QAM level occupancy. It requires at least 1% support (rounded down, minimum two components) for each claimed signed level on the calibration tones. Without this check, a rescaled QPSK ring can look like part of a 64-QAM grid. `--complete-only` restricts the transport test to windows with an accepted 64-QAM row at every candidate data position.

Across the 23 accepted files, the gain fit accepted 401/1,380 rows. This includes 187 at 64-QAM. Neither phase control accepted a 64-QAM row. All 208 complete-window transport trials in the table still failed, even without erased rows.

The archive inventory covered all **160 distinct IQ files** under `captures/` and `work/`. The first pass included 77 files with specified layout hypotheses. Both halves of the other 83 files received an exploratory geometry check. For populated pairs, this check also considered alternate sample layouts. These views are not independent observations.

Only two files from the additional 83 qualified for transport trials. Both belong to the gain-18 session that the original operator rejected because `dschErr` increased. Its **96 additional trials** produced no valid transport block. Ten code-block residues were zero, all on decoded all-zero blocks. We keep that session separate from the 1,504 trials above.

## Independent decoder and video checks

`v1lab.lte_transport` implements max-log QAM LLRs, turbo rate recovery, terminated iterative turbo decode, segmentation, code-block CRC24B, and transport CRC24A. The caller must supply ordered, descrambled LLRs and explicit transport parameters. Payload output requires all applicable CRCs, enough distinct coded observations, and no tied decisions on non-filler bits.

The independent forward encoder and rate matcher came from [turbofec](https://github.com/ttsou/turbofec/tree/6de1f4604933d6c21a0ff0c75401cffa7debf3cd). The tests include four independently encoded short vectors, one per redundancy version. A separate mixed-block test recovered 6,128 information bits with eight filler bits, two different turbo lengths, and two different rate-match lengths.

| Synthetic information bits | Turbo blocks | Result |
|---:|---|---|
| 34,776 | 6 × 5,824 bits | All six block CRCs and the transport CRC passed. Payload byte-for-byte correct. |
| 39,232 | 7 × 5,632 bits | All seven block CRCs and the transport CRC passed. Payload byte-for-byte correct. |

The video fixture uses an independent turbo encoder, 64-QAM, OFDM, the candidate pilot, and a 500 Hz carrier offset. For each block size the receiver recovered the exact test payload. FFmpeg decoded two different frames. The fixture's length prefix is a lab convention, not an inferred Vista media header.

The first RMS-only run accepted nine of the 12 data rows for the smaller video block and failed to recover it. The calibration-only gain fit recovered all 12 rows for both block sizes. The real-data table includes a separate test of that gain fit.

## Firmware checks

- Two Pigeon downlink-parser branches load byte `+2` of a nested 12-byte record as the MCS input to the verified transport-size lookup. This is an internal field, not a location on the air. A search of the three available CPARM logs found no `0x507e` event with that eight-byte argument layout.
- We checked type-2 data in six Pigeon images and the G3 DSP image. None matched a constant-amplitude, interleaved signed-int16 copy of the `128/601` chirp. The same check detected the quantized positive control. This does not exclude generation in code or a different stored representation.
- The fw1600 `ipc.bin` identifies the ring destination as the **radio's AP**. It does not identify a Linux USB endpoint, a media decoder, or a transport CRC. See the [CP trace](g3_cp_loaded_trace.md#other-complete-sdu-dispatch-classes).
- At 1,200 data tones and six bits per tone, packed hard decisions need 10.8 MB/s. Two-bit soft decisions need 21.6 MB/s. The latter exceeds the 20 MB/s design target before headers. Neither is a measured live export.

## Reproduction

Run from the repository root:

```sh
export PYTHONPATH=.:lab
.venv/bin/python -m pytest -q lab/tests
.venv/bin/python -m v1lab.pilot_transport --fmt ci16 --window both work/g3-vista-live16-*/rx0.iq
.venv/bin/python -m v1lab.pilot_transport --fmt ci16 --window first --rv 0 --decode work/g3-vista-live12-*/ant2.iq
.venv/bin/python -m tools.verify_g3_cp_loaded --ipc work/g3-sparrow2-fw1600-*/ipc.bin
.venv/bin/python -m tools.verify_pigeon_phy_control
```

Use `--tones 1080` for the centered 90-PRB hypothesis. Use `--leading-control --iterations 4` for the alternative schedule. The local per-window reports are under `work/pilot-locked-*.jsonl`.

For the optional independent video check, supply a local turbofec library with `lte_turbo_encode` and `lte_rate_match_fw`. The receiver itself needs no turbofec library.

```sh
.venv/bin/python lab/scripts/verify_transport_video.py --libturbofec "$TURBOFEC_LIBRARY"
```

## Bench discriminator

The [December 10 run](live_session_20261210.md#v1-dmi_data_ip-result) already established a healthy Vista–V1 link at `DlFreq=2584`, `DlBw=5`, `DlMCS=22`. The December 11 bench session reproduced it with the stock G3 on wallpaper. The host also identified the Vista directly over native ADB as `pigeon_wm150_tiny`. The earlier WebUSB-only observation does not apply to this session.

The sibling `vista-on-g3` checkout has a host video bridge and an empty `captures/` directory. The `dji-vista-g3-research` collection documents G3 display and modem compatibility; the [existing assessment](g3_display_unit_assessment.md#confirmed-local-match) compares it with this G3's firmware. Neither checkout supplied a verified LT150 video-transmit counter or a same-channel recording across V1 power-off. Repeat the linked state only as the reference for such a comparison.

Keep receiver frequency, gain, bandwidth, antenna geometry and camera target constant. Record each state separately:

1. Record a normally linked Vista and V1 with visible live video.
2. Record after the V1 powers off while the Vista stays on.
3. Record a Vista cold start with the V1 off throughout.
4. Record a same-frequency control with the Vista off.

The G3 can observe each state. The [independent recorder procedure](vista_comb_receiver.md#independent-recorder) also checks continuity when the driver supplies timestamps. With only Vista and G3, states 3 and 4 are available. A pilot can identify a candidate link. Recover a visible change in the camera scene to establish video.

### December 11 encoder observations: link loss, reconnection and cold start

The Vista remained powered after the operator switched off V1. A read-only stock encoder diagnostic (`wl_codec_venc_end`) reports frame indices and lengths when the encoder updates shared memory. Each state used three fresh, disjoint 32 KiB windows of the active Vista CPARM log. These are samples of diagnostic records, not continuous frame counts or RF measurements.

| State | Sampled frame updates | Encoded bytes per frame, mean | `tgt_len`, mean | `enc_rate`, reported value | G3 video plane |
|---|---:|---:|---:|---:|---|
| Vista linked to V1 | 43 | 29,620 | 14,808 | 50,772 | Disabled on both controllers |
| After V1 powered off | 55 | 1,015 | 145 | 500 | Disabled on both controllers |
| After V1 reconnected, without Vista restart | 45 | 29,725 | 14,808 | 50,772 | Disabled on both controllers |
| Vista cold start, V1 off throughout (operator report) | 55 | 2,246 | 1,166 | 4,000 | Disabled on both controllers |

The frame indices continued to advance with V1 off, but the mean encoded frame size fell by 96.6%. On reconnection both encoder fields returned to their original values. The mean encoded frame size returned to within 0.36% of baseline. The operator confirmed live V1 video on reconnection; V1 was not visible as an authorized ADB transport during that measurement. Vista uptime continued to advance. This establishes a reversible change in local encoder output.

After the separate Vista restart, its uptime was 67.54 seconds, down from 1,385.51 seconds before restart. V1 remained off. The three new windows contained 123,556 encoded bytes across 55 updates. Their frame indices advanced from 7,414 to 8,014. The cold-start target differed from the target after loss of an established link. These results concern local encoder publication. They do not establish picture content, over-the-air video, or how long the cold-start operating point lasts. The units of `enc_rate` are unverified.

Local evidence: `work/vista-g3-bench-20261211T231304Z-n9mmfxpu/10-encoder-four-states.json`. The linked/off comparison re-read the same byte windows and verified their original frame indices and counts before extracting the target and rate fields.
