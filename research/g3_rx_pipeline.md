# Goggles 3 receiver pipeline

Static reading of the plaintext images. The hook was not loaded for this pass,
and no new IQ was recorded.

## DSP

`dsp_BLLK.bin` type-2 `0x169a4` has the same style of quarter-sine and FFT-size
table as Vista. Its 2048-point column also holds cyclic-prefix lengths 144 and
160. That is a shared table entry, not a demonstration that this DSP is locked
to a Vista transmission.

Named receive checks include PDSCH sync type, slot peak, `RS_Gen`,
`AlgoSyncRsCheck`, and `AlgoSyncBinComp`. The pointer table after `err rs type`
has 30 even addresses inside type-1. Only two are proved instruction starts.
`RS_Gen` was not disassembled into a host implementation.

`CMD_IQ_CAPTURE` and, on this build, `CMD_IQ_STREAM_RAW` both fill one region
at `0x73278000` of at most `0x140000` bytes, stop DMA, and then copy. There is
no continuous IQ export in that command.

## L1C

`l1c_BLLK.bin` contains the same 188 QPP f1 halfwords as Vista `cp_X451.bin`,
at file offset `0x472f0`. The following halfwords match the f2 prefix for 70
entries and then differ, so only f1 is treated as shared. `l1c_L1C2.bin` does
not contain that f1 row.

L1C interrupt messages `0xc007` through `0xc012` carry scheduling and status,
not a transport block. Queue `0x0905` hands `mac_rx` a pointer and a length.
That consumer is after the DSP.

## CP

`cp_BLLK.bin` contains `mac_rx.c` and `time_sync.c`. It has no `descram` or
`scrambler` string. The stock compatibility list has no Vista or Pigeon entry.
A personality switch cannot select this transmitter.

## Display

A 16-byte liveview header is recovered for G3's own WLM path. Nothing shows
that header wrapped around Vista media.
