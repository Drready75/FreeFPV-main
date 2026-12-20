# Public OcuSync receiver assessment for Vista/Pigeon

## Sources reviewed

- `huangjiansheng321-cloud/dji-drone-ocusync-research`
- commit `d44f4809b4f2adeee1c49c6aceb9db6817dc97fd`
- O3 `Air2S_decode.m` SHA-256
  `a539ecc37412c470c9fad0f0b50b386a5b864723db95ba9d9dadbd083b041a8d`
- O4 `Air3S_decode.m` SHA-256
  `f4bd000eed955b99edc3e5a51666449c081ecb7eb1067af6ff0fa9bf6c663387`
- O4+ `Mini5Pro_decode.m` SHA-256
  `9c642d30a8252c3401fb080cf9ae6ef1622317d51139a7ea19b4e52bdeeed877`

This review concerns public scripts and their supplied controlled-environment
IQ data. No script or supplied binary was executed against project captures.

## Direct applicability

The public O3 Air 2S script shares broad numerology with the Vista working
model:

```text
30.72 MS/s, 2048 FFT, 15 kHz spacing, normal CP
```

That is useful corroboration for methods, not protocol identity. Its PHY model
is different:

```text
1201 active tones including DC
601-element ZC on even and odd combs
adjacent-subcarrier two-stream SFBC/Alamouti solve
```

Current Vista/Pigeon evidence instead has:

```text
firmware grid: 4 x 1096 int8 values
clean reference basis: M=1092, offset +12, u=13, v=1, q=492
reference symbol: slot-symbol 3
clean data phase statistic: broad DFT-like structure near M=1356
```

No public script establishes that the Pigeon signal uses 601/1201 tones, the
Air 2S dual-comb reference, or its adjacent-subcarrier SFBC model.

The O4 Air 3S script is farther away: it uses 1024 FFT, 30 kHz spacing,
601 tones, a sample-specific fixed Gold seed, and named Gold-anchor positions.
The O4+ Mini 5 Pro script shares 2048/15 kHz but assumes 1201 tones, root 232,
and a 27-symbol burst with five ZC anchors. Those constants conflict with the
current Pigeon evidence and must not be imported.

## Useful methods to adapt and test

1. **Residual CFO per coherent reference group.** The O3 script estimates CP
   phase over each burst before channel fitting. Pigeon tests currently use
   fitted per-capture CFO but can test per-reference-group residual correction.

2. **Impulse-domain channel denoising.** O3 and O4 retain a short channel
   impulse response before transforming back. The current Pigeon fixed-window
   sweep found raw channel estimates best, but the public approach motivates a
   causal/delay-support-selected model rather than more arbitrary widths.

3. **Time interpolation only from independently verified anchors.** O4 treats
   Gold-pilot anchors as usable only after a transition agreement threshold,
   then interpolates channel estimates in time and frequency. The corresponding
   Pigeon test must first identify a repeatable pilot class. It must not use
   self-decided QAM points as anchors.

4. **Explicit SFBC model selection.** O3 exposes an adjacent-subcarrier SFBC
   solve. We can test that model against Pigeon data as one hypothesis, but only
   with a held-out prediction and matched null. Two G3 receive antennas are
   receive diversity, not evidence of two Pigeon transmit streams.

5. **Decision-directed correction is diagnostic only.** O4 uses two complex
   scalar decision-directed refinements after Gold anchors. This can measure
   whether a candidate channel has local residual gain/phase error. It cannot
   be used to declare a constellation or produce LLRs unless it beats matched
   phase and polar nulls on held-out data.

## Explicitly unavailable from the public scripts

All three scripts disclaim the remaining stages that block this project:

```text
Pigeon reference generator/root derivation
resource allocation and pilot positions
64-QAM bit labeling
payload descrambler seed/formula
interleaving and rate recovery
Turbo/FEC execution and CRC placement
HARQ behavior
AES/encryption boundary
transport/media framing and decrypted video
```

The O3 script explicitly removed CRC24, Gold descrambling, Turbo, payload, and
HEX output. O4 and O4+ label 64-QAM values as geometric decisions rather than
proven coded-bit labels. These are the same boundary conditions enforced by
this repository.

## Assessment of o-gs/dji-firmware-tools

Local checkout `ref/dji-firmware-tools` at commit
`962a13c13c202f38ce3ca63f752c6db81429ed60` has useful generic tools:

- `arm_bin2elf.py` can wrap ARM binary images with sections for conventional
  disassemblers;
- IM*H/xV4 tooling provides format-reading examples;
- historical ARM map/IDC files demonstrate how version-matched maps can be
  imported.

It has no `wm150`, Pigeon, Sparrow2, X1643, or XC4500 symbol set, no CEVA
instruction decoder, and no relevant rate-recovery or RF implementation. The
project already uses direct Capstone analysis with known load addresses, so
`arm_bin2elf.py` is a convenience for Ghidra/IDA navigation rather than an
unlock.

## Next implementation experiment

Add a leakage-controlled Pigeon channel-model comparison:

```text
A. raw per-reference SISO channel (current baseline)
B. delay-support channel chosen only on held-out reference rows
C. common-delay-support channel across the two G3 receive chains
D. adjacent-subcarrier SFBC hypothesis, only if held-out data prediction
   improves over A and matched nulls
```

Use the frozen clean reference basis `M=1092,+12,u=13,v=1,q=492`. Do not use
O3/O4/O4+ roots, tones, Gold seeds, pilot positions, or QAM labels as Pigeon
facts.
