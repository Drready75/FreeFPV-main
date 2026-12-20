"""Record a single receive channel of an independent SoapySDR recorder at 30.72 MS/s."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path

import numpy as np

from lab.v1lab.lte import FS


def record(api, radio, directory: Path, center_hz: float, duration_ms: int, gain_db: float | None) -> dict:
    if not math.isfinite(center_hz) or center_hz <= 0 or duration_ms <= 0:
        raise ValueError('frequency and duration must be positive')
    if gain_db is not None and not math.isfinite(gain_db):
        raise ValueError('gain must be finite')
    directory.mkdir()  # One run per directory. Do not reuse incomplete recordings.
    rx = api.SOAPY_SDR_RX
    radio.setSampleRate(rx, 0, FS)
    actual_rate = radio.getSampleRate(rx, 0)
    if not math.isclose(actual_rate, FS, rel_tol=1e-7):
        raise ValueError(f'recorder returned {actual_rate} samples/s, expected {FS}')
    radio.setFrequency(rx, 0, center_hz)
    if gain_db is not None:
        radio.setGain(rx, 0, gain_db)
    actual_center = radio.getFrequency(rx, 0)
    target = round(duration_ms * actual_rate / 1000)
    stored = blocks = timed = 0
    origin_ns = origin_sample = None
    stream = radio.setupStream(rx, api.SOAPY_SDR_CS16, [0])
    partial = directory / 'vista.partial'
    started = datetime.now(timezone.utc).isoformat()
    try:
        length = radio.getStreamMTU(stream)
        if length <= 0:
            raise RuntimeError('recorder returned an invalid stream MTU')
        buffer = np.empty((length, 2), dtype=np.int16)
        with partial.open('xb') as output:
            status = radio.activateStream(stream)
            if status != 0:
                raise RuntimeError(f'recorder failed to start: {status}')
            try:
                while stored < target:
                    count = min(length, target - stored)
                    result = radio.readStream(stream, [buffer], count, timeoutUs=1_000_000)
                    if not 0 < result.ret <= count or result.flags & api.SOAPY_SDR_END_ABRUPT:
                        raise RuntimeError(f'incomplete receive stream at sample {stored}: status={result.ret}, flags={result.flags}')
                    if result.flags & api.SOAPY_SDR_HAS_TIME:
                        if origin_ns is None:
                            origin_ns, origin_sample = result.timeNs, stored
                        elapsed = (result.timeNs - origin_ns) * actual_rate / 1e9
                        if abs(elapsed - (stored - origin_sample)) >= 0.5:
                            raise RuntimeError(f'hardware timestamp discontinuity at sample {stored}')
                        timed += 1
                    output.write(buffer[:result.ret].astype('<i2', copy=False).tobytes())
                    stored += result.ret
                    blocks += 1
            finally:
                radio.deactivateStream(stream)
    finally:
        radio.closeStream(stream)
    verified = timed == blocks and timed >= 2
    report = dict(samples=stored, sample_rate_hz=actual_rate, center_hz=actual_center,
                  read_blocks=blocks, timestamped_blocks=timed, timestamp_grid_verified=verified,
                  first_hardware_timestamp_ns=origin_ns, first_timestamped_sample=origin_sample,
                  host_start_utc=started, host_end_utc=datetime.now(timezone.utc).isoformat())
    meta = {'global': {'core:datatype': 'ci16_le', 'core:sample_rate': actual_rate,
                       'core:version': '1.2.0', 'core:recorder': 'SoapySDR / record_vista_iq'},
            'captures': [{'core:sample_start': 0, 'core:frequency': actual_center}], 'annotations': []}
    partial.rename(directory / 'vista.sigmf-data')
    (directory / 'capture.json').write_text(json.dumps(report, indent=2) + '\n')
    (directory / 'vista.sigmf-meta').write_text(json.dumps(meta, indent=2) + '\n')
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='new capture directory under an existing parent')
    parser.add_argument('--device', required=True, help='SoapySDR device arguments for the independent recorder')
    parser.add_argument('--center-hz', type=float, required=True, help='center frequency from the active link')
    parser.add_argument('--duration-ms', type=int, default=100)
    parser.add_argument('--gain-db', type=float)
    args = parser.parse_args()
    try:
        import SoapySDR
    except ImportError:
        parser.exit(1, 'SoapySDR Python bindings and a driver for the external recorder are required.\n')
    radio = SoapySDR.Device(args.device)
    print(json.dumps(record(SoapySDR, radio, args.directory, args.center_hz, args.duration_ms, args.gain_db)))


if __name__ == '__main__':
    main()
