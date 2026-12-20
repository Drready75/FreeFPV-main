"""Deterministic offline checks for G3 IQ host-runner evidence handling."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_g3_iq_matrix as runner


def test_zero_status_full_duplicate_identifies_dump_timeout_and_buffer_reuse() -> None:
    previous_sha = "ab" * 32
    reasons, classification = runner.classify_capture_result(
        parsed=True,
        status=0,
        reported=runner.CAPTURE_BYTES,
        file_size=runner.CAPTURE_BYTES,
        sha=previous_sha,
        seen_hashes={previous_sha},
    )
    assert classification == "dump-start-timeout-with-stale-buffer"
    assert reasons == [
        "IQ_CAPTURE status was zero",
        "duplicate IQ SHA-256",
    ]


def test_nonzero_unique_complete_capture_is_fresh() -> None:
    reasons, classification = runner.classify_capture_result(
        parsed=True,
        status=0x7327C119,
        reported=runner.CAPTURE_BYTES,
        file_size=runner.CAPTURE_BYTES,
        sha="cd" * 32,
        seen_hashes={"ab" * 32},
    )
    assert reasons == []
    assert classification == "fresh"


def test_rejected_attempt_artifacts_never_collide() -> None:
    filename = "006_lower_r01_nfa14_bw5_cfg00103100_ant04_len140000.iq"
    first = runner.attempt_artifact_filename(filename, 1, accepted=False)
    second = runner.attempt_artifact_filename(filename, 2, accepted=False)
    assert first.endswith(".attempt-1.iq")
    assert second.endswith(".attempt-2.iq")
    assert first != second
    assert runner.attempt_artifact_filename(filename, 2, accepted=True) == filename


def test_tune_validation_requires_requested_and_current_nf() -> None:
    good = "TUNE nf=0x00000a18 status=0x00000000 cur_nf=0x00000a18 lock_ms=98"
    wrong_current = "TUNE nf=0x00000a18 status=0x00000000 cur_nf=0x00000a14 lock_ms=98"
    wrong_request = "TUNE nf=0x00000a14 status=0x00000000 cur_nf=0x00000a14 lock_ms=98"
    failed = "TUNE nf=0x00000a18 status=0xe0000003 cur_nf=0x00000a18 lock_ms=800"
    assert runner.tune_succeeded(good, 0x0A18)
    assert not runner.tune_succeeded(wrong_current, 0x0A18)
    assert not runner.tune_succeeded(wrong_request, 0x0A18)
    assert not runner.tune_succeeded(failed, 0x0A18)


def test_legacy_manifest_timeout_duplicate_is_reconstructed() -> None:
    stale_sha = "ec" * 32
    record = {
        "iq_status": (
            "IQ_CAPTURE st=0x00000000 cfg=0x00103100 "
            f"len={runner.CAPTURE_BYTES} -> stale.iq"
        ),
        "file_size": runner.CAPTURE_BYTES,
        "sha256": stale_sha,
        "rejection_reason": "IQ_CAPTURE status was zero; duplicate IQ SHA-256",
    }
    assert (
        runner.classify_manifest_capture(record)
        == "dump-start-timeout-with-stale-buffer"
    )


def test_same_mask_dump_timeout_allows_one_away_back_recovery() -> None:
    assert (
        runner.select_recovery_method(
            classification="dump-start-timeout-with-stale-buffer",
            previous_accepted_mask=0x04,
            requested_mask=0x04,
        )
        == "away-back-tune"
    )


def test_mask_transition_dump_timeout_blocks_away_back_recovery() -> None:
    assert (
        runner.select_recovery_method(
            classification="dump-start-timeout-with-stale-buffer",
            previous_accepted_mask=0x0C,
            requested_mask=0x04,
        )
        is None
    )


def test_nonzero_stale_buffer_never_uses_tune_recovery() -> None:
    assert (
        runner.select_recovery_method(
            classification="stale-buffer",
            previous_accepted_mask=0x04,
            requested_mask=0x04,
        )
        is None
    )
