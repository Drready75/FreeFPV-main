import numpy as np
import pytest

from v1lab.lte_transport import decode_transport, qam_llrs, recover_streams, segmentation
from v1lab.vista_rx import qam_symbol


# Independent forward path: ttsou/turbofec at 6de1f4604933d6c21a0ff0c75401cffa7debf3cd,
# lte_turbo_encode + lte_rate_match_fw. Input b'Vista' + CRC24A, K=64, E=108.
TURBOFEC_VECTORS = (
    '844d8d6a0aacd2fc5bfe41b6b590', '97e2dff20db5acbbb95fa5ad8800',
    '65ddcafd2d6c4035b4b063e24610', '00d6d2c18f891844d8d6a0aacd20',
)


@pytest.mark.parametrize('rv', range(4))
def test_decode_independent_punctured_vectors_with_wrong_soft_decisions(rv):
    bits = np.unpackbits(np.frombuffer(bytes.fromhex(TURBOFEC_VECTORS[rv]), 'u1'))[:108]
    soft = 8 * (1 - 2 * bits.astype(float))
    soft[[3, 30, 43]] *= -0.4
    result = decode_transport(soft, 40, 6, rv, n_ir=None)
    assert result.transport_crc and result.payload == b'Vista' and result.block_crc == ()


def test_repetition_and_filler_from_independent_encoder():
    # A=8, F=8, K=40; turbofec skips leading systematic and parity-1 fillers.
    raw = bytes.fromhex('43d26350ebc4c561aa27540faf70143d26350ebc4c5610')
    bits = np.unpackbits(np.frombuffer(raw, 'u1'))[:180]
    result = decode_transport(7 * (1-2*bits.astype(float)), 8, 6, 1, n_ir=None)
    assert result.payload == b'\xa6' and result.transport_crc


@pytest.mark.parametrize('qm', (2, 4, 6))
def test_llr_axis_order_and_sign(qm):
    bits = ((np.arange(1 << qm)[:, None] >> np.arange(qm)) & 1).astype(np.uint8)
    llr = qam_llrs(qam_symbol(bits, qm), qm, 0.04)
    np.testing.assert_array_equal(llr < 0, bits.ravel())
    np.testing.assert_allclose(2 * llr, qam_llrs(qam_symbol(bits, qm), qm, 0.02))


def test_segmentation_and_soft_buffer_limits():
    assert segmentation(34776) == ([5824] * 6, 0)
    assert segmentation(39232) == ([5632] * 7, 0)
    assert segmentation(6128) == ([3072, 3136], 8)
    # Truncate to the systematic region; the parity streams cannot receive LLRs.
    streams = recover_streams(np.ones(800), 40, 2, 0, 64)
    assert streams[1:].sum() == 0 and streams[0].sum() == 800


def test_noise_and_erasures_do_not_publish_bytes():
    noise = np.random.default_rng(122).normal(size=180)
    assert decode_transport(noise, 40, 6, 1, n_ir=None).payload is None
    sparse = np.zeros(180)
    sparse[0] = 1
    tied = decode_transport(sparse, 40, 6, 0, n_ir=None)
    assert tied.transport_crc and not tied.sufficient_evidence and tied.payload is None
    for v in (np.zeros(180), np.full(180, np.nan), np.zeros((10, 18))):
        with pytest.raises(ValueError):
            decode_transport(v, 40, 6, 1, n_ir=None)
