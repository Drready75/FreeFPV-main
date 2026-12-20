from types import SimpleNamespace

import numpy as np
import pytest

from lab.v1lab.lte import FS
from tools.record_vista_iq import record


class Recorder:
    SOAPY_SDR_RX = 0
    SOAPY_SDR_CS16 = 'CS16'
    SOAPY_SDR_HAS_TIME = 4
    SOAPY_SDR_END_ABRUPT = 8

    def __init__(self, failure=''):
        self.failure = failure
        self.position = 0
        self.closed = False

    def setSampleRate(self, direction, channel, hz):
        assert (direction, channel, hz) == (self.SOAPY_SDR_RX, 0, FS)

    def getSampleRate(self, direction, channel):
        return FS

    def setFrequency(self, direction, channel, hz):
        self.hz = hz

    def getFrequency(self, direction, channel):
        return self.hz

    def setupStream(self, direction, fmt, channels):
        assert (direction, fmt, channels) == (self.SOAPY_SDR_RX, 'CS16', [0])
        return self

    def getStreamMTU(self, stream):
        return 4096

    def activateStream(self, stream):
        return 0

    def readStream(self, stream, buffers, count, timeoutUs):
        n = min(1900, count)
        first = self.position
        self.position += n
        buffers[0][:n, 0] = np.arange(first, first + n)
        buffers[0][:n, 1] = -1
        hardware_sample = first + int(first > 0 and self.failure == 'drop')
        flags = 0 if self.failure == 'no time' else self.SOAPY_SDR_HAS_TIME
        if first and self.failure == 'abrupt':
            flags |= self.SOAPY_SDR_END_ABRUPT
        return SimpleNamespace(ret=n, flags=flags, timeNs=round(hardware_sample * 1e9 / FS))

    def deactivateStream(self, stream):
        pass

    def closeStream(self, stream):
        self.closed = True


@pytest.mark.parametrize('mode,verified', [('', True), ('no time', False)])
def test_continuity_evidence_and_short_reads(tmp_path, mode, verified):
    dev = Recorder(mode)
    out = tmp_path / 'run'
    result = record(dev, dev, out, 5770.5e6, 1, None)
    assert dev.closed and result['timestamp_grid_verified'] is verified
    data = np.fromfile(out / 'vista.sigmf-data', dtype='<i2').reshape(-1, 2)
    assert np.array_equal(data[:, 0], np.arange(30720)) and np.all(data[:, 1] == -1)
    with pytest.raises(FileExistsError):
        record(dev, dev, out, 5770.5e6, 1, None)


@pytest.mark.parametrize('failure', ['drop', 'abrupt'])
def test_discontinuity_does_not_publish_a_complete_record(tmp_path, failure):
    dev = Recorder(failure)
    out = tmp_path / 'run'
    with pytest.raises(RuntimeError, match='discontinuity|incomplete'):
        record(dev, dev, out, 5770.5e6, 1, None)
    assert dev.closed and (out / 'vista.partial').is_file()
    assert not (out / 'vista.sigmf-meta').exists()
