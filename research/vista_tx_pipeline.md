# Vista transmitter pipeline

Static reading of `work/fw/cp_RTOS.bin` and the CEVA images. Nothing here was
measured on the air unless the line says so.

## What is recovered

The ARM scheduler record at `0x1006a880` stores MCS, a modulation class, and a
transport-block size in bits and bytes. It does not store a scrambler seed.
The internal message at `0x1007b180` carries modulation class at `+0x20`, MCS at `+0x22`, bit count at `+0x28`, and a buffer pointer at `+0x2c`.
Fields `+0x1c` and `+0x24` hold the remainder and quotient of a buffer index divided by eight. Neither field specifies an on-air bit offset.
Function `0x1007b0fc` can change the class, MCS, and byte count for an individual submission.

Reported bandwidth code 5 selects the widest TBS row. For MCS 22 and the
initialized profile, that row is 39232 bits or 34776 bits depending on a
runtime register. The images contain both LTE TBS maps. Which one is used on
a given link was not read back.

`cp_X451.bin` contains the 188 LTE turbo QPP f1 values. The f2 values begin
immediately after that table. Use of this table on the air is not shown.
Rate-match length, redundancy version, and CRC attachment are unread.

`dsp_X450.bin` type-2 `0x274ac` is a 256-point quarter sine followed by FFT
sizes. The 2048-point column is paired with cyclic-prefix lengths 144 and 160.
Occupied subcarriers are not in that table.

The ARM Gold generator at `0x100382b4` has one direct caller. The caller overwrites
the 40 bits with a frequency and bandwidth schedule. Context `+0x70` is that
hop seed. It is also copied into two short L1 messages. Neither message is a
symbol buffer.

Reference-signal generation is named `invalid rs type` in the CEVA image. No
stored Zadoff-Chu table was found. The generator body was not decoded.

## What the captures did

The 53 G3 recordings are each one 5.3 ms freeze. Prefix coherence for the
2048 / 144 / 160 pattern sits next to a noise control. They do not confirm
this transmitter configuration on the air.

## Not recovered

The static trace does not determine the on-air allocation or the media header. The [RF result](vista_control_transport_result.md) identifies the control map and verifies small data blocks.
