# Native G3 receiver data-plane budget

**Status:** offline architecture and replay scaffolding only. This document does not
claim a live Vista receiver, does not add radio control, and does not authorize a
transmit path. All rates use decimal MB/s unless explicitly marked MiB.

## Decision

A native 20 MHz Vista receiver cannot move raw Sparrow2 samples to the G3
application processor (AP). The current Sparrow2 DMA format is 245.76 MB/s at
30.72 MSPS, while the measured sustained raw USB path is 25.52 MB/s. The receiver
therefore needs at least a **9.63:1 reduction before USB**, and the implementation
should target **no more than 20.0 MB/s** (12.288:1) to retain 21.6% of the measured
link for headers, scheduling jitter, and other traffic.

Dropping the cyclic prefix and unused FFT bins is not enough. Even 1,092 selected
bins quantized to complex int8 are 30.576 MB/s over all 14 OFDM symbols. A full
receiver must reduce on Sparrow2 to one of:

1. packed, low-bit LLRs or hard-decision coded bits after synchronization, channel
   estimation, equalization, resource extraction, and demapping; or
2. CRC-qualified transport blocks after descrambling, rate recovery, and FEC.

Reference-only or sparse-bin products fit and are useful for PHY development, but
they cannot carry a complete video downlink.

The measured M7 CPU path can touch only about 4.12 MSPS of complex-int8 input.
A custom full-rate 30.72 MSPS M7 FFT is therefore not supported by current
evidence. The plausible native path must expose or reuse Sparrow2's existing
L1C/DSP/BRP hardware products, or demonstrate a new DMA/local-memory path and
pass a full-rate benchmark before it is considered viable.

## Evidence boundary

### Confirmed locally

- The saved Vista capture metadata says `bw=5`, `fs=30.72e6`, and Sparrow2 `s2`
  packing (`captures/vista_mcs22/meta.txt:4-7`).
- The replay implementation uses 30.72 MSPS, a 2,048-point FFT, 15,360 samples
  per 0.5 ms slot, seven normal-CP symbols, and CP lengths 160 then 6×144
  (`lab/v1lab/lte.py:1-14`). The capture analysis identifies 15 kHz subcarrier
  spacing and the same normal-CP lattice (`research/findings.md:38-47`).
- Each recorded Sparrow2 sample frame is 8 bytes: two complex-int16 antenna
  slots. With one active antenna, the other slot is zero rather than removed
  (`lab/v1lab/iq.py:19-26`; `ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:71-74`).
- The OpenDJI G3 measurements report 25.52 MB/s for zero-copy raw streaming and
  27.47 MB/s for a synthetic USB memory-transfer benchmark
  (`ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:5,12,114`). The raw-stream
  loop skips ahead when the producer laps the reader, so that number is
  throughput, not evidence of contiguous samples
  (`ref/OpenDJI/sdr/s2_ap_hook.c:579-611`).
- The CPU-copied M7 path reaches 8.23 MB/s, described as 4.12 MSPS complex int8,
  and is capped by uncached AXI reads
  (`ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:101`).
- The M7 hook has a 256 KiB writable region and already reserves a 64 KiB stream
  buffer (`ref/OpenDJI/sdr/s2_ap_hook.ld:12`; `ref/OpenDJI/sdr/s2_ap_hook.c:140-143`).
- The local G3 dump identifies four Arm CPU cores, part `0xd05` (Cortex-A55),
  460,436 KiB total RAM, and 89,452 KiB available at capture time
  (`dumps/g3-20261209-181836/cpuinfo.txt:1-39`).
- Tinkerglass `vista_v1_rx` is currently a status-only module with no backend. It
  explicitly cannot tune, scan, pair, transmit, write radio memory, or render a
  Vista feed (`tinkerglass/mods/vista_v1_rx/README.md:6-17`; its UI repeats the
  block at `tinkerglass/mods/vista_v1_rx/app/vista_v1_console.c:61-71`).

### Reproducible but incomplete PHY evidence

- The CP/FFT lattice is stable enough for replay work.
- A held-out reference experiment supports a broad occupied/reference region,
  but the exact allocation does not transfer: training selected `(M,offset) =
  (1092,+12)` while held-out refitting selected `(1068,-6)`. The result does not
  identify cyclic shift, scrambling, payload mapping, FEC, or framing
  (`research/dmrs_cross_capture_validation.md:77-124,166-173`).
- The PUSCH-style root-family candidate is a useful correlation basis, not a
  validated on-air DMRS generator. Captured samples fail the direct-ZC test
  (`research/dmrs_metric_reconciliation.md:35-69`).
- Firmware contains byte-exact LTE QPP and sub-block-interleaver tables, but use
  on the captured payload is unconfirmed. Two selectable TBS maps exist.
  `DlBw=5` selects row 2, and initialized MCS profile 0 translates `DlMCS 22`
  to column 20. The unresolved runtime selector therefore leaves two candidates:
  selector 1 gives 39,232 bits (4,904 bytes) and selector 2 gives 34,776 bits
  (4,347 bytes). Modulation order, CRC, scrambling, rate recovery, and multi-TB
  behavior remain unresolved (`research/fec_offline_audit.md`, especially
  “Audit result” and “TBS selector, callers, and corrected lookup”;
  `research/fec_deframe_notes.md:14-66`).

Rates derived from those inputs are labelled **calculated** below. They are not
new device measurements.

## Raw source budget

The captured 20 MHz target uses:

| Item | Value |
|---|---:|
| sample rate | 30.72 MSPS per antenna |
| FFT / subcarrier spacing | 2,048 / 15 kHz |
| slot | 15,360 samples, 0.5 ms, 7 symbols |
| subframe | 30,720 samples, 1 ms, 14 symbols |
| source component width | signed int16 I and int16 Q |
| compact one-antenna sample | 4 B |
| current S2 DMA frame | 8 B, two antenna slots |

The source-rate table separates a hypothetical compact one-antenna representation
from the current two-slot frame. Selecting one antenna does not compact the
current frame.

| `bw_code` | samples/s/antenna | compact 1-ant ci16 | fixed two-slot S2 / 2-ant ci16 | 25.52 MB/s fit |
|---:|---:|---:|---:|---:|
| 0–2 | 3.84 M | 15.36 MB/s | 30.72 MB/s | only after lane compaction |
| 3 | 7.68 M | 30.72 MB/s | 61.44 MB/s | no |
| 4 | 15.36 M | 61.44 MB/s | 122.88 MB/s | no |
| **5** | **30.72 M** | **122.88 MB/s** | **245.76 MB/s** | **no** |
| 6 | 61.44 M | 245.76 MB/s | 491.52 MB/s | no |
| 7 | 122.88 M | 491.52 MB/s | not established | no |

These logical rates agree with OpenDJI's bandwidth table
(`ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:48-57`). There is one G3
`bw=4` dual-antenna packing caveat: the DMA was observed shifting 64-bit pairs at
30.72 MHz while holding each 15.36 MSPS value for two beats, which doubles stored
traffic with duplicate values. Any implementation must inspect actual write
pointers rather than infer physical bytes from logical sample rate
(`ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:110`).

At the Vista target:

- current frame: `30.72e6 × 8 = 245.76 MB/s`;
- compact one antenna: `30.72e6 × 4 = 122.88 MB/s`;
- absolute reduction to measured USB: `245.76 / 25.52 = 9.630×`;
- reduction to the 20 MB/s design cap: `245.76 / 20 = 12.288×`.

The `0x1e8000` maximum ring is 1,998,848 bytes
(`ref/OpenDJI/sdr/s2_ap_hook.c:75-77`). It spans only 8.133 ms at 245.76 MB/s.
The 1,310,720-byte capture files contain 163,840 S2 frames, or 5.333 ms at
30.72 MSPS. A large host buffer cannot fix source loss after this ring laps.

## What reduction must occur on Sparrow2

### Reduction ladder

| Stage before USB | 1,092-bin calculated rate | Fits 20 MB/s? | Use |
|---|---:|---:|---|
| current raw S2 frames | 245.760 MB/s | no | replay/snapshots only |
| compact one-antenna ci16 | 122.880 MB/s | no | still 6.14× too high |
| all selected bins, ci16, 14 symbols/ms | 61.152 MB/s | no | full complex grid |
| all selected bins, ci8, 14 symbols/ms | 30.576 MB/s | no | quantization is insufficient |
| data bins only, ci8, 12 symbols/ms | 26.208 MB/s | no | still above measured margin |
| reference bins only, ci16, 2 symbols/ms | 8.736 MB/s | yes | channel/DMRS research |
| reference bins only, ci8, 2 symbols/ms | 4.368 MB/s | yes | low-cost diagnostics |
| `Qm=6` LLR scenario, 4 bits/LLR | 39.312 MB/s | no | useful softness, too large |
| `Qm=6` LLR scenario, 2 bits/LLR | 19.656 MB/s | narrowly | full coded-bit candidate |
| `Qm=6` hard-bit scenario, packed | 9.828 MB/s | yes | lower decode margin |
| selector-1 39,232-bit TB each ms | 4.904 MB/s | yes | preferred mature-PHY product candidate |
| selector-2 34,776-bit TB each ms | 4.347 MB/s | yes | preferred mature-PHY product candidate |
| two selector-1 TBs each ms | 9.808 MB/s | yes | multi-TB sizing envelope |
| two selector-2 TBs each ms | 8.694 MB/s | yes | multi-TB sizing envelope |

The unresolved selector therefore gives a calculated TB payload-rate range of
4.347–4.904 MB/s at one TB per subframe and 8.694–9.808 MB/s at two TBs per
subframe. No point inside either range is implied: only the selector-2 and
selector-1 endpoints are evidenced candidates.

The 1,092-bin column is a **budget point**, not a frozen allocation. The `Qm=6`
rows are throughput scenarios; current evidence does not establish the captured
MCS 22 modulation order. At 1,200 bins, all-symbol ci8 is 33.6 MB/s and 2-bit
`Qm=6` LLRs are 21.6 MB/s. At 1,068 bins, those rates are 29.904 and 19.224
MB/s. The exact mapping and modulation must remain negotiated fields until
cross-capture validation stabilizes them.

Sparse complex bins can be supported before full PHY recovery. At 20 MB/s and
14,000 symbols/s, the upper bounds are:

- 357 ci16 complex bins per symbol; or
- 714 ci8 complex bins per symbol.

These products are diagnostics. They omit too many resource elements for a full
20 MHz payload in the `Qm=6` budget scenario.

### Candidate output assessment

#### Selected FFT bins

**Available before PHY completion in replay:** CP removal, 2,048-point FFT,
explicit bin lists, quantization, sequence/timestamp framing, and reference-only
exports. The existing captures can validate all of these without a radio.

**Blocked for a live backend:** a source that can feed every 30.72 MSPS sample to
the FFT without the measured M7 uncached-read ceiling; exact allocation; and a
full-rate Sparrow2 FFT benchmark. A custom M7 FFT should be treated as rejected
until that benchmark exists. Reusing a post-FFT L1C/DSP buffer is the preferred
research target.

#### Quantized LLRs

Two-bit LLRs can fit in the `Qm=6` scenario only if the active allocation is near
the observed 1,068–1,092 region, the channel uses 12 data symbols per subframe,
and protocol and diagnostic overhead stay below the 20 MB/s cap. At a 1,200-bin
allocation, 2-bit `Qm=6` LLRs exceed that cap. Two-bit quantization also needs an
offline BLER comparison against 4- and 8-bit references before acceptance. This
is a sizing case, not a claim that MCS 22 is 64-QAM.

LLRs require validated synchronization, reference mapping, channel estimation,
common-phase correction, resource mapping, modulation order, and bit ordering.
They do **not** have to be descrambled on Sparrow2: scrambled LLRs can be sent if
the record carries an exact subframe/TB bit index, allowing the AP to apply sign
changes after `c_init` is recovered. This separates the DMRS dependency from the
scrambler dependency.

Exporting rate-recovered turbo mother-code LLRs is less attractive. If standard
LTE segmentation is used only as a sizing model, the candidates are:

| Selector | TBS `A` | `B=A+24` | `C` | `B'=B+24C` | Code-block mix | Filler `F` | Turbo bits before rate matching |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 39,232 | 39,256 | 7 | 39,424 | 7 × K=5,632 | 0 | 118,356 |
| 2 | 34,776 | 34,800 | 6 | 34,944 | 6 × K=5,824 | 0 | 104,904 |

Both exact K values occur in the confirmed QPP table. Across the unresolved
selectors, the standard-LTE sizing envelope is 6–7 code blocks, `B'` of
34,944–39,424 bits, and 104,904–118,356 turbo bits before rate matching. Each
block includes a 24-bit code-block CRC in this model, and the turbo-output totals
include the 12 termination bits per code block (`3K+12`). At one TB per
millisecond, two-bit mother-code LLRs would consume 29.589 MB/s for selector 1
or 26.226 MB/s for selector 2, a 26.226–29.589 MB/s candidate range. Both
exceed the 20 MB/s design cap. The captured payload's segmentation, CRC use, and rate-1/3 turbo code remain unconfirmed, so
these are sizing cases rather than decoder parameters. FEC should remain on
Sparrow2 or the stream should export pre-rate-recovery channel LLRs/hard bits.

#### Transport blocks

Transport blocks are the cleanest AP contract. With row 2 and profile-0 column
20 fixed, selector 1 yields 4,904 bytes per 1 ms and selector 2 yields 4,347
bytes per 1 ms. This is a 4,347–4,904-byte payload and 4.347–4.904 MB/s
one-TB candidate range. Even two blocks per subframe fit the USB budget at
9.808 MB/s or 8.694 MB/s, respectively, a two-TB range of 8.694–9.808 MB/s.
The runtime selector is not established and must travel as negotiated metadata
rather than being replaced by a constant. The AP
receives bounded units with TB sequence, table selector, TBS, MCS, redundancy
version, CRC result, and discontinuity state. It never needs raw I/Q or an OFDM
FFT.

This product depends on the complete reference/equalization path, scrambler,
rate recovery, turbo decoding, code-block/TB CRC, and exact TB scheduling. Media
packet parsing and any content decryption are later stages. They are not needed
to prove a CRC-qualified RF transport block.

## Sparrow2 compute and memory implications

The reduction must happen on the Sparrow2 die, but current evidence does not show
that the AP Cortex-M7 can perform it in scalar software:

- 30.72 MSPS is 7.46× the measured 4.12 MSPS CPU-touched path.
- Fourteen 2,048-point FFTs per millisecond are 14,000 FFTs/s. A radix-2 count is
  about 157.7 million complex butterflies/s per antenna before channel estimation
  or demapping. No M7 benchmark in this tree demonstrates that load.
- One physical 1 ms S2 window is 245,760 bytes, nearly the entire 256 KiB hook RAM
  before code state, stack, USB buffers, or FFT scratch. Full-subframe copying is
  therefore excluded.

A streaming implementation would need symbol-granular buffers. The longest
normal-CP symbol is 2,208 samples:

- compact one antenna: 8,832 bytes;
- fixed two-slot S2 frame: 17,664 bytes;
- ping-pong fixed-frame input: 35,328 bytes;
- one complex-int32 2,048-point FFT buffer: 16,384 bytes.

Those buffers fit individually, but fit does not establish memory bandwidth or
cycle feasibility. The acceptance gate is sustained processing of at least
30,720 source ticks every millisecond with no sequence gaps for a replay stress
run, followed by an independently reviewed hardware path. Until then, the
architecture should search for existing post-FFT/equalizer/BRP products instead
of adding a raw M7 demodulator.

## G3 AP budget

There is no measured native-V1 AP decode profile, so CPU estimates must remain
acceptance limits rather than claims.

### Throughput and memory

At the 20 MB/s cap:

| Buffer interval | payload | ping-pong allocation |
|---:|---:|---:|
| 1 ms | 20 KB | 40 KB |
| 4 ms | 80 KB | 160 KB |
| 10 ms | 200 KB | 400 KB |
| 20 ms | 400 KB | 800 KB |
| 50 ms | 1.0 MB | 2.0 MB |
| 100 ms | 2.0 MB | 4.0 MB |

Use a fixed 8 MiB process budget for ingress, decode queues, and metadata during
bring-up. This is below 9% of the 89,452 KiB available in the recorded G3 state.
Do not use unbounded queues to hide a decoder that misses its cadence.

Product-specific working sets are small:

- 2-bit `Qm=6` LLRs near 1,092 bins: 19,656 bytes/subframe;
- selector-1 MCS 22 TB candidate: 4,904 bytes/subframe;
- selector-2 MCS 22 TB candidate: 4,347 bytes/subframe;
- four-subframe Sparrow-side TB queues: 19,616 bytes (19.16 KiB) for selector 1
  or 17,388 bytes (16.98 KiB) for selector 2, before headers;
- eight-subframe AP jitter rings: 157,248 bytes (153.56 KiB) for the LLR case,
  39,232 bytes (38.31 KiB) for selector-1 TBs, or 34,776 bytes (33.96 KiB)
  for selector-2 TBs, before headers.

Thus the queue range is 17,388–19,616 bytes for four TBs and the TB jitter-ring
range is 34,776–39,232 bytes for eight TBs. The endpoints are selector
candidates, not a continuous set of possible TBS values.

### CPU ownership

- Selected-bin products leave channel estimation/demapping/FEC on the AP and are
  research-only until profiled.
- LLR products leave descrambling, rate recovery, turbo decode, and CRC on the
  AP. Turbo decode at a 1 ms cadence is the likely CPU risk.
- CRC-qualified TB products leave only MAC/deframe/media handling on the AP and
  are the preferred native contract.

The analog CPU note warns that aggregate CPU observations were previously
misattributed and requires per-process/thread measurement
(`ref/OpenDJI/findings/sdr/cpu-budget-and-fast-path.md:245-275`). Apply the same
rule here. Acceptance requires per-stage wall time, process CPU, queue depth, and
thermal/frequency data. Do not infer headroom from an aggregate idle percentage.

## Latency and buffering

The data plane should preserve a 1 ms subframe cadence and the original source
sample index. It must not use the current raw stream's silent skip-ahead behavior.

At 25.52 MB/s, transfer times are:

| USB payload | transfer time |
|---:|---:|
| 4 KiB | 0.161 ms |
| selector-2 TB: 4,347 B | 0.170 ms |
| selector-1 TB: 4,904 B | 0.192 ms |
| 8 KiB | 0.321 ms |
| 16 KiB | 0.642 ms |
| 32 KiB | 1.284 ms |
| 64 KiB | 2.568 ms |

Implications:

- A 1,092-bin ci16 reference symbol is 4,368 bytes and takes about 0.171 ms to
  transfer after it closes. One occurs each 0.5 ms slot.
- A 2-bit `Qm=6` LLR subframe is 19,656 bytes and takes about 0.770 ms.
  This is viable only with pipelined processing and bounded jitter; it is too
  large for repeated retries. The modulation order remains unconfirmed.
- A selector-1 4,904-byte TB takes about 0.192 ms; a selector-2 4,347-byte
  TB takes about 0.170 ms. The unresolved-selector transfer-time range is
  therefore 0.170–0.192 ms, and both endpoints leave ample per-subframe margin.
- Do not batch to 64 KiB for low-latency TB products. At one TB per millisecond,
  filling 64 KiB takes about 13.4 ms for selector 1 or 15.1 ms for selector 2;
  at two TBs per millisecond, it takes about 6.7 or 7.5 ms. The subsequent
  64 KiB transfer takes another 2.568 ms.
- Use one record per reference symbol or per subframe/TB, with at most 4 ms of
  Sparrow-side queued output (17,388–19,616 TB bytes) and 8 ms of AP-side TB
  jitter buffering (34,776–39,232 bytes) during normal operation.
- On overflow, drop a complete record, increment a monotonic loss counter, and set
  `DISCONTINUITY` on the next record. Never present stale bytes as a current TB.

A reasonable mature-TB latency target, measured from the final source sample of a
subframe, is: Sparrow PHY/FEC ≤2 ms, USB/queue ≤1 ms, AP deframe handoff ≤1 ms.
This **≤4 ms data-plane target** excludes H.264 decode and display. It is an
acceptance target, not a measured result.

## Work split by PHY dependency

### Implementable now, offline

1. Keep `vista_v1_rx` status-only and fail-closed.
2. Use the versioned replay header and local S2 replay source in
   `lab/v1lab/data_plane.py`; it has no USB, device, network, tune, memory-write,
   pairing, or TX API.
3. Preserve `sequence`, source `sample_index`, sample rate, product kind, unit
   count, discontinuity, and payload CRC in every replay record.
4. Implement replay CP removal, FFT, explicit-bin extraction, ci16/ci8
   quantization, and reference-only/sparse-bin products.
5. Run queue/latency simulations at 20 MB/s with forced loss, corruption,
   truncation, reordering, and unknown-version records.
6. Keep allocation width/offset configurable. Do not hard-code 1,068, 1,092, or
   1,200 as the final mapping.
7. Benchmark AP-side FFT/equalization experiments against recorded captures, but
   do not expose them as a live mode.

### Depends on DMRS/reference completion

- live timing/CFO/CPE tracking;
- stable resource allocation and reference-class selection;
- channel estimation and equalization across captures;
- modulation and exact resource/bit mapping;
- meaningful LLR or hard-bit output;
- any claim that selected bins are sufficient for the complete payload.

### Depends on scrambler completion

- descrambled coded bits;
- deterministic rate-recovery indexing if scrambling/interleaving order affects
  the recovered bit positions;
- cross-subframe validation tied to the correct cell/link/SFN inputs.

Scrambler completion is not required to transport indexed scrambled LLRs, but it
is required before those LLRs can feed a normal host FEC chain.

### Depends on FEC/transport completion

- code-block segmentation and filler placement;
- redundancy-version and circular-buffer rate recovery;
- turbo decoding and CRC24 behavior;
- TB count/scheduling per subframe;
- CRC-qualified transport blocks;
- MAC/video deframing and media handoff.

## Fail-closed RX-only gates

### Current boundary

The Tinkerglass module is safe because no backend is linked. Preserve that as the
default. The replay scaffold also requires the `REPLAY` flag when packing or
parsing a header and only opens regular local `.iq` files
(`lab/v1lab/data_plane.py`).

OpenDJI's current hook is useful evidence, but its command surface is not suitable
for a strict receiver process. It exposes generic `CMD_W32` and `CMD_W32_BATCH`;
the guard blocks two known TX ranges but permits writes elsewhere
(`ref/OpenDJI/sdr/s2_ap_hook.c:157-162,825-834,881-892`). A native receiver must
not inherit that generic command channel.

### Required gates before any future live review

1. **Separate build and process:** live code is a different binary from the UI and
   replay backend. The UI cannot pass arbitrary commands or addresses.
2. **Positive firmware identity:** exact product, firmware, AP/L1C/DSP image hashes,
   ABI version, and expected read-only descriptors must all match. Missing or
   unknown identity means no radio backend.
3. **Receive-only command allowlist:** compile a narrow, typed data-source ABI.
   Exclude generic MMIO read/write, batch write, firmware load, NVRAM, pairing,
   association, scan, power, and TX commands. No opaque command passthrough.
4. **Independent TX denial:** before enabling output, verify TX clocks/engines are
   held disabled using a reviewed read-only status path. Any unknown or changing
   TX state closes the backend and clears queued output.
5. **Data integrity:** reject unknown magic/version/kind/flags, impossible lengths,
   sequence rollback, CRC failure, stale sample indices, and unannounced gaps.
6. **Bounded queues:** fixed memory, product-specific deadlines, and whole-record
   drops with explicit discontinuity. Queue exhaustion never changes radio state
   or falls back to raw streaming.
7. **Stage gates:** selected-bin mode remains diagnostic; LLR mode requires DMRS
   and cross-capture validation; TB mode requires FEC and CRC validation against
   held-out replay. The UI remains `PHY blocked` until all required gates pass.
8. **No persistence:** no radio firmware, calibration, NVRAM, system/vendor, or
   boot changes. This task adds none of those mechanisms.

## Added replay contract

`lab/v1lab/data_plane.py` provides:

- a fixed 48-byte `G3RX` v1 record header;
- product kinds for replay S2 frames, selected FFT bins, packed LLRs, and transport
  blocks, with no control/TX kind;
- mandatory replay marking, source sample timeline, sequence, stream ID, unit
  count, payload length, and CRC32;
- `S2ReplaySource`, which rejects URL-like sources, non-`.iq` paths, devices, and
  malformed frame lengths;
- executable budget formulas used by this document.

`lab/tests/test_data_plane.py` checks the budget values, header fail-closed behavior,
chunk timeline/CRC behavior, and rejection of nonlocal or malformed inputs.

This contract is intentionally not wired into `tinkerglass/mods/vista_v1_rx`. That
module continues to report that live RF is disabled.
