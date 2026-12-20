"""Historical fixed-reference recheck using a low-cepstral-lag concentration metric.

This experiment tried to remove confounds in the earlier raw-correlation verdict. Later review found
that a timing-induced linear phase can shift the cepstral impulse outside the fixed +/-L window, and
that unresolved slot phase, reference classes, and allocation prevent a fixed-sequence conclusion.

Clean test (channel+timing-invariant): for two reference instances a,b over the used band,
    c(k) = a(k) * conj(b(k))
If a,b are the SAME sequence S through different SMOOTH channels H_a,H_b (and |S| const), then
    c = |S|^2 * H_a(k) conj(H_b(k))   -> SMOOTH in k  (channel & timing are low-order / low-cepstral-lag)
If the sequence CHANGED (S_a != S_b), c carries S_a conj(S_b) which is spectrally FAST/random.
So: cepstrum = IDFT(c/|c|); concentration = energy within +/-L lags of 0 over total. A high value
is compatible with the same sequence under this bounded-delay model, but is not proof.

Baselines: sym3-vs-sym3 (test) should be HIGH; sym3-vs-sym2 and sym2-vs-sym2 (data) should be LOW.

usage: python -m v1lab.dmrs_recheck <dir> [--L 24]
"""
from __future__ import annotations
import argparse, glob, os
import numpy as np
from . import iq, lte, scfdma
from .probe import notch_dc


def concentration(a, b, L):
    """Cepstral energy within +/-L lags of 0 for c=a*conj(b), phase-only (unit modulus)."""
    c = a * np.conj(b)
    c = c / (np.abs(c) + 1e-12)
    cep = np.fft.ifft(c)
    e = np.abs(cep) ** 2
    idx = np.concatenate([np.arange(0, L + 1), np.arange(len(e) - L, len(e))])
    return float(e[idx].sum() / (e.sum() + 1e-12))


def load(path, fmt):
    files = sorted(glob.glob(os.path.join(path, "*.iq"))) if os.path.isdir(path) else [path]
    caps = []
    for f in files:
        x = notch_dc(iq.load(f, fmt), lte.FS)
        caps.append(scfdma.resource_grid(x))
    return caps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path"); ap.add_argument("--fmt", default="s2"); ap.add_argument("--L", type=int, default=24)
    a = ap.parse_args(argv)
    caps = load(a.path, a.fmt)
    L = a.L

    # within-capture: consecutive sym3 pairs (same session, same ~channel)
    w3, w2, wx = [], [], []
    for (Y, idx, used) in caps:
        s3 = Y[idx == 3][:, used]; s2 = Y[idx == 2][:, used]
        for i in range(min(len(s3), len(s2)) - 1):
            w3.append(concentration(s3[i], s3[i + 1], L))
            w2.append(concentration(s2[i], s2[i + 1], L))
            wx.append(concentration(s3[i], s2[i], L))
    print(f"WITHIN-capture cepstral concentration (+/-{L} lags), random floor ~{(2*L+1)/caps[0][2].size:.3f}")
    print(f"  sym3 vs next sym3 : mean {np.mean(w3):.3f}  (high is compatible with low-delay similarity, not proof of a fixed reference)")
    print(f"  sym3 vs sym2(data): mean {np.mean(wx):.3f}  (baseline, expect low)")
    print(f"  sym2 vs next sym2 : mean {np.mean(w2):.3f}  (data baseline, expect low)")

    # cross-capture (same session snapshots): sym3 of cap i vs sym3 of cap j
    xc = []
    for i in range(len(caps)):
        for j in range(i + 1, len(caps)):
            Yi, ii, ui = caps[i]; Yj, ij, uj = caps[j]
            uu = np.arange(max(ui.min(), uj.min()), min(ui.max(), uj.max()) + 1)
            ai = Yi[ii == 3][:, uu].mean(0); aj = Yj[ij == 3][:, uu].mean(0)
            xc.append(concentration(ai, aj, L))
    print(f"CROSS-capture sym3 (same session), {len(xc)} pairs: mean {np.mean(xc):.3f}  max {np.max(xc):.3f}")

    # control: raw unaligned correlation (what the old verdict used) for comparison
    Yi, ii, ui = caps[0]; Yj, ij, uj = caps[1]
    uu = np.arange(max(ui.min(), uj.min()), min(ui.max(), uj.max()) + 1)
    ai = Yi[ii == 3][:, uu].mean(0); aj = Yj[ij == 3][:, uu].mean(0)
    ain = ai / (np.abs(ai) + 1e-9); ajn = aj / (np.abs(aj) + 1e-9)
    print(f"(old raw |corr| cap0 vs cap1 sym3: {abs(np.vdot(ain, ajn))/uu.size:.3f} — the misleading metric)")


if __name__ == "__main__":
    main()
