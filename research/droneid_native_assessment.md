# Public DroneID-native assessment for Vista/Pigeon research

## Source reviewed

- Repository: `Skeletoskull/droneid-native`
- Commit: `46af0e21ae40800eb0f49a17d58c59e518caac50`
- License: AGPL-3.0

The source was inspected read-only. No prebuilt DLL or decoder was run against
project captures.

## What it is

`droneid-native` decodes DJI DroneID / OcuSync 2 broadcast telemetry, not
Vista/Pigeon video. Its documented fixed frame model is:

```text
15.36 MS/s, 1024 FFT, 15 kHz spacing
601 active tones including DC
8 or 9 OFDM symbols
ZC roots 600 / 147
QPSK only
fixed Gold seed and frame mapping
K=1408 LTE turbo block
7200 transmitted coded bits
91-byte DUML payload with CRC-16
```

None of those frame-specific constants are evidence for Vista, whose clean
active-link evidence is 30.72 MS/s, 2048 FFT, normal CP, a slot-symbol-3
reference, a 1092-element reference basis, class-2 likely 64-QAM, and a
variable CP-side bulk contract.

## Reusable technical ideas

The repository provides well-separated, testable examples of:

- CP autocorrelation and fractional/integer CFO staging;
- coarse-to-fine timing search rather than an exhaustive grid;
- Zadoff-Chu correlation and channel-estimation scaffolding;
- soft QPSK LLR construction with a stated sign convention;
- the LTE 32-column rate-matching permutation;
- terminated 8-state LTE constituent trellis and max-log-MAP turbo loop;
- CRC-gated hypothesis selection;
- unit and end-to-end tests for a decoder pipeline.

These are useful references for validating independently implemented Pigeon
components once Pigeon supplies the required parameters.

## Explicit non-reuse boundary

Do not copy DroneID constants or protocol logic into the Pigeon receiver:

```text
ZC roots/positions
Gold seed or c_init
symbol count / CP schedule
active bins / burst detector limits
QPSK mapping
K/E/rate-matching start point
CRC16 layout
DUML payload parser
```

The public implementation's `turbo_decode.c` is specialized to DroneID
`K=1408`, QPP `(f1,f2)=(43,88)`, fixed rate-matching offset, and a 91-byte
CRC-16 payload. Pigeon needs a general code-block implementation driven by its
own recovered TBS, QPP entry, E_r, RV, N_cb, filler map, CRC placement, and
scrambling contract.

Likewise, its channel estimate averages two known DroneID ZC symbols. The
current Pigeon reference model does not yet establish two such symbols or a
known transmitted sequence.

## License boundary

The public project is AGPL-3.0. The FreeFPV root project is GPL-3.0 with a
separately AGPL-licensed Tinkerglass module. Do not copy DroneID-native source
into GPL-only project components without deliberately resolving the combined
work's license. Treat it as a behavioral reference and independently implement
only facts verified by project tests and Pigeon evidence.

## Practical next use

After the CP/RLC trace establishes a valid Pigeon transport block and the clean
IQ work establishes coding-ready LLRs, use DroneID-native as a differential
reference for:

```text
LLR sign convention
QPP/turbo trellis termination
sub-block interleaver implementation
CRC-gated decoder test harness design
```

Before that point, it cannot accelerate direct Vista RF video decoding beyond
code-architecture and test-method inspiration.
