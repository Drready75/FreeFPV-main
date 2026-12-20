"""Strict host-only CRB1 burst encoding and decoding for the fast OFDM profile.

This module produces and consumes NumPy arrays only. It has no device, network,
radio-control, sink, or transmit backend.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
import zlib

import numpy as np

from .phy import FAST_TEST_PROFILE, OfdmProfile, demap_symbols, map_bits, ofdm_demodulate, ofdm_modulate


_MAGIC = b"B1"
_VERSION = 1
_BPSK = 1
_MAX_PAYLOAD_BYTES = 1024
_MAX_CAPTURE_SAMPLES = 65_536
_DEFAULT_MAX_START_SAMPLE = 4096
_PREAMBLE_HALF_SAMPLES = FAST_TEST_PROFILE.fft_size
FAST_BURST_PREAMBLE_SAMPLES = 2 * _PREAMBLE_HALF_SAMPLES
_PILOT_INDICES = np.array((2, 8, 14, 20, 27, 33, 39, 45), dtype=np.int64)
_DATA_INDICES = np.array(
    [index for index in range(FAST_TEST_PROFILE.active_subcarriers) if index not in set(_PILOT_INDICES)],
    dtype=np.int64,
)
_HEADER_PREFIX = struct.Struct(">2sBBHHI")
_HEADER = struct.Struct(">2sBBHHII")
_HEADER_BITS = _HEADER.size * 8
_HEADER_SYMBOLS = math.ceil(_HEADER_BITS / len(_DATA_INDICES))
_MIN_SYNC_METRIC = 0.62
_MIN_PREAMBLE_CORRELATION = 0.72
_MIN_TRAINING_CORRELATION = 0.70
_MIN_PILOT_CORRELATION = 0.62
_MAX_COARSE_CFO_HZ = 0.48 * FAST_TEST_PROFILE.sample_rate_hz / _PREAMBLE_HALF_SAMPLES


class BurstDecodeError(ValueError):
    """Raised when a burst fails any synchronization or integrity gate."""


@dataclass(frozen=True)
class BurstMetrics:
    """Measurements retained only for a fully accepted burst."""

    timing_sample: int
    synchronization_metric: float
    preamble_correlation: float
    coarse_cfo_hz: float
    training_correlation: float
    minimum_pilot_correlation: float


@dataclass(frozen=True)
class DecodedBurst:
    payload: bytes
    metrics: BurstMetrics


def _require_fast_profile(profile: OfdmProfile) -> None:
    if profile != FAST_TEST_PROFILE:
        raise ValueError("CRB1 currently supports only FAST_TEST_PROFILE")


def _pn_bpsk(length: int, seed: int) -> np.ndarray:
    """Return a stable local xorshift sequence without global RNG state."""
    state = seed & 0xFFFFFFFF
    output = np.empty(length, dtype=np.complex128)
    for index in range(length):
        state ^= (state << 13) & 0xFFFFFFFF
        state ^= state >> 17
        state ^= (state << 5) & 0xFFFFFFFF
        state &= 0xFFFFFFFF
        output[index] = 1.0 if state & 1 else -1.0
    return output


def synchronization_preamble(profile: OfdmProfile = FAST_TEST_PROFILE) -> np.ndarray:
    """Return the known repeated-half synchronization preamble."""
    _require_fast_profile(profile)
    half = _pn_bpsk(_PREAMBLE_HALF_SAMPLES, 0xC0FFEE11)
    return np.concatenate((half, half))


def training_carriers(profile: OfdmProfile = FAST_TEST_PROFILE) -> np.ndarray:
    """Return the known BPSK training symbol on every active carrier."""
    _require_fast_profile(profile)
    return _pn_bpsk(profile.active_subcarriers, 0x13579BDF)


def _pilot_values(symbol_index: int) -> np.ndarray:
    return _pn_bpsk(len(_PILOT_INDICES), 0x2468ACE1 ^ (symbol_index * 0x9E3779B1))


def _bytes_to_bits(value: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(value, dtype=np.uint8))


def _make_data_symbols(bits: np.ndarray, first_symbol_index: int) -> np.ndarray:
    symbol_count = math.ceil(len(bits) / len(_DATA_INDICES))
    padded = np.zeros(symbol_count * len(_DATA_INDICES), dtype=np.uint8)
    padded[: len(bits)] = bits
    carriers = np.empty((symbol_count, FAST_TEST_PROFILE.active_subcarriers), dtype=np.complex128)
    for local_index in range(symbol_count):
        carriers[local_index, _PILOT_INDICES] = _pilot_values(first_symbol_index + local_index)
        start = local_index * len(_DATA_INDICES)
        carriers[local_index, _DATA_INDICES] = map_bits(
            padded[start : start + len(_DATA_INDICES)], "BPSK"
        )
    return carriers


def encode_fast_burst(payload: bytes, profile: OfdmProfile = FAST_TEST_PROFILE) -> np.ndarray:
    """Encode one CRC-protected BPSK payload into an explicit CRB1 burst."""
    _require_fast_profile(profile)
    if not isinstance(payload, bytes):
        raise ValueError("payload must be bytes")
    if not payload or len(payload) > _MAX_PAYLOAD_BYTES:
        raise ValueError(f"payload length must be from 1 through {_MAX_PAYLOAD_BYTES} bytes")

    payload_bits = _bytes_to_bits(payload)
    payload_symbols = math.ceil(len(payload_bits) / len(_DATA_INDICES))
    prefix = _HEADER_PREFIX.pack(
        _MAGIC,
        _VERSION,
        _BPSK,
        len(payload),
        payload_symbols,
        zlib.crc32(payload) & 0xFFFFFFFF,
    )
    header = prefix + struct.pack(">I", zlib.crc32(prefix) & 0xFFFFFFFF)
    header_carriers = _make_data_symbols(_bytes_to_bits(header), first_symbol_index=1)
    if len(header_carriers) != _HEADER_SYMBOLS:
        raise RuntimeError("internal header symbol-count mismatch")
    payload_carriers = _make_data_symbols(
        payload_bits, first_symbol_index=1 + _HEADER_SYMBOLS
    )
    known_training = training_carriers(profile).reshape(1, -1)
    return np.concatenate(
        (
            synchronization_preamble(profile),
            ofdm_modulate(known_training, profile),
            ofdm_modulate(header_carriers, profile),
            ofdm_modulate(payload_carriers, profile),
        )
    )


def _normalized_correlation(reference: np.ndarray, observed: np.ndarray) -> float:
    denominator = float(np.linalg.norm(reference) * np.linalg.norm(observed))
    if denominator <= 0.0:
        return 0.0
    return float(abs(np.vdot(reference, observed)) / denominator)


def _acquire_timing_and_cfo(
    samples: np.ndarray,
    profile: OfdmProfile,
    max_start_sample: int,
) -> tuple[int, float, float, float]:
    preamble = synchronization_preamble(profile)
    half = _PREAMBLE_HALF_SAMPLES
    last_start = min(max_start_sample, len(samples) - len(preamble))
    if last_start < 0:
        raise BurstDecodeError("capture is too short for synchronization")

    best: tuple[float, int, float, float, float] | None = None
    local_time = np.arange(len(preamble), dtype=np.float64)
    for start in range(last_start + 1):
        first = samples[start : start + half]
        second = samples[start + half : start + 2 * half]
        first_energy = float(np.vdot(first, first).real)
        second_energy = float(np.vdot(second, second).real)
        if first_energy <= 0.0 or second_energy <= 0.0:
            continue
        repeated = np.vdot(first, second)
        sync_metric = float(abs(repeated) / math.sqrt(first_energy * second_energy))
        cfo_hz = float(
            np.angle(repeated) * profile.sample_rate_hz / (2.0 * np.pi * half)
        )
        window = samples[start : start + len(preamble)]
        corrected = window * np.exp(
            -1j * 2.0 * np.pi * cfo_hz * local_time / profile.sample_rate_hz
        )
        preamble_correlation = _normalized_correlation(preamble, corrected)
        score = sync_metric * preamble_correlation
        candidate = (score, -start, cfo_hz, sync_metric, preamble_correlation)
        if best is None or candidate[:2] > best[:2]:
            best = candidate

    if best is None:
        raise BurstDecodeError("synchronization energy is absent")
    _, negative_start, cfo_hz, sync_metric, preamble_correlation = best
    start = -negative_start
    if sync_metric < _MIN_SYNC_METRIC:
        raise BurstDecodeError("repeated-half synchronization metric is below threshold")
    if preamble_correlation < _MIN_PREAMBLE_CORRELATION:
        raise BurstDecodeError("known preamble correlation is below threshold")
    if abs(cfo_hz) > _MAX_COARSE_CFO_HZ:
        raise BurstDecodeError("coarse CFO estimate is outside the accepted range")
    return start, cfo_hz, sync_metric, preamble_correlation


def _equalize_data_symbols(
    received: np.ndarray,
    channel_estimate: np.ndarray,
    first_symbol_index: int,
) -> tuple[np.ndarray, float]:
    recovered: list[np.ndarray] = []
    minimum_pilot_correlation = 1.0
    for local_index, carriers in enumerate(received):
        equalized = carriers / channel_estimate
        expected_pilots = _pilot_values(first_symbol_index + local_index)
        observed_pilots = equalized[_PILOT_INDICES]
        pilot_correlation = _normalized_correlation(expected_pilots, observed_pilots)
        minimum_pilot_correlation = min(minimum_pilot_correlation, pilot_correlation)
        if pilot_correlation < _MIN_PILOT_CORRELATION:
            raise BurstDecodeError("pilot correlation is below threshold")
        common_phase = float(np.angle(np.vdot(expected_pilots, observed_pilots)))
        equalized *= np.exp(-1j * common_phase)
        recovered.append(demap_symbols(equalized[_DATA_INDICES], "BPSK"))
    if not recovered:
        return np.empty(0, dtype=np.uint8), minimum_pilot_correlation
    return np.concatenate(recovered), minimum_pilot_correlation


def decode_fast_burst(
    samples: np.ndarray,
    profile: OfdmProfile = FAST_TEST_PROFILE,
    *,
    max_start_sample: int = _DEFAULT_MAX_START_SAMPLE,
) -> DecodedBurst:
    """Acquire and strictly decode one CRB1 burst; never return partial data."""
    _require_fast_profile(profile)
    values = np.asarray(samples, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise BurstDecodeError("capture must be a finite one-dimensional sequence")
    if not len(values) or len(values) > _MAX_CAPTURE_SAMPLES:
        raise BurstDecodeError("capture length is outside the accepted range")
    if (
        isinstance(max_start_sample, bool)
        or not isinstance(max_start_sample, int)
        or max_start_sample < 0
        or max_start_sample > _DEFAULT_MAX_START_SAMPLE
    ):
        raise ValueError(f"max_start_sample must be from 0 through {_DEFAULT_MAX_START_SAMPLE}")

    start, coarse_cfo_hz, sync_metric, preamble_correlation = _acquire_timing_and_cfo(
        values, profile, max_start_sample
    )
    sample_time = np.arange(len(values), dtype=np.float64)
    corrected = values * np.exp(
        -1j * 2.0 * np.pi * coarse_cfo_hz * sample_time / profile.sample_rate_hz
    )
    ofdm_start = start + FAST_BURST_PREAMBLE_SAMPLES
    initial_symbol_count = 1 + _HEADER_SYMBOLS
    try:
        initial = ofdm_demodulate(
            corrected,
            profile,
            symbol_count=initial_symbol_count,
            start_sample=ofdm_start,
        )
    except ValueError as exc:
        raise BurstDecodeError("capture is truncated before the PHY header") from exc

    known_training = training_carriers(profile)
    training_correlation = _normalized_correlation(known_training, initial[0])
    if training_correlation < _MIN_TRAINING_CORRELATION:
        raise BurstDecodeError("known training-symbol correlation is below threshold")
    channel_estimate = initial[0] / known_training
    if np.any(abs(channel_estimate) < 1e-6) or not np.all(np.isfinite(channel_estimate)):
        raise BurstDecodeError("channel estimate is singular")

    header_bits, header_pilot_correlation = _equalize_data_symbols(
        initial[1:], channel_estimate, first_symbol_index=1
    )
    if np.any(header_bits[_HEADER_BITS:] != 0):
        raise BurstDecodeError("PHY header padding is nonzero")
    header_bytes = np.packbits(header_bits[:_HEADER_BITS]).tobytes()
    magic, version, modulation, payload_bytes, payload_symbols, payload_crc, header_crc = (
        _HEADER.unpack(header_bytes)
    )
    if zlib.crc32(header_bytes[: _HEADER_PREFIX.size]) & 0xFFFFFFFF != header_crc:
        raise BurstDecodeError("PHY header CRC mismatch")
    if magic != _MAGIC or version != _VERSION or modulation != _BPSK:
        raise BurstDecodeError("PHY header contains an unsupported format")
    if not 1 <= payload_bytes <= _MAX_PAYLOAD_BYTES:
        raise BurstDecodeError("PHY header payload length is outside the accepted range")
    expected_payload_symbols = math.ceil(payload_bytes * 8 / len(_DATA_INDICES))
    if payload_symbols != expected_payload_symbols:
        raise BurstDecodeError("PHY header payload symbol count is inconsistent")

    total_symbol_count = 1 + _HEADER_SYMBOLS + payload_symbols
    try:
        all_carriers = ofdm_demodulate(
            corrected,
            profile,
            symbol_count=total_symbol_count,
            start_sample=ofdm_start,
        )
    except ValueError as exc:
        raise BurstDecodeError("capture is truncated before the complete payload") from exc
    payload_bits, payload_pilot_correlation = _equalize_data_symbols(
        all_carriers[1 + _HEADER_SYMBOLS :],
        channel_estimate,
        first_symbol_index=1 + _HEADER_SYMBOLS,
    )
    payload_bit_count = payload_bytes * 8
    if np.any(payload_bits[payload_bit_count:] != 0):
        raise BurstDecodeError("payload padding is nonzero")
    payload = np.packbits(payload_bits[:payload_bit_count]).tobytes()
    if zlib.crc32(payload) & 0xFFFFFFFF != payload_crc:
        raise BurstDecodeError("payload CRC mismatch")

    return DecodedBurst(
        payload=payload,
        metrics=BurstMetrics(
            timing_sample=start,
            synchronization_metric=sync_metric,
            preamble_correlation=preamble_correlation,
            coarse_cfo_hz=coarse_cfo_hz,
            training_correlation=training_correlation,
            minimum_pilot_correlation=min(
                header_pilot_correlation, payload_pilot_correlation
            ),
        ),
    )
