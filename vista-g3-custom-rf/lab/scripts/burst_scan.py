import glob, numpy as np
from v1lab import iq, probe, lte
N = lte.N
def zc2(y, lo=-600, hi=600):
    c = N//2; z = y[c+lo:c+hi]; z = z/(np.abs(z)+1e-12)
    d = z[1:]*np.conj(z[:-1]); e = d[1:]*np.conj(d[:-1]); m = e.mean()
    return abs(m), np.angle(m)/(2*np.pi)
for f in sorted(glob.glob("../captures/vista_2584/v_*.iq")):
    x0 = iq.load(f, "s2"); x = probe.notch_dc(x0, lte.FS, 1e3)
    bursts = [b for b in probe.find_bursts(x, lte.FS, win_s=2e-6, min_len_s=100e-6)]
    for s, l in bursts:
        if s == 0: continue                      # burst start not inside capture
        seg = x[s:s+l]
        # CP metric over the first 3 symbol periods: find first CP start (window 144)
        c = seg[:-N]*np.conj(seg[N:]); m = np.abs(np.convolve(c, np.ones(144), "valid"))
        t0 = int(np.argmax(m[:2300]))
        out = []
        t = t0
        for j in range(6):
            a = t + 144
            if a + N > seg.size: break
            y = np.fft.fftshift(np.fft.fft(seg[a:a+N]))
            r, ph = zc2(y)
            amp = np.abs(y[N//2-600:N//2+600]); out.append("%.2f/%+.4f/cv%.2f" % (r, ph, amp.std()/amp.mean()))
            t += 2192
        print(f.split('/')[-1], "burst@%d len %.2f ms t0=%d:" % (s, l/lte.FS*1e3, t0), " ".join(out))
