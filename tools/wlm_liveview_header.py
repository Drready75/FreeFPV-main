#!/usr/bin/env python3
"""Parse one recovered 16-byte G3 libwlm liveview header."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "lab"
if str(LAB) not in sys.path:
    sys.path.insert(0, str(LAB))

from v1lab.wlm_liveview import HEADER_BYTES, WlmLiveviewHeader  # noqa: E402


def integer(value: str) -> int:
    return int(value, 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--offset", type=integer, default=0)
    parser.add_argument("--max-packet-bytes", type=integer, default=0x80000)
    args = parser.parse_args()
    if args.offset < 0:
        parser.error("--offset must be non-negative")
    with args.input.open("rb") as stream:
        stream.seek(args.offset)
        raw = stream.read(HEADER_BYTES)
    try:
        header = WlmLiveviewHeader.from_bytes(raw)
    except ValueError as exc:
        parser.error(str(exc))
    result = {
        "source": str(args.input),
        "offset": args.offset,
        "header_bytes": HEADER_BYTES,
        "fields": header.as_dict(),
        "payload_bytes": header.payload_length() if header.pkt_len >= HEADER_BYTES else None,
        "plausibility_errors": list(header.plausibility_errors(args.max_packet_bytes)),
        "unknowns": [
            "whether this AP-side header is transmitted unchanged over RF",
            "video-format enum values and downstream codec selection",
        ],
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
