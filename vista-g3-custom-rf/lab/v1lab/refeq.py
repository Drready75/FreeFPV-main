"""Historical reference-division + CMA experiment for an SC-FDMA hypothesis.

This prototype assumes one fixed symbol-3 sequence, one DFT-spread payload model, and one centered
width M. Those assumptions are not confirmed. Held-out allocation fits are broad and unstable around
1068..1092, and the direct-frequency bounded reference model beating one extra DFT does not prove
SC-FDMA or standard ZC. The default M=1200 is retained only to reproduce the old experiment.

Under the historical model, T=H*S and Y_data=H*DFT(qam), so reference division cancels H and leaves
a fixed inverse kernel. The implementation then applies CMA to pooled flattened blocks; later review
noted that this crosses unrelated block boundaries and is not a validated equalizer.

usage: python -m v1lab.refeq <dir> [--M CANDIDATE_WIDTH] [--taps 21] [--plot out.png]
"""
from __future__ import annotations
import argparse, glob, os
import numpy as np
from . import iq, lte, scfdma
from .probe import notch_dc

DC = lte.N // 2  # 1024


def central_used(M):
    half = M // 2
    left = np.arange(DC - half, DC)        # below DC
    right = np.arange(DC + 1, DC + 1 + half)  # above DC (skip DC null)
    return np.concatenate([left, right])


def collapse_capture(x, used):
    Y, idx, _ = scfdma.resource_grid(x)
    ref = Y[idx == 3][:, used]
    if ref.shape[0] < 3:
        # fall back to the most self-similar index
        dk, _ = scfdma.find_dmrs_index(Y, idx, np.arange(Y.shape[1]))
        ref = Y[idx == dk][:, used]
    # coherent average of reference (align each to the first)
    r0 = ref[0]
    aligned = [r * np.exp(-1j * np.angle(np.vdot(r0, r))) for r in ref]
    T = np.mean(aligned, axis=0)
    data = Y[idx != 3][:, used]
    U = data * np.conj(T) / (np.abs(T) ** 2 + 1e-2 * np.mean(np.abs(T) ** 2))
    q0 = np.fft.ifft(U, axis=1) * np.sqrt(used.size)
    return q0.ravel()


def cma(s, taps=21, R2=1.0, mu=1e-3, passes=3):
    """Classic CMA linear equalizer on a 1-D complex stream."""
    s = s / np.sqrt(np.mean(np.abs(s) ** 2))
    w = np.zeros(taps, complex); w[taps // 2] = 1.0
    N = s.size; out = np.zeros(N, complex)
    for _ in range(passes):
        for n in range(taps, N):
            x = s[n - taps:n][::-1]
            y = np.dot(w, x); out[n] = y
            w -= mu * (np.abs(y) ** 2 - R2) * y * np.conj(x)
    return out[taps:]


def exkurt(q):
    v = np.concatenate([q.real, q.imag]); v = (v - v.mean()) / (v.std() + 1e-12)
    return float(np.mean(v ** 4) - 3)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path"); ap.add_argument("--fmt", default="s2")
    ap.add_argument("--M", type=int, default=1200, help="historical candidate width; not a validated allocation")
    ap.add_argument("--taps", type=int, default=21)
    ap.add_argument("--plot")
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.path, "*.iq"))) if os.path.isdir(a.path) else [a.path]
    used = central_used(a.M)
    streams = []
    for f in files:
        x = notch_dc(iq.load(f, a.fmt), lte.FS)
        try:
            streams.append(collapse_capture(x, used))
        except Exception as e:
            print("skip", os.path.basename(f), e)
    s = np.concatenate(streams)
    print(f"{len(streams)} captures, {s.size} collapsed symbols, M={a.M}")
    print(f"pre-CMA  exkurt {exkurt(s/np.sqrt(np.mean(np.abs(s)**2))):.3f}")
    y = cma(s, taps=a.taps)
    # Historical 64-QAM scale calculation; this does not validate the constellation.
    R = np.sqrt(np.mean(np.abs(lte_qam64()) ** 4) / np.mean(np.abs(lte_qam64()) ** 2))
    print(f"post-CMA exkurt {exkurt(y):.3f}   (ideal uniform 64QAM ~ -1.238 per component; diagnostic only)")
    if a.plot:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        p = y[::max(1, y.size // 40000)]
        fig, ax = plt.subplots(1, 2, figsize=(11, 5.5))
        ax[0].plot(s.real[:30000], s.imag[:30000], ".", ms=.3); ax[0].set_title("pre-CMA (qam*k)"); ax[0].set_aspect("equal")
        ax[1].plot(p.real, p.imag, ".", ms=.3); ax[1].set_title(f"post-CMA exkurt {exkurt(y):.2f}"); ax[1].set_aspect("equal")
        fig.savefig(a.plot, dpi=110); print("wrote", a.plot)


def lte_qam64():
    lv = np.array([-7, -5, -3, -1, 1, 3, 5, 7]) / np.sqrt(42)
    return (lv[:, None] + 1j * lv[None, :]).ravel()


if __name__ == "__main__":
    main()
