# G3 IQ capture-run validator

`validate_g3_iq_run.py` checks a completed run from
`research/g3_iq_capture_runbook.md`. It is host-only and read-only: it opens local
artifacts, computes hashes and S2 lane facts, and never invokes ADB or a network
client.

## Usage

From the repository root:

```sh
./.venv/bin/python tools/validate_g3_iq_run.py captures/g3-iq-<UTC>
./.venv/bin/python tools/validate_g3_iq_run.py --json captures/g3-iq-<UTC>
```

Exit status is `0` only when the run is valid. Status `1` means one or more
validation errors. JSON output keeps RF estimates as `null`; allocation, power,
CFO, SRO, and similar estimates belong in a separate analysis step.

## Run layout

```text
g3-iq-<UTC>/
  run.md
  manifest.jsonl
  001_pre-lower-control_r00_nfa04_bw5_cfg00103100_ant04_len140000.iq
  001_pre-lower-control_r00_nfa04_bw5_cfg00103100_ant04_len140000.status.txt
  001_pre-lower-control_r00_nfa04_bw5_cfg00103100_ant04_len140000.v1-pre.txt
  001_pre-lower-control_r00_nfa04_bw5_cfg00103100_ant04_len140000.v1-post.txt
  ...
  rejected/
    <matching artifacts for a rejected first attempt>
```

Accepted artifacts live at the run root. Rejected artifacts live only under
`rejected/`. A rejected attempt with no pulled payload omits its `.iq` file and
records `pulled_length`/`file_size` as `0` or `null` and `sha256` as `null` or an
empty string. Its three text sidecars are still required.

The validator fixes otherwise-unspecified control phase names as:

- `pre-lower-control`, `pre-upper-control`, `pre-off-signal`;
- `center`, `pair`, and alternating `lower`/`upper` for rounds 1 through 8;
- `post-off-signal`, `post-upper-control`, `post-lower-control`.

This produces the exact 38 accepted filenames and matrix order. Each sequence
has either accepted attempt 1, or rejected attempt 1 followed by accepted
attempt 2. Every accepted SHA-256 must differ from every earlier accepted or
rejected payload. A duplicate payload may appear only as a rejected stale
attempt; its replacement still needs a new hash.

## Manifest contract

`manifest.jsonl` contains one JSON object per attempt, in attempt order. Every
object uses these keys:

- identity: `run_id`, integer `sequence`, integer `attempt`, integer `round`,
  `role`, boolean `accepted`, and `rejection_reason`;
- artifact: canonical IQ `filename`, `sha256`, `file_size`,
  `requested_length`, `reported_length`, and `pulled_length`;
- host UTC: `host_utc_pre`, `iq_start_utc`, `iq_end_utc`, and `host_utc_post`;
- device: `g3` with `identity`, `firmware`, and `build`; `v1` with `identity`
  and `software_version`;
- capture: `nf`, `center_mhz`, `bw`, `sample_rate_sps`, `cfg`, `mask`, and
  `continuous`;
- evidence: complete `tune_status` and `iq_status`, nonempty
  `physical_setup`, and `video_link_anomaly`;
- telemetry: `telemetry_pre` and `telemetry_post`, each containing `sync`,
  `DlFreq`, `DlBw`, `DlMCS`, `DlTpt`, `dschNum`, `dschErr`, and `ssfn`.
  `RSSI*`, `RSRP*`, and `Noise*` values are checked as numeric when present;
- paired capture: mask `0x0c` records include
  `lane_mapping: {"lane0":"ANT2","lane1":"ANT3"}` and a nonempty, unique
  `simultaneous_pair_id`. Mask `0x04` records set both fields to `null`.

Integers may be JSON integers or base-prefixed strings such as `"0x0a18"`.
Timestamps must be timezone-aware UTC ISO-8601 values. The accepted bracket must
show `sync=1`, `DlFreq=2584`, `DlBw=5`, no `dschErr` increase, and an advancing
`ssfn` or `dschNum`; post telemetry must be timestamped within two seconds of IQ
completion.

The S2 payload check uses 8-byte frames of four little-endian signed 16-bit
values: ANT2 I/Q in lane 0 followed by ANT3 I/Q in lane 1. Accepted mask `0x04`
files require a nonconstant lane 0 and an all-zero lane 1. Accepted mask `0x0c`
files require both lanes to be nonconstant. These are ingestion checks, not RF
quality estimates.
