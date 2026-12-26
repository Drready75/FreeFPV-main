# Offline DSP lab

The `v1lab` package analyzes local capture files. The data-plane module is intentionally
**replay-only**: it has no USB, device, network, tuning, transmit, or radio-control backend.

Run the tests from this directory:

```sh
PYTHONPATH=.. ../.venv/bin/python -m pytest
```

## Standalone VistaRX application

`vistarx` runs as a separate native process on the host or the G3 application processor. It does not use the selected DJI aircraft profile. The executable has two modes:

- `replay` takes one saved upper-offset capture or one validated compact grant file. It verifies transports, compares equal payloads byte for byte, and assembles channel-1 fragments. It reports sample positions and integrity results. It does not put media bytes on standard output.
- `live` feeds the platform ring source through the ring-follow producer and the consumer/decoder, one 8 ms span at a time (a 1 ms span admits only an offset-0 grant). The host build has no source and returns `no_internal_source` (exit 3). The G3 build links `vista_rx_live_source_g3.c`: it opens usbfs interface 10 (`2ca3:1020`), sends `CMD_IQ_STREAM_RAW` and copies the stream into an 8 MiB local ring. `--spans N` stops after N spans; `VISTARX_ANT` (hex) / `VISTARX_BW` / `VISTARX_TAP` override the stream parameters; `VISTARX_LANE` (0/1) and `VISTARX_PILOT` (1 = second slot, default; 0 = first) select the consumer lane and pilot. `live_complete` reports `complete`, `loss`, `truncated`, `grants`, `loss_flags`, `verified_transports`, `producer_overflows` and `producer_dropped`; `g3 source:` stderr lines report the open/stream/read outcome. USB sustains ~25.5 MB/s vs 245.76 MB/s raw (streamraw measured ~14–16 MB/s), so this validates the chain and measures throughput only — as of 2026-12-26 no live transport has verified (`grants` 0). This executable does not install an aircraft-menu entry.

The [native decoder API](native/vista_rx_decoder.h) connects the bounded sample queue to the same transport decoder as file replay. It retains the original source stamp for each accepted grant. Transport callbacks start only after the entire source interval passes its continuity checks. The [physical G3 check](../work/vistarx-standalone-3tzk71_1/final-g3.json) exercised the final executable with a non-video calibration.

From the repository root:

```sh
make -C lab/native vistarx-host vistarx-g3 test-frame
work/native-vista/vistarx_host replay work/g3-upper8-k5565lmp/02.iq
```

The default input is paired S2 I/Q, lane 0, with the second-slot pilot. Use `--g3rx` for indexed raw replay or `--packed` for compact G3RX replay. Each run uses a single file. File coordinates do not certify physical continuity. The genuine `02.iq` regression contains four verified transmissions, three distinct payloads, and one complete protected record. It produces no clear frame.

For a known-clear regression, `replay --verify-frame FIRST LAST REF_DIR FILE` checks one inclusive sequence range across a possible rollover. `REF_DIR` contains independently known clear MAC record bodies named by decimal sequence, for example `321.bin`. Each file must match the complete reassembled record byte for byte. The frame checker then verifies the normal V1 record prefixes, order, trailer length and byte sum. All candidate frame bytes come from the receiver. This check establishes encoded frame integrity, not successful video decode or eyepiece output.

With `--verify-frame`, add `--output-annexb NEW_FILE` to publish the verified access unit for a local decoder. The command requires a new output path. The host regression decodes this file and checks its pixels against a generated lossless test pattern. No clear reference exists for the protected Vista camera record.

### Install and run the command on Goggles 3

VistaRX is a native command-line program. Use the Mac Terminal to run it on the goggles. The G3 build does not need an APK installer, a modem profile change, or a firmware flash. It does not start at boot or add a menu item. Leave the Vista and V1 off for these examples.

1. Open a terminal in the repository root. Both executables are already in `work/native-vista/` on the development Mac. To rebuild them, use:

   ```sh
   make -C lab/native vistarx-host vistarx-g3
   ```

   The G3 target requires the Android NDK. If it is outside `/opt/homebrew/share/android-ndk`, pass `NDK=/path/to/your/ndk` to `make`.

2. Connect the G3 with its authorized ADB connection. Use the G3 as the only USB ADB device for the `-d` commands below.

   ```sh
   adb devices -l
   adb -d shell getprop ro.product.device
   ```

   The expected product is `e3t_zv902`.

3. Copy the Android executable to a fresh temporary directory. Keep this terminal open for the remaining commands. `RX` stores the directory on the goggles.

   ```sh
   RX=$(adb -d shell mktemp -d /data/local/tmp/vistarx.XXXXXXXX | tr -d '\r')
   adb -d push work/native-vista/vistarx_g3 "${RX:?}/vistarx"
   adb -d shell chmod 755 "${RX:?}/vistarx"
   echo "$RX"
   ```

4. Run the local non-video calibration. Only the G3 executes the decoder in this example. ADB transfers the calibration file and returns text results.

   ```sh
   adb -d push work/vistarx-standalone-3tzk71_1/nonvideo-control.g3rx "${RX:?}/cal.g3rx"
   adb -d shell "${RX:?}/vistarx" replay --packed "$RX/cal.g3rx"
   ```

   Expect one `verified_transport` of 4,347 bytes, `block_mask:63`, `crc24a:true`, and `payload_crc32:"0efb2cbb"`. The final summary gives `verified_transports:1` and `clear_frames:0`. The calibration contains text on channel 0.

5. Check the current live status:

   ```sh
   adb -d shell "${RX:?}/vistarx" live
   ```

   `no_internal_source` and exit code 3 mean there is no connected radio sample provider. This result is expected after a successful installation.

6. To remove this copy, delete the two files from step 3 and step 4. Then remove the empty directory.

   ```sh
   adb -d shell rm "${RX:?}/vistarx" "$RX/cal.g3rx"
   adb -d shell rmdir "${RX:?}"
   ```

## S2 selected-bin replay exporter

`v1lab.data_plane.S2SelectedBinExporter` reads a regular local `.iq` file through
`S2ReplaySource` and emits one `ReplayChunk` for each complete OFDM symbol. It uses:

- Sparrow2 frames containing two little-endian `int16` I/Q lanes per source sample;
- a 2048-point FFT;
- the normal-CP schedule `160, 144, 144, 144, 144, 144, 144` samples per slot;
- a caller-supplied slot-start sample index;
- explicit FFT-shifted bin indices in the range 0 through 2047, with DC at 1024;
- lane 0 or lane 1;
- interleaved little-endian `ci16` or `ci8` output.

The exporter does not detect timing, apply CFO correction, select an allocation, identify
DMRS, or infer radio parameters. The caller must supply the slot boundary and exact bin
list. Bin order is preserved and is part of the stream configuration; indices are not
repeated in each payload. Empty, duplicate, non-integral, or out-of-range bins and unknown
lanes or quantization formats raise `ValueError` before the capture is read.

```python
from pathlib import Path

from v1lab.data_plane import S2ReplaySource, S2SelectedBinExporter

source = S2ReplaySource(Path("../captures/example.iq"))
exporter = S2SelectedBinExporter(
    source,
    slot_start_sample=0,       # known CP start of symbol 0 in a slot
    lane=0,                    # 0 or 1
    bins=[900, 1024, 1148],    # explicit FFT-shifted indices, caller order
    quantization="ci16",       # "ci16" or "ci8"
)

with Path("selected-bins.g3rx").open("wb") as output:
    for record in exporter.records():
        record.validate()
        output.write(record.header.pack())
        output.write(record.payload)
```

Each complete-symbol record has:

- `REPLAY | CRC_VALID` flags;
- a monotonically increasing sequence starting at zero;
- `sample_index` equal to that symbol's CP start on the original S2 sample timeline;
- `stream_id` equal to the selected lane;
- `unit_count` equal to the number of selected bins;
- a CRC32 over the payload.

The FFT is divided by 2048. Real and imaginary components are then rounded to the nearest
integer and saturated as signed Q1.15 (`ci16`, scale 32768) or Q1.7 (`ci8`, scale 128).
Payload values are interleaved I, Q in the configured bin order.

If EOF occurs after a symbol's CP has started but before its 2048 FFT samples are complete,
the exporter emits one final metadata-only record for that symbol. The record has
`REPLAY | CRC_VALID | DISCONTINUITY`, zero units, an empty payload, and the CRC32 of the
empty payload. If EOF lands exactly between symbols, no discontinuity record is needed.

The record format remains replay-only. Do not add a live source behind this class or use it
to issue USB, tuning, pairing, memory-write, or radio commands.
