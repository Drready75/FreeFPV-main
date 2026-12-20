"""Deterministic baseband-only modulation and OFDM simulation helpers."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


_MODULATION_BITS = {
    "BPSK": 1,
    "QPSK": 2,
    "16QAM": 4,
    "64QAM": 6,
}


@dataclass(frozen=True)
class OfdmProfile:
    """A simulation numerology; it does not describe a discovered RF protocol."""

    name: str
    sample_rate_hz: float
    fft_size: int
    cyclic_prefix_samples: tuple[int, ...]
    active_subcarriers: int

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("profile name must not be empty")
        if not math.isfinite(self.sample_rate_hz) or self.sample_rate_hz <= 0:
            raise ValueError("sample rate must be finite and positive")
        if isinstance(self.fft_size, bool) or not isinstance(self.fft_size, int) or self.fft_size < 4:
            raise ValueError("FFT size must be an integer of at least 4")
        if self.fft_size & (self.fft_size - 1):
            raise ValueError("FFT size must be a power of two")
        prefixes = tuple(self.cyclic_prefix_samples)
        if not prefixes or any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value < self.fft_size
            for value in prefixes
        ):
            raise ValueError("cyclic prefixes must be integers from 0 through FFT size minus one")
        object.__setattr__(self, "cyclic_prefix_samples", prefixes)
        if (
            isinstance(self.active_subcarriers, bool)
            or not isinstance(self.active_subcarriers, int)
            or self.active_subcarriers <= 0
            or self.active_subcarriers >= self.fft_size
            or self.active_subcarriers % 2
        ):
            raise ValueError("active subcarriers must be a positive even count below FFT size")

    @property
    def average_symbol_samples(self) -> float:
        return self.fft_size + sum(self.cyclic_prefix_samples) / len(self.cyclic_prefix_samples)

    @property
    def symbols_per_second(self) -> float:
        return self.sample_rate_hz / self.average_symbol_samples

    @property
    def active_fft_bins(self) -> np.ndarray:
        """Return unshifted FFT-bin indices, symmetric around and excluding DC."""
        half = self.active_subcarriers // 2
        signed = np.concatenate((np.arange(-half, 0), np.arange(1, half + 1)))
        return signed % self.fft_size


# This profile is only a simulation hypothesis. It is not a compatibility claim.
HYPOTHESIS_30M72_2048 = OfdmProfile(
    name="simulation-hypothesis-30m72-2048",
    sample_rate_hz=30_720_000.0,
    fft_size=2048,
    cyclic_prefix_samples=(160, 144, 144, 144, 144, 144, 144),
    active_subcarriers=1200,
)

FAST_TEST_PROFILE = OfdmProfile(
    name="fast-test-64",
    sample_rate_hz=960_000.0,
    fft_size=64,
    cyclic_prefix_samples=(16,),
    active_subcarriers=48,
)


@dataclass(frozen=True)
class ThroughputEstimate:
    modulation: str
    bits_per_subcarrier: int
    data_subcarriers: int
    symbols_per_second: float
    gross_bits_per_second: float
    net_bits_per_second: float


def calculate_throughput(
    profile: OfdmProfile,
    modulation: str,
    *,
    pilot_subcarriers: int = 0,
    code_rate: float = 1.0,
    framing_efficiency: float = 1.0,
) -> ThroughputEstimate:
    """Calculate idealized PHY throughput from explicit simulation assumptions."""
    name = modulation.upper().replace("-", "")
    try:
        bits_per_subcarrier = _MODULATION_BITS[name]
    except KeyError as exc:
        raise ValueError(f"unsupported modulation: {modulation}") from exc
    if (
        isinstance(pilot_subcarriers, bool)
        or not isinstance(pilot_subcarriers, int)
        or not 0 <= pilot_subcarriers < profile.active_subcarriers
    ):
        raise ValueError("pilot subcarriers must be below the active-subcarrier count")
    for label, value in (("code rate", code_rate), ("framing efficiency", framing_efficiency)):
        if not math.isfinite(value) or not 0 < value <= 1:
            raise ValueError(f"{label} must be in the interval (0, 1]")
    data_subcarriers = profile.active_subcarriers - pilot_subcarriers
    gross = data_subcarriers * bits_per_subcarrier * profile.symbols_per_second
    return ThroughputEstimate(
        modulation=name,
        bits_per_subcarrier=bits_per_subcarrier,
        data_subcarriers=data_subcarriers,
        symbols_per_second=profile.symbols_per_second,
        gross_bits_per_second=gross,
        net_bits_per_second=gross * code_rate * framing_efficiency,
    )


def _normalized_modulation(modulation: str) -> tuple[str, int]:
    if not isinstance(modulation, str):
        raise ValueError("modulation must be a string")
    name = modulation.upper().replace("-", "")
    try:
        return name, _MODULATION_BITS[name]
    except KeyError as exc:
        raise ValueError(f"unsupported modulation: {modulation}") from exc


def _gray_to_binary(gray: int) -> int:
    binary = gray
    shift = gray >> 1
    while shift:
        binary ^= shift
        shift >>= 1
    return binary


def _binary_to_gray(binary: int) -> int:
    return binary ^ (binary >> 1)


def map_bits(bits: np.ndarray | list[int] | tuple[int, ...], modulation: str) -> np.ndarray:
    """Map bits in caller order to normalized Gray-coded constellation points."""
    _, bits_per_symbol = _normalized_modulation(modulation)
    values = np.asarray(bits)
    if values.ndim != 1 or values.size % bits_per_symbol:
        raise ValueError("bit count must be a one-dimensional whole number of symbols")
    if values.dtype.kind not in "biu" or np.any((values != 0) & (values != 1)):
        raise ValueError("bits must contain only integer zero and one values")
    groups = values.astype(np.uint8, copy=False).reshape(-1, bits_per_symbol)
    if bits_per_symbol == 1:
        return (2.0 * groups[:, 0] - 1.0).astype(np.complex128)

    axis_bits = bits_per_symbol // 2
    axis_size = 1 << axis_bits
    weights = 1 << np.arange(axis_bits - 1, -1, -1)
    i_gray = groups[:, :axis_bits] @ weights
    q_gray = groups[:, axis_bits:] @ weights
    i_binary = np.fromiter((_gray_to_binary(int(value)) for value in i_gray), dtype=np.int64)
    q_binary = np.fromiter((_gray_to_binary(int(value)) for value in q_gray), dtype=np.int64)
    i_level = 2 * i_binary - (axis_size - 1)
    q_level = 2 * q_binary - (axis_size - 1)
    normalization = math.sqrt(2.0 * (axis_size * axis_size - 1) / 3.0)
    return (i_level + 1j * q_level) / normalization


def demap_symbols(symbols: np.ndarray | list[complex], modulation: str) -> np.ndarray:
    """Hard-decision demap to the same Gray-coded bit order as :func:`map_bits`."""
    _, bits_per_symbol = _normalized_modulation(modulation)
    values = np.asarray(symbols, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise ValueError("symbols must be a finite one-dimensional sequence")
    if bits_per_symbol == 1:
        return (values.real >= 0).astype(np.uint8)

    axis_bits = bits_per_symbol // 2
    axis_size = 1 << axis_bits
    normalization = math.sqrt(2.0 * (axis_size * axis_size - 1) / 3.0)
    levels = np.arange(-(axis_size - 1), axis_size, 2)
    i_nearest = np.argmin(abs(values.real[:, None] * normalization - levels), axis=1)
    q_nearest = np.argmin(abs(values.imag[:, None] * normalization - levels), axis=1)
    output = np.empty((len(values), bits_per_symbol), dtype=np.uint8)
    for row, (i_binary, q_binary) in enumerate(zip(i_nearest, q_nearest, strict=True)):
        for offset, gray in (
            (0, _binary_to_gray(int(i_binary))),
            (axis_bits, _binary_to_gray(int(q_binary))),
        ):
            for bit_index in range(axis_bits):
                output[row, offset + bit_index] = (gray >> (axis_bits - 1 - bit_index)) & 1
    return output.reshape(-1)


def ofdm_modulate(active_symbols: np.ndarray, profile: OfdmProfile) -> np.ndarray:
    """Return simulated complex baseband samples as a NumPy array.

    The returned values are an offline mathematical representation. This
    function has no sample sink, device control, or transmission capability.
    """
    values = np.asarray(active_symbols, dtype=np.complex128)
    if values.ndim == 1:
        values = values.reshape(1, -1)
    if values.ndim != 2 or values.shape[1] != profile.active_subcarriers:
        raise ValueError("active symbol matrix width must match the OFDM profile")
    if not np.all(np.isfinite(values)):
        raise ValueError("active symbols must be finite")
    chunks: list[np.ndarray] = []
    bins = profile.active_fft_bins
    for symbol_index, carriers in enumerate(values):
        spectrum = np.zeros(profile.fft_size, dtype=np.complex128)
        spectrum[bins] = carriers
        useful = np.fft.ifft(spectrum) * math.sqrt(profile.fft_size)
        cp = profile.cyclic_prefix_samples[symbol_index % len(profile.cyclic_prefix_samples)]
        chunks.append(np.concatenate((useful[-cp:] if cp else useful[:0], useful)))
    return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.complex128)


def ofdm_demodulate(
    waveform: np.ndarray,
    profile: OfdmProfile,
    *,
    symbol_count: int,
    start_sample: int = 0,
) -> np.ndarray:
    """Remove known timing and cyclic prefixes, then return active carriers."""
    values = np.asarray(waveform, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise ValueError("waveform must be a finite one-dimensional sequence")
    for name, value in (("symbol_count", symbol_count), ("start_sample", start_sample)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a nonnegative integer")
    output = np.empty((symbol_count, profile.active_subcarriers), dtype=np.complex128)
    cursor = start_sample
    bins = profile.active_fft_bins
    for symbol_index in range(symbol_count):
        cp = profile.cyclic_prefix_samples[symbol_index % len(profile.cyclic_prefix_samples)]
        stop = cursor + cp + profile.fft_size
        if stop > len(values):
            raise ValueError("waveform is too short for the requested OFDM symbols")
        useful = values[cursor + cp : stop]
        spectrum = np.fft.fft(useful) / math.sqrt(profile.fft_size)
        output[symbol_index] = spectrum[bins]
        cursor = stop
    return output


def add_awgn(samples: np.ndarray, snr_db: float, *, seed: int) -> np.ndarray:
    """Add deterministic complex white Gaussian noise at measured signal SNR."""
    values = np.asarray(samples, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise ValueError("samples must be a finite one-dimensional sequence")
    if not math.isfinite(snr_db):
        raise ValueError("SNR must be finite")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    signal_power = float(np.mean(abs(values) ** 2)) if len(values) else 0.0
    if signal_power <= 0:
        raise ValueError("AWGN requires a nonzero signal")
    noise_power = signal_power / (10.0 ** (snr_db / 10.0))
    generator = np.random.default_rng(seed)
    noise = generator.normal(size=len(values)) + 1j * generator.normal(size=len(values))
    return values + noise * math.sqrt(noise_power / 2.0)


def apply_cfo(samples: np.ndarray, frequency_hz: float, sample_rate_hz: float) -> np.ndarray:
    """Apply a deterministic carrier-frequency offset to complex baseband samples."""
    values = np.asarray(samples, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise ValueError("samples must be a finite one-dimensional sequence")
    if not math.isfinite(frequency_hz):
        raise ValueError("frequency offset must be finite")
    if not math.isfinite(sample_rate_hz) or sample_rate_hz <= 0:
        raise ValueError("sample rate must be finite and positive")
    phase = 2.0 * np.pi * frequency_hz * np.arange(len(values)) / sample_rate_hz
    return values * np.exp(1j * phase)


def apply_timing_offset(samples: np.ndarray, offset_samples: int) -> np.ndarray:
    """Delay with zero prefix for positive offsets, or advance for negative offsets."""
    values = np.asarray(samples, dtype=np.complex128)
    if values.ndim != 1 or not np.all(np.isfinite(values)):
        raise ValueError("samples must be a finite one-dimensional sequence")
    if isinstance(offset_samples, bool) or not isinstance(offset_samples, int):
        raise ValueError("timing offset must be an integer")
    if offset_samples >= 0:
        return np.concatenate((np.zeros(offset_samples, dtype=np.complex128), values))
    return values[min(-offset_samples, len(values)) :].copy()
