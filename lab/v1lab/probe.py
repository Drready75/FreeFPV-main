"""Blind first look at an unknown bursty OFDM capture.

Estimates occupied bandwidth, burst timing, FFT size (cyclic-prefix lag), symbol period / CP length,
carrier offset and the number of used subcarriers. Validated on synth.bursty_ofdm; see tests/.

usage: python -m v1lab.probe <capture> --fs 30.72e6 [--fmt ci16] [--seconds 0.2] [--plot out.png]
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy import signal

from . import iq


@dataclass
class Report:
    fs: float
    samples: int
    occupied_bw_hz: float = 0.0
    centre_offset_hz: float = 0.0
    bursts: int = 0
    burst_len_us_median: float = 0.0
    burst_period_us_median: float = 0.0
    duty: float = 0.0
    n_fft: int = 0
    cp_lag_contrast: float = 0.0     # peak / median of |R(lag)|: >~5 means a real CP
    symbol_period: int = 0
    n_cp: int = 0
    subcarrier_spacing_hz: float = 0.0
    symbols_per_burst_median: float = 0.0
    cfo_hz: float = 0.0
    used_subcarriers: int = 0
    notes: list[str] = field(default_factory=list)


def occupied_bw(x: np.ndarray, fs: float, frac: float = 0.99) -> tuple[float, float, np.ndarray, np.ndarray]:
    f, p = signal.welch(x, fs=fs, nperseg=min(4096, x.size), return_onesided=False, scaling="density")
    order = np.argsort(f)
    f, p = f[order], p[order]
    floor = np.percentile(p, 5)
    sig = np.clip(p - floor, 0, None)
    c = np.cumsum(sig) / max(sig.sum(), 1e-30)
    lo, hi = f[np.searchsorted(c, (1 - frac) / 2)], f[min(np.searchsorted(c, 1 - (1 - frac) / 2), f.size - 1)]
    return float(hi - lo), float((hi + lo) / 2), f, p


def find_bursts(x: np.ndarray, fs: float, win_s: float = 2e-6, min_len_s: float = 20e-6) -> list[tuple[int, int]]:
    w = max(1, int(win_s * fs))
    pw = np.convolve(np.abs(x) ** 2, np.ones(w) / w, mode="same")
    db = 10 * np.log10(pw + 1e-20)
    lo, hi = np.percentile(db, 10), np.percentile(db, 99)
    if hi - lo < 6:  # continuous signal, or nothing there
        return [(0, x.size)]
    d = np.diff(np.r_[0, (db > (lo + hi) / 2).astype(np.int8), 0])
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return [(int(s), int(e - s)) for s, e in zip(starts, ends) if e - s >= min_len_s * fs]


def cp_lag(x: np.ndarray, min_lag: int = 32, max_lag: int = 8192) -> tuple[int, float]:
    """FFT size = lag of the strongest autocorrelation beyond the spectral-shape region."""
    n = 1 << int(np.ceil(np.log2(x.size + max_lag)))
    X = np.fft.fft(x, n)
    r = np.abs(np.fft.ifft(np.abs(X) ** 2)[: max_lag + 1])
    seg = r[min_lag:]
    k = int(np.argmax(seg))
    return min_lag + k, float(seg[k] / (np.median(seg) + 1e-30))


def _cp_metric(x: np.ndarray, n_fft: int, w: int) -> np.ndarray:
    c = x[:-n_fft] * np.conj(x[n_fft:])
    return np.convolve(c, np.ones(w), mode="valid")  # sum of c over a CP-sized window, complex


def symbol_period(x: np.ndarray, n_fft: int, w: int = 8) -> int:
    s = np.abs(_cp_metric(x, n_fft, w))
    s = s - s.mean()
    n = 1 << int(np.ceil(np.log2(2 * s.size)))
    S = np.fft.fft(s, n)
    r = np.real(np.fft.ifft(np.abs(S) ** 2))
    lo, hi = n_fft + 1, n_fft + n_fft // 2
    coarse = lo + int(np.argmax(r[lo:hi + 1]))
    # That peak is a few samples wide. Refine: correlate over the coarse CP length, take one
    # peak per symbol and fit a line through the peak positions; its slope is the period.
    m = np.abs(_cp_metric(x, n_fft, max(coarse - n_fft, 1)))
    k = m.size // coarse
    if k < 3:
        return coarse
    peaks = np.array([j * coarse + int(np.argmax(m[j * coarse:(j + 1) * coarse])) for j in range(k)])
    # A peak that landed in the neighbouring symbol's chunk would bend the fit: fit, drop outliers, refit.
    idx = np.arange(k)
    slope, icpt = np.polyfit(idx, peaks, 1)
    good = np.abs(peaks - (slope * idx + icpt)) < coarse / 8
    if good.sum() >= 3:
        slope = np.polyfit(idx[good], peaks[good], 1)[0]
    return int(round(slope))


def notch_dc(x: np.ndarray, fs: float, half_width_hz: float = 20e3) -> np.ndarray:
    """Remove the receiver's DC offset. Gated by TDD bursts, it smears into a ±kHz hump that
    swamps the CP correlation at every lag (seen on Sparrow2 captures of the Vista)."""
    X = np.fft.fft(x)
    f = np.fft.fftfreq(x.size, 1 / fs)
    X[np.abs(f) < half_width_hz] = 0
    return np.fft.ifft(X).astype(np.complex64)


def analyse(x: np.ndarray, fs: float) -> Report:
    x = notch_dc(x, fs)
    rep = Report(fs=fs, samples=int(x.size))
    rep.occupied_bw_hz, rep.centre_offset_hz, _, _ = occupied_bw(x, fs)

    bursts = find_bursts(x, fs)
    rep.bursts = len(bursts)
    if bursts:
        lens = np.array([l for _, l in bursts])
        rep.burst_len_us_median = float(np.median(lens) / fs * 1e6)
        rep.duty = float(lens.sum() / x.size)
        if len(bursts) > 1:
            rep.burst_period_us_median = float(np.median(np.diff([s for s, _ in bursts])) / fs * 1e6)
    on = np.concatenate([x[s:s + l] for s, l in bursts]) if bursts else x

    rep.n_fft, rep.cp_lag_contrast = cp_lag(on)
    if rep.cp_lag_contrast < 5:
        rep.notes.append("no clear cyclic-prefix lag: not CP-OFDM, too little signal, or the FFT size is above max_lag")
        return rep
    rep.subcarrier_spacing_hz = fs / rep.n_fft

    longest = max(bursts, key=lambda b: b[1]) if bursts else (0, x.size)
    seg_bursts = [b for b in bursts if b[1] >= 3 * rep.n_fft] or [longest]
    P = int(np.median([symbol_period(x[s:s + l], rep.n_fft) for s, l in seg_bursts[:50]]))
    rep.symbol_period, rep.n_cp = P, P - rep.n_fft
    rep.symbols_per_burst_median = float(np.median([l for _, l in bursts]) / P) if bursts else 0.0

    # CFO from the phase of the CP correlation (unambiguous within ±fs/(2·n_fft)).
    c = np.sum(on[:-rep.n_fft] * np.conj(on[rep.n_fft:]))
    rep.cfo_hz = float(-np.angle(c) * fs / (2 * np.pi * rep.n_fft))

    rep.used_subcarriers = used_subcarriers(x, fs, bursts, rep.n_fft, rep.n_cp, rep.cfo_hz)
    return rep


def symbol_starts(seg: np.ndarray, n_fft: int, n_cp: int) -> int:
    """Phase (0..P-1) of the CP start within a burst: where the CP-window correlation peaks."""
    P = n_fft + n_cp
    m = np.abs(_cp_metric(seg, n_fft, max(n_cp, 1)))
    k = (m.size // P) * P
    if k == 0:
        return 0
    return int(np.argmax(m[:k].reshape(-1, P).sum(axis=0)))


def demod_symbols(x: np.ndarray, fs: float, bursts, n_fft: int, n_cp: int, cfo_hz: float) -> np.ndarray:
    """FFT whole valid symbols after CFO correction; reject impossible CP models."""
    if n_fft <= 0 or n_cp < 0:
        return np.zeros((0, max(n_fft, 0)), np.complex64)
    P = n_fft + n_cp
    if P <= 0:
        return np.zeros((0, max(n_fft, 0)), np.complex64)
    rows = []
    for s, l in bursts:
        if l < P:
            continue
        seg = x[s:s + l] * np.exp(-2j * np.pi * cfo_hz * (s + np.arange(l)) / fs).astype(np.complex64)
        t0 = symbol_starts(seg, n_fft, n_cp)
        for t in range(t0, l - P + 1, P):
            useful_start = t + n_cp
            useful_end = useful_start + n_fft
            if useful_start < 0 or useful_end > seg.size:
                continue
            rows.append(np.fft.fft(seg[useful_start:useful_end]))
    return np.array(rows) if rows else np.zeros((0, n_fft), np.complex64)


def used_subcarriers(x, fs, bursts, n_fft, n_cp, cfo_hz) -> int:
    Y = demod_symbols(x, fs, bursts[:200], n_fft, n_cp, cfo_hz)
    if Y.shape[0] == 0:
        return 0
    pw = 10 * np.log10(np.mean(np.abs(Y) ** 2, axis=0) + 1e-20)
    lo, hi = np.percentile(pw, 5), np.percentile(pw, 95)
    return int(np.count_nonzero(pw > (lo + hi) / 2)) if hi - lo > 6 else n_fft


def plot(x: np.ndarray, fs: float, rep: Report, out: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(3, 1, figsize=(11, 11))
    _, _, f, p = occupied_bw(x, fs)
    ax[0].plot(f / 1e6, 10 * np.log10(p + 1e-30)); ax[0].set(title="PSD", xlabel="MHz", ylabel="dB/Hz")
    n = min(x.size, int(0.02 * fs))
    ax[1].specgram(x[:n], NFFT=256, Fs=fs / 1e6, noverlap=128); ax[1].set(title="first 20 ms", xlabel="ms", ylabel="MHz")
    if rep.n_fft:
        Y = demod_symbols(x, fs, find_bursts(x, fs)[:20], rep.n_fft, rep.n_cp, rep.cfo_hz)
        if Y.size:
            # Remove each bin's mean phase (no equaliser yet) so a constellation shape can show.
            ref = Y / (np.abs(Y) + 1e-12)
            Yc = Y * np.conj(np.exp(1j * np.angle(np.mean(ref ** 4, axis=0)) / 4))
            used = np.mean(np.abs(Y) ** 2, axis=0) > np.median(np.mean(np.abs(Y) ** 2, axis=0))
            pts = Yc[:, used].ravel()[:20000]
            ax[2].plot(pts.real, pts.imag, ".", ms=1); ax[2].set_aspect("equal")
            ax[2].set(title="subcarrier values (per-bin phase removed, no equaliser)")
    fig.tight_layout(); fig.savefig(out, dpi=110)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture")
    ap.add_argument("--fs", type=float, required=True, help="sample rate, Hz")
    ap.add_argument("--fmt", choices=iq.FORMATS)
    ap.add_argument("--seconds", type=float, default=0.2, help="how much of the capture to read")
    ap.add_argument("--offset", type=int, default=0, help="first sample")
    ap.add_argument("--plot")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    x = iq.load(a.capture, a.fmt, count=int(a.seconds * a.fs), offset=a.offset)
    rep = analyse(x, a.fs)
    if a.json:
        print(json.dumps(asdict(rep)))
    else:
        for k, v in asdict(rep).items():
            print(f"{k:28s} {v}")
    if a.plot:
        plot(x, a.fs, rep, a.plot)


if __name__ == "__main__":
    main()
