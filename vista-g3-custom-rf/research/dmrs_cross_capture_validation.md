# Held-out DMRS width, offset, and transform experiment

**Status:** reproducible offline bounded-hypothesis result. This is not a decoder
and does not establish that the transmitted reference is a standard Zadoff--Chu
or LTE PUSCH sequence.

## Question

The earlier compactness result selected a generated PUSCH-style root-family
candidate, but it evaluated fixed centered widths such as 1080 and 1200 on the
same captures used to discuss the hypothesis. This experiment asks:

1. Does a width `M` and translated subcarrier allocation selected on one capture
   set retain its score on a separate capture set?
2. Does the frozen held-out score exceed a phase-randomized null?
3. Is the captured reference better fit by a generated candidate directly on
   frequency bins, or by the same candidate after one additional DFT or IDFT?

## Leakage controls

`lab/v1lab/dmrs_cross_validate.py` separates nuisance estimation, training, and
held-out evaluation:

1. For each capture, all seven normal-CP slot phases are considered. The phase
   with the largest repeated phase-coherence component wins on a broad fixed
   observation band. This step does not use `M`, allocation offset, a generated
   root candidate, or a transform model.
2. Training captures select `M`, subcarrier offset, generated root-family label,
   sign convention, and model.
3. The selected hypothesis is frozen before held-out captures are scored.
4. An independent held-out refit is reported only as a stability diagnostic. It
   does not replace the frozen held-out score.
5. The null preserves every held-out magnitude and independently randomizes
   phase. It scores the one frozen hypothesis rather than rerunning model
   selection.

Scores are medians over rows within each capture and then medians over captures,
so captures with one extra complete OFDM symbol do not receive extra weight.

## Candidate mappings

The allocation is a width-`M` central mapping with one center puncture. The
subcarrier-offset parameter translates both edges and that puncture on the
FFT-shifted grid. This does not test every possible puncture topology, including
a translated allocation with a separately fixed receiver-DC mask.

The broad sweep did not enumerate only `M=1080` or `M=1200`. It tested:

```text
M:       960..1440, step 12       (41 values)
offset:  -48..+48, step 6         (17 values)
mappings per model: 697
```

The three bounded reference models were:

- `frequency`: map the generated candidate directly to the allocation bins;
- `extra-dft`: apply one unitary DFT before mapping;
- `extra-idft`: apply one unitary IDFT before mapping.

All model sequences are RMS-normalized. The transformed magnitude variation is
retained. The extra-transform alternatives are mathematical tests, not claims
about a transmitter stage.

## Fixed split

- Training: all 10 `captures/rosetta1/s_*.iq` files.
- Held out: all 12 `captures/vista_mcs22/s_*.iq` files.
- Compact-channel window: 160 samples.
- Held-out null: 128 phase-randomized trials.

The root-free phase selector recovered repeated classes of 6--7 rows in the
training captures and 4--7 rows in the held-out captures. Its selected offsets
match the recurring reference offsets documented in
`research/pusch_dmrs_phase_search.md`.

## Broad-sweep result

| Model | Training-selected `(M, offset)` | Train median | Frozen held-out median | Held-out null p95 | Empirical p | Independent held-out refit |
|---|---:|---:|---:|---:|---:|---:|
| frequency | `(1092, +12)` | 0.1786 | **0.2091** | 0.1002 | 0.0078 | `(1068, -6)`, 0.2112 |
| extra-dft | `(1356, -18)` | 0.1579 | 0.1673 | 0.0992 | 0.0078 | `(1356, -12)`, 0.1788 |
| extra-idft | `(1440, -6)` | 0.1578 | 0.1692 | 0.1247 | 0.0078 | `(1356, +48)`, 0.1810 |

The minimum attainable empirical p-value with 128 trials is `1/129 = 0.0078`.
The direct frequency model's training-selected mapping ranked 14th of 697 on
held-out score. This supports a broad region rather than an exact allocation.
The extra-IDFT training width and held-out offset reach search boundaries, so
those fitted parameters are truncated by the tested range.

The extra-DFT direction was the stronger transformed alternative on training
captures. On the untouched held-out captures, the paired per-capture difference
was:

```text
median(frequency - extra-dft) = 0.0387
capture bootstrap 95% interval = [0.0345, 0.0424]
```

Within these bounded models, the captured reference is better fit directly in
the frequency domain than after one additional DFT. Both models are above their
matched nulls, so this comparison does not show that transform-related structure
is absent.

## Fine frequency-only diagnostic

A second sweep refined the region selected by the broad **training** result:

```text
M:       1068..1116, step 2
offset:  -12..+36, step 2
```

Training again selected `(1092, +12)`. The independent held-out refit selected
`(1068, -2)`, at the lower width boundary, while the frozen held-out score
remained 0.2091 against null p95 0.1002. The generated family label was `u=20,
v=1`, direct convention for both fits, but the root number necessarily changed
with the candidate prime length.

The exact allocation is therefore **not stable**: `delta_M=-24` and
`delta_offset=-14`. The experiment supports a repeatable broad compactness
region and a stable generated-family label more strongly than it supports one
exact `M` or offset. No downstream code should freeze `M=1080`, `M=1092`,
`M=1200`, or a zero offset from this evidence.

## Reproduction

Broad sweep:

```sh
PYTHONPATH=lab .venv/bin/python -m v1lab.dmrs_cross_validate \
  --train captures/rosetta1 \
  --held-out captures/vista_mcs22 \
  --m-min 960 --m-max 1440 --m-step 12 \
  --offset-min -48 --offset-max 48 --offset-step 6 \
  --null-trials 128
```

Training-directed fine diagnostic:

```sh
PYTHONPATH=lab .venv/bin/python -m v1lab.dmrs_cross_validate \
  --train captures/rosetta1 \
  --held-out captures/vista_mcs22 \
  --models frequency \
  --m-min 1068 --m-max 1116 --m-step 2 \
  --offset-min -12 --offset-max 36 --offset-step 2 \
  --null-trials 128
```

Tests:

```sh
PYTHONPATH=lab .venv/bin/python -m pytest -q \
  lab/tests/test_pusch_dmrs.py \
  lab/tests/test_pusch_phase.py \
  lab/tests/test_dmrs_validate.py \
  lab/tests/test_dmrs_cross_validate.py
```

Raw console reports from this run are retained in:

- `work/dmrs_cross_validate_rosetta1_vs_mcs22.txt`
- `work/dmrs_cross_validate_frequency_refine.txt`

## Interpretation limit

Compactness means that dividing by a generated candidate leaves energy that is
more concentrated in delay than the matched null. A score near 0.21 still leaves
most inferred energy outside the best 160-sample window. The generated sequence
may be a useful correlation basis without being the transmitted standard
sequence. These results do not identify cyclic shift, hopping, scrambling,
payload mapping, FEC, framing, or a decoder.
