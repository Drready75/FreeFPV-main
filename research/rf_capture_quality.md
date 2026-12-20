# RF capture quality and hidden Sparrow2 clipping

## Scope

This audit checks the raw integer sample codes before using a capture for
constellation, PAPR, inverse-DFT, or LLR experiments. It is offline and does not
access either device.

The Sparrow2 files store two complex lanes per 8-byte frame:

```text
[ANT2 int16 I,Q][ANT3 int16 I,Q]
```

Although the container uses `int16`, every active lane in the current RF
captures is bounded to `[-2047, 2047]`. A large count discontinuity at exactly
`abs(sample) == 2047` proves endpoint clipping rather than an ordinary smooth
quantized distribution.

The reproducible checker is:

```sh
PYTHONPATH=.:lab .venv/bin/python -m v1lab.capture_quality CAPTURE.iq --lanes 0,1
```

## Result

The center control and simultaneous pair used by the dual-antenna QAM screen
are hard-clipped:

| Capture/lane | Exact-rail scalar components | Near rail (`abs>=2000`) | Rail pile-up over adjacent codes | Mean rail components per 2048-sample FFT |
|---|---:|---:|---:|---:|
| center ANT2 | 0.6989% | 1.1475% | 85.4x | 28.62 |
| pair ANT2 | 1.0068% | 1.5097% | 104.4x | 41.24 |
| pair ANT3 | 0.5875% | 0.9323% | 87.0x | 24.06 |

The rail code is not merely the largest naturally observed sample. For the
center ANT2 capture, code magnitude 2047 occurs 2,290 times while magnitudes
2032 through 2046 average 26.8 occurrences. The pair has the same discontinuity
on both independently packed antenna lanes.

All historical 2584/Bw5 capture sets show some rail pile-up. The least affected
old file was `vista_mcs22/s_09.iq` at 0.0122% rail components, or an average
0.50 rail components per FFT.

## Guarded gain result on an active Vista link

The latest OpenDJI receive-only hook added stock-word-validated manual gain and
search-hold controls for fw1600 `za530_pro`. During a V1 telemetry bracket with
`sync=1`, `DlFreq=2584`, `DlBw=5`, MCS 22, and non-rising `dschErr`, gain steps
18, 16, 12, 8, and 1 were tested.

Rare active peaks still clipped some captures at gains 18 through 8 even when a
short scan appeared below 2047. Gain 1 produced selected clean files:

| Capture/lane | Rail fraction | Rails/FFT | RMS |
|---|---:|---:|---:|
| RX0 reference | 0 | 0 | 261.9 |
| RX0+ANT2 pair lane 0 | 0 | 0 | 374.4 |
| RX0+ANT2 pair lane 1 | 0.0003% | 0.01 | 371.5 |
| held-out pair `02`, both lanes | 0 | 0 | 282.5 / 277.2 |
| held-out pair `08`, both lanes | 0 | 0 | 332.8 / 327.9 |

The selected pair mask was `0x05` (RX0+ANT2), chosen from a four-single/six-pair
survey with measured correlation `0.922`. These files remove clipping as the
main explanation for current reference and phase-structure results.


## Interpretation

Hard clipping is nonlinear in time. One clipped time sample contributes error
to every FFT bin, so the percentages above understate the impact on the
frequency grid. The prior dual-antenna result remains valid as a statement
about those bytes: no tested constellation separated from both nulls. It is no
longer strong evidence against those waveform or modulation families because
the input to the demodulator was already nonlinear.

Reference-family correlation can survive this level of clipping because it
integrates broad phase structure. Accurate QAM decisions and coding-ready LLRs
are much less tolerant. Raw-envelope PAPR and kurtosis from the clipped files
must not be used to choose OFDM versus DFT-spread OFDM; clipping itself lowers
both statistics.

`lab/v1lab/dual_antenna_demod.py` now prints the quality audit first and labels
a negative result as capture-limited when a rail pile-up is present.

## Next receive-only work

The gain-ladder prerequisite is complete. Continue with the accepted gain-1
RX0+ANT2 dataset:

1. Improve channel/reference estimation; raw held-out prediction NRMSE is still
   about `0.74`.
2. Preserve the frozen direct-frequency `M=1092,+12,u=13,v=1,q=492` reference
   when evaluating new channel models.
3. Require any constellation result to beat both phase and polar matched nulls;
   class-2/64-QAM currently does not.
4. Keep gain 1, search-hold, V1 telemetry bracketing, and the raw rail gate for
   future captures. A short scan peak alone is not sufficient to rule out rare
   clipping.
5. Restore stock gain/search state and digital mode after every live run.

The capture procedure does not change the Vista, V1 receiver, pairing state,
transmitter power, or persistent G3 storage.
