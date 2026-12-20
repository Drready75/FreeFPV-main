"""Package policy marker for a simulation with no transmit backend.

This module is an explicit API policy and regression-test target. It is not an
authorization boundary or security capability; a future device backend would
require separate review and must not rely on this function for containment.
"""
from __future__ import annotations

from dataclasses import dataclass

DENY_NO_TX_BACKEND = "DENY_NO_TX_BACKEND"

# Operator-requested ceiling for a future, separately reviewed Faraday-room
# one-shot beacon. This is documentation/configuration data only. It is not a
# register value, calibration, EIRP claim, or permission to transmit.
REQUESTED_MAX_TX_POWER_MW = 25.0
REQUESTED_STOCK_POWER_LEVEL = 1
REQUESTED_POWER_LABEL = "nominal-25mW-unverified"
REQUESTED_TEST_MODE = "faraday-room-one-shot-beacon"


@dataclass(frozen=True)
class TxDecision:
    allowed: bool
    reason: str


def request_transmit(*_args: object, **_kwargs: object) -> TxDecision:
    """Deny every request. No backend or sink exists behind this function."""
    return TxDecision(allowed=False, reason=DENY_NO_TX_BACKEND)
