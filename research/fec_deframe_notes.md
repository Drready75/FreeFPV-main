# FEC / transport / deframe notes (DJI P1 "Pigeon" CP firmware, static analysis only)

> **Audit notice:** `research/fec_offline_audit.md` supersedes the confidence
> labels and receiver-readiness conclusions in this exploratory note. For the
> observed `DlBw=5, DlMCS=22` state, `DlBw=5` selects row 2 and initialized
> profile 0 translates MCS 22 to column 20. The unresolved runtime selector
> therefore leaves two candidates: 39,232 bits (4,904 bytes) for selector 1 and
> 34,776 bits (4,347 bytes) for selector 2. The active candidate envelope is
> 34,776–39,232 bits (4,347–4,904 bytes), not one statically selected value. The
> earlier **46,888-bit / 5,861-byte result is retained only as a superseded
> historical direct-column estimate**.
> Table presence does not by itself prove use on the captured payload, and AES
> mode/counter framing remains unknown.

Files: /Users/sehrawe/Downloads/vista-g3/work/fw/{cp_RTOS,cp_X164,cp_X450,cp_X451}.bin.
RTOS offsets are flat file offsets and cp_RTOS va = file + 0x10020000. CEVA raw offsets are physical
container locators only; CEVA findings below use typed logical addresses after 32-byte record reassembly.
Tags: [CONFIRMED] = bytes verified against a known standard; [LIKELY] = strong inference; [GUESS] = speculation.
No ADB / device access was used.

## 1. FEC / channel coding

**LTE turbo coding tables are present: [CONFIRMED]**
- X451 type 2 `0x0000c190 / 0x0000c308 / 0x0000c480`: contiguous 188×u16 LTE K/f1/f2 tables. Every triple yields a valid QPP permutation.
- X451 type 2 `0x0000c150:0x0000c190`: 32×u16 LTE sub-block interleaver column permutation.
- Exact, logically contiguous K/f1/f2 copies also occur at X451 type 2 `0x0000ac84 / 0x0000adfc / 0x0000af74` and X164 type 2 `0x00002864 / 0x000029dc / 0x00002b54`. The former 16-entry “foreign blobs” were 32-byte record headers included by raw reads, not table contents.
- Conclusion: the image contains the complete LTE turbo QPP parameter table and the LTE sub-block column permutation. These bytes make the QPP primitive independently implementable. Their use for the captured downlink payload, the rate-1/3 constituent code, and the complete circular-buffer procedure remain [LIKELY/UNCONFIRMED], not [CONFIRMED].
- Generator polynomials (13,15 octal, 1+D^2+D^3 / 1+D+D^3) are not in the images as tables; it is almost certainly a hardware encoder/decoder (see "Brp"). [GUESS: standard LTE 8-state constituent codes]
- Not found: LDPC tables, any custom polynomial table. Tail-biting convolutional (133/171/165 octal) not located, but would be fixed in HW. Likely used for control channels (telemetry has cch0Err / cch1Err, DSP strings mention pdcch0/pdcch1). [GUESS]

**BRP diagnostic data block.** X164 type 2 `0x1164c894:0x1164ca7e` and X451 type 2
`0x11fb3694:0x11fb387e` share 490 byte-identical bytes containing `DdTxBrpOneTbComputeCbInfo`,
`DdTxBrpCalcPara`, `DdTxBrpDescCfg`, `DdTxBrpRegCfg`, timeout, TB-count, and descriptor-error
messages. The text supports TB/CB/RM/filler vocabulary and likely hardware-control semantics. It
does not establish a caller, instruction xref, descriptor field, or register write. [CONFIRMED data /
LIKELY semantics]

## 2. CRC

- Software CRC24A (0x864CFB / reflected 0xDF3261) or CRC24B (0x800063 / 0xC60001) constants: **not found** in any of the 4 images (checked u32 LE, 3-byte BE/LE, byte tables). [CONFIRMED absence for those encodings]. This does not prove that CRC24 is implemented in hardware: constants can be encoded differently or generated in code. Standard LTE TB CRC24A and CB CRC24B use is an unverified hypothesis. [UNKNOWN on-air CRC24 use]
- CRC16-CCITT (0x1021) 256-entry u32 lookup table: X451 type 2 starts at `0x0002188c`; first nonzero entry `0x1021` is at `0x00021890`. [CONFIRMED table / GUESS purpose]
- cp_RTOS.bin has three zlib CRC32 tables (0xEDB88320 at 0x168b3c, 0x170d30, 0x18def0; entry1 0x77073096 at +4 of table start 0x16893c/0x170b30/0x18dcf0). Used for firmware/file checks and `Check CRC: compute/expect` media tests, plus `sdr_sec ... crc check failed` for secret/session-key blobs. Not FEC related. [CONFIRMED]
- Frame-level CRC exists in the media test harness: `SIMMAC=>FRAME (frm_idx: %d) Integrity, But CRC Error` (RTOS 0x1459fc). So there is a per-video-frame CRC above the MAC; algorithm unknown. [LIKELY exists / unknown poly]

## 3. Transport block / segmentation / dschNum

- Two TB-size source maps are present. Selector 1 starts at cp_RTOS.bin 0x166710 and has three 29-u32 rows at 0x166710/0x166784/0x1667f8. Selector 2 starts at 0x16686c and has rows at 0x16686c/0x1668e0/0x166954. ARM function 0x4e764..0x4e850 copies selector 1 or 2 into the RAM map at 0x10db4bcc. [CONFIRMED bytes and ARM control flow]
  - In both maps, columns 2..28 byte-match LTE TBS rows for I_TBS 0..26. Selector 1 corresponds to N_PRB 25/50/100; selector 2 to N_PRB 25/45/90. Columns 0 and 1 are extra DJI entries. [CONFIRMED values / standard row identity]
  - The inverse lookup function begins at 0x4e93c; 0x4ea1c is an internal branch, not its entry. Its source string is `../PigeonPs/custom/hlc/src/dji_tbs_map.c` at 0x4eac8.
  - Observed `DlBw=5` reverses to internal bandwidth enum 1, which selects row 2. Row 2 is N_PRB 100 under selector 1 and N_PRB 90 under selector 2. [CONFIRMED ARM control flow]
  - The initialized MCS profile is 0, whose MCS-22 record is `(22, 2, 20)`; record byte `+2` selects TBS column 20. The `DlMcs` telemetry value is a raw halfword and is not used as the direct 29-column index. [CONFIRMED initialized data and lookup control flow]
  - The runtime map selector remains unknown. For row 2 / column 20, selector 1 yields **39,232 bits (4,904 bytes)** and selector 2 yields **34,776 bits (4,347 bytes)**. The current candidate envelope is 34,776–39,232 bits (4,347–4,904 bytes), but neither candidate can be selected from the offline image alone.
  - **Superseded historical direct-column estimate:** 46,888 bits (5,861 bytes) is selector 1's row-2, direct-column-22 value. That estimate bypassed the recovered profile-0 MCS translation and is not a current candidate for observed `DlMCS=22`. The TBS lookup does not establish 64-QAM or on-air use.
- The downlink parser at `0x10088280`, dispatched from `0x1008a44c`, establishes `MAX_DL_TB_NUM = 4`: message `+0x18` is a TB count constrained to 1..4, descriptors begin at `+0x1c`, and each descriptor is `0x68` bytes. Descriptor `+0x04` is a nested count constrained to at most 8, followed by 12-byte nested records at `+0x08`. The nested field semantics and rate-recovery parameters remain unresolved. Other related asserts include `u32_calc_tb_size == p_msg->u32_tb_size` (0x5af68), `pt_hlc_info->tfi_info[0].tx_tb_size > 0` (0x4bccc), and `u16_phy_user_idx < 10` (0x68e20). HARQ strings include `harq_retx_num_req` (0x2e604) and HARQ index errors.
- If the complete LTE procedure applies, code-block segmentation would use `B = TBS + 24`, a 24-bit CRC per code block when `B > 6144`, `K+`/`K-` from the QPP table, and filler `F`. Applied only as a sizing exercise, the two candidates produce:

  | Selector | TBS `A` | `B=A+24` | Code blocks `C` | `B'=B+24C` | `C- / C+` | Code-block `K` | Filler `F` | Turbo output before rate matching |
  |---:|---:|---:|---:|---:|---:|---:|---:|---:|
  | 1 | 39,232 | 39,256 | 7 | 39,424 | 0 / 7 | 5,632 | 0 | 118,356 bits (`7 × (3K+12)`) |
  | 2 | 34,776 | 34,800 | 6 | 34,944 | 0 / 6 | 5,824 | 0 | 104,904 bits (`6 × (3K+12)`) |

  Across the unresolved selectors, this sizing envelope is 6–7 code blocks, `B'` of 34,944–39,424 bits, and 104,904–118,356 turbo bits before rate matching. These cases need no `K-` blocks or filler; each code block carries 24 CRC bits in this standard-LTE sizing model. This procedure is not confirmed for the captured payload. Exact CB/TB CRC use, `E_r`, redundancy version, `N_cb`, null/filler handling, and HARQ combining remain unknown. Do not feed real soft bits into an LTE rate-recovery implementation until these values are recovered.
- dschNum: telemetry string at 0x27300 (adjacent: dschErr 0x27308, cch1Err/cch0Err 0x27318.., FRMLen 0x27334, ErrRem 0x27390; file refs at 0x27a88). No code resolves its unit or reporting interval. Any conversion to TB/s or bytes is speculative until that code and the active TBS selector are traced. **Ambiguous: [UNKNOWN]**

## 4. Modulation

- Accessor `0x1006e900` reads MCS record byte `+1`. Initialized profile 0 maps MCS 0..11 to class 0, 12..18 to class 1, and 19..30 to class 2; MCS 22 therefore selects class 2. The three ordered classes strongly indicate QPSK/16-QAM/64-QAM, so MCS 22 is strongly consistent with 64-QAM. The exact `0/1/2 -> Qm` mapping and bit labeling remain unconfirmed, and clipped captures still do not yield a validated constellation.

## 5. Deframe / video / encryption

Evidence is thin; the ARM CP firmware shown is mostly the media/test framework, not the on-air parser.
- MAC layer: `../PigeonPs/custom/mac/src/dji_mac.c` (0x591b4), `media_mac_if.c` (0x6b5e4), asserts `ma_flag < MAX_HS_CH_TYPE` (0x59220), `media_buffer_gnd_mux` (0x6b610), `Not in connet status, discard the prio3 data!` (0x68170), `OT_MAC_SEND_DRONE_INFO` (0x66528). Media (video) is a lower-priority "prio" data class multiplexed with control (CmdFly/CmdRrc/CmdP1/CmdP2 telemetry). [LIKELY]
- Video diagnostics name packets ("pkg") with header/middle/tail markers and report `frm_idx`, package number, frame integrity, CRC error, and loss (RTOS 0x145714-0x145d34 and mirrored diagnostic strings). A decoder path reports `vDecNextPacket num/len -> Loss/Truncated/Kept` (0x13fa7c). Stream-in asserts a fixed `tee_hdr_len` (`tee_hdr_len == MAX_STRMIN_TEE_HEADER_BUF_LEN`, 0x12b458, `../duml/service/strmIn/p1_srv_strmIn.c`). [CONFIRMED diagnostics]. These strings do not recover the on-air header fields, prove where encryption starts, or establish that the test-harness packet format equals the RF media format. [UNKNOWN layout/boundary]
- Encoder: `mda enc wait ready slice %u/%u` (0xa0b08), `mda enc kick-off hw` (0x9ebb4), `mda enc wait ready end`, `MDA encoder soft reset after one error frame` (drv_mda.c, 0x9e320). "MDA" = on-chip HW H.264 encoder/decoder with slice-done interrupts (low-latency slice mode: encode and ship per slice/line group). The decoder side has `mda decoder set cu cnt` and `line counter %u/%u`. The slices are H.264 slices, i.e. the standard slice units of the elementary stream. The firmware only has the *Hantro* G1/H1-style SW decoder (`h264hwd_*`, baseline, no B-slices, no data partitioning/FMO) plus x264 string (cp_BIN2, a library) - so the receive-side display chain is plain H.264 baseline/high profile.
- Encryption primitives: `../PigeonPs/custom/secure/src/dji_aes.c` (0x7ce5c) is present. Assertions name interfaces `(in,out,key)`, `(in,out,key,ivec)` at 0x7d844, and `(in,out,key,counter,num)` with `*num < 16` at 0x7e7d8. AES-128/AES-256 key plumbing, nonce, session-key, and broadcast-key strings are also present. [CONFIRMED strings/interfaces]. The third interface is compatible with a stream mode, but this evidence alone does not prove CTR, connect it to a video slice, or establish the counter layout. The encrypted byte boundary, active AES primitive, nonce/counter derivation, reset cadence, byte order, and relationship to frame/package headers remain [UNKNOWN]. No session key is needed or used for this audit.
- `duml_venc_read_enc_st`, `period_i`, `gdr`, `ondemand` strings: **not present** in cp_RTOS (grep for enc_st|period_i|gdr|ondemand|refresh returned only the hits above). They live in the AP (Linux) side, not in this CP image. p1_venc.c (0x122af4) only has assertion strings; p1_venc encoder config strings absent.

## 6. Net assessment for an offline receiver

Confirmed bytes: the complete LTE QPP parameter table, the LTE sub-block column permutation, two selectable LTE-derived TBS maps, and a CRC16-CCITT lookup table. Confirmed diagnostics: BRP has TB/CB/RM/filler/HARQ concepts; the media test path has package/frame/integrity/CRC concepts; AES-128/AES-256 key plumbing and AES-like primitive interfaces exist.

Not confirmed: use of those QPP/rate-matching tables for the captured payload, constituent-code details, CRC24 placement/use, active TBS selector, modulation order/labeling, descrambler seed, `E_r`/RV/`N_cb`, MAC/video header layout, encrypted byte boundary, AES mode, or counter construction. The saved captures do not yet produce reliable soft bits.

The only component implemented from this evidence is the standalone QPP permutation in `lab/v1lab/lte_fec.py`, with synthetic and firmware-byte tests in `lab/tests/test_lte_fec.py`. See `research/fec_offline_audit.md` for the dependency graph. This does not solve payload framing or decryption.
