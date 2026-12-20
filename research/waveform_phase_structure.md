# Clipping-matched waveform phase-structure screen

## Question

Do Vista data rows behave like independent frequency-domain OFDM symbols, or
do they contain cross-subcarrier phase structure consistent with DFT spreading?

The earlier dual-antenna constellation screen tested inverse DFT only over its
narrow reference-fit width (`M=1068`). The raw audit later showed that its IQ
was heavily clipped. A lower PAPR or envelope fourth moment alone is therefore
not evidence for DFT spreading because clipping lowers both.

## Test

`lab/v1lab/waveform_screen.py` uses this per-row statistic:

1. Synchronize to the established 2048-FFT, normal-CP grid.
2. Exclude the independently selected repeated-reference row class.
3. Extract one declared centered allocation and apply a unitary inverse DFT.
4. Measure normalized complex-envelope fourth moment (kurtosis). Lower values
   indicate stronger phase organization across subcarriers.
5. Build a matched null from the same full-grid row: preserve every bin
   magnitude, randomize all bin phases, inverse FFT to corrected time, rotate
   back to the original ADC I/Q coordinates, clip real and imaginary components
   to the observed Sparrow2 ±2047 rails, remove the same fractional-CFO
   rotation, FFT back to the grid, then apply the same allocation inverse DFT
   and statistic.

The null therefore includes the first-order effect that hard clipping has on
an independent-phase waveform. It does not repair the observed capture.

Synthetic tests distinguish DFT-spread QPSK from direct OFDM and verify that
clipping is applied inside every randomized trial.

## Training selection

Ten `rosetta1` captures were used as the training set. Offset was fixed at zero
and five widths were declared before scoring:

| M | Observed | Clipping-matched null median | Null minus observed | Empirical p (64 trials) |
|---:|---:|---:|---:|---:|
| 1068 | 1.778606 | 1.881242 | 0.102637 | 0.015385 |
| 1092 | 1.766066 | 1.879641 | 0.113575 | 0.015385 |
| 1200 | 1.722957 | 1.871035 | 0.148077 | 0.015385 |
| 1356 | 1.676039 | 1.861736 | 0.185696 | 0.015385 |
| 1440 | 1.670969 | 1.858521 | 0.187552 | 0.015385 |

`M=1440` had the largest training effect, narrowly above `M=1356`, and was
frozen before the held-out run. This selection was among widths with the center
offset fixed at zero.

A later diagnostic scanned offsets `-48,-24,0,+24,+48` for `M=1356/1440`.
Training favored `M=1440, offset=-48` (effect `0.209206`), but its held-out
effect was `0.235690`, slightly below the already-frozen centered result's
`0.238511`. The offset preference therefore did not transfer and is not an
allocation estimate.

## Held-out result

Twelve separate `vista_mcs22` captures gave:

```text
frozen M=1440, offset=0
observed median:                 1.671337
clipping-matched null median:    1.909848
clipping-matched null p05:       1.904006
null minus observed:             0.238511
empirical p, 256 trials:         0.003891
```

The least-clipped individual saved capture, `s_09.iq`, also separates at
`M=1440`: observed `1.721849`, null median `1.948682`, with only 0.0122% exact
rail components. This reduces, but does not eliminate, concern that the result
is caused solely by the most heavily clipped files.

Generated reports are retained under ignored `work/`:

```text
waveform_screen_rosetta1.txt
waveform_screen_rosetta1_offset_scan.txt
waveform_screen_vista_mcs22.txt
waveform_screen_vista_mcs22_frozen1440.txt
waveform_screen_vista_mcs22_frozen1440_m48.txt
waveform_screen_s09.txt
```

## Interpretation

The frozen held-out result rejects independent random subcarrier phases under
the clipping-matched null. It supports a real cross-subcarrier phase constraint
in Vista data symbols. DFT spreading is a strong candidate because it matches
the customized-LTE/PUSCH-like evidence and because the effect grows as the
candidate width expands from 1068 toward 1356--1440.

This does **not** establish:

- stock LTE SC-FDMA;
- `M=1440` as the exact allocation or DFT size;
- localized versus interleaved mapping;
- QPSK, 16-QAM, or 64-QAM;
- a valid channel/reference estimate;
- coding-ready LLRs.

Transmitter windowing, another deterministic precoder, or unmodeled nonlinear
behavior could also impose phase structure. The width curve is broad near
1356--1440, so selecting the largest tested effect is not an exact-boundary
measurement.

Later plaintext L1C analysis found a separate four-lane int8 grid with exactly
1096 elements per lane feeding DSP job `0xc493`. That exact code constant is
stronger resource-length evidence than this statistical width curve, although
the grid may contain channel/power features rather than QAM. A bounded
`M=1096` offset scan on `rosetta1` selected offset `+12`; the frozen held-out
`vista_mcs22` result was observed `1.777774` versus clipping-matched null p05
`1.912445` (`p=0.003891`, 256 trials). This independently preserves the
cross-subcarrier phase result at the firmware-derived width and the same
`+12` offset favored by the earlier reference fit. Standard root-family
compactness is nevertheless much weaker at 1096 (~`0.125`) than at 1092/+12
(~`0.209`). The four-element difference may represent special grid entries
outside a 1092-element reference/resource region.

## Unclipped active-link validation

A later guarded gain sweep captured an active Vista/V1 link bracketed by:

```text
sync=1, DlFreq=2584, DlBw=5, DlMCS=22, dschErr non-rising
```

The selected RX0+ANT2 pair used manual gain 1. Clean held-out files had zero
exact rail components on both lanes. A training scan over the earlier broad
region selected `M=1356, offset=-16`. That exact hypothesis was frozen and
applied to three independent clean pair captures:

```text
observed:          1.964041
null median:       1.976498
null p05:          1.966466
effect:            0.012457
empirical p:       0.038911  (256 trials)
```

The effect is much smaller than in the clipped historical dataset but remains
on held-out rail-free data. This strengthens the conclusion that
cross-subcarrier phase structure is real while weakening any claim that the
historical effect size or `M=1440` width was intrinsic. `M=1356` is still a
statistical transform hypothesis, not an exact allocation boundary.


Consequently the stronger 1356--1440 effect should still be read only as
phase-structure evidence, not as a likely allocation width. Future tests should
start from the 1096-element contract and determine its DC/guard/control layout.

## Consequence for the next experiment

The prior inverse-DFT constellation failure used both a clipped pair and the
narrow `M=1068` reference-fit width. It must not be treated as a rejection of a
wider DFT-spread data allocation.

After an unclipped gain-controlled pair is available:

1. Freeze the synchronization and repeated-reference class independently.
2. Repeat the clipping-matched width/offset screen on training captures.
3. Freeze one width/offset region and validate it on held-out captures.
4. Test inverse-DFT directions and localized/interleaved mappings over that
   wider region.
5. Apply channel estimation and QAM/null scoring only after the waveform model
   survives the held-out phase-structure test.
