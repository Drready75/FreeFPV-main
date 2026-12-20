"""Oracle facts for the public CEVA-X1622 decoder."""

from tools.ceva_x_disasm import (
    LABEL_BOUNDARY,
    LABEL_BRR,
    LABEL_LENGTH,
    LABEL_ORACLE16,
    Insn,
    decode_segment,
    label_insns,
    self_check,
)


def test_recovered_branch_and_render_roundtrip():
    self_check()


def test_confidence_labels_follow_clean_return_spans():
    # 16-bit pad, clean ret, 32-bit brr with a zero low byte, clean ret.
    data = bytes.fromhex("0000 1f3c a09a 0000 1f3c")
    table16 = {
        0x0000: "SC.cmps{eq} r0,#0x0,prs0",
        0x3C1F: "SQ.ret",
        0x9AA0: "ignored-prefix",
    }
    table32 = {0x9AA00000: "SQ.brr{t} 0x0,?pra0"}
    insns = decode_segment(data, 0x11900000, table16, table32, {}, {})
    label_insns(data, 0x11900000, insns)
    by_addr = {insn.address: insn for insn in insns}
    assert LABEL_BOUNDARY in by_addr[0x11900000].labels
    assert by_addr[0x11900002].labels == (LABEL_LENGTH, LABEL_ORACLE16)
    assert by_addr[0x11900004].labels == (LABEL_LENGTH, LABEL_BRR)
    assert "XC_LENGTH_PROVED" in by_addr[0x11900008].labels
    assert all(isinstance(insn, Insn) for insn in insns)
