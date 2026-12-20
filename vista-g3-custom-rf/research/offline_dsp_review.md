# Offline DSP review: Rosetta 1 and Vista MCS22

> **Historical review notice:** this document records the pre-held-out audit. Later validation
> searched allocation width and offset across captures, found a broad unstable 1068--1092 region,
> and found the direct-frequency bounded model better than one extra DFT. That result still does not
> prove SC-FDMA, an exact allocation, or a standard transmitted Zadoff--Chu sequence.

**Scope.** This review read only `captures/rosetta1/s_*.iq`,
`captures/vista_mcs22/s_*.iq`, the research notes, and host-side `lab/v1lab`
code. It did not contact hardware, execute device code, read any capture
session file, or use key material.

## Evidence and reproducibility

Both target sets declare 30.72 MS/s signed-int16 `s2` data
(`captures/rosetta1/meta.txt:1-8`, `captures/vista_mcs22/meta.txt:1-9`). An
`s2` record is eight bytes, so each 1,310,720-byte IQ file contains 163,840
complex samples, or 5.333 ms. I independently parsed antenna slot 0 directly
from the raw records, rather than using any device-facing tooling.

The following host-only checks were run:

- The existing `v1lab.dmrs_recheck` and `v1lab.scfdma` programs on both capture
  sets.
- A separate read-only NumPy measurement of CP timing, fractional CFO, power
  support, and envelope statistics.
- The synthetic host test file: `lab/tests/test_probe.py` passed all eight
  tests. These tests do **not** cover SC-FDMA, reference signals, multipath,
  phase-hypothesis ambiguity, or the capture format's DC impairment.

## Results

### Numerology, timing, and CFO

The 2048-point FFT and normal-CP hypothesis is supported. The captures give
about 73--74 complete FFT windows each, consistent with 5.333 ms at seven
symbols per 0.5-ms slot. The normal-CP grid used in `lab/v1lab/lte.py:10-14`
is therefore a reasonable working hypothesis.

The current timing estimate does **not** establish the absolute symbol index.
It maximizes an aggregate CP score (`lab/v1lab/lte.py:22-33`), but several
normal-CP phase assignments have nearly identical scores. For example, in
`rosetta1/s_03.iq`:

- the current origin is sample 2073 and gives a reference-score of 0.033 when
  its candidate reference is called symbol 3;
- moving the origin by two symbol periods to sample 13049 gives 0.190;
- that alternative retains 99.39% of the original CP score.

`rosetta1/s_02.iq` has the same issue: an alternative origin at 13054 retains
99.62% of the CP score and raises the symbol-3 reference score from 0.036 to
0.102. Conversely, `s_01` and `s_05` prefer the original phase. Thus a
reference-like symbol exists, but the current timing method can assign it to
index 1 or 3. The old research claim that the ambiguity is only one symbol is
too optimistic.

With the current 20-kHz DC notch, the CP estimate is a **fractional** CFO of
+5.51 to +5.91 kHz for Rosetta 1 and +5.41 to +6.74 kHz for Vista MCS22. It is
ambiguous modulo the 15-kHz subcarrier spacing by construction
(`lab/v1lab/lte.py:36-45`). It is not an absolute CFO. The result also depends
materially on DC treatment: replacing the notch with only mean removal changes
the Rosetta median from +5.62 kHz to +4.79 kHz. Per-CP estimates vary by
roughly 3--5 kHz. A single global CFO correction is therefore a useful first
step, not a sufficiently verified synchronization solution.

### Used-subcarrier allocation

The captures support a broad occupied band but do not identify an exact DFT
length or allocation. On the aggregate grid, the largest contiguous
above-noise component is:

| Set | threshold | observed bin interval | width |
|---|---:|---:|---:|
| Rosetta 1 | noise floor +6 dB | 302--1745 | 1444 |
| Rosetta 1 | noise floor +20 dB | 336--1717 | 1382 |
| Vista MCS22 | noise floor +6 dB | 296--1744 | 1449 |
| Vista MCS22 | noise floor +20 dB | 324--1712 | 1389 |

The automatic thresholding in `scfdma.resource_grid`
(`lab/v1lab/scfdma.py:20-30`) returns widths from 1384 through 1399 on
individual files. It then fills every bin between the two detected edges. That
is an energy-support estimate, not a validated allocation: it can include
transition-band energy, guards, a DC-affected region, and unallocated bins.
It cannot decide between a 1200-tone LTE-like allocation, a roughly 1386-tone
allocation, or another mapping. The mutually inconsistent defaults of 1200 in
`refeq.py:65-70` and 1386 in `dmrs_est.py:120-132` make this explicit.

### SC-FDMA

**Verdict: consistent with SC-FDMA, but not confirmed.**

The prior conclusion relied on a low envelope-kurtosis observation and failure
of per-subcarrier QAM. Neither is unique to DFT-spread OFDM. Across these two
sets, the median normalized envelope statistic

\[
\kappa_x=\frac{E\{|x|^4\}}{(E\{|x|^2\})^2}
\]

is 1.512 for Rosetta 1 and 2.184 for Vista MCS22. The corresponding median
probability of instantaneous power above +4 dB is 0.0226 and 0.1145,
respectively. A circular Gaussian reference is \(\kappa_x=2\) and has
\(P(p/\bar p>4\ \mathrm{dB})=e^{-10^{0.4}}\approx0.081\). The two capture
sets therefore do not show one stable, sub-Gaussian signature. Payload,
clipping, windowing, AGC, interference, and channel effects can also alter
these statistics.

The current collapse fails as expected, but failure is not a proof of either
model. On `s_01.iq`, the existing program reports R4 0.010 for Rosetta and
0.009 for MCS22 (`lab/v1lab/scfdma.py:47-65`). The direct reference estimator
also fails: its best R4 is 0.012 for Rosetta and 0.013 for MCS22. That result
shows that the current equalization and mapping assumptions are inadequate.
It does not distinguish SC-FDMA from OFDM.

### Reference/DMRS repetition or hopping

The current data refutes the simple claim that every slot uses an unrelated,
hopping DMRS. The existing channel- and timing-sensitive recheck still finds
more low-quefrency energy for the candidate symbol than for data:

| Set | candidate-reference pair concentration | data baseline | cross-capture mean / maximum |
|---|---:|---:|---:|
| Rosetta 1 | 0.101 | 0.035 | 0.061 / 0.196 |
| Vista MCS22 | 0.141 | 0.035 | 0.267 / 0.662 |

These are the exact outputs of `lab/v1lab/dmrs_recheck.py:49-77` with
`L=24`. Per-capture pair matrices are heterogeneous. Several files contain
about 21 high-coherence pairs out of 55, consistent with a repeated class of
roughly seven reference instances; other files are at the random baseline
until the slot-phase hypothesis is changed. This supports a mixture of
reference classes or types, plus unresolved timing phase. It does **not** yet
prove a single fixed sequence across all slots, and it does **not** identify a
particular hopping rule.

The strongest defensible statement is:

> A reference-like symbol recurs for a subset of slots. The present grid cannot
> reliably state its absolute symbol index or distinguish reference classes
> from timing/CFO artifacts. Per-slot hopping is not established.

This supersedes both the earlier “hops every slot” statement in
`research/findings.md:322-325` and the stronger “fixed dominant sequence”
interpretation in `research/dmrs_cellid_notes.md:37-42`.

## Why the current algorithms fail

The structural blockers are an unresolved timing phase, an unknown exact
allocation, an unknown complex reference sequence, and residual CPE/CFO. The
following implementation and model errors amplify those blockers.

| Priority | File and location | Problem and effect |
|---|---|---|
| High | `lab/v1lab/lte.py:28-33` | Negative `t` values from the preceding slot pass the upper-bound test and index the cumulative sum from the end of the array. Add `t >= 0` to `ok`. This did not change the selected offsets in these files, but it is a real wraparound bug. |
| High | `lab/v1lab/lte.py:22-45` | The timing score has no long-CP discriminator, and `cfo_fractional` is knowingly modulo 15 kHz. The code treats its result as a complete synchronization solution. It is not. |
| High | `lab/v1lab/scfdma.py:24-30, 47-54` | A percentile power mask is converted into a contiguous band, then used as the DFT size. Any edge, guard, DC hole, or wrong mapping corrupts the IDFT. |
| High | `lab/v1lab/scfdma.py:4-7, 50-54` | The magnitude estimate assumes constant-modulus DMRS. The later capture note explicitly measures a non-constant reference magnitude. Thus \(\sqrt{E|Y_\mathrm{ref}|^2}\) estimates \(|H||S|\), not \(|H|\). |
| High | `lab/v1lab/dmrs_est.py:95-97` | `ref * exp(-j*angle(ref[0:1]))` rotates every row by the first row's per-bin phase; it does not align each row to the first row. Common phase error and timing slope remain before averaging. |
| High | `lab/v1lab/dmrs_est.py:91-97` | If the fallback chooses `dk != 3`, it still treats `idx != 3` as data, which includes the actual fallback reference and excludes a different symbol. |
| High | `lab/v1lab/dmrs_est.py:70-86` | It averages all captures and slots as one fixed, unit-modulus sequence. The measured heterogeneous reference classes, unresolved slot phase, and non-constant magnitude violate that model. |
| High | `lab/v1lab/refeq.py:29-58` | The proposed inverse is circular within each IDFT block, but CMA is applied to `q0.ravel()` as one linear stream. FIR taps cross unrelated block boundaries. A single CMA filter also assumes one invariant reference kernel across captures. |
| High | `lab/v1lab/refeq.py:44-58` | CMA with `R2=1` is not matched to 64-QAM and has no block-aware constraint. For unit-power 64-QAM, the CMA radius is \(E|q|^4/E|q|^2=1.38095\), not 1. |
| High | `lab/v1lab/blind_sc.py:45-60` | The unconstrained minimum-excess-kurtosis objective has a degenerate all-zero solution: \(H\to0\) makes the collapse zero and `_exkurt` return -3. This explains the reported failure; constrain equalizer energy and use a QAM likelihood or multimodulus objective. |
| Medium | `lab/v1lab/dmrs_recheck.py:23-30` | A timing-induced linear phase is a shifted cepstral impulse, not necessarily energy near quefrency zero. The fixed ±24-bin window can call an unchanged sequence “different.” Fit/remove delay first, or maximize the window over delay. |
| Medium | `lab/v1lab/blindeq.py:24-47` | It assumes per-tone QAM, includes the reference row, does not remove per-symbol CPE, and uses the same uncertain mask. Failure is therefore not evidence against all OFDM models. |
| Medium | `lab/v1lab/scfdma.py:55-64`, `blindeq.py:43-47`, `dmrs_est.py:99-105` | The quality target is miscalibrated. Uniform square 64-QAM has phase-normalized R4 about 0.196, not near 1, and component excess kurtosis \(-1.238\), not roughly \(-0.6\). R4 around 1 is a QPSK-like target. |
| Medium | `lab/v1lab/probe.py:139-174` | `probe.analyse` estimates CFO from all samples separated by `n_fft`, not only CP intervals. Its used-carrier threshold has the same allocation issue. |
| Medium | `lab/v1lab/lte_sync.py:52-60` | The PSS scan does not search or correct CFO. A 5.5-kHz offset rotates substantially over a 2048-sample symbol, so a negative PSS result is not conclusive. |
| Low | `lab/v1lab/iq.py:40-52` | `FORMATS` advertises `s2` and `s2b`, but `save()` has no implementation for either format and raises a `KeyError`. |

## Next implementable offline analysis

Do this before another SC-FDMA or DMRS-generator brute force. It needs only raw
IQ; it does not require a key, payload decryption, device access, or device
code.

### 1. Resolve the normal-CP phase and fractional CFO jointly

For every candidate CP start \(t\), compute

\[
C_L(t)=\sum_{n=0}^{L-1}x[t+n]x^*[t+n+N],\qquad L\in\{144,160\}.
\]

Use the extra 16 samples to distinguish the long prefix:

\[
d(t)=\frac{\Re\{[C_{160}(t)-C_{144}(t)]C_{144}^*(t)\}}
{16(|C_{144}(t)|+\epsilon)}.
\]

For each of the seven possible slot phases \(o\), maximize a normalized score
that favors one long prefix and six short prefixes:

\[
J(o)=\sum_m d(o+mN_s)-\frac{1}{6}\sum_m\sum_{j=1}^{6}
 d(o+mN_s+s_j),
\]

where \(N_s=15360\) and \(s_j\) are the known CP starts. Do not use a hard
frequency notch to establish allocation. Remove only a fitted complex DC term
for this step and exclude the affected centre bins later.

For the selected phase, estimate

\[
\hat f_\mathrm{frac}=-\frac{F_s}{2\pi N}\arg\sum_{m,j}C_{L_j}(t_{m,j}).
\]

This is explicitly modulo \(F_s/N=15\) kHz. Search a small integer-bin CFO
bank only after the allocation is known. Estimate residual per-reference common
phase and timing slope by fitting the phase of
\(D_a(k)D_b^*(k)\) to \(\theta-2\pi(k-k_c)\tau/N\), with a smooth channel
term. Derotate each row before any averaging.

**Success:** the selected slot phase wins by at least five bootstrap standard
errors over every alternate phase; the CFO confidence interval from independent
1-ms blocks is below 100 Hz; and the result is stable under DC-removal variants.

### 2. Cluster reference instances before estimating a reference sequence

For candidate reference rows \(D_i(k)\), form a phase-only pair ratio

\[
R_{ij}(k)=\frac{D_i(k)D_j^*(k)}{|D_i(k)D_j^*(k)|+\epsilon}.
\]

After removing fitted \(\theta_{ij}\), \(\tau_{ij}\), and a low-order smooth
channel phase, use residual circular coherence to cluster rows. Treat the
result as an empirical sequence-class label. Do not average across classes.

**Success:** each class has within-class coherence at least 0.8, between-class
coherence at most 0.2, and a reproducible relationship to slot number across
independent contiguous recordings. That result can distinguish a fixed
reference, a periodic class schedule, and genuine hopping.

### 3. Infer allocation from coherence as well as power

Build two per-bin statistics after phase alignment:

\[
P_k=\operatorname{median}_{i}|D_i(k)|^2,
\qquad
\gamma_k=\left|\operatorname{mean}_{(i,j)\ \mathrm{same\ class}}R_{ij}(k)\right|.
\]

Search contiguous candidate mappings \(A(k_0,M)\), including explicit
possibilities for a DC puncture, instead of converting a percentile mask into
an allocation. Select the interval whose edge locations and \(\gamma_k\)
remain stable on held-out captures. Keep the centre-bin impairment masked until
its transmit status is separately established.

**Success:** the selected \((k_0,M)\) changes by no more than one bin across
recordings and 1-ms bootstrap blocks. A 1200-tone, 1386-tone, or other mapping
must win this held-out score rather than be assumed from occupied bandwidth.

### 4. Test SC-FDMA against OFDM with held-out blockwise likelihood

For a same-slot data/reference pair, use

\[
z_r(k)=\frac{Y_{r,\mathrm{data}}(k)}{D_{r,\mathrm{ref}}(k)+\epsilon}
      =\frac{[F_Mq_r](k)}{S(k)}
\]

under the shared-channel model. Learn a **block-circular** inverse \(g(k)\)
on training blocks, with unit-energy and delay constraints, rather than a
linear CMA filter across flattened rows. Compare two held-out hypotheses:

\[
q_r^{\mathrm{SC}}=F_M^H[g\odot z_r],
\qquad
q_r^{\mathrm{OFDM}}=g\odot z_r.
\]

For each, fit only a per-block scale and phase and evaluate nearest-64-QAM EVM
or a soft 64-QAM log likelihood on held-out blocks. Do not use R4≈1 as the
criterion.

**Success:** on at least three independent recordings of the same reference
class, the SC-FDMA candidate has held-out EVM below 0.25 and improves squared
EVM by at least 6 dB over the OFDM candidate, with the same allocation and
inverse filter chosen in training. If neither model meets that test, retain
“unresolved,” not “SC-FDMA confirmed.”

## Additional capture requirements

The present snapshots permit the timing and clustering work above, but are too
short to resolve scheduling and hopping robustly. A future offline input set
should contain, per condition:

1. One contiguous 100-ms raw `s2` recording, not concatenated snapshots. This
   yields 200 half-ms slots and is 24.576 MB at 30.72 MS/s and eight bytes per
   complex `s2` record.
2. A same-tune noise-only recording for DC/noise characterization.
3. At least three independent stable-link recordings, plus one deliberate
   link-state or payload change, all with sample-continuity metadata.
4. Centre-frequency and sample-rate metadata only. No session material is
   needed for these PHY tests.

The key outcome of the next pass should be a reproducible synchronization,
reference-class, and allocation report. Demodulation and any higher-layer work
should remain blocked until that report selects one model on held-out data.
