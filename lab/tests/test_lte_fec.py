"""Deterministic tests for the statically confirmed LTE QPP primitive."""
from __future__ import annotations

from pathlib import Path
import struct

import numpy as np
import pytest

from v1lab import lte_fec


PI_40 = np.array(
    [
        0, 13, 6, 19, 12, 25, 18, 31, 24, 37,
        30, 3, 36, 9, 2, 15, 8, 21, 14, 27,
        20, 33, 26, 39, 32, 5, 38, 11, 4, 17,
        10, 23, 16, 29, 22, 35, 28, 1, 34, 7,
    ],
    dtype=np.int64,
)


def test_k40_matches_known_lte_qpp_vector():
    row = lte_fec.qpp_parameters(40)
    assert row == lte_fec.QppParameters(k=40, f1=3, f2=10)
    np.testing.assert_array_equal(lte_fec.qpp_indices(40), PI_40)


def test_soft_values_round_trip_for_every_supported_block_size():
    assert len(lte_fec.QPP_PARAMETERS) == 188
    for row in lte_fec.QPP_PARAMETERS:
        # Non-symmetric deterministic values expose direction or index errors.
        llrs = (((np.arange(row.k, dtype=np.int64) * 17 + 5) % 61) - 30).astype(np.float32)
        interleaved = lte_fec.qpp_interleave(llrs)
        np.testing.assert_array_equal(interleaved, llrs[lte_fec.qpp_indices(row.k)])
        np.testing.assert_array_equal(lte_fec.qpp_deinterleave(interleaved), llrs)
        assert interleaved.dtype == llrs.dtype


def test_every_qpp_row_is_a_complete_permutation():
    for row in lte_fec.QPP_PARAMETERS:
        np.testing.assert_array_equal(np.sort(lte_fec.qpp_indices(row.k)), np.arange(row.k))


def test_embedded_parameters_match_x451_evidence_bytes():
    repository = Path(__file__).resolve().parents[2]
    firmware = (repository / "work/fw/cp_X451.bin").read_bytes()
    count = len(lte_fec.QPP_PARAMETERS)
    k = struct.unpack_from(f"<{count}H", firmware, 0x1E710)
    f1 = struct.unpack_from(f"<{count}H", firmware, 0x1E888)
    f2 = struct.unpack_from(f"<{count}H", firmware, 0x1EA00)
    assert tuple((row.k, row.f1, row.f2) for row in lte_fec.QPP_PARAMETERS) == tuple(
        zip(k, f1, f2, strict=True)
    )


def test_inputs_fail_closed_when_shape_or_block_size_is_unsupported():
    with pytest.raises(ValueError, match="unsupported LTE turbo code-block length"):
        lte_fec.qpp_indices(41)
    with pytest.raises(ValueError, match="one-dimensional"):
        lte_fec.qpp_interleave(np.zeros((5, 8), dtype=np.float32))
