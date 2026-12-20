#!/usr/bin/env python3
"""Validate one completed G3 Sparrow2 IQ capture run without modifying it.

This checks capture ingestion evidence only.  It deliberately does not estimate RF
power, allocation width, CFO, SRO, or any other signal property.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

CAPTURE_BYTES = 0x140000
CFG = 0x00103100
BW = 5
SAMPLE_RATE_SPS = 30_720_000
EXPECTED_ACCEPTED = 38
EXPECTED_MASK04 = 30
EXPECTED_MASK0C = 8
REQUIRED_TELEMETRY = (
    "sync",
    "DlFreq",
    "DlBw",
    "DlMCS",
    "DlTpt",
    "dschNum",
    "dschErr",
    "ssfn",
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
TUNE_RE = re.compile(
    r"TUNE\s+nf=0x([0-9a-f]+)\s+status=0x([0-9a-f]+)\s+"
    r"cur_nf=0x([0-9a-f]+)\b",
    re.IGNORECASE,
)
IQ_RE = re.compile(
    r"^IQ_CAPTURE\s+st=0x([0-9a-f]+)\s+cfg=0x([0-9a-f]+)\s+"
    r"len=(\d+)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MatrixSlot:
    sequence: int
    phase: str
    round: int
    role: str
    nf: int
    center_mhz: float
    mask: int

    @property
    def filename(self) -> str:
        return (
            f"{self.sequence:03d}_{self.phase}_r{self.round:02d}_nf{self.nf:03x}_"
            "bw5_cfg00103100_"
            f"ant{self.mask:02x}_len140000.iq"
        )


@dataclass(frozen=True)
class LaneFacts:
    lane0_nonconstant: bool
    lane1_nonconstant: bool
    lane1_all_zero: bool


@dataclass
class ValidationResult:
    run_dir: Path
    records: int = 0
    accepted: int = 0
    rejected: int = 0
    checked_mask04: int = 0
    checked_mask0c: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "run_dir": str(self.run_dir),
            "ingestion": {
                "manifest_records": self.records,
                "accepted": self.accepted,
                "rejected": self.rejected,
                "checked_mask_0x04": self.checked_mask04,
                "checked_mask_0x0c": self.checked_mask0c,
            },
            "rf_estimates": None,
            "errors": self.errors,
        }


def expected_matrix() -> tuple[MatrixSlot, ...]:
    """Return the exact 38 accepted slots in required capture order."""
    specs: list[tuple[str, int, str, int, int]] = [
        ("pre-lower-control", 0, "lower_control", 0x0A04, 0x04),
        ("pre-upper-control", 0, "upper_control", 0x0A2C, 0x04),
        ("pre-off-signal", 0, "off_signal", 0x0A35, 0x04),
    ]
    for round_number in range(1, 9):
        specs.extend(
            [
                ("center", round_number, "center", 0x0A18, 0x04),
                ("pair", round_number, "pair", 0x0A18, 0x0C),
            ]
        )
        views = (
            [("lower", 0x0A14), ("upper", 0x0A1C)]
            if round_number % 2
            else [("upper", 0x0A1C), ("lower", 0x0A14)]
        )
        specs.extend(
            (phase, round_number, phase, nf, 0x04) for phase, nf in views
        )
    specs.extend(
        [
            ("post-off-signal", 0, "off_signal", 0x0A35, 0x04),
            ("post-upper-control", 0, "upper_control", 0x0A2C, 0x04),
            ("post-lower-control", 0, "lower_control", 0x0A04, 0x04),
        ]
    )
    return tuple(
        MatrixSlot(index, phase, round_number, role, nf, nf + 3186.5, mask)
        for index, (phase, round_number, role, nf, mask) in enumerate(specs, 1)
    )


EXPECTED_MATRIX = expected_matrix()


def _location(line_number: int | None, message: str) -> str:
    if line_number is None:
        return message
    return f"manifest.jsonl:{line_number}: {message}"


def _error(result: ValidationResult, line_number: int | None, message: str) -> None:
    result.errors.append(_location(line_number, message))


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError:
            return None
    return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if math.isfinite(parsed) else None
    return None


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        return None
    return parsed.astimezone(timezone.utc)


def _read_manifest(path: Path, result: ValidationResult) -> list[tuple[int, dict[str, Any]]]:
    if not path.exists():
        result.errors.append("manifest.jsonl is missing")
        return []
    if path.is_symlink() or not path.is_file():
        result.errors.append("manifest.jsonl must be a regular, non-symlink file")
        return []
    records: list[tuple[int, dict[str, Any]]] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, raw_line in enumerate(stream, 1):
                if not raw_line.strip():
                    _error(result, line_number, "blank lines are not allowed")
                    continue
                try:
                    record = json.loads(raw_line)
                except json.JSONDecodeError as exc:
                    _error(result, line_number, f"invalid JSON: {exc.msg}")
                    continue
                if not isinstance(record, dict):
                    _error(result, line_number, "each line must be a JSON object")
                    continue
                records.append((line_number, record))
    except (OSError, UnicodeError) as exc:
        result.errors.append(f"cannot read manifest.jsonl: {exc}")
    return records


def _validate_run_metadata(
    record: dict[str, Any], line_number: int, result: ValidationResult
) -> None:
    g3 = record.get("g3")
    if not isinstance(g3, dict):
        _error(result, line_number, "g3 must be an object")
    else:
        if g3.get("identity") not in {"e3t_zv902", "zv902"}:
            _error(result, line_number, "g3.identity must identify zv902/e3t_zv902")
        if g3.get("firmware") != "01.00.1600":
            _error(result, line_number, "g3.firmware must be 01.00.1600")
        if str(g3.get("build", "")) != "38460":
            _error(result, line_number, "g3.build must be 38460")
    v1 = record.get("v1")
    if not isinstance(v1, dict):
        _error(result, line_number, "v1 must be an object")
    else:
        if v1.get("identity") != "pigeon_wm150_gls":
            _error(result, line_number, "v1.identity must be pigeon_wm150_gls")
        if not isinstance(v1.get("software_version"), str) or not v1["software_version"]:
            _error(result, line_number, "v1.software_version must be a nonempty string")
    setup = record.get("physical_setup")
    if not isinstance(setup, dict) or not setup:
        _error(result, line_number, "physical_setup must be a nonempty object")
    anomaly = record.get("video_link_anomaly")
    if record.get("accepted") is True and anomaly not in (None, False, ""):
        _error(result, line_number, "accepted attempt reports a video/link anomaly")


def _validate_parameters(
    record: dict[str, Any], slot: MatrixSlot, line_number: int, result: ValidationResult
) -> None:
    exact_ints = {
        "sequence": slot.sequence,
        "attempt": None,
        "round": slot.round,
        "nf": slot.nf,
        "bw": BW,
        "sample_rate_sps": SAMPLE_RATE_SPS,
        "cfg": CFG,
        "mask": slot.mask,
        "requested_length": CAPTURE_BYTES,
    }
    for key, expected in exact_ints.items():
        parsed = _as_int(record.get(key))
        if key == "attempt":
            if parsed is None or parsed < 1:
                _error(result, line_number, "attempt must be a positive integer")
        elif parsed != expected:
            _error(result, line_number, f"{key} must be {expected:#x}" if key in {"nf", "cfg", "mask", "requested_length"} else f"{key} must be {expected}")
    if record.get("role") != slot.role:
        _error(result, line_number, f"role must be {slot.role!r}")
    center = _as_number(record.get("center_mhz"))
    if center is None or not math.isclose(center, slot.center_mhz, abs_tol=1e-9):
        _error(result, line_number, f"center_mhz must be {slot.center_mhz:.1f}")
    if record.get("continuous") is not False:
        _error(result, line_number, "continuous must be false")
    if record.get("filename") != slot.filename:
        _error(result, line_number, f"filename must be {slot.filename!r}")


def _artifact_filename(
    record: dict[str, Any], slot: MatrixSlot, line_number: int, result: ValidationResult
) -> str:
    value = record.get("artifact_filename", slot.filename)
    if not isinstance(value, str) or not value or Path(value).name != value or not value.endswith(".iq"):
        _error(result, line_number, "artifact_filename must be a local .iq basename")
        return slot.filename
    if record.get("accepted") is True and value != slot.filename:
        _error(result, line_number, "accepted artifact_filename must equal the canonical filename")
        return slot.filename
    return value


def _validate_status(
    record: dict[str, Any], slot: MatrixSlot, line_number: int, result: ValidationResult
) -> None:
    tune_status = record.get("tune_status")
    if not isinstance(tune_status, str) or not tune_status:
        _error(result, line_number, "tune_status must be a nonempty string")
    else:
        match = TUNE_RE.search(tune_status)
        if match is None:
            _error(result, line_number, "tune_status lacks a parseable TUNE result")
        else:
            requested_nf, status, current_nf = (int(item, 16) for item in match.groups())
            if requested_nf != slot.nf or current_nf != slot.nf or status != 0:
                _error(result, line_number, "tune result must have requested/current NF and status=0")
    iq_status = record.get("iq_status")
    if not isinstance(iq_status, str) or not iq_status:
        _error(result, line_number, "iq_status must be a nonempty string")
        return
    first_line = iq_status.splitlines()[0]
    match = IQ_RE.search(first_line)
    if match is None:
        _error(result, line_number, "first iq_status line must contain IQ_CAPTURE st/cfg/len")
        return
    status, config, reported = int(match[1], 16), int(match[2], 16), int(match[3])
    if config != CFG:
        _error(result, line_number, f"IQ_CAPTURE cfg is {config:#x}, expected {CFG:#x}")
    manifest_reported = _as_int(record.get("reported_length"))
    if manifest_reported != reported:
        _error(result, line_number, "reported_length does not match IQ_CAPTURE output")
    if record.get("accepted") is True:
        if status == 0:
            _error(result, line_number, "accepted IQ_CAPTURE status is zero")
        if reported != CAPTURE_BYTES:
            _error(result, line_number, f"accepted reported length must be {CAPTURE_BYTES}")


def _validate_timestamps(
    record: dict[str, Any], line_number: int, result: ValidationResult
) -> tuple[datetime, datetime, datetime, datetime] | None:
    names = ("host_utc_pre", "iq_start_utc", "iq_end_utc", "host_utc_post")
    parsed = tuple(_parse_utc(record.get(name)) for name in names)
    for name, timestamp in zip(names, parsed):
        if timestamp is None:
            _error(result, line_number, f"{name} must be an ISO-8601 UTC timestamp")
    if any(timestamp is None for timestamp in parsed):
        return None
    times = parsed  # type: ignore[assignment]
    if not (times[0] <= times[1] <= times[2] <= times[3]):
        _error(result, line_number, "host timestamps must order pre <= IQ start <= IQ end <= post")
    if record.get("accepted") is True and (times[3] - times[2]).total_seconds() > 2.0:
        _error(result, line_number, "accepted post telemetry exceeds the two-second freshness deadline")
    return times


def _telemetry_int(
    telemetry: dict[str, Any], key: str, side: str, line_number: int, result: ValidationResult
) -> int | None:
    parsed = _as_int(telemetry.get(key))
    if parsed is None:
        _error(result, line_number, f"telemetry_{side}.{key} must be an integer")
    return parsed


def _validate_telemetry(
    record: dict[str, Any], line_number: int, result: ValidationResult
) -> None:
    brackets: dict[str, dict[str, Any]] = {}
    for side in ("pre", "post"):
        telemetry = record.get(f"telemetry_{side}")
        if not isinstance(telemetry, dict):
            _error(result, line_number, f"telemetry_{side} must be an object")
            continue
        brackets[side] = telemetry
        for key in REQUIRED_TELEMETRY:
            if key == "DlTpt":
                if _as_number(telemetry.get(key)) is None:
                    _error(result, line_number, f"telemetry_{side}.{key} must be numeric")
            else:
                _telemetry_int(telemetry, key, side, line_number, result)
        for key, value in telemetry.items():
            if key.lower().startswith(("rssi", "rsrp", "noise")) and _as_number(value) is None:
                _error(result, line_number, f"telemetry_{side}.{key} must be numeric when present")
    if record.get("accepted") is not True or set(brackets) != {"pre", "post"}:
        return
    pre, post = brackets["pre"], brackets["post"]
    pre_values = {key: _as_int(pre.get(key)) for key in REQUIRED_TELEMETRY if key != "DlTpt"}
    post_values = {key: _as_int(post.get(key)) for key in REQUIRED_TELEMETRY if key != "DlTpt"}
    if any(value is None for value in (*pre_values.values(), *post_values.values())):
        return
    for side, values in (("pre", pre_values), ("post", post_values)):
        if values["sync"] != 1:
            _error(result, line_number, f"accepted telemetry_{side}.sync must be 1")
        if values["DlFreq"] != 2584:
            _error(result, line_number, f"accepted telemetry_{side}.DlFreq must be 2584")
        if values["DlBw"] != 5:
            _error(result, line_number, f"accepted telemetry_{side}.DlBw must be 5")
    if post_values["dschErr"] > pre_values["dschErr"]:
        _error(result, line_number, "accepted telemetry dschErr increased")
    if not (
        post_values["ssfn"] > pre_values["ssfn"]
        or post_values["dschNum"] > pre_values["dschNum"]
    ):
        _error(result, line_number, "accepted post telemetry is not fresh")


def _validate_pair_metadata(
    record: dict[str, Any], slot: MatrixSlot, line_number: int, result: ValidationResult
) -> str | None:
    mapping = record.get("lane_mapping")
    pair_id = record.get("simultaneous_pair_id")
    if slot.mask == 0x0C:
        if mapping != {"lane0": "ANT2", "lane1": "ANT3"}:
            _error(result, line_number, "mask 0x0c lane_mapping must map lane0=ANT2 and lane1=ANT3")
        if not isinstance(pair_id, str) or not pair_id:
            _error(result, line_number, "mask 0x0c requires a simultaneous_pair_id")
            return None
        return pair_id
    if mapping not in (None, {}):
        _error(result, line_number, "mask 0x04 must not claim a paired lane mapping")
    if pair_id not in (None, ""):
        _error(result, line_number, "mask 0x04 must not have a simultaneous_pair_id")
    return None


def _read_text_artifact(
    path: Path, description: str, line_number: int, result: ValidationResult
) -> str | None:
    if not path.exists():
        _error(result, line_number, f"missing {description}: {path.relative_to(result.run_dir)}")
        return None
    if path.is_symlink() or not path.is_file():
        _error(result, line_number, f"{description} must be a regular, non-symlink file")
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _error(result, line_number, f"cannot read {description}: {exc}")
        return None
    if not text:
        _error(result, line_number, f"{description} is empty")
        return None
    return text


def _validate_sidecars(
    record: dict[str, Any], base_dir: Path, artifact_filename: str, line_number: int, result: ValidationResult
) -> None:
    stem = artifact_filename.removesuffix(".iq")
    status_text = _read_text_artifact(base_dir / f"{stem}.status.txt", "status artifact", line_number, result)
    pre_text = _read_text_artifact(base_dir / f"{stem}.v1-pre.txt", "pre-telemetry artifact", line_number, result)
    post_text = _read_text_artifact(base_dir / f"{stem}.v1-post.txt", "post-telemetry artifact", line_number, result)
    if status_text is not None:
        for key in ("tune_status", "iq_status"):
            value = record.get(key)
            if isinstance(value, str) and value not in status_text:
                _error(result, line_number, f"{key} is not preserved verbatim in the status artifact")
    for side, text in (("pre", pre_text), ("post", post_text)):
        if text is not None:
            missing = [key for key in REQUIRED_TELEMETRY if key not in text]
            if missing:
                _error(result, line_number, f"{side}-telemetry artifact lacks fields: {', '.join(missing)}")


def _inspect_iq(path: Path) -> tuple[int, str, LaneFacts]:
    """Hash a Sparrow2 file and derive only structural lane validity facts."""
    digest = hashlib.sha256()
    size = 0
    first_lane0: tuple[int, int] | None = None
    first_lane1: tuple[int, int] | None = None
    lane0_nonconstant = False
    lane1_nonconstant = False
    lane1_all_zero = True
    remainder = b""
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
            framed = remainder + chunk
            complete = len(framed) // 8 * 8
            for i0, q0, i1, q1 in struct.iter_unpack("<hhhh", framed[:complete]):
                lane0 = (i0, q0)
                lane1 = (i1, q1)
                if first_lane0 is None:
                    first_lane0 = lane0
                    first_lane1 = lane1
                else:
                    lane0_nonconstant |= lane0 != first_lane0
                    lane1_nonconstant |= lane1 != first_lane1
                lane1_all_zero &= i1 == 0 and q1 == 0
            remainder = framed[complete:]
    return size, digest.hexdigest(), LaneFacts(lane0_nonconstant, lane1_nonconstant, lane1_all_zero)


def _validate_iq_file(
    record: dict[str, Any],
    path: Path,
    slot: MatrixSlot,
    line_number: int,
    result: ValidationResult,
) -> str | None:
    accepted = record.get("accepted") is True
    if not path.exists():
        if accepted:
            _error(result, line_number, f"missing accepted IQ file: {path.name}")
        else:
            for key in ("pulled_length", "file_size"):
                if record.get(key) not in (None, 0):
                    _error(result, line_number, f"rejected attempt without a payload must set {key} to 0/null")
            if record.get("sha256") not in (None, ""):
                _error(result, line_number, "rejected attempt without a payload must set sha256 to null/empty")
        return None
    if path.is_symlink() or not path.is_file():
        _error(result, line_number, f"IQ payload must be a regular, non-symlink file: {path.name}")
        return None
    try:
        actual_size, actual_sha, lanes = _inspect_iq(path)
    except OSError as exc:
        _error(result, line_number, f"cannot read IQ payload {path.name}: {exc}")
        return None
    for key in ("pulled_length", "file_size"):
        if _as_int(record.get(key)) != actual_size:
            _error(result, line_number, f"{key} does not match {path.name} size {actual_size}")
    declared_sha = record.get("sha256")
    if not isinstance(declared_sha, str) or SHA256_RE.fullmatch(declared_sha) is None:
        _error(result, line_number, "sha256 must be a 64-digit hexadecimal string when a payload exists")
    elif declared_sha.lower() != actual_sha:
        _error(result, line_number, f"sha256 does not match {path.name}")
    if not accepted:
        return actual_sha
    if actual_size != CAPTURE_BYTES:
        _error(result, line_number, f"accepted IQ size is {actual_size}, expected {CAPTURE_BYTES}")
        return actual_sha
    if slot.mask == 0x04:
        result.checked_mask04 += 1
        if not lanes.lane0_nonconstant:
            _error(result, line_number, "mask 0x04 lane 0 is constant")
        if not lanes.lane1_all_zero:
            _error(result, line_number, "mask 0x04 lane 1 is not all zero")
    else:
        result.checked_mask0c += 1
        if not lanes.lane0_nonconstant:
            _error(result, line_number, "mask 0x0c lane 0 is constant")
        if not lanes.lane1_nonconstant:
            _error(result, line_number, "mask 0x0c lane 1 is constant")
    return actual_sha


def _validate_attempt_shape(
    records: Iterable[tuple[int, dict[str, Any]]], result: ValidationResult
) -> None:
    by_sequence: dict[int, list[tuple[int, dict[str, Any]]]] = {}
    previous_sequence = 0
    for line_number, record in records:
        sequence = _as_int(record.get("sequence"))
        if sequence is None or not 1 <= sequence <= EXPECTED_ACCEPTED:
            continue
        if sequence < previous_sequence:
            _error(result, line_number, "sequence regressed in append-only manifest order")
        previous_sequence = max(previous_sequence, sequence)
        by_sequence.setdefault(sequence, []).append((line_number, record))
    for sequence in range(1, EXPECTED_ACCEPTED + 1):
        attempts = by_sequence.get(sequence, [])
        if not attempts:
            result.errors.append(f"matrix sequence {sequence:03d} is absent")
            continue
        attempt_numbers = [_as_int(record.get("attempt")) for _, record in attempts]
        if attempt_numbers != list(range(1, len(attempts) + 1)):
            _error(result, attempts[0][0], f"sequence {sequence:03d} attempts must be contiguous from 1")
        if len(attempts) > 2:
            _error(result, attempts[2][0], f"sequence {sequence:03d} has more than one recovery attempt")
        statuses = [record.get("accepted") for _, record in attempts]
        if len(attempts) == 1 and statuses != [True]:
            _error(result, attempts[0][0], f"sequence {sequence:03d} has no accepted attempt")
        elif len(attempts) >= 2 and statuses != [False, True]:
            _error(result, attempts[0][0], f"sequence {sequence:03d} must be rejected attempt 1 then accepted attempt 2")


def _validate_unclaimed_iq_files(run_dir: Path, claimed: set[Path], result: ValidationResult) -> None:
    discovered: set[Path] = set()
    for path in run_dir.glob("*.iq"):
        discovered.add(path)
    rejected_dir = run_dir / "rejected"
    if rejected_dir.exists():
        for path in rejected_dir.rglob("*.iq"):
            discovered.add(path)
    for path in sorted(discovered - claimed):
        result.errors.append(f"unclaimed IQ payload: {path.relative_to(run_dir)}")
    for part in sorted(run_dir.rglob("*.iq.part")):
        result.errors.append(f"unfinished IQ payload remains: {part.relative_to(run_dir)}")


def validate_run(run_dir: str | Path) -> ValidationResult:
    """Validate a run directory in place, performing no writes."""
    run_dir = Path(run_dir)
    result = ValidationResult(run_dir=run_dir)
    if not run_dir.exists() or not run_dir.is_dir():
        result.errors.append(f"run directory does not exist or is not a directory: {run_dir}")
        return result
    run_md = run_dir / "run.md"
    if not run_md.exists() or run_md.is_symlink() or not run_md.is_file():
        result.errors.append("run.md is missing or is not a regular file")
    else:
        try:
            if not run_md.read_text(encoding="utf-8").strip():
                result.errors.append("run.md is empty")
        except (OSError, UnicodeError) as exc:
            result.errors.append(f"cannot read run.md: {exc}")

    records = _read_manifest(run_dir / "manifest.jsonl", result)
    result.records = len(records)
    _validate_attempt_shape(records, result)
    run_ids: set[str] = set()
    accepted_sequences: list[int] = []
    hashes: dict[str, int] = {}
    accepted_pair_ids: dict[str, int] = {}
    claimed_iq: set[Path] = set()

    for line_number, record in records:
        sequence = _as_int(record.get("sequence"))
        if sequence is None or not 1 <= sequence <= len(EXPECTED_MATRIX):
            _error(result, line_number, f"sequence must be in 1..{len(EXPECTED_MATRIX)}")
            continue
        slot = EXPECTED_MATRIX[sequence - 1]
        accepted = record.get("accepted")
        if not isinstance(accepted, bool):
            _error(result, line_number, "accepted must be a boolean")
            accepted = False
        if accepted:
            result.accepted += 1
            accepted_sequences.append(sequence)
            if record.get("rejection_reason") not in (None, ""):
                _error(result, line_number, "accepted attempt must not have a rejection_reason")
        else:
            result.rejected += 1
            if not isinstance(record.get("rejection_reason"), str) or not record["rejection_reason"].strip():
                _error(result, line_number, "rejected attempt requires a nonempty rejection_reason")

        run_id = record.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            _error(result, line_number, "run_id must be a nonempty string")
        else:
            run_ids.add(run_id)
        _validate_run_metadata(record, line_number, result)
        _validate_parameters(record, slot, line_number, result)
        _validate_status(record, slot, line_number, result)
        _validate_timestamps(record, line_number, result)
        _validate_telemetry(record, line_number, result)
        pair_id = _validate_pair_metadata(record, slot, line_number, result)
        if accepted and pair_id is not None:
            previous = accepted_pair_ids.get(pair_id)
            if previous is not None:
                _error(result, line_number, f"simultaneous_pair_id duplicates manifest line {previous}")
            accepted_pair_ids[pair_id] = line_number

        base_dir = run_dir if accepted else run_dir / "rejected"
        artifact_filename = _artifact_filename(record, slot, line_number, result)
        _validate_sidecars(record, base_dir, artifact_filename, line_number, result)
        iq_path = base_dir / artifact_filename
        if iq_path.exists() or accepted:
            claimed_iq.add(iq_path)
        actual_sha = _validate_iq_file(record, iq_path, slot, line_number, result)
        declared_sha = record.get("sha256")
        unique_sha = declared_sha.lower() if isinstance(declared_sha, str) and SHA256_RE.fullmatch(declared_sha) else actual_sha
        if unique_sha:
            previous = hashes.get(unique_sha)
            # A duplicate payload is a permitted reason to reject a stale attempt,
            # but an accepted payload must differ from every earlier attempt.
            if previous is not None and accepted:
                _error(result, line_number, f"accepted IQ SHA-256 duplicates manifest line {previous}")
            elif previous is None:
                hashes[unique_sha] = line_number

    if len(run_ids) > 1:
        result.errors.append("manifest contains more than one run_id")
    if result.accepted != EXPECTED_ACCEPTED:
        result.errors.append(f"accepted matrix has {result.accepted} entries, expected {EXPECTED_ACCEPTED}")
    if accepted_sequences != list(range(1, EXPECTED_ACCEPTED + 1)):
        result.errors.append("accepted entries do not follow the exact 38-slot matrix order")
    if result.checked_mask04 != EXPECTED_MASK04:
        result.errors.append(f"validated {result.checked_mask04} accepted mask-0x04 payloads, expected {EXPECTED_MASK04}")
    if result.checked_mask0c != EXPECTED_MASK0C:
        result.errors.append(f"validated {result.checked_mask0c} accepted mask-0x0c payloads, expected {EXPECTED_MASK0C}")
    _validate_unclaimed_iq_files(run_dir, claimed_iq, result)
    return result


def _print_human(result: ValidationResult) -> None:
    state = "VALID" if result.valid else "INVALID"
    print(f"{state}: {result.run_dir}")
    print(
        "ingestion: "
        f"accepted={result.accepted}/{EXPECTED_ACCEPTED} rejected={result.rejected} "
        f"manifest_records={result.records} mask04={result.checked_mask04}/{EXPECTED_MASK04} "
        f"mask0c={result.checked_mask0c}/{EXPECTED_MASK0C}"
    )
    print("RF estimates: not computed (ingestion validation only)")
    for error in result.errors:
        print(f"ERROR: {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate an offline G3 IQ run directory without changing it."
    )
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--json", action="store_true", help="emit machine-readable validation output")
    args = parser.parse_args(argv)
    result = validate_run(args.run_directory)
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    else:
        _print_human(result)
    return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
