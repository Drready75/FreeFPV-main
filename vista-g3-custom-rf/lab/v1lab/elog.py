"""DJI CP/DSP binary elog (sdrsdump) decoder — Pigeon/P1 "KEYSTONE" tooling.

Record framing (little-endian), confirmed on dumps/cp_elog/*.log:
    marker  u16 = 0x64f5 (CPARM*, ARM RTOS)  or  0x64f6 (CPDSP*, Ceva DSP)
    len     u16   total record length in bytes, marker..end inclusive
    pc      u32   call-site PC (module-relative; small for sdr_sec e.g. 0x12ae),
                  pairs with `field` = module / string-table page
    seq     u16   monotonic sequence counter
    field   u32   module / string-table page (sdr_sec = 0x6f)
    payload       len-14 bytes. Two kinds:
                  - PRE-RENDERED: starts 0x0b 0x0e, then on-device-substituted
                    ASCII (%d/%s already filled) + 0x0a. No template needed.
                  - COMPACT: other lead tag, packed binary args (int8/16/32).
                    For CPDSP these carry small signed-int16 arrays = candidate
                    PHY oracle data (channel est / equalized symbols / soft bits).

This module is the structural layer: frame the stream, index records by pc, and
surface the inline-ASCII records (the br_key Rosetta stone) so the format grammar
can be pinned before wiring the capstone-based pc->format-string resolver.

usage:
    python3 -I -m v1lab.elog <logfile> [--pc 0xNNNN] [--ascii] [--pcs] [--limit N]
"""
import sys, struct, argparse
from collections import Counter, defaultdict

MARKERS = (0xF5, 0xF6)  # f5 64 = CPARM/ARM, f6 64 = CPDSP/Ceva
HDR = 14                # marker2 len2 pc4 seq2 field4


def frame(data):
    """Yield (off, pc, seq, field, payload). Resync by scanning for a marker
    whenever len would overrun or not land on another marker."""
    n = len(data)
    off = 0
    while off + HDR <= n:
        if data[off] not in MARKERS or data[off + 1] != 0x64:
            off += 1
            continue
        (ln,) = struct.unpack_from("<H", data, off + 2)
        if ln < HDR or off + ln > n:
            off += 1
            continue
        pc, = struct.unpack_from("<I", data, off + 4)
        seq, = struct.unpack_from("<H", data, off + 8)
        fld, = struct.unpack_from("<I", data, off + 10)
        payload = data[off + HDR: off + ln]
        yield off, pc, seq, fld, payload
        off += ln


def is_mostly_ascii(b, thresh=0.8):
    if not b:
        return False
    good = sum(1 for x in b if 0x20 <= x < 0x7f or x in (0x09, 0x0a, 0x0d))
    return good / len(b) >= thresh


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--pc", help="hex pc to filter/dump")
    ap.add_argument("--ascii", action="store_true", help="only show inline-ASCII records")
    ap.add_argument("--pcs", action="store_true", help="histogram of pc call sites")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--group", action="store_true",
                    help="group by (field,pc): payload sizes + int16 interpretation (CPDSP triage)")
    a = ap.parse_args()

    data = open(a.log, "rb").read()
    want_pc = int(a.pc, 16) if a.pc else None

    recs = 0
    pc_hist = Counter()
    pc_lens = defaultdict(Counter)
    ascii_pcs = Counter()
    gap_bytes = 0
    last_end = 0
    shown = 0

    for off, pc, seq, fld, payload in frame(data):
        if last_end and off > last_end:
            gap_bytes += off - last_end
        last_end = off + HDR + len(payload)
        recs += 1
        pc_hist[pc] += 1
        pc_lens[pc][len(payload)] += 1
        asc = is_mostly_ascii(payload)
        if asc:
            ascii_pcs[pc] += 1

        show = (want_pc is not None and pc == want_pc) or (a.ascii and asc)
        if show and shown < a.limit:
            shown += 1
            txt = payload.decode("latin1") if asc else payload.hex(" ")
            print(f"off=0x{off:08x} pc=0x{pc:08x} seq={seq:5d} field=0x{fld:x} len={len(payload)}  {txt!r}")

    print(f"\n{recs} records   gap_bytes(unframed)={gap_bytes}   unique_pcs={len(pc_hist)}")
    print(f"inline-ASCII records: {sum(ascii_pcs.values())} across {len(ascii_pcs)} pcs")

    if a.pcs:
        print("\ntop call sites (pc : count : payload-len modes):")
        for pc, c in pc_hist.most_common(30):
            lens = ",".join(f"{l}x{n}" for l, n in pc_lens[pc].most_common(3))
            tag = " ASCII" if pc in ascii_pcs else ""
            print(f"  0x{pc:08x} : {c:7d} : {lens}{tag}")

    if a.group:
        # group by (field,pc); for the biggest groups, show payload-size modes and,
        # when payload looks like packed int16, the value range (PHY-oracle triage).
        groups = defaultdict(lambda: {"n": 0, "sizes": Counter(), "sample": None})
        for off, pc, seq, fld, payload in frame(data):
            g = groups[(fld, pc)]
            g["n"] += 1
            g["sizes"][len(payload)] += 1
            if g["sample"] is None:
                g["sample"] = payload
        print("\n(field,pc) groups by volume  [n, size-modes, lead-tag, int16 sample/range]:")
        for (fld, pc), g in sorted(groups.items(), key=lambda kv: -kv[1]["n"])[:30]:
            sz = ",".join(f"{s}x{c}" for s, c in g["sizes"].most_common(3))
            p = g["sample"]
            lead = p[:2].hex() if len(p) >= 2 else p.hex()
            body = p[2:] if lead == "0b0e" else p[2:]  # skip 2-byte lead tag
            i16 = struct.unpack_from("<%dh" % (len(body) // 2), body) if len(body) >= 2 else ()
            rng = f"n16={len(i16)} min={min(i16)} max={max(i16)}" if i16 else ""
            samp = repr(p[:10])
            print(f"  fld=0x{fld:<3x} pc=0x{pc:<6x} n={g['n']:<7d} sizes[{sz}] lead={lead} {rng}  {samp}")

    if ascii_pcs and not a.ascii:
        print("\nASCII-emitting call sites (the sdr_sec Rosetta set):")
        for pc, c in ascii_pcs.most_common(20):
            print(f"  0x{pc:08x} : {c}")


if __name__ == "__main__":
    main()
