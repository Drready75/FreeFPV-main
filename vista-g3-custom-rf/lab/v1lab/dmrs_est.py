"""Historical attempt to estimate a symbol-3 reference by phase high-pass separation.

Historical model (not confirmed): slot symbol index 3 carries one fixed sequence S(f), coherent
within and across captures, and T(f)=H(f)*S(f). Later work found multiple/uncertain reference
classes and an unresolved absolute symbol phase.

Key lever (new vs the 5 blind methods): at short range the channel H(f) is spectrally SMOOTH
(short delay spread -> wide coherence bandwidth >> 15 kHz), while a pseudo-random DMRS phase S(f)
is spectrally FAST. So separate them on the UNWRAPPED phase of T along frequency:
    arg(T) = arg(H)  (slow)  +  arg(S)  (fast)
Low-pass arg(T) along f (moving average, window W subcarriers) -> arg(H); subtract -> arg(S).
A per-capture / per-slot timing offset or cyclic shift is a LINEAR ramp in f (slow) -> also removed,
which is why this is robust to timing and to any per-slot DMRS cyclic-shift hop. Denoise arg(S) by
averaging the unit phasor exp(j*arg(S)) over all symbol-3 instances and all captures (S is fixed).

Assumes S is approximately constant-modulus. Capture measurements do not establish that assumption.

Validation: use the recovered S as a known pilot. For each data symbol,
    U(f) = Y_data(f) / T_ref(f) * S(f) = DFT_M(qam) / H * H ... -> actually:
    Y_data = H * DFT_M(qam);  T_ref = H * S  (same slot, H shared)
    (Y_data / T_ref) * S = DFT_M(qam)        <- H and S both cancel exactly
    qam = IDFT_M(DFT_M(qam))
so IDFT over the candidate band would collapse under this model. R4 and excess kurtosis are only
diagnostics: ideal uniform square 64-QAM has phase-normalized R4 about 0.196 and component excess
kurtosis about -1.238, so R4 near 1 is not a 64-QAM success criterion.

usage: python -m v1lab.dmrs_est <dir> [--win 31] [--sweep] [--plot out.png]
"""
from __future__ import annotations
import argparse, glob, os
import numpy as np
from . import iq, lte, scfdma
from .probe import notch_dc


DC = lte.N // 2  # 1024


def central_used(M):
    """Historical centered candidate mapping; not a validated allocation."""
    half = M // 2
    left = np.arange(DC - half, DC)
    right = np.arange(DC + 1, DC + 1 + half)
    return np.concatenate([left, right])


def _unwrap(a):
    return np.unwrap(a)


def lowpass_phase(phase, win):
    """Moving-average smoothing of an unwrapped phase vector (odd window)."""
    if win < 3:
        return np.zeros_like(phase)
    k = np.ones(win) / win
    # reflect-pad to avoid edge transients
    pad = win // 2
    p = np.pad(phase, pad, mode="reflect")
    return np.convolve(p, k, mode="valid")


def ref_phase_residual(Yref_used, win):
    """Per reference-symbol instance: high-pass the unwrapped phase -> arg(S) estimate (+noise)."""
    out = []
    for row in Yref_used:
        ph = _unwrap(np.angle(row))
        resid = ph - lowpass_phase(ph, win)
        out.append(np.exp(1j * resid))
    return np.array(out)


def estimate_S(captures, used, win):
    """Average exp(j*arg(S)) across all symbol-3 instances in all captures. Returns S(f) (unit modulus)."""
    phasors = []
    magspread = []
    for (Y, idx, _auto) in captures:
        ref = Y[idx == 3][:, used]
        if ref.shape[0] < 2:
            dk, _ = scfdma.find_dmrs_index(Y, idx, used)
            ref = Y[idx == dk][:, used]
        phasors.append(ref_phase_residual(ref, win))
        m = np.abs(ref)
        magspread.append(np.std(m, axis=0).mean() / (np.mean(m) + 1e-9))
    P = np.concatenate(phasors, axis=0)
    S = np.mean(P, axis=0)                 # coherent average of unit phasors
    coh = np.abs(S)                        # per-sc coherence 0..1 (1 = perfectly consistent)
    S = S / (np.abs(S) + 1e-12)            # back to unit modulus
    return S, float(coh.mean()), float(np.mean(magspread))


def despread_with_S(Y, idx, used, S):
    """Use S as known pilot; collapse data symbols to QAM. Returns (qam_symbols, R4, exkurt)."""
    ref = Y[idx == 3][:, used]
    if ref.shape[0] < 2:
        dk, _ = scfdma.find_dmrs_index(Y, idx, used)
        ref = Y[idx == dk][:, used]
    Tref = np.mean(ref * np.exp(-1j * np.angle(ref[0:1])), axis=0)  # coherent-avg reference (H*S)
    data = Y[idx != 3][:, used]
    U = data * np.conj(Tref) / (np.abs(Tref) ** 2 + 1e-2 * np.mean(np.abs(Tref) ** 2)) * S
    q = np.fft.ifft(U, axis=1) * np.sqrt(used.size)
    q4 = q ** 4
    ph = np.angle(np.mean(q4, axis=1, keepdims=True)) / 4
    qc = q * np.exp(-1j * ph)
    r4 = float(np.abs(np.mean((qc / (np.abs(qc) + 1e-9)) ** 4)))
    v = np.concatenate([qc.real.ravel(), qc.imag.ravel()]); v = (v - v.mean()) / (v.std() + 1e-12)
    exk = float(np.mean(v ** 4) - 3)
    return qc, r4, exk


def load_captures(path, fmt):
    files = sorted(glob.glob(os.path.join(path, "*.iq"))) if os.path.isdir(path) else [path]
    caps = []
    for f in files:
        try:
            x = notch_dc(iq.load(f, fmt), lte.FS)
            caps.append(scfdma.resource_grid(x))
        except Exception as e:
            print("skip", os.path.basename(f), e)
    return caps, files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path"); ap.add_argument("--fmt", default="s2")
    ap.add_argument("--win", type=int, default=31)
    ap.add_argument("--M", type=int, default=1386, help="historical candidate width; held-out allocation is broad/unstable")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--plot")
    a = ap.parse_args(argv)

    caps, files = load_captures(a.path, a.fmt)
    print(f"{len(caps)} captures, auto used-band sizes {[c[2].size for c in caps]}; using fixed M={a.M}")
    used = central_used(a.M)

    wins = [11, 17, 25, 31, 41, 55, 71, 91] if a.sweep else [a.win]
    best = None
    for win in wins:
        S, coh, magspread = estimate_S(caps, used, win)
        # validate on all captures (pool R4/exkurt)
        r4s, exks = [], []
        for (Y, idx, _auto) in caps:
            _, r4, exk = despread_with_S(Y, idx, used, S)
            r4s.append(r4); exks.append(exk)
        r4 = float(np.mean(r4s)) if r4s else float("nan")
        exk = float(np.mean(exks)) if exks else float("nan")
        print(f"win={win:3d}  phase-coherence(arg S) {coh:.3f}  |T|magspread {magspread:.3f}  "
              f"-> despread R4 {r4:.3f}  exkurt {exk:.3f}")
        if best is None or (not np.isnan(r4) and r4 > best[0]):
            best = (r4, win, S, exk)

    r4, win, S, exk = best
    print(f"\nBEST win={win}  R4={r4:.3f}  exkurt={exk:.3f}  "
          f"(diagnostic only; this does not prove 64-QAM, S, allocation, or SC-FDMA)")

    if a.plot:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        Y, idx, _auto = caps[0]
        qc, _, _ = despread_with_S(Y, idx, used, S)
        p = qc.ravel()[:40000]
        fig, ax = plt.subplots(1, 2, figsize=(12, 6))
        ax[0].plot(S.real, S.imag, ".", ms=1); ax[0].set_aspect("equal")
        ax[0].set_title(f"recovered S(f) phasors (win={win})")
        ax[1].plot(p.real, p.imag, ".", ms=0.4); ax[1].set_aspect("equal")
        ax[1].set_title(f"despread data (R4 {r4:.2f} exkurt {exk:.2f})")
        fig.savefig(a.plot, dpi=110); print("wrote", a.plot)


if __name__ == "__main__":
    main()
