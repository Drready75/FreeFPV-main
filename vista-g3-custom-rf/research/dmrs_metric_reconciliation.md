# Reconciling the Vista DMRS ZC tests

This note tests the apparent conflict between:

1. the earlier direct Zadoff--Chu second-difference test, which was near its
   noise floor on captured reference rows; and
2. the later PUSCH-root compactness search, which found a repeatable candidate
   root family.

All work here is offline. It uses no session material and does not contact a
device.

## Synthetic ground truth

A known PUSCH-style ZC reference was passed through a five-tap, 24-sample
physical channel and 16 dB complex Gaussian noise. The root compactness search
and the second-difference test were then applied to the received data.

For the 1200-tone fixture:

```text
received ZC second-difference coherence: 0.9380
correct-root compactness:                 0.9762
phase-randomized null compactness p95:    0.1082
```

The exact root and its conjugate counterpart tie because they are an
FFT/sign-convention ambiguity for the compactness metric. This does not change
the null separation.

**Consequence:** the second-difference test is not inherently too weak to see
a direct frequency-domain ZC after a short multipath channel. Under the tested
model it remains high.

## Captured reference result

On `captures/vista_mcs22/s_01.iq`, using the resolved slot phase and its seven
coherent reference rows:

| Candidate allocation | Direct ZC second-difference | Best compactness | Phase-randomized null p95 |
|---|---:|---:|---:|
| 1200 tones | 0.0461 | 0.1602 | 0.1055 |
| 1080 tones | 0.0395 | 0.2135 | 0.1069 |

The compactness result is clearly above a phase-randomized null. It is not a
simple random-noise false positive. However, the direct ZC phase-ratio remains
far below the synthetic direct-ZC result.

## Correct interpretation

The evidence does **not** prove a direct standard PUSCH DMRS. It supports a
narrower statement:

> The captured reference has non-random phase structure that correlates with a
> generated PUSCH-style root-family candidate under a channel-compactness
> transform, but its on-air frequency-domain samples do not behave like a
> directly mapped ZC sequence. This correlation does not establish that the
> transmitted sequence follows that standard.

Plausible explanations, still unproven, include:

- a DFT-spread, interleaved, punctured, or otherwise remapped reference;
- an allocation/mapping mismatch in the current test;
- a proprietary transform around a sequence correlated with the generated family;
- an incorrect assumption that the selected symbol is only one reference type;
- channel/timing impairment beyond the short-FIR synthetic fixture.

This means the original negative ZC result should **not** be discarded, and the
PUSCH-root result should **not** be promoted to a decoder input yet.

## Held-out allocation and transform result

A later cross-capture experiment removed fixed `M=1080`/`M=1200` choices. It
trained on all 10 `rosetta1` captures, held out all 12 `vista_mcs22` captures,
and searched `M=960..1440` plus translated allocation offsets. The
training-selected direct frequency-domain candidate scored 0.2091 on held-out
captures against a matched phase-randomized null p95 of 0.1002. It exceeded the
training-selected extra-DFT alternative by a paired median 0.0387, with a 95%
capture-bootstrap interval `[0.0345, 0.0424]`.

The exact allocation did not transfer: training selected `(M,offset)=(1092,+12)`
and an independent held-out refit selected `(1068,-6)` in the coarse sweep.
This favors the direct frequency-domain candidate among the bounded models, but
it does not establish an exact allocation or a transmitted standard sequence.
See `research/dmrs_cross_capture_validation.md`.

## Reproduction

```sh
PYTHONPATH=lab .venv/bin/python -m pytest -q \
  lab/tests/test_probe.py lab/tests/test_pusch_dmrs.py \
  lab/tests/test_pusch_phase.py lab/tests/test_dmrs_validate.py \
  lab/tests/test_dmrs_cross_validate.py

PYTHONPATH=lab .venv/bin/python -m v1lab.dmrs_validate \
  --capture captures/vista_mcs22/s_01.iq --fmt s2 --m-sc 1200 --phase 0

PYTHONPATH=lab .venv/bin/python -m v1lab.dmrs_validate \
  --capture captures/vista_mcs22/s_01.iq --fmt s2 --m-sc 1080 --phase 0
```

Implementation:

- `lab/v1lab/dmrs_validate.py`
- `lab/v1lab/dmrs_cross_validate.py`
- `lab/v1lab/pusch_dmrs.py`
- `lab/v1lab/pusch_phase.py`

## Next consequence for firmware RE

The CEVA/X450 `RxChEst` path remains the primary source for the missing
reference mapping. The capture result is now a sharper validation oracle:
firmware work must explain both the recurring root-family compactness and the
absence of a direct frequency-domain ZC second-difference signature.
