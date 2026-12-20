"""Historical blind SC-FDMA minimum-kurtosis experiment.

This prototype assumes SC-FDMA, 64-QAM, an automatic energy-support allocation, and a usable
reference-magnitude channel estimate. None is established. Its unconstrained objective also admits a
degenerate near-zero equalizer, so negative kurtosis cannot validate the model by itself. Held-out
allocation fits are broad and unstable around 1068..1092, and a direct-frequency reference candidate
beating one extra DFT does not prove SC-FDMA or standard ZC.

usage: python -m v1lab.blind_sc <capture.iq> [--L 24] [--plot out.png]
"""
from __future__ import annotations

import argparse
import numpy as np
from scipy.optimize import minimize

from . import iq, lte, scfdma
from .probe import notch_dc


def _collapse(Y_used, used, h, N):
    H = np.fft.fft(h, N)[used]
    W = np.conj(H) / (np.abs(H) ** 2 + 1e-2)        # MMSE-ish equalizer
    U = Y_used * W
    q = np.fft.ifft(U, axis=1) * np.sqrt(U.shape[1])
    return q


def _exkurt(q):
    v = np.concatenate([q.real.ravel(), q.imag.ravel()])
    v = v - v.mean()
    s = v.std() + 1e-12
    return float(np.mean((v / s) ** 4) - 3.0)       # excess kurtosis (QAM<0, gaussian~0)


def run(x, L=24, restarts=4, seed=0):
    Y, idx, used = scfdma.resource_grid(x)
    dk, _ = scfdma.find_dmrs_index(Y, idx, used)
    data = Y[idx != dk][:, used]
    # Historical proxy |H*S|; it equals |H| only for a known constant-modulus reference.
    Hmag = np.sqrt(np.mean(np.abs(Y[idx == dk][:, used]) ** 2, 0))
    N = lte.N
    # init impulse response: an all-pass with the DMRS magnitude spectrum (phase 0)
    Hinit = np.ones(N); Hinit[used] = Hmag
    h0 = np.fft.ifft(Hinit)[:L]

    def pack(h): return np.concatenate([h.real, h.imag])
    def unpack(p): return p[:L] + 1j * p[L:]
    def obj(p): return _exkurt(_collapse(data, used, unpack(p), N))

    rng = np.random.default_rng(seed)
    best = (np.inf, None)
    for r in range(restarts):
        p0 = pack(h0) + (0 if r == 0 else rng.normal(0, np.abs(h0).max() * 0.3, 2 * L))
        res = minimize(obj, p0, method="Powell", options={"maxiter": 4000, "xtol": 1e-4, "ftol": 1e-4})
        if res.fun < best[0]:
            best = (res.fun, unpack(res.x))
    q = _collapse(data, used, best[1], N)
    return q, best[0], used.size, data.shape[0]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture"); ap.add_argument("--fmt", default="s2")
    ap.add_argument("--L", type=int, default=24); ap.add_argument("--plot")
    a = ap.parse_args(argv)
    x = notch_dc(iq.load(a.capture, a.fmt), lte.FS)
    q, k, m, nsym = run(x, L=a.L)
    print(f"used sc {m}, data symbols {nsym}, L={a.L}")
    print(f"min excess-kurtosis: {k:.3f}  (ideal uniform 64QAM ~ -1.238/component; diagnostic only)")
    # per-component levels: count modulus clusters
    qn = q / (np.sqrt(np.mean(np.abs(q) ** 2)) + 1e-9)
    print(f"collapsed |.| spread {np.std(np.abs(qn))/np.mean(np.abs(qn)):.3f}")
    if a.plot:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        p = q.ravel()[:40000]; fig, ax = plt.subplots(figsize=(6, 6))
        ax.plot(p.real, p.imag, ".", ms=0.4); ax.set_aspect("equal")
        ax.set_title(f"blind SC-FDMA collapse (exkurt {k:.2f})"); fig.savefig(a.plot, dpi=110); print("wrote", a.plot)


if __name__ == "__main__":
    main()
