# Payload scrambling sequence: not identified

Offline ARM data-flow result for `work/fw/cp_RTOS.bin` (virtual address =
file offset + `0x10020000`).  The CEVA length decoder is unchanged and was
not used for this search.  No low-byte mask was guessed.  The receive-side
inventory is `research/g3_rx_sync_stages.md`.

Verdict: **unresolved.** The image contains one Gold generator.  Its only
data-flow product is a 40-step frequency and bandwidth schedule.  No
instruction path was found from that generator, or from any other
statically identifiable sequence generator in this image, to a media
payload bitstream.  The sequence a Goggles 3 demodulator would have to
regenerate for Vista payload symbols is not identified.

## 1. The Gold generator

`0x100382b4` is the only site in this image of the 4-tap step
(`and` bit 0, `ubfx` bits 1, 2 and 3, three `eor`s) and of `cmp r2, #0x640`.
The 2-tap step (bits 0 and 3) occurs only in the same function.  Both steps
appear twice: once for the warmup and once for the output.

Calling convention, from the prologue:

| Register | Role |
|---|---|
| r0 | 31-bit seed, copied into the 4-tap register |
| r1 | destination of `count` little-endian `u16` bits |
| r2 | `count` |

State:

* 4-tap register, taps `{0,1,2,3}`, initial value = seed masked to 31 bits.
* 2-tap register, taps `{0,3}`, initial value = 1.
* A new bit is inserted at bit 30 and the register shifts toward the LSB.
  The stored bit is bit 30 of each register after that update, XORed.

The warmup counter is initialized to 31 and the loop runs while it is below
1600.  That discards 1569 generated bits.  With the initial 31 register bits
counted as indices 0..30, the first stored bit is sequence index 1600.
This is the same `Nc = 1600` offset as 3GPP 36.211 section 7.2.

It is not the 36.211 assignment.  The standard puts the constant 1 in the
4-tap register and the seed in the 2-tap register.  This function does the
reverse.  For seed 1 the two initial states coincide, so the outputs match.
For seed `0x12345678` the first 16 firmware bits are

```text
1 1 0 1 0 0 1 0 1 1 1 0 0 0 0 1
```

and the 36.211 sequence for that seed differs.  `lab/v1lab/vista_gold.py`
reproduces the firmware rule.  `lab/tests/test_vista_gold.py` checks the
instruction words and this vector.

## 2. Hopping-schedule data flow

`0x10038408` is the only caller of the generator (`bl` at `0x10038420`).

1. Seed = context word `+0x70`.
2. Destination = context `+0xa8`, count = 40.  Each bit is stored as a `u16`.
3. The same 40 slots are then overwritten.  A zero bit writes the `u16` at
   `+0x9c` and the `u8` at `+0xa0`.  A one bit writes `+0x9e` and `+0xa2`.
   Frequencies land at `+0xa8` (40 `u16`s).  Bandwidth codes land at `+0x148`
   (40 `u8`s).  The gold bits do not survive this function.

Two callers program the pairs and then call `0x10038408`:

| Caller | What it writes before the call |
|---|---|
| `0x100384c0` | One of several fixed pairs.  The literals are `0x9ff` (2559), `0xa5d` (2653), `0x3f2` (1010), `0x42b` (1067), and `0x9f6` (2550), plus small bandwidth codes 2 or 3.  A separate branch writes `0xffff` into both frequency slots. |
| `0x10050d54` | Both frequency slots receive the caller-supplied halfword.  The log string beside this function is `SyncFreq, num=%d, freq0=[%d], freq1=[%d]`. |

The consumer at `0x100389e8` walks the 40 entries with the index at `+0xa4`:

* frequency = `u16` at `+0xa8 + 2*index`, then stored to context `+0x7c`;
* bandwidth code = `u8` at `+0x148 + index`;
* `0x10036140` maps code 1..4 to 5, 4, 3, 2 and the result is stored at `+0x7e`;
* `0x10037960(context, frequency)` stores that frequency at `+0x98` and a
  derived byte at `+0x94`.  It does not XOR a buffer;
* `0x10037c2c(context, bandwidth, 0)` walks a small per-context record table
  and returns immediately when the bandwidth argument is 5 or greater.  Its
  prologue contains no payload XOR.

A second walker at `0x10038aa8` uses a different frequency array at `+0xf8`
and the same bandwidth array at `+0x148`.  That frequency array is not
written by `0x10038408`.

The seed setter is `0x10036e88`: `r1` is stored to context `+0x70` and to
`[table[r0] + 0xc]`.  Its seven call sites pass either a message field
(`[message+4]`, `[message+0x10]`, `[context+0x64]`), the constant 1, or the
return value of `0x10036e64`.  None of those sites XOR the value into a
media buffer.

Two later readers move that same word, still without touching a symbol buffer:

| Site | What it does with context `+0x70` |
|---|---|
| `0x1003a14c` | Builds a queue message, opcode byte `0x1d` at body `+0`, and stores the seed word at body `+3` (`str r0, [r6, #3]` at `0x1003a238`). `0x1003a0ec` hands the message to `0x1007d2b8`, which queues it. Caller `0x10059644`. |
| `0x10049ab0` | Builds a second message, opcode byte `0x9d`, and stores the same word at body `+2`. Callers pass the context seed. |
| `0x10039df8` | `str r1, [r0, #0xb]`. A copy into another context field. |

Neither builder calls the Gold generator, and neither writes a media pointer or a length. The queued word is the hop/device seed, not a demonstrated scrambler state.

## 3. Other sequence generators

Searched in `cp_RTOS.bin` only:

* the 4-tap step byte pattern occurs at `0x100382e8` and `0x10038334` only;
* the 2-tap step pattern occurs at `0x100382d4` and `0x10038320` only;
* `cmp r2, #0x640` occurs at `0x10038310` only.

No instruction sequence with this shape has a second consumer.  Strings
containing `scram`, `lfsr`, or `gold` were not found as generator names.
`c_init` hits are substrings of unrelated `*_init` symbols.  AES interfaces
in `dji_aes.c` are a different primitive and are not connected here.  This
inventory does not cover the CEVA images; those were left at the frozen
length-decoder milestone.

## 4. Existing logs

`dumps/cp_elog/dji_CPARM0_1.log` (884370 framed records, 9071 with inline ASCII) and `dji_CPARM0_3.log` repeat two PHY lines and nothing else that names a seed:

```text
snd l1 reset info[0]: pd sync[2, 2653, 2559, 4, 4, 2], pr sync[2546, 2658, 0, 20, ad, 554, 5540, 15500]
snd l1 reset info[0]: cnt[1] level1[1, 2, 0, 0, 0, 2, 0], id[38c8160b, 38c8160b, 38c8160b, 3840150e, 1, 2, 2]
```

The logger is `0x10041414`. The `pd sync` / `pr sync` values are halfwords in the sync record. They are the hop frequencies already recovered above (`2653`, `2559`), not a 31-bit Gold state. The `id[]` words are other fields of that same record (`38c8160b` three times, then `3840150e`). This logger does not read context `+0x70`, so those words are not identified here as the hop seed. `VT_CFG u16_freq=2584` is another frequency. The four `dji_CPDSP*.log` captures contain no inline ASCII.

A session-key decrypt record is also present (`dji_sdr_session_br_key_decrypt`). That is link crypto after the PHY. It is not the symbol sequence, and the key bytes are intentionally not copied into this note.

No ASCII record contains `scram`, `c_init`, `cell`, or a Gold seed distinct from those ids. Reconnecting Vista to the V1 goggles on this same elog format would print the same fields. It would not reveal a new descrambler input.

## 5. What this does not establish

There is no demonstrated connection from `0x100382b4` to a payload bitstream,
and therefore none to a sequence the Goggles 3 receiver must regenerate in
order to descramble Vista media symbols.  A hopping schedule can change which
frequency is occupied.  It does not identify the symbol-level scrambling,
DMRS, or reference sequence.

The transport-block record filled at `0x1006a880` is the nearest PHY product,
and it also has no seed.  It stores the TBS in bits at `+0x08`, the TBS in
bytes at `+0x00` and `+0x04`, the modulation class at `+0x10`, the raw MCS at
`+0x12`, and two table fields at `+0x14` and `+0x16`.  The following message
builder at `0x1007b180` (type 7, length `0x30`, trace id `0x503a`) carries a
pointer and bit offsets.  It does not carry a 31-bit initializer.  A payload
scrambler is therefore not in the ARM scheduler record.  The remaining named
site is the CEVA transmit bit-rate processor (`DdTxBrpRegCfg` in `cp_X451.bin`),
whose descriptor fields are still unread.
