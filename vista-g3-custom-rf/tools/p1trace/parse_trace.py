"""Offline analyzer for p1_dmi_trace .bin payload dumps (+ optional .txt control log).

Reads the record stream the tracer writes and, per source device, classifies what flowed:
H.264 Annex-B NAL types, entropy, record sizes/cadence. Identifies which DMI ring carried the
encoded video (the RF application payload) vs control/metadata.

Record: 'P1DM' | u32 reclen | u64 ts_ns | u32 pid | u8 namelen | name | u32 kind | u32 len | bytes
kind: 0=read 1=munmap-region 2=readv

usage: python3 -I parse_trace.py p1trace.bin [--dump-h264 out_prefix]
"""
import sys, struct, argparse
from collections import defaultdict

def nal_scan(b):
    """Return list of (nal_type) at Annex-B start codes in b."""
    types = []; i = 0; n = len(b)
    while i < n - 4:
        if b[i] == 0 and b[i+1] == 0 and (b[i+2] == 1 or (b[i+2] == 0 and b[i+3] == 1)):
            j = i + (3 if b[i+2] == 1 else 4)
            if j < n:
                types.append(b[j] & 0x1f)
            i = j
        else:
            i += 1
    return types

def entropy(b):
    if not b: return 0.0
    from math import log2
    c = [0]*256
    for x in b: c[x] += 1
    p = [x/len(b) for x in c if x]
    return -sum(x*log2(x) for x in p)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bin"); ap.add_argument("--dump-h264", help="write per-device concatenated payloads to <prefix>.<dev>.h264")
    a = ap.parse_args()
    data = open(a.bin, "rb").read()
    off = 0; recs = 0
    per = defaultdict(lambda: {"n":0,"bytes":0,"nals":defaultdict(int),"ent":[], "ts":[], "kinds":defaultdict(int), "sizes":[]})
    streams = defaultdict(bytearray)
    while off + 8 <= len(data):
        if data[off:off+4] != b"P1DM":
            off += 1; continue
        (reclen,) = struct.unpack_from("<I", data, off+4)
        if off + 4 + reclen > len(data): break
        p = off + 8
        (ts,) = struct.unpack_from("<Q", data, p); p += 8
        (pid,) = struct.unpack_from("<I", data, p); p += 4
        nl = data[p]; p += 1
        name = data[p:p+nl].decode("latin1"); p += nl
        (kind,) = struct.unpack_from("<I", data, p); p += 4
        (ln,) = struct.unpack_from("<I", data, p); p += 4
        payload = data[p:p+ln]
        off = off + 4 + reclen
        recs += 1
        d = per[name]; d["n"] += 1; d["bytes"] += ln; d["ts"].append(ts); d["kinds"][kind]+=1; d["sizes"].append(ln)
        for t in nal_scan(payload): d["nals"][t] += 1
        if d["n"] <= 50: d["ent"].append(round(entropy(payload[:4096]),2))
        if a.dump_h264: streams[name] += payload

    print(f"{recs} records across {len(per)} device(s)\n")
    NALN = {1:"P-slice",5:"IDR",6:"SEI",7:"SPS",8:"PPS",9:"AUD"}
    for name, d in sorted(per.items(), key=lambda kv:-kv[1]["bytes"]):
        span = (max(d["ts"])-min(d["ts"]))/1e9 if len(d["ts"])>1 else 0
        rate = d["n"]/span if span>0 else 0
        nals = ", ".join(f"{NALN.get(t,t)}:{c}" for t,c in sorted(d['nals'].items(),key=lambda x:-x[1]))
        print(f"== {name} ==")
        print(f"   recs {d['n']}  bytes {d['bytes']}  kinds {dict(d['kinds'])}  ~{rate:.1f} rec/s over {span:.1f}s")
        print(f"   rec size min/med/max {min(d['sizes'])}/{sorted(d['sizes'])[len(d['sizes'])//2]}/{max(d['sizes'])}")
        print(f"   NALs: {nals or '(none)'}")
        print(f"   first-rec entropy(/8): {d['ent'][:12]}")
        verdict = "H.264 ELEMENTARY STREAM" if d['nals'].get(5,0)+d['nals'].get(7,0)+d['nals'].get(1,0) > 3 else \
                  ("high-entropy (encrypted/compressed?)" if (d['ent'] and sum(d['ent'])/len(d['ent'])>7.3) else "control/other")
        print(f"   -> {verdict}\n")
        if a.dump_h264:
            fn = f"{a.dump_h264}.{name.replace('/','_')}.h264"
            open(fn,"wb").write(streams[name]); print(f"   wrote {fn} ({len(streams[name])} B)\n")

if __name__ == "__main__":
    main()
