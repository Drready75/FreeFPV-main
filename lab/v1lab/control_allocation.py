"""Recover a repeated 111-bit PHY word from the two early QPSK symbols.

This is public linear PHY whitening, not media decryption. Fit only on the
specified training files. All other captures use the same predicted masks.
No device access, link keys, or CRC search is involved.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .codeword_map import WIDE_BINS

PERIOD = 111
GENERATORS = (0o133, 0o171, 0o165)
FORWARD_TAPS = (0, 1, 2, 4, 5, 6, 32, 33)  # product of the two degree-31 LTE recurrences


def allocation_bits(points: np.ndarray, residues: tuple[int, ...]) -> np.ndarray:
    """Hard I,Q bits, positive frequencies first, on specified tones out of ten."""
    if points.shape != WIDE_BINS.shape:
        raise ValueError('expected the wide FFT-bin map')
    bins = np.r_[np.arange(1, 601), np.arange(-600, 0)]
    active = np.isin(np.arange(1200) % 10, residues)
    z = points[np.searchsorted(WIDE_BINS, bins[active])]
    return np.column_stack((z.real < 0, z.imag < 0)).ravel().astype(np.uint8)


PRIMARY = (0, 1, 2, 3, 6, 7, 8, 9)

MODEL = dict(version=1, fft_size=2048, pilot_symbol=3, bin_ranges=[[1, 600], [-600, -1]],
             primary_tones_mod_10=list(PRIMARY), bit_order=['I<0', 'Q<0'], period=PERIOD,
             positive_chip_range=[0, 960], negative_chip_range=[960, 1920],
             symbol_word_roll=[0, 33], mask_offset=[0, 1920], mask_forward_taps=list(FORWARD_TAPS),
             mask_degree=62, mask_nc=1600, info_bits=37, generators_octal=[oct(x) for x in GENERATORS],
             branch_order=[0, 1, 2], column_order='bit_reverse_5(i) XOR 1', filler_positions=27,
             crc_full_polynomial='0x19b', crc_init=0, crc_xorout=0, crc_reflected=False,
             min_positive_agreement=.94, random_control_seed=111)


def primary_bits(points: np.ndarray) -> np.ndarray:
    return allocation_bits(points, PRIMARY)


def sequence_basis(length: int) -> np.ndarray:
    """One row per chip time, one column per initial bit of the linear recurrence."""
    if length < 62:
        raise ValueError('need at least 62 chips')
    basis = np.empty((length, 62), dtype=np.uint8)
    basis[:62] = np.eye(62, dtype=np.uint8)
    taps = np.array(FORWARD_TAPS)
    for t in range(length - 62):
        basis[t + 62] = np.bitwise_xor.reduce(basis[t + taps], axis=0)
    return basis


def gf2_solve(matrix: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    """Solve a square full-rank system. Never silently choose free bits."""
    n = matrix.shape[0]
    if matrix.shape != (n, n) or rhs.shape != (n,):
        raise ValueError('expected a square binary system')
    a = np.column_stack((matrix, rhs)).astype(np.uint8)
    for i in range(n):
        choices = np.flatnonzero(a[i:, i])
        if not choices.size:
            raise ValueError('singular binary system')
        other = i + choices[0]
        a[[i, other]] = a[[other, i]]
        selected = a[:, i].astype(bool)
        selected[i] = False
        a[selected] ^= a[i]
    return a[:, -1]


def fit_mask(records: np.ndarray, length: int = 1920) -> tuple[np.ndarray, dict]:
    """Fit a recurrence from training differences; resolve noisy chips by agreement.

    Locations 64..319 lie away from the DC notch. Choose among non-overlapping
    62-equation fits on this interval using only the first 480 differences.
    Never use a validation capture to choose an initial state.
    """
    if records.ndim != 2 or records.shape[1] != 1920 or len(records) < 2 or length < 1920:
        raise ValueError('need at least two training records of 1920 hard bits')
    d = records[:, PERIOD:] ^ records[:, :-PERIOD]
    basis = sequence_basis(length)
    delta = basis[PERIOD:1920] ^ basis[:1920-PERIOD]
    candidates = []
    for row in d:
        for start in (64, 128, 192, 256):
            select = slice(start, start + 62)
            state = gf2_solve(delta[select], row[select])
            pred = (delta[:480] @ state) & 1
            candidates.append((np.mean(pred == d[:, :480]), state))
    score, state = max(candidates, key=lambda item: item[0])
    mask = (basis @ state) & 1
    check = (delta[480:] @ state) & 1
    return mask, {'training': float(score), 'unused_training_chips': float(np.mean(d[:, 480:] == check))}


def fold(bits: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, float]:
    """Infer the word on negative frequencies only; predict positive frequencies."""
    if bits.shape != (1920,) or mask.size < bits.size:
        raise ValueError('expected a primary control record and a full mask')
    clear = bits ^ mask[:1920]
    position = np.arange(1920) % PERIOD
    training = position[960:]
    ones = np.bincount(training, weights=clear[960:], minlength=PERIOD)
    count = np.bincount(training, minlength=PERIOD)
    word = (2 * ones > count).astype(np.uint8)
    return word, float(np.mean(word[position[:960]] == clear[:960]))


@lru_cache(maxsize=2)
def convolutional_matrices(interleaved: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Encode all 37 unit inputs, then invert the first transmitted branch over GF(2)."""
    identity = np.eye(37, dtype=np.uint8)
    columns = [int(f'{i:05b}'[::-1], 2) ^ 1 for i in range(32)]
    indices = np.arange(64).reshape(2, 32)[:, columns].T.ravel() - 27
    select = indices[indices >= 0] if interleaved else np.arange(37)
    streams = []
    for generator in GENERATORS:
        impulses = [np.roll(identity, 6 - i, axis=1) for i in range(7) if generator >> i & 1]
        streams.append(np.bitwise_xor.reduce(impulses)[:, select])
    inverse = np.stack([gf2_solve(streams[0].T, v) for v in identity])
    return np.hstack(streams), inverse


def polynomial_remainder(bits: np.ndarray, generator: int) -> int:
    """MSB first, leading coefficient included, zero initial state."""
    top = 1 << (generator.bit_length() - 1)
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
        if value & top:
            value ^= generator
    return value


def decode_word(word: np.ndarray, interleaved: bool = True):
    """Infer information from branch 0; branches 1 and 2 supply 74 independent positions."""
    generator, inverse = convolutional_matrices(interleaved)
    info = (word[:37] @ inverse) & 1
    syndrome_weight = int(np.count_nonzero(((info @ generator) & 1) != word))
    return info, syndrome_weight, polynomial_remainder(info, 0x19B)
