"""Locate IQ discontinuities using independently re-encoded Vista radio packets.

Estimate the change point without knowing the page size. Check for an
out-of-band transient nearby, then search every complete page of the same IQ
file for the remaining expected waveform. This is not a reconstruction.
"""
import argparse
import ctypes as ct
import json
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve, firwin

from lab.scripts.verify_transport_video import encode
from v1lab import iq, lte
from v1lab.codeword_map import LATE, WIDE_BINS, inverse_wide_channel
from v1lab.comb_reference import reference
from v1lab.lte_transport import segmentation
from v1lab.pilot_transport import DATA_SYMBOLS, _pilot_channel, _slot_cfo
from v1lab.probe import notch_dc
from v1lab.vista_gold import gold_bits
from v1lab.vista_rx import qam_symbol


def change_sample(observed, prediction):
    def correlation(x, y):
        return abs(np.vdot(x, y)) / max(np.linalg.norm(x)*np.linalg.norm(y), 1e-15)

    if correlation(observed[:128], prediction[:128]) < .8:
        return None
    if correlation(observed[-128:], prediction[-128:]) > .55:
        return None
    head = prediction[:128]
    gain = np.vdot(head, observed[:128]) / max(np.vdot(head, head).real, 1e-15)
    advantage = abs(observed)**2 - abs(observed - gain*prediction)**2
    return int(np.argmax(np.cumsum(advantage))) + 1


def examine(lib, path, record):
    raw = iq.load(path, 'ci16')
    x = notch_dc(raw, lte.FS)
    slot = record['slot'] + (len(x)//2 if record['half'] == 'last' else 0)
    starts = slot + lte.SYM_START + lte.CP
    anchor = starts[3]
    omega = _slot_cfo(x, starts)
    if omega is None:
        raise ValueError('no carrier reference at the recorded grant')
    ticks = np.arange(len(x)) - anchor
    aligned = x * np.exp(-1j*omega*ticks)
    pilot = np.fft.fftshift(np.fft.fft(aligned[anchor:anchor+lte.N]))
    fit = _pilot_channel(pilot, reference(np.arange(600)+.5))
    if fit is None:
        raise ValueError('pilot verification failed')
    offset, _ = fit
    aligned *= np.exp(-2j*np.pi*offset*ticks/lte.N)
    inverse = inverse_wide_channel(np.roll(pilot, -offset))
    side = record['side']
    selected = (WIDE_BINS*side > 25) & (WIDE_BINS*side < 575)
    bins = WIDE_BINS[selected]
    logical = bins-1 if side == 1 else 1200+bins
    mask = firwin(129, 525/2048) * np.exp(2j*np.pi*side*300*(np.arange(129)-64)/lte.N)
    observed = fftconvolve(aligned, mask, 'same')
    k, = segmentation(record['tbs'])[0]
    coded = encode(lib, bytes.fromhex(record['payload_hex']), k, 1, 0, qm=2, coded_symbols=12000)
    sequence = np.asarray(gold_bits(0x30000a18, len(coded)), dtype=np.uint8)
    symbols = qam_symbol(coded ^ sequence, 2).reshape(10, 1200)
    rows = []
    estimate = None
    for z, t in zip(symbols, np.r_[starts[list(LATE)], lte.SLOT + starts[list(DATA_SYMBOLS)]]):
        if t+lte.N > len(raw):
            break
        spectrum = np.zeros(lte.N, dtype=complex)
        spectrum[bins % lte.N] = z[logical] / inverse[selected]
        wave = np.fft.ifft(spectrum)
        rows.append((t, wave))
        if estimate is None:
            point = change_sample(observed[t:t+lte.N], wave)
            if point is not None:
                estimate = int(t) + point
    if estimate is None:
        return {'change_estimate': None}

    highpass = abs(fftconvolve(raw, firwin(129, .84, pass_zero=False), 'same'))
    peak = estimate-48 + int(np.argmax(highpass[estimate-48:estimate+49]))
    boundary = 512 * round(peak/512)
    pages = observed[:len(observed)//512*512].reshape(-1, 512)
    norms = np.linalg.norm(pages, axis=1)
    before = []
    after = []
    for start, wave in rows:
        for page in range((start+511)//512, (start+lte.N)//512):
            p = page*512-start
            ref = wave[p:p+512]
            scores = abs(pages @ ref.conj()) / np.maximum(norms*np.linalg.norm(ref), 1e-15)
            if page*512 < boundary:
                before.append(bool(scores[page] > .7 and int(np.argmax(scores)) == page))
            else:
                after.append(float(np.max(scores)))
    return dict(change_estimate=estimate, highpass_peak=peak, page_boundary=boundary,
                peak_offset=peak-boundary, pre_pages=len(before), pre_correct_location=sum(before),
                later_pages=len(after), later_pages_found=sum(v>.7 for v in after),
                highest_later_match=max(after, default=None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libturbofec', required=True, type=Path)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    lib = ct.CDLL(str(args.libturbofec.resolve(strict=True)))
    with args.manifest.open() as stream:
        for line in stream:
            source = json.loads(line)
            for r in source['records']:
                if r.get('payload_hex') and r['qm'] == 2 and len(segmentation(r['tbs'])[0]) == 1:
                    print(json.dumps({'path': source['path'], 'slot': r['slot'],
                                      **examine(lib, source['path'], r)}))


if __name__ == '__main__':
    main()
