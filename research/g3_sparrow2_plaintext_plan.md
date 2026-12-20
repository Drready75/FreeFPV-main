# G3 Sparrow2 plaintext L1C/DSP extraction plan

**Status:** Completed successfully. See `research/g3_sparrow2_plaintext_result.md`.
The remainder of this document records the pre-run safety scope and validation
criteria.

## Why this changes the direct-RF plan

The fw1600 executable containers still fail every public offline TBIE key, but
the public AnalG3N work documents a different path: the stock Sparrow2 LK
bootloader verifies and decrypts stock signed images with the die's own hardware
keys, places plaintext chunks at their declared RAM destinations, and exposes
those bytes through its UART memory-read console.

This path does not disclose or copy the hardware keys. It uses the stock
verification/decryption implementation on the user's owned die. No plaintext
Sparrow2 executable dump currently exists in this workspace.

Plaintext L1C and DSP are directly relevant to the Vista receiver:

- L1C contains the RXDFE controller, PHY configuration, reference/resource
  setup, dump engine, and L1C↔DSP messages.
- DSP contains the current G3 signal-processing implementation and is the best
  candidate for locating FFT, channel-estimate, demapper, soft-bit, and decoded
  transport-block buffers.

## Verified public inputs

Local public checkout:

```text
repository: https://github.com/0x796935/AnalG3N.git
revision:   2365b059a5ed05131f2b75d527f570982824c94f
```

Pinned unmodified dumper:

```text
ref/AnalG3N/sdr/sparrow2_lk_dump.py
sha256: 77dc165c35c7fdc7d09a6d236319b0f122c7ff4f5e2d866728fcd429960205cb
```

Pinned AP-side BootROM/fastboot transport helper:

```text
ref/AnalG3N/installer/payload/die_probe
sha256: 2efb79d150ca12f70d96a2aa5f2d5a2662a1956017b5363c2432295593066b4e
```

The public dumper always requests stock service restoration in `finally`. The
project wrapper adds exact fw1600 identity/image-hash checks, an allowlisted
L1C/DSP stage set, output checksum verification, and a second restore/cleanup
attempt.

## Current fw1600 metadata

`tools/imah_metadata_inventory.py` parses only structural fields. It never reads
or emits the encrypted scramble-key field or payload digest.

The active `za530_pro` images declare:

| Image/chunk | RAM destination | Plaintext bytes |
|---|---:|---:|
| AP `BLLK` | `0x00000400` | 316,716 |
| CP `BLLK` | `0x70000000` | 451,728 |
| CP `CP2` | `0x733ca000` | 56,900 |
| DSP `BLLK` | `0x73200000` | 255,040 |
| L1C `BLLK` | `0x71000000` | 313,984 |
| L1C `L1C2` | `0x73018000` | 330,104 |
| SCP `BLM0` | `0x62000000` | 46,188 |

The current CP2, DSP, and SCP addresses differ from generic addresses in older
architecture notes. Any live dump must use the current signed image headers,
not copied historical addresses.

## First extraction scope

The first run is deliberately limited to stock signed L1C and DSP:

1. Verify exactly one ADB target with product `e3t_zv902`.
2. Verify `ro.dji.build.version=10.00.67.17`.
3. Re-hash the live `bootarea.img`, `l1c.img`, and `dsp.img` against the existing
   read-only pull.
4. Push only pinned `die_probe` under `/data/local/tmp/odji/plaintext-extract/`.
5. Stop the stock SDR agent and reset only the Sparrow2 die to BootROM.
6. Upload stock `bootarea.img` to enter stock LK.
7. Stage only `modem-pub_key`, `modem-sparrow-l1c`, and
   `modem-sparrow-dsp` through LK fastboot.
8. Read only the three declared plaintext regions through the LK UART console.
9. Verify exact lengths and the signed headers' additive plaintext checksums:
   - L1C: `0x4e891ef0`
   - DSP: `0x5d266451`
10. Restore `dji.sdrs_agent_service=1`, remove the exact temporary helper path,
    and verify stock `2ca3:1020` enumeration.

No AP image is staged in this first run. Therefore the AP auto-jump path and the
LK byte patch at `0x6110bcc9` are not needed. No arbitrary LK memory write,
`chain`, NVRAM/calibration access, TX path, or persistent partition operation is
in scope.

The guarded wrapper is:

```sh
PYTHONPATH=.:lab .venv/bin/python tools/run_g3_plaintext_extract.py
```

Without the exact execute token it performs local preflight only. The live mode
requires the explicit token printed by `--help`; the output must be a new child
of ignored `work/`.

## Stop conditions

Stop and restore if any of these occur:

- product, build, or any stock image hash differs;
- more than one matching G3 is connected;
- BootROM or LK USB identity does not match the pinned public flow;
- LK does not return `OKAY` for an allowlisted stock image;
- UART prompt synchronization fails;
- a dump is short, outside its declared range, or fails plaintext checksum;
- stock service restoration or exact temporary-file cleanup fails.

A normal G3 power cycle remains the fallback restoration path because the radio
images and LK state are volatile.

## Analysis after a verified dump

1. Hash and inventory strings/vector tables without publishing firmware bytes.
2. Load L1C BLLK at `0x71000000` and L1C2 at `0x73018000` in an ARMv7-M
   disassembler.
3. Start from known RXDFE dump-control functions and trace L1C↔DSP request
   structures, reference type, allocation width, FFT size, and buffer addresses.
4. Inspect the DSP image format and compare its instruction vocabulary with the
   existing public CEVA/X1622 hints, without assuming the architecture.
5. Locate bounded post-FFT/channel/LLR/TB products suitable for a receive-only
   export below the measured USB limit.
6. Use recovered reference/resource fields to repeat the wider DFT-spread and
   QAM tests on unclipped IQ.

CP/AP/SCP extraction should be considered only if L1C/DSP prove insufficient,
and each expansion needs its own current-header map and bounded wrapper scope.
