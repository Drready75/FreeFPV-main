"""Offline TS 36.212 downlink hypothesis, one codeword and one spatial layer.

Input LLRs must already be ordered, oriented and descrambled. Positive LLR
means bit zero. A successful synthetic decode does not select this code or
its parameters for Vista. This module does not infer them from IQ.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile

import numpy as np

from .lte_fec import QPP_PARAMETERS, qpp_indices, qpp_parameters
from .vista_rx import CRC24A_POLY, CRC24B_POLY, crc24_ok, qam_symbol


def qam_llrs(points: np.ndarray, qm: int, noise_variance: float) -> np.ndarray:
    """Max-log bit LLRs for unit-RMS 36.211 symbols; variance is E[|n|²]."""
    z = np.asarray(points)
    if z.ndim != 1 or not np.isfinite(z).all() or qm not in (2, 4, 6):
        raise ValueError('expected finite ordered symbols and Qm 2, 4 or 6')
    if not np.isfinite(noise_variance) or noise_variance <= 0:
        raise ValueError('noise variance must be positive and finite')
    # Cartesian labels alternate I, Q. Use the same level map as the firmware
    # table verifier; only the exponent in the likelihood is approximated.
    width = qm // 2
    axis_labels = (np.arange(1 << width)[:, None] >> np.arange(width)) & 1
    labels = np.zeros((len(axis_labels), qm), dtype=np.uint8)
    labels[:, ::2] = axis_labels
    levels = qam_symbol(labels, qm).real
    llrs = np.empty((z.size, qm))
    for parity, component in enumerate((z.real, z.imag)):
        distance = (component[:, None] - levels) ** 2
        for bit in range(width):
            ones = axis_labels[:, bit] == 1
            llrs[:, 2 * bit + parity] = distance[:, ones].min(1) - distance[:, ~ones].min(1)
    return llrs.ravel() / noise_variance


def segmentation(tbs: int) -> tuple[list[int], int]:
    """Return K for each code block and the leading filler count of block zero."""
    if not isinstance(tbs, (int, np.integer)) or tbs <= 0 or tbs % 8:
        raise ValueError('TBS must be a positive whole number of bytes, expressed in bits')
    b = tbs + 24
    count = 1 if b <= 6144 else (b + 6119) // 6120
    total = b if count == 1 else b + 24 * count
    sizes = [row.k for row in QPP_PARAMETERS]
    index = next(i for i, k in enumerate(sizes) if count * k >= total)
    large = sizes[index]
    small = sizes[max(0, index - 1)]
    small_count = 0 if count == 1 else (count * large - total) // (large - small)
    blocks = [small] * small_count + [large] * (count - small_count)
    return blocks, sum(blocks) - total


def rate_match_cycle(k: int, rv: int, filler: int, n_cb: int) -> np.ndarray:
    """Return one transmit cycle as indices into the three concatenated turbo streams."""
    if not all(isinstance(v, (int, np.integer)) for v in (k, rv, filler, n_cb)):
        raise ValueError('code-block and rate-recovery parameters must be integers')
    qpp_parameters(k)
    d = k + 4  # each stream carries four multiplexed tail bits
    rows = (d + 31) // 32
    padded = 32 * rows
    if not 0 < n_cb <= 3 * padded or not 0 <= filler < k or rv not in range(4):
        raise ValueError('invalid circular buffer length, filler count or redundancy version')
    columns = np.array([0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6, 22, 14, 30,
                        1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31])
    pos = np.arange(padded)
    interleaved = 32 * (pos % rows) + columns[pos // rows]
    index = interleaved - (padded - d)
    third = (interleaved + 1) % padded - (padded - d)
    circular = np.full(3 * padded, -1, dtype=np.intp)
    circular[:padded] = np.where(index >= filler, index, -1)
    circular[padded::2] = np.where(index >= filler, d + index, -1)
    circular[padded+1::2] = np.where(third >= 0, 2 * d + third, -1)
    k0 = rows * (2 * ((n_cb + 8 * rows - 1) // (8 * rows)) * rv + 2)
    cycle = np.roll(circular[:n_cb], -(k0 % n_cb))
    cycle = cycle[cycle >= 0]
    if not cycle.size:
        raise ValueError('circular buffer contains only null positions')
    return cycle


def recover_streams(llrs: np.ndarray, k: int, rv: int, filler: int, n_cb: int) -> np.ndarray:
    """Undo LTE turbo rate matching, sum repetitions, leave punctures at zero."""
    llrs = np.asarray(llrs)
    if llrs.ndim != 1 or llrs.dtype.kind not in 'fiu' or not np.isfinite(llrs).all():
        raise ValueError('expected a one-dimensional finite real LLR vector')
    cycle = rate_match_cycle(k, rv, filler, n_cb)
    d = k + 4
    visits = np.resize(cycle, llrs.size)
    return np.bincount(visits, weights=llrs, minlength=3*d).reshape(3, d)


# Eight states, input u, recursive polynomial 1+D²+D³ and parity 1+D+D³.
_states = np.arange(8)[:, None]
_input = np.arange(2)[None, :]
_feedback = _input ^ (_states & 1) ^ ((_states >> 1) & 1)
_next = (_states >> 1) | (_feedback << 2)
_parity = _feedback ^ (_states & 1) ^ ((_states >> 2) & 1)
_incoming = np.argsort(_next.ravel(), kind='stable').reshape(8, 2)


def _constituent(systematic: np.ndarray, parity: np.ndarray) -> np.ndarray:
    """Max-log-MAP posterior with state zero at both ends of the terminated trellis."""
    metric = 0.5 * (systematic[:, None, None] * (1 - 2 * _input)
                    + parity[:, None, None] * (1 - 2 * _parity))
    length = len(systematic)
    forward = np.full((length + 1, 8), -np.inf)
    forward[0, 0] = 0
    for t in range(length):
        scores = (forward[t, :, None] + metric[t]).ravel()
        forward[t + 1] = np.maximum(scores[_incoming[:, 0]], scores[_incoming[:, 1]])
    backward = np.full(8, -np.inf)
    backward[0] = 0
    posterior = np.empty(length)
    for t in range(length - 1, -1, -1):
        future = metric[t] + backward[_next]
        best = np.max(forward[t, :, None] + future, axis=0)
        posterior[t] = best[0] - best[1]
        backward = np.maximum(future[:, 0], future[:, 1])
    return posterior


def _decode_block(streams: np.ndarray, filler: int, iterations: int) -> tuple[np.ndarray, bool]:
    k = streams.shape[1] - 4
    perm = qpp_indices(k)
    tails = streams[:, k:].T.reshape(2, 3, 2)
    sys = streams[0, :k].copy()
    sys[:filler] = 1000.0  # known zero filler bits
    parity0 = np.r_[streams[1, :k], tails[0, :, 1]]
    parity1 = np.r_[streams[2, :k], tails[1, :, 1]]
    prior = np.zeros(k)
    posterior = np.empty(k)
    for _ in range(iterations):
        first = sys + prior
        post = _constituent(np.r_[first, tails[0, :, 0]], parity0)[:k]
        second = sys[perm] + np.clip(post - first, -100, 100)[perm]
        post = _constituent(np.r_[second, tails[1, :, 0]], parity1)[:k]
        posterior[perm] = post
        prior[perm] = np.clip(post - second, -100, 100)
    return (posterior < 0).astype(np.uint8), bool(np.all(posterior[filler:] != 0))


@dataclass(frozen=True)
class TransportResult:
    block_crc: tuple[bool, ...]  # empty when segmentation adds no block CRC
    transport_crc: bool
    payload: bytes | None
    block_ones: tuple[int, ...]
    sufficient_evidence: bool


def decode_transport(llrs: np.ndarray, tbs: int, qm: int, rv: int, *, n_ir: int | None,
                     iterations: int = 4) -> TransportResult:
    """Decode one scheduled codeword. n_ir=None explicitly selects a full buffer."""
    llrs = np.asarray(llrs)
    if (llrs.ndim != 1 or llrs.dtype.kind not in 'fiu' or not np.isfinite(llrs).all()
            or not np.any(llrs) or qm not in (2, 4, 6) or llrs.size % qm):
        raise ValueError('expected finite nonempty real LLRs with evidence and a whole number of QAM symbols')
    if (not isinstance(rv, (int, np.integer)) or rv not in range(4)
            or not isinstance(iterations, (int, np.integer)) or not 1 <= iterations <= 32):
        raise ValueError('expected RV 0..3 and 1..32 turbo iterations')
    if n_ir is not None and (not isinstance(n_ir, (int, np.integer)) or n_ir <= 0):
        raise ValueError('N_IR must be a positive integer')
    blocks, filler = segmentation(tbs)
    per_block, extra = divmod(llrs.size // qm, len(blocks))
    if not per_block:
        raise ValueError('insufficient symbols for the specified code-block segmentation')
    cursor = 0
    recovered, checks, ones = [], [], []
    supported = True
    for i, k in enumerate(blocks):
        e = qm * (per_block + int(i >= len(blocks) - extra))
        capacity = 96 * ((k + 4 + 31) // 32)
        n_cb = capacity if n_ir is None else min(capacity, n_ir // len(blocks))
        nulls = filler if i == 0 else 0
        metrics = recover_streams(llrs[cursor:cursor+e], k, rv, nulls, n_cb)
        cursor += e
        evidence = np.any(metrics != 0)
        bits, no_ties = _decode_block(metrics, nulls, iterations)
        # CRC(zeros) is zero. One observation plus many erasures must never
        # publish an all-zero message synthesized by tie-to-zero decisions.
        supported &= no_ties and np.count_nonzero(metrics) >= k - nulls
        ones.append(int(bits.sum()))
        if len(blocks) > 1:
            checks.append(bool(evidence and crc24_ok(bits, CRC24B_POLY)))
            bits = bits[:-24]
        recovered.append(bits[nulls:])
    tb = np.concatenate(recovered)
    ok = crc24_ok(tb, CRC24A_POLY) and (len(blocks) > 1 or bool(evidence))
    payload = np.packbits(tb[:-24]).tobytes() if ok and all(checks) and supported else None
    return TransportResult(tuple(checks), ok, payload, tuple(ones), bool(supported))


def publish_payload(path: Path, payload: bytes) -> None:
    """Publish complete bytes without replacing an existing output file."""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(payload)
        os.link(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='1-D .npy vector of ordered, descrambled LLRs')
    parser.add_argument('--tbs', type=int, required=True, help='transport-block length in information bits')
    parser.add_argument('--qm', type=int, choices=(2, 4, 6), required=True)
    parser.add_argument('--rv', type=int, choices=range(4), required=True)
    buf = parser.add_mutually_exclusive_group(required=True)
    buf.add_argument('--full-buffer', action='store_true')
    buf.add_argument('--n-ir', type=int, help='soft buffer budget shared by the code blocks')
    parser.add_argument('--output', type=Path, help='new payload file; created only if all integrity checks pass')
    args = parser.parse_args()
    result = decode_transport(np.load(args.input, allow_pickle=False), args.tbs, args.qm, args.rv, n_ir=args.n_ir)
    print(json.dumps({'code_block_crc24b': result.block_crc, 'transport_crc24a': result.transport_crc,
                      'sufficient_evidence': result.sufficient_evidence, 'accepted': result.payload is not None}))
    if result.payload is None:
        raise SystemExit(1)
    if args.output is not None:
        publish_payload(args.output, result.payload)


if __name__ == '__main__':
    main()
