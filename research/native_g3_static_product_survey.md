# Native G3 static receive-product survey

**Scope:** offline, local, read-only analysis. No device, network, internal tool,
secret, firmware acquisition, unknown-command scan, runtime register write, or TX
path was used or proposed.

## Result

No local artifact statically maps a stock, runtime export of post-FFT bins,
channel estimates, equalized symbols, demapper soft bits, LLRs, receive-FEC
inputs, or CRC-qualified transport blocks.

The strongest positive evidence is narrower:

- the Sparrow2 receive dump engine has one mapped product, post-decimation
  complex I/Q, at `0x731d8000`;
- OpenDJI/AnalG3N add reduced diagnostic products on top of that raw ring, but
  they are int8 I/Q or analog-FM phase bytes, not digital PHY intermediates;
- the Vista/Pigeon P1 CEVA images name `RxChEst` and `RxDemod` stages and contain
  LTE-derived rate-matching/QPP support data, but no receive-output buffer,
  descriptor, command, or host transport is mapped;
- stock Sparrow2 USB interface 7 is receive-only telemetry, interface 6 is a
  disabled crash-dump receiver, interface 8 is remote-file traffic, and
  interface 9 is a high-speed packet route. None is tied to a PHY array by the
  local static evidence;
- the apparent Vista DUSS memory-read command is a no-op in the collected CP
  image.

Therefore, there is currently **no evidenced receive-only read path for a
sub-20 MB/s digital PHY product**. A typed path can read the existing raw-IQ
ring without a caller issuing arbitrary writes, but the current hook both
programs the RX dump registers internally and exposes generic write commands on
the same ABI. It also has no mapped digital-PHY source buffer.

## Evidence boundary

Local source revisions examined:

| Tree | Revision |
|---|---|
| `ref/OpenDJI` | `61f3eccaaaef` |
| `ref/AnalG3N` | `2365b059a5ed` |
| `tinkerglass` | `c34912d383b7` |
| `ref/fuck-visor` | `8bcb9b728407` |

The `tinkerglass/mods/vista_v1_rx/` directory was already untracked and was not
modified. Its implementation explicitly has no DUSS, USB-radio, modem,
network, pairing, or firmware-control code
(`tinkerglass/mods/vista_v1_rx/app/vista_v1_console.c:1-9`), and its UI says it
cannot tune, pair, scan, transmit, or write radio memory
(`tinkerglass/mods/vista_v1_rx/app/vista_v1_console.c:61-71`).

The actual G3 Sparrow2 image payloads are **not present in this workspace**:

- the G3 dump records file names and sizes for the Sparrow2 profiles, including
  `wa521`, `za530_lite`, and `za530_pro`, but it is an inventory rather than a
  copy of those files (`dumps/g3-20261209-181836/firmware.txt:152-215`);
- `ref/fuck-visor/captures/sparrow2_1600/SHA256SUMS:1-9` lists expected image
  hashes, but that directory contains only the manifest;
- the dump configuration lists several supported profiles but does not prove
  which one produced a given receive product
  (`dumps/g3-20261209-181836/files/system/etc/dji.json:2609-2611`).

Consequently, the Sparrow2 conclusions below come from the checked-in hook
source, G3 descriptors/inventories, and prior local notes that cite plaintext
image disassembly. They could not be reverified against the missing G3 image
bytes in this pass.

`work/fw/` is a different target: the Vista/Pigeon P1 coprocessor set, with A32
RTOS plus X164/X450/X451 CEVA images. The provenance is explicit in
`research/ceva_handoff.md:1-7` and `research/ceva_tooling_notes.md:1-4`. It is
useful evidence for the V1 waveform producer, but its addresses and descriptors
must not be transferred to Sparrow2.

Evidence image hashes used here:

```text
500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97  work/fw/cp_RTOS.bin
a8a0749c82ecd981a3a527e0c18bf9cd88988d21ac8e69a2cf8902ba9264c62f  work/fw/cp_X450.bin
b02b18a9be2865cc47e1533fab5cecafdbadadf8d3a4d503d6b6c25393acf958  work/fw/cp_X451.bin
```

## Product evidence table

Rates are decimal MB/s. “Calculated” means a representation budget, not an
observed firmware product.

| Candidate | Static evidence and mapping | Rate relative to 20 MB/s | Receive-only exposure verdict |
|---|---|---:|---|
| Sparrow2 post-decimation I/Q DMA | L1C dump block `0x50020000`, destination `0x731d8000`, maximum `0x1e8000`, post-decimation selector `0x00103100`; two fixed complex-int16 antenna slots (`ref/OpenDJI/sdr/s2_ap_hook.c:65-77`, `ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:33-46,71-74`). “Post-filter”/“post” here means post-decimation baseband, **not post-FFT**. | 245.760 at the 30.72 MSPS two-slot target; a hypothetical compact one-antenna stream is still 122.880 (`research/native_g3_receiver_data_plane_budget.md:87-127`). **No.** | Custom typed commands can snapshot or stream it, but no stock read product is mapped. The raw stream arms/stops DMA by fixed internal register writes (`ref/OpenDJI/sdr/s2_ap_hook.c:520-615`). |
| OpenDJI `CMD_IQ_STREAM_I8=12` | Reads the raw ring, selects one lane, averages/decimates, saturates to complex int8, packs through `g_stream_buf[65536]`, and sends over `usb0bulk10` (`ref/OpenDJI/sdr/s2_ap_hook.c:269-406`). | Reported 6.01 at decimation 2 and 8.23 at decimation 1, capped at 4.12 MSPS (`ref/OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:101`). **Fits**, but it cannot preserve the 30.72 MSPS target. | Typed receive diagnostic, not a post-FFT or demapper product. It silently jumps ahead if the producer laps it (`ref/OpenDJI/sdr/s2_ap_hook.c:329-343`). |
| OpenDJI/AnalG3N command 15 analog product | OpenDJI uses ID 15 for per-sample FM phase bytes (`CMD_IQ_DEMOD_S8`; `ref/OpenDJI/sdr/s2_ap_hook.c:408-518`). The newer AnalG3N branch uses ID 15 for full-field FM bytes (`CMD_IQ_FIELD_FM`; `ref/AnalG3N/sdr/s2_ap_hook.c:83-98,1701-2033`). The ID is therefore branch-specific. | One byte/sample is 15.36 at 15.36 MSPS, but 30.72 at the target 30.72 MSPS. **Fits only at the analog 10 MHz rate.** | Typed receive diagnostic, but analog-specific and not usable as a digital FFT/demapper product. |
| Pigeon X450 channel-estimation stage | `DL RxChEst runs longer than 1.2ms` is at raw `0x75998`, type-2 logical `0x11ab3538`; the old image maps it to `0x11ab3428`. These are data strings, not code xrefs (`research/ceva_offline_analysis.md:182-192,360-381`). | A calculated 1,092-bin reference-only export would be 8.736 as ci16 or 4.368 as ci8. A full 14-symbol grid would be 61.152/30.576. | **No mapped output.** No buffer address, size, descriptor, producer xref, command, or transport is established. |
| Pigeon X451 receive-demod stages | Current-image strings map to type-2 `DL RxDemod` `0x11fb3a58`, `UL RxDemod` `0x11fb3a78`, primary-task message `0x11fb3d1c`, secondary-task message `0x11fb3d44`, modulation error `0x11fb3968`, and unsupported-modulation text `0x11fb3aec`. | A calculated `Qm=6` 2-bit LLR stream near 1,092 bins is 19.656; hard bits are 9.828. Four-bit LLRs are 39.312. | **No mapped output.** The six X164/X450/X451 images have no exact semantic string labels for `LLR`, `soft-bit`, `demapper`, `RxBrp`, or `RxFec`; absence of labels does not prove absence of code. |
| Pigeon LTE-derived rate matching/FEC support | X451 contains the 32-column LTE sub-block permutation, all 188 QPP rows, and a CRC16 table; X164 says `RM code with Multi TBs!`. The visible BRP descriptor labels are `DdTxBrp*`, explicitly TX, not receive (`research/fec_offline_audit.md:23-35`; `research/ceva_offline_analysis.md:194-213,303-342`). | `DlBw=5` and initialized profile 0 fix row 2 / column 20. The unresolved selector gives 39,232 bits (4.904 MB/s at one TB/ms) for selector 1 or 34,776 bits (4.347 MB/s) for selector 2; two TBs/ms are 9.808 or 8.694 MB/s. All fit, but runtime selection and on-air use remain unresolved (`research/fec_offline_audit.md:67-145`). | **No receive product.** No Rx-FEC/BRP descriptor, decoded-TB buffer, CRC-qualified queue, or read command is mapped. TX BRP is out of scope and cannot be used as evidence for RX. |
| Pigeon CPDSP/CPARM diagnostic elog | Saved logs decode cleanly, but X164/X450 payloads top out at 38/46 bytes; the 206-byte records are structured telemetry, not 1,200/1,387/2,048-element arrays (`research/findings.md:39-44`). | Low rate, therefore fits, but has no relevant vectors. | Receive-only telemetry is possible, but the product is event telemetry rather than channel estimates, symbols, or soft bits. |
| Sparrow2 `S2Whole` telemetry | Stock interface 7, `/bulk/s2_da`, endpoint `0x88` IN / `0x08` OUT, `recv:true`, 512 KiB channel buffer (`dumps/g3-20261209-181836/files/system/etc/dji.json:2624-2630`). Local analysis identifies `0x64f6` framing and 64 opcodes but no raw I/Q or frequency field (`ref/OpenDJI/findings/sdr/radio-control-and-telemetry.md:52-56`). | Not quantified here; no PHY vector rate is evidenced. | **Read-only-capable but wrong product.** No opcode is mapped to post-FFT/channel/soft-bit data. |
| Sparrow2 crash dump | Stock interface 6, `/bulk/s2_sdrdump`, endpoint `0x87` IN / `0x07` OUT, configured `recv:true` but `status:0`; output is AP/CP/L1C/DSP crash files (`dumps/g3-20261209-181836/files/system/etc/dji.json:2632-2645`). | Event-based, not a sustained stream. | **Not a live receive product.** It is device-initiated fault-dump framing, not a command-addressable diagnostic DMA (`ref/OpenDJI/findings/sdr/radio-control-and-telemetry.md:56`). |
| Stock interface 9 high-speed route | `/bulk/e3t_sys-s2_hs`, endpoint `0x8a` IN / `0x0a` OUT, interface 9. It is statically selected for route targets such as `ve_air`, `bvision`, and `s_to_p_air`, including `protocol:"hp"` entries (`dumps/g3-20261209-181836/files/system/etc/dji.json:1321-1335,1546-1579`). | Unknown. | **Transport only.** No local descriptor, command, or handler ties its payload to any PHY intermediate, so it cannot be called an LLR/TB path. |
| Tinkerglass `vista_v1_rx` | Status UI only; no radio backend (`tinkerglass/mods/vista_v1_rx/README.md:6-17`). | None. | Fail-closed; it exposes no data path. |

## Statically evidenced USB map

All stock entries below are for `2ca3:1020`. Decimal endpoint values in
`dji.json` are shown in hex.

| Interface | OUT / IN | Local name | Statically evidenced role |
|---:|---:|---|---|
| 4 | `0x05` / `0x85` | `/bulk/s2` | Stock DUSS/MB packet routes; no IQ/FFT command is mapped (`dumps/g3-20261209-181836/files/system/etc/dji.json:1181-1203`). |
| 6 | `0x07` / `0x87` | `/bulk/s2_sdrdump` | Disabled, receive-configured crash dump (`dumps/g3-20261209-181836/files/system/etc/dji.json:2632-2645`). |
| 7 | `0x08` / `0x88` | `/bulk/s2_da` | Receive-configured S2Whole telemetry (`dumps/g3-20261209-181836/files/system/etc/dji.json:2624-2630`). |
| 8 | `0x09` / `0x89` | `/bulk/s2_remotefile` | Remote-file route (`dumps/g3-20261209-181836/files/system/etc/dji.json:1188-1193`). |
| 9 | `0x0a` / `0x8a` | `/bulk/e3t_sys-s2_hs` | High-speed packet route; no PHY content descriptor (`dumps/g3-20261209-181836/files/system/etc/dji.json:1330-1332,1550-1579`). |
| 10 | `0x0b` / `0x8b` | `usb0bulk10` | Unused stock interface opened by the custom AP hook; VID/PID/interface/endpoints are hard-coded in the host daemon (`ref/OpenDJI/sdr/s2_sdr_daemon.c:90-119`). |

The custom interface-10 protocol is not a stock Sparrow2 product descriptor.
Its relevant OpenDJI IDs are:

| ID | Name | Static effect | Suitability |
|---:|---|---|---|
| 3 | `CMD_W32` | Generic 32-bit write; only two known TX ranges are blocked (`ref/OpenDJI/sdr/s2_ap_hook.c:157-162,825-835`). | Exclude. |
| 4 | `CMD_READ_MEM` | Arbitrary address and length, capped at `IQ_DUMP_MAX` (`ref/OpenDJI/sdr/s2_ap_hook.c:837-842`). | A generic read, not a typed product; no desired buffer is known. |
| 5 | `CMD_IQ_CAPTURE` | Typed raw-IQ capture to `0x731d8000` (`ref/OpenDJI/sdr/s2_ap_hook.c:844-848`). | Snapshot only; raw rate is too high. |
| 7 | `CMD_IQ_ARM_ONLY` | Arms raw capture and returns status plus the first 16 data bytes (`ref/OpenDJI/sdr/s2_ap_hook.c:865-879`). | Diagnostic metadata only. |
| 8 | `CMD_W32_BATCH` | Generic address/value writes (`ref/OpenDJI/sdr/s2_ap_hook.c:881-893`). | Exclude. |
| 12 | `CMD_IQ_STREAM_I8` | Reduced complex-int8 diagnostic stream. | Fits measured link rate, but loses full-rate input and is not post-FFT. |
| 13 | `CMD_IQ_STREAM_RAW` | Zero-copy raw ring follower. | Measured USB is 25.52 MB/s; target source is 245.76 MB/s. |
| 15 | Branch-specific analog FM bytes | OpenDJI phase stream; AnalG3N full-field FM stream. | Analog only; do not assume one ABI across branches. |

## Read-path assessment

### Paths that do not require a caller-supplied generic write

1. **Interface 7 telemetry** is configured as receive-only at the host boundary,
   but its records are telemetry and no PHY array opcode is mapped.
2. **Interface 6 crash dump** is also receive-configured, but it is disabled and
   fault-triggered rather than a live product.
3. **Typed hook commands 5, 12, 13, and 15** do not accept arbitrary register
   addresses from the caller. They use fixed internal register sequences to arm
   the RX dump engine. Only commands 12 and the analog 15 products fit under
   20 MB/s, and neither is a full-rate digital PHY intermediate.
4. **`CMD_READ_MEM=4`** could copy an already-known buffer without a write, but
   no post-FFT/channel/LLR/FEC buffer is mapped. It is also an unbounded-address
   primitive rather than a positive product contract.

### Paths that are closed or unsuitable

- Vista DUSS group `0x09`, command `0x26` maps to CP class 3 command 6, whose
  dispatch entry is a no-op and emits no class-3 response. The paired DUSS
  command `0x27` reaches a real generic write handler and is outside scope
  (`research/sdr_debug_cp_trace.md:34-43,99-110`).
- The inline `DIAG recv DUMP_MEM_REQ` text at CP `0x10024d50` belongs to another
  internal path; it is not the dead DUSS read handler
  (`research/sdr_debug_cp_trace.md:22-32`).
- The current interface-10 hook cannot be treated as a strict read-only backend
  because the same binary exposes `CMD_W32` and `CMD_W32_BATCH`. A future typed
  receiver build would need to omit those commands entirely, not merely promise
  not to call them.
- The Pigeon `dmi_liveview_store` path exposes command-gated H.264 when AP1
  publishes it, not PHY intermediates; the related `dmi_data_video` producer is
  unproven (`research/dmi_video_paths_static.md:8-29,164-175`).
- G3 `/dev/dsp_core0` and `/dev/dsp_core1` exist
  (`dumps/g3-20261209-181836/devnodes.txt:40-41`), but no collected binary or
  descriptor ties them to the separate Sparrow2 radio DSP. Their presence is
  not evidence of a radio-PHY read path.

## Feasible rates are not existing products

At the 1,092-bin planning point, these calculated representations fit under the
cap:

| Representation | Calculated rate |
|---|---:|
| reference bins only, 2 symbols/ms, ci16 | 8.736 MB/s |
| reference bins only, 2 symbols/ms, ci8 | 4.368 MB/s |
| `Qm=6`, 2-bit LLRs, 12 data symbols/ms | 19.656 MB/s |
| `Qm=6`, packed hard bits, 12 data symbols/ms | 9.828 MB/s |
| selector-1 39,232-bit TB each millisecond | 4.904 MB/s |
| selector-2 34,776-bit TB each millisecond | 4.347 MB/s |
| two selector-1 TBs each millisecond | 9.808 MB/s |
| two selector-2 TBs each millisecond | 8.694 MB/s |

The unresolved selector therefore gives a 4.347–4.904 MB/s one-TB range or an
8.694–9.808 MB/s two-TB range. At the measured 25.52 MB/s USB rate, one TB takes
0.170–0.192 ms to transfer. Four-subframe Sparrow-side queues require
17,388–19,616 bytes and eight-subframe AP jitter rings require 34,776–39,232
bytes, before headers. Under the explicitly unconfirmed standard-LTE segmentation
model, the candidates span 6–7 code blocks and 104,904–118,356 turbo bits before
rate matching.

These are sizing points from
`research/native_g3_receiver_data_plane_budget.md:136-340`, not evidence that
firmware exports any of them. Full selected-bin ci16/ci8 grids are 61.152 and
30.576 MB/s and do not fit.

## Next static targets

Priority is based on expected ability to establish a producer, format, bounded
buffer, and read-only transport. None requires a device action, command scan,
runtime write, or TX.

1. **Restore only already-local, authorized Sparrow2 image bytes, if they exist
   elsewhere offline.** Do not fetch them. Match them to the manifest and exact
   G3 build/profile before analysis. Until then, claims based on the plaintext
   image notes cannot be independently reproduced in this workspace.
2. **Trace every L1C write to the dump selector/config word.** The current mapped
   values `0x00103100` and `0x00123100` select post-decimation and raw ADC. A
   static enumeration of all selector producers is the shortest path to proving
   or rejecting an undocumented post-FFT/channel-estimate dump tap.
3. **Map Sparrow2 L1C/DSP shared descriptors through `ipc.bin`/`share_info.bin`.**
   Start from the known RXDFE producer, FFT interrupt/task, and AP/DSP doorbells;
   require a bounded destination address, element width, cadence, and ownership
   transition before calling anything a product.
4. **Trace stock interface 9 end to end.** In already-collected
   `dji_sdrs_agent`, follow `/bulk/e3t_sys-s2_hs` from config attachment through
   `usbpri_host_recv` and protocol `hp` dispatch. In Sparrow2 AP, trace the
   corresponding `usb0bulk9`/`fwd_svc_data` producer. The current route table
   proves transport but not content.
5. **Finish Pigeon X450 receive-stage xrefs.** Decode enough XC4500 packet/control
   grammar to find type-1 references to type-2 `0x11ab32ec` (DL 5M sync),
   `0x11ab33f8` (`invalid rs type`), and `0x11ab3538` (`DL RxChEst`). This is the
   highest-payoff existing CEVA target (`research/ceva_handoff.md:170-180`).
6. **Trace the X450-to-X451 ICC message contract.** The adjacent
   `ICC MSG RING BUF` diagnostics and X451 `AlgoSc2RxPriTask`/`SecTask` labels
   suggest a task/message boundary, but no ring address or message ID is mapped.
   Recover the task switch and descriptor allocation before searching for data
   buffers.
7. **Find receive-side consumers of the confirmed X451 QPP/sub-block tables.** A
   code xref to type-2 `0x0000c150`, `0x0000c190`, `0x0000c308`, or
   `0x0000c480` would be stronger than the present TX-BRP strings. Do not use the
   `DdTxBrp*` path as a receive target.
8. **Resolve the observed runtime TBS selector from existing offline evidence.**
   The two direct callers of the copy function at `cp_RTOS`
   `0x4e764..0x4e850` and accepted selector values 1/2 are already established.
   The unresolved low byte of `0xfffc1064` chooses between 39,232 bits for
   selector 1 and 34,776 bits for selector 2 (`research/fec_offline_audit.md:37-145`).
9. **Classify the uncollected G3 DSP utilities only from an already-local system
   image.** The inventory names `dsp_dma_test`, `dsp_frwk_test`, `dspf_clt`,
   `ss_dsp_manager`, and `wlm_share_info_dump`
   (`dumps/g3-20261209-181836/bins.txt:221-223,471,730-731`). First determine
   whether they control the E3T application DSP or Sparrow2; do not infer radio
   relevance from names or `/dev/dsp_core*` alone.

A candidate should be promoted only after static evidence establishes all of:
producer stage, exact buffer/descriptor, record format, maximum rate, overwrite
semantics, stock or typed read command, endpoint, and an ABI with no generic
write, tune, scan, pairing, firmware, or TX operation.

## Offline reproduction performed

```sh
# Firmware hashes and source revisions
shasum -a 256 work/fw/{cp_RTOS,cp_X450,cp_X451}.bin
git -C ref/OpenDJI rev-parse HEAD
git -C ref/AnalG3N rev-parse HEAD
git -C tinkerglass rev-parse HEAD

# String evidence; offsets are physical locators until record reassembly
strings -a -t x work/fw/cp_X450.bin | grep -E 'RxChEst|fft m int'
strings -a -t x work/fw/cp_X451.bin | grep -E 'RxDemod|AlgoSc2Rx|modulation|Brp'

# Typed CEVA address mapping and deterministic prior verifiers
python3 tools/verify_sdr_debug_cp.py
PYTHONPATH=lab .venv/bin/python -m pytest -q \
  lab/tests/test_ceva_record_container.py \
  lab/tests/test_lte_fec.py \
  lab/tests/test_x164_packet_explorer.py
```
