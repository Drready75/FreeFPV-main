"""Look for LTE-style PSS/SSS sync in a Vista capture.

The DSP firmware says this is a customized-LTE PHY. Standard LTE carries a Primary Sync Signal (PSS):
a length-63 Zadoff-Chu sequence (DC punctured -> 62 used subcarriers) with root u in {25,29,34},
mapped to the central 62 subcarriers and sent in one OFDM symbol twice per 10 ms frame. The root
selects N_id_2 in {0,1,2}; the cell id is 3*N_id_1 + N_id_2 (N_id_1 from the SSS).

If DJI kept LTE's PSS, cross-correlating the capture against the 3 candidate time-domain PSS waveforms
gives a sharp peak -> we recover N_id_2 and exact symbol timing straight from the IQ, no firmware RE.

usage: python -m v1lab.lte_sync <capture.iq> [--fmt s2]
"""
from __future__ import annotations

import argparse
import numpy as np

from . import iq
from .probe import notch_dc

FS = 30.72e6
N = 2048
PSS_ROOTS = {0: 25, 1: 29, 2: 34}  # N_id_2 -> Zadoff-Chu root


def pss_freq(root: int) -> np.ndarray:
    """LTE PSS frequency-domain ZC sequence, 62 values (indices -31..-1, 1..31; DC skipped)."""
    n = np.arange(63)
    d = np.exp(-1j * np.pi * root * n * (n + 1) / 63)  # length-63 ZC
    return np.delete(d, 31)  # puncture the centre (DC) element -> 62 used


def pss_time(root: int, n_fft: int = N) -> np.ndarray:
    """Time-domain PSS: map the 62 ZC values onto the central subcarriers and IFFT (no CP)."""
    f = np.zeros(n_fft, complex)
    d = pss_freq(root)
    f[n_fft - 31:] = d[:31]          # subcarriers -31..-1
    f[1:32] = d[31:]                 # subcarriers +1..+31
    t = np.fft.ifft(f)
    return t / np.sqrt(np.mean(np.abs(t) ** 2))


def correlate(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Sliding normalized cross-correlation magnitude of ref against x (length len(x)-len(ref))."""
    L = ref.size
    r = np.conj(ref[::-1])
    num = np.abs(np.convolve(x, r, mode="valid"))          # |sum x*conj(ref)| over each window
    e = np.sqrt(np.convolve(np.abs(x) ** 2, np.ones(L), mode="valid"))
    return num / (e * np.sqrt(L) + 1e-12)


def scan(x: np.ndarray) -> dict:
    x = notch_dc(x, FS)
    x = x / (np.sqrt(np.mean(np.abs(x) ** 2)) + 1e-12)
    out = {}
    for nid2, root in PSS_ROOTS.items():
        c = correlate(x, pss_time(root))
        k = int(np.argmax(c))
        out[nid2] = (float(c[k]), k, float(np.median(c)))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture")
    ap.add_argument("--fmt", default="s2")
    ap.add_argument("--count", type=int, default=163840)
    a = ap.parse_args(argv)
    x = iq.load(a.capture, a.fmt, count=a.count)
    res = scan(x)
    best = max(res, key=lambda k: res[k][0])
    print(f"{'N_id_2':>7} {'root':>5} {'peak':>8} {'pos':>8} {'peak/median':>12}")
    for nid2, (peak, pos, med) in res.items():
        mark = "  <== best" if nid2 == best else ""
        print(f"{nid2:7d} {PSS_ROOTS[nid2]:5d} {peak:8.3f} {pos:8d} {peak/ (med+1e-12):12.1f}{mark}")
    print(f"\nStrongest: N_id_2={best} (root {PSS_ROOTS[best]}), peak {res[best][0]:.3f} at sample {res[best][1]}")
    print("A peak well above ~0.1 and sharply above the median => LTE-style PSS present.")


if __name__ == "__main__":
    main()
