# Offline DSP lab

The `v1lab` package analyzes local capture files. The data-plane module is intentionally
**replay-only**: it has no USB, device, network, tuning, transmit, or radio-control backend.

Run the tests from this directory:

```sh
PYTHONPATH=.. ../.venv/bin/python -m pytest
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
