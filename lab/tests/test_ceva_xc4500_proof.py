"""The XC4500 scalar proof must keep holding on the local cp/dsp images."""

from tools.ceva_xc4500_proof import prove


def test_xc4500_length_matches_clean_returns():
    report = prove()
    assert report["cp_X450_span_misses"] == 0
    assert report["cp_X451_span_misses"] == 0
    assert report["dsp_X450_span_misses"] == 0
    assert report["cp_X164_span_misses"] == 0
    assert report["cp_X450_delay_5c10"] * 100 >= report["cp_X450_clean_ret"] * 65
    assert report["cp_X164_delay_5c10"] == 0
    assert report["cp_X450_coverage"] >= 0.97
    assert report["cp_X451_coverage"] >= 0.97
