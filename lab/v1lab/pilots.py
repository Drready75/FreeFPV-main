"""Hunt for pilot / reference-signal structure in a Vista downlink capture.

We know the numerology (FS 30.72 MHz, N=2048, normal CP, 7 sym/0.5ms slot). Pilots in an LTE-like PHY are
subcarriers carrying a known reference, placed on a fixed comb that repeats every slot/subframe. Two
signatures we can look for blindly:
  1. Per-(symbol-in-slot, subcarrier) AVERAGE POWER that is systematically higher on a regular comb.
  2. Per-(symbol, subcarrier) PHASE/VALUE STABILITY across many slots once the channel is removed — pilots
     repeat, data does not. We measure the magnitude of the mean of the unit-phase values across slots:
     |E[z/|z|]| ~ 1 on a pilot bin, ~0 on a random-data bin.

usage: python -m v1lab.pilots <dir-or-iq> [--fmt s2]
"""
from __future__ import annotations

import argparse
import glob
import os
import numpy as np

from . import iq, lte
from .probe import notch_dc


def load_many(path: str, fmt: str) -> list[np.ndarray]:
    files = sorted(glob.glob(os.path.join(path, "*.iq"))) if os.path.isdir(path) else [path]
    return [notch_dc(iq.load(f, fmt), lte.FS) for f in files]


def grids(xs: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Stack resource grids from all captures: returns (Y[nsym,7,N] complex, nused per col)."""
    rows, idxs = [], []
    for x in xs:
        off, _ = lte.slot_timing(x)
        cfo = lte.cfo_fractional(x, off)
        Y, idx = lte.grid(x, off, cfo)
        if Y.size:
            rows.append(Y); idxs.append(idx)
    Y = np.concatenate(rows); idx = np.concatenate(idxs)
    # organize by symbol-in-slot
    bands = np.fft.fftshift(np.arange(lte.N))  # not needed; Y already fftshifted (DC at N/2)
    return Y, idx


def analyse(xs: list[np.ndarray]) -> None:
    Y, idx = grids(xs)
    N = lte.N
    print(f"collected {Y.shape[0]} OFDM symbols across {len(xs)} captures")
    # occupied band (central used subcarriers), from mean power
    pw = np.mean(np.abs(Y) ** 2, axis=0)
    pdb = 10 * np.log10(pw + 1e-9)
    thr = (np.percentile(pdb, 5) + np.percentile(pdb, 95)) / 2
    used = np.where(pdb > thr)[0]
    print(f"occupied subcarriers: {used.size} (bins {used.min()}..{used.max()}, DC at {N//2})")

    # pilot signature per symbol-index-in-slot: stability of unit-phase across symbols of that index
    print("\nper-symbol-in-slot pilot signal (|E[z/|z|]| averaged over occupied bins; data~0, pilots lift it):")
    for k in range(7):
        sel = Y[idx == k][:, used]
        if sel.shape[0] < 8:
            continue
        u = sel / (np.abs(sel) + 1e-9)
        stab = np.abs(np.mean(u, axis=0))        # per-bin stability
        # pilots sit on a comb: look at the distribution
        hi = np.mean(np.sort(stab)[-used.size // 6:])   # top ~1/6 of bins
        lo = np.median(stab)
        print(f"  sym {k}: median stab {lo:.3f}   top-sixth stab {hi:.3f}   ratio {hi/(lo+1e-9):.2f}")

    # comb detection on the most-stable symbol: FFT of the stability vector over subcarriers -> comb period
    best_k = max(range(7), key=lambda k: (np.abs(np.mean((Y[idx==k][:,used]/(np.abs(Y[idx==k][:,used])+1e-9)),axis=0)).max() if (idx==k).sum()>8 else 0))
    sel = Y[idx == best_k][:, used]
    u = sel / (np.abs(sel) + 1e-9)
    stab = np.abs(np.mean(u, axis=0)) - np.abs(np.mean(u))
    S = np.abs(np.fft.rfft(stab - stab.mean()))
    period = used.size / (np.argmax(S[1:]) + 1)
    print(f"\nmost-pilot-like symbol: {best_k}; comb period estimate ~{period:.2f} subcarriers (LTE CRS=6, 3)")
    print("A clear comb (period 2/3/4/6) + a symbol whose top stability >> median = reference signals present.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path")
    ap.add_argument("--fmt", default="s2")
    a = ap.parse_args(argv)
    analyse(load_many(a.path, a.fmt))


if __name__ == "__main__":
    main()
