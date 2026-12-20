# Walksnail-Open assessment for the Vista-to-G3 project

## Source reviewed

```text
repository: https://github.com/Fire18Parrot/Walksnail-Open
revision:  ec1f756ca3985df94e98834b9666a50f9672c5cf
local path: external/Walksnail-Open
```

Only documentation, RTOS SDK source, host tooling, and plugin-layer material
were checked out. Vendor firmware images and extracted trees were not pulled or
run.

## Bottom line

Walksnail-Open is a strong **methodology reference**, not a reusable receiver
implementation for the Vista-to-G3 direct-RF path.

Its target is the Walksnail/Fat Shark Avatar V1 Artosyn AR9201/AR8003 platform:
ARM A7 Linux plus a separate ARM A7 baseband RTOS, custom OFDM, LDPC/HARQ, and
an Artosyn-specific ICC/baseband ABI. The current project instead needs to
receive DJI Pigeon/LT150 RF with Sparrow2 on G3, while DJI's Pigeon firmware
uses an ARM CP plus X164/XC4500 cores and LTE-derived/Turbo-related evidence.
No radio driver, baseband register, image format, RTOS loader, PHY, FEC, or
binary patch transfers directly.

## Transferable practices

| Walksnail-Open practice | Value here | Application |
|---|---|---|
| Keep vendor firmware and extracted trees out of Git; publish hashes, offsets, tools, and reproducible notes | High | FreeFPV already ignores `work/`, firmware, captures, dumps, and secrets. The pulled G3 profile is hash-pinned in `research/g3_sparrow2_firmware_pull.md`. |
| Distinguish boot chain, Linux, baseband RTOS, ICC, and RF layers | High | Continue treating G3 Linux, Sparrow2 firmware, Pigeon CP, CEVA code, DMI, and AP media as separate trust/ABI boundaries. |
| Reconstruct a host-to-baseband ABI before attempting instrumentation | High | Applied to Pigeon DUSS/CP paths: static traces established that `09/26` is a no-op and `09/27` is a write path, preventing unsafe probing. |
| Validate a custom capture path against real data and reject stale buffers | High | The G3 hook now fails closed on no-start rather than returning the previous shared-RAM IQ bytes. |
| Use an emulator or syscall harness only after the target ABI is known | Medium | A future Pigeon ARM CP or G3 Linux userspace harness could help protocol/framing work, but it cannot emulate unknown CEVA/Sparrow2 RF hardware by itself. |
| Keep UI/plugin functionality separate from radio control | High | The Tinkerglass `vista_v1_rx` snapshot remains status-only; replay and data-plane tooling has no live RF backend. |

## Non-transferable components

| Walksnail component | Why it does not solve direct RF here |
|---|---|
| AR9201 A7 baseband RTOS patch/loading path | DJI Pigeon uses a different CP/CEVA architecture; G3 Sparrow2 uses a different modem and encrypted images. |
| AR8003 RF/baseband register map | Different RF/baseband silicon. It cannot reveal Pigeon reference generation or Sparrow2 post-FFT buffers. |
| Walksnail OFDM/LDPC/HARQ configuration | The Vista captures and firmware evidence are LTE-derived with unresolved DJI-specific reference/resource/FEC configuration. |
| Artosyn QEMU machine | It models AR9201 peripherals and an ARM A7 RTOS handshake. It cannot execute CEVA-XC4500/X1643 or Sparrow2 firmware. |
| Artosyn `rtcmd`/plugin RTOS loader | Requires known Artosyn shell/ICC commands and memory map. There is no equivalent verified Pigeon or Sparrow2 loader/ABI. |
| Walksnail flash/SD/U-Boot procedures | Out of scope and unsafe for DJI hardware. FreeFPV does not adopt partition-write or bootloader procedures. |
| Analog/AR8030 sample-tap research | A different chip and register map. It is a conceptual reminder to look for typed sample products, but does not authorize Pigeon/G3 memory or register scanning. |

## Direct-RF impact

Walksnail-Open does not reduce the current decisive blockers:

1. exact Pigeon reference/resource mapping and channel estimation;
2. payload equalization producing a validated constellation/LLRs;
3. scrambling, rate recovery, FEC, and transport framing;
4. a sub-25 MB/s receive-only Sparrow2 product; and
5. executable access to G3 Sparrow2 AP/CP/DSP/L1C images, which are currently
   encrypted under a TBIE variant absent from the public local key corpus.

It reinforces the correct project discipline: recover one interface at a time,
validate every interpretation against captured data, preserve negative results,
and do not write a baseband or flash image without a verified loader, rollback,
and target-specific ABI.

## Useful future reference

If FreeFPV eventually obtains a verified G3/Sparrow2 userspace or modem ABI,
Walksnail-Open's QEMU and baseband-interface work can guide how to build a
minimal fake-device harness or replay environment. That becomes useful after,
not before, the actual DJI ABI and PHY product are recovered.
