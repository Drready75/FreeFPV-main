"""Offline Vista downlink attempt.  This configuration is closed.

The run on the accepted gain-1 capture did not produce a constellation that
beats complex gaussian noise, and a descrambling sweep of those slices found
no CRC.  Do not add modulations, seeds, or CRC checks here.  A credible
FFT grid, timing, allocation, and reference signal have to come first.
Payload decoding is a later question and has no bits to run on yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import iq, lte, pusch_dmrs, vista_gold

# 36.212 CRC24A and CRC24B, without the leading 1 of the polynomial.
CRC24A_POLY = 0x864CFB
CRC24B_POLY = 0x800063
CRC24_MASK = 0xFFFFFF

# Widths frozen by different held-out tests.  Neither is an allocation proof.
FROZEN_ALLOCATIONS = ((1092, 12), (1356, -16))
SCAN_WIDTHS = (1092, 1356)
SCAN_OFFSETS = tuple(range(-40, 41, 4))

# Pairing-record words from the existing elog.  They are tried as Gold seeds
# because they are the only 32-bit identifiers that log actually printed.
LOGGED_SEED_WORDS = (0x38C8160B, 0x3840150E)

ANNEXB = bytes((0, 0, 0, 1))


def crc24(bits: np.ndarray, poly: int) -> int:
    """Return the 24-bit CRC of an LSB-unpacked bit vector, LTE bit order.

    The first array entry is the first bit shifted into the register.  The
    register is initialized to zero and is not inverted at the end.  Appending
    the returned 24 bits, MSB first, makes the same function return zero.
    """
    data = np.asarray(bits, dtype=np.uint8).reshape(-1)
    if data.size == 0 or np.any(data > 1):
        raise ValueError("bits must be a non-empty 0/1 vector")
    reg = 0
    width = 24
    top = 1 << (width - 1)
    for bit in data.tolist():
        feedback = ((reg & top) != 0) ^ int(bit)
        reg = ((reg << 1) & CRC24_MASK)
        if feedback:
            reg ^= poly
    return reg


def crc24_bits(value: int) -> np.ndarray:
    """Pack a 24-bit residue MSB first, matching the LTE attachment order."""
    return np.array([(value >> shift) & 1 for shift in range(23, -1, -1)], dtype=np.uint8)


def crc24_ok(bits: np.ndarray, poly: int) -> bool:
    """True when the vector already ends in a matching CRC."""
    return crc24(bits, poly) == 0


def qam_symbol(bits: np.ndarray, bits_per_symbol: int) -> np.ndarray:
    """Map bits with the 36.211 square-QAM formulas.  Not confirmed on Vista."""
    data = np.asarray(bits, dtype=np.uint8).reshape(-1)
    if bits_per_symbol not in (2, 4, 6):
        raise ValueError("bits_per_symbol must be 2, 4, or 6")
    if data.size % bits_per_symbol or np.any(data > 1):
        raise ValueError("bits must be a 0/1 vector whose length matches the modulation")
    grouped = data.reshape(-1, bits_per_symbol).astype(np.int8)
    if bits_per_symbol == 2:
        i = (1 - 2 * grouped[:, 0]) / np.sqrt(2.0)
        q = (1 - 2 * grouped[:, 1]) / np.sqrt(2.0)
    elif bits_per_symbol == 4:
        i = (1 - 2 * grouped[:, 0]) * (2 - (1 - 2 * grouped[:, 2])) / np.sqrt(10.0)
        q = (1 - 2 * grouped[:, 1]) * (2 - (1 - 2 * grouped[:, 3])) / np.sqrt(10.0)
    else:
        i = (1 - 2 * grouped[:, 0]) * (4 - (1 - 2 * grouped[:, 2]) * (2 - (1 - 2 * grouped[:, 4]))) / np.sqrt(42.0)
        q = (1 - 2 * grouped[:, 1]) * (4 - (1 - 2 * grouped[:, 3]) * (2 - (1 - 2 * grouped[:, 5]))) / np.sqrt(42.0)
    return (i + 1j * q).astype(np.complex64)


def qam_demap(symbols: np.ndarray, bits_per_symbol: int) -> np.ndarray:
    """Hard-demap by the inverse of ``qam_symbol``.  Noise is nearest-level."""
    values = np.asarray(symbols, dtype=np.complex64).reshape(-1)
    if bits_per_symbol == 2:
        scale = np.sqrt(2.0)
        i_bits = _pam_bits(values.real * scale, (0, 2))
        q_bits = _pam_bits(values.imag * scale, (0, 2))
        width = 2
    elif bits_per_symbol == 4:
        scale = np.sqrt(10.0)
        i_bits = _pam_bits(values.real * scale, (2,))
        q_bits = _pam_bits(values.imag * scale, (2,))
        width = 4
    elif bits_per_symbol == 6:
        scale = np.sqrt(42.0)
        i_bits = _pam_bits(values.real * scale, (4, 6, 2))
        q_bits = _pam_bits(values.imag * scale, (4, 6, 2))
        width = 6
    else:
        raise ValueError("bits_per_symbol must be 2, 4, or 6")
    out = np.empty(values.size * width, dtype=np.uint8)
    for bit in range(width // 2):
        out[bit * 2 :: width] = i_bits[:, bit]
        out[bit * 2 + 1 :: width] = q_bits[:, bit]
    return out


def _pam_bits(scaled: np.ndarray, edges: tuple[float, ...]) -> np.ndarray:
    """Return LTE PAM bits for one axis.

    ``edges`` are the positive decision boundaries in the unnormalized odd-integer
    grid.  Two edges means QPSK (sign only).  One edge is 16-QAM.  Three edges
    are 64-QAM, ordered as the b2 threshold, the b4 outer threshold, and the
    b4 inner threshold.
    """
    sign = (scaled < 0).astype(np.uint8)
    mag = np.abs(scaled)
    if len(edges) == 2:
        return sign[:, None]
    if len(edges) == 1:
        inner = (mag >= edges[0]).astype(np.uint8)
        return np.column_stack((sign, inner))
    b2 = (mag >= edges[0]).astype(np.uint8)
    b4 = ((mag >= edges[1]) | (mag < edges[2])).astype(np.uint8)
    return np.column_stack((sign, b2, b4))


def pack_bits(bits: np.ndarray) -> bytes:
    """Pack MSB-first.  A trailing partial byte is dropped."""
    data = np.asarray(bits, dtype=np.uint8).reshape(-1)
    usable = data.size // 8 * 8
    if usable == 0:
        return b""
    return np.packbits(data[:usable]).tobytes()


def annexb_starts(payload: bytes) -> int:
    """Count non-overlapping occurrences of the Annex-B start code."""
    count = 0
    start = 0
    while True:
        found = payload.find(ANNEXB, start)
        if found < 0:
            return count
        count += 1
        start = found + len(ANNEXB)


def decision_directed(symbols: np.ndarray, bits_per_symbol: int, rounds: int = 4) -> tuple[float, np.ndarray]:
    """Remove one complex gain per column and return EVM against the QAM grid.

    ``symbols`` has shape ``(observations, subcarriers)``.  The gain is a coarse
    phase search followed by decision-directed polishing.  A low score says each
    subcarrier cloud matches this square QAM.  It does not recover bit polarity:
    each subcarrier still has its own quadrant choice.
    """
    observed = np.asarray(symbols, dtype=np.complex128)
    if observed.ndim != 2 or observed.shape[0] < 4:
        raise ValueError("need at least four observations per subcarrier")
    if rounds < 1:
        raise ValueError("rounds must be positive")
    target = float(np.mean(np.abs(_all_constellation(bits_per_symbol)) ** 2))
    rms = np.sqrt(np.mean(np.abs(observed) ** 2, axis=0) + 1e-18)
    base = rms / np.sqrt(target)
    phases = np.exp(1j * np.linspace(0.0, 2.0 * np.pi, 32, endpoint=False))
    costs = np.empty((phases.size, observed.shape[1]), dtype=np.float64)
    for index, phase in enumerate(phases):
        trial = observed / (base * phase)
        hard = _hard_symbols(trial, bits_per_symbol)
        costs[index] = np.mean(np.abs(trial - hard) ** 2, axis=0)
    gain = base * phases[np.argmin(costs, axis=0)]
    for _ in range(rounds):
        hard = _hard_symbols(observed / gain, bits_per_symbol)
        gain = np.sum(observed * np.conj(hard), axis=0) / (np.sum(np.abs(hard) ** 2, axis=0) + 1e-18)
    equalized = observed / gain
    error = _constellation_cost(equalized, bits_per_symbol, target)
    return float(np.sqrt(error / target)), equalized


def _hard_symbols(symbols: np.ndarray, bits_per_symbol: int) -> np.ndarray:
    flat = np.asarray(symbols).reshape(-1)
    return qam_symbol(qam_demap(flat, bits_per_symbol), bits_per_symbol).reshape(np.shape(symbols))


def _constellation_cost(symbols: np.ndarray, bits_per_symbol: int, target: float) -> float:
    hard = _hard_symbols(symbols, bits_per_symbol)
    del target
    return float(np.mean(np.abs(np.asarray(symbols) - hard) ** 2))


def _all_constellation(bits_per_symbol: int) -> np.ndarray:
    count = 1 << bits_per_symbol
    bits = np.empty(count * bits_per_symbol, dtype=np.uint8)
    for index in range(count):
        for bit in range(bits_per_symbol):
            bits[index * bits_per_symbol + bit] = (index >> (bits_per_symbol - 1 - bit)) & 1
    return qam_symbol(bits, bits_per_symbol)


def load_grid(path: Path, lane: str):
    """Return the normal-CP grid for one Sparrow2 lane."""
    fmt = "s2" if lane == "ant2" else "s2b"
    samples = iq.load(path, fmt=fmt)
    offset, _score = lte.slot_timing(samples)
    cfo = lte.cfo_fractional(samples, offset)
    grid, index = lte.grid(samples, offset, cfo)
    return grid, index, cfo, offset


def score_allocation(grid: np.ndarray, index: np.ndarray, width: int, offset: int, bits_per_symbol: int) -> float:
    """EVM of data rows after per-bin decision-directed gain removal."""
    bins = pusch_dmrs.shifted_allocation_bins(lte.N, width, offset)
    data = grid[index != 3][:, bins]
    if data.shape[0] < 4:
        raise ValueError("not enough data symbols")
    evm, _equalized = decision_directed(data, bits_per_symbol)
    return evm


@dataclass(frozen=True)
class AllocationScore:
    width: int
    offset: int
    bits_per_symbol: int
    evm: float
    frozen: bool


@dataclass(frozen=True)
class BitCheck:
    seed_name: str
    annexb_starts: int
    crc24a: bool
    crc24b: bool


def descramble(bits: np.ndarray, seed: int, kind: str) -> np.ndarray:
    """XOR bits with either the firmware Gold rule or the 36.211 rule."""
    count = int(np.asarray(bits).size)
    if kind == "lte":
        sequence = vista_gold.lte_gold_bits(seed, count)
    elif kind == "firmware":
        sequence = vista_gold.gold_bits(seed, count)
    else:
        raise ValueError("kind must be 'lte' or 'firmware'")
    return (np.asarray(bits, dtype=np.uint8) ^ np.asarray(sequence, dtype=np.uint8))


def check_bits(bits: np.ndarray, seed_name: str) -> BitCheck:
    payload = pack_bits(bits)
    # CRC is only meaningful on a vector that already includes the 24 check bits.
    return BitCheck(
        seed_name=seed_name,
        annexb_starts=annexb_starts(payload),
        crc24a=crc24_ok(bits, CRC24A_POLY),
        crc24b=crc24_ok(bits, CRC24B_POLY),
    )


def candidate_seeds() -> tuple[tuple[str, str, int], ...]:
    """The seeds that existing evidence can actually name.  Not a 2^31 search."""
    named = [("none", "lte", 0)]
    for word in LOGGED_SEED_WORDS:
        named.append((f"lte-{word:08x}", "lte", word & vista_gold.MASK31))
        named.append((f"fw-{word:08x}", "firmware", word & vista_gold.MASK31))
    for cell in range(504):
        named.append((f"cell-{cell}", "lte", cell))
    return tuple(named)


def best_scores(grid: np.ndarray, index: np.ndarray) -> tuple[AllocationScore, ...]:
    """Score the frozen allocations and a coarse neighborhood around them."""
    found: list[AllocationScore] = []
    seen: set[tuple[int, int, int]] = set()
    jobs = [(width, offset, True) for width, offset in FROZEN_ALLOCATIONS]
    jobs.extend((width, offset, False) for width in SCAN_WIDTHS for offset in SCAN_OFFSETS)
    for width, offset, frozen in jobs:
        for bits_per_symbol in (2, 4, 6):
            key = (width, offset, bits_per_symbol)
            if key in seen:
                continue
            seen.add(key)
            try:
                evm = score_allocation(grid, index, width, offset, bits_per_symbol)
            except ValueError:
                continue
            found.append(AllocationScore(width, offset, bits_per_symbol, evm, frozen))
    if not found:
        raise ValueError("no allocation fit inside the FFT")
    return tuple(sorted(found, key=lambda item: item.evm))


def noise_null_evm(observations: int, subcarriers: int, bits_per_symbol: int, seed: int = 1) -> float:
    """EVM the same fitter assigns to complex gaussian noise.  A real QAM cloud has to beat this."""
    generator = np.random.default_rng(seed)
    noise = generator.normal(size=(observations, subcarriers)) + 1j * generator.normal(size=(observations, subcarriers))
    noise /= np.sqrt(2.0)
    evm, _equalized = decision_directed(noise, bits_per_symbol)
    return evm


def hard_bits(grid: np.ndarray, index: np.ndarray, score: AllocationScore) -> np.ndarray:
    bins = pusch_dmrs.shifted_allocation_bins(lte.N, score.width, score.offset)
    data = grid[index != 3][:, bins]
    _evm, equalized = decision_directed(data, score.bits_per_symbol)
    return qam_demap(equalized.reshape(-1), score.bits_per_symbol)


def assess(path: Path, lane: str = "ant2", seed_limit: int | None = None) -> str:
    """Run one capture and return a text report.  No picture is invented."""
    grid, index, cfo, offset = load_grid(path, lane)
    ranked = best_scores(grid, index)
    best = ranked[0]
    data_rows = int(np.count_nonzero(index != 3))
    null = noise_null_evm(max(data_rows, 4), 48, best.bits_per_symbol)
    bits = hard_bits(grid, index, best)
    checks = [check_bits(bits, "raw")]
    # A free gain per subcarrier fits gaussian noise to a low EVM.  Searching
    # seeds below that null only manufactures chance start codes.
    if best.evm + 0.02 < null:
        seeds = candidate_seeds()
        if seed_limit is not None:
            seeds = seeds[:seed_limit]
        for name, kind, seed in seeds:
            if name == "none":
                continue
            checks.append(check_bits(descramble(bits, seed, kind), name))
    hits = [item for item in checks if item.annexb_starts >= 2 or item.crc24a or item.crc24b]
    lines = [
        f"capture {path} lane {lane}",
        f"timing_offset {offset} cfo_hz {cfo:.2f} symbols {grid.shape[0]}",
        f"best width {best.width} offset {best.offset:+d} bits_per_symbol {best.bits_per_symbol} "
        f"evm {best.evm:.4f} noise_null {null:.4f} frozen {best.frozen}",
        "top5 " + ", ".join(
            f"M={item.width}/off={item.offset:+d}/{item.bits_per_symbol}b/{item.evm:.3f}"
            for item in ranked[:5]
        ),
        f"hard_bits {bits.size} checks {len(checks)} hits {len(hits)}",
    ]
    if hits:
        lines.extend(
            f"hit {item.seed_name} annexb {item.annexb_starts} crc24a {item.crc24a} crc24b {item.crc24b}"
            for item in hits[:10]
        )
    elif best.evm + 0.02 >= null:
        lines.append("constellation fit does not beat complex gaussian noise; seed search not run")
    else:
        lines.append("no CRC24 and no repeated Annex-B start code")
    return "\n".join(lines) + "\n"


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Score one Vista IQ capture. This does not write video.")
    parser.add_argument("capture", type=Path)
    parser.add_argument("--lane", choices=("ant2", "ant3"), default="ant2")
    args = parser.parse_args()
    print(assess(args.capture, args.lane), end="")


if __name__ == "__main__":
    main()
