# External-source patches

These patches apply to ignored third-party checkouts and are preserved here so
the project-owned changes can be reviewed without vendoring those repositories.

## `analg3n-g3-iq-fail-closed.patch`

Target:

```text
repository: ref/AnalG3N (https://github.com/0x796935/AnalG3N)
base commit: 2365b059a5ed
file:        sdr/s2_ap_hook.c
```

Purpose: make `CMD_IQ_CAPTURE` return zero bytes when the dump engine never
starts, rather than returning the requested length from a persistent buffer
that still contains the prior capture. Partial output is restricted to complete
8-byte Sparrow2 sample frames.

Apply from the AnalG3N checkout:

```sh
git apply /path/to/FreeFPV/patches/analg3n-g3-iq-fail-closed.patch
```

Offline G3-hook build command:

```sh
CFLAGS='-mcpu=cortex-m7 -mthumb -Os -ffreestanding -fno-builtin -nostdlib -Wall -Wextra'
arm-none-eabi-gcc $CFLAGS -DTARGET_G3_1400 -T s2_ap_hook.ld \
  s2_ap_hook.c -o s2_ap_hook_g3.elf
arm-none-eabi-objcopy -O binary s2_ap_hook_g3.elf s2_ap_hook_g3.bin
```

Validated local artifact:

```text
size:   16,188 bytes
sha256: 6b160b65e8a97f409cec738ceabd83c734ccea0a8816049c00751182f9d6f64d
entry:  odji_omc_hook = 0x00051000
```

The artifact is intentionally ignored and is **not deployed** by this patch.
Deployment remains a separate device operation requiring explicit approval,
firmware identity checks, receive-only review, and rollback.
