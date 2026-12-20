# Vista RF: prefix, reference, and constellation results

See the [subsequent pilot, transport-block and hardware-readiness results](pilot_transport_result.md) for the fixed-phase test and the real-versus-synthetic decoder comparison.

The input files are G3 snapshots from sessions with an active Vista–V1 link. The output consists of complex constellation points.
No output is a verified transport block or a video frame. None of these experiments required a change to a radio.

## Sample order and slot timing

The older single-antenna archives have a populated I/Q word and an empty word in each eight-byte record. `--fmt s2` selects the populated word.
In several newer recordings, both words contain samples. `--fmt ci16` reads consecutive words as consecutive complex samples.
This interpretation predicts independent portions of those files. It does not identify a physical antenna or measure the sample clock.

The eight `g3-vista-heldbatch01` snapshots have a V1 telemetry bracket with `sync=1`, `DlFreq=2584`, `DlBw=5`, `DlMCS=22`, and `dschErr=0`.
The estimator searches for the 160/144 prefix schedule on the first window. It predicts the prefix positions in the last window without adjustment.
Each slot origin gets the same number of energy-normalized observations. Controls use lags 2,000 and 2,096, or a 1,096-sample displacement at lag 2,048.

| Interpretation of the same eight files | Median predicted prefix correlation | Median of the strongest control per file | Independent slot fits within 16 samples and prefix above twice the strongest control |
|---|---:|---:|---:|
| Consecutive I/Q (`ci16`) | 0.931 | 0.142 | 7/8 |
| First word of each pair (`s2`) | 0.110 | 0.127 | 0/8 |

Seven slot fits differed by at most three samples. The eighth differed by 2,194 samples, approximately one symbol.
The recorded noise control `captures/noise_5799.iq` gave 0.083 at the predicted position in its documented `s2` format.

The original `cp_timing.measure` detector also gave a zero-sample half-to-half slot difference on `g3-vista-live16-*/rx0.iq` with consecutive words.
Its median prefix coherence was 0.985 against a synthetic noise median of 0.071. The original detector did not give that result throughout the gain-1 batch.
These are in-file measurements. They establish neither a frame number nor continuity between files.

## Reference and data symbols

In `captures/vista_mcs22/s_02.iq`, the first phase difference on alternate pilot tones has a spectral peak near **−0.21298 turns per comb step**.
The candidate `exp(−jπ·128·n(n+1)/601)` predicts that curvature. The measurement does not establish the generator implementation, sequence origin, or full allocation.

The receiver estimates slot and carrier offset on the first half of a capture. It scores only the second half.
For symbol index 3, it examines two interior bands: FFT bins −544 through −33 and +32 through +543 relative to DC.
It selects the comb parity and phase slope on the first 128 comb tones in each band. It tests the prediction on the other 128 tones.

The gain-1 batch gave **83/176** pilot-band scores above 0.6. **0/1,008** scores on other symbol indices passed the same threshold.
On capture `02`, root 128 passed on 13 bands. Adjacent roots 127 and 129 passed on zero bands each.

The receiver uses the measured pilot to equalize adjacent data symbols. It compares QPSK, 16-QAM, and 64-QAM on calibration tones.

The 1,200-tone test uses 256 calibration tones below DC. It scores the other 944 without another fit. All 600 positive-frequency tones are in this test set.
Both calibration and test RMS error must be at most 10% of unit RMS symbol amplitude. The phase controls repeat the order selection and calibration.

| Capture (`ci16`) | Accepted / tested 1,200-tone symbols | Accepted: QPSK / 16-QAM / 64-QAM | Accepted: random / permuted phase |
|---|---:|---:|---:|
| `g3-vista-live16-*/rx0.iq` | 14/42 | 4 / 6 / 4 | 0 / 0 |
| `g3-vista-live16-*/ant3.iq` | 19/42 | 3 / 11 / 5 | 0 / 0 |
| `g3-vista-live12-*/ant2.iq` | 5/18 | 2 / 0 / 3 | 0 / 0 |
| `g3-vista-heldbatch01-*/07_pair05.iq` | 3/27 | 0 / 1 / 2 | 0 / 0 |

The gain-16 `rx0` file contains no rail samples. The `ant3` file contains clipped samples. Seven of the eight gain-1 files produced no accepted 1,200-tone symbols.
The narrower test on gain-1 `02_pair05.iq` accepted 32/72 symbol bands. The phase controls and Gaussian noise each accepted zero.

For an additional test, the receiver used the previous symbol's order, gain, and phase without adjustment on the next symbol.
On gain-16 `rx0`, 7/11 eligible next symbols passed. On gain-16 `ant3`, 7/13 passed. The random-phase control passed none.
These counts describe the recordings. They are not a bit error rate or a count of independent radio sessions.

## Boundary between symbols and bits

The Pigeon X451 images contain a 16-point 16-QAM table in separate I and Q planes. Its index order matches `v1lab.vista_rx.qam_symbol` with least-significant index bit first.
They also contain a 64-QAM axis with the signed levels `1896, -1896, 3160, -3160, 632, -632, 4424, -4424`, repeated twice.
`tools.verify_pigeon_qam` compares these bytes at typed logical addresses in both images. No traced call yet connects the table indices to on-air bit order.

Square constellations permit rotations by 90 degrees. The affine fit also permits a quarter-turn change per bin without a change in geometric error.
At sample 216797 of gain-16 `ant3`, a 90-degree rotation changed **3,610 of 7,200** candidate 64-QAM bits at identical geometric error.

The export therefore contains points, source positions, and quality measurements. It does not assert bit labels, packet boundaries, or payload bytes.
The next transport evidence is an oriented, ordered downlink codeword with its resource assignment and a repeated integrity check on separate data.
Static lookup still gives two MCS-22 block sizes: 39,232 and 34,776 bits. See [the FEC audit](fec_offline_audit.md).

## Reproduction

Run from the repository root:

```sh
export PYTHONPATH=.:lab
.venv/bin/python -m v1lab.timing_validation --fmt ci16 work/g3-vista-heldbatch01-*/*.iq
.venv/bin/python -m v1lab.timing_validation --fmt s2 work/g3-vista-heldbatch01-*/*.iq
.venv/bin/python -m v1lab.comb_reference --fmt ci16 work/g3-vista-live16-*/rx0.iq
.venv/bin/python -m tools.verify_pigeon_qam
```

Add `--baseline` to use the original `lte.slot_timing` estimator.
Add `--symbols-out work/new-symbols.npz` to the comb command for one input. The destination must be a new file.

`records` and `points` describe interior bands. `central_records`, `central_bins`, and `central_points` describe accepted 1,200-tone hypotheses.
`fft_start` and `ref_fft_start` are sample positions in the selected input format. Load with `numpy.load(..., allow_pickle=False)`.

## Independent recorder

The external recorder needs a SoapySDR driver, Python bindings, receive coverage at the active link frequency, and 30.72 MS/s complex capture capacity.
Confirm live video on the normally linked V1 before and after the capture. Use the active link frequency and an unused local output directory.

```sh
PYTHONPATH=.:lab python3 -m tools.record_vista_iq work/vista-independent-01 \
  --device "$SOAPY_DEVICE" --center-hz "$VISTA_CENTER_HZ" --duration-ms 100
PYTHONPATH=.:lab .venv/bin/python -m v1lab.timing_validation --fmt ci16 --baseline \
  work/vista-independent-01/vista.sigmf-data
```

`capture.json` records rate, frequency, time interval, and the number of timestamped reads. Check `timestamp_grid_verified` for continuity evidence.
It is true only if all reads carry hardware timestamps on the expected sample grid, with at least two reads.

The recorder stops on a driver error, an abrupt end, or a timestamp discontinuity. Untimestamped recordings cannot establish that no block was dropped.
Only simulated driver tests ran here. A physical recorder and a live V1 view are still necessary for the independent result.
