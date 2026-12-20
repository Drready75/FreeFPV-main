"""Historical single-capture per-subcarrier QAM hypothesis test.

The prototype estimates a fourth-moment phase independently on an automatic energy-support mask. It
assumes per-tone QAM, includes reference rows, and does not establish the exact allocation or remove
all per-symbol phase. Failure does not reject all OFDM models, and a visible grid would still require
held-out mapping and bit-order validation. The phase-normalized R4 used below is 1 for ideal QPSK and
about 0.196 for ideal uniform square 64-QAM; R4 near 1 is not a 64-QAM target.

usage: python -m v1lab.blindeq <capture.iq> [--fmt s2] [--plot out.png]
"""
from __future__ import annotations

import argparse
import numpy as np

from . import iq, lte
from .probe import notch_dc


def equalize(x: np.ndarray):
    off, _ = lte.slot_timing(x)
    cfo = lte.cfo_fractional(x, off)
    Y, idx = lte.grid(x, off, cfo)                 # [nsym, N], DC at N/2
    if Y.shape[0] < 8:
        return None
    pw = np.mean(np.abs(Y) ** 2, axis=0)
    thr = (np.percentile(10*np.log10(pw+1e-9), 5) + np.percentile(10*np.log10(pw+1e-9), 95)) / 2
    used = np.where(10*np.log10(pw+1e-9) > thr)[0]
    Yu = Y[:, used]
    # per-subcarrier blind channel estimate
    m4 = np.mean(Yu ** 4, axis=0)
    ch_phase = np.angle(m4) / 4
    ch_mag = np.sqrt(np.mean(np.abs(Yu) ** 2, axis=0))
    H = ch_mag * np.exp(1j * ch_phase)
    U = Yu / (H + 1e-9)                            # equalized symbols
    return off, cfo, used, Yu, U


def quality(U: np.ndarray) -> dict:
    u = U / (np.sqrt(np.mean(np.abs(U) ** 2)) + 1e-9)
    r4 = np.abs(np.mean((U / (np.abs(U) + 1e-9)) ** 4))   # 4-fold symmetry strength
    # ratio of std of |u| to mean |u| : small => constant-modulus (QPSK), larger => higher QAM
    cm = np.std(np.abs(u)) / (np.mean(np.abs(u)) + 1e-9)
    return {"R4_4fold": float(r4), "modulus_spread": float(cm), "nsym_x_sc": int(U.size)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture")
    ap.add_argument("--fmt", default="s2")
    ap.add_argument("--plot")
    a = ap.parse_args(argv)
    x = notch_dc(iq.load(a.capture, a.fmt), lte.FS)
    r = equalize(x)
    if r is None:
        print("too few symbols"); return
    off, cfo, used, Yu, U = r
    q = quality(U)
    print(f"slot offset {off}, cfo {cfo:.0f} Hz, used sc {used.size}, symbols {Yu.shape[0]}")
    for k, v in q.items():
        print(f"  {k:16s} {v}")
    print("R4_4fold near 1 => clean QPSK-like 4-fold structure; ~0 => still no constellation (phase not removed).")
    if a.plot:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        p = U.ravel()[:30000]
        fig, ax = plt.subplots(figsize=(6, 6))
        ax.plot(p.real, p.imag, ".", ms=0.5); ax.set_aspect("equal"); ax.set_title("blind-equalized subcarriers")
        fig.savefig(a.plot, dpi=110); print("wrote", a.plot)


if __name__ == "__main__":
    main()
