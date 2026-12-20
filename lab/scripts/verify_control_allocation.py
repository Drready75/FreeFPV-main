"""Freeze or apply version 1 of the Vista early-QPSK experiment on raw G3 IQ."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np

from v1lab.codeword_map import read_windows, resource_slots
from v1lab.control_allocation import (FORWARD_TAPS, MODEL, PERIOD, allocation_bits,
                                      decode_word, fit_mask, gf2_solve, polynomial_remainder, primary_bits)
from v1lab.vista_gold import gold_bits


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(paths):
    rows = [[], []]
    sources = []
    for path in sorted(paths):
        if not path.parent.name.startswith('g3-vista-live16-accepted-'):
            raise ValueError('only live16 discovery files can supply the freeze')
        sources.append({'name': path.name, 'sha256': digest(path)})
        for _, signal, phase in read_windows(path, 'ci16'):
            for _, data in resource_slots(signal, phase):
                for index in (0, 1):
                    row = data.get(index)
                    if row and row.accepted and row.order == 4:
                        rows[index].append(primary_bits(row.points))
    first, _ = fit_mask(np.stack(rows[0]), 3840)
    second, _ = fit_mask(np.stack(rows[1]))
    # This decomposition predicts the entire second symbol without a second seed.
    base = np.array(gold_bits(0, 62), dtype=np.uint8)
    design = np.stack([np.array(gold_bits(1 << i, 62), dtype=np.uint8) ^ base for i in range(31)], 1)
    seed_bits = gf2_solve(design[:31], first[:31] ^ base[:31])
    seed = sum(int(v) << i for i, v in enumerate(seed_bits))
    if not np.array_equal(first[1920:], second) or not np.array_equal(first, gold_bits(seed, 3840)):
        raise ValueError('the training rows do not support a continuous Gold mask')
    return {'model': MODEL, 'gold_seed': hex(seed), 'sources': sources, 'rows_by_symbol': list(map(len, rows))}


def score(bits, chips, symbol, indices, *, shift=0):
    """Use only negative tones for majority votes. Positive bits never resolve a tie."""
    negative = indices >= 960
    pos = indices % PERIOD
    clear = bits ^ chips[indices]
    count = np.bincount(pos[negative], minlength=PERIOD)
    ones = np.bincount(pos[negative], weights=clear[negative], minlength=PERIOD)
    if not np.all(count):
        raise ValueError('missing codeword coordinates on negative frequencies')
    word = np.roll((ones * 2 > count).astype(np.uint8), shift)
    errors = int(np.count_nonzero(word[pos[~negative]] != clear[~negative]))
    word = np.roll(word, MODEL['symbol_word_roll'][symbol])
    info, syndrome, crc = decode_word(word)
    n = int((~negative).sum())
    passed = errors <= (1 - MODEL['min_positive_agreement']) * n and syndrome == 0 and crc == 0
    return dict(errors=errors, bits=n, ber=errors / n, exact=(errors == 0), syndrome=syndrome,
                crc8=crc, ties=int(np.sum(ones * 2 == count)), verified=bool(passed and info[:29].any()),
                word=''.join(map(str, word)), info=''.join(map(str, info)))


def alternatives(word, info):
    """Fixed alternative models. Each result is a residue or number of failed equations."""
    a = np.fromiter(map(int, word), dtype=np.uint8)
    b = np.fromiter(map(int, info), dtype=np.uint8)
    return dict(triplicate_37=int(np.count_nonzero(a[37:] != np.tile(a[:37], 2))),
                cyclic_even=polynomial_remainder(a, 3), cyclic_x3_plus_1=polynomial_remainder(a, 9),
                # Shorten BCH(127,120) by 16 leading zero symbols; primitive x^7+x^3+1.
                shortened_bch_111_104=polynomial_remainder(a, 0x89),
                crc8_07_on_info=polynomial_remainder(b, 0x107),
                conv_without_interleaver=decode_word(a, interleaved=False)[1],
                word_as_gold=int(np.count_nonzero(a[62:] != np.bitwise_xor.reduce(
                    [a[t:t + len(a) - 62] for t in FORWARD_TAPS]))))


def permutations():
    rng = np.random.default_rng(MODEL['random_control_seed'])
    # Apply the same random permutation to each frequency half. No bit crosses the split.
    tone = (2 * rng.permutation(480)[:, None] + np.arange(2)).ravel()
    bit = rng.permutation(960)
    return {name: np.r_[p, 960 + p] for name, p in [('random_tones', tone), ('random_bits', bit)]}


def evaluate(path, fmt, masks, shuffled):
    records = []
    counts = Counter()
    all_chips = np.arange(1920)
    # The secondary control has two distinct tones per ten. Use corresponding
    # packed chip coordinates and an equally short primary control (no tiling).
    short = all_chips.reshape(-1, 8)[:, :2].ravel()
    for half, signal, phase in read_windows(path, fmt):
        for slot, data in resource_slots(signal, phase):
            counts['pilot_slots'] += 1
            for index, row in data.items():
                if not row.accepted or row.order != 4:
                    continue
                late = index > 1
                symbol = 0 if late else index
                mask = masks[symbol]
                primary = primary_bits(row.points)
                cases = {'late_qpsk' if late else 'primary': (primary, all_chips, 0)}
                if not late:
                    cases.update({name: (primary[order], all_chips, 0) for name, order in shuffled.items()})
                    cases.update(wrong_shift=(primary, all_chips, 1), matched_primary=(primary[short], short, 0),
                                 secondary=(allocation_bits(row.points, (4, 5)), short, 0))
                measured = {}
                for name, (bits, indices, shift) in cases.items():
                    result = score(bits, mask, symbol, indices, shift=shift)
                    if name == 'primary':
                        result['alternatives'] = alternatives(result['word'], result['info'])
                    else:
                        del result['word'], result['info']
                    measured[name] = result
                late_orders = {str(i): r.order for i, r in data.items() if i > 1 and r.accepted}
                records.append(dict(half=half, slot=slot, symbol=index, late_orders=late_orders, cases=measured))
    return dict(path=str(path), sha256=digest(path), pilot_slots=counts['pilot_slots'], records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'score'))
    parser.add_argument('model', type=Path)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--fmt', choices=('ci16', 's2', 's2b', 'cf32'), default='ci16')
    args = parser.parse_args()
    if args.action == 'freeze':
        if args.fmt != 'ci16':
            parser.error('the live16 discovery captures use ci16')
        value = freeze(args.files)
        with args.model.open('x') as out:
            print(json.dumps(value, indent=2), file=out)
        return
    config = json.loads(args.model.read_text())
    if config['model'] != MODEL:
        raise ValueError('incompatible control model version or mapping')
    masks = np.array(gold_bits(int(config['gold_seed'], 16), 3840), dtype=np.uint8).reshape(2, 1920)
    shuffled = permutations()
    for path in args.files:
        result = evaluate(path, args.fmt, masks, shuffled)
        result['model_sha256'] = digest(args.model)
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
