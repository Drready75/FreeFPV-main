# Cyclic-prefix timing

**Scope update:** The negative results below apply to the two-slot lane interpretation.
The [prefix and comb measurements](vista_comb_receiver.md) compare that interpretation with consecutive I/Q words on the same files.

`RS_Gen` was not recovered.  The 30 pointers after `err rs type` land in
`dsp_BLLK.bin` type-1 `0x2806e..0x281fe`.  Only two of those addresses are
proved instruction starts, and the surrounding window disassembles as
`XC_BOUNDARY_UNKNOWN`.  The low byte still owns the operands.  No host
implementation was written, because there is no firmware-derived test vector.

The timing check is separate from that, and it does not demap.  A synthetic
2048-point signal with cyclic prefixes 160 then 144 recovers its delay, keeps
the same slot phase across halves, and has median prefix coherence 1.000
against 0.058 for complex noise.

The accepted captures do not.  Median coherence is 0.089 to 0.114, against
noise at 0.056 to 0.071.  The peak is 1.8 to 3.3 times the median score,
where the synthetic peak is 15.7 times.  Held-out halves disagree by 1163 to
2066 samples, and the half-capture CFO moves by hundreds to thousands of
hertz.  `pair05.iq` from final01 is the exception on phase only: both lanes
lock 2 samples apart and the halves differ by 6 samples, at coherence 0.09.
That is a stable lock on a weak correlation, not a copied cyclic prefix.

So the firmware table's 2048 / 144 / 160 pattern is real as data, and these
captures do not show that pattern in the waveform.  Allocation and reference
checks wait until a capture does.

## Why a 100 ms file cannot be taken with this hook

Goggles 3 ADB is transport 17 (`e3t_zv902`).  The V1 goggles stay on transport 16.
The Sparrow2 hook is not loaded: the last line in `rf-switch.log` is a revert to
stock digital.  No tune or capture was issued.

The G3 build of `CMD_IQ_STREAM_RAW` does not stream.  It calls `run_iq_capture`
into `IQ_DUMP_DST` (`0x73278000`) and then drains that buffer.  `IQ_DUMP_MAX`
is `0x140000` bytes, 1,310,720.  One int16 complex sample is 4 bytes, so one
antenna at 30.72 MHz fills it in 5.3 ms.  The measured USB pipe is about
25 MB/s.  Full-rate int16 is 123 MB/s per antenna, so a longer live drain
would drop samples.  A 100 ms gap-free recording of this format does not fit
in the modem buffer and does not fit through USB.
