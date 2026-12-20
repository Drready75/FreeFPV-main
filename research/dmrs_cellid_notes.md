# DMRS / cell-ID / scrambler-init notes (DJI P1 "Pigeon" V1 PHY)

Scope: static analysis of cp_RTOS.bin (ARM A32, va = file + 0x10020000) and the Ceva images cp_X164/X450/X451.bin
(data tables and strings only, no Ceva disassembler), plus a read-only look at the existing IQ captures in
captures/vista_mcs22 (reusing lab/v1lab). No ADB or device access.
Tags: [CONFIRMED] = verified against firmware bytes or measured on captures; [LIKELY]; [GUESS]; [ASSUMED-LTE] = LTE-standard
value NOT read from the firmware.

> **Historical capture-analysis notice:** sections 1.2 and 1.3 preserve the earlier
> single-width/single-capture interpretation. Later held-out validation searched width and offset,
> found a broad unstable region around 1068--1092, and found the direct-frequency bounded model
> better than one extra DFT. That comparison does not prove a standard Zadoff--Chu sequence. See
> `research/dmrs_cross_capture_validation.md` and `research/dmrs_metric_reconciliation.md`.

## Record-container correction

The CEVA images are typed 32-byte-header record containers, not flat files. Raw
offsets retained below are physical locators only. Correct X450 string data
addresses are type 2 `0x11ab33f8` (`invalid rs type`) and `0x11ab3538`
(DL RxChEst timeout). X164 sync/cell-search labels are type 2 `0x1164bfe0`
and `0x1164f0e8`. X164/X451 BRP data blocks are type 2
`0x1164c894:0x1164ca7e` and `0x11fb3694:0x11fb387e`. No CEVA instruction,
caller, or string xref has been decoded.

## Bottom line

| Parameter | Status |
|---|---|
| DMRS base sequence / hopping / cyclic shift | **NOT found in firmware.** The bare second-difference test lacks a direct-ZC signature; later bounded testing favors direct frequency mapping over one extra DFT but does not prove standard ZC. Per-slot hopping is not established (section 1). |
| N_cell_id | **NOT found.** No literal, no string, no config field located (section 2). |
| Scrambler c_init / Gold generator | A bit-exact 31-bit LTE-form Gold generator exists at `0x100382b4`, including `Nc=1600`. Its only direct consumer builds a 40-entry two-frequency/two-bandwidth hopping schedule. The payload descrambler seed and use remain **NOT found** (section 3). |

Nothing below is an invented constant. Everything under "firmware" is a negative result.

## 1. DMRS

### 1.1 Firmware searches (all negative)
- LTE short-sequence table (36.211 Table 5.5.1.2-1, u=0 row `-1 1 3 -3 3 3 1 1 3 1 -3 3`, and u=1): searched as int8/int16/int32, LE and BE, and with +3 offset, in all four images. Not present. [CONFIRMED absence]
- Prime-length table (largest prime below 12*m: 31,47,59,71,89,107,113,139,179,191,211,239,283,293,317,359,383,431,479,523,...): searched any 6 consecutive entries as u8/u16/u32 LE/BE. Not present. [CONFIRMED absence]
- Scan of every image for runs of >=24 int16 (I,Q) pairs with constant magnitude and >=60% distinct values found only X450 type-2 twiddle material. The 1024-entry table is at logical `0x0002a000:0x0002b000` (raw locator `0x44d20`). Broader raw hits at `0x42d6a-0x4626e` cross record boundaries and must be re-read logically. They are linear-phase FFT/DFT twiddles, not stored ZC/CAZAC tables. [LIKELY identity / CONFIRMED bytes]
- DSP-side strings that exist in X450 type-2 data: `invalid rs type` (`0x11ab33f8`), `DL RxChEst runs longer than 1.2ms` (`0x11ab3538`), and `Not Support DL 5M Sync!` (`0x11ab32ec`). The words suggest RS/channel-estimation/sync vocabulary, but no code consumer or selector has been identified without validated XC4500 operand decoding. [CONFIRMED strings; no xref]
- ARM side (cp_RTOS): no strings for dmrs/cell/pci/nid/scram/cinit/gold/rnti. The only L1C-facing config code in dji_hlc.c (0x13fa8 "reset" message, 0xb4 bytes; 0x15db0 history ring; log strings at 0x1548d8/0x191120 "snd l1 reset info ... pd sync[..] pr sync[..]") carries frequency/bandwidth/sync fields (r7/r8 = the two u16 freq values from DjHlcSndUpdateDLSyncFreq), not a cell ID. [LIKELY]

### 1.2 Historical capture interpretation (captures/vista_mcs22/s_01..s_12, MCS22, Vista ch2; method: lab/v1lab slot timing + FFT grid)
All [CONFIRMED on our captures], independent of the firmware:
1. **DMRS symbol is slot-symbol index 3.** Per-symbol-index cross-slot |Y| correlation is 0.5-0.86 for idx 3 vs 0.2-0.3 for every other index.
2. **The DMRS is NOT constant modulus across subcarriers.** Coefficient of variation of |Y| across subcarriers is 0.65 for idx 3 vs 0.51-0.53 for data symbols. Averaged over ~7 slots the DMRS |Y| profile stays rough (cv 0.64) and is only weakly correlated (0.3) with the smooth |H| estimated from data symbols (cv 0.28). So the DMRS itself has Rayleigh-like magnitude across frequency.
3. **The bare frequency-domain ZC second-difference test is negative.** For a ZC with root q and length N, y(n+1)y(n-1)/y(n)^2 = exp(-j2*pi*q/N), constant. Mean over 575 subcarriers is 0.02-0.06 (noise floor ~0.04) for every symbol; for slot-pair ratios with unrelated slots it is also ~0.03. This rejects an unmodified contiguous direct-ZC interpretation under that tested mapping. It does not reject every generated root-family correlation or prove an extra transform.
4. **Time domain of the DMRS is noise-like**, not a CAZAC impulse/flat envelope (peak/mean 1.9 vs 2.2 for a data symbol).
5. **The DMRS is repeated, not hopped, in the dominant class.** In a single capture most idx-3 symbols are mutually coherent (|sum(Y_a*conj(Y_b))|/sum|Y_a||Y_b| = 0.85-0.99; the ratio D_a/D_b has a constant phase of about -2 rad over the whole 300-1750 band). In s_01 three slots (abs. slots 0, 1, 9) are incoherent with the main class and with each other (0.02-0.06): at least some slots carry a different sequence. This is consistent with the user's "changes per slot" only for those slots; the bulk of slots share one sequence per link state.
6. **The same dominant sequence appears in independent captures.** Cross-capture coherence of the class-averaged idx-3 sequence is 0.9-0.99 between many pairs (s_01/s_04/s_05/s_08/s_09/s_11, and another cluster s_02/s_06/s_07/s_12). The residual loss is expected from timing-slope/phase drift, which this metric does not remove. Two clusters may be two sequence classes or two timing/channel states: not resolved.
7. **Historical fixed-width hint:** if the DMRS is the DFT of a constant-modulus time-domain QPSK/ZC vector (DMRS = same DFT-spread chain as data with a known payload), a flatness scan of the IDFT magnitude over (start, M) gives the lowest spread at M=1201 (cv 0.317 vs ~0.355 at M=1194-1208, 0.46 median) at start bin 307. That is only ~10 percent better than neighbours and the start bin (307..1507) is not centred on DC. Later held-out work found a broad, unstable 1068--1092 region instead; 1201 is not a final allocation. [GUESS, probably spurious]

### 1.3 Consequences for the receiver
- **Practical route (works now):** the dominant DMRS is a fixed sequence across slots and captures, so use a measured template: coherent-average idx-3 symbols of the dominant class (after common-phase and timing-slope alignment) over many captures, and divide the unknown channel out by comparing with the template. Caveat: the template contains H(f) of the capture it came from, so it must be built from one capture at a time (or equalised first by the cross-capture ratio). A cleaner path is the slot-pair ratio D_a/D_b, which is channel-free and already reveals the relative sequence.
- **Parametric route (unresolved):** neither LTE UL ZC nor LTE short sequences were found as stored firmware data, and the bare second-difference ZC fit fails on air. Later bounded testing makes the direct-frequency generated family the better tested model relative to one extra DFT, but still does not identify the transmitted standard. Candidate Gold, PN, or ZC generators still need validation against the CEVA code/hardware and held-out captures.
- [ASSUMED-LTE] for any generator you try: ZC root q = floor(qbar+1/2)+v*(-1)^floor(2*qbar), qbar = N_zc*(u+1)/31, group-hopping f_gh = (sum c(8*ns+i)*2^i) mod 30 with c_init = floor(N_id/30). Not confirmed for this PHY, and capture item 3 argues against it.

## 2. N_cell_id

- No string containing cell/pci/nid exists in cp_RTOS or the DSP images except `P_HLC_L1C_CELL_SEARCH_REQ error` at X164 type 2 `0x1164f0e8` and telemetry-level RSRP/SINR words. [CONFIRMED]
- X164 also contains `SYNC_PROC_DL` / `SYNC_PROC_UL` labels in type-2 data (`SYNC_PROC_DL` at `0x1164bfe0`). Their relationship to executable sync/cell-search code is plausible vocabulary, but no xref or result storage has been decoded. [CONFIRMED strings; no xref]
- ARM hlc pairing path logs `rcv peer_req from gnd=%x`, `uav=%x snd peer_set`, `gnd=%x, peer to connect` (cp_RTOS 0x41750, 0x41770, 0x41c1c, 0x41c54, 0x4235c, 0x4237c): the air and ground units exchange 32-bit `%x` node IDs during pairing. The most plausible source of any per-link scrambling/ID input is this pair ID or the air-unit serial, not a fixed global cell ID. [GUESS, no code path traced to the PHY]
- There is no sign of a 504-hypothesis search constant (searched ARM for cmp/mov #503/#504 near scrambler-like shifts: only unrelated hits). [CONFIRMED absence in ARM]
- Best hypothesis: N_cell_id (or its equivalent) is derived from the pairing ID in the DSP at link set-up. Capture-based way to pin it: once the PN generator family is known, hypothesise c_init formulae and test against the repeated DMRS template above (the template is the ground truth to match).

## 3. Gold generator found; payload descrambler remains open

- ARM function `0x100382b4` is a bit-exact 31-bit Gold generator. It initializes
  the `{0,3}` LFSR to 1 and the `{0,1,2,3}` LFSR from its 31-bit input, advances
  to `Nc=1600` (`cmp r2,#0x640` at `0x10038310`), then emits one XOR bit per
  `u16` output element. [CONFIRMED code]
- Its sole direct caller at `0x10038420` requests 40 bits from context seed
  `+0x70`. Each bit selects either frequency/bandwidth pair `+0x9c/+0xa0` or
  `+0x9e/+0xa2`; the selected 40-entry schedules are written at `+0xa8` and
  `+0x148`. Nearby initialized frequencies include 1010, 1067, 2550, 2559, and
  2653. This is frequency/resource hopping, not payload XOR. [CONFIRMED]
- Seed setter `0x10036e88` mirrors its input to context `+0x70`; pairing handlers
  pass 32-bit peer-message fields into it. Pair identity therefore seeds this
  hopping sequence, but no path connects the same seed to payload scrambling or
  DMRS generation. [CONFIRMED seed flow / no payload claim]
- The earlier static bitstream searches remain valid as absence results: no
  stored Gold output stream or post-`Nc` register-state literal was found. The
  generator is constructed in ARM instructions, which those searches could not
  detect.
- The BRP diagnostic labels form a 490-byte type-2 data block shared by X164 and
  X451. No instruction reference, descriptor write, payload `c_init`, or
  descrambling buffer has been recovered from that block. [CONFIRMED data / no xref]
- [ASSUMED-LTE] only for candidate testing: PDSCH `c_init =
  n_RNTI*2^14 + q*2^13 + floor(ns/2)*2^9 + N_cell_id`. The recovered hopping
  generator proves the recurrence implementation, not this seed formula or its
  use on Vista payload data.

Reproduce the code anchors with:

```sh
PYTHONPATH=.:lab .venv/bin/python tools/verify_pigeon_phy_control.py
```

## 4. Where to continue (ranked by payoff)

1. **Use a validated CEVA decoder on reassembled type-1 ranges, then search for references to the typed logical data targets.** X450 targets are `0x11ab33f8` and `0x11ab3538`; X164 targets include `0x1164f0e8` and the BRP block. Do not load record headers or infer xrefs from proximity.
2. **Use the completed record-aware release/core maps as translation aids only.** X450/X451 release maps survive strongly; cross-core sharing is data-dominated and does not establish shared functions.
3. **Use the capture ratio D_a/D_b and the repeated DMRS template as the oracle** for any candidate generator: a correct generator must reproduce the slot-pair ratio exactly (phase flat after division). This turns the unknown into a testable search over Gold c_init values (2^31) restricted to candidates built from small integers (cell id 0..503, slot 0..19, SCID 0/1).
4. Check the Goggles V1 side (Linux userland `dji_hdvt_gnd`, DUSS logs) for a printed cell/node ID; the V1 firmware logs `V5 fSINR, DlMCS, ...` and might expose the ID that seeds the PHY. This is outside the files this pass was limited to.
5. Resolve the two cross-capture clusters in section 1.2 item 6 (second sequence class vs timing/channel state) by removing the linear phase slope before measuring coherence.

## Files and reproducibility
- Firmware: /Users/sehrawe/Downloads/vista-g3/work/fw/cp_RTOS.bin, cp_X164.bin, cp_X450.bin, cp_X451.bin.
- Captures: /Users/sehrawe/Downloads/vista-g3/captures/vista_mcs22/s_*.iq (format s2), helper library /Users/sehrawe/Downloads/vista-g3/lab/v1lab.
- Ad-hoc scripts used (kept in /tmp, not saved to the repo): table scans (short-sequence, prime table, Gold state), constant-magnitude int16 scan, ZC second-difference test, slot-pair coherence matrix, cross-capture coherence.
