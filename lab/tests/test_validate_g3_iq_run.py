"""Synthetic, offline checks for the G3 IQ capture-run validator."""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import validate_g3_iq_run as validator


def _payload(slot: validator.MatrixSlot, *, short: bool = False) -> bytes:
    lane1_a = slot.sequence + 100 if slot.mask == 0x0C else 0
    lane1_b = slot.sequence + 101 if slot.mask == 0x0C else 0
    frame_a = struct.pack("<hhhh", slot.sequence, -slot.sequence, lane1_a, -lane1_a)
    frame_b = struct.pack("<hhhh", slot.sequence + 1, -slot.sequence, lane1_b, -lane1_a)
    pattern = frame_a + frame_b
    return pattern * (2 if short else validator.CAPTURE_BYTES // len(pattern))


def _telemetry(ssfn: int, dsch_num: int) -> dict[str, int]:
    return {
        "sync": 1,
        "DlFreq": 2584,
        "DlBw": 5,
        "DlMCS": 22,
        "DlTpt": 36,
        "dschNum": dsch_num,
        "dschErr": 0,
        "ssfn": ssfn,
        "RSSI0": -42,
        "RSRP0": -58,
        "Noise0": -91,
    }


def _record(
    slot: validator.MatrixSlot,
    payload: bytes,
    *,
    accepted: bool = True,
    attempt: int = 1,
) -> dict[str, object]:
    start = datetime(2027, 1, 2, 3, 4, tzinfo=timezone.utc) + timedelta(
        seconds=slot.sequence * 10 + attempt
    )
    tune_status = (
        f"TUNE nf=0x{slot.nf:08x} status=0x00000000 "
        f"cur_nf=0x{slot.nf:08x} lock_ms=3"
    )
    capture_status = 1 if accepted else 0
    iq_status = (
        f"IQ_CAPTURE st=0x{capture_status:08x} cfg=0x{validator.CFG:08x} "
        f"len={len(payload)} -> /data/local/tmp/run-{slot.sequence}-{attempt}.iq"
    )
    record: dict[str, object] = {
        "run_id": "g3-iq-20270102T030400Z",
        "sequence": slot.sequence,
        "attempt": attempt,
        "round": slot.round,
        "role": slot.role,
        "accepted": accepted,
        "rejection_reason": None if accepted else "IQ_CAPTURE status was zero",
        "filename": slot.filename,
        "host_utc_pre": start.isoformat().replace("+00:00", "Z"),
        "iq_start_utc": (start + timedelta(milliseconds=50)).isoformat().replace("+00:00", "Z"),
        "iq_end_utc": (start + timedelta(milliseconds=100)).isoformat().replace("+00:00", "Z"),
        "host_utc_post": (start + timedelta(milliseconds=200)).isoformat().replace("+00:00", "Z"),
        "g3": {"identity": "e3t_zv902", "firmware": "01.00.1600", "build": "38460"},
        "v1": {"identity": "pigeon_wm150_gls", "software_version": "01.00.0606"},
        "nf": f"0x{slot.nf:04x}",
        "center_mhz": slot.center_mhz,
        "bw": 5,
        "sample_rate_sps": 30_720_000,
        "cfg": "0x00103100",
        "mask": f"0x{slot.mask:02x}",
        "requested_length": validator.CAPTURE_BYTES,
        "reported_length": len(payload),
        "pulled_length": len(payload),
        "continuous": False,
        "tune_status": tune_status,
        "iq_status": iq_status,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "file_size": len(payload),
        "telemetry_pre": _telemetry(0xA0000 + slot.sequence, 1000 + slot.sequence),
        "telemetry_post": _telemetry(0xA0001 + slot.sequence, 1001 + slot.sequence),
        "physical_setup": {"separation_m": 1.5, "orientation": "fixed bench"},
        "video_link_anomaly": None,
        "lane_mapping": {"lane0": "ANT2", "lane1": "ANT3"} if slot.mask == 0x0C else None,
        "simultaneous_pair_id": f"pair-r{slot.round:02d}" if slot.mask == 0x0C else None,
    }
    return record


def _write_attempt(run_dir: Path, record: dict[str, object], payload: bytes) -> None:
    base_dir = run_dir if record["accepted"] else run_dir / "rejected"
    base_dir.mkdir(parents=True, exist_ok=True)
    filename = str(record["filename"])
    (base_dir / filename).write_bytes(payload)
    stem = filename.removesuffix(".iq")
    (base_dir / f"{stem}.status.txt").write_text(
        f"{record['tune_status']}\n{record['iq_status']}\n", encoding="utf-8"
    )
    for side in ("pre", "post"):
        telemetry = record[f"telemetry_{side}"]
        assert isinstance(telemetry, dict)
        text = " ".join(f"{key}={value}" for key, value in telemetry.items()) + "\n"
        (base_dir / f"{stem}.v1-{side}.txt").write_text(text, encoding="utf-8")


def _write_complete_run(run_dir: Path) -> None:
    run_dir.mkdir()
    (run_dir / "run.md").write_text("# Synthetic approved run\n", encoding="utf-8")
    records: list[dict[str, object]] = []
    for slot in validator.EXPECTED_MATRIX:
        if slot.sequence == 4:
            rejected_payload = _payload(slot, short=True)
            rejected = _record(slot, rejected_payload, accepted=False, attempt=1)
            records.append(rejected)
            _write_attempt(run_dir, rejected, rejected_payload)
            attempt = 2
        else:
            attempt = 1
        payload = _payload(slot)
        accepted = _record(slot, payload, attempt=attempt)
        records.append(accepted)
        _write_attempt(run_dir, accepted, payload)
    (run_dir / "manifest.jsonl").write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )


def test_expected_matrix_has_exact_order_counts_and_coverage() -> None:
    matrix = validator.EXPECTED_MATRIX
    assert len(matrix) == 38
    assert [slot.sequence for slot in matrix] == list(range(1, 39))
    assert [slot.phase for slot in matrix[:3]] == [
        "pre-lower-control",
        "pre-upper-control",
        "pre-off-signal",
    ]
    assert [slot.phase for slot in matrix[3:7]] == ["center", "pair", "lower", "upper"]
    assert [slot.phase for slot in matrix[7:11]] == ["center", "pair", "upper", "lower"]
    assert [slot.phase for slot in matrix[-3:]] == [
        "post-off-signal",
        "post-upper-control",
        "post-lower-control",
    ]
    assert sum(slot.mask == 0x04 for slot in matrix) == 30
    assert sum(slot.mask == 0x0C for slot in matrix) == 8
    assert sum(slot.role == "center" for slot in matrix) == 8
    assert sum(slot.role == "pair" for slot in matrix) == 8
    assert sum(slot.role in {"lower_control", "upper_control", "off_signal"} for slot in matrix) == 6


def test_s2_lane_inspection_uses_two_iq_lanes(tmp_path: Path) -> None:
    single = _payload(validator.EXPECTED_MATRIX[0], short=True)
    pair = _payload(validator.EXPECTED_MATRIX[4], short=True)
    single_path = tmp_path / "single.iq"
    pair_path = tmp_path / "pair.iq"
    single_path.write_bytes(single)
    pair_path.write_bytes(pair)
    single_size, single_sha, single_lanes = validator._inspect_iq(single_path)
    pair_size, pair_sha, pair_lanes = validator._inspect_iq(pair_path)
    assert single_size == len(single)
    assert single_sha == hashlib.sha256(single).hexdigest()
    assert single_lanes == validator.LaneFacts(True, False, True)
    assert pair_size == len(pair)
    assert pair_sha == hashlib.sha256(pair).hexdigest()
    assert pair_lanes == validator.LaneFacts(True, True, False)


def test_complete_synthetic_run_with_rejected_retry_is_valid(tmp_path: Path) -> None:
    run_dir = tmp_path / "g3-iq-synthetic"
    _write_complete_run(run_dir)
    result = validator.validate_run(run_dir)
    assert result.errors == []
    assert result.valid
    assert result.records == 39
    assert result.accepted == 38
    assert result.rejected == 1
    assert result.checked_mask04 == 30
    assert result.checked_mask0c == 8
    assert (run_dir / "rejected" / validator.EXPECTED_MATRIX[3].filename).is_file()
    assert result.as_dict()["rf_estimates"] is None


def test_parameter_status_and_telemetry_defects_are_reported() -> None:
    slot = validator.EXPECTED_MATRIX[0]
    payload = _payload(slot, short=True)
    record = _record(slot, payload)
    record["filename"] = "wrong.iq"
    record["nf"] = "0x0a05"
    record["iq_status"] = (
        "IQ_CAPTURE st=0x00000000 cfg=0x00103100 len=16 -> /data/local/tmp/bad.iq"
    )
    record["reported_length"] = 16
    post = dict(record["telemetry_pre"])  # type: ignore[arg-type]
    post["dschErr"] = 1
    record["telemetry_post"] = post
    result = validator.ValidationResult(Path("synthetic"))
    validator._validate_parameters(record, slot, 7, result)
    validator._validate_status(record, slot, 7, result)
    validator._validate_telemetry(record, 7, result)
    messages = "\n".join(result.errors)
    assert "nf must be 0xa04" in messages
    assert "filename must be" in messages
    assert "accepted IQ_CAPTURE status is zero" in messages
    assert "accepted reported length" in messages
    assert "dschErr increased" in messages
    assert "post telemetry is not fresh" in messages


def test_duplicate_payload_hash_is_rejected(tmp_path: Path) -> None:
    run_dir = tmp_path / "duplicate-run"
    run_dir.mkdir()
    (run_dir / "run.md").write_text("# Synthetic run\n", encoding="utf-8")
    first_slot, second_slot = validator.EXPECTED_MATRIX[:2]
    payload = _payload(first_slot)
    first = _record(first_slot, payload)
    second = _record(second_slot, payload)
    _write_attempt(run_dir, first, payload)
    _write_attempt(run_dir, second, payload)
    (run_dir / "manifest.jsonl").write_text(
        json.dumps(first) + "\n" + json.dumps(second) + "\n", encoding="utf-8"
    )
    result = validator.validate_run(run_dir)
    assert any("SHA-256 duplicates manifest line 1" in error for error in result.errors)


def test_rejected_attempt_may_use_distinct_artifact_basename() -> None:
    slot = validator.EXPECTED_MATRIX[5]
    record = _record(slot, _payload(slot, short=True), accepted=False, attempt=2)
    artifact = slot.filename.removesuffix(".iq") + ".attempt-2.iq"
    record["artifact_filename"] = artifact
    result = validator.ValidationResult(Path("synthetic"))
    assert validator._artifact_filename(record, slot, 7, result) == artifact
    assert result.errors == []


def test_accepted_attempt_cannot_rename_canonical_artifact() -> None:
    slot = validator.EXPECTED_MATRIX[0]
    record = _record(slot, _payload(slot))
    record["artifact_filename"] = "renamed.iq"
    result = validator.ValidationResult(Path("synthetic"))
    assert validator._artifact_filename(record, slot, 1, result) == slot.filename
    assert result.errors == [
        "manifest.jsonl:1: accepted artifact_filename must equal the canonical filename"
    ]
