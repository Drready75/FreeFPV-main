# Unclipped active Vista/V1 capture result

## Accepted link state

The active capture was bracketed on the V1 goggles by fresh telemetry:

```text
sync=1
DlFreq=2584
DlBw=5
DlMCS=22
DlTpt≈38–39
non-rising dschErr
advancing ssfn
```

The G3 used the guarded receive-only fw1600 `za530_pro` hook, search-hold,
post-filter config `0x00103100`, `nf=0x0a18`, and manual gain 1. No TX path or
persistent radio state was used.

Ignored local datasets:

```text
work/g3-vista-final01-accepted-20261211T000249Z/
work/g3-vista-heldbatch01-accepted-20261211T000638Z/
```

RX0+ANT2 (`mask 0x05`) was selected from the four-chain/six-pair survey because
its measured pair correlation was `0.922`.

## Capture quality

Selected training and held-out files have zero rail components on the lanes
used by the frozen tests. The primary pair has one isolated rail component on
lane 1, far below the hard-clipping classifier threshold. This removes the
historical ±2047 pile-up as the dominant limitation.

## Reference result

The leakage-controlled center split contained seven reference rows; an odd-row
bug in `evaluate_channel_controls` previously required equal fit/control row
counts. It now scores only complete chronological pairs while leaving the extra
fit row available to mapping selection. Regression tests cover the 4/3 split.

On an independent clean pair:

```text
model:          direct frequency
M:              1092
offset:         +12
u/v/q:          13 / 1 / 492
frozen score:   ~0.129
null median:    0.0988
null p95:       0.1012
empirical p:    0.0154 (64 trials)
```

The fit-selected candidate transferred across lanes and captures. This is a
bounded correlation basis, not proof that the transmitted sequence is standard
LTE Zadoff–Chu.

## Data phase structure

A training scan over the broad transform region selected `M=1356, offset=-16`.
The exact hypothesis was frozen before applying it to three clean held-out pair
captures:

```text
observed inverse-DFT kurtosis: 1.964041
null median:                   1.976498
null p05:                      1.966466
effect:                        0.012457
empirical p:                   0.038911 (256 trials)
```

The held-out rail-free result supports real cross-subcarrier phase structure.
Its smaller effect relative to the clipped historical data means prior effect
sizes and the former `M=1440` preference must not be treated as intrinsic.
`M=1356` remains a statistical transform candidate, not an allocation proof.

## Constellation result

Class-2/64-QAM consistently gives the lowest raw EVM among tested modulation
families. On the independent clean pair:

```text
inverse-DFT 64-QAM MRC EVM²: 0.028058
phase-null empirical p:      0.2000
polar-null empirical p:      0.2000
```

Direct-frequency 64-QAM had EVM² `0.043414` and likewise failed the phase null.
No tested constellation beats both matched nulls, so there is still no
coding-ready QAM decision or LLR stream.

The limiting evidence is channel prediction: the best held-out center-control
choice is the raw estimate with median NRMSE about `0.74`; truncated delay
windows are worse. The next signal-processing task is therefore reference and
channel-model improvement, not FEC implementation.

## Shared-timeline residual-CFO channel result

The dual-lane loader now resolves RX0 and ANT2 on one OFDM sample timeline
instead of accepting independent slot origins. New leakage-controlled channel
candidates add:

- bounded residual CFO from bracketing verified reference rows,
- one optional noise-weighted delay support shared across both lanes, and
- impulse-domain interpolation only between bracketing references.

Synthetic tests cover shared circular support, residual-CFO recovery and
lane-disagreement rejection, exact linear-tap interpolation, and identity-based
shared-timeline matching.

The frozen raw-support residual-CFO interpolation candidate was then scored on
all seven non-clipped held-batch captures. Each target reference was excluded
from its own prediction and used only for complementary-bin NRMSE:

```text
capture  raw nearest  interpolate+CFO  delta
01       0.767176     0.736057        -0.031119
02       0.742261     0.668121        -0.074140
03       0.989363     0.995175        +0.005812
05       0.766041     0.717470        -0.048571
06       0.765427     0.712505        -0.052922
07       0.756706     0.703782        -0.052925
08       0.764770     0.694896        -0.069874
```

The frozen candidate improved six of seven captures. Median NRMSE moved from
`0.765427` to `0.712505`, with median paired change `-0.052922` (about 6.9%).
Shared short delay windows remained worse than raw support and stay disabled.

On capture 05, inverse-DFT 64-QAM MRC EVM² moved from the historical `0.028058`
to `0.028286`; therefore the better reference prediction has not yet produced
constellation separation. The 256-trial full-pipeline matched-null rerun was
interrupted before completion. No LLR gate has opened.

## Restoration

After the run:

```text
stock gain/DC/search words restored
CMD_RESTORE_DIGITAL succeeded
dji.sdrs_agent_service=1
internal Sparrow2=2ca3:1020 at 5000 Mbps
temporary /data/local/odji staging absent
```
