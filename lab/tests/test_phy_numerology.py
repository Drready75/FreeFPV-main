"""The DSP numerology table is a 256-point quarter sine plus FFT and CP rows."""

from pathlib import Path

from lab.v1lab.phy_numerology import Q15_MAX, QUARTER_SINE_LEN, column, quarter_sine_and_following

ROOT = Path(__file__).resolve().parents[2]


def _image(name: str) -> bytes:
    return (ROOT / name).read_bytes()


def test_vista_2048_column_has_the_normal_cp_lengths():
    image = _image("work/fw/dsp_X450.bin")
    sine, tail = quarter_sine_and_following(image, 0x274AC, 24)
    assert len(sine) == QUARTER_SINE_LEN
    assert sine[0] == 0
    assert sine[-1] == Q15_MAX
    assert tail[:6] == (128, 256, 512, 1024, 2048, 4096)
    # Six-wide rows.  Column 4 is the 2048-point size.
    assert column(tail, 6, 4, 2) == 144
    assert column(tail, 6, 4, 3) == 160


def test_g3_2048_column_has_the_same_cp_pair():
    image = _image("work/g3-sparrow2-plaintext-20261210T200248Z/dsp_BLLK.bin")
    sine, tail = quarter_sine_and_following(image, 0x169A4, 40)
    assert sine[0] == 0 and sine[-1] == Q15_MAX
    assert tail[:8] == (64, 128, 256, 512, 1024, 2048, 4096, 8192)
    # Eight-wide rows.  Column 5 is the 2048-point size.
    assert column(tail, 8, 5, 2) == 144
    assert column(tail, 8, 5, 4) == 160
