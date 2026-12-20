"""Conservative tests for the public X1622 masked lookup helper."""
from __future__ import annotations

import lzma

from tools.ceva_public_lookup import (
    Candidate,
    candidate_keys,
    classify_candidates,
    packet_control_kind,
    partial_direct_branch,
    public_zero_tail_operations,
    selected_32_hints,
)
from tools.ceva_record_container import LogicalSegment


def segment(data: bytes) -> LogicalSegment:
    return LogicalSegment(1, 0x11400000, data, ())


def test_selected_32_corpus_streams_only_requested_keys(tmp_path):
    corpus = tmp_path / "tiny.txt.xz"
    with lzma.open(corpus, "wt") as stream:
        stream.write("0x9B000100 SQ.br{nt} 0x4,?pra0\n")
        stream.write("0x9B000200 SQ.br{nt} 0x8,?pra0\n")
        stream.write("0x80600100 LS0.ld{b} [#0x10],a0h,?prs0\n")
    got = selected_32_hints(corpus, {0x9B000100, 0x80600100})
    assert got == {
        0x9B000100: "SQ.br{nt} 0x4,?pra0",
        0x80600100: "LS0.ld{b} [#0x10],a0h,?prs0",
    }


def test_real_halfword_order_and_low8_uncertainty_are_preserved():
    # Little-endian firmware bytes represent first halfword 0x9b00 followed by
    # second halfword 0x01ab, i.e. public-corpus convention 0x9b0001ab.
    data = bytes.fromhex("a03c 009b ab01")
    seg = segment(data)
    assert candidate_keys((seg,)) == {0x9B000100}
    table16 = {0x3CA0: "SQ.nop", 0x01AB: "SC.cmps{eq} r3,#0x0,prs0"}
    table32 = {0x9B000100: "SQ.br{nt} 0x4,?pra0"}
    candidates = list(classify_candidates((seg,), table16, table32))
    branch = candidates[1]
    assert branch.address == 0x11400002
    assert branch.word0 == 0x9B00
    assert branch.word1 == 0x01AB
    assert branch.low8 == 0xAB
    assert branch.kind == "x1622-32-zero-low8-hint"
    assert partial_direct_branch(branch) == {
        "family": "SQ.br{nt}",
        "zero_low8_operand": 4,
        "actual_encoding_low8": 0xAB,
        "complete_displacement_known": False,
        "candidate_boundary_unproven": True,
        "predicate_complete": False,
    }


def test_combined_32bit_candidate_uses_same_family_and_preserves_dispatch_bit():
    # 0xdb00 is 0x9b00 with X1622's combine-with-next bit set.
    seg = segment(bytes.fromhex("00db ab01"))
    assert candidate_keys((seg,)) == {0x9B000100}
    candidate = next(
        iter(
            classify_candidates(
                (seg,),
                {0x01AB: "SC.cmps{eq} r3,#0x0,prs0"},
                {0x9B000100: "SQ.br{nt} 0x4,?pra0"},
            )
        )
    )
    assert candidate.family == "SQ.br{nt}"
    assert candidate.vliw_next
    assert candidate.low8 == 0xAB


def test_packet_controls_report_only_public_zero_tail_observations():
    assert packet_control_kind(0x3D00) == "x1622-3dxx-packet-control"
    assert packet_control_kind(0xF400) == "x1622-f4xx-fbxx-packet-control"
    assert packet_control_kind(0xFBFF) == "x1622-f4xx-fbxx-packet-control"
    assert packet_control_kind(0x3CA0) is None
    # This formula describes TRACE32 output after a zero-filled control word.
    # It is intentionally not treated as a packet length.
    assert public_zero_tail_operations(0x3D00) == 1
    assert public_zero_tail_operations(0x3D07) == 8
    assert public_zero_tail_operations(0x3D08) == 2
    assert public_zero_tail_operations(0x3D27) == 12
    assert public_zero_tail_operations(0x3D3F) == 12
    assert public_zero_tail_operations(0x3D40) == 1
    assert public_zero_tail_operations(0xF400) == 1
    assert public_zero_tail_operations(0xFBFF) == 1
    assert public_zero_tail_operations(0x3CA0) is None


def test_wide_control_does_not_consume_or_claim_its_next_halfword():
    control, next_word = list(
        classify_candidates(
            (segment(bytes.fromhex("00f4 a03c")),),
            {0x3CA0: "SQ.nop"},
            {},
        )
    )
    assert control.raw_hex == "f400"
    assert control.kind == "x1622-f4xx-fbxx-packet-control"
    assert next_word.address == control.address + 2
    assert next_word.kind == "x1622-16-exact-label"


def test_known_full_relative_branch_keeps_masked_displacement():
    candidate = Candidate(
        1,
        0x000200A0,
        0x9ABF,
        0xF81F,
        "SQ.brr{t} 0xFFFFFFE0,?pra0",
        "x1622-32-zero-low8-hint",
        0x1F,
    )
    assert partial_direct_branch(candidate) == {
        "family": "SQ.brr{t}",
        "displacement": -0x20,
        "candidate_relative_target": 0x00020080,
        "relative": True,
        "actual_encoding_low8": 0x1F,
        "complete_displacement_known": True,
        "candidate_boundary_unproven": True,
        "predicate_complete": False,
    }


def test_nonbranch_hint_has_no_partial_target():
    candidate = Candidate(
        1,
        0x11400000,
        0x8060,
        0x01AB,
        "LS0.ld{b} [#0x10],a0h,?prs0",
        "x1622-32-zero-low8-hint",
        0xAB,
    )
    assert partial_direct_branch(candidate) is None
