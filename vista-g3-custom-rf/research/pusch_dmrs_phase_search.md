# Vista V1 PUSCH-style reference search

**Status:** reproducible offline result, not yet an end-to-end decoder.

This note supersedes the broad claim that the recorded reference symbols rule
out a standard LTE PUSCH-style Zadoff--Chu family. It does **not** prove that
Pigeon is stock LTE, identify a cell ID, or recover video.

## Historical fixed-width root-family fit

The block below records the initial `M_SC=1200` candidate scan. It is retained as
experiment history, not as a final allocation. Later held-out width/offset validation
found a broad unstable region around 1068--1092 subcarriers.

The saved 20 MHz captures contain a repeatable hypothesis with a substantially
more compact inferred channel than every other standard PUSCH root candidate:

```text
N_FFT = 2048
M_SC  = 1200, central allocation with DC punctured
N_ZC  = 1193
root  = q 809, direct convention
     = q 384, conjugate convention (mathematically equivalent here)
LTE mapping label = u 20, v 1  /  u 9, v 1 with conjugation
```

The search does not assume a cell ID or hopping law. It tries the 30 LTE group
indices, both sequence variants, and direct/conjugate sign conventions. For a
candidate sequence `S[k]`, it estimates `H[k] = Y[k] / S[k]` and scores how
much channel energy fits in the best circular 160-sample impulse-response
window. A wrong sequence spreads energy across the FFT.

The root-family result is stronger than the allocation result. A broad
cross-capture compactness sweep gives a stable local maximum around 1068--1092
subcarriers, while the compactness metric is broad enough that it cannot choose
the exact allocation by itself. A held-out experiment that searched `M=960..1440`
and translated offsets selected `(1092,+12)` on `rosetta1`, but an independent
`vista_mcs22` refit selected `(1068,-6)`. The frozen hypothesis still scored
0.2091 against a held-out phase-null p95 of 0.1002. All downstream work must
retain `M` and allocation offset as explicit search parameters rather than
hard-code 1080 or 1200. See `research/dmrs_cross_capture_validation.md`.

## Capture result

The phase resolver evaluates the seven normal-CP symbol-aligned slot origins
from the existing CP lattice. For every strong capture it selects the same root
hypothesis, with a clear score gap.

Examples:

| Capture | Selected offset | Root score | Candidate-score p95 |
|---|---:|---:|---:|
| `rosetta1/s_01.iq` | 13059 | 0.1484 | 0.1007 |
| `rosetta1/s_02.iq` | 13054 | 0.1427 | 0.1040 |
| `rosetta1/s_07.iq` | 13028 | 0.1477 | 0.1033 |
| `vista_mcs22/s_01.iq` | 8777 | 0.1602 | 0.1047 |
| `vista_mcs22/s_04.iq` | 8760 | 0.1659 | 0.1032 |
| `vista_mcs22/s_09.iq` | 8734 | 0.1679 | 0.1031 |

The earlier timing estimator sometimes chose an equivalent CP maximum several
symbols away. For instance, `rosetta1/s_02.iq` initially used offset 2078. A
five-symbol shift gives 13054 and restores the repeated reference class. This
explains why reference rows sometimes appeared to change every slot or capture.

## Reproduction

```sh
PYTHONPATH=lab .venv/bin/python -m pytest -q \
  lab/tests/test_probe.py lab/tests/test_pusch_dmrs.py lab/tests/test_pusch_phase.py \
  lab/tests/test_dmrs_cross_validate.py

PYTHONPATH=lab .venv/bin/python -m v1lab.pusch_phase captures/rosetta1 --fmt s2
PYTHONPATH=lab .venv/bin/python -m v1lab.pusch_phase captures/vista_mcs22 --fmt s2

PYTHONPATH=lab .venv/bin/python -m v1lab.dmrs_cross_validate \
  --train captures/rosetta1 --held-out captures/vista_mcs22
```

The implementation is in:

- `lab/v1lab/pusch_dmrs.py`
- `lab/v1lab/pusch_phase.py`
- `lab/v1lab/dmrs_cross_validate.py`

## Half-subcarrier/CFO check

A direct residual-CFO scan on `vista_mcs22/s_01.iq` does **not** support a
simple uncorrected 7.5-kHz half-subcarrier offset. With the current
fractional-CP estimate at `+5461.7 Hz`, the inferred-channel compactness was:

| Extra correction | Compactness |
|---:|---:|
| `-7.5 kHz` | 0.1113 |
| `0 Hz` | **0.1602** |
| `+7.5 kHz` | 0.1118 |
| `±15 kHz` | 0.1589 / 0.1595 |

The expected integer-bin periodicity appears, while either half-bin adjustment
makes the reference hypothesis worse. This does not rule out an uplink-style
half-subcarrier convention elsewhere in the modem; it rules out treating one
as the missing correction for this capture/grid.

## What this unlocks

1. A repeatable slot origin for future captures.
2. A generated reference-family correlation candidate, not proof of a standard sequence.
3. A method to separate the dominant reference class from special slots.
4. A concrete validation target for CEVA/X450 reverse engineering.

## What remains blocked

The inferred channel is not yet clean enough to produce a 64-QAM constellation
from the saved data. The remaining unknowns include the exact allocation and
mapping, cyclic shift, residual timing/CFO/CPE, whether all non-reference
symbols carry one DFT-spread payload, rate matching, scrambling, and framing.

Therefore this is **not** sufficient to enable live Vista reception on Goggles
3. It replaces the previous categorical "not ZC / fully blind" dead end with a bounded candidate
and narrows the receiver problem to testable remaining stages. It does not establish stock LTE or
a standard transmitted ZC sequence.
