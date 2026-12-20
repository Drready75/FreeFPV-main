# G3 IQ sequence-6 stale transition

## Scope and confidence

This is an offline diagnosis of `captures/g3-iq-20261210T164912Z` using only its manifest/status metadata and local `ref/AnalG3N` / `ref/OpenDJI` source. It does not infer RF content from the rejected payload and does not propose ad hoc memory or register operations.

The capture identifies firmware `01.00.1600`, build `38460`; the closest local G3 hook source is labelled `TARGET_G3_1400`. The observed status, duration, and payload behavior match that source exactly, but the source-version mismatch prevents claiming the lower-level reason that the hardware did not start.

## Finding

Sequence 6 is a **dump-start timeout followed by fixed-buffer reuse**. It is not a fresh mask-`0x04` capture.

Sequence 5 completed at `nf=0x0a18`, mask `0x0c`, with nonzero dump status `0x7327c119` and SHA-256:

```text
ec1e942d146fc674f05ef1f9533e479b1724624a8f877bf9b9c087abc19edab8
```

Both sequence-6 attempts requested `nf=0x0a14`, mask `0x04`, but returned status zero and the same full-size SHA-256. Their first eight words also match sequence 5 exactly, including the nonzero second lane:

```text
fbf8fa6a 0601fde7 ff69ffb5 0624033d
05e101ee 04ebfeff 00eafe0a 0588f9e0
```

Attempt 1 took `551.4 ms`; attempt 2 took `549.6 ms`. Successful captures took about `58 ms`, while the earlier sequence-3 zero-status failure took `547.4 ms`. This timing separates two phases: roughly the hook's full 500 ms no-start wait, followed by transfer of the old 1,310,720-byte buffer.

The second lane is therefore evidence of sequence-5 buffer identity, not an independently applied mask-`0x04` lane defect. The host must classify status/hash freshness before interpreting antenna lanes.

## Static path trace

### `CMD_IQ_CAPTURE`

`ref/AnalG3N/sdr/s2_ap_hook.c:2345-2405` computes the dump control from `cfg` and `ant_mask`, arms the DMA, and waits for a write pointer or dumped-subframe evidence. The handler gives it 500 ms and sends the returned `cap_len` from the fixed IQ destination (`ref/AnalG3N/sdr/s2_ap_hook.c:2493-2497`).

The stale-data mechanism is at `ref/AnalG3N/sdr/s2_ap_hook.c:2366-2405`:

1. `started` remains false if the dump write pointer never enters/progresses through the requested ring and no dumped subframe appears.
2. `st` therefore remains zero.
3. The function stops the engine but unconditionally returns the requested `len`.
4. The handler sends that many bytes from the same destination used by the preceding capture.

Nothing clears or generation-tags that destination before the next arm. With no DMA writes, the bytes remain sequence 5. This fully explains status zero plus an exact prior SHA-256; USB transfer, host pulling, and file naming did not create the duplicate.

The local `ref/OpenDJI` variant already contains the key fail-closed idea: its `run_iq_capture` uses a bounded no-progress wait and returns the number of bytes that actually landed, which is zero when the engine never starts (`ref/OpenDJI/sdr/s2_ap_hook.c:709-756`). That behavior should be reconciled into the G3 hook source rather than compensating by accepting a full stale payload.

### Dump-engine arm and antenna mask

Every capture already performs a stop/release/reconfigure/arm sequence and writes a new control value containing the requested mask (`ref/AnalG3N/sdr/s2_ap_hook.c:178-211`). The sequence-6 request therefore did not omit rearming in the static command path.

A pair-to-single transition can still be correlated with a hardware readiness transient, and local findings say the first capture after a mask change may need to be discarded. That does not explain the complete result by itself: after attempt 1, the control path had already requested `0x04`, yet the resumed attempt still failed and retained the same `0x0c` bytes. The evidence supports **no dump start**, not a partially applied packing change.

### `CMD_TUNE_5G`

The tune response is successful when the reported current NF equals the request (`ref/AnalG3N/sdr/s2_ap_hook.c:2543-2554`). It does not attest that a subsequent IQ dump has started.

Attempt 1 reported `cur_nf=0x0a14`, status zero, and `lock_ms=470`. Attempt 2 reported the same current NF with `lock_ms=0` after the host's away/back sequence. Thus the RF-selection state reached `0x0a14`, but the dump engine still did not produce a sample. The away/back recovery changed and revalidated tuning; it did not establish capture readiness.

### Bandwidth

Both setup records report bandwidth code 5 with zero status. Their returned words differ only in the current scan/NF portion (`0x00050856` before resume and `0x00050a00` after resume), while every manifest row brackets the run with V1 `DlBw=5`. Sequence 4 and sequence 5 also captured successfully under the same code and `cfg=0x00103100` immediately before the failure.

Bandwidth is therefore not the discriminating variable in this transition.

### Timeout layers

The host runner allows 20 seconds for the IQ CLI process. That timeout did not fire. The meaningful timeout is the 500 ms hook wait selected by `CMD_IQ_CAPTURE`.

Five hundred milliseconds is not too short relative to the approximately 110 ms active/off receive cycle documented in the local source findings, and the preceding successful captures filled in about 58 ms. Making the wait longer would only delay rejection unless a separate readiness condition is identified. The source should instead stop waiting after a bounded period with no progress and report zero actual bytes.

## Candidate assessment

| Candidate | Assessment | Reason |
|---|---|---|
| Host recovery was insufficient | **Yes** | Away/back validates NF selection only. It failed again after resume and does not address dump-start state or a pair-to-single transition. |
| `0x0a14` is intrinsically problematic | **Unproven** | It is inside the statically accepted band, tuning reached it, and there is no local source special case. The run has no fresh `0x0a14` control with a fixed mask transition. |
| Capture timeout is too short | **No** | The hook waited 500 ms, several normal receive cycles, with no start evidence. The defect is returning requested length after no start. |
| Mask transition needs rearm | **Not as stated** | The capture path already rearms and rewrites the mask on every request. A mask-aware readiness or warm-up policy remains plausible, but generic rearm is already present and the second attempt still failed. |
| Another static mechanism | **Yes, established** | No-start status plus unconditional requested-length return from a persistent destination deterministically replays the preceding buffer. |

The unresolved lower-level branch is whether no-start was caused by the `0x0c -> 0x04` transition, `0x0a14` receiver readiness, or a firmware-`01.00.1600` interaction absent from the local `1400` source. The current artifacts cannot distinguish those causes.

## Offline fixes

1. **Fail closed in the hook source.** Preserve explicit `started`/progress state. On no start, return zero actual length and no IQ payload. On partial progress, return only complete sample pairs. Use a short bounded no-progress deadline after start rather than always waiting the full 500 ms. The local OpenDJI implementation is a concrete starting point, but it should retain AnalG3N's stronger old-pointer/dumped-subframe start check.
2. **Do not treat tune success as capture recovery.** A tune result proves requested/current NF equality only. Host recovery must remain conditional on capture classification and transition context.
3. **Stop automatic recovery across a mask transition.** `tools/run_g3_iq_matrix.py` now permits the one away/back retry only for a zero-status dump-start timeout when the previous accepted mask equals the requested mask. A pair-to-single stale timeout is preserved and stopped for offline diagnosis. Legacy manifest rows are classified before any resume-side device action.
4. **Keep lane checks freshness-gated.** Lane packing is evaluated only for a nonzero-status, unique, complete capture. A stale pair buffer cannot become a second mask failure.
5. **Preserve attempt provenance.** Rejected attempts retain noncolliding artifact names and record capture classification plus the next eligible recovery method.

These are source and host-runner changes. No generic memory/register operation is needed or justified.

## Offline fail-closed hook artifact

`patches/analg3n-g3-iq-fail-closed.patch` applies the minimal source change to
local AnalG3N commit `2365b059a5ed`. The patched G3 Cortex-M7 hook was built
without device access:

```text
size:   16,188 bytes
sha256: 6b160b65e8a97f409cec738ceabd83c734ccea0a8816049c00751182f9d6f64d
entry:  odji_omc_hook = 0x00051000
```

Disassembly confirms that the no-start branch returns zero and that partial
progress is bounded and aligned to complete 8-byte Sparrow2 frames. The broader
AnalG3N build script later failed in an unrelated optional AArch64 userspace
link step on macOS; the M7 G3 hook had already compiled, linked, and passed its
size/symbol checks. The binary remains in the ignored third-party checkout and
has **not** been deployed. Any deployment requires a separate approval and the
same firmware/guard/rollback checks used for the prior volatile hook.

## Narrow future experiment

Run only after the fail-closed hook behavior is built and separately approved. Use one short capture in each of four predeclared states, with no automatic retry:

1. `0x0a18 / mask 0x04` as the single-chain baseline.
2. `0x0a18 / mask 0x0c` as the pair baseline.
3. `0x0a18 / mask 0x04` to isolate the pair-to-single transition while holding NF constant.
4. `0x0a14 / mask 0x04` to isolate the NF change after a proven single-chain capture.

Record only tune result, dump start/progress outcome, actual returned length, duration, and payload hash. Stop immediately on zero start or any duplicate. If step 3 fails, the mask transition is implicated; if step 3 succeeds and step 4 fails, `0x0a14`/receiver readiness is implicated. If both succeed, the original failure was transient and the experiment should not be expanded without a new hypothesis.
