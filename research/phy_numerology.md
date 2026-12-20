# PHY numerology table

Session files in `secrets/` are 32-byte link values from `br_key_dec`.  No PHY,
allocation, or reference-signal check uses them.  They were not applied here.

The acquisition grid is partly present as data.  Vista `dsp_X450.bin` type-2
`0x274ac` is a 256-point Q15 quarter sine, first sample 0 and last sample
32767.  The next halfwords are:

```text
FFT sizes:     128  256  512  1024  2048  4096
row 2:           5   18   36    72   144   288
row 3:           4   20   40    80   160   320
```

Column 4 is the 2048-point transform.  Its pair is 144 and 160.  That is the
normal cyclic-prefix pair already used by `lab/v1lab/lte.py` at 30.72 MSPS.
The same pair is in the Goggles 3 DSP table at type-2 `0x169a4`, in the
2048 column of an eight-wide table whose sizes run from 64 through 8192.

`cp_X450.bin` has the same 2048 column.  Its last FFT-row entry is 24 where
`dsp_X450.bin` has 96.  That one entry is not used for the 2048 claim.

This confirms the transform length and the two cyclic-prefix lengths.  It does
not identify which subcarriers are occupied, and it does not identify the
reference sequence.  `RS_Gen` reports `u16_index4pi` and `err rs type`; the
sequence is generated from this sine, not stored as a Zadoff-Chu table.  No
constellation has beaten its noise null, so this table is not a bit stream.
