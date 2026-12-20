"""Historical exploratory SC-FDMA-collapse test.

This module implements an early hypothesis, not an established receiver model. It treats the
automatically detected energy-support width as M and assumes a constant-modulus reference so that
mean |Y_ref(f)|^2 estimates |H(f)|^2. Later review showed that neither assumption is established:
the reference magnitude is not constant, and held-out allocation fits are broad and unstable
around 1068..1092 rather than fixed at 1080 or 1200. A direct-frequency bounded reference model
beats one extra DFT on held-out captures, but that does not prove SC-FDMA or standard ZC.

usage: python -m v1lab.scfdma <capture.iq> [--fmt s2] [--plot out.png]
"""
from __future__ import annotations

import argparse
import numpy as np

from . import iq, lte
from .probe import notch_dc


def resource_grid(x):
    off, _ = lte.slot_timing(x)
    cfo = lte.cfo_fractional(x, off)
    Y, idx = lte.grid(x, off, cfo)
    pw = np.mean(np.abs(Y) ** 2, 0)
    db = 10 * np.log10(pw + 1e-9)
    thr = (np.percentile(db, 5) + np.percentile(db, 95)) / 2
    used = np.where(db > thr)[0]
    # Historical energy-support proxy for the spreading IDFT; this is not a validated allocation.
    used = np.arange(used.min(), used.max() + 1)
    return Y, idx, used


def find_dmrs_index(Y, idx, used):
    """The symbol-in-slot whose subcarriers repeat most across slots (highest cross-slot self-similarity)."""
    best, bk = -1, 0
    for k in range(7):
        S = Y[idx == k][:, used]
        if S.shape[0] < 4:
            continue
        Sn = S / (np.abs(S) + 1e-9)
        c = np.mean([np.abs(np.vdot(Sn[i], Sn[i + 1])) / used.size for i in range(S.shape[0] - 1)])
        if c > best:
            best, bk = c, k
    return bk, best


def collapse(x, verbose=True):
    Y, idx, used = resource_grid(x)
    dk, dcorr = find_dmrs_index(Y, idx, used)
    # Historical proxy: this is |H(f)S(f)|, not |H(f)|, unless the reference is constant modulus.
    Hmag = np.sqrt(np.mean(np.abs(Y[idx == dk][:, used]) ** 2, 0))
    data = Y[idx != dk][:, used]
    U = data / (Hmag + 1e-9)                                        # flatten magnitude
    # collapse each data symbol: IDFT across the used band -> QAM time samples
    q = np.fft.ifft(U, axis=1) * np.sqrt(U.shape[1])
    # per-symbol global phase/timing cleanup via 4th-power moment
    q4 = q ** 4
    ph = np.angle(np.mean(q4, axis=1, keepdims=True)) / 4
    qc = q * np.exp(-1j * ph)
    r4 = float(np.abs(np.mean((qc / (np.abs(qc) + 1e-9)) ** 4)))
    # modulus levels: 64QAM has 9 distinct |.| values, QPSK has 1
    a = np.abs(qc).ravel(); a = a / (np.median(a) + 1e-9)
    if verbose:
        print(f"DMRS symbol index {dk} (cross-slot corr {dcorr:.3f}); {data.shape[0]} data symbols x {used.size} sc")
        print(f"collapsed R4 (4-fold) {r4:.3f}   modulus_spread {np.std(a)/np.mean(a):.3f}")
    return qc, r4, used.size


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture"); ap.add_argument("--fmt", default="s2"); ap.add_argument("--plot")
    a = ap.parse_args(argv)
    x = notch_dc(iq.load(a.capture, a.fmt), lte.FS)
    qc, r4, m = collapse(x)
    print("R4 is diagnostic only: a high value is QPSK-like and does not prove SC-FDMA or 64-QAM.")
    if a.plot:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        p = qc.ravel()[:30000]
        fig, ax = plt.subplots(figsize=(6, 6))
        ax.plot(p.real, p.imag, ".", ms=0.4); ax.set_aspect("equal"); ax.set_title("SC-FDMA collapsed symbols")
        fig.savefig(a.plot, dpi=110); print("wrote", a.plot)


if __name__ == "__main__":
    main()
