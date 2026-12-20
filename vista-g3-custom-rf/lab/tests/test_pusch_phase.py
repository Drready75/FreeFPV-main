"""Small deterministic tests for PUSCH slot-phase helpers."""
from __future__ import annotations

from v1lab import lte, pusch_phase


def test_candidate_offsets_follow_symbol_starts_modulo_slot():
    base = 2078
    got = pusch_phase.candidate_offsets(base)
    expected = [int((base + start) % lte.SLOT) for start in lte.SYM_START]
    assert got == expected
    assert got[5] == 13054
