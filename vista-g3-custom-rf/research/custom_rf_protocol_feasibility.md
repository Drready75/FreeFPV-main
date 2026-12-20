# Host-only custom RF protocol feasibility

## Scope and safety boundary

This work tests whether a small access-unit protocol and OFDM baseband can be represented coherently in a deterministic host simulation. It does not establish interoperability with Vista, G3, or any other radio. The package under `lab/v1lab/custom_rf/` imports only Python data/math modules and NumPy. It has no device API, network API, radio-control path, hardware sink, or transmitter backend.

Every transmit request reaches a fixed interlock response:

```text
allowed = false
reason = DENY_NO_TX_BACKEND
```

No runtime setting in this package can change that result. This interlock is a
package policy marker and regression-test target, not an authorization boundary
or security capability. Its safety property comes from the reviewed absence of
any device, network, sink, or transmit backend. A future backend must not treat
`request_transmit` as containment or access control.

The operator has specified stock **power level 1** for the future Faraday-room
one-shot beacon and identifies it as 25 mW. The package records:

```text
REQUESTED_STOCK_POWER_LEVEL = 1
REQUESTED_MAX_TX_POWER_MW = 25.0
REQUESTED_POWER_LABEL = "nominal-25mW-unverified"
```

These values remain data only and do not enable transmission. No Vista profile,
gain, or register value may be represented as measured 25 mW until device
telemetry or a calibrated conducted-power measurement verifies the mapping.
Antenna gain and cable loss must be accounted for separately before making any
EIRP statement.

## CRF1 framing hypothesis

CRF1 is a simulation format, not a recovered over-the-air format. Each packet starts with a fixed little-endian header and carries either one data shard or one XOR parity shard. The header binds these fields:

- magic `CRF1`, version, known flags, and exact header size;
- stream and access-unit identifiers;
- access-unit size, shard size, and data-shard count;
- data-shard index or the reserved parity index;
- parity group size, aligned group start, and exact group count;
- access-unit CRC32 and packet CRC32.

The packet CRC32 covers the complete header with its CRC field zeroed plus the payload. The access-unit CRC32 covers the original access unit. Parsing reads only the 48-byte fixed header first, validates all allocation-driving metadata and the exact declared packet length, and only then computes CRC over the bounded payload. It rejects unknown flags, nonzero reserved fields, trailing or missing payload bytes, inconsistent ranges, malformed final-shard lengths, and either CRC mismatch.

Hard protocol maxima are independent of caller-selected reassembly settings:

- 65,584 raw packet bytes, including the fixed header;
- 65,536 bytes per shard;
- 4,096 data shards per access unit;
- 8 MiB per access unit;
- 8,192 retained data/parity shard objects per reassembler.

The fragmenter emits one parity shard for each group. A parity payload is the bytewise XOR of the group's data shards after zero-padding the final short shard. Reassembly can recover a group only when exactly one data shard is absent and that group's parity shard is present. Zero missing shards need no recovery. Two or more missing shards remain incomplete. The AU CRC protects against a coherent set of individually valid packets that reconstructs the wrong AU.

`AccessUnitReassembler` enforces caller-selected limits for:

- concurrent incomplete access units;
- bytes in one access unit;
- total buffered data and parity bytes;
- total retained data and parity shard objects.

It never evicts an older access unit to admit a new one. It rejects the packet that would exceed a limit. A caller that declares an incomplete AU stale can release it deterministically with `cancel(stream_id, au_id)`, while `reset()` clears all bounded incomplete and completed state. The package does not infer wall-clock expiry because the simulator has no scheduler or timing source; the embedding simulation owns that timeout decision.

## OFDM simulation hypothesis

`OfdmProfile` makes the sample rate, FFT size, cyclic-prefix schedule, and active-subcarrier count explicit. Active carriers are symmetric around DC and exclude DC. `ofdm_modulate` returns a NumPy array of simulated complex baseband samples; it does not emit samples, control a device, or represent a transmit action. The mathematical transform uses a unitary FFT scale, and the demodulator requires an explicit symbol count and optional known start sample.

The profile named `simulation-hypothesis-30m72-2048` uses:

- 30.72 MSPS;
- a 2048-point FFT;
- cyclic prefixes of 160 samples followed by six 144-sample prefixes;
- 1200 active subcarriers.

Those values are only a convenient simulation hypothesis. They are not evidence about a target implementation. `fast-test-64` uses a 64-point FFT, 16-sample prefix, 48 active carriers, and 960 kSPS so unit tests stay small.

The throughput calculator uses:

```text
symbols/s = sample_rate / (FFT_size + mean(CP_samples))
gross bit/s = data_subcarriers * modulation_bits * symbols/s
net bit/s = gross bit/s * code_rate * framing_efficiency
```

Pilot carriers are removed explicitly from the active-carrier count. Coding and framing factors must each be in `(0, 1]`. The estimate omits parity, access-unit packet headers, synchronization, channel estimation, retransmission, and any RF implementation loss unless the caller accounts for them in framing efficiency.

## Constellations and channel helpers

The simulation includes deterministic hard-decision mapping and demapping for BPSK, QPSK, 16-QAM, and 64-QAM. Square QAM uses Gray-coded axis labels and average-power normalization. Clean OFDM loops recover the active constellation points to floating-point tolerance.

Channel helpers provide seeded complex AWGN at a requested measured signal-to-noise ratio, deterministic carrier-frequency rotation in hertz, and positive or negative sample timing offsets. They remain isolated array transforms and have no sample sink.

## CRB1 fast burst format

`burst.py` adds an explicit host-only burst around `fast-test-64`. CRB1 currently rejects every other profile rather than inferring unsupported numerology. One burst contains, in order:

1. a 128-sample known BPSK synchronization preamble made from two identical 64-sample halves;
2. one known OFDM BPSK training symbol on all 48 active carriers;
3. four OFDM PHY-header symbols;
4. the declared number of BPSK payload OFDM symbols.

Each header and payload symbol uses eight fixed pilot positions and 40 data positions. Pilot values vary deterministically by symbol index. The 16-byte big-endian PHY header binds magic, version, BPSK modulation, payload byte length, payload symbol count, payload CRC32, and header CRC32. The header CRC covers every header field before the CRC. Zero padding in both header and payload symbols is checked during decoding.

The receiver performs a normalized repeated-half search and known-preamble correlation to acquire integer timing. The repeated halves provide the coarse CFO estimate:

```text
CFO_hz = angle(sum(conj(first_half) * second_half)) * sample_rate / (2*pi*half_samples)
```

It corrects CFO across the capture, demodulates the known training symbol, forms a per-active-carrier channel estimate, equalizes every later symbol, and uses pilots for per-symbol common-phase correction. It returns payload bytes only after all structural checks and both CRCs pass. It rejects low synchronization, preamble, training, or pilot correlation; ambiguous/out-of-range CFO; unsupported header values; inconsistent lengths; nonzero padding; truncation; singular channel estimates; oversized captures; and either CRC mismatch. No partial payload is returned.

### Deterministic beacon measurement

The focused test sends a 32-byte `0xA5` repeated BPSK beacon through deterministic CFO, integer timing delay, and complex AWGN. A 32-packet sweep uses 10 dB measured SNR, CFO values from -4.5 kHz through +4.5 kHz, timing delays from 0 through 40 samples, and seeds 1000 through 1031.

| Measurement | Result |
|---|---:|
| packets | 32 |
| maximum absolute timing error | 0 samples |
| coarse CFO RMSE | 68.907344 Hz |
| maximum absolute CFO error | 166.130651 Hz |
| decoded bit errors | 0 / 8192 |
| BER | 0.0 |
| PER | 0.0 |

These deterministic points show that the small simulator acquires and decodes this bounded test set. They are not sensitivity, fading-channel, coding-gain, RF, or interoperability measurements.

## Vista hardware gate

Static Vista/Pigeon transmitter findings are maintained in
`research/vista_custom_tx_static.md`. The stock `MAC_MEDIA_TX` route is now a
stronger near-term candidate than raw TXDFE injection because it preserves the
existing Pigeon coding and RF chain. Raw custom-waveform work remains blocked on
the CEVA TX descriptor, source-buffer, trigger, completion, disable, and power
calibration contracts.

## Feasibility result

The host-only model is sufficient to test framing invariants, one-erasure parity behavior, idealized throughput arithmetic, constellation decisions, clean OFDM recovery, and a strict small-profile burst receiver under deterministic AWGN, CFO, and integer timing offsets. The burst path now demonstrates repeated-half timing/CFO acquisition, known-symbol channel estimation, pilot-aided equalization, and CRC-gated packet acceptance in that scope.

It is not sufficient to claim an RF link, target compatibility, spectrum compliance, multipath performance, real-time performance, or transmit feasibility. It does not model fading, phase noise, clipping, quantization, power amplification, antennas, or regulatory constraints. Any future hardware or transmit work would require a separate design and capability boundary; it must not be added behind the current API. `request_transmit` remains an unconditional `DENY_NO_TX_BACKEND` response.
