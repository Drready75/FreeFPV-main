# FreeFPV: Caddx Vista / DJI Air Unit V1 → DJI Goggles 3

**Version courante : `0.1.0`**

Research toward a **native, receive-only, direct-RF** Vista / DJI FPV Air Unit
V1 receiver on DJI Goggles 3 (`zv902`, firmware `01.00.1600`). The target is no
relay, no transmitter modification, no persistent radio firmware change, and no
working claim before real RF decode and video validation.

> **Open source — MIT.** Anyone may use, modify, and build on this code, **but you
> must credit Eklavya Sehraway** (keep the copyright notice). See [`LICENSE`](LICENSE).
> Third-party checkouts under `external/`, `ref/`, and `tinkerglass/` keep their own
> licenses; DJI firmware blobs are DJI's and are included here only for private research.

## Current result

**Direct Vista video on Goggles 3 does not work yet.** The G3 recorded IQ during an active Vista–V1 link.
Offline analysis now recovers repeatable slot timing, an alternating-bin reference, and square-QAM symbols on selected recordings.
No Vista RF transport block has passed its integrity check. No video frame has come from this path.
See the [measurements, negative controls, and capture commands](research/vista_comb_receiver.md).
The [offline transport results and updated milestone table](research/pilot_transport_result.md) cover the pilot-based receiver, real packet trials, and independent video fixture.
The Tinkerglass module is a status console.

### How far we got, and the two walls that remain

Getting Vista RF onto the G3 directly needs to clear **two independent walls**, and
neither is fully down:

- **Wall 1 — PHY + data plane (recover the bits).** Strong progress: verified
  20 MHz LTE-style numerology, recovered slot timing, square-QAM symbols, and the
  FEC/turbo/CRC primitives (they reproduce synthetic blocks exactly). **But no real
  Vista RF transport block has yet passed its integrity check**, and the on-device
  path can't carry/decode a frame in real time (Sparrow2 ~25 MB/s USB vs. 122–245 MB/s
  raw). Exact reference/resource mapping, scrambling, and real-time reduction remain open.
- **Wall 2 — AES-256-CTR media encryption (prove the transform).** Even with perfect
  bits, channel-1 media records are AES-256-CTR encrypted. We have the chain mapped
  (secret_code → module_key → session_key → records) and `br_key` recovered, but the
  decryption transform has **never been verified against ground truth**, because no
  key↔ciphertext↔cleartext triple from one session exists yet.

The newest work attacks Wall 2 with a **decisive, TX-side known-plaintext test**
(`tx-known-plaintext/`): the stock `dmi_liveview_store` tee exposes the Vista's own
H.264 encoder output *before* encryption, so a correctly-decrypted record must appear
as a contiguous byte run inside it. `kp_match.py` (self-test passing) performs the
match offline; `RUNBOOK.md` is the fail-closed, approval-gated capture. **Status:** the
tee currently yields 0 bytes (an SPS-gate the branch waits for after arming); the
corrected arm-cold → trigger-SPS ordering is an untested hypothesis. Cracking this
verifies the **cipher model** (TX-side) — necessary to build an RX decryptor, but on
its own it does not put a picture on the G3; Wall 1 still stands.

## Progress by subsystem

| Subsystem | State | Evidence / next blocker |
|---|---|---|
| Owned-device root and identity | Complete | Vista LT150, Goggles V1 GL150, and G3 ZV902 verified in controlled sessions. |
| G3 receive-only IQ snapshots | Working | Older files support the two-slot layout. In the later accepted batch, consecutive complex-int16 words give much stronger prefix prediction. The physical lane assignment and sample clock still need an independent measurement. |
| RF numerology | Strong | 20 MHz working model, 2048 FFT, 15 kHz bins, normal CP, 7 symbols/slot. |
| Allocation | Partial | L1C builds a four-lane, 1096-element int8 DSP grid. On selected recordings an RF test spans bins −600 to +600 with DC omitted. The scheduled downlink resources and their order are still unknown. |
| Waveform type | Strong partial on clean IQ | A gain-1 active Vista dataset passes the rail gate. A training scan selected `M=1356, offset=-16`; the frozen hypothesis transferred to three clean held-out captures with inverse-DFT kurtosis `1.9640` versus null p05 `1.9665` (`p=0.0389`). This supports cross-subcarrier phase structure consistent with DFT spreading, not an exact transform width. |
| Reference family | Partial over-the-air recovery | In the gain-1 held batch the `128/601` chirp on alternate bins predicts withheld pilot tones on 83/176 candidate symbol bands, versus 0/1,008 on other symbol indices. The earlier `M=1092,+12` result applies to a different sample interpretation. |
| Dual-/multi-antenna evidence | Multiple receive masks recorded | The mask survey found strongly correlated words for RX0+ANT2 (`0x05`). The consecutive-word timing result means word-to-antenna identity cannot be inferred from their correlation alone. |
| QAM/equalization | Partial on recorded RF | A half-index `128/601` comb predicts data phase without a separate phase fit on each data symbol. Across 23 accepted files, 182 of 1,380 tested rows passed the fixed RMS test at 64-QAM. Neither phase control passed at 64-QAM. Absolute bit orientation, resource order, and the actual schedule remain open. |
| FEC and modulation primitives | LTE reference path works; no Vista RF block | X451 table identity and the internal nested MCS field are verified. Rate recovery, iterative turbo decode, and segmented CRC checks reproduce independently encoded synthetic blocks of 34,776 and 39,232 bits. No tested real block passed. |
| TBS lookup | Narrowed | For `DlBw=5`, profile-0 MCS 22 maps to column 20: selector 1 gives 39,232 bits; selector 2 gives 34,776 bits. Runtime selector is unknown. |
| CP diagnostic read | Closed | DUSS `09/26` reaches a CP command-6 no-op and times out; it is not a memory oracle. Command `09/27` is a write path and is excluded. |
| Public CEVA tooling | Early partial tooling | Public X1622 tables provide exact 16-bit labels, masked 32-bit family hints, and one validated branch displacement. Rockchip `CevaFirmwareGenerator` confirms code/data separation and 16-byte code packing but requires licensed `coffutil.exe`; it is not a decoder and its full 16-byte reversal scores worse on DJI code. X1643 packet boundaries/xrefs and XC4500 operands remain untrusted. |
| G3 Sparrow2 CP path | Static fragment route to radio AP | CP/CP2 loads matched each other but not the signed header checksum. CP `mac_rx` accepts the `0x0905` pointer/length handoff. RLC classes 9–12 use service 11 and internal IPC queue 10 (CP → Sparrow2 AP). Neither the host interface nor a transport CRC is established. |
| Vista AP H.264 lead (`dmi_liveview_store`) | Tee validated statically; capture blocked on SPS gate | Command 104 builds an encoded-stream side branch but publishes nothing until a post-arm **SPS** (offline packetizer replay confirms: SPS→type-1 start, IDR alone→nothing). Prior runs armed into a running stream → 0 bytes. Encoder runs without the V1, so link-up is only a candidate SPS trigger. Corrected two-phase arm-cold runbook in `tx-known-plaintext/RUNBOOK.md`. |
| Wall 2: AES-256-CTR media (TX known-plaintext) | Verifier built + self-tested; awaits a non-empty tee dump | `tx-known-plaintext/kp_match.py` decrypts a record span (both counter conventions) and substring-searches the tee's cleartext H.264; a hit proves the transform for that record. Blocked only by the `dmi_liveview_store` SPS gate above. Tee loses record boundaries, so verify with several records. TX-side: proves the cipher, not a G3 picture. |
| G3 upper liveview path | Header and physical backend recovered | Stock WLM uses a 16-byte `0x6d` header with CRC-8/MAXIM over bytes 0..14; `pkt_len` includes the header. Data type 0 reaches Sparrow2 `2ca3:1020` USBV2 interface 3, endpoints `0x84/0x03`, through a caller-owned pointer/capacity/actual-length descriptor. The remaining boundary is CP/RLC data to WLM packet construction. |
| G3 real-time data plane | Architecture only | At 30.72 MS/s, one full-rate complex-int16 stream needs 122.88 MB/s and two need 245.76 MB/s. Both exceed measured USB throughput of about 25.52 MB/s. Sparrow2 must reduce the stream before USB. |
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
| `stale-capture-and-sps-runbook` | Traces G3 status-zero captures to fail-open reuse of the persistent IQ destination, adds fail-closed host classification/tests and a reviewable AnalG3N hook patch, and reconstructs the Vista command-104 marker lifecycle plus a bounded cold-boot SPS capture runbook. | The patched hook still needs a separately approved volatile deployment/test; command 104 still has an AP/CP startup race; exact PHY mapping, QAM, scrambling, FEC/framing, and native G3 video remain unresolved. |
| `volatile-g3-iq-isolation` | Deploys the patched hook only in G3 RAM, validates four distinct capture states without a stale replay, restores the original on-device hook, and reverts to `STOCK_DIGITAL`. | The no-start condition was not reproduced; exact RF reference/resource mapping, constellation recovery, scrambling, FEC/framing, and native G3 video remain unresolved. |
| `direct-rf-static-and-mrc` | Hash-pins and verifies the separate RNDIS/GND command-106 UDP path, confirms CP provenance of command-104 task/signal/channel labels, rejects the float32 throughput correction, runs leakage-controlled dual-antenna MRC/QAM null tests, and adds the first conservative public X1622/X164 family lookup tool. | No coding-ready constellation or trusted CEVA string xref exists; XC4500 decoding, exact reference/resource mapping, scrambling, FEC/framing, and real-time Sparrow2 reduction remain blockers. |
| `iq-clipping-audit` | Detects a 60x--104x pile-up at the Sparrow2 ±2047 rails, downgrades the prior dual-antenna negative result to capture-limited, adds a raw-code quality gate, and validates a frozen clipping-matched data-phase result (`M=1440`, held-out `p=0.0039`) consistent with wider DFT spreading. | Collect an unclipped, gain-controlled 2584/Bw5 dual-antenna dataset, then resolve the broad 1356--1440 transform region and recover a channel/QAM model. |
| `plaintext-extraction-preflight` | Verifies and executes the public stock-LK/UART path, parses current fw1600 destinations without exposing key fields, extracts checksum-valid L1C/L1C2/DSP plaintext, restores stock Sparrow2, and pins receive task/RS/FFT anchors for offline tracing. | Recover exact L1C↔DSP message fields, reference/resource mapping, and a bounded post-FFT/LLR/TB export contract. |
| `vistarx-live-path` | Adds a host-tested ring-follow producer (overrun/loss accounting), wires `vistarx live` (ring → handoff consumer → decoder, 8 ms spans), the G3 usbfs live source (interface 10, `CMD_IQ_STREAM_RAW`, 8 MiB local ring, drain on close), diagnostic counters, and WSL/Windows helper scripts to attach the G3 and re-arm ADB/hook/radio (`docs/G3_SESSION.md`). | The live path runs (`complete`/`loss` reported) but `grants` and `verified_transports` are still 0; `loss` is the 32 ms handoff queue overflowing; live decode and real-time delivery remain open. |

## Repository layout

| Path | Contents |
|---|---|
| `research/` | Canonical findings, corrections, runbooks, architecture, and live-session reports. Start with `findings.md`, `consistency_audit.md`, and `live_session_20261210.md`. |
| `lab/v1lab/` | Offline IQ, timing, reference, cross-validation, replay data-plane, and confirmed QPP primitives. |
| `lab/tests/` | Synthetic and firmware-structure regression tests. |
| `tools/` | Static firmware analyzers, CEVA record mapper, capture validators, bounded operator scripts, and device inventory helpers. |
| `integrations/tinkerglass/` | Complete project-owned snapshot of the status-only `vista_v1_rx` module: manifest, source, module documentation, provenance, and AGPL terms. The upstream Tinkerglass runtime is not vendored. |
| `patches/` | Reviewable project changes against ignored third-party checkouts; currently includes the fail-closed AnalG3N G3 IQ patch and build provenance. |
| `relay/` | V1-to-G3 USB relay reference source. It is not direct RF and is not the project goal. |
| `tx-known-plaintext/` | TX-side AES-CTR known-plaintext verifier (`kp_match.py`), the arm-cold capture runbook, and README. |
| `captures/`, `dumps/`, `firmware/`, `secrets/`, `work/` | Private/local artifacts; ignored at any depth and never published. |
| `external/`, `ref/`, `tinkerglass/` | Known local third-party checkout roots; ignored rather than vendored. Exact revisions are recorded in research notes. |

## Validation

From the repository root:

```sh
PYTHONPATH=.:lab .venv/bin/python -m pytest -q lab/tests
python3 tools/verify_sdr_debug_cp.py
python3 tools/verify_tbs_map.py
PYTHONPATH=.:lab .venv/bin/python tools/verify_pigeon_phy_control.py
PYTHONPATH=.:lab .venv/bin/python tools/verify_g3_cp_loaded.py
python3 tools/ceva_diff_map.py --min-bytes 64
PYTHONPATH=.:lab .venv/bin/python tools/verify_g3_plaintext_phy.py
PYTHONPATH=.:lab .venv/bin/python -m tools.verify_pigeon_qam
```

The current offline suite passes 188 tests. Firmware-backed verifiers require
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
- Helper scripts: `tools/g3_attach.ps1` (Windows PowerShell admin — binds and
  attaches the G3 `2ca3:0020` to WSL through usbipd-win) then
  `bash tools/g3_up.sh [--bringup] [--radio]` in WSL (re-enables volatile ADB root,
  optionally re-runs the OpenDJI hook bring-up, optionally arms hold / bw 5 /
  tune 0xa20 / gain 1). They automate the connection steps only; they do not
  change the release-gate truth. Run the attach script as
  `powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\g3_attach.ps1`
  (the bypass is per-process; the default execution policy blocks `.ps1`).
  Full session runbook and known pitfalls: [`docs/G3_SESSION.md`](docs/G3_SESSION.md).

## Licensing

**The original work in this repository is licensed MIT — see [`LICENSE`](LICENSE).**
You may use, copy, modify, and distribute it freely, including commercially, **provided
you keep the copyright notice and credit Eklavya Sehraway.**

Scope and exceptions (MIT cannot relicense code that isn't the author's):
- Third-party checkouts under `external/`, `ref/`, and `tinkerglass/` remain under
  their **own** licenses (e.g. GPL/AGPL/MIT as declared in each).
- The `integrations/tinkerglass/vista_v1_rx` module, if derived from AGPL upstream,
  remains **AGPL-3.0-or-later** (`integrations/tinkerglass/AGPL-3.0.txt`).
- DJI firmware images and device dumps are **DJI's** copyrighted material, included
  only for private interoperability research on the author's own hardware.
