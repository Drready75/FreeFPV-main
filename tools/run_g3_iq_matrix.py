#!/usr/bin/env python3
"""Run the explicitly approved receive-only 38-snapshot G3 IQ matrix.

This operator tool has a fixed command allowlist: G3 hook status/ping, bw 5,
the matrix tune values, IQ capture with the approved length/config/masks, and
restore.  V1 access is limited to identity and narrow DUSS57 telemetry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import validate_g3_iq_run as validator

CTL = "/data/local/tmp/s2_usb3_ctl"
HOOK_STATUS = "/system/bin/sh /data/local/tmp/odji/s2_rf_switch.sh status"
CAPTURE_BYTES = validator.CAPTURE_BYTES
CFG = validator.CFG
ALLOWED_NF = {slot.nf for slot in validator.EXPECTED_MATRIX} | {
    slot.nf + 4 for slot in validator.EXPECTED_MATRIX
}
TUNE_RE = validator.TUNE_RE
IQ_RE = validator.IQ_RE
TELEMETRY_RE = re.compile(
    r"DlMCS\s+(-?\d+),\s+DlTpt\s+([-+0-9.]+),\s+DlFreq\s+(\d+),\s+"
    r"DlBw\s+(\d+),\s+dschNum\s+(\d+),\s+dschErr\s+(\d+),.*?"
    r"sync\s+(\d+),.*?ssfn\s+([0-9a-fA-F]+)"
)
OPTIONAL_RE = re.compile(r"\b(Noise\d+|RSSI\d+|RSRP\d+)\s+(-?\d+)")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def adb(transport: int, command: str, timeout: float = 20.0) -> str:
    result = subprocess.run(
        ["adb", "-t", str(transport), "shell", command],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    output = (result.stdout + result.stderr).replace("\r", "").strip()
    if result.returncode != 0:
        raise RuntimeError(f"adb transport {transport} command failed ({result.returncode}): {command}\n{output}")
    return output


def require_identity(g3_transport: int, v1_transport: int) -> None:
    if adb(g3_transport, "getprop ro.product.device") != "e3t_zv902":
        raise RuntimeError("G3 transport identity changed")
    if adb(v1_transport, "getprop ro.product.device") != "pigeon_wm150_gls":
        raise RuntimeError("V1 transport identity changed")
    if adb(g3_transport, HOOK_STATUS) != "ANALOG_HOOKED":
        raise RuntimeError("G3 hook is not active")
    pong = adb(g3_transport, f"{CTL} ping")
    if not pong.startswith("PONG "):
        raise RuntimeError(f"unexpected G3 ping: {pong}")


def telemetry(v1_transport: int, *, after_ssfn: int | None = None, deadline: float = 2.0) -> tuple[dict[str, int | float], str]:
    end = time.monotonic() + deadline
    last = ""
    while True:
        last = adb(
            v1_transport,
            "logcat -d -v time -s DUSS57:I '*:S' | grep 'V5 fSINR' | tail -n 1",
            timeout=12,
        )
        match = TELEMETRY_RE.search(last)
        if match:
            mcs, tpt, freq, bw, dnum, derr, sync, ssfn = match.groups()
            values: dict[str, int | float] = {
                "sync": int(sync),
                "DlFreq": int(freq),
                "DlBw": int(bw),
                "DlMCS": int(mcs),
                "DlTpt": float(tpt),
                "dschNum": int(dnum),
                "dschErr": int(derr),
                "ssfn": int(ssfn, 16),
            }
            for name, value in OPTIONAL_RE.findall(last):
                values[name] = int(value)
            if after_ssfn is None or values["ssfn"] > after_ssfn:
                return values, last
        if time.monotonic() >= end:
            raise RuntimeError(f"fresh V1 telemetry unavailable: {last}")
        time.sleep(0.1)


def write_sidecars(base: Path, artifact_filename: str, tune_status: str, iq_status: str, pre: dict, pre_raw: str, post: dict, post_raw: str) -> None:
    stem = artifact_filename.removesuffix(".iq")
    (base / f"{stem}.status.txt").write_text(tune_status + "\n" + iq_status + "\n", encoding="utf-8")
    for side, values, raw in (("pre", pre, pre_raw), ("post", post, post_raw)):
        fields = " ".join(f"{key}={value}" for key, value in values.items())
        (base / f"{stem}.v1-{side}.txt").write_text(fields + "\n" + raw + "\n", encoding="utf-8")


def lane_ok(slot: validator.MatrixSlot, facts: validator.LaneFacts) -> tuple[bool, str | None]:
    if slot.mask == 0x04:
        if not facts.lane0_nonconstant:
            return False, "mask 0x04 lane 0 is constant"
        if not facts.lane1_all_zero:
            return False, "mask 0x04 lane 1 is not all zero"
    else:
        if not facts.lane0_nonconstant or not facts.lane1_nonconstant:
            return False, "mask 0x0c did not produce two nonconstant lanes"
    return True, None


def tune_succeeded(output: str, expected_nf: int) -> bool:
    """Require a parsed zero-status tune at the requested/current NF."""
    match = TUNE_RE.search(output)
    if match is None:
        return False
    requested_nf, status, current_nf = (int(value, 16) for value in match.groups()[:3])
    return requested_nf == expected_nf and status == 0 and current_nf == expected_nf


def classify_capture_result(
    *,
    parsed: bool,
    status: int,
    reported: int,
    file_size: int,
    sha: str | None,
    seen_hashes: set[str],
) -> tuple[list[str], str]:
    """Classify only the capture-engine and payload freshness evidence."""
    reasons: list[str] = []
    duplicate = sha is not None and sha in seen_hashes
    complete = reported == CAPTURE_BYTES and file_size == CAPTURE_BYTES
    if not parsed:
        reasons.append("unparseable IQ status")
    if status == 0:
        reasons.append("IQ_CAPTURE status was zero")
    if not complete:
        reasons.append(f"short IQ capture reported={reported} pulled={file_size}")
    if duplicate:
        reasons.append("duplicate IQ SHA-256")

    if status == 0 and complete and duplicate:
        classification = "dump-start-timeout-with-stale-buffer"
    elif status == 0:
        classification = "dump-start-timeout"
    elif duplicate:
        classification = "stale-buffer"
    elif not parsed or not complete:
        classification = "incomplete-capture"
    else:
        classification = "fresh"
    return reasons, classification


def classify_manifest_capture(record: dict) -> str:
    """Recover a capture classification from old append-only manifest rows."""
    stored = record.get("capture_classification")
    if isinstance(stored, str) and stored:
        return stored

    iq_status = record.get("iq_status")
    first_line = iq_status.splitlines()[0] if isinstance(iq_status, str) and iq_status else ""
    match = IQ_RE.search(first_line)
    status = int(match.group(1), 16) if match else 0
    reported = int(match.group(3)) if match else 0
    file_size = record.get("file_size")
    if not isinstance(file_size, int) or isinstance(file_size, bool):
        file_size = 0
    sha = record.get("sha256")
    sha = sha if isinstance(sha, str) and sha else None
    rejection = record.get("rejection_reason")
    duplicate = isinstance(rejection, str) and "duplicate IQ SHA-256" in rejection
    _, classification = classify_capture_result(
        parsed=match is not None,
        status=status,
        reported=reported,
        file_size=file_size,
        sha=sha,
        seen_hashes={sha} if duplicate and sha is not None else set(),
    )
    return classification


def select_recovery_method(
    *,
    classification: str,
    previous_accepted_mask: int | None,
    requested_mask: int,
) -> str | None:
    """Allow tune recovery only for a same-mask dump-start timeout.

    An away/back tune changes RF selection, but it does not establish that the
    dump engine accepted a pair-to-single antenna transition.  The captured
    sequence-6 evidence showed that retry to be ineffective, so mask-transition
    failures stop for offline diagnosis instead of issuing another capture.
    """
    if classification not in {
        "dump-start-timeout",
        "dump-start-timeout-with-stale-buffer",
    }:
        return None
    if previous_accepted_mask is not None and previous_accepted_mask != requested_mask:
        return None
    return "away-back-tune"


def attempt_artifact_filename(filename: str, attempt: int, accepted: bool) -> str:
    """Give every rejected attempt a non-colliding evidence filename."""
    if accepted:
        return filename
    path = Path(filename)
    return f"{path.stem}.attempt-{attempt}{path.suffix}"


def append_manifest(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def capture_attempt(
    *,
    slot: validator.MatrixSlot,
    attempt: int,
    run_id: str,
    run_dir: Path,
    remote_dir: str,
    g3_transport: int,
    v1_transport: int,
    seen_hashes: set[str],
    previous_accepted_mask: int | None,
    recovery: dict[str, object] | None = None,
) -> tuple[bool, bool, str | None]:
    """Return accepted, recoverable, reason."""
    if slot.nf not in ALLOWED_NF or slot.mask not in (0x04, 0x0C):
        raise RuntimeError("matrix contains an unapproved radio parameter")

    tune_status = adb(g3_transport, f"{CTL} tune 0x{slot.nf:04x}")
    if not tune_succeeded(tune_status, slot.nf):
        raise RuntimeError(f"tune validation failed: {tune_status}")
    time.sleep(0.5)

    pre, pre_raw = telemetry(v1_transport)
    pre_utc = utc_now()
    remote = f"{remote_dir}/{slot.sequence:03d}-a{attempt}.iq"
    adb(g3_transport, f"test ! -e '{remote}'", timeout=10)
    iq_start = utc_now()
    iq_t0 = time.monotonic()
    iq_status = adb(
        g3_transport,
        f"{CTL} iq '{remote}' 0x140000 0x00103100 0x{slot.mask:02x}",
        timeout=20,
    )
    iq_elapsed_ms = round((time.monotonic() - iq_t0) * 1000.0, 1)
    iq_end = utc_now()
    iq_match = IQ_RE.search(iq_status.splitlines()[0] if iq_status else "")
    status = int(iq_match.group(1), 16) if iq_match else 0
    reported = int(iq_match.group(3)) if iq_match else 0

    part = run_dir / (slot.filename + f".a{attempt}.part")
    pull = subprocess.run(
        ["adb", "-t", str(g3_transport), "pull", remote, str(part)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        adb(g3_transport, f"rm -f '{remote}'", timeout=10)
    except Exception:
        raise RuntimeError(f"failed exact cleanup of {remote}")

    post, post_raw = telemetry(v1_transport, after_ssfn=int(pre["ssfn"]), deadline=1.6)
    post_utc = utc_now()
    file_size = part.stat().st_size if part.exists() else 0
    sha = hashlib.sha256(part.read_bytes()).hexdigest() if part.exists() else None
    facts = validator._inspect_iq(part)[2] if part.exists() and file_size % 8 == 0 else None
    reasons, capture_classification = classify_capture_result(
        parsed=iq_match is not None,
        status=status,
        reported=reported,
        file_size=file_size,
        sha=sha,
        seen_hashes=seen_hashes,
    )
    if pull.returncode != 0 or not part.exists():
        reasons.insert(0, "pull failed")
    stale_or_incomplete = capture_classification != "fresh"
    # A stale buffer can retain the previous attempt's antenna packing.  Do not
    # interpret its lanes as the newly requested mask; status/hash/size already
    # reject it.  Lane validation applies only to a fresh complete payload.
    if facts is not None and not stale_or_incomplete:
        ok, lane_reason = lane_ok(slot, facts)
        if not ok and lane_reason:
            reasons.append(lane_reason)
    if int(pre["sync"]) != 1 or int(post["sync"]) != 1 or int(pre["DlFreq"]) != 2584 or int(post["DlFreq"]) != 2584 or int(pre["DlBw"]) != 5 or int(post["DlBw"]) != 5:
        reasons.append("V1 link parameters changed")
    if int(post["dschErr"]) > int(pre["dschErr"]):
        reasons.append("V1 dschErr increased")

    recovery_method = select_recovery_method(
        classification=capture_classification,
        previous_accepted_mask=previous_accepted_mask,
        requested_mask=slot.mask,
    )
    recoverable = bool(reasons) and recovery_method is not None and all(
        reason.startswith(("IQ_CAPTURE status", "short IQ capture", "duplicate IQ"))
        for reason in reasons
    )
    accepted = not reasons
    base = run_dir if accepted else run_dir / "rejected"
    base.mkdir(exist_ok=True)
    artifact_filename = attempt_artifact_filename(slot.filename, attempt, accepted)
    destination = base / artifact_filename
    if part.exists():
        os.replace(part, destination)
    write_sidecars(base, artifact_filename, tune_status, iq_status or "(no IQ status)", pre, pre_raw, post, post_raw)

    record = {
        "run_id": run_id,
        "sequence": slot.sequence,
        "attempt": attempt,
        "round": slot.round,
        "role": slot.role,
        "accepted": accepted,
        "rejection_reason": None if accepted else "; ".join(reasons),
        "filename": slot.filename,
        "artifact_filename": artifact_filename,
        "capture_classification": capture_classification,
        "next_recovery_method": recovery_method,
        "recovery": recovery,
        "host_utc_pre": pre_utc,
        "iq_start_utc": iq_start,
        "iq_end_utc": iq_end,
        "iq_elapsed_ms": iq_elapsed_ms,
        "host_utc_post": post_utc,
        "g3": {"identity": "e3t_zv902", "firmware": "01.00.1600", "build": "38460"},
        "v1": {"identity": "pigeon_wm150_gls", "software_version": "10.02.11.13"},
        "nf": f"0x{slot.nf:04x}",
        "center_mhz": slot.center_mhz,
        "bw": 5,
        "sample_rate_sps": validator.SAMPLE_RATE_SPS,
        "cfg": "0x00103100",
        "mask": f"0x{slot.mask:02x}",
        "requested_length": CAPTURE_BYTES,
        "reported_length": reported,
        "pulled_length": file_size,
        "continuous": False,
        "tune_status": tune_status,
        "iq_status": iq_status or "(no IQ status)",
        "sha256": sha,
        "file_size": file_size,
        "telemetry_pre": pre,
        "telemetry_post": post,
        "physical_setup": {"geometry": "unchanged stable bench", "operator_report": "video stable"},
        "video_link_anomaly": None,
        "lane_mapping": {"lane0": "ANT2", "lane1": "ANT3"} if slot.mask == 0x0C else None,
        "simultaneous_pair_id": f"pair-r{slot.round:02d}" if slot.mask == 0x0C else None,
    }
    append_manifest(run_dir / "manifest.jsonl", record)
    if sha:
        seen_hashes.add(sha)
    return accepted, recoverable, None if accepted else "; ".join(reasons)


def _recover_tune(g3_transport: int, slot: validator.MatrixSlot) -> dict[str, object]:
    away = slot.nf + 4
    if away not in ALLOWED_NF:
        raise RuntimeError("stale recovery tune is outside allowlist")
    away_status = adb(g3_transport, f"{CTL} tune 0x{away:04x}")
    if not tune_succeeded(away_status, away):
        raise RuntimeError(f"stale recovery away tune failed: {away_status}")
    time.sleep(0.5)
    back_status = adb(g3_transport, f"{CTL} tune 0x{slot.nf:04x}")
    if not tune_succeeded(back_status, slot.nf):
        raise RuntimeError(f"stale recovery return tune failed: {back_status}")
    time.sleep(0.5)
    return {
        "method": "away-back-tune",
        "away_nf": f"0x{away:04x}",
        "away_status": away_status,
        "back_nf": f"0x{slot.nf:04x}",
        "back_status": back_status,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--g3-transport", type=int, required=True)
    parser.add_argument("--v1-transport", type=int, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="resume this exact approved run after a verified restore/cleanup stop",
    )
    args = parser.parse_args()
    if not re.fullmatch(r"g3-iq-\d{8}T\d{6}Z", args.run_id):
        raise SystemExit("unsafe run id")
    run_dir = ROOT / "captures" / args.run_id
    manifest = run_dir / "manifest.jsonl"
    seen_hashes: set[str] = set()
    accepted_sequences: set[int] = set()
    accepted_masks_by_sequence: dict[int, int] = {}
    attempts_by_sequence: dict[int, list[dict]] = {}

    if args.resume:
        if not run_dir.is_dir() or not manifest.is_file():
            raise SystemExit(f"cannot resume missing run: {run_dir}")
        for raw in manifest.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            record = json.loads(raw)
            sequence = int(record["sequence"])
            attempts_by_sequence.setdefault(sequence, []).append(record)
            if record.get("accepted") is True:
                accepted_sequences.add(sequence)
                mask = record.get("mask")
                try:
                    accepted_masks_by_sequence[sequence] = int(mask, 0) if isinstance(mask, str) else int(mask)
                except (TypeError, ValueError):
                    raise SystemExit(f"sequence {sequence} has an invalid accepted mask")
            sha = record.get("sha256")
            if isinstance(sha, str) and sha:
                seen_hashes.add(sha)
        if len(accepted_sequences) == len(validator.EXPECTED_MATRIX):
            raise SystemExit("run is already complete")
        for slot in validator.EXPECTED_MATRIX:
            if slot.sequence in accepted_sequences:
                continue
            prior = attempts_by_sequence.get(slot.sequence, [])
            if len(prior) > 1 or (prior and prior[-1].get("accepted") is not False):
                raise SystemExit(f"sequence {slot.sequence} has unsafe resume history")
            previous_mask = accepted_masks_by_sequence.get(slot.sequence - 1)
            if slot.sequence > 1 and previous_mask is None:
                raise SystemExit(f"sequence {slot.sequence} lacks an accepted predecessor")
            if prior:
                classification = classify_manifest_capture(prior[-1])
                method = select_recovery_method(
                    classification=classification,
                    previous_accepted_mask=previous_mask,
                    requested_mask=slot.mask,
                )
                if method is None:
                    raise SystemExit(
                        f"sequence {slot.sequence} cannot resume: {classification} "
                        "is not eligible for automatic recovery in this transition"
                    )
            break
        for name in ("bw.txt", "restore.txt"):
            source = run_dir / name
            backup = run_dir / f"{source.stem}-before-resume{source.suffix}"
            if source.exists():
                if backup.exists():
                    raise SystemExit(f"resume backup already exists: {backup}")
                os.replace(source, backup)
        with (run_dir / "run.md").open("a", encoding="utf-8") as stream:
            stream.write(f"Resumed after host stale-buffer classification fix: {utc_now()}\n")
    else:
        if run_dir.exists():
            raise SystemExit(f"run directory already exists: {run_dir}")
        run_dir.mkdir(parents=True)
        os.chmod(run_dir, 0o700)
        manifest.touch(mode=0o600)
        (run_dir / "run.md").write_text(
            "# Approved G3 IQ run\n\n"
            "Approval: 38-snapshot receive-only IQ run, including mask 0x0c and restore.\n\n"
            f"Started: {utc_now()}\nG3 transport: {args.g3_transport}\nV1 transport: {args.v1_transport}\n",
            encoding="utf-8",
        )

    remote_dir = f"/data/local/tmp/{args.run_id}"
    bw_set = False
    restored = False
    failure: Exception | None = None
    try:
        require_identity(args.g3_transport, args.v1_transport)
        adb(args.g3_transport, f"test ! -e '{remote_dir}' && mkdir '{remote_dir}' && chmod 700 '{remote_dir}'")
        bw_status = adb(args.g3_transport, f"{CTL} bw 5")
        (run_dir / "bw.txt").write_text(bw_status + "\n", encoding="utf-8")
        if "BW code=5 status=0x00000000" not in bw_status:
            raise RuntimeError(f"bw validation failed: {bw_status}")
        bw_set = True

        for slot in validator.EXPECTED_MATRIX:
            if slot.sequence in accepted_sequences:
                continue
            prior = attempts_by_sequence.get(slot.sequence, [])
            if len(prior) > 1 or (prior and prior[-1].get("accepted") is not False):
                raise RuntimeError(f"sequence {slot.sequence} has unsafe resume history")
            attempt = 2 if prior else 1
            previous_mask = accepted_masks_by_sequence.get(slot.sequence - 1)
            if slot.sequence > 1 and previous_mask is None:
                raise RuntimeError(f"sequence {slot.sequence} lacks an accepted predecessor")
            print(
                f"[{slot.sequence:02d}/38] {slot.phase} nf=0x{slot.nf:03x} "
                f"mask=0x{slot.mask:02x} attempt={attempt}",
                flush=True,
            )
            recovery: dict[str, object] | None = None
            if attempt == 2:
                classification = classify_manifest_capture(prior[-1])
                method = select_recovery_method(
                    classification=classification,
                    previous_accepted_mask=previous_mask,
                    requested_mask=slot.mask,
                )
                if method != "away-back-tune":
                    raise RuntimeError(
                        f"sequence {slot.sequence} recovery is not eligible: {classification}"
                    )
                recovery = _recover_tune(args.g3_transport, slot)
            accepted, recoverable, reason = capture_attempt(
                slot=slot,
                attempt=attempt,
                run_id=args.run_id,
                run_dir=run_dir,
                remote_dir=remote_dir,
                g3_transport=args.g3_transport,
                v1_transport=args.v1_transport,
                seen_hashes=seen_hashes,
                previous_accepted_mask=previous_mask,
                recovery=recovery,
            )
            if accepted:
                accepted_sequences.add(slot.sequence)
                accepted_masks_by_sequence[slot.sequence] = slot.mask
                continue
            if attempt != 1 or not recoverable:
                raise RuntimeError(f"sequence {slot.sequence} rejected: {reason}")
            recovery = _recover_tune(args.g3_transport, slot)
            accepted, _, reason = capture_attempt(
                slot=slot,
                attempt=2,
                run_id=args.run_id,
                run_dir=run_dir,
                remote_dir=remote_dir,
                g3_transport=args.g3_transport,
                v1_transport=args.v1_transport,
                seen_hashes=seen_hashes,
                previous_accepted_mask=previous_mask,
                recovery=recovery,
            )
            if not accepted:
                raise RuntimeError(f"sequence {slot.sequence} recovery failed: {reason}")
            accepted_sequences.add(slot.sequence)
            accepted_masks_by_sequence[slot.sequence] = slot.mask
    except Exception as exc:
        failure = exc
    finally:
        if bw_set:
            try:
                restore = adb(args.g3_transport, f"{CTL} restore")
                (run_dir / "restore.txt").write_text(restore + "\n", encoding="utf-8")
                restored = "RESTORE_DIGITAL status=0x00000000 scan_bw=0x00040a00" in restore
                if not restored and failure is None:
                    failure = RuntimeError(f"restore validation failed: {restore}")
            except Exception as exc:
                if failure is None:
                    failure = exc
        try:
            remaining = adb(args.g3_transport, f"find '{remote_dir}' -mindepth 1 -maxdepth 1 -print 2>/dev/null")
            if remaining:
                if failure is None:
                    failure = RuntimeError(f"remote files remain: {remaining}")
            else:
                adb(args.g3_transport, f"rmdir '{remote_dir}'")
        except Exception as exc:
            if failure is None:
                failure = exc
        with (run_dir / "run.md").open("a", encoding="utf-8") as stream:
            stream.write(f"Completed: {utc_now()}\nRestored: {restored}\n")
            if failure:
                stream.write(f"Failure: {failure}\n")
    if failure:
        print(f"ERROR: {failure}", file=sys.stderr)
        print(f"partial run: {run_dir}", file=sys.stderr)
        return 1
    result = validator.validate_run(run_dir)
    print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    return 0 if result.valid else 2


if __name__ == "__main__":
    raise SystemExit(main())
