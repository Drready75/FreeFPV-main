# Vista / Air Unit V1 (`vista_v1_rx`)

An installable Goggles 3 research console for a future **receive-only** Caddx
Vista / DJI FPV Air Unit V1 backend.

## Status

This module is intentionally **not a live receiver yet**. It provides a visible
firmware-gated home/menu surface and a fail-closed lifecycle boundary while the
V1 PHY is recovered offline.

It has no radio backend in version `0.1.0`. It cannot:

- tune, scan, pair, associate, or transmit;
- issue raw DUSS, modem, or memory-write requests;
- load or modify radio firmware, NVRAM, or persistent storage;
- render a Vista video feed.

The module can be installed in a RAM-only Tinkerglass trial to validate the
Goggles 3 UI integration without changing radio behavior:

```sh
./tg dev build --only=vista_v1_rx --experimental
./tg dev push vista_v1_rx --experimental
```

A future live backend must pass independent gates for firmware identity,
receiver-only RF behavior, reference/channel recovery, FEC/deframing, and
bounded media handling before this status app exposes a live mode.

## Why this exists now

The receiver project has a proven G3 UI/video platform but not yet a proven V1
PHY decoder. Keeping the UI and service boundary separate means the eventual
radio backend cannot accidentally gain arbitrary control through a menu action.
The UI tells the operator exactly why live RF is blocked instead of pretending a
compatibility profile exists.
