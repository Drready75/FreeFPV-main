import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from v1lab.control_allocation import MODEL, decode_word
from v1lab.grant_transport import analyze
from v1lab.lte_transport import recover_streams
from v1lab.turbo_erasure import solve_block


def test_control_crc_and_code_equations_are_separate_checks():
    raw = ('011100101000000010011101000100010010111110001010011101011000'
           '000001000100110101101101001100011000010011001000101')
    word = np.fromiter(map(int, raw), dtype='u1')
    info, syndrome, crc = decode_word(word)
    assert ''.join(map(str, info)) == '1010110101101110100000000000001111100'
    assert (syndrome, crc) == (0, 0)
    word[-1] ^= 1
    assert decode_word(word)[1:] == (1, 0)


def test_frozen_model_and_independent_small_turbo_fixture():
    assert json.loads(Path('research/vista_control_v1.json').read_text())['model'] == MODEL
    # Independent turbofec RV0 fixture used by the pilot receiver test.
    h = np.unpackbits(np.frombuffer(bytes.fromhex('844d8d6a0aacd2fc5bfe41b6b590'), 'u1'))[:108]
    streams = recover_streams(1. - 2*h, 64, 0, 0, 288)
    bits = solve_block(streams, 0)
    assert np.packbits(bits[:40]).tobytes() == b'Vista'
    assert solve_block(np.zeros_like(streams), 0) is None


def test_two_disjoint_captures_recover_distinct_nonzero_packets():
    paths = [Path('work/g3-vista-live16-accepted-20261211T000132Z/rx1.iq'),
             Path('work/g3-vista-final01-accepted-20261211T000249Z/rx0.iq')]
    if not all(p.exists() for p in paths):
        pytest.skip('requires the two local G3 IQ files')
    expected = ['1fa6f1d1d1aa826a8cba483c51048e8c3a96d896535cfd686a5d7bee5a1ccd8e',
                'caf3dd0f3aa7df890628918e6944cd7d8b1b898701123c62db09a4c04e51f013']
    for path, digest in zip(paths, expected):
        report = analyze(path, 'ci16', 0x30000A18, {0: (2, 728)})
        accepted = [r for r in report['records'] if 'payload_hex' in r]
        assert len(accepted) == 1 and accepted[0]['crc24a']
        assert hashlib.sha256(bytes.fromhex(accepted[0]['payload_hex'])).hexdigest() == digest
