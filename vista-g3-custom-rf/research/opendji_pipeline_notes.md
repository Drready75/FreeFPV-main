# Sparrow2 Capture + Display + Bring-up Pipeline — Source Analysis

Read-only analysis of three public repos cloned under `~/Downloads/vista-g3/ref/`:
`OpenDJI` (MIT), `AnalG3N` (MIT), `fuck-visor` (GPL-3.0). No repo code, build
script, or installer was executed; no device was touched. Every claim below cites
`repo/path:line`. Paths are relative to `~/Downloads/vista-g3/ref/`.

---

## Executive summary — feasibility first (READ THIS)

1. The Sparrow2 **hardware** can produce a full ~20 MHz **complex int16 I/Q** stream
   (`bw_code=5` → 30.72 MSPS/antenna, native `[I:s16,Q:s16]`, up to 2×2 MIMO). The
   sample format and rate are **waveform-agnostic**, NOT analog-specific
   (`OpenDJI/sdr/iq_inspect.py:4-10`, `OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:48-74`).
2. BUT the capture **plumbing in these repos cannot deliver that stream continuously.**
   It is a **snapshot-to-ring** design: one fixed ~1.9 MB SHARERAM ring at `0x731d8000`
   (`+0x1e8000` max), which laps in **~8 ms** (2-ant, 20 MHz) to **~16 ms** (1-ant)
   (`OpenDJI/sdr/iq_wrap.h:14`, `OpenDJI/findings/sdr/rxdfe-and-iq-streaming.md:50-56`,
   `fuck-visor/notes/m7-overlap-1209.md` "Verdict").
3. The off-chip link is **USB-3 bulk at ~25–27 MB/s** (`.../rxdfe-and-iq-streaming.md:5,12`),
   while a single-antenna 20 MHz int16 stream is **122.88 MB/s** — ~5× too fast to drain.
   So you get **gapped bursts of ≤~16 ms**, never a gap-free OFDM-length capture.
4. The only "continuous" path in the daemon streams **FM-S8 demodulated int8** (the
   M7 does FM demod on-chip, 8 KiB chunks), not raw I/Q
   (`OpenDJI/sdr/s2_sdr_daemon.c:2068-2085`). An unproven "chase-ring" overlap variant
   still uses one ring and is host-tested only (`fuck-visor/notes/m7-overlap-1209.md`).
5. **Verdict:** reuse the bring-up, the int16 I/Q capture-to-ring, the display path,
   and the root/backup workflow. For a sustained 20 MHz digital OFDM waveform you must
   either (a) run the demodulator **on the M7** the way they run FM, or (b) find a link
   faster than USB-3 bulk. Raw straight-to-host 20 MHz IQ is not reusable as-is.

---

## a. Sparrow2 bring-up

### Radio init sequence (volatile, RAM-only) — `AnalG3N/sdr/s2_ap_bringup.py`
End-to-end flow (`s2_ap_bringup.py:72-252`):
1. Boot Sparrow2 into LK and sync the UART console `]` (`:129-136`).
2. Patch volatile LK byte `0x6110bcc9=0x57` so `flash:modem-sparrow-ap` **decrypts
   ap.img to 0x400 without auto-jumping** (`:144`).
3. Stage 12 stock images (bootarea/scp/share_info/amt/pwr/cp_nvram/rf_nvram/ipc/dsp/
   l1c/cp/ap) via `fbflash` (`:72-85,146-155`).
4. Verify `do_system_init[omc_init]` slot (G3 `e3t_zv902`: check `0x894`, slot `0x898`,
   expected `0x0000a625`) (`:51-56,159-167`).
5. `fbdownload` `s2_ap_hook_g3.bin` into the LK fastboot buffer `0x61128000`, `mc` it
   to **AP ITCM `0x51000`**, then **patch 1 word** `mw 0x898 = 0x00051001` so
   `omc_init` jumps into the hook (`:169-185`).
6. Expand L1C Band 4 to 5470.5–5969.5 MHz (volatile L1C ITCM, see below) (`:187-197`).
7. Redirect LK tbb data-partition entries to the stock AP boot path and trigger boot
   via a dummy `fbflash modem-sparrow-dsp` (`:199-210`).
8. Wait for USB-3 `2ca3:1020` enumeration, then `setprop dji.sdrs_agent_service 1` so
   the stock CP/L1C/RFIC/RXDFE handshake runs; verify with `s2_usb3_ctl ping`
   (`:222-252`). Power-cycle fully reverts (`:17`).

Note: in **AnalG3N** `s2_ap_bringup.py` targets N3 fw0900/G3 fw1400. The G3 **fw1600**
work is done by fuck-visor driving OpenDJI's bring-up (`fuck-visor/notes/reproduce.md:53`).

### L1C2 "mute-lock" — the 5 words — `AnalG3N/sdr/s2_rf_switch.sh:380-391`
Applied in LK (volatile RAM) only on `e3t_zv902`, **guarded**: read `0x7302a860`, and
only if it reads `faf1fbb2` (stock) write the five words:

| Address | Value |
|---|---|
| `0x7302a710` | `0x0a02f04f` |
| `0x7302a798` | `0xf04f1012` |
| `0x7302a79c` | `0x98260a02` |
| `0x7302a860` | `0x0a02f04f` |
| `0x7302a890` | `0xd10fa00e` |

Purpose (comment at `s2_rf_switch.sh:378-389`): "Lock G3 L1C2 idle scan state
permanently in `rx_state==2` (100% continuous 5.8 GHz RX, eliminates 320 ms/480 ms mute
window)". fuck-visor ported these into OpenDJI's `s2_ap_bringup.py` behind
`ODJI_L1C2=write` (default; `read` = compare-only, `off` = nothing)
(`fuck-visor/tools/swap_daemon.sh:3,21-24`, `fuck-visor/README.md:90`,
`fuck-visor/notes/analg3n-mutelock-live-1209.md:43-45`). Live on fw1600 all 5 stock
words matched; effect: empty-window "dead third" 51.8%→0%, locked frames ~6.4→~17.7/s
(`fuck-visor/notes/TRIED.md:315`). **Credit:** AnalG3N, MIT (`fuck-visor/CREDITS.md:9`).

### L1C Band-4 expansion (G3, volatile L1C ITCM, done in LK before boot)
Only if `dw <l1c_check>` reads `0a8009eb` (`s2_ap_bringup.py:190-197`):
`0x71047078=0`, `0x71047084=0x0adf08ec`, `0x71047088=0x00537924 (base_khz 5470500)`,
`0x71047090=0`, `0x710493f4=0x00000888`, `0x710493f8=0x000008ec`,
`0x71049408=0x01f40000`, `0x7104940c=0x02270000`
(`s2_ap_bringup.py:58-67`, `.../rxdfe-and-iq-streaming.md:80-84,113`).
**Runtime rule:** never read/write `0x710xxxxx` (L1C ITCM) from the AP hook at runtime —
hardfault + watchdog reset to stock; patch it only from LK
(`.../rxdfe-and-iq-streaming.md:87`).

---

## b. The M7 capture hook, the capture ring, and how the AP reads it

### Injection (how the hook enters the radio process)
The hook is **not** a library inject into an Android process; it is a volatile
Cortex-M7 payload inside the Sparrow2 radio die. Loaded to **AP ITCM `0x00051000`**
(`.bss` in free LK-SRAM `0x61180000`), reached by overwriting one `do_system_init`
word (`.../rxdfe-and-iq-streaming.md:4`, `s2_ap_bringup.py:180-185`). It adds **MPU
region R12** `0x73000000..0x733fffff` (4 MiB SHARERAM, RW) to expose the I/Q ring, and
opens an otherwise-unused CherryUSB interface **`usb0bulk10`** (`2ca3:1020`, iface 10,
EP `0x0b` OUT / `0x8b` IN) **concurrently** with the stock `dji_sdrs_agent`
(`.../rxdfe-and-iq-streaming.md:4,20-29`).

### The capture ring — format, rate, bandwidth, address
- **Where samples land:** fixed SHARERAM ring `IQ_RING_BASE = 0x731d8000`
  (`OpenDJI/sdr/iq_wrap.h:14`), configured as DMA target `+0x2c=0x731d8000`, length
  `+0x28 ≤ 0x1e8000` (~1.9 MB) (`.../rxdfe-and-iq-streaming.md:41`). It is a **circular
  ring**; `iq_wrap.h:18-50` linearises a wrapped snapshot as two time-ordered segments.
- **Sample FORMAT (verified live):** 8 bytes per sample pair = two complex
  little-endian **int16** words — word 0 = ANT2 `[I:s16,Q:s16]`, word 1 = ANT3
  `[I:s16,Q:s16]` (zero-filled when `ant_mask=0x04`)
  (`OpenDJI/sdr/iq_inspect.py:4-10`, `.../rxdfe-and-iq-streaming.md:71-74`). This is true
  complex int16 I/Q, NOT int8. (The int8 "FM-S8" is a *demod output*, see item d / §d-note.)
- **SAMPLE RATE / BANDWIDTH** — `bw_code` table (`.../rxdfe-and-iq-streaming.md:48-57`):

  | bw_code | MSPS/ant | 1-ant int16 | 2-ant int16 | note |
  |---:|---:|---:|---:|---|
  | 0–2 | 3.84 | 15.36 MB/s | 30.72 MB/s | narrowband 1.4–3 MHz |
  | 3 | 7.68 | 30.72 MB/s | 61.44 MB/s | 5 MHz BW |
  | 4 | **15.36** | 61.44 MB/s | 122.88 MB/s | **10 MHz BW (analog FPV default)** |
  | 5 | **30.72** | **122.88 MB/s** | **245.76 MB/s** | **20 MHz (stock O4)** |
  | 6 | 61.44 | 245.76 MB/s | 491.52 MB/s | 40 MHz / raw ADC (tap=0) |
  | 7 | 122.88 | 491.52 MB/s | — | 80 MHz |

  `tap=1` (`cfg=0x00103100`) = post-decimation baseband; `tap=0` (`cfg=0x00123100`) = raw
  ADC (`OpenDJI/sdr/iq_inspect.py:9-10`, `.../rxdfe-and-iq-streaming.md:41-46`).
- **Dump-engine config registers** (`.../rxdfe-and-iq-streaming.md:38-46`): dump block at
  `0x50020000` Ch1; clock/reset `0x7301e358`; release stop `0x50020038=1→0`; Ch1
  `+0x20=0x55aa`, `+0x24=cfg`, `+0x28=len`, `+0x2c=0x731d8000`, pulse `+0x30=1→0`.
  `RXDFE_DUMP_CTRL 0x71202e64`: bit4 raw/baseband, `0x20` global enable, 4-bit
  `ant_mask` (`0x04`=ANT2, `0x08`=ANT3, `0x0c`=MIMO); `0x71202e6c=sf_count`
  (`0xffff`=continuous). On G3 the dump base pointer is `L1C_DUMP_BASE_PTR=0x71202780`,
  ctrl `0x71203634` (`.../rxdfe-and-iq-streaming.md:112`).

### How the application processor reads samples — NOT mmap/ioctl on /dev/mem
The AP (or a host PC) reads over **USB-3 bulk**, not shared memory:
`AnalG3N/sdr/s2_usb3_ctl.c` opens `/dev/bus/usb/<bus>/<dev>` for `2ca3:1020`
(`:235-280`), `USBDEVFS_CLAIMINTERFACE` iface 10 (`:280-281`), and transfers via
`USBDEVFS_BULK` ioctl on EP `0x0b` OUT / `0x8b` IN (`:49-98,289-293`). Larger payloads
use async `USBDEVFS_SUBMITURB`/`REAPURB` (`:50-52,538`). So the data path is:
**RXDFE DMA → SHARERAM ring `0x731d8000` (M7 memory) → M7 hook command
(`CMD_READ_MEM` / `CMD_IQ_STREAM_RAW` cmd 13, zero-copy to DWC3 DMA) → CherryUSB bulk
EP 0x8b → AP `USBDEVFS_BULK`** (`.../rxdfe-and-iq-streaming.md:5,12`). The goggles' AP
does not directly map Sparrow2 RAM; the M7 owns the ring and serves it over USB.
The host tool cannot run while the daemon is up — the daemon owns the USB interface
(`.../rxdfe-and-iq-streaming.md:69`).

### Why this is a burst/snapshot capture, not a continuous IQ tap (feasibility core)
- Ring is `0x1e8000` (~1.9 MB) max; one "field" snapshot = `0x1e0000 B` = 245,760 pairs
  = 16.0 ms at 1-ant `bw=4` (`OpenDJI/sdr/s2_sdr_daemon.c:689` `FM_FIELD_BYTES`,
  `fuck-visor/notes/m7-overlap-1209.md` Verdict). At `bw=5` (20 MHz) the ring laps in
  ~8 ms (2-ant) / ~16 ms (1-ant).
- USB drain is ~25–27 MB/s (`CMD_IQ_STREAM_RAW` 25.52 MB/s live, `.../rxdfe-and-iq-streaming.md:12`),
  far below the 122.88 MB/s a single 20 MHz int16 stream generates. Draining one full
  ring takes ~75 ms, so snapshots are seconds-sparse at best for raw IQ.
- There is **no room for a second buffer**: below the ring is L1C2 code (the mute-lock
  addresses live at `0x7302a710..890`), above it only `0x40000` spare; HOOK_RAM
  `0x61180000` (256 K) is too small (`fuck-visor/notes/m7-overlap-1209.md` Verdict).
- **N3 20 MHz (`bw=5`) is unstable** (bulk IN −108, needs re-bringup); **G3 `bw=5`
  snapshot capture works** (`.../rxdfe-and-iq-streaming.md:98-99,114`). `CMD_SET_BW`
  restricts bw to {4,5} (`.../rxdfe-and-iq-streaming.md:89`).

---

## c. Receiver daemon architecture — `OpenDJI/sdr/s2_sdr_daemon.c`

- **Command IDs** issued to the M7: `CMD_IQ_CAPTURE=5`, `CMD_IQ_ARM_ONLY=7`,
  `CMD_IQ_STREAM_I8=12`, `CMD_IQ_STREAM_RAW=13`, `CMD_IQ_FIELD_FM=15`
  (`s2_sdr_daemon.c:152-162`).
- **Continuous "warm-epoch" streaming is of FM-S8, not raw IQ:** the M7 FM-demodulates
  on-chip and streams continuous 8 KiB (0.53 ms) FM-S8 chunks over USB-3 in ~41 ms warm
  epochs; the USB thread writes every 2048 B async-URB into a **1 MiB circular baseband
  ring `g_bb_ring`** and wakes the demod worker at each half-field boundary
  (`s2_sdr_daemon.c:2068-2085`, ring helpers `:2174-2222`, stream `:2269-2281`).
- **Threading:** worker threads are spawned with a hand-rolled `spawn_worker_thread`
  (`:2128-2151`) on a dedicated 64 KiB stack (`:2118`). Design target: 2 demod threads +
  2 sdr-view threads on 4 Cortex-A55 cores "with ZERO oversubscription", 3 threads on
  full fields (`:2151-2152`). A separate DVR thread writes a double-buffered MJPEG ring
  (`g_dvr_ring[2]`, `:972-999`).
- **Burst pull + overlap scheme:** today each field is captured, drained, then demodded
  serially. The proposed "chase ring" (`HOOK_VARIANT=ov`, fix33 daemon) arms DMA of
  field N+1 while the M7 still reads the end of field N, using a single ring with
  overrun detection (trailer bit30 = overrun, bit29 = next armed). It is **host-tested
  only, NOT proven on-target**, and still single-ring
  (`fuck-visor/notes/m7-overlap-1209.md` Plan/Tests/"NOT PROVEN"). Measured steady rates:
  ~17.8 locked fields/s with fix32 + settle-gap + L1C2 lock
  (`fuck-visor/notes/reproduce.md:53`).

---

## d. Display path onto the goggles' OLEDs

- **Producer:** the daemon renders a **640×360 ARGB** canvas to
  `/data/local/tmp/odji/sdr-canvas.bin` (header magic `"OSDR"` = `0x5244534f`), total
  921,664 B = 640×360×4 + 64 B header, rewritten per loop
  (`s2_sdr_daemon.c:11,129-148,648`, header struct carries `seq/mode/freq_mhz/signal_db/
  ant_sel/hsync_score`; `.../rxdfe-and-iq-streaming.md:14`).
- **Consumer:** `mods/mods/sdr-view/mod_sdr_view.so` polls `sdr-canvas.bin` every 16 ms
  (`s2_sdr_daemon.c:132,648`). It scans `/proc/self/maps` for the exact **1920×1080×4
  (8,294,400 B) dmabuf** the DJI compositor already owns, backs up obscured pixels,
  blits the canvas in, and calls `odji_display_hook_repush()`
  (`OpenDJI/findings/mods-and-ui/display-compositor-and-ui.md:19`).
- **Push to glass:** `mod_display_hook.so` **interposes `duss_hal_display_push_frame`**
  (`OpenDJI/mods/mods/display-hook/display_hook.c:94` `odji_display_hook_repush`,
  `.../display-compositor-and-ui.md:19`). The actual OLED write is the stock DJI path:
  `liblw_compositor.so` (`PrivThread`/`VsyncThread` → `doComposing`) and
  `libdji_display.so` via `dji_display` **'I' ioctls `0x00..0x33`** incl `ION_IOC_*`
  (`.../display-compositor-and-ui.md:11-12`). So a decoded frame reaches the OLEDs by
  **overwriting an existing compositor dmabuf and re-triggering the stock push** — a
  userspace overlay, not a `/dev/fb` write.
- **tinkerglass** (sibling project, referenced not cloned): branch
  `feat/analog-20mhz-4ant` on G3 `01.00.1600` is where the 20 MHz, 4-antenna experiment
  lives (ring `122,880 B/subframe` at bw=4, double at bw=5; receiver-count patch at
  `0x7302f8a8`) — kept out of OpenDJI's daemon as a prototype
  (`.../rxdfe-and-iq-streaming.md:90-96`). It is the most relevant prior art for a 20 MHz
  digital path but is not in these clones; inspect `~/Downloads/vista-g3/tinkerglass`
  directly if needed.

> **§d-note (format clarification):** the int8 "FM-S8" in `AnalG3N/sdr/fm_s8_ap.h`
> (`:34-52`) and `CMD_IQ_STREAM_I8` is the **phase-discriminator output** (127 codes = π),
> i.e. the FM demod result, analog-specific. It is NOT the capture format. Capture is
> always int16 I/Q (§b). For a digital waveform you keep the int16 I/Q and replace the
> FM/CVBS demod.

---

## e. Reversible root / backup workflow (fw 1600) and SAFETY rules

### Reversibility model (fw 1600, G3 `e3t_zv902`)
- RAM-only bring-up: everything deploys to volatile RAM / `/data/local/tmp/odji/`;
  **power-cycle restores 100% stock** (`AnalG3N/README.md:200`, `s2_ap_bringup.py:17`).
  **Zero writes to `/vendor` or `/system`** (`AnalG3N/README.md:200,274`). Target fw is
  `01.00.1600` (`AnalG3N/README.md:181-184`).
- Undo for the daemon/hook swaps is an env toggle + power cycle
  (`fuck-visor/notes/m7-overlap-1209.md` UNDO; `fuck-visor/README.md:135`).
- Persistent root (optional, N3 path shown) is arming-based with a kill switch
  `/data/dji/perma_off` (`OpenDJI/tools/duml/perma_root_fast.py:28,172`).

### Backup — `AnalG3N/tools/safe-restore/safe_restore.py`
- `backup` is read-only (`adb exec-out dd`), **double-verified** (stream + re-read
  sha256), writes `.img` + `manifest.json`, never writes the device
  (`safe_restore.py:6-9`, README `:17-18`). Back up **before** any experiment
  (`AnalG3N/SECURITY.md:24`).
- Backup set includes **`cali`, `cali_raw1`, `cali_raw2`**, factory/factory_raw, vendor,
  vendor_2, boot0/boot1, env, etc. (`safe_restore.py:51-58`).
- `restore` is multi-gated; all gates must pass (README `:33-44`): G5 refuses writing
  the running slot, G7 guards `env`, **G8 always refuses `rpmb`** (write-once hardware)
  (`safe_restore.py:286-295`, `AnalG3N/SECURITY.md:14`).

### Hard safety rules (do not violate)
- **NEVER burn OTP/eFuses.** Never run OpenDJI's `burn_otp_sparrow2_0.sh`,
  `pro_sparrow2_0.sh`, or `get_upload_sparrow2_0.sh` — one-time fuse burns are
  irreversible (`fuck-visor/README.md:138-139`, `fuck-visor/notes/reproduce.md:14`).
  `safe_restore.py` never touches OTP and always refuses `rpmb`
  (`AnalG3N/SECURITY.md:14`).
- **NEVER write `/system`.** dm-verity `restart_on_corruption`, no public AP recovery
  path, no recovery partition (`AnalG3N/SECURITY.md:13`, `fuck-visor/README.md:140`,
  `fuck-visor/notes/reproduce.md:16`). Avoid `vendor_push.py` / restore write paths.
- If both `boot0` and `boot1` die there is **no recovery** (BootROM rescue is
  Sparrow2-die only, not the AP) — take a backup first
  (`AnalG3N/tools/safe-restore/README.md:57`).
- Static read of the bring-up run path found **no flash/partition/OTP write**
  (`fuck-visor/notes/reproduce.md:87`). Receive-only is enforced in-hook:
  `is_write_forbidden()` hard-blocks TXDFE `0x52080000..0x5209ffff` and CP/TX-release
  (`.../rxdfe-and-iq-streaming.md:11`).

---

## Reusable-for-a-digital-waveform vs analog-FM-specific

### Reusable (waveform-agnostic plumbing)
- **Bring-up** (§a): LK staging, ITCM hook inject, Band-4 expansion, L1C2 mute-lock for
  continuous RX, `sdrs_agent` co-existence. All of it is independent of demod type.
- **Capture front end** (§b): RXDFE2/3 → `0x50020000` dump engine → int16 I/Q ring at
  `0x731d8000`, with selectable `bw_code`/`tap`. True complex int16 I/Q at up to
  30.72 MSPS/ant (bw=5) or 61.44 MSPS/ant raw ADC (tap=0). The `iq_wrap.h` snapshot
  linearisation and the USB-3 `s2_usb3_ctl` transport.
- **Display path** (§d): `sdr-canvas.bin` → `mod_sdr_view` → dmabuf blit →
  `duss_hal_display_push_frame` re-push → `dji_display`. A frame buffer of any origin can
  be shown; nothing about it is FM-specific.
- **Root/backup/safety** (§e).

### Analog-FM-specific (replace for a digital demod)
- `fm_s8_ap.h` phase discriminator and the `CMD_IQ_STREAM_I8` / `CMD_IQ_FIELD_FM` on-M7
  FM demod (the int8 "FM-S8" output).
- `fm_cvbs_demod.*` NTSC/PAL line/field/H-sync logic and the 640×360 scope/waterfall
  canvas content (`s2_sdr_daemon.c` analog field processing `:1365-1434`).
- The 10 MHz (`bw=4`) default and half-field beam-racing cadence tuned to ~16 ms NTSC/
  PAL fields.

### The one hard blocker for a sustained 20 MHz OFDM demod
Raw int16 I/Q at 20 MHz = 122.88 MB/s (1-ant) vs ~25–27 MB/s USB-3 bulk, into a single
~1.9 MB ring that laps in ~8–16 ms. Off-chip continuous capture is impossible with this
link. Two viable reuses: **(1) run the digital demodulator on the M7** (as they run FM
on-chip) and stream only decoded output over USB — this is the architecture these repos
already prove works; or **(2) a faster host link than USB-3 bulk**, which these repos do
not provide. Snapshot/burst digital analysis (≤~8–16 ms windows) IS feasible today.

---

## Honest gaps / unverified
- Exact `s2_ap_hook.c` command dispatch for cmds 5/7/12/13/15 was not line-traced here;
  command semantics are taken from the daemon's `#define`s and the findings doc.
- The overlap "chase-ring" (toward continuous capture) is host-tested only; on-target
  DMA-arm-while-reading behaviour, overrun rate, and the 625 MHz clock assumption are
  unproven (`fuck-visor/notes/m7-overlap-1209.md` "NOT PROVEN").
- fw-1600-specific L1C/scan addresses are inferred from fw1400 (G3) values plus
  fuck-visor's live read-back confirming the 5 L1C2 words match on 1600; other 1600
  offsets were not independently verified from a 1600 image in these repos.
- tinkerglass (the 20 MHz / 4-antenna prototype) is referenced but not in the clones.

## Licenses
- `OpenDJI` — MIT (`OpenDJI/LICENSE`).
- `AnalG3N` — MIT (`AnalG3N/LICENSE.MIT`; note `AnalG3N/LICENSE` also carries a GPL-3
  copy, but the code files are MIT per `CONTRIBUTING`/headers and `fuck-visor/CREDITS.md:9`).
- `fuck-visor` — GPL-3.0 (`fuck-visor/LICENSE` = GNU GPL v3). GPL terms govern any reuse
  of fuck-visor's own code (e.g. the fix3x daemon diffs, swap_daemon.sh).
