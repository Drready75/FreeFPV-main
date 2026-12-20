# Offline FEC and framing audit

**Later implementation:** [Pilot and transport results](pilot_transport_result.md) document the independently checked LTE decoder and its negative trials on recorded RF. The statements below about QPP-only code describe the original audit.

## Scope and evidence boundary

This audit used only local files: `research/fec_deframe_notes.md`, the extracted
`work/fw/cp_RTOS.bin` and `work/fw/cp_X451.bin` images, host-side `lab/` code,
`tools/verify_tbs_map.py`, and saved capture metadata/results. It did not contact
a device or network and did not read or use session-key material.

Evidence image hashes:

```text
cp_RTOS.bin  SHA-256 500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97
cp_X451.bin  SHA-256 b02b18a9be2865cc47e1533fab5cecafdbadadf8d3a4d503d6b6c25393acf958
```

The labels below have strict meanings:

- **Confirmed:** bytes, disassembly, or capture measurements establish the statement.
- **Consistent:** standard LTE behavior explains the evidence, but use on the V1 payload is not proven.
- **Unknown:** the required value or relationship has not been recovered.

## Audit result

| Area | Statically or experimentally confirmed | Not established |
|---|---|---|
| TBS | Two selectable 3 x 29 `u32` maps exist in RTOS. Columns 2..28 in each row are byte-exact LTE TBS rows. The copier accepts selector values 1/2 and has two direct callers. `DlBw=5` maps to row 2. The initialized MCS profile translates MCS 22 to column 20, yielding 39232 bits for selector 1 or 34776 bits for selector 2. | The observed runtime low byte at `0xfffc1064`, which chooses selector 1 or 2. Therefore one observed TBS cannot be selected offline. |
| Turbo/QPP | X451 type 2 contains all 188 LTE `(K,f1,f2)` rows at logical `0x0000c190/0x0000c308/0x0000c480`; exact reassembled copies occur in X451 and X164. | That the captured downlink payload invokes this table; constituent encoder polynomials, trellis termination, stream ordering, and decoder metric convention. |
| Rate matching | X451 type 2 `0x0000c150` is the 32-column LTE sub-block permutation. BRP diagnostics mention `RM`, TBs, CB info, and filler `F`. | `E_r`, redundancy version, `N_cb`/soft-buffer limit, circular-buffer start, null/filler treatment, HARQ combining, codeword split, and on-air bit order. |
| CRC | X451 type 2 `0x0002188c` is exactly the non-reflected polynomial-`0x1021` 256-entry CRC16 table. RTOS diagnostics report a frame CRC result. | TB CRC24A use, CB CRC24B use, initialization/xor conventions, CRC attachment order, and the media-frame CRC polynomial. Absence of CRC24 constants does not prove hardware implementation. |
| Modulation | Capture metadata labels the link `DlMCS 22`. MCS accessor `0x1006e900` returns record byte `+1`; initialized profile 0 has classes 0 for MCS 0–11, 1 for 12–18, and 2 for 19–30. MCS 22 therefore selects class 2. | The ordered classes strongly indicate QPSK/16-QAM/64-QAM, making MCS 22 strongly consistent with 64-QAM, but the numeric-to-Qm mapping and bit labeling are not instruction-level confirmed. Clipped captures still do not yield a validated constellation. |
| AES/framing | RTOS contains AES-128/AES-256 key plumbing and three primitives whose assertions name `(in,out,key)`, `(in,out,key,ivec)`, and `(in,out,key,counter,num)` with `*num < 16`. Frame diagnostics name header/middle/tail packets, frame/package indices, integrity, and CRC status. A fixed `tee_hdr_len` assertion exists. | The third primitive is compatible with a stream mode, but the evidence does not distinguish CTR from all alternatives by itself. Encryption boundary, header layout, nonce/counter construction, reset cadence, byte order, padding, and authenticated-integrity behavior are unknown. |

The firmware is therefore **LTE-derived**, but “standard LTE FEC end to end” is
not statically confirmed. Table identity is stronger evidence than table use.

## TBS selector, callers, and corrected lookup

Addresses below are A32 virtual addresses for load base `0x10020000`; the raw
file offset is the address minus that base.

### Map selector and callers

Function `0x1006e764` (file `0x4e764`) copies one of two 3 x 29 `u32`
source maps to `0x10db4bcc`. It accepts exactly two values:

```text
selector 1: 0x10186710 (file 0x166710), rows N_PRB 25 / 50 / 100
selector 2: 0x1018686c (file 0x16686c), rows N_PRB 25 / 45 / 90
```

Values other than 1 and 2 enter the assertion path at `0x1006e824`. The only
direct calls are:

- `0x10035e18` in function `0x10035e04`. This wrapper forwards its second
  argument. Its callers at `0x10034134` and `0x1003642c` load that argument
  from context byte `+0x7a`. The surrounding initialization can force value 1
  for selected hardware/product predicates; otherwise it uses the low byte of
  MMIO word `0xfffc1064`.
- `0x10059f84` in function `0x10059dd8`. Instructions `0x10059f78..84`
  directly read `0xfffc1064`, mask it to eight bits, and call the copier.

This establishes selector values and callers, but the static image does not
establish the observed runtime value of `0xfffc1064`. Selector 1 is not a safe
default merely because some initialization paths force it.

### `DlBw=5` selects row 2

Function `0x10036140` maps an internal bandwidth enum to the reported code:

```text
internal enum:  1  2  3  4
reported code:  5  4  3  2
```

Function `0x1003776c` writes the TBS row into scheduling record offset `+0x14`:

```text
internal enum 1 or 2 -> row 2
internal enum 3      -> row 1
internal enum 4      -> row 0
```

The TBS call at `0x1006a8f4` is a representative use: it loads the byte at
record `+0x14` into `r0`, puts the MCS value in `r1`, and calls
`0x1006e854`. Therefore observed `DlBw=5` uniquely reverses to internal enum 1
and selects row 2. Row 2 is the 100-PRB row under selector 1 and the 90-PRB
row under selector 2.

### `DlMCS` is not the direct 29-column index

The lookup at `0x1006e854` does not index the active TBS map directly with
its MCS argument. It computes this intermediate record address:

```text
0x10203294 + profile * (31 * 3) + mcs * 3
```

It loads record byte `+2` as the TBS column, then returns
`active_map[row][column]`. A second accessor at `0x1006e900` performs the same
`profile*93 + mcs*3` address calculation and loads byte `+1`. Its five direct
callers store the result beside the raw MCS and TBS-row fields. The initialized
class runs are:

```text
profile 0: MCS 0..11 -> 0, 12..18 -> 1, 19..30 -> 2
profile 1: MCS 0..11 -> 0, 12..30 -> 1
```

These three ordered ranges strongly identify byte `+1` as a modulation class.
The mapping `0/1/2 -> QPSK/16-QAM/64-QAM` is a high-confidence interpretation,
not yet instruction-level proof of `Qm=2/4/6` or the bit labeling. Initialized
profile-0 MCS 22 selects class 2 and is therefore strongly consistent with
64-QAM.

The initialized RAM image is recoverable from the scatter descriptor at
`0x101b56d8` and the firmware decompressor at `0x1002028c`. Its SHA-256 is
`58c7e92348908d2b810cb5b6046aec19b2da6478b5e854d8018f4dd6a7c9fdb5`.
The profile halfword at `0x1020089e` initializes to 0. All eleven direct code
loads found through its seven exact-address literal-pool references are
`LDRH` reads; no normal exact-address writer was found. The two MCS-22 records
are:

```text
profile 0, MCS 22: (22, 2, 20) -> TBS column 20
profile 1, MCS 22: (22, 1, 21) -> TBS column 21
```

Profile 0 is therefore the defensible static initialization state. A runtime
memory modification could select profile 1, but the image provides no normal
direct writer for that halfword.

The field labeled `DlMcs` is also a raw halfword rather than a table column.
At `0x1004f620..628`, firmware copies message offset `+0x20` into its telemetry
storage at `0x00303f92 + context`. The formatter at `0x10046edc..6efc` reads
that halfword under the `DlMcs` label and clears it. It does not run the value
through the TBS-column translation before reporting it. Consequently, treating
telemetry `DlMCS=22` as direct column 22 is contradicted by the actual lookup.

### Most defensible TBS for `DlBw=5, DlMCS=22`

With row 2 and initialized profile 0 / column 20 established, only the runtime
map selector remains unresolved:

| Runtime selector | Row identity | MCS-22 translated column | TBS | Bytes |
|---|---:|---:|---:|---:|
| 1 | N_PRB 100 | 20 | **39232 bits** | 4904 |
| 2 | N_PRB 90 | 20 | **34776 bits** | 4347 |

There is no single defensible TBS from the offline image alone. **39232 bits is
the selector-1 result; 34776 bits is the selector-2 result.** Independent
evidence for the observed low byte of `0xfffc1064` would choose between them.
**Superseded historical direct-column estimate:** 46888 bits came from direct
column-22 indexing and is not the result of the recovered profile-0 lookup.

This conclusion identifies a table lookup only. It does not establish the
captured payload's modulation, FEC execution, code-block segmentation, or
on-air use of any table.

### Standard-library verifier

Run the offline verifier from the repository root:

```bash
python3 tools/verify_tbs_map.py
python3 tools/verify_tbs_map.py --json
```

`tools/verify_tbs_map.py` checks the evidence image hash, selector function and
callers, both source maps, bandwidth-code and row mappings, scatter descriptor
and decompression result, MCS profiles, telemetry copy path, and both final
TBS candidates. It imports only the Python standard library and performs no
network or device operations.

## Smallest implementable component

`lab/v1lab/lte_fec.py` implements only the confirmed LTE QPP permutation:

```python
from v1lab.lte_fec import qpp_interleave, qpp_deinterleave

interleaved_llrs = qpp_interleave(code_block_llrs)
original_order = qpp_deinterleave(interleaved_llrs)
```

The convention is explicit:

```text
output[i] = input[(f1*i + f2*i*i) mod K]
```

The component accepts hard bits or real-valued soft information, preserves the
NumPy dtype, rejects unsupported `K`, and does not infer any on-air parameter.
It can later sit inside a turbo decoder after rate recovery has produced a
known code-block length and the relevant constituent stream.

`lab/tests/test_lte_fec.py` checks:

1. the independent `K=40, f1=3, f2=10` LTE permutation vector;
2. exact soft-value interleave/deinterleave round trips for all 188 block sizes;
3. the permutation property for every row; and
4. byte equality between the embedded parameters and X451 at the three confirmed offsets.

No CRC, rate recovery, turbo trellis, modulation demapper, or AES code was
implemented because its on-air parameters or use are not fully known.

## Dependency graph for a real-soft-bit path

```text
saved IQ
  -> slot timing / integer and fractional CFO                 PARTIAL
  -> exact allocation and reference class                    UNKNOWN
  -> channel estimate and OFDM-vs-DFT-spread equalization    UNKNOWN
  -> modulation class                                      CLASS 2 (LIKELY 64-QAM)
  -> exact Qm mapping and bit labeling                       UNKNOWN
  -> per-bit LLRs                                             BLOCKED ABOVE
  -> descrambling sequence and c_init                         UNKNOWN
  -> codeword/TB boundaries and E_r                           UNKNOWN
  -> rate recovery
       needs rv, N_cb, circular-buffer start, filler/null map UNKNOWN
  -> three turbo input streams for each known K               BLOCKED ABOVE
  -> constituent decoder
       needs confirmed trellis/termination/stream ordering    UNKNOWN
  -> QPP interleave/deinterleave                              IMPLEMENTED
  -> decoded code block
  -> CB CRC24B decision and filler removal                    UNKNOWN
  -> TB assembly and CRC24A decision                          UNKNOWN
  -> MAC/media packet deframe and frame CRC                   UNKNOWN
  -> AES ciphertext boundary                                  UNKNOWN
  -> AES mode/counter/nonce framing                           UNKNOWN
  -> payload bytes
```

The current IQ captures stop before reliable soft-bit production. Existing
capture review found 2048-point, 30.72 MS/s normal-CP numerology to be a useful
working model. The exact allocation, reference classes, equalization model,
and QAM bit labeling remain unresolved. Static MCS records now narrow MCS 22
to modulation class 2, strongly consistent with 64-QAM, but clipped captures
have not validated that interpretation. Consequently, the new QPP tests use
synthetic LTE vectors only. Passing them does not validate any real payload,
FEC chain, framing scheme, or decryption path.

## Next offline evidence needed

1. Establish the observed low byte of `0xfffc1064` from existing, non-secret
   offline evidence if such a saved value exists; value 1 selects 39232 bits
   and value 2 selects 34776 bits for the audited `DlBw=5, DlMCS=22` state.
2. Recover the X451 BRP descriptor fields that specify modulation, RV, `E_r`,
   `N_cb`, filler/null handling, and stream order.
3. Produce held-out capture evidence for allocation, equalization model,
   modulation order, and bit labeling before generating LLRs.
4. Validate a proposed rate-recovery configuration with a CRC syndrome only
   after CRC placement/polynomial use is independently established.
5. Recover packet-header and AES mode/counter call sites without using key
   material. AES framing must remain separate from FEC validation.

A QPP round trip or a synthetic LTE turbo-vector pass cannot establish payload
decryption. No such claim is made here.
