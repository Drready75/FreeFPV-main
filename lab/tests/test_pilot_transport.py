import numpy as np

from v1lab import lte
from v1lab.lte_transport import decode_transport, qam_llrs
from v1lab.pilot_transport import BINS, CALIBRATION, COMB, DATA_SYMBOLS, Symbol, _classify, recover_slots, screen_slots
from v1lab.vista_rx import qam_symbol


def test_fixed_pilot_calibrates_labels_on_an_independent_known_word():
    # RV0 vector from the independent turbo encoder, embedded in each symbol.
    coded = np.unpackbits(np.frombuffer(bytes.fromhex('844d8d6a0aacd2fc5bfe41b6b590'), 'u1'))[:108]
    rng = np.random.default_rng(135)
    pieces = []
    for i, cp in enumerate(lte.CP):
        spectrum = np.zeros(lte.N, dtype=np.complex128)
        if i == 3:
            n = np.arange(600)
            spectrum[1024+COMB] = np.exp(-1j * np.pi * 32 * (2*n+1) * (2*n+3) / 601)
        else:
            bits = rng.integers(0, 2, 7200, dtype='u1')
            bits[:108] = coded
            spectrum[1024+BINS] = qam_symbol(bits, 6)
        symbol = np.fft.ifft(np.fft.ifftshift(spectrum))
        pieces.extend((symbol[-cp:], symbol))
    x = np.concatenate(pieces)
    # One integer-bin offset and a 450 Hz residual; timing is fixed for this unit test.
    x *= (0.3 - 0.7j) * np.exp(2j*np.pi*(15000+450)*np.arange(len(x))/lte.FS)
    report, slots = recover_slots(x, 0)
    assert report['order_64'] == 6
    for s in slots[0]:
        result = decode_transport(qam_llrs(s.points[:18], 6, .01), 40, 6, 0, n_ir=None)
        assert result.payload == b'Vista'


def test_screen_keeps_files_and_incomplete_windows_separate():
    rows = [Symbol(i, 64, np.ones(1200), .005) for i in DATA_SYMBOLS]
    # Two fully populated slots separated by a lost slot are not a two-slot window.
    r = screen_slots({0: rows, 2*lte.SLOT: rows}, decode=False)
    assert r['eligible_1slot_39232'] == 2 and 'eligible_2slot_39232' not in r
    assert r['max_consecutive_64qam_rows'] == 6
    short = screen_slots({0: rows[:4]}, decode=False)
    assert not any(k.startswith('eligible') for k in short)


def test_leading_control_excludes_the_first_data_position_only():
    rows = [Symbol(i, 64, np.ones(1200), .005) for i in DATA_SYMBOLS]
    slots = {0: rows[1:], lte.SLOT: rows}
    r = screen_slots(slots, decode=False, complete_only=True, leading_control=True)
    assert r['eligible_2slot_39232'] == 1
    assert 'eligible_1slot_39232' not in r  # five 64-QAM rows carry at most 36,000 bits
    assert r['eligible_1slot_34776'] == 2
    assert 'eligible_2slot_39232' not in screen_slots(slots, decode=False, complete_only=True)


def test_gain_calibration_support_and_excluded_bins():
    rng = np.random.default_rng(37)
    qpsk = qam_symbol(rng.integers(0, 2, 2400), 2)
    error, order, held, gain = _classify(1.15 * qpsk, CALIBRATION, True)
    assert order == 4 and max(error, held) < 1e-10
    z = 1.21 * qam_symbol(rng.integers(0, 2, 7200), 6)
    error, order, held, gain = _classify(z, CALIBRATION, True)
    assert order == 64 and held < 1e-8
    z[~CALIBRATION] *= .5j
    err2, order2, held2, gain2 = _classify(z, CALIBRATION, True)
    assert (error, order, gain) == (err2, order2, gain2) and held2 > .01
