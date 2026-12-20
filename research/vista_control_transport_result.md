# Vista control words and transport packets from G3 RF captures

**The G3 recovered real Vista transports with its own radio. No complete Vista camera picture reached the display.** Two distinct 4,347-byte MCS-22 transports each passed six block CRC24Bs and the transport CRC24A. In another capture, the G3 recovered all 2,530 bytes of protected record 44774. The [frame check](#why-the-complete-channel-1-record-does-not-give-a-picture) still lacks at least 24,318 bytes from the frame that ends at that record.

The first missing stock component is the [C5 radio-AP service](g3_c5_ap_service_map.md#missing-evidence) between CP queues 4/5 and the primary USB video input. The [native acquisition check](acquisition_limit.md#g3-application-side-acquisition-buffer) covers the separate software receiver. A 60-frame synthetic clip reached the LCD controller in an earlier display test. No optical observation established a picture in the eyepiece.

## Separate VistaRX receiver

The [standalone application](../lab/README.md#standalone-vistarx-application) processes a single capture without the O3 or O4 modem stack. It checks all applicable block CRCs and the transport CRC before record assembly. Exact retransmissions remain separate observations without an increase in the unique payload count. The normal replay path cannot mark a protected record as clear video.

The [G3 executable test](../work/vistarx-standalone-3tzk71_1/device-check.json) used a channel-0 text calibration and a noise file already on the device. All six block CRCs and the transport CRC passed for the calibration. The noise file produced no grants. The live entry reported `no_internal_source`. The test did not send video over ADB.

The [host replay check](../work/vistarx-standalone-3tzk71_1/final-fec-integrity.json) compared early CRC termination with full turbo iteration. It checked six transmissions across `01.iq` and `02.iq` separately. All six payloads and block masks matched byte for byte. Five payloads were distinct. An early block CRC alone cannot publish a transport. If the complete transport check fails, the decoder can retry the blocks that stopped early.

## Replay a moving test pattern on the connected G3

The [display test](../lab/scripts/verify_g3_file_display.py) starts with a [pinned synthetic IQ file](../work/native-vista/seven-grants-lcd-control.g3rx). It contains seven adjacent grants in 27 indexed chunks. On the G3, all 42 block checks and seven transport checks passed. The receiver assembled a 30,254-byte AVC stream with 60 frames at 24 frames per second. The G3 put those same bytes in an MP4 container without a second encode. No video file went from the host to the goggles.

The stock client `dji_plus_media_player_test` selected LCD output 0. The [display measurements](../work/g3-stock-media-elf-zcmywomx/physical-lcd-control.json) show the player process on controller 0, video plane 4. The driver reported `actually enabled`, `1920x1080`, `yuv420sp-8`, and `DSI2DSI(on:2)`. Its frame counter advanced from 5 to 60. The player reported `MEDIA_PLAYBACK_COMPLETE`. After exit, the video plane was free and the port returned to `DSI2DSI(on:1)`.

The client's separate `kFullScreen` request returned `0x80001005`. The measurement establishes submission to the display controller. It does not establish visible pixels through either eyepiece, full-screen coverage, or sustained reception from a camera. The synthetic clip represents 2.5 seconds of playback. The input is a file replay, not 2.5 seconds of live RF.

Run the test from the project directory. Transport `9` was the connected G3 for this run.

```sh
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_g3_file_display --g3-transport 9
```

The local [FFmpeg build](../work/native-vista/ffmpeg-g3-remux-build.json) supplies the MP4 muxer. The test checks that both video planes are free before it starts the player. It releases its client and removes its temporary device files on exit.

### Per-eye display reference for a future Vista picture

Bootdsc's [G3 passthrough notes](https://github.com/bootdsc/Goggles-3-Video-Passthrough-APP/blob/140e95efada757f830afdb5a2c9452b2c300be48/passthrough/NOTES.md#L228-L254) report full-screen images in both eyes from the goggles' front cameras. In another run both renderers reported about 60 fps, but the tester saw a blank left eye. A controller count and an eyepiece observation therefore answer different questions.

On our `e3t_zv902` build `38460`, `/system/etc/vst_left_eye_pipe.json` and `/system/etc/vst_right_eye_pipe.json` name `OMX.dji.iv_renderer.yuv.liveview` with indices 0 and 1 respectively. Both specify 1280×720 `YUV420SP`. Our files name `OMX.dji.video_reader.dcfb.mdc` as the source. Bootdsc's notes name `dcam.mdc`. These are local camera graphs, separate from our [primary radio graph](g3_wlvdec_input_contract.md#4-who-fills-the-compressed-slot).

Their [custom player](https://github.com/bootdsc/Goggles-3-Video-Passthrough-APP/blob/140e95efada757f830afdb5a2c9452b2c300be48/video-path/omxplay/omxplay.c#L99-L122) reads one uncompressed NV12 picture. Its [submission loop](https://github.com/bootdsc/Goggles-3-Video-Passthrough-APP/blob/140e95efada757f830afdb5a2c9452b2c300be48/video-path/omxplay/omxplay.c#L149-L179) repeats the same bytes. The [right-eye trial](https://github.com/bootdsc/Goggles-3-Video-Passthrough-APP/blob/140e95efada757f830afdb5a2c9452b2c300be48/video-path/NOTES.md#L167-L180) reports 600 submissions, 599 returns, and no optical confirmation. It supplies a candidate sink after Vista decode.

The proposed ring holds demodulated analog fields, not indexed RF samples. The [external ESP32-C5/P4 receiver](https://github.com/bootdsc/Goggles-3-Video-Passthrough-APP/blob/140e95efada757f830afdb5a2c9452b2c300be48/video-path/NOTES.md#L182-L196) is a different device from the internal Sparrow2 C5. The repository supplies no AP queue-to-endpoint map or Vista media-session transform.

## Consecutive grants and pixels on the physical G3

The native receiver can accumulate up to 32 MiB of I/Q in application memory from one indexed `G3RX` replay file. This limit is separate from the 1.31 MB radio buffer. `--g3rx --fmt s2` requires one stream, consecutive record numbers, adjacent sample indices, a fixed sample rate, and a valid payload CRC32 for every record. The receiver checks the entire input before it emits any transport. A file offset does not certify radio continuity. These tests did not combine independent radio snapshots.

| Input to the G3 | Device result |
|---|---|
| [Real Vista RF, 38 indexed records](../work/g3-indexed-grants-_yj99_s3/result.json) | Both MCS-22 payloads matched their full-file hashes. A missing record or a corrupt byte in the inactive lane gave zero packets. |
| [Separate real Vista RF, 38 indexed records](../work/g3-indexed-grants-_yj99_s3/protected-record-replay.json) | The G3 emitted all 2,530 bytes of protected channel-1 record 44774. One timed replay took 1.26 seconds for 5 ms of source data. |
| [Synthetic clear picture, 27 indexed records](../work/g3-indexed-grants-_yj99_s3/picture-run.log) | Seven consecutive grants passed 42 block checks and seven transport checks. The G3 assembled 27,989 H.264 bytes and decoded 379,776 YUV bytes. The pixel hash matched the source. |

`--media-record SEQUENCE` emits one complete channel-1 record in MAC byte order. It accepts identical retransmissions. A missing fragment, copies that disagree, or inconsistent final flags prevent output. The option does not decrypt a record. The synthetic case used one clear channel-1 record in seven fragments. It did not exercise the protected multi-record format of the Vista camera or the G3 panels.

```sh
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_multigrant_frame \
  --libturbofec "$TURBOFEC_LIBRARY" --g3rx --g3-transport "$G3_TRANSPORT" \
  --g3-ffmpeg work/native-vista/ffmpeg-g3-h264
```

The [ARM64 FFmpeg build](../work/g3-indexed-grants-_yj99_s3/ffmpeg-build.json) accepts local files. For the on-device pixel test, the host supplied the indexed I/Q file and the executables. The G3 produced the input file for FFmpeg from its own transport decoder.

### Feasibility of a live source and media session

A [compact-data experiment](../work/g3-indexed-grants-_yj99_s3/quantized.json) retained two bits per coded-bit likelihood before error correction. A reference encoder supplied labels for the first RF grant. The fit used bit errors, not transport CRCs. The fixed quantizer reproduced both MCS-22 payloads and all three verified transports in a separate capture. One of the three transports repeated earlier data.

The compact representation needs 18,000 bytes per MCS-22 grant, or 18 MB/s for one allocation at one grant per millisecond, before headers. The paired raw samples need 245.76 MB/s. Both allocations at that maximum rate need 36 MB/s even in the compact format. No installed G3 interface supplies these compact data before the radio buffer stops. The host experiment does not demonstrate sustained demodulation or a live publisher.

The [G3 profile review](g3_rx_pipeline.md) found no stock Vista mode on `01.00.1600`. DJI documents [O3 Air Unit support](https://www.dji.com/o3-air-unit/specs) for Goggles 3. The Vista is a different product.

The [G3 manual, pp. 30–31](https://dl.djicdn.com/downloads/DJI_Goggles_3/20240528/DJI_Goggles_3_User_Manual_EN.pdf#page=30) starts Audience mode from equipment that already has a link. The [legacy manual, p. 26](https://dl.djicdn.com/downloads/DJI_Digital_FPV_System/20221208/DJI_Digital_FPV_System_User_Manual_EN.pdf#page=26) likewise requires a channel already in use by a pilot. Neither manual documents a G3–Vista session handoff or states that Audience mode supplies clear Vista media.

The [DJI Liveview SDK](https://developer.dji.com/doc/payload-sdk-api-reference/en/practice/liveview.html) returns an H.264 stream on supported devices. It does not document a G3 interface to process a protected Vista record with a bound session. We found no supported way to obtain the active Vista media context on the G3 in the reviewed interfaces. No new RF capture took place.

The [stock WLVDEC trace](g3_wlvdec_input_contract.md) reaches the actual G3 HAL submission. Its primary source reads bulk IN `0x84` from C5 interface 3. The main USB worker recognizes Annex-B boundaries before it supplies the compressed buffer. On the modem side, the [CP borrows buffers on queue 0](g3_cp_loaded_trace.md#who-supplies-the-buffer-for-queues-4-and-5) and publishes their descriptors on queues 4 and 5. Neither trace identifies the peer-side component that accepts a protected Vista record with the same session and produces Annex-B.

The [stock packet-reader comparison](../work/g3-stock-media-elf-zcmywomx/mac-input-comparison.json) found zero matches to the actual Vista media fragments. One reader accepted the MCS-20 transport in PHY byte order but produced five unrelated class-12 ranges. The input to the earlier hardware job was that entire transport. The later queue 4/5 job has a software reference that copies fragments in list order. Neither observation verifies a Vista media transform.

In [native compact replay on the physical G3](../work/g3-stock-media-elf-zcmywomx/physical-compact-results.json), the producer wrote 36,160 bytes for `01.iq` and 48,240 bytes for `02.iq`. The separate consumer reproduced all five transports, which include one retransmission. The producer alone took 0.31 and 0.39 seconds respectively for 5 ms of source samples. These single runs include file I/O. The compact format fits the one-allocation transfer budget, but this software producer does not meet the live deadline.

The receiver now reuses correlation products for adjacent candidate start times. In [paired runs on the G3](../work/g3-compact-ab-hncdzph3/results.json), median producer time fell from 285 to 250 ms for `01.iq` and from 385 to 320 ms for `02.iq`. Each median uses four runs after warm-up. The clock has 10 ms resolution. All 20 runs matched the previous packed hashes. The revised producer still takes 50–64 times the duration of these files.

The [G3 replay with the revised binary](../work/g3-compact-ab-hncdzph3/on-device-acceptance.json) reproduced all five transmissions from the compact files. It also reproduced the exact 2,530 bytes of record 44774. Both checks used archived files.

The [in-memory receiver on G3](acquisition_limit.md#g3-application-side-acquisition-buffer) separates the application queue from the grant search. The queue sustained 245.76 MB/s of generated input for one second in three runs. With no grants, the search still took 90 ms for 5 ms of data. No identified radio producer supplies this queue with samples and source stamps.

The [C5 service map](g3_c5_ap_service_map.md) identifies who allocates the queue descriptors and how Android receives the USB byte count. On G3, [MAC sends a completed radio control record to HLC](goggles2_pigeon_za530_reference.md#g3-the-hlc-task-controls-the-pre-rlc-transport-reader). The verified consumer of the two HLC policy flags operates before media reassembly. The [Android Binder caller](g3_wlvdec_input_contract.md#android-media-service-binder-contract-build-38460) supplies an audience-mode Boolean. Neither route supplies a reassembled Vista camera record and its session to a media service.

## Live Vista packets from the upper half of the channel

The Vista and V1 used the 5770.5 MHz channel. The G3 used RX0 at 5778.5 MHz, gain preset 1, bandwidth code 5. The 8 MHz offset let the G3 observe all 1,200 tones of the upper data allocation. The V1 supplied link telemetry only. The G3 and host SHA-256 values matched for each accepted capture.

| G3 capture | Start of exact replay window (samples) | MCS | Payload | SHA-256 of payload |
|---|---:|---:|---:|---|
| `01.iq` | 12,170 | 22 | 4,347 bytes | `c17d601290ffa18abcd67804fad1f4129248913118cd55b1fec27712669b715f` |
| `01.iq` | 104,329 | 22 | 4,347 bytes | `db467d9f416a35330eaaf7d72c73fa8d7f3d99995ff53fc0351ae9c7f0cf13c4` |
| `02.iq` | Full file, native grant at 12,121 | 20 | 3,622 bytes | `efdb309180f35389b43db99f04badbeb85491f6cc02a662970fc235556c33ee2` |

The [physical G3 replay](../work/g3-upper8-k5565lmp/physical-g3.json) reproduced both MCS-22 payloads from separate windows of exactly 30,720 sample times each. Both windows came from one capture. No samples from another window entered the decoder. The capture interface did not report a producer sample index. The CRCs do not establish the DMA timeline.

The frequency map predicted the control chips on tones beyond the original center view. The [incorrect Gold seed](../work/g3-upper8-k5565lmp/wrong-seed.jsonl) produced no verified grants. A separate test excluded 50 tones from each data row before transport decode. Both payload hashes remained the same. An independent turbo encoder [predicted the excluded data](../work/g3-upper8-k5565lmp/excluded-tone-test.json). Neither transport passed with 200 tones excluded per row.

The two MCS-22 packets contain channel-1 fragments for sequences 43546, 43547, and 43548. The separate MCS-20 packet contains the complete [2,530-byte channel-1 record, sequence 44774](../work/g3-upper8-k5565lmp/verified-payloads/channel-1-sequence-44774.bin). Two DUML messages in that packet also passed their header and message CRCs. The channel-1 record has no Annex-B start code. [FFmpeg produced zero frames](../work/g3-upper8-k5565lmp/verified-payloads/media-check.json).

```sh
make -C lab/native host
PYTHONPATH=.:lab .venv/bin/python lab/scripts/check_mcs22_snapshot.py \
  --upper8 --fmt s2 work/g3-upper8-k5565lmp/01.iq
work/native-vista/vista_iq_replay_host --upper8 --fmt s2 --block-status --mac \
  work/g3-upper8-k5565lmp/02.iq
```

## Why the complete channel-1 record does not give a picture

Record 44774 is the last part of a larger frame. Its clear tail contains a declared length of **29,477 frame bytes** and a declared byte sum of **3,765,609**. The record contains only 2,522 of those frame bytes. The other 26,955 bytes belong outside this record. The sum is a field value. It did not pass a check on a complete frame.

The [single-capture check](../work/single-capture-acquisition-check.json) also counts the verified parts of records 44772 and 44773 in `02.iq`. Even if every byte of both belongs to that frame, the total is at most `2,539 + 98 + 2,530 − 8 = 5,159` bytes. At least **24,318 bytes** are outside the verified fragments in this capture. The repeated MCS-20 payload adds zero bytes.

In a different capture, `03_pair05.iq`, four grants advertised **32,030 gross transport bytes** across both allocations. The serial interpretation yielded four verified control words but zero complete packets. Neither paired lane yielded a verified control word. Two cyclic prefixes inside the proposed windows had low correlations (0.099 and 0.080), while their neighbors exceeded 0.995. Those measurements do not establish a sample-drop count or certify a continuous frame.

| Offsets in the 2,530-byte record | Interpretation |
|---|---|
| 0–3 | `00 e6 ae 05`: the low 16 bits of counter `0x05aee6` match sequence 44774. |
| 4–2515 | The stock media routine processes these 2,512 bytes as whole 16-byte blocks. |
| 2516–2521 | Six frame bytes outside that span. |
| 2522–2529 | `69 75 39 00 25 73 00 00`: little-endian byte sum, 24-bit length, zero marker. |

The transmitter replaces three bytes of the start code with the counter. The stock receiver processes the record before it restores `00 00 00 01`. Thus the four bytes at the front are part of the frame contribution. If a parser discards them, it still cannot read an H.264 slice. The native path checks for the optional eight-byte `P/G/I/O` header separately.

The [firmware verifier](../tools/verify_pigeon_phy_control.py) checks both directions of this format. The transmitter appends the tail at `0x1013763c`. The receiver subtracts eight bytes at `0x1013588c`. It compares the accumulated byte sum and length with the tail at `0x10133e28`. The accepted capture does not establish a G3 media session for the protected bytes.

The [clear-frame checker](../lab/scripts/verify_pigeon_frame.py) performs both comparisons across complete, already-clear records from one source. It requires record hashes, consecutive sequences, and unambiguous source order. In the [V1 reference test](../lab/tests/test_verify_pigeon_frame.py), three inert records crossed sequence rollover and passed the length (290 bytes) and sum (36,463). A missing fragment, a missing record, or the protected record 44774 alone did not pass. A real frame still requires a report from the same session that identifies the bytes **after** the transform.

A [separate diagnostic capture](../work/g3-upper8-k5565lmp/rejected-rv-media.jsonl) contained another complete record, sequence 46049. Its last four bytes give a candidate length of 29,584 bytes. The byte sum lies inside the processed span in that record. The analyzer does not interpret it as clear text. That capture failed the V1 telemetry check and remains outside the accepted set.

### Stock media transform: AES-256-CTR

The enabled receiver path requests **AES-256 in counter mode**. The runtime media configuration supplies a 32-byte key and a 16-byte initial counter block. For each processed record, the wrapper replaces bytes 9–11 of that block with the record's 24-bit counter, least significant byte first. It reloads the state and the key before it submits the data. The four-byte record prefix does not supply the key or the other 13 state bytes.

The stock media routine calls `0x1013eb94`. That wrapper passes selector 1 to `0x100cfd7c`. Selector 1 emits hardware cipher mode **2**. These fields match the public Arm CryptoCell driver [register definitions](https://github.com/torvalds/linux/blob/v6.6/drivers/crypto/ccree/cc_kernel_regs.h), [descriptor definitions](https://github.com/torvalds/linux/blob/v6.6/drivers/crypto/ccree/cc_hw_queue_defs.h), and [cipher modes](https://github.com/torvalds/linux/blob/v6.6/drivers/crypto/ccree/cc_crypto_ctx.h):

| Queue order | Descriptor word 4 | Operation | Input length |
|---|---|---|---|
| 1 | `0x02000820` | `LOAD_STATE1`, AES setup flow, CTR | 16 bytes |
| 2 | `0x04800820` | `LOAD_KEY0`, AES setup flow, CTR, key size code 2 | 32 bytes |
| 3 | `0x00000001` | `DIN_AES_DOUT`, in place | Whole 16-byte blocks only |

The [offline replay](../lab/scripts/verify_pigeon_media_setup.py) executed the original ARM instructions against public test inputs. It recorded the descriptors before device I/O. The queue observer did not execute the hardware cipher.

An untagged 19-byte record produced no descriptor. An untagged 20-byte record requested one block. A tagged 29-byte record requested one block after its 12-byte prefix. A synthetic record of 2,530 bytes reproduced the 2,512-byte span and 14-byte suffix of sequence 44774. Only the three counter bytes changed in the initial state.

The separate `dji_aes.c` software loop calls `0x1009e500` to increment the first eight counter bytes as a big-endian integer. The [public-vector result](../work/g3-upper8-k5565lmp/media-setup-replay.json) matched the first NIST SP 800-38A F.5.5 block. The second block matched the software increment rule and differed from the second NIST block. The media path does not call that loop. This result does not establish the block increment convention of the physical media engine.

```sh
PYTHONPATH=. .venv/bin/python tools/verify_pigeon_phy_control.py --json
# Optional ARM replay: Unicorn 2.1.4 and PyCryptodome in the test environment.
PYTHONPATH=.:lab .venv/bin/python -m lab.scripts.verify_pigeon_media_setup
```

**Acquisition limit.** On one allocation at MCS 22, the 29,477-byte frame needs at least seven distinct, aligned grants, even before MAC overhead. These grants occupy 215,040 sample times or 1,720,320 bytes in `s2` format. The [current capture limit](acquisition_limit.md) is 1,310,720 bytes. It permits at most five complete grants. The [budget](../work/g3-upper8-k5565lmp/single-allocation-budget.json) excludes retransmissions and gaps.

A future capture must cover every allocation that carries one new frame. It cannot supply missing samples from the frame that ended in record 44774. The saved records do not provide a verified same-session key and counter state for a hardware-output comparison.

The separate OpenDJI raw streamer advances its read position when the backlog exceeds three quarters of its ring (`ref/OpenDJI/sdr/s2_ap_hook.c:865–870`). A long file from that path does not establish consecutive grants. The G3-specific buffer limit above applies to the tested capture interface.

### Retransmissions and fragment coverage

**The physical G3 recovered another 3,142-byte Vista transport from `02.iq`.** `--upper8 --second-slot-pilot` uses the pilot in the second slot of the same grant for acquisition, carrier estimation, and channel estimation. The two control words and the reported grant start still refer to the first slot. The original pilot search missed this grant. Both control copies agreed when the receiver used the second pilot.

The [G3 run](../work/g3-second-pilot-dbdluzal/result.json) located the new MCS-17 RV0 packet at sample 73,562. All five block CRCs and the transport CRC passed. A separate replay of exactly 30,720 sample times from offset 73,553 returned the same packet without either neighboring grant. The compact path reproduced all four transports in this file. The first and fourth carry the same payload. The new transport contains 3,085 bytes of channel-1 record **44775**: fragment 1, final flag set, fragment 0 missing. It does not complete record 44775 or the frame that ended at record 44774.

```sh
work/native-vista/vista_iq_replay_host --upper8 --second-slot-pilot --fmt s2 --block-status --mac work/g3-upper8-k5565lmp/02.iq
```

The [opposite-allocation experiment](../lab/scripts/recover_vista_offset_repeat.py) used the MCS-21 RV0/RV2 candidate pair from this same file. Of 1,126 shared high-confidence bit positions, 1,059 agreed. A sign permutation on the same positions gave 589 agreements. These shared positions came from four of six blocks. The combined observations yielded zero block CRCs and no lower-side payload. The [positive control and full results](../work/g3-upper8-k5565lmp/lower-repeat-supported.json) include the independently recovered upper-side MCS-20 payload.

An independent encoder used the first MCS-20 payload in `02.iq` to predict a later transmission in the same file. Redundancy version 2 (RV2) correctly predicted [64,088 of 72,000 observed bits](../work/g3-upper8-k5565lmp/rv-predictions.json). RV0 correctly predicted 37,670. The receiver selected the RV2 hypothesis from the control word before it checked the payload CRC. The two separate decodes returned the same payload hash.

The [physical G3](../work/g3-upper8-k5565lmp/physical-g3-media-rv.json) also recovered a distinct [2,833-byte MCS-16 packet](../work/g3-upper8-k5565lmp/verified-payloads/02-sample-42842-mcs16-rv2.bin). All four block CRCs and the transport CRC passed. This packet supplies fragment 1 of sequence 44772. The receiver also has fragment 1 of sequence 44773. Fragment 0 is missing for both. Retransmissions do not add new frame bytes when their payloads are identical.

The center-frequency experiment used `--grant-rv` on 160 archived files in 375 layout views. It recovered another 501-byte transport but no complete channel-1 record. The default center decoder retains RV0. An older partial packet still gives independently checked DUML messages with that model.

```sh
PYTHONPATH=.:lab .venv/bin/python lab/scripts/inspect_vista_media.py \
  --upper8 --fmt s2 work/g3-upper8-k5565lmp/01.iq work/g3-upper8-k5565lmp/02.iq
```

The analyzer requires complete, verified transports. It keeps each snapshot separate. It rejects gaps, copies that disagree, and inconsistent final-fragment flags. Five single-allocation MCS-22 grants can supply at most 21,735 transport bytes before headers. A capture must cover all fragments of one frame. The G3 must also process the protected records before the H.264 decoder can use them.

## Earlier center-frequency experiments

The initial offline experiment yielded four complete, nonzero transport packets in the accepted capture set. Two contain 91 bytes each. Two contain 501 bytes each. A separate gain-18 capture yielded a fifth packet of 309 bytes. Each passed the full transport CRC24A.

## Frozen control map

[`vista_control_v1.json`](vista_control_v1.json) contains the map and SHA-256 hashes of all five `live16` input files. Its SHA-256 is `74a9cb7ce36ae97d62534b698922673f42620e2766719b6d2dc5a7a1a087f5ef`. Six QPSK rows qualified for the fit. The other files had already been used for exploratory measurements. This is a fixed-parameter transfer test on different recordings, not a prospective blind collection.

The pilot establishes the carrier orientation. The control receiver uses these rules:

1. Read FFT bins `+1…+600`, then `−600…−1`. Keep tone indices `0,1,2,3,6,7,8,9` in each group of ten.
2. Read the I sign, then the Q sign. A negative component means bit one. Do not rotate the constellation on the basis of a CRC.
3. Remove the Gold mask with seed `0x30000a18` and offset 1,600. Symbol 0 uses chips 0–1,919. Symbol 1 uses the next 1,920 chips.
4. Use only the 960 negative-frequency bits to estimate the 111 positions by majority vote. Use this estimate to predict all 960 positive-frequency bits.
5. Roll the symbol-1 estimate forward by 33 positions to obtain the symbol-0 word. Both copies agreed at all 111 positions in all 21 slots with two verified copies.

The seed came from the degree-62 recurrence on `live16` data. The low seed bits equal the reported frequency code, `0xa18`. One frequency does not establish a general seed formula. The ARM hop routine uses the same polynomial family. This result does not identify the firmware routine that whitens transmitted data.

## Transfer results

The table covers every file in the accepted set, including files with zero eligible rows. The eligibility check uses pilot lock and QPSK geometry on both frequency halves. It does not use a code syndrome. Positive-frequency bit values do not enter the majority vote, polarity choice, or mask fit.

| Cohort | Files with verified control / files tested | Early QPSK rows | Verified rows | Distinct verified slots | Entire positive half exact | Wrong / tested positive bits |
|---|---:|---:|---:|---:|---:|---:|
| `live16` discovery | 4/5 | 6 | 6 | 4 | 5 | 1/5,760 |
| `live12` transfer | 4/5 | 14 | 14 | 8 | 10 | 5/13,440 |
| `heldbatch01` transfer | 7/8 | 19 | 19 | 12 | 9 | 13/18,240 |
| `held01` | 1/1 | 5 | 5 | 3 | 1 | 4/4,800 |
| `final08` | 2/2 | 5 | 5 | 3 | 1 | 5/4,800 |
| `final01` | 2/2 | 9 | 7 | 5 | 6 | 995/8,640 |

The two failures in `final01` remain in the denominator. The 56 verified rows contain 33 distinct messages in 35 slots. For `live12` and `heldbatch01` together, BER was **18/31,680 = 0.0568%**. Nineteen of those 33 rows predicted every bit. Per-file results are in `work/control-v1-per-file.jsonl`. Each record identifies the half, slot offset, symbol, predicted word, error count, BER, exact agreement, syndrome, and CRC residue.

## Code and negative controls

The three 37-bit branches match the LTE tail-biting convolutional code with octal generators `133,171,165`. Each branch uses the LTE convolutional sub-block interleaver with 27 filler positions. The receiver inverts the first branch and predicts the 74 positions of the other two branches. The 37 information bits contain 29 message bits followed by CRC8, polynomial `0x19b` including its leading coefficient. The initial state and final XOR are zero.

| Candidate | Zero syndrome / 58 eligible rows |
|---|---:|
| All 74 convolutional checks, LTE interleaver | 56 |
| CRC8 `0x19b` on the recovered 37 bits | 56 |
| Same convolutional code, no sub-block interleaver | 0 |
| Three identical 37-bit copies | 0 |
| Shortened BCH(111,104), generator `x⁷+x³+1` | 0 |
| CRC8 `0x107` on the same 37 bits | 0 |
| Raw 111-bit word from the degree-62 Gold recurrence | 0 |
| Cyclic divisibility by `x+1` / by `x³+1` | 57 / 21 |

The even-parity result is compatible with the verified code. It does not identify the code on its own. The Gold recurrence describes the mask, not the clear 111-bit word. The BCH result applies to the stated shortening and generator.

| Transfer control | Wrong / tested positive bits | Verified rows |
|---|---:|---:|
| Permute tone order within each half | 27,400/55,680 | 0/58 |
| Permute bit order within each half | 27,717/55,680 | 0/58 |
| Shift the inferred word one position before prediction | 28,431/55,680 | 0/58 |
| Use the other two tones of each group of ten | 7,090/13,920 | 0/58 |
| Use the same number of primary tones | 267/13,920 | 56/58 |
| Apply the symbol-0 map to later accepted QPSK rows | 4,324/8,640 | 0/9 |

## Data packets

The data experiment applies the fixed control checks to **all** early rows in pilot-qualified slots. It no longer needs the full-band QPSK geometry filter. The code and CRC checks identified grants in 83 slots across the 23 accepted files.

Two five-bit fields select candidate MCS values, least significant bit first. Bits 0–4 refer to the negative side in this model. Bits 5–9 refer to the positive side. Opposite sides can have different modulation orders and data. The control copies overlap with high correlation, but the data do not show this relation.

The data map uses a 1,200-tone logical row for each side. Physical bins `+1…+700` supply logical tones `0…699` on the positive side. Bins `−700…−1` supply logical tones `500…1199` on the negative side. Unobserved positions contribute zero LLRs. These are receiver coordinates, not a measured RF frequency offset in MHz.

The Gold sequence restarts at the first data row. The LLR order is chronological by row, then logical tone from low to high, then LTE bit label.

On two MCS-0 grants, the descrambled positive-side data repeated at **2,268 coded bits**. This predicts `3 × (752+4)` and 728 information bits after removal of the transport CRC. The two adjacent lags gave agreement near chance. The 728-bit size matches selector 2 of the Pigeon TBS table.

The decoder used profile 0, selector 2, row 2, RV0 and the full circular buffer. It did not choose among CRC results. The MCS-4 packets transferred those settings to the other frequency side and a different block length.

| Capture | Window and slot offset | Side / MCS | Payload | SHA-256 prefix |
|---|---|---|---:|---|
| `live16/rx1.iq` | first, 58657 | positive / 0 | 91 B | `1fa6f1d1d1aa826a` |
| `final01/rx0.iq` | last, 15645 | positive / 0 | 91 B | `caf3dd0f3aa7df89` |
| `heldbatch01/01_pair05.iq` | first, 50979 | negative / 4 | 501 B | `72a32d4e880e331f` |
| `heldbatch01/06_pair05.iq` | last, 71450 | negative / 4 | 501 B | `89f8eb07b5cad0e2` |
| `live18/rx1.iq` (excluded cohort) | first, 121371 | positive / 2 | 309 B | `51749d1df2f98f5c` |

The first four packets total **1,184 bytes**. The gain-18 link telemetry failed the original acceptance criterion. Its RF packet passed CRC24A, but it remains separate from the accepted cohort. The binary payloads are under `work/rf-verified-tb-v1/`. The per-source manifests `work/grant-tb-v1-{accepted,extra}.jsonl` contain input hashes, full output hashes, and payload bytes in transmission-bit order, MSB first per output byte.

### Independent prediction from decoded packets

The receiver removed 100 of the 700 observed tones before either MCS-0 decode. The same fixed choice applied to every data row and both captures. Both CRCs still passed and both recovered payload hashes stayed the same. An independent `turbofec` encoder predicted the withheld hard decisions as follows:

| Capture | Wrong bits on symbols 2, 4, 5, 6 (200 tested per symbol) |
|---|---|
| `live16/rx1.iq` | 0, 0, 3, 95 |
| `final01/rx0.iq` | 0, 0, 70, 95 |

The last row in each capture was near chance. The packet integrity result does not imply correct reception of every row in the candidate window.

## What still blocks a camera frame

For larger packets, the decoder tested four data rows followed by six rows of the adjacent pilot-qualified slot in the same capture window. It retained missing rows as erasures.

The iterative decoder found 12 nonzero CRC24B code blocks. A separate GF(2) solver found 44, with 29,820 fragment bytes. Together the methods verified 50 distinct **block positions within their respective candidate packets**. Neither method recovered a complete segmented transport packet. A block CRC does not verify the rest of its packet.

In a noise-free independent 34,776-bit fixture, the iterative decoder recovered two of six blocks on each 700-tone side. The GF(2) solver recovered all six blocks and the exact payload on each side. Thus the missing tones alone do not prove that an offline decode is impossible. The RF data also contain unreliable rows.

Thirty-five algebraically verified first blocks begin with `0x00`. Their shared headers provide a starting point for the MAC parser. They do not establish media type.

None of the five complete packets or the 44 algebraic fragments contained a three-byte Annex-B start code in either within-byte bit order. FFmpeg produced zero frames from the five individual packets in both byte orders. A fragmented or length-prefixed stream need not contain those markers. No RF-derived SPS/PPS and complete picture are available for a verified frame. The G3 screens and standalone Vista operation remain untested by this experiment.

The [MCS-22 replay](#video-sized-transport-on-the-physical-g3) shows that a complete packet can fit within the known 700-tone view. Keep the established receive center for the first fresh capture. A separate offset capture can test the benefit of more tones. The next frame test needs a continuous record of a visible scene change. The saved snapshots do not establish continuous capture throughput.

Verify the offset against the decoded grant and the FFT bins before specifying it in MHz. A V1 can maintain the link and provide a visual reference. A separate cold-start test must establish Vista + G3 operation without the V1 or host.

## Reproduction

Run from the repository root. `freeze` creates a new file and refuses to replace an existing model. `score` reads the frozen artifact and does not fit parameters.

```sh
export PYTHONPATH=.:lab
.venv/bin/python lab/scripts/verify_control_allocation.py freeze work/control-refit.json work/g3-vista-live16-accepted-*/*.iq
cmp work/control-refit.json research/vista_control_v1.json
.venv/bin/python lab/scripts/verify_control_allocation.py score research/vista_control_v1.json work/g3-vista-*-accepted-*/*.iq
.venv/bin/python -m v1lab.grant_transport --include-large --output-dir work/verified-payloads-by-hash work/g3-vista-*-accepted-*/*.iq
.venv/bin/python -m v1lab.grant_transport --erasure work/g3-vista-*-accepted-*/*.iq
.venv/bin/python lab/scripts/verify_rf_transport_oracle.py --libturbofec "$TURBOFEC_LIBRARY"
.venv/bin/python -m pytest -q lab/tests
```

The independent encoder is optional. The control and transport receivers need no device, independent SDR, V1 video input, or link key.

## Native G3 replay build and capture continuity

[`lab/native`](../lab/native) contains a standalone C receiver for the G3 application processor. It reads a regular little-endian `ci16` file. It estimates slot timing from the opposite half of the file and uses the pilot to find the carrier. It reads both grant copies and requires agreement if both pass.

For MCS 0–5, the receiver computes QPSK soft decisions, performs RV0 rate recovery, decodes the turbo block, and checks CRC24A. Only a complete nonzero payload goes to standard output. The program has no radio or display interface.

The Mac build recovered the five payload hashes in the table above from raw IQ alone. The noise capture produced no grant or payload. The physical G3 (`e3t_zv902`, Android API 28) reports `arm64-v8a` and has `/system/bin/linker64`. The first ARM32 executable could not start because the device has no `/system/bin/linker`.

The ARM64 build ran on the physical G3. It recovered the 91-byte MCS-0 packet at sample 58,658 from `live16/rx1.iq` and the 501-byte MCS-4 packet at sample 50,979 from `heldbatch01/01_pair05.iq`. Both passed CRC24A and matched the full reference SHA-256 hashes. The verifier removed the temporary files after replay. The [run log](../work/native-vista/g3-arm64-replay.zGtgOsZ9) records both results. The test used saved IQ and did not measure live throughput or display video.

```sh
make -C lab/native host g3
work/native-vista/vista_iq_replay_host work/g3-vista-live16-accepted-20261211T000132Z/rx1.iq
file work/native-vista/vista_iq_replay_g3
```

For a physical G3 replay, `lab/scripts/verify_g3_iq_replay.py --g3-transport ID` accepts the current ADB transport ID. It checks the product identity before it copies files. It uses one temporary directory for the executable and the two reference captures. Success requires both expected payload hashes from the G3 process.

### Why file length alone does not establish burst length

The independent encoder predicted the waveform for each of the four packets in the accepted set. A sample-domain comparison located where the waveform stopped. A separate high-pass filter located a transient near each change. The first column below counts complex samples from the start of the original file.

| Boundary (samples) | File | Predicted change (samples) | High-pass peak minus boundary | Correct pages before / tested | Continuation pages found / tested |
|---:|---|---:|---:|---:|---:|
| 71,680 | `live16/rx1.iq` | 71,682 | 0 | 9/9 | 0/21 |
| 191,488 | `final01/rx0.iq` | 191,490 | 0 | 7/7 | 0/23 |
| 68,096 | `heldbatch01/01_pair05.iq` | 68,099 | −2 | 15/15 | 0/15 |
| 256,512 | `heldbatch01/06_pair05.iq` | 256,519 | −1 | 20/20 | 0/10 |

All four boundaries are multiples of 512 samples, or 2,048 bytes. The search compared each predicted full page with every aligned page in the same file on the same frequency side. Before each break, all 51 predictions selected the correct location with normalized correlation above 0.7. After each break, none of 69 predictions crossed 0.7. The highest later score was 0.335. These measurements do not identify the component that introduced the breaks or rule out an unaligned continuation.

A separate experiment held the grant-slot pilot across both slots. It also checked grants that straddled the software window boundary. Across 23 accepted files it verified 87 grants, 48 nonzero code blocks, and the same four complete packets. These counts overlap the earlier experiments. Neither a new segmented payload nor a camera frame passed validation. The per-file results are in `work/burst-first-pilot-grants-v1.jsonl`.

The next acquisition must check continuity over a complete data burst as well as coverage of the allocation. A full-length file and good pilot lock do not establish either result.

```sh
export PYTHONPATH=.:lab
.venv/bin/python lab/scripts/verify_iq_page_continuity.py --libturbofec "$TURBOFEC_LIBRARY" work/grant-tb-v1-accepted.jsonl
.venv/bin/python -m v1lab.burst_transport work/g3-vista-*-accepted-*/*.iq
```

## Video-sized transport on the physical G3

The native replay receiver now reads ten data rows for segmented packets. It uses the grant-slot pilot across that interval. Its demapper supports QPSK, 16-QAM, and 64-QAM. The 31 native entries match the profile-0 selector-2 firmware sizes and the corresponding QPP parameters.

The receiver checks each block with CRC24B. If the iterative decoder fails, it can solve the available turbo equations over GF(2). Transport output requires all applicable block CRCs, a nonzero payload, and a separate CRC24A on the complete packet.

| Source | Result on the G3 application processor |
|---|---|
| Independently encoded MCS-22 test pattern, positive side, 700/1,200 data tones | All six block CRCs and transport CRC passed. Payload: 4,347 bytes. |
| Same reference payload, negative side | All six block CRCs and transport CRC passed. Exact same payload. |
| One code block from a different test packet | All six block CRCs passed. The transport CRC rejected the mix. No packet output. |
| Actual `live16/ant2.iq`, grant at sample 181,535 | Negative side: blocks 0, 1 and 2 passed. Positive side: block 0 passed. Neither side supplied a complete packet. |

The G3 returned SHA-256 `350c89c3c04487df3e433432560f54d721132d2604742ec285a7b8ed63cab5b2` for both positive tests. FFmpeg on the **Mac** recovered the two expected H.264 test pictures from those bytes. The fixture uses a lab length field. It does not identify the Vista media header. See the [reference run](../work/native-vista/g3-mcs22-reference.4pkcQpsx) and the [actual RF run](../work/native-vista/g3-mcs22-real.QMzQyI66).

The native host build tested 23 accepted captures. It found 49 passing code-block positions across 135 segmented candidates, with 15 at MCS 22. It reproduced the four known small packets and no complete segmented packet. Five separate gain-18 files yielded seven passing code-block positions and the known 309-byte packet. On the other 132 distinct archived files, 291 sample-layout views yielded no additional packet under this map. The views are not independent captures.

### Next live capture: one complete grant at the known center

The capture target is **30,720 consecutive complex samples from the start of a verified grant**, with sufficient usable tones. This is 122,880 bytes of `ci16`, nominally 1 ms at 30.72 MSPS. A free-running snapshot needs additional samples to contain the entire grant. The original replay receiver also needs separate timing data. The [local pilot receiver](#one-grant-window-on-the-physical-g3) removes that last requirement.

`lab/scripts/check_mcs22_snapshot.py` reports the six block results, transport acceptance, and page-edge transients for each MCS-22 grant. The filter and threshold are fixed. The tool also checks a control grid half a page away. A transient alone cannot identify its cause. The absence of a transient cannot certify an uninterrupted recording.

For the real grant at 181,535, the snapshot contains the entire nominal interval through sample 212,254. The checker found a peak at 202,752, inside the seventh data row. Its amplitude was 365 times the larger of the two local median amplitudes after high-pass filtering. The control grid had no such peak in that data interval. The checker rejected the snapshot for the MCS-22 milestone because neither transport packet passed.

```sh
export PYTHONPATH=.:lab
make -C lab/native host g3
.venv/bin/python lab/scripts/verify_native_video_transport.py --libturbofec "$TURBOFEC_LIBRARY" --g3-transport "$G3_TRANSPORT"
.venv/bin/python lab/scripts/check_mcs22_snapshot.py work/g3-vista-live16-accepted-20261211T000132Z/ant2.iq
```

The checker exits with status 0 only for a complete MCS-22 payload. The archived example returns 1. The live preflight on the G3 could run the replay program but could not run the IQ status or ping commands. No new radio capture or display test took place.

## Vista media header recovered on the G3

The G3 read the original `live12/pair05.iq` and recovered a Pigeon video encoder header from a CRC24B-verified code block. The tag was `G`, the 24-bit counter was 17,173, and MAC sequence 20,329 appeared inside and outside the media prefix. The firmware encoder at `0x101371b4` writes the eight-byte `P/G/I/O` header. The decoder recognizes those tags at `0x10135694` and consumes eight bytes. `tools/verify_pigeon_phy_control.py` verifies the firmware bytes for both paths. The tag identifies a header format, not a decoded picture.

Both frequency sides carried parts of this channel-1 record in the same grant. Fragment 0 declared 2,538 bytes. Fragment 1 declared 2,322 bytes and set the final flag. The G3 recovered 630 checked bytes from each fragment.

The missing 3,600 bytes prevent reassembly of this 4,860-byte record. Neither parent transport packet passed CRC24A. See the [physical G3 result](../work/native-vista/g3-rf-media-header.amHyYy0s).

### Application packet boundary

The transmitter uses a one-byte outer flag, then six-byte normal records for the observed format. The first little-endian halfword supplies a 14-bit payload length. The next halfword supplies the sequence. Byte four holds a seven-bit fragment index and the final flag. Byte five supplies the low three channel bits. Reverse the bits within each output byte from the PHY decoder to recover MAC byte order.

The receiver walks by `6 + length`. Sequence `0x3c3c` and a length greater than 10,000 mark an embedded compact envelope. Subtract 10,000 from its length. In the observed short form, the `0x40` byte precedes two-byte item descriptors with ten-bit lengths. The diagnostic does not interpret other envelope formats. It accepts a DUML frame only at an item boundary with a matching length, header CRC8, and frame CRC16.

With `--slot-pilots`, the native decoder uses each slot's own qualified pilot. This recovered blocks 3–5 of an MCS-21 transmission from `live12/ant2.iq` on the physical G3. Those adjacent blocks contained two complete DUML messages.

At offsets 3,186 and 3,238 the lengths were 50 and 771 bytes. Sequences `0x35be` and `0x35bf` passed both DUML checks. Neither body contains a camera frame. See the [on-device packet hashes](../work/native-vista/g3-mac-frames.XQ5Hcvb8).

`--mac` emits diagnostics only for checked byte ranges. It never fills a gap between blocks. A detached range needs the compact marker and independent DUML checks before it can yield an application packet. The normal transport output and exit status still require the whole transport CRC. The 28-file comparison found no additional complete segmented packet.

```sh
make -C lab/native host g3
work/native-vista/vista_iq_replay_host --slot-pilots --mac work/g3-vista-live12-accepted-20261211T000157Z/pair05.iq
.venv/bin/python lab/scripts/verify_g3_iq_replay.py --g3-transport "$G3_TRANSPORT" --mac
```

The connected G3 still reported `STOCK_DIGITAL`. All 20 stock `/dev/video*` devices answered a read-only V4L2 capability query. None advertised `V4L2_CAP_SDR_CAPTURE`. The standard IIO device list was empty. This rules out those advertised SDR inputs on this unit, not every possible vendor interface.

The [USB client provenance check](g3_odji_hash_manifest.json) now has an exact build match. No change to those files or to the radio mode was necessary for this replay.

## One grant window on the physical G3

**The physical G3 decoded two new, complete segmented packets from recorded Vista RF.** Both were MCS 6. No fresh MCS-22 packet or live camera image resulted.

Each input was exactly 30,720 sample times from one archived acquisition, with no timing samples before or after it. The input retained both original antenna-word positions. The decoder selected lane 0.

| Real input from `captures/vista_mcs22/` | First sample in original file | G3 output | Block CRC24B | Transport CRC24A | Payload SHA-256 prefix |
|---|---:|---:|---:|---|---|
| `s_01.iq` | 100,928 | 791 bytes | 2/2 | Pass | `212df720e8f75e9b` |
| `s_06.iq` | 70,181 | 791 bytes | 2/2 | Pass | `fab0fd6e3bafba84` |

The two outputs differ. They include complete DUML messages. See the [on-device hashes and sample coordinates](../work/native-vista/g3-real-single-grant.ciWMAwlp). The archive's name refers to the aggregate V1 telemetry. It does not determine the MCS of an individual packet.

The `--grant-window` receiver locates the middle 512 samples of the known pilot with two matched filters. It combines correlation power from the two frequency halves. It refines timing within 32 samples of the peak with the six strongest cyclic prefixes in the grant slot. Only full two-slot windows enter the decoder. The window has its own DC estimate. The default replay path still uses the opposite half of a file for timing.

The positive band is weak in the earlier captures. The original control check still accepts a valid word with at most 57 wrong bits out of 960 on that side. The new mode also accepts two independently verified, identical grant copies if **each** predicts at least two thirds of the positive-side bits. Both copies must pass the convolutional checks and CRC8. The new rule does not change the QPP, Gold seed, RV, transport size lookup, or transport CRC.

In a separate host experiment, the receiver omitted 70 of 700 negative-side tones before recovery. Both MCS-6 packets still passed. A forward encoder predicted withheld signs at 95.6% and 95.2% agreement on the common comparison band across ten data rows. The competing full-band natural order gave 48.8% and 49.4%. [Per-grant comparison and reproduction](../work/s2-map-6fd8b4/result.json).

The local-pilot archive pass covered 160 distinct files and 375 layout views. The views are not independent captures. It recovered the five prior packets and these two additional ones. None of the 83 MCS-22 side candidates passed all checks. See the [native archive output](../work/native-vista/local-pilot-archive-2kfrfm9a.jsonl).

On a synthetic MCS-22 reference, the G3 recovered a 4,347-byte packet from exactly 30,720 sample times on either side. It rejected the mixed-packet control even though all six block CRCs passed. [Physical G3 reference result](../work/native-vista/g3-exact-grant.RPsYd1XW). This separates the receiver's minimum input requirement from the unresolved live source requirement.

A separate [image-response experiment](../work/s2-image-324d1e/result.json) corrected a conjugate IQ component before carrier correction. It used only the control words and pilot for calibration. An independent encoder checked 1,400 withheld MCS-6 bits per capture. Errors fell from 54 to 38 on discovery and from 64 to 47 on validation.

On both captures the QPSK signs extended reliably through bin −720. MCS-22 constituent parity agreement remained near 50% even with 730 tones. No MCS-22 CRC search followed that experiment.

### Implications for a new direct-RF acquisition

- Use the established center: `nf=0x0a18` (5770.5 MHz) and bandwidth code 5. Earlier accepted records had an active Vista–V1 link with `sync=1` and non-rising `dschErr`. The V1 supplied the link reference, not video bytes.
- Record the actual sample layout. One 30,720-sample window occupies **122,880 bytes** as serial `ci16`, or **245,760 bytes** as paired records. `--fmt s2` selects the first complex word of each pair. `--fmt s2b` selects the second. The receiver does not combine lanes, concatenate captures, or fill missing samples.
- Keep producer sample counters or hardware timestamps and drop/overflow information, if the source supplies them. Preserve the source byte count and digest independently of the copy on the Mac. A matching file digest does not prove that the radio supplied every sample on time.
- Check the aligned full grant with `lab/scripts/check_mcs22_snapshot.py --fmt FORMAT FILE`. Its `accepted` field concerns transport integrity. The file-only test cannot verify freshness or producer continuity.

One archived MCS-22 example has independent evidence of a broken symbol at sample 202,752. The normalized prefix-to-tail correlation was 0.999 before the break, 0.094 across it, and 0.998 afterward. Searching every sample offset did not recover its counterpart. The later symbol clock still fits. This rules out interpreting pilot lock alone as continuous reception. See the [capture continuity analysis](../work/vista-g3-grant-seams-offline.md).

OpenDJI's [sensor API](https://github.com/LAP87/OpenDJI/blob/aa0a9dd46bb9183986c0ea49fc985afdfff99fea/docs/odji-sensor-api.md) identifies a raw paired-word file product. Its [black-box viewer](https://github.com/LAP87/OpenDJI/blob/aa0a9dd46bb9183986c0ea49fc985afdfff99fea/apps/blackbox-viewer/README.md) archives separate snapshots. Its analog video decoder is not part of this receiver. On the connected G3, the documented publisher process, status file, and published capture files were absent. The G3 reported `STOCK_DIGITAL`. The [paired-layout reference test](../work/native-vista/g3-paired-mcs22.Ye8m0ivL) also passed on the second lane with independent noise on the first.

```sh
make -C lab/native host g3
work/native-vista/vista_iq_replay_host --grant-window --slot-pilots --fmt s2 --block-status captures/vista_mcs22/s_06.iq
PYTHONPATH=.:lab .venv/bin/python lab/scripts/verify_g3_iq_replay.py --g3-transport "$G3_TRANSPORT" --s2-grants
```
