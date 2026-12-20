"""Try both allocations of the RV0/RV2 pair in the same upper-offset Vista recording.

Use the already located grant symbols. Compare coded bits in common *before*
combining signed likelihoods. Preserve punctures and require every CRC. This
experiment does not read a media key, concatenate samples, or decode video.
"""
import argparse
import ctypes as ct
import hashlib
import json
from pathlib import Path

import numpy as np

from v1lab import iq, lte
from v1lab.codeword_map import LATE
from v1lab.comb_reference import reference
from v1lab.control_allocation import PRIMARY, decode_word
from v1lab.grant_transport import gold_signs
from v1lab.lte_transport import qam_llrs, rate_match_cycle, recover_streams
from v1lab.pilot_transport import DATA_SYMBOLS
from v1lab.vista_rx import qam_demap, qam_symbol


SOURCE_HASH = '4e3af6c3d6c52588e75b8b9ef5b1f9d77a6a2ae515e04fc570de9ecffed17d3d'
UPPER_HASH = 'efdb309180f35389b43db99f04badbeb85491f6cc02a662970fc235556c33ee2'
SEED = 0x30000a18
ACTIVE = np.isin(np.arange(1200) % 10, PRIMARY)
# From the accepted timing-only pilot peaks in full-band.jsonl. Recover all
# grant fields from RF; do not infer a lower-side repeat from the upper bytes.
SLOTS = (12113, 104273)


def smooth(values, width):
    return np.convolve(np.pad(values, width//2, mode='edge'), np.ones(width)/width, 'valid')


def allocation(spectrum, bins, times):
    positive = bins[0] > 0
    pilot_bins = bins[::2]
    seq = reference((pilot_bins//2 + 300) % 600 + .5)
    pilot = spectrum(times[3])[pilot_bins % lte.N] * seq.conj()
    delta = pilot[1:] * pilot[:-1].conj()
    lo, hi = (60, 500) if positive else (-160, -20)
    train = (pilot_bins[:-1] >= lo) & (pilot_bins[:-1] < hi)
    slope = np.angle(np.sum(delta[train] / np.maximum(abs(delta[train]), 1e-15))) / 2
    base = smooth(pilot * np.exp(-1j*slope*pilot_bins), 9)
    channel = np.interp(bins, pilot_bins, base) * np.exp(1j*slope*bins)
    noise = np.interp(bins, pilot_bins, smooth(abs(pilot-channel[::2])**2, 17))
    inv = 1 / np.where(abs(channel) > 1e-12, channel, np.inf)
    logical = bins-1 if positive else 1200+bins
    observable = ACTIVE[logical]
    chips = 2*np.searchsorted(np.flatnonzero(ACTIVE), logical[observable])[:, None] + np.arange(2)
    positions = (chips[None, :, :] + 33*np.arange(2)[:, None, None]) % 111
    controls = np.stack([spectrum(t)[bins % lte.N] * inv for t in times[:2]])[:, observable]
    masked = np.stack((controls.real < 0, controls.imag < 0), axis=-1)
    mask = gold_signs(SEED, 3840).reshape(2, 1920)[:, chips] < 0
    clear = masked ^ mask
    return logical, inv, noise, channel, positions, clear


def observe(x, slot):
    times = slot + lte.SYM_START + lte.CP
    anchor = times[3]
    cps = []
    for t in times:
        a, b = x[t-128:t], x[t+lte.N-128:t+lte.N]
        cps.append(np.vdot(a, b) / max(np.linalg.norm(a)*np.linalg.norm(b), 1e-20))
    cps = np.asarray(cps)
    if not np.any(abs(cps) > .6):
        raise ValueError('no cyclic prefix qualified for carrier estimation')
    offset = 8e6/15000
    carrier = np.angle(cps[abs(cps) > .6].sum())/(2*np.pi) + offset
    carrier += round(.35-carrier)

    def spectrum(t):
        phase = -2j*np.pi*(carrier-offset)*(np.arange(lte.N)+t-anchor)/lte.N
        return np.fft.fft(x[t:t+lte.N]*np.exp(phase))

    order = np.r_[times[list(LATE)], (times+lte.SLOT)[list(DATA_SYMBOLS)]]
    observations = {}
    for side, bins in ((1, np.arange(1, 1201)), (-1, np.arange(-480, 0))):
        logical, inv, noise, channel, positions, clear = allocation(spectrum, bins, times)
        if side == 1:
            words, infos = [], []
            for pos, bits in zip(positions, clear):
                train, votes = pos.ravel()[:960], bits.ravel()[:960]
                word = np.bincount(train, weights=1-2*votes.astype(int), minlength=111) < 0
                info, syndrome, crc = decode_word(word.astype('u1'))
                if syndrome or crc or (word[pos.ravel()[960:]] != bits.ravel()[960:]).mean() > 1/3:
                    raise ValueError('unverified control copy')
                words.append(word)
                infos.append(info)
            if not np.array_equal(*infos):
                raise ValueError('control copies differ')
            info = infos[0]
        mcs_offset, rv_offset = (5, 20) if side == 1 else (0, 18)
        mcs = int(info[mcs_offset:mcs_offset+5] @ np.array([1,2,4,8,16]))
        if mcs != (20 if side == 1 else 21):
            raise ValueError('grant layout differs from the two archived allocations')
        rv = 2 if list(info[rv_offset:rv_offset+2]) == [0,1] else 0
        pilot_noise = noise / np.maximum(abs(channel)**2, 1e-25)
        soft = np.zeros((10, 1200, 6))
        train = (abs(bins) >= 20) & (abs(bins) <= (500 if side == 1 else 160))
        for row, t in enumerate(order):
            z = spectrum(t)[bins % lte.N]*inv
            scale = np.sqrt(np.mean(abs(z[train])**2))
            for _ in range(5):
                symbols = qam_symbol(qam_demap(z[train]/scale, 6), 6)
                scale = np.vdot(symbols,z[train]).real / np.vdot(symbols,symbols).real
            if not np.isfinite(scale) or scale <= 0:
                raise ValueError('invalid gain estimate')
            z /= scale
            residual = abs(z-qam_symbol(qam_demap(z,6),6))**2
            variance = np.maximum(smooth(residual, 25), pilot_noise) + .0005
            soft[row, logical, :] = (qam_llrs(z,6,1).reshape(-1,6)/variance[:,None]).clip(-2500,2500)
        agreement = np.stack([w[p] == c for w,p,c in zip(words,positions,clear)])
        bands = []
        if side == -1:
            for k in range(-480, 0, 40):
                keep = (bins[ACTIVE[logical]] >= k) & (bins[ACTIVE[logical]] < k+40)
                part = agreement[:,keep,:]
                bands.append({'first_bin': k, 'tested': part.size, 'correct': int(part.sum())})
        observations[side] = (mcs, rv, soft.ravel()*gold_signs(SEED,soft.size), bands)
    return info, observations


def unpack_code(llrs, blocks, k, rv):
    ncb = 3 * ((k+4+31)//32) * 32
    return np.stack([recover_streams(row, k, rv, 0, ncb).ravel()
                     for row in llrs.reshape(blocks, -1)])


def decode(lib, observations, k, blocks, mcs):
    ncb = 3 * ((k+4+31)//32) * 32
    # Serialize one full RV0 cycle per block: the existing native decoder's
    # rate recovery then reconstructs the exact accumulated mother-code LLRs.
    cycle = rate_match_cycle(k,0,0,ncb)
    llrs = np.ascontiguousarray(observations[:,cycle].ravel(), dtype='f4')
    out = (ct.c_uint8*8236)()
    mask = ct.c_uint()
    n = lib.vista_decode_observed_rv(llrs.ctypes.data_as(ct.POINTER(ct.c_float)), llrs.size, mcs, 0,
                                    out,ct.byref(mask),None,None)
    if n < 0 or (n and mask.value != (1<<blocks)-1):
        raise ValueError('decoder did not complete with valid CRC evidence')
    return {'block_mask': mask.value, 'transport_bytes': n,
            'transport_sha256': hashlib.sha256(bytes(out[:n])).hexdigest() if n else None}


def run(path, library):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_HASH:
        raise ValueError('expected the pinned 02.iq capture')
    lib = ct.CDLL(str(library.resolve(strict=True)))
    x = iq.load(path, 's2')
    x -= x.mean()
    (info0, first), (info2, second) = [observe(x, slot) for slot in SLOTS]
    if not np.array_equal(info0[:18],info2[:18]) or not np.array_equal(info0[22:29],info2[22:29]):
        raise ValueError('grant fields outside the RV pairs differ')
    report = {}
    for side, k, blocks in ((1,5824,5), (-1,5440,6)):
        mcs, rv0, llr0, bands0 = first[side]
        mcs2, rv2, llr2, bands2 = second[side]
        if (mcs, rv0, rv2) != (mcs2, 0, 2):
            raise ValueError('not an RV0/RV2 pair')
        a, b = [unpack_code(llr, blocks, k, rv) for llr, rv in ((llr0, 0), (llr2, 2))]
        common = (a != 0) & (b != 0)
        strong = common & (abs(a) >= 4) & (abs(b) >= 4)
        agree = np.signbit(a) == np.signbit(b)
        # Compare high-confidence shared mother-code observations against two
        # controls. Neither CRCs nor known payload bytes select the repeat.
        def comparison(other):
            keep = (abs(a) >= 4) & (abs(other) >= 4)
            return [int(((np.signbit(a)==np.signbit(other)) & keep).sum()),int(keep.sum())]
        wrong_rv = comparison(unpack_code(llr2, blocks, k, 0))
        wrong_block = comparison(np.roll(b, 1, axis=0))
        # Moving a whole block can also move the aperture: on the lower side
        # there are too few shared strong positions for that control alone.
        # Keep the *identical* strong sites and rotate their sign sequence
        # within each block, preserving the per-block bit balance.
        rotated_correct = 0
        per_block = []
        for x0, x2, keep in zip(a,b,strong):
            left, right = np.signbit(x0[keep]), np.signbit(x2[keep])
            rotated_correct += int((left == np.roll(right,len(right)//2)).sum())
            per_block.append([int((left == right).sum()),len(left)])
        rotated = [rotated_correct,int(strong.sum())]
        qualifies = (strong.sum() >= 200 and agree[strong].mean() >= .80 and
                     all(n >= 200 and good/n < .65 for good,n in (wrong_rv,rotated)))
        result = {'mcs':mcs, 'individual': [decode(lib,v,k,blocks,mcs) for v in (a,b)],
                  'strong_common': comparison(b), 'all_common': [int(agree[common].sum()),int(common.sum())],
                  'wrong_rv': wrong_rv, 'wrong_block': wrong_block, 'rotated_same_sites': rotated,
                  'strong_common_per_block': per_block, 'repeat_supported': bool(qualifies),
                  'combined': decode(lib,a+b,k,blocks,mcs) if qualifies else None,
                  'lower_control_bands': [bands0,bands2] if side<0 else []}
        if side == 1 and (not qualifies or any(item['transport_sha256'] != UPPER_HASH for item in
                                               [*result['individual'],result['combined']])):
            raise ValueError(f'known upper-side control failed: {result}')
        report[str(side)] = result
    return {'input_sha256': SOURCE_HASH,'sample_offsets': SLOTS, 'same_capture': True,
            'acquisition_continuity_known': False, 'sides': report}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path('work/g3-upper8-k5565lmp')
    parser.add_argument('--input',type=Path,default=root/'02.iq')
    parser.add_argument('--library',type=Path,default=root/'media-transport-rv.dylib')
    args = parser.parse_args()
    print(json.dumps(run(args.input,args.library),indent=2))
