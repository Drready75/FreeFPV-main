"""Tests for Sparrow2 raw-sample integrity checks."""
from __future__ import annotations

import numpy as np
import pytest

from v1lab import capture_quality


def test_unclipped_integer_lane_has_no_rail_pileup():
    rng = np.random.default_rng(4)
    values = rng.integers(-700, 701, size=(4096, 2), dtype=np.int16)
    result = capture_quality.assess_lane_components(values)
    assert not result.hard_clipping_detected
    assert not result.sample_width_violation
    assert result.rail_components == 0
    assert result.expected_rail_components_per_2048_fft == 0.0


def test_hard_clipping_is_detected_from_endpoint_pileup():
    rng = np.random.default_rng(8)
    source = np.rint(rng.normal(0.0, 1800.0, size=(8192, 2))).astype(np.int32)
    values = np.clip(source, -capture_quality.S2_RAIL, capture_quality.S2_RAIL).astype(
        np.int16
    )
    result = capture_quality.assess_lane_components(values)
    assert result.hard_clipping_detected
    assert result.rail_components > 32
    assert result.rail_pileup_ratio > 8.0
    assert result.expected_rail_components_per_2048_fft > 1.0


def test_width_violation_is_separate_from_endpoint_pileup():
    values = np.zeros((128, 2), dtype=np.int16)
    values[0, 0] = 3000
    result = capture_quality.assess_lane_components(values)
    assert result.sample_width_violation
    assert not result.hard_clipping_detected


def test_s2_file_lane_selection_preserves_interleaving(tmp_path):
    frames = np.zeros((64, 4), dtype=np.int16)
    frames[:, 0] = 10
    frames[:, 1] = -20
    frames[:, 2] = 30
    frames[:, 3] = -40
    path = tmp_path / "pair.iq"
    frames.tofile(path)
    lane0 = capture_quality.assess_s2_lane(path, 0)
    lane1 = capture_quality.assess_s2_lane(path, 1)
    assert lane0.rms_counts == pytest.approx(np.sqrt(250.0))
    assert lane1.rms_counts == pytest.approx(np.sqrt(1250.0))
    assert lane0.minimum == -20 and lane0.maximum == 10
    assert lane1.minimum == -40 and lane1.maximum == 30


def test_invalid_lane_shape_is_rejected():
    with pytest.raises(ValueError, match="shape"):
        capture_quality.assess_lane_components(np.zeros((10, 3), dtype=np.int16))
