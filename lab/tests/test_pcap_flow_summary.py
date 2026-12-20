"""Tests for the payload-avoiding classic-PCAP flow summarizer."""
from __future__ import annotations

import importlib.util
import socket
import struct
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "tools" / "pcap_flow_summary.py"
SPEC = importlib.util.spec_from_file_location("pcap_flow_summary", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
pcap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pcap)


def ipv4_packet(protocol: int, source: str, destination: str, transport: bytes, payload: bytes = b"") -> bytes:
    total_length = 20 + len(transport) + len(payload)
    return (
        bytes((0x45, 0, total_length >> 8, total_length & 0xFF, 0, 0, 0, 0, 64, protocol, 0, 0))
        + socket.inet_aton(source)
        + socket.inet_aton(destination)
        + transport
        + payload
    )


def write_pcap(path: Path, link_type: int, records: list[bytes]) -> None:
    with path.open("wb") as capture:
        capture.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, link_type))
        for index, packet in enumerate(records):
            capture.write(struct.pack("<IIII", 1_700_000_000 + index, 0, len(packet), len(packet)))
            capture.write(packet)


def test_summarizes_raw_udp_without_rendering_payload(tmp_path: Path) -> None:
    payload = b"must-not-appear-in-output"
    udp = struct.pack("!HHHH", 53000, 9000, 8 + len(payload), 0)
    capture = tmp_path / "raw.pcap"
    write_pcap(
        capture,
        pcap.DLT_RAW,
        [ipv4_packet(17, "192.168.41.2", "192.168.41.1", udp, payload)],
    )

    summary = pcap.summarize(capture)
    assert summary.packets == 1
    assert summary.decoded_packets == 1
    flow = next(iter(summary.flows))
    assert flow.network == "IPv4"
    assert flow.transport == "UDP"
    assert flow.source == "192.168.41.2:53000"
    assert flow.destination == "192.168.41.1:9000"
    assert payload.decode() not in pcap.render_text(summary)


def test_summarizes_linux_cooked_tcp(tmp_path: Path) -> None:
    tcp = struct.pack("!HH", 443, 42000)
    linux_cooked = struct.pack("!HHH8sH", 0, 1, 0, b"\0" * 8, 0x0800)
    capture = tmp_path / "sll.pcap"
    write_pcap(
        capture,
        pcap.DLT_LINUX_SLL,
        [linux_cooked + ipv4_packet(6, "192.168.41.1", "192.168.41.2", tcp)],
    )

    summary = pcap.summarize(capture)
    flow = next(iter(summary.flows))
    assert flow.transport == "TCP"
    assert flow.source == "192.168.41.1:443"
    assert flow.destination == "192.168.41.2:42000"


def test_rejects_pcapng_explicitly(tmp_path: Path) -> None:
    capture = tmp_path / "capture.pcapng"
    capture.write_bytes(b"\x0a\x0d\x0d\x0a")
    with pytest.raises(pcap.PcapError, match="PCAPNG"):
        pcap.summarize(capture)
