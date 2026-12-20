# FreeFPV: Caddx Vista / DJI Air Unit V1 → DJI Goggles 3

Research toward a **native, receive-only, direct-RF** Vista / DJI FPV Air Unit
V1 receiver on DJI Goggles 3 (`zv902`, firmware `01.00.1600`). The target is no
relay, no transmitter modification, no persistent radio firmware change, and no
working claim before real RF decode and video validation.

## Current result

**Direct Vista video on Goggles 3 does not work yet.** The G3 can record the
Vista waveform, and the V1 goggles provide a reference receiver, but exact
reference generation, equalization, scrambling, rate recovery, FEC, and media
framing are not complete. The included Tinkerglass module is a fail-closed
status console, not a live receiver.

## Progress by subsystem

| Subsystem | State | Evidence / next blocker |
|---|---|---|
| Owned-device root and identity | Complete | Vista LT150, Goggles V1 GL150, and G3 ZV902 verified in controlled sessions. |
| G3 receive-only IQ snapshots | Working | 30.72 MSPS, two-slot complex-int16 format; 5.333 ms per `0x140000` capture. |
| RF numerology | Strong | 20 MHz working model, 2048 FFT, 15 kHz bins, normal CP, 7 symbols/slot. |
| Allocation | Partial | Held-out evidence supports a broad `M≈1068–1092` region; exact width/offset remain unstable. |
| Reference family | Partial, repeatable | Frozen frequency-domain candidate scores about `0.235` on the newest held-out center captures versus null p95 about `0.100`. This does not prove stock LTE Zadoff–Chu. |
| Dual-antenna evidence | Partial | Simultaneous ANT2/ANT3 recover the same phase/root family with distinct antenna channels. |
| QAM/equalization | Blocked | No validated constellation or exact channel/reference model yet. |
| FEC primitives | Partial | LTE QPP parameters and permutation implemented and tested; on-air use, modulation, rate recovery, CRC24, and turbo details remain unresolved. |
| TBS lookup | Narrowed | For `DlBw=5`, profile-0 MCS 22 maps to column 20: selector 1 gives 39,232 bits; selector 2 gives 34,776 bits. Runtime selector is unknown. |
| CP diagnostic read | Closed | DUSS `09/26` reaches a CP command-6 no-op and times out; it is not a memory oracle. Command `09/27` is a write path and is excluded. |
| Vista AP H.264 lead | Reopened, unverified | Command 104 builds an encoded-stream side branch but publishes nothing until a post-arm SPS. A boot-armed experiment is being prepared. |
| G3 real-time data plane | Architecture only | Raw source is 245.76 MB/s versus measured USB about 25.52 MB/s. Reduction must happen on Sparrow2 before USB. |
| G3 application | Diagnostic only | `integrations/tinkerglass/vista_v1_rx` has no radio backend and fails closed. |
| Native direct video | **Not operational** | Requires PHY completion, bounded RX-only Sparrow2 product, transport/media decode, and on-device validation. |

## Progress ledger by commit

Every project commit must update this table. Entries describe the state after
that commit; identifiers use stable milestone names so the commit does not need
to amend itself with its own hash.

| Milestone / commit scope | Progress recorded in that commit | Remaining after that commit |
|---|---|---|
| `research-baseline` | Preserves corrected CP/DUSS traces, CEVA record-container tooling, held-out DMRS/allocation analysis, FEC/TBS audit, V1 IP negative result, partial dual-antenna G3 capture findings, replay data-plane code, validators, runbooks, relay source, and fail-closed Tinkerglass module snapshot. | Exact PHY mapping/reference, QAM, scrambling, rate recovery/FEC use, framing, real-time Sparrow2 reduction, and native video. |
| `publication-boundary-review` | Audits the baseline publication boundary, confirms the tracked tree contains no captures, dumps, firmware, nested-repository gitlinks, binary blobs, personal media, or sensitive-marker hits, expands ignore coverage for private artifacts and nested VCS metadata, and records the complete Tinkerglass module snapshot and license boundary. | Receiver technical blockers are unchanged: exact PHY mapping/reference, QAM, scrambling, rate recovery/FEC use, framing, real-time Sparrow2 reduction, and native video. |

## Repository layout

| Path | Contents |
|---|---|
| `research/` | Canonical findings, corrections, runbooks, architecture, and live-session reports. Start with `findings.md`, `consistency_audit.md`, and `live_session_20261210.md`. |
| `lab/v1lab/` | Offline IQ, timing, reference, cross-validation, replay data-plane, and confirmed QPP primitives. |
| `lab/tests/` | Synthetic and firmware-structure regression tests. |
| `tools/` | Static firmware analyzers, CEVA record mapper, capture validators, bounded operator scripts, and device inventory helpers. |
| `integrations/tinkerglass/` | Complete project-owned snapshot of the status-only `vista_v1_rx` module: manifest, source, module documentation, provenance, and AGPL terms. The upstream Tinkerglass runtime is not vendored. |
| `relay/` | V1-to-G3 USB relay reference source. It is not direct RF and is not the project goal. |
| `captures/`, `dumps/`, `firmware/`, `secrets/`, `work/` | Private/local artifacts; ignored at any depth and never published. |
| `external/`, `ref/`, `tinkerglass/` | Known local third-party checkout roots; ignored rather than vendored. Exact revisions are recorded in research notes. |

## Validation

From the repository root:

```sh
PYTHONPATH=.:lab .venv/bin/python -m pytest -q lab/tests
python3 tools/verify_sdr_debug_cp.py
python3 tools/verify_tbs_map.py
python3 tools/ceva_diff_map.py --min-bytes 64
```

The current offline suite passes 63 tests. Firmware-backed verifiers require
the locally extracted, ignored files under `work/fw/`; synthetic tests do not
publish those blobs.

## Safety and evidence rules

- Receive only. No pairing scans, transmitter modifications, unknown command
  enumeration, generic radio writes, or persistent modem firmware changes.
- Device writes require an explicit, bounded approval and an exact rollback.
- Never read, print, commit, or publish session keys or the `secrets/` tree.
- Never commit raw IQ, device dumps, firmware, personal media, packet captures,
  serial-number inventories, secrets, nested repositories, compiled binaries, or
  packaged build artifacts.
- Preserve negative results and corrections. Historical hypotheses must be
  labeled instead of silently becoming facts.
- Do not claim compatibility until the G3 decodes a real Vista RF stream and
  displays validated video through a reviewed receive-only implementation.

## Hardware connection notes

- Attach an antenna or suitable dummy load before powering a Vista or Air Unit.
- V1 and G3 may report the same placeholder ADB serial; identify them by current
  `transport_id` and product before every command.
- Browser WebUSB and native ADB can contend for a device. Use one owner at a
  time and remap transports after re-enumeration.
- G3 temporary root ADB and the research hook are volatile. A normal G3 power
  cycle returns to stock runtime.

## Licensing

The root project's original work is GPL-3.0. The project-owned
`vista_v1_rx` module is separately offered under AGPL-3.0-or-later; the bundled
GNU AGPL v3 terms are in `integrations/tinkerglass/AGPL-3.0.txt`. No upstream
Tinkerglass source is vendored. Third-party checkouts remain under their
respective licenses.
