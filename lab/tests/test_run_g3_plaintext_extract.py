"""Offline tests for the bounded G3 plaintext extraction wrapper."""
from __future__ import annotations

import hashlib

import pytest

from tools import imah_metadata_inventory as imah
from tools import run_g3_plaintext_extract as extract


def metadata(name: str, chunks: tuple[tuple[str, int, bytes], ...]) -> imah.ImageMetadata:
    records = tuple(
        imah.ChunkMetadata(chunk_id, 0, len(data), 0, address)
        for chunk_id, address, data in chunks
    )
    return imah.ImageMetadata(
        f"{name}.img",
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        name,
        "TBLD",
        0,
        0,
        0,
        imah.plaintext_checksum(data for _, _, data in chunks),
        records,
    )


def test_region_arguments_are_derived_from_verified_metadata():
    l1c = metadata(
        "l1c",
        (("BLLK", 0x71000000, b"ABCD"), ("L1C2", 0x73018000, b"EFGH")),
    )
    dsp = metadata("dsp", (("BLLK", 0x73200000, b"IJKL"),))
    assert extract.region_arguments({"l1c": l1c, "dsp": dsp}) == [
        "--region",
        "l1c_BLLK:0x71000000:0x4",
        "--region",
        "l1c_L1C2:0x73018000:0x4",
        "--region",
        "dsp_BLLK:0x73200000:0x4",
    ]


def test_cp_region_arguments_use_current_header_addresses():
    cp = metadata(
        "cp",
        (("BLLK", 0x70000000, b"ABCD"), ("CP2", 0x733CA000, b"EFGH")),
    )
    assert extract.region_arguments({"cp": cp}, ("cp",)) == [
        "--region",
        "cp_BLLK:0x70000000:0x4",
        "--region",
        "cp_CP2:0x733ca000:0x4",
    ]


def test_output_verification_checks_size_hash_and_plaintext_checksum(tmp_path):
    chunks = (("BLLK", 0x71000000, b"ABCD"), ("L1C2", 0x73018000, b"EFGH"))
    l1c = metadata("l1c", chunks)
    dsp_chunks = (("BLLK", 0x73200000, b"IJKL"),)
    dsp = metadata("dsp", dsp_chunks)
    for image_name, image_chunks in (("l1c", chunks), ("dsp", dsp_chunks)):
        for chunk_id, _, data in image_chunks:
            (tmp_path / f"{image_name}_{chunk_id}.bin").write_bytes(data)
    manifest = extract.verify_outputs(tmp_path, {"l1c": l1c, "dsp": dsp})
    l1c_record = manifest["images"]["l1c"]
    assert l1c_record["plaintext_checksum"] == f"0x{l1c.plaintext_checksum:08x}"
    assert l1c_record["chunks"][0]["sha256"] == hashlib.sha256(b"ABCD").hexdigest()


def test_output_verification_rejects_wrong_plaintext(tmp_path):
    l1c = metadata("l1c", (("BLLK", 0x71000000, b"ABCD"),))
    dsp = metadata("dsp", (("BLLK", 0x73200000, b"EFGH"),))
    (tmp_path / "l1c_BLLK.bin").write_bytes(b"WXYZ")
    (tmp_path / "dsp_BLLK.bin").write_bytes(b"EFGH")
    with pytest.raises(extract.ExtractError, match="plaintext checksum"):
        extract.verify_outputs(tmp_path, {"l1c": l1c, "dsp": dsp})
