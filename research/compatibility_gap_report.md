# Vista to Goggles 3 gap report

## Feasibility conclusion from the saved RF captures (December 11, 2026)

Direct Vista video on Goggles 3 is technically plausible. The G3 recorded a signal during an active Vista–V1 link. An offline receiver recovered pilot and data symbols from those samples. No test yet recovered a Vista transport block with a valid integrity check or displayed an RF-derived frame on G3. Stock G3 firmware `01.00.1600` has no Vista receiver mode. All positive RF runs used an active V1 link.

- **Capture provenance:** The [December 10 manifest](../captures/g3-iq-20261210T164912Z/manifest.jsonl) records stable V1 video and five accepted G3 snapshots. All five files match their recorded lengths and SHA-256 digests. The run metadata marks each as non-continuous. The archive inventory of `captures/` and `work/` found 164 `.iq` files with 160 distinct digests, all 1,310,720 bytes. The `dumps/` inventory did not identify a continuous RF recording from a separate recorder.
- **Independent check on the earlier run:** With the existing comb detector and documented `s2` format, the center snapshot passed on 8 of 10 candidate pilot bands. The far off-channel snapshot passed on 0 of 10. The lower and upper frequency controls passed on 6 and 3 of 10. The Vista stayed on for those controls, so this comparison cannot identify the transmitter of an individual burst.
- **Strongest unclipped result:** In the [gain-16 session](../work/g3-vista-live16-accepted-20261211T000132Z/bracket.txt), `rx0.iq` reproduced 14 passing symbols out of 42 on a 1,200-tone candidate grid. Both phase controls passed on zero. Seven of 11 eligible next symbols passed with no new fit. See the [receiver measurements](vista_comb_receiver.md) for the cross-capture results and limits.

The decisive next result is a correctly ordered downlink transport block that passes its integrity check on separate RF data. A recognizable video frame from that path would establish offline video recovery. Sustained display with only the Vista and G3 would establish standalone compatibility.

## Historical assessment before the sample-order and comb tests

The conclusions below and the companion `vista_g3_compatibility.csv` reflect the earlier analysis. The measurements above supersede their negative timing and constellation results.

Direct video is not plausible from what is known, and it is not ruled out.
The radios share some LTE-derived tables. They have not been shown to share a
waveform, a frame, or a media stream.

## Confirmed matches

None at the level of "both sides implement the same on-air step."

The strongest shared artifacts are tables, not behavior:

- Both DSP images list FFT size 2048 with cyclic-prefix lengths 144 and 160.
- Vista `cp_X451.bin` and G3 `l1c_BLLK.bin` contain the same 188 QPP f1 values.

## Mismatches

- The 53 recordings do not contain that cyclic prefix above the noise floor.
- G3's IQ command cannot record a longer continuous waveform. The buffer is the
  acquisition, and the copy happens after DMA stops.
- Stock G3 has no Vista personality to select.

## Unknowns that block video

- Which subcarriers are occupied.
- The reference-sequence generator on either side.
- Whether any symbol scrambler exists.
- Whether class 2 is 64-QAM, and the bit labels.
- Which transport-block size is used, and the rate-match parameters.
- The MAC header and how it relates to `mac_rx`.
- The media framing Vista emits versus the liveview header G3 parses.

## PHY

The PHY is not cracked. The FFT and prefix lengths are a firmware table. The
air signal in the existing files does not confirm them. No constellation, no
reference sequence, and no transport block have been recovered.

## Scripts already covering this

Disassembly and records: `tools/ceva_x_disasm.py`, `tools/ceva_record_container.py`, `tools/ceva_xc4500_proof.py`.
Numerology and timing: `lab/v1lab/phy_numerology.py`, `lab/v1lab/cp_timing.py`, `lab/v1lab/lte.py`.
FEC table only: `lab/v1lab/lte_fec.py`.
Vista hop generator: `lab/v1lab/vista_gold.py`.
G3 receive names: `tools/verify_g3_rx_stages.py`, `tools/verify_g3_plaintext_phy.py`.
IQ integrity: `lab/v1lab/capture_quality.py`.
Closed demod attempt: `lab/v1lab/vista_rx.py`.

No new disassembler is needed. The missing work is field-by-field comparison
of the unread `RS_Gen` body and the unread MAC record, which the current
XC4500 low byte still blocks.
