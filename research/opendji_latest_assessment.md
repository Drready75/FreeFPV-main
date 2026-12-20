# Latest OpenDJI SDR assessment for direct Vista RF

## Revisions checked

The ignored public checkout remains pinned and unmodified at:

```text
repository: https://github.com/LAP87/OpenDJI.git
local HEAD: 61f3eccaaaef6ac592a84db00405faaedbe6a443
subject: fix(sdr): truthful capture length, watchdog bw restore, slot-watch, PAL calibration test (#19)
```

A fetch updated only the remote-tracking reference. The latest observed
`origin/main` is `ed4063dbd18ef6d042155de28954d861a31fec52`; the pinned worktree was not
checked out or merged. A separate temporary clone was built for a bounded live
receive-only test.

Since `c309f782`, upstream added substantial analog receive work. The pieces
relevant to this project are:

- guarded `za530_pro` search-hold and manual gain/DC commands;
- explicit fw1600 `za530_pro`/`wm1695` variant preflight and alternate staging;
- truthful fail-closed capture lengths retained in the newer hook;
- four-chain and six-pair survey support;
- a receive-window scheduler trace and continuous analog capture work.

The FM/CVBS, PAL/NTSC, H-sync, and controller work does not decode Vista. The
new gain/search-hold controls do solve the project's clipping experiment when
an active Vista waveform is present. The optional `ODJI_TX_ENABLE` build remains
excluded; the default build still guards TXDFE and CP/TX release writes.

## Code competency assessment

The receive-side work shows strong low-level competence:

- correct AArch64 raw-syscall register binding and arm64 usbfs ioctl layouts;
- non-forcing interface claims and passive ownership mapping;
- explicit environment gates for bulk OUT/BootROM/fastboot operations;
- default TXDFE and CP/TX release write guards;
- fail-closed IQ capture length instead of stale shared-RAM replay;
- image-size, variant, and expected-word guards before volatile patching;
- stock-word validation and automatic gain/search restoration;
- host tests for search-hold packing and route behavior.

It remains research tooling rather than production-quality instrumentation:

- `die_capture.sh` counts loop iterations rather than elapsed wall time, so
  multiple 300 ms reads can exceed the requested duration;
- appended bulk files have no binary record framing, timestamps, status, or
  per-read length, making exact temporal reconstruction dependent on logs;
- `cmd_fbcmd` does not propagate a fastboot `FAIL` return to its process exit;
- the fastboot payload loop has no explicit zero-progress guard;
- toolchain versions and output hashes are not pinned by the build scripts;
- the G3 profile label still says fw1400 when the guarded `za530_pro` layout is
  also used on verified fw1600;
- SELinux staging varies by build. The new `--stage-dir` fallback is necessary,
  as `/data/local/tmp` rejected the latest controller in the live session.

Overall: **strong reverse engineering and improving safety controls, with medium
reproducibility and operational-hardening debt.** The analog decoder work is
competent but orthogonal to Vista digital PHY decoding.

## Useful receive-side findings

### Truthful IQ capture length

The pinned `61f3ecc` hook already returns actual whole 8-byte sample frames:

```text
filled = wrapped ? requested_length : write_pointer - destination
return min(filled, requested_length) & ~7
```

A dead receive window returns zero instead of old shared-RAM bytes. This
independently corroborates the project's AnalG3N fail-closed patch. It does not
remove the need for host duplicate-hash and short-capture checks.

### Four G3 receive chains

The public G3 route table reports four live single-chain masks:

```text
RX0  0x01
RX1  0x02
ANT2 0x04
ANT3 0x08
```

and all six two-chain masks:

```text
0x03 0x05 0x09 0x06 0x0a 0x0c
```

This is useful for the unclipped Vista session. The prior dataset tested only
ANT2 and ANT2+ANT3. RX0/RX1 may provide different signal level, clipping, and
channel diversity. A bounded connected-session survey measured all four singles
and all six pairs, then captured RX0/RX1 together.

### Guarded gain/search-hold live result

A temporary clone at `ed4063d` built the default receive-only G3 hook with the
TXDFE guard intact. Device preflight matched fw1600 `za530_pro` exactly. The
hook's guarded commands validated stock words before writing, held the receive
window, and restored the original gain/DC/search words on exit.

Four gain-ladder captures and four single-chain plus one RX0/RX1 pair capture
all had zero ±2047 rail hits. Representative RMS values were:

```text
RX0 88.3   RX1 178.8   ANT2 81.8   ANT3 77.5
pair RX0/RX1 lanes 147.8 / 148.4
```

The first clean captures did not contain the previously detected Vista phase
structure and were retained as an unclipped no-waveform control. After the
Vista/V1 link was confirmed at `sync=1`, `DlFreq=2584`, `DlBw=5`, MCS 22, and
non-rising `dschErr`, a second gain sweep showed that even gain 8 could clip
rare active peaks. Gain 1 produced the accepted RX0+ANT2 pair with zero rail
hits on lane 0 and only one isolated rail component on lane 1.

The active survey selected mask `0x05` (RX0+ANT2) with correlation `0.922`.
Leakage-controlled held-out analysis then found:

```text
reference: M=1092, offset=+12, u=13, v=1, q=492
reference score/null p95/p: 0.129 / 0.101 / 0.0154
frozen phase structure: M=1356, offset=-16, p=0.0389
best tested class-2 candidate: inverse-DFT 64-QAM EVM²=0.0281
```

The 64-QAM result did not separate from matched phase and polar nulls, and raw
channel prediction NRMSE remained about `0.74`; no LLR claim follows.

Stock digital mode, gain/DC/search words, `dji.sdrs_agent_service=1`, and
internal `2ca3:1020` at 5000 Mbps were restored after both sessions. Temporary
capture staging was removed.

### Slot watch and watchdog

The daemon's read-only slot watch samples fixed L1C2 counters at
`0x2004c3a0`, `0x2000006c`, and `0x200070a0`. It was designed to characterize
the stock 507 ms receive cycle. This may help diagnose capture readiness, but it
is not a payload, FFT, reference, or LLR export. The current direct-RF run can
avoid those reads by using the continuous-RX lock and fail-closed capture
status; slot watch is optional diagnostic evidence only.

### Plaintext RAM dumper

OpenDJI's current `sdr/sparrow2_lk_dump.py` is byte-identical to the pinned
AnalG3N copy:

```text
sha256: 77dc165c35c7fdc7d09a6d236319b0f122c7ff4f5e2d866728fcd429960205cb
```

This strengthens the provenance of the bounded L1C/DSP extraction plan. It does
not change the current fw1600 chunk addresses; those come from the signed image
headers and are enforced by `tools/run_g3_plaintext_extract.py`.

### Sensor API contract

The `odji-sensor-v1` file contract is useful later for integration, not for the
missing PHY decode. It confirms that one core daemon must own `usb0bulk10` and
applications should consume atomic status/capture/canvas files instead of
opening RXDFE directly. The four-chain `ant-survey.csv` schema is suitable for
the unclipped chain survey, and `sdr-canvas.bin` is a proven output surface once
video exists.

It does not expose FFT bins, references, symbols, LLRs, transport blocks, or
digital video. The draft blackbox cannot make 20 MHz raw capture gapless under
the 25.5 MB/s USB limit. A future Vista receiver should add typed digital
products to the core daemon, then preserve the API's single-owner and atomic-file
rules for the app layer.

## Excluded material

### Optional TX build

Current remote OpenDJI adds `ODJI_TX_ENABLE=1`, which compiles hook variants
where the TXDFE window is writable. That is outside the receive-only project
scope. The local checkout stays pinned before that change, and project builds
must never set `ODJI_TX_ENABLE`.

### Bare-metal `s2_sdr_agent.c`

The agent is hard-coded to N3 fw0900 LK function addresses. Despite its
“strictly receive-only” comment, it registers unrestricted `odji:w32` and an
arbitrary-base `odji:iq` register-writing command without the normal TXDFE
write guard. It must not be loaded on G3 or used by this project.

Its high-speed `odji:rd` concept could theoretically accelerate plaintext RAM
reads, but porting it would first require verified G3 LK symbol addresses and a
new build with only bounded read commands. The existing LK UART dumper is slower
but already target-aware and avoids that unnecessary agent risk.

### Controller/ELRS material

Controller USB capture, ELRS, CRSF, MSP, internal TXDFE, and external transmit
modules do not help Vista-to-G3 receive decoding. They are not part of the main
goal and will not be pursued.

### Continuous analog routes

`host16raw`, `host8`, and `ap8` are designed around 10 MHz analog FM/CVBS. They
do not solve the 20 MHz digital data-rate problem: one 30.72 MSPS complex-int16
lane is 122.88 MB/s versus about 25.5 MB/s measured USB throughput. Direct Vista
reception still needs on-die FFT/demap/FEC reduction or bounded snapshots for
offline work.

## Actions

1. Keep the project checkout pinned at `61f3ecc`; use selected newer receive
   controls only from a hash-pinned temporary build. Never set `ODJI_TX_ENABLE`.
2. Continue from the deterministic CP `0x0905` source pointer/length contract
   into RLC SDU reassembly and WLM construction.
3. Improve the channel/reference model on the accepted gain-1 RX0+ANT2 set;
   the clipping blocker is removed, but held-out NRMSE and null tests still
   reject coding-ready equalization.
4. Use the recovered CP parser and WLM `0x6d` header to identify a reduced
   post-FEC/TB export below the USB throughput limit.
