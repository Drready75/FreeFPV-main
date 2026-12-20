# Offline documentation consistency audit

## Scope

This audit was limited to local files under `/Users/sehrawe/Downloads/vista-g3`.
It used no devices, network, internal systems, or secret files. The searched
surface was `README.md`, all 21 top-level `research/*.md` files, and comments or
user-facing descriptions in 335 first-party source files after pruning generated
or dependency directories such as `node_modules`, `.venv`, `vendor`, `dist`, and
`build`.

The repository has no commits and all files are untracked, so Git cannot provide
a baseline diff. Corrections were therefore limited to the identified claims;
no unrelated history was rewritten.

## Current consistency baseline

| Topic | Current conclusion | Canonical locations |
|---|---|---|
| CP command 6 | AP sends class 3, command 6, but the CP dispatch target is a no-op. It emits no class-3 response and is not a read oracle. | `research/sdr_debug_cp_trace.md:18-30`, `research/dji_hdvt_uav_handlers.md:16-19` |
| CEVA layout | X164/X450/X451 blobs are typed record containers with 32-byte headers. They are not flat images, and `.ini_base + raw_offset` is not a valid logical-address rule. | `research/ceva_offline_analysis.md:28-48`, `research/ceva_handoff.md:50-78` |
| Allocation | Held-out fitting supports a broad region around 1068–1092 subcarriers. Training and held-out refits disagree, so 1080, 1092, and 1200 must remain candidates rather than constants. | `research/dmrs_cross_capture_validation.md:77-124` |
| Reference model | Within the bounded comparison, direct frequency mapping beats the strongest one-extra-transform alternative on held-out captures. This does not prove that the transmitted sequence is standard Zadoff–Chu or stock LTE PUSCH DMRS. | `research/dmrs_cross_capture_validation.md:86-103`, `research/dmrs_metric_reconciliation.md:71-85` |
| TBS/MCS 22 | `DlBw=5` selects row 2. Initialized profile 0 maps MCS 22 to column 20. The unresolved runtime selector yields `39,232` bits / 4,904 bytes for selector 1 or `34,776` bits / 4,347 bytes for selector 2; no single TBS is statically selected. | `research/fec_offline_audit.md:67-145`, `research/fec_deframe_notes.md:43-66` |
| Liveview quality | The CP quality byte changes an existing radio/video-transport strategy. It does not start an encoder, issue media-control command 104, make AP1 publish frames, or create an AP-visible H.264 path. | `research/dji_hdvt_uav_handlers.md:215-224`, `research/dmi_video_paths_static.md:13-15` |

## Corrections made

### Findings log and experiment history

`research/findings.md:5-14` now gives one current baseline for all six topics.
Superseded experiments remain in place, but section-level and inline labels now
identify the old CP-oracle, flat-address, fixed-width, SC-FDMA, and fixed-ZC
interpretations as historical. The main labels are at:

- `research/findings.md:53-58`
- `research/findings.md:226-229`
- `research/findings.md:274-276`
- `research/findings.md:292-294`
- `research/findings.md:358-360`
- `research/findings.md:416-418`
- `research/findings.md:433-434`
- `research/findings.md:452-455`
- `research/findings.md:478-479`
- `research/findings.md:516-520`

This preserves measurements and failed experiments without presenting their old
interpretations as current conclusions.

### DMRS/allocation documentation

- `research/dmrs_cellid_notes.md:9-13` labels its earlier capture analysis as historical.
- `research/dmrs_cellid_notes.md:25-29` distinguishes the negative bare second-difference test from the later bounded direct-frequency result.
- `research/dmrs_cellid_notes.md:44-56` marks the fixed-width result as historical and points to the broad 1068–1092 region.
- `research/pusch_dmrs_phase_search.md:9-13` labels the original `M_SC=1200` scan as a historical candidate fit.
- `research/offline_dsp_review.md:3-6` states that later held-out validation supersedes its pre-held-out allocation/model interpretation.
- `research/dmrs_cross_capture_validation.md:47` had an unmatched Markdown backtick corrected while preserving the result.

### Relevant source comments and command help

Exploratory DSP tools now describe their assumptions as historical hypotheses,
not decoder facts:

- `lab/v1lab/scfdma.py:1-8,29,51,76`
- `lab/v1lab/refeq.py:1-10,68,85-87`
- `lab/v1lab/dmrs_est.py:1-25,40,126,153`
- `lab/v1lab/dmrs_recheck.py:1-13,61`
- `lab/v1lab/blind_sc.py:1-8,40,70`
- `lab/v1lab/blindeq.py:1-8`
- `lab/v1lab/pusch_phase.py:8-14,75`
- `lab/v1lab/dmrs_validate.py:145`
- `lab/v1lab/pusch_dmrs.py:341`

The retained defaults `1200` and `1386` reproduce old experiments only. Help
text now says they are candidate widths. R4 and kurtosis descriptions no longer
claim that R4 near 1 proves 64-QAM or SC-FDMA.

### Liveview boundary

`research/dji_hdvt_uav_handlers.md:16-19` now states both decisive handler
results before the AP control-flow detail: command 6 is a no-op, and the quality
setting does not open H.264. `research/dmi_video_paths_static.md:13-15` now
separates media-control command 104 from the HDVT quality setting.

### TBS lookup and derived budgets

The TBS material now follows the authoritative lookup end to end:

- `research/fec_deframe_notes.md` records row 2, profile-0 column 20, both selector candidates, and standard-LTE segmentation sizing for each candidate.
- `research/findings.md` carries the same result in both the current baseline and the audited FEC/TBS entry.
- `research/native_g3_receiver_data_plane_budget.md` calculates the 4.347–4.904 MB/s one-TB range, 8.694–9.808 MB/s two-TB range, 0.170–0.192 ms transfer range, 17,388–19,616-byte four-subframe queue range, 34,776–39,232-byte eight-subframe TB jitter-ring range, and both standard-LTE segmentation/mother-code cases.
- `research/native_g3_static_product_survey.md` uses both candidates in its product and feasibility tables and no longer carries the old direct-column estimate as a current rate.
- `lab/tests/test_data_plane.py` independently asserts byte size and one- and two-TB-per-subframe throughput for selector 1 and selector 2.

The 46,888-bit / 5,861-byte direct-column-22 value remains only where it is
explicitly identified as a **superseded historical direct-column estimate**. It
is not a current candidate, conditional output, throughput point, or sizing
input.

### Already-consistent material

The CEVA-focused notes already contained the corrected technical results and
were not rewritten. The authoritative TBS audit's technical result was unchanged;
its old-value sentence was relabeled as a superseded historical direct-column
estimate. `README.md` contained no conflicting claim.

## Post-edit verification

The final first-party search covered `README.md`, `research/`, `lab/`, `tools/`,
`tinkerglass/`, and `relay/`, excluding dependency, reference, capture, dump,
cache, and virtual-environment trees. Results:

- Every current `DlBw=5, DlMCS=22` claim uses row 2 and initialized profile-0 column 20.
- Current sizing uses only selector 1 at 39,232 bits / 4,904 bytes and selector 2 at 34,776 bits / 4,347 bytes, with runtime selection unresolved.
- The old 46,888-bit / 5,861-byte value appears only in text that explicitly calls it a superseded historical direct-column estimate, including the authoritative audit's explanation of the earlier indexing error.
- The old direct-column throughput rows are absent from first-party code and current documentation.
- Relevant source contains no hard-coded TBS candidate. `V1Numerology.transport_block_bytes_per_second()` remains generic, while `lab/tests/test_data_plane.py` supplies and checks both audited candidates.

The local authoritative verifier passed and reproduced both candidates:

```text
selector 1: row 2 / N_PRB 100 / column 20 -> 39232 bits (4904 bytes)
selector 2: row 2 / N_PRB 90 / column 20 -> 34776 bits (4347 bytes)
result: no single TBS until selector 0xfffc1064 is established
```

The complete offline lab suite passed:

```text
63 passed in 2.44s
```

Commands run:

```sh
python3 tools/verify_tbs_map.py
cd lab && PYTHONPATH=.. ../.venv/bin/python -m pytest -q
```

## Remaining conflicts and unresolved points

No unlabelled contradiction remains for the six requested topics in the audited
surface. The following limitations remain intentionally visible:

1. Historical claims remain verbatim where they document what an experiment appeared to show at the time. They are now marked at the section or statement level.
2. Several exploratory commands still default to widths `1200` or `1386` for reproducibility. Their comments and help text forbid treating those values as final allocation constants.
3. The exact allocation, puncture topology, cyclic shift, and transmitted reference generator remain unresolved. The direct-frequency model comparison ranks bounded hypotheses; it does not identify a standard waveform.
4. CEVA record logical addresses are the strongest local static addresses, but exact runtime address-space semantics still require loader documentation.
5. The runtime selector remains unresolved. `46,888` is retained only as a superseded historical direct-column estimate and must not be revived as a conditional current output.
6. `/dev/dmi_liveview_store` remains a command-gated consumer path if AP1 publishes frames. The AP1 publishing prerequisite is unknown, but the quality byte has no control-flow or state-reference connection to that path.
