import math

import numpy as np
import pytest

import v1lab.custom_rf.burst as burst_format
from v1lab.custom_rf.burst import (
    FAST_BURST_PREAMBLE_SAMPLES,
    BurstDecodeError,
    decode_fast_burst,
    encode_fast_burst,
    synchronization_preamble,
    training_carriers,
)
from v1lab.custom_rf.phy import (
    FAST_TEST_PROFILE,
    HYPOTHESIS_30M72_2048,
    add_awgn,
    apply_cfo,
    apply_timing_offset,
)


_BEACON = bytes([0xA5]) * 32


def _impaired_beacon(*, snr_db, cfo_hz, timing_samples, seed):
    waveform = encode_fast_burst(_BEACON)
    waveform = apply_cfo(waveform, cfo_hz, FAST_TEST_PROFILE.sample_rate_hz)
    waveform = apply_timing_offset(waveform, timing_samples)
    return add_awgn(waveform, snr_db, seed=seed)


def _flip_header_bit_in_waveform(waveform, header_bit_index):
    changed = waveform.copy()
    bits_per_symbol = len(burst_format._DATA_INDICES)
    header_symbol_index, data_index = divmod(header_bit_index, bits_per_symbol)
    active_index = burst_format._DATA_INDICES[data_index]
    cp = FAST_TEST_PROFILE.cyclic_prefix_samples[0]
    symbol_samples = cp + FAST_TEST_PROFILE.fft_size
    start = FAST_BURST_PREAMBLE_SAMPLES + (1 + header_symbol_index) * symbol_samples
    useful = changed[start + cp : start + symbol_samples]
    spectrum = np.fft.fft(useful) / math.sqrt(FAST_TEST_PROFILE.fft_size)
    spectrum[FAST_TEST_PROFILE.active_fft_bins[active_index]] *= -1
    rebuilt = np.fft.ifft(spectrum) * math.sqrt(FAST_TEST_PROFILE.fft_size)
    changed[start : start + cp] = rebuilt[-cp:]
    changed[start + cp : start + symbol_samples] = rebuilt
    return changed


def test_fast_burst_has_explicit_repeated_preamble_and_known_training_symbol():
    preamble = synchronization_preamble()
    assert len(preamble) == FAST_BURST_PREAMBLE_SAMPLES
    np.testing.assert_array_equal(
        preamble[: len(preamble) // 2], preamble[len(preamble) // 2 :]
    )

    waveform = encode_fast_burst(_BEACON)
    np.testing.assert_array_equal(waveform[: len(preamble)], preamble)
    training = burst_format.ofdm_demodulate(
        waveform,
        FAST_TEST_PROFILE,
        symbol_count=1,
        start_sample=len(preamble),
    )[0]
    np.testing.assert_allclose(training, training_carriers(), atol=1e-12)


def test_clean_fast_burst_round_trip_reports_zero_timing_and_cfo():
    decoded = decode_fast_burst(encode_fast_burst(_BEACON))
    assert decoded.payload == _BEACON
    assert decoded.metrics.timing_sample == 0
    assert decoded.metrics.coarse_cfo_hz == pytest.approx(0.0, abs=1e-9)
    assert decoded.metrics.synchronization_metric == pytest.approx(1.0, abs=1e-12)
    assert decoded.metrics.training_correlation == pytest.approx(1.0, abs=1e-12)


def test_known_training_estimate_equalizes_a_static_multipath_channel():
    taps = np.array([0.9 + 0.2j, 0.0, 0.0, 0.2 - 0.1j], dtype=np.complex128)
    received = np.convolve(encode_fast_burst(_BEACON), taps)
    decoded = decode_fast_burst(received)

    assert decoded.payload == _BEACON
    assert decoded.metrics.timing_sample == 0
    assert decoded.metrics.training_correlation > 0.95
    assert decoded.metrics.minimum_pilot_correlation > 0.99


@pytest.mark.parametrize(
    ("snr_db", "cfo_hz", "timing_samples", "seed"),
    (
        (18.0, 3200.0, 23, 11),
        (14.0, -2800.0, 37, 12),
        (10.0, 4500.0, 9, 13),
    ),
)
def test_awgn_cfo_timing_beacon_has_zero_ber_and_exact_acquisition(
    snr_db, cfo_hz, timing_samples, seed
):
    decoded = decode_fast_burst(
        _impaired_beacon(
            snr_db=snr_db,
            cfo_hz=cfo_hz,
            timing_samples=timing_samples,
            seed=seed,
        )
    )
    expected_bits = np.unpackbits(np.frombuffer(_BEACON, dtype=np.uint8))
    actual_bits = np.unpackbits(np.frombuffer(decoded.payload, dtype=np.uint8))
    bit_errors = int(np.count_nonzero(expected_bits != actual_bits))

    assert decoded.metrics.timing_sample == timing_samples
    assert decoded.metrics.coarse_cfo_hz == pytest.approx(cfo_hz, abs=100.0)
    assert bit_errors == 0


def test_deterministic_32_packet_sweep_measures_zero_per_ber_and_cfo_rmse():
    expected_bits = np.unpackbits(np.frombuffer(_BEACON, dtype=np.uint8))
    packet_errors = 0
    bit_errors = 0
    cfo_errors = []
    timing_errors = []

    for trial in range(32):
        cfo_hz = -4500.0 + (trial % 10) * 1000.0
        timing_samples = (trial * 7) % 41
        try:
            decoded = decode_fast_burst(
                _impaired_beacon(
                    snr_db=10.0,
                    cfo_hz=cfo_hz,
                    timing_samples=timing_samples,
                    seed=1000 + trial,
                )
            )
        except BurstDecodeError:
            packet_errors += 1
            continue
        actual_bits = np.unpackbits(np.frombuffer(decoded.payload, dtype=np.uint8))
        bit_errors += int(np.count_nonzero(expected_bits != actual_bits))
        cfo_errors.append(decoded.metrics.coarse_cfo_hz - cfo_hz)
        timing_errors.append(decoded.metrics.timing_sample - timing_samples)

    packet_error_rate = packet_errors / 32
    bit_error_rate = bit_errors / (32 * len(expected_bits))
    cfo_rmse_hz = math.sqrt(sum(error**2 for error in cfo_errors) / len(cfo_errors))

    assert packet_error_rate == 0.0
    assert bit_error_rate == 0.0
    assert max(map(abs, timing_errors)) == 0
    assert cfo_rmse_hz < 100.0


def test_decoder_strictly_rejects_bad_header_crc_truncation_and_noise():
    waveform = encode_fast_burst(_BEACON)
    corrupted_header = _flip_header_bit_in_waveform(waveform, header_bit_index=100)
    with pytest.raises(BurstDecodeError, match="header CRC"):
        decode_fast_burst(corrupted_header)
    with pytest.raises(BurstDecodeError, match="truncated"):
        decode_fast_burst(waveform[:-100])
    noise = np.random.default_rng(7).normal(size=len(waveform)).astype(np.complex128)
    with pytest.raises(BurstDecodeError, match="synchronization|preamble"):
        decode_fast_burst(noise)


def test_burst_codec_rejects_unsupported_profile_and_unbounded_capture():
    with pytest.raises(ValueError, match="FAST_TEST_PROFILE"):
        encode_fast_burst(_BEACON, HYPOTHESIS_30M72_2048)
    with pytest.raises(BurstDecodeError, match="capture length"):
        decode_fast_burst(np.ones(65_537, dtype=np.complex128))
    with pytest.raises(ValueError, match="max_start_sample"):
        decode_fast_burst(encode_fast_burst(_BEACON), max_start_sample=4097)
