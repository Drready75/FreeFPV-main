"""Reliability-ordered GF(2) solution for a punctured LTE turbo code block.

Contiguous tone erasures can stop iterative turbo decoding even with no noise.
Solve for the information bits using the most reliable independent equations.
This is an exact erasure decoder; wrong hard observations can spoil a basis.
The caller must check the block and transport CRCs before publishing data.
"""
from functools import lru_cache

import numpy as np

from .lte_fec import qpp_indices


def parity_equations(systematic):
    parity = []
    # Zero-state constituent: register values are linear forms in the input.
    a = b = c = 0
    for x in systematic:
        feedback = x ^ a ^ b
        parity.append(feedback ^ a ^ c)
        a, b, c = b, c, feedback
    return parity


@lru_cache(maxsize=8)
def generator_rows(k):
    sys = [1 << i for i in range(k)]
    interleaved = [sys[i] for i in qpp_indices(k)]
    return sys + parity_equations(sys) + parity_equations(interleaved)


def solve_block(streams, filler):
    k = streams.shape[1] - 4
    # Omit the multiplexed trellis tails. The ordinary code positions alone
    # must supply a full-rank system. Do not infer missing pivots from a CRC.
    llrs = streams[:, :k].ravel()
    order = np.argsort(-np.abs(llrs), kind='stable')
    gen = generator_rows(k)
    basis = {i: (1 << i, 0) for i in range(filler)}
    for index in order:
        if llrs[index] == 0:
            break
        row, bit = gen[index], int(llrs[index] < 0)
        while row:
            pivot = row.bit_length() - 1
            prior = basis.get(pivot)
            if prior is None:
                basis[pivot] = row, bit
                break
            row ^= prior[0]
            bit ^= prior[1]
        if len(basis) == k:
            break
    if len(basis) != k:
        return None
    solution = 0
    for i in range(k):
        row, bit = basis[i]
        bit ^= (row & solution).bit_count() & 1
        solution |= bit << i
    return np.fromiter(((solution >> i) & 1 for i in range(k)), dtype=np.uint8, count=k)
