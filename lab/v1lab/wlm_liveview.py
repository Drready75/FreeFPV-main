"""Parse the 16-byte G3 libwlm liveview packet header.

The layout, fixed magic, CRC, and packet-length semantics are recovered from
stock ``libwlm_liveview.so``. ``pkt_len`` includes this header.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

HEADER_BYTES = 16
MAGIC_6D = 0x6D
MAX_PACKET_BYTES = 0x80000


def crc8_maxim(data: bytes | bytearray | memoryview) -> int:
    """CRC-8/MAXIM-DOW used over liveview header bytes 0..14."""
    crc = 0
    for byte in memoryview(data):
        crc ^= int(byte)
        for _ in range(8):
            crc = ((crc >> 1) ^ 0x8C) if crc & 1 else crc >> 1
    return crc


@dataclass(frozen=True)
class WlmLiveviewHeader:
    magic: int
    is_i: int
    video_chan: int
    video_fmt: int
    clear_cache: int
    bool_use_sdr: int
    bool_use_lte: int
    frm_idx: int
    pkt_len: int
    ssfn: int
    video_fps: int
    frm_end: int
    slice_idx: int
    pkt_enable: int
    slice_end: int
    is_last: int
    pkt_idx: int
    frm_len_kb: int
    reserved: int
    hdr_crc: int

    @classmethod
    def from_bytes(cls, data: bytes | bytearray | memoryview) -> "WlmLiveviewHeader":
        view = memoryview(data)
        if len(view) < HEADER_BYTES:
            raise ValueError(f"WLM liveview header needs {HEADER_BYTES} bytes, got {len(view)}")
        flags = int(view[1])
        length_ssfn = int.from_bytes(view[6:10], "little")
        frame_flags = int.from_bytes(view[11:15], "little")
        return cls(
            magic=int(view[0]),
            is_i=flags & 1,
            video_chan=(flags >> 1) & 0x3,
            video_fmt=(flags >> 3) & 0x3,
            clear_cache=(flags >> 5) & 1,
            bool_use_sdr=(flags >> 6) & 1,
            bool_use_lte=(flags >> 7) & 1,
            frm_idx=int.from_bytes(view[2:6], "little"),
            pkt_len=length_ssfn & 0xFFFFF,
            ssfn=(length_ssfn >> 20) & 0xFFF,
            video_fps=int(view[10]),
            frm_end=frame_flags & 1,
            slice_idx=(frame_flags >> 1) & 0x1F,
            pkt_enable=(frame_flags >> 6) & 1,
            slice_end=(frame_flags >> 7) & 1,
            is_last=(frame_flags >> 8) & 1,
            pkt_idx=(frame_flags >> 9) & 0x7F,
            frm_len_kb=(frame_flags >> 16) & 0x3FF,
            reserved=(frame_flags >> 26) & 0x3F,
            hdr_crc=int(view[15]),
        )

    def to_bytes(self) -> bytes:
        values = asdict(self)
        byte_fields = (
            "magic", "is_i", "video_chan", "video_fmt", "clear_cache",
            "bool_use_sdr", "bool_use_lte", "video_fps", "frm_end",
            "slice_idx", "pkt_enable", "slice_end", "is_last", "pkt_idx",
            "hdr_crc",
        )
        for name in byte_fields:
            if values[name] < 0:
                raise ValueError(f"{name} must be non-negative")
        limits = {
            "magic": 0xFF,
            "is_i": 1,
            "video_chan": 3,
            "video_fmt": 3,
            "clear_cache": 1,
            "bool_use_sdr": 1,
            "bool_use_lte": 1,
            "frm_idx": 0xFFFFFFFF,
            "pkt_len": 0xFFFFF,
            "ssfn": 0xFFF,
            "video_fps": 0xFF,
            "frm_end": 1,
            "slice_idx": 0x1F,
            "pkt_enable": 1,
            "slice_end": 1,
            "is_last": 1,
            "pkt_idx": 0x7F,
            "frm_len_kb": 0x3FF,
            "reserved": 0x3F,
            "hdr_crc": 0xFF,
        }
        for name, limit in limits.items():
            if not 0 <= values[name] <= limit:
                raise ValueError(f"{name} does not fit its recovered field")

        flags = (
            self.is_i
            | (self.video_chan << 1)
            | (self.video_fmt << 3)
            | (self.clear_cache << 5)
            | (self.bool_use_sdr << 6)
            | (self.bool_use_lte << 7)
        )
        length_ssfn = self.pkt_len | (self.ssfn << 20)
        frame_flags = (
            self.frm_end
            | (self.slice_idx << 1)
            | (self.pkt_enable << 6)
            | (self.slice_end << 7)
            | (self.is_last << 8)
            | (self.pkt_idx << 9)
            | (self.frm_len_kb << 16)
            | (self.reserved << 26)
        )
        output = bytearray(HEADER_BYTES)
        output[0] = self.magic
        output[1] = flags
        output[2:6] = self.frm_idx.to_bytes(4, "little")
        output[6:10] = length_ssfn.to_bytes(4, "little")
        output[10] = self.video_fps
        output[11:15] = frame_flags.to_bytes(4, "little")
        output[15] = self.hdr_crc
        return bytes(output)

    def as_dict(self) -> dict[str, int]:
        return asdict(self)

    def header_crc_valid(self) -> bool:
        return self.hdr_crc == crc8_maxim(self.to_bytes()[:15])

    def payload_length(self) -> int:
        if self.pkt_len < HEADER_BYTES:
            raise ValueError("pkt_len is shorter than the recovered header")
        return self.pkt_len - HEADER_BYTES

    def plausibility_errors(self, max_packet_bytes: int = MAX_PACKET_BYTES) -> tuple[str, ...]:
        """Return violations of the recovered stock 6D header contract."""
        errors = []
        if self.magic != MAGIC_6D:
            errors.append("magic is not 0x6d")
        if self.pkt_len < HEADER_BYTES + 1:
            errors.append("pkt_len is shorter than header plus payload")
        if self.pkt_len > max_packet_bytes:
            errors.append(f"pkt_len exceeds {max_packet_bytes}")
        if self.reserved != 0:
            errors.append("reserved bits are nonzero")
        if not self.header_crc_valid():
            errors.append("header CRC-8/MAXIM is invalid")
        return tuple(errors)
