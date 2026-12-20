# Acquisition limit of the G3 IQ commands

No radio was retuned or reset. The Sparrow2 hook stayed unloaded. The 53 existing
`work/g3-vista-*/*.iq` files were hashed and left in place:
`work/iq-baseline-sha256.txt`. Every one of them is 1,310,720 bytes.

## What the source does

On the Goggles 3 build, `IQ_DUMP_DST` is `0x73278000` and `IQ_DUMP_MAX` is
`0x140000` (1,310,720 bytes). The comment places that region in the uncontested
hole under live DMA channel 0 at `0x733c0000`. Adding the two addresses leaves
a 32 KiB margin. The size is the hole, not a slice of a larger free ring.

`run_iq_capture` clamps every request to `IQ_DUMP_MAX`, starts RXDFE DMA into
that one region, waits until the write pointer reaches the end or wraps, then
stops DMA before the USB copy. The copy reads frozen memory. It does not follow
a ring while new samples arrive.

`CMD_IQ_STREAM_RAW` on this build calls that same function and then copies the
frozen buffer out. The ring-follow path is compiled only into the other target.
`CMD_IQ_STREAM_I8` on this build also calls `run_iq_capture` and then narrows
the same int16 snapshot to int8. Its decimation argument is not a continuous
lower-rate converter here, except `decim=0`, which diverts to the FM field
path.

The host file written by `s2_usb3_ctl` is the sample bytes only. The reply
header carries one start tick and a byte count. There is no per-sample counter
in the file.

## What that rules out

| Path | Result |
|---|---|
| Longer raw capture from this command | No. The acquisition buffer and the copy are the same 1.31 MB freeze. |
| Treat `streamraw` as continuous | No, on this build. It is capture-then-drain. |
| Use the int8 command as a CP-preserving decimated stream | No. It is the same snapshot, quantized. |
| Raise the USB read time | No. The samples have already stopped when the copy starts. USB at about 25 MB/s cannot carry full-rate int16 anyway: one antenna is 123 MB/s. |

A 5.3 ms file can still measure prefix coherence inside itself. The files
already measured do that, and they sit next to the noise control. Another file
of this command does not add a second independent section of one continuous
waveform.

## G3 application-side acquisition buffer

The [native handoff](../lab/native/vista_rx_handoff.h) has one producer and one consumer. The producer supplies a stream ID, a block sequence, the first sample index, a clock ID and the first tick. It also supplies cumulative hardware overflow and lost-sample counts. The queue does not derive these fields from the file size, USB completion time, or number of callback invocations.

The 7.5 MiB payload pool holds 983,040 paired sample times: 32 ms at 30.72 MS/s. The 1,024 descriptor limit can reduce the time available with very small blocks. The receiver keeps hardware loss and application queue loss separate. If the queue is full, the producer drops the whole incoming block and increments the handoff counters. The consumer can detect a discontinuity before it uses later samples.

In [three runs on G3 build 38460](../work/g3-handoff-pacing-f31_yi6y/result.json), an on-device test producer offered 1,000 generated blocks of 245,760 bytes at one block per millisecond. The consumer copied all 1,000 blocks in every run. There were no handoff drops. The producer woke at least one millisecond late on 8, 3, and 4 occasions respectively. This measures a paced RAM transfer and scheduling jitter. It excludes RF acquisition, USB transfer, compact demodulation, and video decode. ADB transferred only the test executable and results.

No verified radio publisher feeds this handoff yet. The 32 ms application buffer does not enlarge the physical capture buffer. It can absorb short delays. It cannot correct a sustained processing deficit or establish that an entire new frame fits within its retention time.

On this G3, the [Linux device classes](../work/vistarx-standalone-3tzk71_1/linux-source-classes.json) exposed no IIO device or DVB class. All 20 V4L2 video nodes had the [same E3T camera parent](../work/vistarx-standalone-3tzk71_1/video-device-parents.json). None identified a Sparrow2 sample stream. This check did not open the devices or inspect private driver interfaces.

The [compact receiver](../lab/native/vista_rx_consumer.h) accepts one source interval of 1 to 32 ms. It copies one lane, checks the entire interval, then searches for complete upper-offset grants. Each grant retains its absolute sample index and the original stamp of the block that contains its start. An internal gap or a premature stop produces zero callbacks. A grant across the boundary of two separate search intervals is outside this check.

The [physical G3 control](../work/g3-handoff-pacing-f31_yi6y/consumer-generated.json) used generated data. It exercised the maximum interval, loss, early termination, and reuse of the unconsumed part of a block. It produced zero grants.

The [G3 time measurement](../work/g3-handoff-pacing-f31_yi6y/scan-budget.json) started after all source blocks entered the queue. It included the lane copy and the upper-offset search with the second pilot. The median of three warm runs was 90.0 ms for a 5 ms interval and 693.5 ms for a 32 ms interval. The source contained no grants. The measurement excluded USB, files, error correction, and video decode. This implementation exceeded the live deadline even on this input.

The [standalone VistaRX comparison on the G3](../work/vistarx-standalone-3tzk71_1/device-check.json) used the same generated input and measurement code. The revised full search took **65.9 ms** for 5 ms of samples and **492.5 ms** for 32 ms. The previous build took 90.2 ms and 674.6 ms in the same test. Each median uses six warm measurements. The revised search still exceeds the 5 ms deadline by a factor of 13 before it decodes a transport.

In a separate host file replay, `02.iq` supplied four transmissions at sample offsets 12,121, 42,842, 73,562, and 104,281. All four passed their block and transport CRC checks. The last transmission repeated the first payload. A loss at the last block or truncation by one sample produced zero callbacks for that replay.

## What would count

A separate receive-only recorder that stores complex samples at a stated rate,
with no dropped blocks, for long enough that two disjoint stretches can be
timed separately. The CP detector already distinguishes a synthetic 2048-point
160/144 prefix from noise. It should be run on that recording unchanged.
Demapping stays stopped until that recording exists.
