# G3 receive path: synchronization stages, no descrambler

Offline read of the fw1600 plaintext images.  The Vista ARM Gold generator
remains a frequency-hopping schedule (`research/vista_payload_scrambler_search.md`)
and is not an input to this path.  No LFSR was promoted to a scrambler.

Reproduction:

```sh
PYTHONPATH=. .venv/bin/python tools/verify_g3_rx_stages.py
```

## What is connected to reception

The G3 DSP image `dsp_BLLK.bin` is the receive PHY container.  Its type-2
diagnostic strings name the synchronization checks.  Two of those strings have
adjacent pointer tables whose values are even addresses inside type-1
`0x0:0x2b980`.  That is a structural association, not a decoded call.

| Stage | Evidence | Type-2 address | Connected data |
|---|---|---:|---|
| PDSCH sync-type selection | string `pdsch sync type error` | `0x425c` | 14 pointers at `0x4224:0x425c` |
| PDSCH sync rejected | `sync: eror pdsch sync type` | `0x4308` | string only |
| Narrow-bandwidth sync rejected | `Not Support DL 5M Sync!` | `0x4324` | string only |
| Slot-peak check | `slot_peak_pos error!` | `0x433c` | string only |
| Frequency-offset mode | `ALGO_ICS_FOE` and `ALGO_ICS_INITIAL_MODE` | `0x42fa` | string only |
| Coarse timing | `ICS_COARSE_TIMING` | `0x4387` | string only |
| Beacon sync | `RTK BEACON SYNC STATUS ERR!` | `0x439c` | string only |
| Sync-type check | `SYNC TYPE ERR!` | `0x43dc` | string only |
| RACH sync-type check | `Rach sync type error` | `0x453c` | string only |
| Sync bin compare | `AlgoSyncBinComp` | `0x4574` | string only |
| Reference-signal check | `AlgoSrsRsCheck`, `err rs type` | `0x4a4a`, `0x4a80` | 30 unique pointers at `0x4a8c` |

The 14 PDSCH-sync pointers are:

```text
0x1a908 0x1ab8e 0x1abb8 0x1ab5e 0x1ab2e 0x1aab2 0x1aa7c
0x1aa48 0x1aa16 0x1a9e6 0x1a9b6 0x1a986 0x1a970 0x1a940
```

The frozen bit-15 grid, built from clean returns in this same type-1 image,
contains 4 of those 14 addresses.  The other 10 sit between clean returns but
are not instruction starts under that grid.  They are not usable entry points
until a separate boundary proof lands on them.  The same limit applies to the
30 RS pointers: they are unique, even, and inside type-1, and they are not a
proved set of function entries.

L1C already has a separate, non-symbol synchronization path.  SCH interrupt
`sch0_int` posts internal message `0xc00e`, and `l1c_period` keeps only an
11-byte scheduling header from the follow-on `0xc009` envelope.  That path
does not carry FFT bins, LLRs, or a transport block
(`research/g3_plaintext_phy_trace.md`).

After the DSP, CP `mac_rx` is a frame consumer, not a symbol descrambler.
`cp_BLLK.bin` contains `mac_rx.c` and `[MAC_RX_ERR] rrc node[%d]:%d size: %d
is too large`.  `time_sync.c` is also present.  Neither file name, nor any
`descram` or `scrambler` string, is a symbol-buffer operation.

## Descrambling

No receive-side descrambling stage is identified.

Searched, and not treated as proof of a payload scrambler:

* the Vista ARM Gold generator, because its only consumer overwrites the bits
  with a frequency schedule;
* the DSP strings above, because they name sync and RS checks;
* `cp_BLLK.bin`, which has no `descram` or `scrambler` string.

A descrambler would have to be a routine that consumes the soft or hard bits
of a media symbol buffer and a seed.  No such consumer was found.  The symbol
sequence the Goggles 3 demodulator must regenerate therefore remains unknown.
The synchronization stages above are the part of the receive path the firmware
actually names.
