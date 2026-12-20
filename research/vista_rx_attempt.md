# Vista receiver attempt on the clean capture

`lab/v1lab/vista_rx.py` puts the confirmed 30.72 MSPS normal-CP grid, the frozen
allocation widths, 36.211 square-QAM demapping, the logged 32-bit words as Gold
seeds, and CRC24A/CRC24B into one runnable check.  The QAM labels are the
standard ones.  They are not confirmed for this air signal.

Command and result on `work/g3-vista-final01-accepted-20261211T000249Z/pair05.iq`,
ANT2:

```text
timing_offset 6863 cfo_hz 954.61 symbols 74
best width 1092 offset +0 bits_per_symbol 6 evm 0.2158 noise_null 0.1542
top offsets from -16 to +4 all score 0.216
```

The same fitter, given complex gaussian noise and one complex gain per
subcarrier, reaches 0.154 on 64-QAM.  The capture scores 0.216, which is worse,
and the score does not move when the allocation slides.  That is not a
constellation.

A separate run still descrambled those hard bits with the firmware Gold rule
and the 36.211 rule, using the logged words `0x38c8160b` and `0x3840150e` plus
cell ids 0..503.  509 checks, no CRC24A, no CRC24B, and no repeated Annex-B
start code.  The seed search is now skipped unless a future capture beats the
noise null.

No transport block and no picture came out of this.

This configuration stops here.  Repeating the demap or the descramble sweep
will not produce new evidence.  Two questions are still open, and they are
not the same question:

1. PHY acquisition.  Are the assumed FFT grid, timing, carrier allocation,
   and reference signal actually Vista's?  No measurement so far has shown a
   constellation that beats its own noise null.
2. Payload processing.  Once a valid constellation and a coded-bit stream
   exist, what decoding and descrambling are required?

The second question waits on the first.  There is no credible constellation
from which to extract bits.
