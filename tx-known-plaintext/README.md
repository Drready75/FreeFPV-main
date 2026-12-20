# tx-known-plaintext

Decisive, TX-side verification of the Vista AES-CTR media transform — and the
runbook to feed it.

## The idea in one paragraph

The Vista air unit encodes H.264, then fragments + AES-CTR-encrypts it into the
protected RF records. The stock `dmi_liveview_store` path tees that encoder output
**before encryption**, so a correctly-decrypted record's transform span must
appear, byte for byte, as a contiguous run inside the tee dump. The tee is
produced with zero involvement of our key, so a match is **independent proof** of
the transform (key, 16-byte IV base, seq→counter mapping, counter-advance
convention, span boundaries) — not a tautology. A 32-byte run of real compressed
video landing in the dump by chance is ~2⁻²⁵⁶, so any hit is signal.

## Contents

| File | What it is |
|---|---|
| `kp_match.py` | Offline matcher: decrypts a record span (both firmware-plausible counter conventions) and substring-searches a reference H.264. Prints offsets/lengths/verdict/sha256 only — never plaintext or keys. |
| `RUNBOOK.md` | Two-phase, fail-closed, approval-gated capture. Phase A validates the tee alone (no G3 RF, no keys). Phase B captures the same-session ciphertext + key + IV for the match. |
| `runs/` | Pulled dumps + any key/IV files you drop here. **Gitignored.** |

## Trust the tool first (no device, no real keys)

```sh
python3 -I kp_match.py --self-test
```

Expect 4/4: correct key → exact 2512-byte match at the right offset under both
conventions; wrong key → zero-length run (negative control).

## Then

1. Run **Phase A** of `RUNBOOK.md` to get a non-empty `uav_liveview_dump_*.h264`.
   If it stays empty after a confirmed arm + both SPS triggers, that's a clean
   negative — report it, don't escalate to encoder/radio changes.
2. Run **Phase B** (same link session: tee dump + G3 IQ records + V1 key/IV).
3. Match:
   ```sh
   python3 -I kp_match.py --key KEYFILE --iv IVFILE \
     --records work/<session>/verified-payloads \
     --ref runs/<run-id>/uav_liveview_dump_0.h264
   ```

## The honest catch and the measured limits

* **TX-side only.** A match verifies the **cipher model**, not a picture on the
  G3. It is the piece that unblocks a native RX decryptor (decrypting G3-side
  records becomes a solved offline step), but the PHY/throughput walls to actually
  display RF on the G3 are a separate effort. Necessary, not sufficient.
* **Boundaries are lost in the tee** (measured: 18+30 and 28+20 input bytes →
  identical 48-byte output — content preserved, record boundaries not). So:
  * a hit proves the **bytes**, and the model **for that ciphertext at that seq** —
    provenance of the record number comes from the file + `--seq`, not the dump;
  * **one record does not fully pin the counter model** — use `--records` with
    several records of differing seq and length.

## Safety

* Owned hardware only; all device steps in `RUNBOOK.md` are read-only on the data
  path, volatile, scoped, and approval-gated.
* `kp_match.py` reads key/IV from **files, never argv**; holds plaintext in memory
  only; writes nothing sensitive; prints hashes/offsets, never key or plaintext.
  Consistent with `secrets/private-findings-context.md`.
* Needs `pycryptodome` (already in the repo `.venv`).
