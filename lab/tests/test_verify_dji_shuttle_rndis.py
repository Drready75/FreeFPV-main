"""Focused regression checks for the offline dji_shuttle RNDIS verifier."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_dji_shuttle_rndis", ROOT / "tools" / "verify_dji_shuttle_rndis.py"
)
assert SPEC is not None and SPEC.loader is not None
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


def test_static_rndis_path_matches_archived_ap_and_cp_artifacts():
    result = VERIFIER.verify(
        ROOT / "work/vista-live/system/bin/dji_shuttle",
        ROOT / "work/fw/cp_RTOS.bin",
    )

    assert result["ap"]["socket"] == {
        "family": "AF_INET",
        "type": "SOCK_DGRAM",
        "protocol": 0,
    }
    assert result["ap"]["destination"] == {
        "ip": "192.168.42.105",
        "port": 8080,
    }
    assert result["ap"]["source_commands"] == {"start": 106, "stop": 107}
    assert result["ap"]["local_consumer_messages"] == {"attach": 0, "detach": 1}
    assert result["cp"]["task"] == 203
    assert result["cp"]["dmi_channel"] == 43
    assert result["cp"]["gnd_rndis_source_commands"]["signals"] == [0x518E, 0x518F]
    assert result["cp"]["uav_dump_commands"]["signals"] == [0x518C, 0x518D]


def test_recovered_usb_function_ranges_are_contiguous():
    ranges = VERIFIER.USB_FUNCTIONS
    ordered = [
        "consumer_prepare",
        "check_connection",
        "detect_host",
        "host_detect_task",
        "annex_b_sps_predicate",
        "consume_packet",
        "vt_init",
    ]
    for left, right in zip(ordered, ordered[1:]):
        assert ranges[left][1] == ranges[right][0]


def test_normal_clear_packetizer_metadata():
    pytest.importorskip('unicorn')
    from lab.scripts.verify_pigeon_liveview_metadata import verify_metadata

    report = verify_metadata()
    cases = report['cases']
    assert cases['one_input']['local_prefix_first_two_bytes'] != cases['different_mac_low_byte']['local_prefix_first_two_bytes']
    assert cases['one_input']['send_sha256'] == cases['different_mac_low_byte']['send_sha256']
    assert cases['split_after_first']['callback_lengths'] != cases['split_after_second']['callback_lengths']
    assert cases['split_after_first']['send_sha256'] == cases['split_after_second']['send_sha256']
    assert cases['one_input']['send_bytes'] == cases['three_inputs']['send_bytes'] == 48
