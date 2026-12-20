import numpy as np
import pytest

from v1lab.custom_rf.phy import (
    FAST_TEST_PROFILE,
    HYPOTHESIS_30M72_2048,
    OfdmProfile,
    add_awgn,
    apply_cfo,
    apply_timing_offset,
    calculate_throughput,
    demap_symbols,
    map_bits,
    ofdm_demodulate,
    ofdm_modulate,
)


@pytest.mark.parametrize(
    ("modulation", "bits_per_symbol"),
    (("BPSK", 1), ("QPSK", 2), ("16-QAM", 4), ("64-QAM", 6)),
)
def test_deterministic_constellation_map_demap_round_trip(modulation, bits_per_symbol):
    bits = np.array(
        [(index * 5 + index // 3) & 1 for index in range(bits_per_symbol * 32)],
        dtype=np.uint8,
    )
    first = map_bits(bits, modulation)
    second = map_bits(bits, modulation)
    np.testing.assert_array_equal(first, second)
    np.testing.assert_array_equal(demap_symbols(first, modulation), bits)
    assert np.all(np.isfinite(first))


def test_gray_constellation_reference_points_are_stable():
    bpsk = map_bits([0, 1], "BPSK")
    np.testing.assert_allclose(bpsk, [-1, 1])
    qpsk = map_bits([0, 0, 0, 1, 1, 1, 1, 0], "QPSK")
    root_two = np.sqrt(2.0)
    np.testing.assert_allclose(
        qpsk,
        [(-1 - 1j) / root_two, (-1 + 1j) / root_two, (1 + 1j) / root_two, (1 - 1j) / root_two],
    )


def test_clean_ofdm_loop_round_trip_uses_fast_profile():
    rng = np.random.default_rng(41)
    bit_count = 5 * FAST_TEST_PROFILE.active_subcarriers * 4
    bits = rng.integers(0, 2, size=bit_count, dtype=np.uint8)
    carriers = map_bits(bits, "16QAM").reshape(5, FAST_TEST_PROFILE.active_subcarriers)
    waveform = ofdm_modulate(carriers, FAST_TEST_PROFILE)
    recovered = ofdm_demodulate(
        waveform, FAST_TEST_PROFILE, symbol_count=carriers.shape[0]
    )
    np.testing.assert_allclose(recovered, carriers, atol=1e-12, rtol=1e-12)
    np.testing.assert_array_equal(demap_symbols(recovered.reshape(-1), "16QAM"), bits)


def test_throughput_calculator_uses_cp_pilots_coding_and_framing():
    estimate = calculate_throughput(
        FAST_TEST_PROFILE,
        "64-QAM",
        pilot_subcarriers=8,
        code_rate=0.75,
        framing_efficiency=0.8,
    )
    assert estimate.symbols_per_second == 12_000
    assert estimate.data_subcarriers == 40
    assert estimate.gross_bits_per_second == 2_880_000
    assert estimate.net_bits_per_second == pytest.approx(1_728_000)
    assert HYPOTHESIS_30M72_2048.fft_size == 2048
    assert HYPOTHESIS_30M72_2048.sample_rate_hz == 30_720_000
    assert "hypothesis" in HYPOTHESIS_30M72_2048.name


def test_awgn_is_seeded_and_has_expected_measured_snr():
    samples = np.exp(1j * np.linspace(0, 8 * np.pi, 200_000, endpoint=False))
    first = add_awgn(samples, 15.0, seed=1234)
    second = add_awgn(samples, 15.0, seed=1234)
    np.testing.assert_array_equal(first, second)
    measured_snr = 10 * np.log10(np.mean(abs(samples) ** 2) / np.mean(abs(first - samples) ** 2))
    assert measured_snr == pytest.approx(15.0, abs=0.05)


def test_cfo_and_timing_helpers_are_deterministic_and_reversible():
    samples = np.array([1 + 0.25j, -0.5 + 2j, 3 - 4j], dtype=np.complex128)
    shifted = apply_cfo(samples, 12_345.0, 960_000.0)
    restored = apply_cfo(shifted, -12_345.0, 960_000.0)
    np.testing.assert_allclose(restored, samples, atol=1e-15)

    delayed = apply_timing_offset(samples, 7)
    assert len(delayed) == len(samples) + 7
    np.testing.assert_array_equal(delayed[:7], np.zeros(7))
    np.testing.assert_array_equal(delayed[7:], samples)
    np.testing.assert_array_equal(apply_timing_offset(delayed, -7), samples)


def test_ofdm_demodulator_accepts_known_positive_timing_offset():
    bits = np.arange(FAST_TEST_PROFILE.active_subcarriers * 2, dtype=np.uint8) & 1
    carriers = map_bits(bits, "QPSK").reshape(1, -1)
    waveform = ofdm_modulate(carriers, FAST_TEST_PROFILE)
    delayed = apply_timing_offset(waveform, 9)
    recovered = ofdm_demodulate(delayed, FAST_TEST_PROFILE, symbol_count=1, start_sample=9)
    np.testing.assert_allclose(recovered, carriers, atol=1e-12)


def test_profile_and_phy_inputs_fail_closed_on_invalid_shapes():
    with pytest.raises(ValueError, match="power of two"):
        OfdmProfile("bad", 1.0, 63, (4,), 10)
    with pytest.raises(ValueError, match="whole number"):
        map_bits([0, 1, 0], "QPSK")
    with pytest.raises(ValueError, match="zero and one"):
        map_bits([0, 2], "QPSK")
    with pytest.raises(ValueError, match="too short"):
        ofdm_demodulate(np.zeros(10), FAST_TEST_PROFILE, symbol_count=1)
    with pytest.raises(ValueError, match="nonzero signal"):
        add_awgn(np.zeros(4), 10.0, seed=1)
