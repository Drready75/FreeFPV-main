# G3 Sparrow2 firmware pull: active `za530_pro` profile

## Scope

This was a read-only pull from the owned Goggles 3 after temporary ADB was
explicitly enabled. The copied images are under ignored `work/`; they are not
committed or redistributed. No calibration, NVRAM, logs, partitions, session
material, radio commands, or firmware writes were accessed.

## Identity and active profile

```text
product:     e3t_zv902
firmware:    01.00.1600
DJI build:   10.00.67.17
Android ID:  PD1A.180720.031
profile:     za530_pro
```

The active top-level `ap/cp/dsp/l1c/ipc/pwr/scp` files are hard links to
`/vendor/modem_firmware/sparrow2/za530_pro/`.

## Pulled generic files

| File | SHA-256 | Bytes |
|---|---|---:|
| `ap.img` | `58b074006d34cfe9f5a0d86f7972df9c4f6783adee333b2c9172d6f61011cea6` | 317,344 |
| `cp.img` | `2b223dfd407beda9a4139cb07e8621373d51950c5ecea242f018911cb97e9e0b` | 509,312 |
| `dsp.img` | `aa2d3781522eb835da6811bd644336a9396488f45b0b89761bb9f586c0301a56` | 255,648 |
| `l1c.img` | `05563b6cd1182ba8de79f97278272a103858119b9c2238e80c63940b12bc8cc6` | 644,736 |
| `ipc.bin` | `48062f16d7ca416c9c3b3364d9da5955ee8f2d73bf8b133e7de474281f4b57e5` | 608 |
| `scp.img` | `0d657898803c000be759d0dd84d4c01bb9e3d3cfa3500a09168e4df65e20ee29` | 46,816 |
| `pwr.bin` | `e23b9980a5d4d701f27af627fd0d0f70ada996b2a3be92fef27b938fbe357a7b` | 123,248 |
| `bootarea.img` | `8c5e2f92422048608d252144e904bd78b983310b84f25603c0ad90fcc5c5a52f` | 131,072 |

## Container result

`ap.img`, `cp.img`, `dsp.img`, `l1c.img`, and `scp.img` are IM*H version-2
containers using the `PRAK` authentication identifier and `TBIE` encryption
identifier. The local public DJI firmware tool was run against every available
public TBIE variant:

```text
TBIE-2018-01
TBIE-2018-07
TBIE-2019-11
TBIE-2020-02
TBIE-2020-04
TBIE-2021-06
TBIE-2021-08
TBIE-9999-99
```

Every candidate failed the container's decrypted-chunk checksum validation.
Generated probe output remains ignored under `work/` and must not be treated as
firmware. No key search, brute force, copied vendor library, or license bypass
was attempted.

Therefore the images are not available through the public **offline key
corpus**. This is no longer an absolute executable-content blocker: the public
AnalG3N LK/UART path can ask the owned Sparrow2 die's stock bootloader to verify
and decrypt the same stock signed images into volatile RAM, then read the
plaintext without exposing hardware keys. That path completed successfully on
this fw1600 device. L1C, L1C2, and DSP matched their signed plaintext
checksums; see `research/g3_sparrow2_plaintext_result.md`.

A key-omitting metadata inventory of the pinned fw1600 images gives the exact
current L1C/DSP destinations needed for a bounded first extraction:

```text
L1C BLLK  0x71000000  313,984 bytes
L1C L1C2  0x73018000  330,104 bytes
DSP BLLK  0x73200000  255,040 bytes
```

The project-owned wrapper excludes AP/CP/SCP, NVRAM, arbitrary regions, and the
AP no-jump patch; it verifies product/build/image hashes and signed plaintext
checksums. See `research/g3_sparrow2_plaintext_plan.md`.

## Plaintext descriptor artifacts

`ipc.bin` and `pwr.bin` use `SDRH` record structures and are plaintext. Their
current interpretation is limited to profile configuration and address/region
descriptors. They do not carry source paths, packet formats, or a named
post-FFT/LLR export. Do not infer a DSP buffer contract from address-like words
alone.

## Direct-RF impact

The pull supplied the exact signed inputs for a completed stock-LK on-die
plaintext extraction. Offline public TBIE keys remain insufficient, but the
verified L1C/L1C2/DSP bytes are now available locally without key disclosure or
a generic runtime memory scan.

The highest-value work is now offline tracing from the recovered RXDFE,
CCH/SCH, L1C↔DSP, reference-check, and `RS_Gen` boundaries. In parallel, the
next RF capture must use the fail-closed hook plus the unclipped four-chain gain
ladder before another QAM/LLR screen.
