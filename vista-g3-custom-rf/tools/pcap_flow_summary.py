#!/usr/bin/env python3
"""Summarize classic PCAP network flows without reading packet payloads.

The parser reads only the link, IP, and TCP/UDP headers needed to identify a
flow.  It seeks over the remainder of every captured packet, so it neither
prints nor inspects application payload bytes.  This is intended for the
first pass over a potentially sensitive capture from a Pigeon ``dmi_data_ip``
interface.

Supported capture formats:
* classic PCAP (microsecond or nanosecond timestamps)
* Ethernet, Linux cooked v1/v2, raw IP, and loopback link types

PCAPNG is deliberately rejected.  Convert it to classic PCAP before using this
utility, rather than guessing at its block layout.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import struct
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator

# libpcap link-layer identifiers used by tcpdump on common point-to-point paths.
DLT_NULL = 0
DLT_EN10MB = 1
DLT_RAW = 12
DLT_LINUX_SLL = 113
DLT_LINUX_SLL2 = 276

LINK_NAMES = {
    DLT_NULL: "loopback/null",
    DLT_EN10MB: "ethernet",
    DLT_RAW: "raw-ip",
    DLT_LINUX_SLL: "linux-cooked-v1",
    DLT_LINUX_SLL2: "linux-cooked-v2",
}

PCAP_MAGICS: dict[bytes, tuple[str, int]] = {
    b"\xd4\xc3\xb2\xa1": ("<", 1_000_000),
    b"\xa1\xb2\xc3\xd4": (">", 1_000_000),
    b"\x4d\x3c\xb2\xa1": ("<", 1_000_000_000),
    b"\xa1\xb2\x3c\x4d": (">", 1_000_000_000),
}

VLAN_ETHERTYPES = {0x8100, 0x88A8, 0x9100}
IPV4_ETHERTYPE = 0x0800
IPV6_ETHERTYPE = 0x86DD
TRANSPORT_NAMES = {6: "TCP", 17: "UDP", 1: "ICMP", 58: "ICMPv6"}


class PcapError(ValueError):
    """Raised when a capture cannot be parsed safely."""


class HeaderTruncated(PcapError):
    """Raised when a packet does not contain a complete protocol header."""

    def __init__(self, layer: str):
        self.layer = layer
        super().__init__(f"truncated {layer} header")


@dataclass(frozen=True, order=True)
class FlowKey:
    network: str
    transport: str
    source: str
    destination: str


@dataclass
class FlowStats:
    packets: int = 0
    captured_bytes: int = 0
    wire_bytes: int = 0
    first_timestamp: float | None = None
    last_timestamp: float | None = None

    def add(self, *, captured_bytes: int, wire_bytes: int, timestamp: float) -> None:
        self.packets += 1
        self.captured_bytes += captured_bytes
        self.wire_bytes += wire_bytes
        if self.first_timestamp is None or timestamp < self.first_timestamp:
            self.first_timestamp = timestamp
        if self.last_timestamp is None or timestamp > self.last_timestamp:
            self.last_timestamp = timestamp


@dataclass
class CaptureSummary:
    capture_name: str
    link_type: int
    snaplen: int
    packets: int = 0
    decoded_packets: int = 0
    flows: dict[FlowKey, FlowStats] = field(default_factory=dict)
    skipped: Counter[str] = field(default_factory=Counter)


class PacketHeaderReader:
    """Read only protocol-header bytes from one PCAP record.

    ``skip_remaining`` advances over application payload without copying it into
    memory.  All decoding helpers must use this reader rather than the source
    file directly.
    """

    def __init__(self, source: BinaryIO, captured_length: int, record_end: int):
        self._source = source
        self._remaining = captured_length
        self._record_end = record_end

    def take(self, size: int, layer: str) -> bytes:
        if size < 0 or size > self._remaining:
            raise HeaderTruncated(layer)
        data = self._source.read(size)
        if len(data) != size:
            raise PcapError("capture ended inside a packet record")
        self._remaining -= size
        return data

    def skip_remaining(self) -> None:
        if self._remaining:
            self._source.seek(self._remaining, os.SEEK_CUR)
            self._remaining = 0
        if self._source.tell() != self._record_end:
            raise PcapError("packet record boundary mismatch")


def _endpoint(address: str, port: int | None) -> str:
    if port is None:
        return address
    if ":" in address:
        return f"[{address}]:{port}"
    return f"{address}:{port}"


def _ether_type(
    reader: PacketHeaderReader, link_type: int
) -> tuple[int | None, int | None, int | None]:
    """Return an Ethernet type, IP version, and any already-read IP byte."""
    if link_type == DLT_EN10MB:
        header = reader.take(14, "ethernet")
        ether_type = struct.unpack("!H", header[12:14])[0]
        while ether_type in VLAN_ETHERTYPES:
            vlan = reader.take(4, "vlan")
            ether_type = struct.unpack("!H", vlan[2:4])[0]
        return ether_type, None, None

    if link_type == DLT_LINUX_SLL:
        header = reader.take(16, "linux-cooked-v1")
        return struct.unpack("!H", header[14:16])[0], None, None

    if link_type == DLT_LINUX_SLL2:
        header = reader.take(20, "linux-cooked-v2")
        return struct.unpack("!H", header[0:2])[0], None, None

    if link_type == DLT_RAW:
        first_byte = reader.take(1, "raw-ip-version")[0]
        return None, first_byte >> 4, first_byte

    if link_type == DLT_NULL:
        family = reader.take(4, "loopback-family")
        family_little = struct.unpack("<I", family)[0]
        family_big = struct.unpack(">I", family)[0]
        values = {family_little, family_big}
        if 2 in values:
            return None, 4, None
        # AF_INET6 is 10 on Linux, 24/28/30 on BSD-derived systems.
        if values.intersection({10, 24, 28, 30}):
            return None, 6, None
        return None, None, None

    return None, None, None


def _parse_transport(
    reader: PacketHeaderReader,
    *,
    network: str,
    protocol: int,
    source: str,
    destination: str,
) -> FlowKey:
    transport = TRANSPORT_NAMES.get(protocol, f"IP-{protocol}")
    if protocol in (6, 17):
        ports = reader.take(4, transport.lower())
        source_port, destination_port = struct.unpack("!HH", ports)
        return FlowKey(
            network,
            transport,
            _endpoint(source, source_port),
            _endpoint(destination, destination_port),
        )
    return FlowKey(network, transport, source, destination)


def _parse_ipv4(reader: PacketHeaderReader, first_byte: int) -> FlowKey:
    header = bytes((first_byte,)) + reader.take(19, "ipv4")
    if header[0] >> 4 != 4:
        raise PcapError("invalid IPv4 version")
    header_length = (header[0] & 0x0F) * 4
    if header_length < 20:
        raise PcapError("invalid IPv4 header length")
    if header_length > 20:
        reader.take(header_length - 20, "ipv4-options")
    return _parse_transport(
        reader,
        network="IPv4",
        protocol=header[9],
        source=str(ipaddress.IPv4Address(header[12:16])),
        destination=str(ipaddress.IPv4Address(header[16:20])),
    )


def _parse_ipv6(reader: PacketHeaderReader, first_byte: int) -> FlowKey:
    header = bytes((first_byte,)) + reader.take(39, "ipv6")
    if header[0] >> 4 != 6:
        raise PcapError("invalid IPv6 version")
    return _parse_transport(
        reader,
        network="IPv6",
        protocol=header[6],
        source=str(ipaddress.IPv6Address(header[8:24])),
        destination=str(ipaddress.IPv6Address(header[24:40])),
    )


def _decode_packet(reader: PacketHeaderReader, link_type: int) -> tuple[FlowKey | None, str | None]:
    try:
        ether_type, ip_version, first_byte = _ether_type(reader, link_type)
        if ether_type == IPV4_ETHERTYPE:
            ip_version = 4
        elif ether_type == IPV6_ETHERTYPE:
            ip_version = 6
        elif ether_type is not None:
            return None, f"non-ip-ethertype-0x{ether_type:04x}"

        if ip_version == 4:
            if first_byte is None:
                first_byte = reader.take(1, "ipv4-version")[0]
            return _parse_ipv4(reader, first_byte), None
        if ip_version == 6:
            if first_byte is None:
                first_byte = reader.take(1, "ipv6-version")[0]
            return _parse_ipv6(reader, first_byte), None
        if link_type not in LINK_NAMES:
            return None, f"unsupported-linktype-{link_type}"
        return None, "unrecognized-network-layer"
    except HeaderTruncated as exc:
        return None, f"truncated-{exc.layer}"


def _read_global_header(source: BinaryIO) -> tuple[str, int, int, int]:
    magic = source.read(4)
    try:
        byte_order, timestamp_scale = PCAP_MAGICS[magic]
    except KeyError as exc:
        if magic == b"\x0a\x0d\x0d\x0a":
            raise PcapError("PCAPNG is unsupported; convert it to classic PCAP first") from exc
        raise PcapError("not a supported classic PCAP file") from exc

    remainder = source.read(20)
    if len(remainder) != 20:
        raise PcapError("truncated PCAP global header")
    version_major, version_minor, _timezone, _sigfigs, snaplen, link_type = struct.unpack(
        f"{byte_order}HHiIII", remainder
    )
    if (version_major, version_minor) != (2, 4):
        raise PcapError(f"unsupported PCAP version {version_major}.{version_minor}")
    return byte_order, timestamp_scale, snaplen, link_type


def _packet_records(
    source: BinaryIO,
    *,
    byte_order: str,
    timestamp_scale: int,
    file_size: int,
    max_packets: int | None,
) -> Iterator[tuple[float, int, int, PacketHeaderReader]]:
    records = 0
    while max_packets is None or records < max_packets:
        record_header = source.read(16)
        if not record_header:
            return
        if len(record_header) != 16:
            raise PcapError("truncated PCAP packet header")
        seconds, fraction, captured_length, wire_length = struct.unpack(
            f"{byte_order}IIII", record_header
        )
        packet_start = source.tell()
        packet_end = packet_start + captured_length
        if packet_end > file_size:
            raise PcapError("PCAP packet length extends beyond end of file")
        timestamp = seconds + fraction / timestamp_scale
        yield timestamp, captured_length, wire_length, PacketHeaderReader(
            source, captured_length, packet_end
        )
        records += 1


def summarize(path: Path, *, max_packets: int | None = None) -> CaptureSummary:
    """Return header-only flow statistics for a classic PCAP file."""
    if max_packets is not None and max_packets <= 0:
        raise ValueError("max_packets must be positive")

    file_size = path.stat().st_size
    with path.open("rb") as source:
        byte_order, timestamp_scale, snaplen, link_type = _read_global_header(source)
        summary = CaptureSummary(path.name, link_type, snaplen)
        for timestamp, captured_length, wire_length, reader in _packet_records(
            source,
            byte_order=byte_order,
            timestamp_scale=timestamp_scale,
            file_size=file_size,
            max_packets=max_packets,
        ):
            summary.packets += 1
            try:
                flow, skipped_reason = _decode_packet(reader, link_type)
            finally:
                # This is the privacy boundary: application data is never read.
                reader.skip_remaining()
            if flow is None:
                summary.skipped[skipped_reason or "unclassified"] += 1
                continue
            summary.decoded_packets += 1
            summary.flows.setdefault(flow, FlowStats()).add(
                captured_bytes=captured_length,
                wire_bytes=wire_length,
                timestamp=timestamp,
            )
    return summary


def summary_dict(summary: CaptureSummary) -> dict[str, object]:
    flows = []
    for key in sorted(summary.flows):
        stats = summary.flows[key]
        flows.append(
            {
                **asdict(key),
                "packets": stats.packets,
                "captured_bytes": stats.captured_bytes,
                "wire_bytes": stats.wire_bytes,
                "first_timestamp": stats.first_timestamp,
                "last_timestamp": stats.last_timestamp,
            }
        )
    return {
        "capture": summary.capture_name,
        "link_type": summary.link_type,
        "link_name": LINK_NAMES.get(summary.link_type, "unknown"),
        "snaplen": summary.snaplen,
        "packets": summary.packets,
        "decoded_packets": summary.decoded_packets,
        "skipped": dict(sorted(summary.skipped.items())),
        "flows": flows,
    }


def render_text(summary: CaptureSummary) -> str:
    """Render metadata only.  This function intentionally has no payload input."""
    lines = [
        f"capture: {summary.capture_name}",
        f"link: {summary.link_type} ({LINK_NAMES.get(summary.link_type, 'unknown')})",
        f"snaplen: {summary.snaplen}",
        f"packets: {summary.packets}; decoded IP flows: {summary.decoded_packets}",
    ]
    if summary.flows:
        lines.append("flows (headers only):")
        for key in sorted(summary.flows):
            stats = summary.flows[key]
            lines.append(
                f"  {key.network:<4} {key.transport:<7} {key.source} -> {key.destination} "
                f"packets={stats.packets} captured={stats.captured_bytes}B wire={stats.wire_bytes}B"
            )
    if summary.skipped:
        skipped = ", ".join(f"{reason}={count}" for reason, count in sorted(summary.skipped.items()))
        lines.append(f"unclassified/truncated records: {skipped}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("capture", type=Path, help="classic PCAP file to summarize")
    parser.add_argument(
        "--max-packets",
        type=int,
        help="stop after this many records; useful for a bounded first pass",
    )
    parser.add_argument("--json", action="store_true", help="emit metadata-only JSON")
    args = parser.parse_args(argv)

    try:
        summary = summarize(args.capture, max_packets=args.max_packets)
    except (OSError, PcapError, ValueError) as exc:
        print(f"pcap_flow_summary: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary_dict(summary), indent=2, sort_keys=True))
    else:
        print(render_text(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
