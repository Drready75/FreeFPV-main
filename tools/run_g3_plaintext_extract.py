#!/usr/bin/env python3
"""Run a pinned, volatile G3 plaintext RAM extraction.

The default scope extracts L1C/DSP. The separately selected CP scope extracts
only current CP/CP2 after L1C/DSP analysis proves that the bulk product bypasses
the compact L1C completion message. Both scopes exclude AP staging, the LK
no-jump patch, SCP, NVRAM, calibration, arbitrary regions, and arbitrary
fastboot partition names. The wrapper verifies current stock image hashes and
each IM*H plaintext checksum.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import imah_metadata_inventory as imah  # noqa: E402

PUBLIC_DUMPER = ROOT / "ref/AnalG3N/sdr/sparrow2_lk_dump.py"
DIE_PROBE = ROOT / "ref/AnalG3N/installer/payload/die_probe"
FW_DIR = ROOT / "work/g3-sparrow2-fw1600-za530_pro-20261210T183728Z"
REMOTE_DIR = "/data/local/tmp/odji/plaintext-extract"
REMOTE_PROBE = REMOTE_DIR + "/die_probe"
EXECUTE_TOKEN = "I_UNDERSTAND_VOLATILE_RADIO_RESET"
SCOPES = {
    "l1c-dsp": ("l1c", "dsp"),
    "cp": ("cp",),
}
STAGE_PARTITIONS = {
    "l1c": "modem-sparrow-l1c",
    "dsp": "modem-sparrow-dsp",
    "cp": "modem-sparrow-cp",
}
EXPECTED_PUBLIC_DUMPER_SHA256 = "77dc165c35c7fdc7d09a6d236319b0f122c7ff4f5e2d866728fcd429960205cb"
EXPECTED_DIE_PROBE_SHA256 = "2efb79d150ca12f70d96a2aa5f2d5a2662a1956017b5363c2432295593066b4e"
EXPECTED_DEVICE_IMAGES = {
    "bootarea.img": "8c5e2f92422048608d252144e904bd78b983310b84f25603c0ad90fcc5c5a52f",
    "l1c.img": "05563b6cd1182ba8de79f97278272a103858119b9c2238e80c63940b12bc8cc6",
    "dsp.img": "aa2d3781522eb835da6811bd644336a9396488f45b0b89761bb9f586c0301a56",
    "cp.img": "2b223dfd407beda9a4139cb07e8621373d51950c5ecea242f018911cb97e9e0b",
}
EXPECTED_CHUNKS = {
    "l1c": (
        ("BLLK", 0x71000000, 313984),
        ("L1C2", 0x73018000, 330104),
    ),
    "dsp": (("BLLK", 0x73200000, 255040),),
    "cp": (
        ("BLLK", 0x70000000, 451728),
        ("CP2", 0x733CA000, 56900),
    ),
}
TRANSPORT_RE = re.compile(r"transport_id:(\d+)")


class ExtractError(RuntimeError):
    pass


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command: list[str], *, timeout: float = 30.0, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=timeout
    )
    if check and result.returncode != 0:
        output = (result.stdout + result.stderr).strip()
        raise ExtractError(f"command failed ({result.returncode}): {' '.join(command)}\n{output}")
    return result


def adb(transport: str, shell_command: str, *, timeout: float = 20.0) -> str:
    result = run(
        ["adb", "-t", transport, "shell", shell_command], timeout=timeout
    )
    return (result.stdout + result.stderr).replace("\r", "").strip()


def detect_single_g3() -> str:
    output = run(["adb", "devices", "-l"]).stdout
    matches = []
    for line in output.splitlines():
        if " device " not in f" {line} " or "product:e3t_zv902" not in line:
            continue
        match = TRANSPORT_RE.search(line)
        if match:
            matches.append(match.group(1))
    if len(matches) != 1:
        raise ExtractError(f"expected exactly one connected e3t_zv902, found {len(matches)}")
    return matches[0]


def verify_local_inputs(
    image_names: tuple[str, ...] = ("l1c", "dsp"),
) -> dict[str, imah.ImageMetadata]:
    expected_files = {
        PUBLIC_DUMPER: EXPECTED_PUBLIC_DUMPER_SHA256,
        DIE_PROBE: EXPECTED_DIE_PROBE_SHA256,
        **{FW_DIR / name: digest for name, digest in EXPECTED_DEVICE_IMAGES.items()},
    }
    for path, expected in expected_files.items():
        if not path.is_file() or path.is_symlink():
            raise ExtractError(f"required regular file is missing: {path}")
        actual = sha256_path(path)
        if actual != expected:
            raise ExtractError(f"hash mismatch for {path}: {actual}")

    metadata = {
        name: imah.parse_metadata(FW_DIR / f"{name}.img") for name in image_names
    }
    for name in image_names:
        expected = EXPECTED_CHUNKS[name]
        actual = tuple(
            (chunk.chunk_id, chunk.address, chunk.size)
            for chunk in metadata[name].chunks
        )
        if actual != expected:
            raise ExtractError(f"unexpected {name} chunk map: {actual!r}")
    return metadata


def verify_device(transport: str) -> None:
    if adb(transport, "getprop ro.product.device") != "e3t_zv902":
        raise ExtractError("G3 transport identity changed")
    if adb(transport, "getprop ro.dji.build.version") != "10.00.67.17":
        raise ExtractError("G3 DJI build is not the pinned fw1600 build")
    for name, expected in EXPECTED_DEVICE_IMAGES.items():
        remote = f"/vendor/modem_firmware/sparrow2/{name}"
        output = adb(transport, f"sha256sum '{remote}'")
        actual = output.split(None, 1)[0] if output else ""
        if actual != expected:
            raise ExtractError(f"device {name} hash mismatch: {actual}")


def region_arguments(
    metadata: dict[str, imah.ImageMetadata],
    image_names: tuple[str, ...] = ("l1c", "dsp"),
) -> list[str]:
    arguments: list[str] = []
    for image_name in image_names:
        for chunk in metadata[image_name].chunks:
            output_name = f"{image_name}_{chunk.chunk_id}"
            arguments += [
                "--region",
                f"{output_name}:0x{chunk.address:x}:0x{chunk.size:x}",
            ]
    return arguments


def verify_outputs(
    outdir: Path,
    metadata: dict[str, imah.ImageMetadata],
    image_names: tuple[str, ...] = ("l1c", "dsp"),
) -> dict[str, object]:
    manifest: dict[str, object] = {"images": {}}
    images = manifest["images"]
    assert isinstance(images, dict)
    for image_name in image_names:
        buffers = []
        chunk_records = []
        for chunk in metadata[image_name].chunks:
            path = outdir / f"{image_name}_{chunk.chunk_id}.bin"
            if not path.is_file() or path.is_symlink():
                raise ExtractError(f"missing plaintext dump {path}")
            if path.stat().st_size != chunk.size:
                raise ExtractError(
                    f"size mismatch for {path}: {path.stat().st_size} != {chunk.size}"
                )
            data = path.read_bytes()
            buffers.append(data)
            chunk_records.append(
                {
                    "id": chunk.chunk_id,
                    "address": f"0x{chunk.address:08x}",
                    "size": chunk.size,
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        checksum = imah.plaintext_checksum(buffers)
        if checksum != metadata[image_name].plaintext_checksum:
            raise ExtractError(
                f"{image_name} plaintext checksum 0x{checksum:08x} != "
                f"0x{metadata[image_name].plaintext_checksum:08x}"
            )
        images[image_name] = {
            "plaintext_checksum": f"0x{checksum:08x}",
            "chunks": chunk_records,
        }
    return manifest


def cleanup_and_restore(transport: str) -> list[str]:
    notes = []
    try:
        adb(transport, "setprop dji.sdrs_agent_service 1", timeout=10.0)
        notes.append("requested stock dji.sdrs_agent_service=1")
    except Exception as exc:
        notes.append(f"stock service restore request failed: {exc}")
    try:
        adb(
            transport,
            f"rm -f '{REMOTE_PROBE}'; rmdir '{REMOTE_DIR}' 2>/dev/null || true",
            timeout=10.0,
        )
        notes.append("removed exact remote extraction tool path")
    except Exception as exc:
        notes.append(f"remote cleanup failed: {exc}")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--execute",
        metavar="TOKEN",
        help=f"required exact token: {EXECUTE_TOKEN}",
    )
    parser.add_argument(
        "--scope",
        choices=tuple(SCOPES),
        default="l1c-dsp",
        help="fixed stock-image scope (default: l1c-dsp)",
    )
    parser.add_argument(
        "--outdir",
        type=Path,
        help="new output directory under repository work/",
    )
    args = parser.parse_args(argv)

    try:
        image_names = SCOPES[args.scope]
        metadata = verify_local_inputs(image_names)
        print("preflight: pinned public dumper, die_probe, and fw1600 images verified")
        for name in image_names:
            for chunk in metadata[name].chunks:
                print(
                    f"  {name}/{chunk.chunk_id}: 0x{chunk.address:08x} "
                    f"size={chunk.size}"
                )
        if args.execute != EXECUTE_TOKEN:
            print("dry run only; no device commands issued")
            return 0

        transport = detect_single_g3()
        verify_device(transport)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        outdir = args.outdir or ROOT / "work" / f"g3-sparrow2-{args.scope}-plaintext-{timestamp}"
        outdir = outdir.resolve()
        work_root = (ROOT / "work").resolve()
        if work_root not in outdir.parents:
            raise ExtractError("output directory must be a new child of repository work/")
        if outdir.exists():
            raise ExtractError(f"output directory already exists: {outdir}")
        outdir.mkdir(parents=True)

        run(["adb", "-t", transport, "shell", f"mkdir -p '{REMOTE_DIR}'"])
        run(["adb", "-t", transport, "push", str(DIE_PROBE), REMOTE_PROBE])
        adb(transport, f"chmod 700 '{REMOTE_PROBE}'")

        stage_args: list[str] = []
        for name in image_names:
            stage_args += [
                "--stage",
                f"{STAGE_PARTITIONS[name]}:/vendor/modem_firmware/sparrow2/{name}.img",
            ]
        command = [
            sys.executable,
            str(PUBLIC_DUMPER),
            "--product",
            "e3t_zv902",
            "--outdir",
            str(outdir),
            "--die-probe",
            REMOTE_PROBE,
            "--stage",
            "modem-pub_key:/vendor/modem_firmware/sparrow2/bootarea.img",
            *stage_args,
            *region_arguments(metadata, image_names),
        ]
        result = run(command, timeout=300.0, check=False)
        (outdir / "extract.log").write_text(
            result.stdout + result.stderr, encoding="utf-8"
        )
        if result.returncode != 0:
            raise ExtractError(f"public dumper failed with status {result.returncode}")

        manifest = verify_outputs(outdir, metadata, image_names)
        manifest.update(
            {
                "target": "e3t_zv902 fw1600 10.00.67.17",
                "public_dumper_sha256": EXPECTED_PUBLIC_DUMPER_SHA256,
                "die_probe_sha256": EXPECTED_DIE_PROBE_SHA256,
                "scope": f"volatile {args.scope} plaintext RAM extraction only",
            }
        )
        (outdir / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        print(f"verified plaintext extraction: {outdir}")
        return 0
    except (OSError, ExtractError, imah.MetadataError, subprocess.TimeoutExpired) as exc:
        print(f"run_g3_plaintext_extract: {exc}", file=sys.stderr)
        return 2
    finally:
        if args.execute == EXECUTE_TOKEN:
            try:
                transport = detect_single_g3()
            except Exception:
                transport = None
            if transport is not None:
                for note in cleanup_and_restore(transport):
                    print(f"cleanup: {note}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
