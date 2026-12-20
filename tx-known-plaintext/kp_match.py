#!/usr/bin/env python3
"""
kp_match.py — decisive TX-side known-plaintext verifier for Vista AES-CTR media.

THE TEST (the only one that proves key + IV base + counter model + span at once):
    A correctly-decrypted protected record's transform span must appear, byte for
    byte, as a CONTIGUOUS run inside the Vista's own pre-encryption H.264 encoder
    output (captured via dmi_liveview_store). The encoder output is produced with
    zero involvement of our key, so a hit is independent proof, not a tautology.

    decrypt(record.span, key, iv, counter-model)  --substring-->  reference.h264
        exact / edge-trimmed hit  => VERIFIED (that record)
        no 32-byte run found       => wrong key / IV / counter / span

Why substring, not a fixed-offset digest: we do NOT need to know where the record
lands in the encoder stream. The search finds the alignment. A 32-byte run of real
compressed video appearing in a 12 MB stream by chance is ~2^-256 — any hit is signal.

SAFETY (follows secrets/private-findings-context.md):
  * key and IV base are read from FILES, never argv — they never touch the shell
    history or the process table.
  * the decrypted plaintext is held in memory only. It is never written to disk,
    a log, or Git. Output is offsets, lengths, a verdict, and SHA-256 of the
    matched clear region (a hash is safe to print and doubles as the reference
    digest for qwen/extract_keys.sh --verify-span).

Usage:
  # verify one record against a captured encoder dump
  python3 -I kp_match.py \
      --key KEYFILE --iv IVFILE \
      --record /path/channel-1-sequence-44774.bin --seq 44774 \
      --ref /path/uav_liveview_dump_0.h264

  # sweep a directory of records (seq read from filename ...sequence-<N>.bin)
  python3 -I kp_match.py --key KEYFILE --iv IVFILE \
      --records /path/verified-payloads --ref /path/dump.h264

  # trust-the-tool check: no device, no real keys, proves the matcher works
  python3 -I kp_match.py --self-test

Exit status: 0 if at least one record VERIFIED, 1 otherwise.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path


# ---------------------------------------------------------------- crypto model
def build_initial_counter(iv_base: bytes, seq: int) -> bytes:
    """16-byte initial counter block: IV base with bytes 9..11 = 24-bit record
    counter, LSB first (firmware-RE layout; this test confirms or refutes it)."""
    if len(iv_base) != 16:
        raise ValueError(f"IV base is {len(iv_base)}B, expected 16")
    iv = bytearray(iv_base)
    iv[9] = seq & 0xFF
    iv[10] = (seq >> 8) & 0xFF
    iv[11] = (seq >> 16) & 0xFF
    return bytes(iv)


def decrypt_span(key: bytes, iv: bytes, span: bytes, mode: str) -> bytes:
    from Crypto.Cipher import AES
    from Crypto.Util import Counter

    if mode == "full128":            # NIST SP800-38A: increment the whole 128-bit block
        ctr = Counter.new(128, initial_value=int.from_bytes(iv, "big"))
    elif mode == "first8":           # dji_aes.c: increment first 8 bytes BE, last 8 fixed
        ctr = Counter.new(64, prefix=b"", suffix=iv[8:16],
                          initial_value=int.from_bytes(iv[0:8], "big"))
    else:
        raise ValueError(mode)
    return AES.new(key, AES.MODE_CTR, counter=ctr).decrypt(span)


# ------------------------------------------------------------- substring search
def longest_contiguous(ref: bytes, span: bytes, anchor: int = 32):
    """Longest contiguous run of `span` present in `ref`.
    Returns (ref_off, span_off, length). Exact match short-circuits."""
    idx = ref.find(span)
    if idx >= 0:
        return (idx, 0, len(span))
    if len(span) < anchor:
        return (None, 0, 0)
    best = (None, 0, 0)
    step = max(1, anchor // 2)
    for a in range(0, len(span) - anchor + 1, step):
        probe = span[a:a + anchor]
        j = ref.find(probe)
        while j != -1:
            l = 0
            while a - l - 1 >= 0 and j - l - 1 >= 0 and span[a - l - 1] == ref[j - l - 1]:
                l += 1
            r = 0
            while (a + anchor + r < len(span) and j + anchor + r < len(ref)
                   and span[a + anchor + r] == ref[j + anchor + r]):
                r += 1
            total = l + anchor + r
            if total > best[2]:
                best = (j - l, a - l, total)
            if best[2] == len(span):
                return best
            j = ref.find(probe, j + 1)
    return best


def verdict_for(length: int, span_len: int, edge: int, exact: bool) -> str:
    if exact:
        return "VERIFIED-EXACT"
    if length >= span_len - edge:
        return "VERIFIED"            # whole span bar a few edge framing bytes
    if length >= max(512, span_len // 2):
        return "PARTIAL"             # long run, but not the whole span — investigate
    if length >= 32:
        return "WEAK"                # anchor-sized coincidence floor
    return "NO-MATCH"


# -------------------------------------------------------------------- per record
def check_record(key: bytes, iv_base: bytes, record: bytes, seq: int,
                 ref: bytes, span_off: int, span_len: int, edge: int,
                 anchor: int) -> bool:
    if span_len <= 0:
        span_len = ((len(record) - span_off) // 16) * 16
    span_ct = record[span_off:span_off + span_len]
    if len(span_ct) < 16 or len(span_ct) % 16:
        print(f"  seq {seq}: span {len(span_ct)}B at off {span_off} is not a "
              f"positive multiple of 16 — skipped")
        return False

    iv = build_initial_counter(iv_base, seq)
    any_ok = False
    for mode in ("full128", "first8"):
        pt = decrypt_span(key, iv, span_ct, mode)
        ref_off, span_pos, length = longest_contiguous(ref, pt, anchor)
        exact = (length == len(pt) and ref_off is not None and ref.find(pt) >= 0)
        v = verdict_for(length, len(pt), edge, exact)
        if ref_off is None:
            print(f"  seq {seq:>6}  counter={mode:7s}  no run >= {anchor}B in reference  [{v}]")
            continue
        matched_clear = pt[span_pos:span_pos + length]
        dg = hashlib.sha256(matched_clear).hexdigest()
        print(f"  seq {seq:>6}  counter={mode:7s}  run={length}/{len(pt)}B  "
              f"ref@0x{ref_off:x}  span@{span_pos}  sha256={dg[:16]}…  [{v}]")
        if v in ("VERIFIED-EXACT", "VERIFIED"):
            any_ok = True
    return any_ok


SEQ_RE = re.compile(r"sequence-(\d+)", re.I)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", help="file holding the 32- or 16-byte AES key as hex")
    ap.add_argument("--iv", help="file holding the 16-byte IV base as hex")
    ap.add_argument("--record", help="one raw protected-record .bin")
    ap.add_argument("--records", help="directory of *.bin records (seq from filename)")
    ap.add_argument("--seq", type=int, help="24-bit record counter for --record")
    ap.add_argument("--ref", help="reference H.264 (dmi_liveview_store encoder dump)")
    ap.add_argument("--span-off", type=int, default=4, help="AES span offset (default 4)")
    ap.add_argument("--span-len", type=int, default=0, help="AES span length (0=auto, whole 16B blocks)")
    ap.add_argument("--edge", type=int, default=16, help="edge framing bytes tolerated for VERIFIED (default 16)")
    ap.add_argument("--anchor", type=int, default=32, help="anchor length for the search (default 32)")
    ap.add_argument("--self-test", action="store_true", help="run an offline self-test; no device, no real keys")
    args = ap.parse_args()

    try:
        import Crypto  # noqa: F401
    except ImportError:
        print("ERROR: pycryptodome required  ->  pip install pycryptodome", file=sys.stderr)
        return 2

    if args.self_test:
        return self_test(args.anchor, args.edge)

    for req in ("key", "iv", "ref"):
        if not getattr(args, req):
            print(f"ERROR: --{req} is required (or use --self-test)", file=sys.stderr)
            return 2

    key = bytes.fromhex(Path(args.key).read_text().strip())
    iv_base = bytes.fromhex(Path(args.iv).read_text().strip())
    if len(key) not in (16, 32):
        print(f"ERROR: key is {len(key)}B, expected 16 or 32", file=sys.stderr)
        return 2
    ref = Path(args.ref).read_bytes()
    print(f"reference: {args.ref}  ({len(ref)} bytes)")
    print(f"key {len(key)}B / IV base {len(iv_base)}B loaded from files "
          f"(values not shown)\n")

    records: list[tuple[Path, int]] = []
    if args.records:
        for p in sorted(Path(args.records).glob("*.bin")):
            m = SEQ_RE.search(p.name)
            if m:
                records.append((p, int(m.group(1))))
            else:
                print(f"  {p.name}: no 'sequence-<N>' in name — skipped")
        if not records:
            print("ERROR: no usable *.bin records in --records dir", file=sys.stderr)
            return 2
    else:
        if not args.record or args.seq is None:
            print("ERROR: need --record and --seq (or --records)", file=sys.stderr)
            return 2
        records.append((Path(args.record), args.seq))

    verified = 0
    for path, seq in records:
        rec = path.read_bytes()
        print(f"record: {path.name}  ({len(rec)} bytes)  seq={seq}")
        if check_record(key, iv_base, rec, seq, ref,
                        args.span_off, args.span_len, args.edge, args.anchor):
            verified += 1
        print()

    print("=" * 60)
    if verified:
        print(f"RESULT: {verified}/{len(records)} record(s) VERIFIED. The offline "
              f"AES-CTR transform (key, IV base, counter model, span) is proven "
              f"correct for them. Record the printed sha256 as the reference digest.")
        if verified < 2:
            print("NOTE: the tee loses record boundaries, so one record does not "
                  "fully pin the counter model — confirm with several records of "
                  "differing seq and length (--records).")
        return 0
    print(f"RESULT: 0/{len(records)} verified. No decrypted span matched the "
          f"encoder dump. Either the key/IV/counter/span is wrong, the record and "
          f"the dump are from different sessions, or the record's payload is not "
          f"contiguous in the tee output.")
    return 1


# ------------------------------------------------------------------- self-test
def self_test(anchor: int, edge: int) -> int:
    """Prove the matcher with synthetic data: no device, no real key material."""
    print("=== self-test (synthetic; no device, no real keys) ===")
    from Crypto.Cipher import AES
    from Crypto.Util import Counter

    rng = os.urandom
    key = rng(32)
    iv_base = rng(16)
    seq = int.from_bytes(rng(3), "little") & 0xFFFFFF

    # a fake "encoder stream": random video-like bytes with a few start codes
    ref = bytearray(rng(200_000))
    for pos in range(0, len(ref), 5000):
        ref[pos:pos + 4] = b"\x00\x00\x00\x01"
    ref = bytes(ref)

    span_len = 2512
    P = 73_000                                    # where the record's plaintext lives
    plaintext = ref[P:P + span_len]

    passed = 0
    for model in ("full128", "first8"):
        iv = build_initial_counter(iv_base, seq)
        if model == "full128":
            ctr = Counter.new(128, initial_value=int.from_bytes(iv, "big"))
        else:
            ctr = Counter.new(64, prefix=b"", suffix=iv[8:16],
                              initial_value=int.from_bytes(iv[0:8], "big"))
        ct = AES.new(key, AES.MODE_CTR, counter=ctr).encrypt(plaintext)
        record = b"\x00\x00\x00\x00" + ct + b"\x00" * 14   # mimic 44774: prefix 4 + trailer 14

        pt = decrypt_span(key, iv, record[4:4 + span_len], model)
        ref_off, span_pos, length = longest_contiguous(ref, pt, anchor)
        exact = (length == len(pt) and ref.find(pt) >= 0)
        v = verdict_for(length, len(pt), edge, exact)
        ok = (v == "VERIFIED-EXACT" and ref_off == P)
        print(f"  model={model:7s} run={length}/{len(pt)}B ref@{ref_off} "
              f"[{v}] {'PASS' if ok else 'FAIL'}")
        passed += ok

        # negative control: a wrong key must NOT match
        pt_bad = decrypt_span(rng(32), iv, record[4:4 + span_len], model)
        _, _, bad_len = longest_contiguous(ref, pt_bad, anchor)
        neg_ok = bad_len < 32
        print(f"  model={model:7s} wrong-key run={bad_len}B "
              f"[{'NO-MATCH' if neg_ok else 'FALSE-POSITIVE'}] "
              f"{'PASS' if neg_ok else 'FAIL'}")
        passed += neg_ok

    total = 4
    print(f"\nself-test: {passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
